#!/usr/bin/env python3
"""Shortlist server (lap 1): standard library only. Serves web/ and a tiny JSON API."""
from dataclasses import asdict
import base64, binascii, contextlib, email.parser, email.policy, hmac, json, os, re, secrets, shutil, sys, tempfile, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import profile as profile_mod, paths, extract, postings, match, picks, tailor as tailor_mod, provider as provider_mod
from core import ats_check, render_cover, render_resume, track, fit, fitq, interviews, modules, mailtriage
from core import bullet_bank, review_lists, workmode, rolefamily, import_model, fact_guard, rankcache, kb_import
from core import resume_design, resume_style, import_history, coach, appinfo, page_fit, answer_bullets, kb_questions
from core import coach_kb
from server import harness, resume_preview

ROOT = Path(__file__).resolve().parent.parent
PORT = int(appinfo.env('PORT', '8787'))
HOST = appinfo.env('HOST', '127.0.0.1')
# Per-start token for the local API: SHORTLIST_TOKEN (or JOBKIT_TOKEN) when set, else random. Never logged or printed.
TOKEN = appinfo.env('TOKEN') or secrets.token_urlsafe(32)
TOKEN_HEADER = 'X-Jobkit-Token'
TOKEN_META = b'<meta name="jobkit-token" content="">'
LOOPBACK_HOSTS = ('127.0.0.1', '::1', 'localhost')
TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml'}

LOCAL_NAMES = ('127.0.0.1', 'localhost', '[::1]')
READ_TIMEOUT = 30  # seconds a client may stall on one socket read
UPLOAD_PATH = '/api/onboarding/extract'
NONCE_META = b'<meta name="jobkit-style-nonce" content="">'
# The preview's <style> carries this slot; the page puts its own nonce in it (web/pick.js). Unfilled, it matches no
# policy, so the style is refused rather than allowed.
PREVIEW_NONCE_SLOT = 'jobkit-page-nonce'


def new_nonce():
    return secrets.token_urlsafe(18)


def csp(nonce, page=False):
    """The Content-Security-Policy for one response, with that response's own style nonce (FIX-AUDIT2 #19).
    connect-src is 'self': every provider call is made by the server, never by the browser. Only the app page
    itself adds https:, for the one browser-side read docs/privacy.md lists (Preview URL for a public template JSON);
    SECURITY.md says why and what limits that read. font-src is data: only: the resume preview carries its embedded
    fonts inline (core/fonts.py), and nothing is fetched for them."""
    connect = "'self' https:" if page else "'self'"
    return (f"default-src 'none'; script-src 'self'; style-src 'self' 'nonce-{nonce}'; frame-src 'self'; img-src 'self' data:; font-src data:; "
            f"connect-src {connect}; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

MAX_BODY = 5 * 1024 * 1024
MAX_UPLOAD = 40 * 1024 * 1024


def is_non_loopback(host):
    return host.strip().strip('[]').lower() not in LOOPBACK_HOSTS


def allowed_hosts(port):
    """Host header values this server answers: loopback names with its port, plus SHORTLIST_ALLOWED_HOSTS
    (or JOBKIT_ALLOWED_HOSTS).
    An extra entry without a port gets the server port; an entry with a port (name:port) is used as written."""
    ok = {'%s:%d' % (n, port) for n in LOCAL_NAMES}
    for h in (appinfo.env('ALLOWED_HOSTS') or '').split(','):
        h = h.strip().lower()
        if not h:
            continue
        has_port = re.search(r':\d+$', h) is not None
        ok.add(h if has_port else '%s:%d' % (h, port))
    return ok


def _read_files(ctype, body):
    """Uploaded files from a JSON body {files:[{filename,base64}]} (or one {filename,base64}) or multipart."""
    files = []
    if ctype.startswith('multipart/form-data'):
        msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
            b'Content-Type: ' + ctype.encode('latin-1', 'replace') + b'\r\n\r\n' + body)
        for part in msg.iter_parts() if msg.is_multipart() else []:
            data = part.get_payload(decode=True)
            if data is not None and part.get_filename():
                files.append((part.get_filename(), data))
    else:
        obj = json.loads(body.decode('utf-8'))
        items = obj.get('files') if isinstance(obj, dict) and 'files' in obj else [obj]
        for it in items:
            files.append((str(it.get('filename') or ''), base64.b64decode(it.get('base64') or '', validate=True)))
    return files

def _ranked_rows(prof, stored, job=None):
    """Every ranked posting as the row the list shows, without its pick state. This is the slow part."""
    by_id = {p['id']: p for p in stored}
    labels = _labels(prof)
    out = []
    for r in match.rank(prof, rankcache.counted(stored, job) if job is not None else stored):
        d = r.as_dict()
        if r.posting.get('max_amount'):
            d['max_amount'] = r.posting['max_amount']
        for m in d['matched']:
            m['items'] = [{'id': i, 'label': labels.get(i, i)} for i in m.get('ids', [])]
        d['title'], d['company'] = r.posting.get('title', ''), r.posting.get('company', '')
        d['url'], d['location'] = r.posting.get('url', ''), r.posting.get('location', '')
        # read-only facts the list filters on; nothing here changes the score or the order
        sp = by_id.get(r.posting_id) or {}
        d['source'], d['posted_at'], d['added_at'] = sp.get('source', ''), sp.get('posted_at', ''), sp.get('added_at', '')
        w = workmode.classify(r.posting, prof)
        d['work_mode'] = {'mode': w['mode'], 'local': bool(w['local']), 'label': workmode.label(w, d['location'])}
        d['role_family'] = rolefamily.family(r.posting, prof)[0]
        out.append(d)
    return out


def _layouts():
    out = []
    for name in render_resume.templates():
        many = name in render_resume.MULTI_COLUMN
        out.append({'name': name, 'label': {'classic': 'Classic (one column)', 'two-rail': 'Two columns', 'ledger': 'Ledger'}.get(name, name),
                    'default': name == render_resume.DEFAULT_TEMPLATE, 'warning': render_resume.LAYOUT_WARNING if many else ''})
    return sorted(out, key=lambda x: not x['default'])


def _model_import(files):
    """(draft, unplaced, how) from the provider, or (None, [], how) with the reason the built-in reader is used.
    Nothing of the reply is kept or logged beyond the checked fields."""
    def reader(note, retry=False):
        # retry: asking the provider again may help (a timeout, a bad or refused reply), so the page offers it
        return None, [], {'by': 'reader', 'note': note + ' The built-in reader was used instead.', 'retry': retry}
    try:
        prov = provider_mod.load()
    except provider_mod.ProviderConfigError:
        return reader('The provider settings need fixing.')
    if prov is None:
        return reader('No provider is set up.')
    try:
        draft, unplaced, rep = import_model.run(files, prov)
    except import_model.ImportError_ as e:
        return reader(str(e), True)
    except provider_mod.ProviderOff:
        return reader('The provider is switched off.')
    except extract.ExtractError as e:
        # too long to send, or unreadable: the reader then reads the same bytes, or gives its own error
        return reader(str(e))
    return draft, unplaced, {'by': 'provider', 'rejected': rep['rejected'], 'accepted': rep['accepted'],
                             'sources': rep['sources'], 'disagree': rep['disagree'], 'retry': True}


def _split_ledger(text):
    """(profile JSON text, ledger or None, bank token or None): a profile body may carry 'ledger' (claims and deny
    patterns from an imported claims.json, see core/kb_import.py) and 'bank_import' (the token of a knowledge base's
    staged bullet bank, see core/bullet_bank.py). Neither is part of the profile: the ledger is added to claims.json
    and the staged bank to the bullet bank, only once the profile is saved."""
    try:
        obj = json.loads(text)
    except ValueError:
        return text, None, None
    if not isinstance(obj, dict) or not ('ledger' in obj or 'bank_import' in obj):
        return text, None, None
    ledger, bank = obj.pop('ledger', None), obj.pop('bank_import', None)
    token = bank.get('token') if isinstance(bank, dict) else None
    return json.dumps(obj), ledger if isinstance(ledger, dict) else None, token if isinstance(token, str) else None


def _commit_bank(token):
    """Add a confirmed import's staged bank lines to the bullet bank; '' or an error message."""
    if not token:
        return ''
    try:
        bullet_bank.commit(token)
    except OSError as e:
        return 'The profile was saved, but the bullet bank was not (%s).' % e
    return ''


def _save_ledger(ledger):
    """Add an imported ledger to claims.json; None when there was nothing to add, else an error message or ''."""
    if not ledger:
        return None
    try:
        kb_import.save_ledger(ledger)
    except OSError as e:
        return str(e)
    return ''


def _labels(prof):
    """{item id: short label} for skills, roles, bullets, education and stories in the profile."""
    out = {}
    def put(i, t):
        if isinstance(i, str) and i:
            out[i] = (t or i).strip()[:90]
    for s_ in prof.get('skills') or []:
        put(s_.get('id'), s_.get('name'))
    for r in prof.get('roles') or []:
        put(r.get('id'), ' at '.join(x for x in (r.get('title'), r.get('company')) if x))
        for b in r.get('bullets') or []:
            put(b.get('id'), b.get('text'))
    for project in prof.get('projects') or []:
        put(project.get('id'), project.get('name'))
        for b in project.get('bullets') or []:
            put(b.get('id'), b.get('text'))
    for e in prof.get('education') or []:
        put(e.get('id'), ', '.join(x for x in (e.get('degree'), e.get('school')) if x))
    for k in ('stories', 'answers'):
        for x in prof.get(k) or []:
            if isinstance(x, dict):
                put(x.get('id'), x.get('title') or x.get('question') or x.get('text'))
    return out


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.p-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(obj, indent=2) + '\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _provider_status():
    """Which provider is set. Never holds a key value: only whether the environment has one."""
    try:
        cfg = provider_mod._read_config()
        ad = provider_mod.load()
    except provider_mod.ProviderConfigError as e:
        return {'kind': 'off', 'problem': str(e)}
    if ad is None:
        return {'kind': 'off'}
    if ad.kind == 'command':
        return {'kind': 'command', 'argv': list(ad.argv)}
    return {'kind': 'api', 'api': ad.api, 'base_url': ad.base, 'model': ad.model, 'key_in_environment': True}


def _no_provider(h):
    h._send(409, {'error': 'No provider is set', 'hint': 'Open the Provider settings and set a command, or put a key in the environment.',
                  'settings': 'provider'})


def _draft_lines(d):
    """(section, label, text, cites) for each editable line of a Draft."""
    out = []
    out.append(('summary', 'the summary', d.summary.get('text') or '', d.summary.get('cites') or []))
    for r in d.roles:
        for i, b in enumerate(r['bullets']):
            out.append(('resume', 'bullet %d of role %s' % (i + 1, r['role_id']), b.get('text') or '', b.get('cites') or []))
    for i, c in enumerate(d.cover):
        out.append(('cover', 'cover paragraph %d' % (i + 1), c.get('text') or '', c.get('cites') or []))
    return out


REVISION_HEADER = 'X-Profile-Revision'
# the one profile lock (core/profile.LOCK): a revision check and the save it guards, and every route that loads the
# profile, changes it and saves it, hold it from load to save (Handler._locked); the reply is sent after it is let go
PROFILE_LOCK = profile_mod.LOCK


def _bullet_provider():
    """The provider that may tighten a bullet's wording, or None: with none set, or one set wrongly, the bullet is the
    answer's own words."""
    try:
        return provider_mod.load()
    except provider_mod.ProviderConfigError:
        return None


def _answers_list(prof):
    """The person's answers for the answers list: each with its job's label and, once confirmed, its bullet."""
    labels = _labels(prof)
    out = []
    for a in fitq.user_answers(prof):
        _where, b = answer_bullets.bullet_of(prof, a.get('id'))
        extra = {}
        if a.get('source') == coach_kb.SOURCE:   # "from interview practice", with the session's label while it exists
            extra = {'from_label': coach_kb.FROM_LABEL, 'session_label': coach_kb.session_label(a.get('coach_session') or '')}
        out.append(dict(a, role_label=labels.get(a.get('role') or a.get('project') or '', ''),
                        bullet_id=b['id'] if b else '', bullet=b['text'] if b else '', **extra))
    return out


def _checked_resume(prof, posting, draft):
    """Recheck saved citations against the current knowledge base before preview or print. A line resting on an
    answer is taken off first: an answer never prints by itself."""
    if draft is None:
        return prof
    draft = tailor_mod.without_evidence(draft, prof)
    idx, vocab = tailor_mod._item_index(prof), tailor_mod._vocab(prof)
    deny = fact_guard.deny_list(prof)
    for section, label, text, cites in _draft_lines(draft):
        if section == 'cover' or not text or fact_guard.deny_match(text, deny):
            continue  # renderable removes denied claims
        if tailor_mod.check_line(text, cites, prof, idx, vocab, posting):
            raise ValueError('Check the citations for %s before exporting.' % label)
    draft.roles = tailor_mod.restore_merges(draft, prof).roles
    shown = tailor_mod.draft_to_profile(draft, prof)
    head, _ = profile_mod.headline(render_resume.renderable(shown))
    if head and any(head.casefold() == (r.get('company') or '').strip().casefold() for r in prof.get('roles') or []):
        raise ValueError('Choose a headline that is not an employer name.')
    return shown


def _out_target(pid, name):
    """(folder, served path) for one posting's export: out/<posting folder>/<name>, made 0700. A posting's export
    never overwrites another posting's file, and the served path is what an applied record stores."""
    folder = paths.out_folder(pid) if pid else paths.GENERAL_OUT_FOLDER   # never a posting's folder
    out_dir = paths.out_dir() / folder
    paths.out_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    out_dir.mkdir(mode=0o700, exist_ok=True)
    return out_dir, folder + '/' + name


def _ats(prof, pdf, posting_text, kind='resume', order_of=None, order=None):
    """Run core.ats_check on the exported PDF. Returns {ran, ok, warnings, lines}, or {ran: False, note, fix} when
    this computer has no program to read the PDF back; the page shows that as a problem with its fix, not as a pass."""
    if not ats_check.extractor():
        return {'ran': False, 'ok': False, 'note': ats_check.NO_EXTRACTOR, 'fix': 'install-extractor'}
    lines = []
    try:
        with tempfile.TemporaryDirectory() as t:
            job = Path(t) / 'job'
            (job / 'upload').mkdir(parents=True)
            shutil.copy(pdf, job / 'upload' / pdf.name)  # the check looks for the profile's upload name
            if posting_text:
                (job / 'job.md').write_text('## Full posting\n' + posting_text, 'utf-8')
            ats_check.check(job, prof, say=lines.append, kind=kind)
            if order_of is not None:   # one-column layout: the text must read in the order it was laid out
                for p_ in ats_check.order_check(pdf, order_of, order)['problems']:
                    lines.append('  WARN reading order: ' + p_)
    except Exception:
        return {'ran': False, 'note': 'The ATS check could not read the PDF.'}
    lines = [l.strip() for l in '\n'.join(lines).split('\n') if l.strip()]
    warns = [l[5:].strip() for l in lines if l.startswith('WARN ')]
    return {'ran': True, 'ok': not warns, 'warnings': warns, 'lines': lines}


class Handler(BaseHTTPRequestHandler):
    server_version = appinfo.NAME
    timeout = READ_TIMEOUT

    def _refuse(self, code, body):
        """Answer a gate refusal. The request body is read and dropped first (up to 1 MB) so the client is not reset mid-send."""
        try:
            left = min(int(self.headers.get('Content-Length') or 0), 1 << 20)
            while left > 0:
                chunk = self.rfile.read(min(left, 65536))
                if not chunk:
                    break
                left -= len(chunk)
        except (ValueError, OSError):
            pass
        self.close_connection = True
        self._send(code, body)

    def _gate(self):
        """Host, Origin and Content-Type checks for every method. Sends the refusal and returns False when it fails."""
        host = (self.headers.get('Host') or '').strip().lower()
        if host not in allowed_hosts(self.server.server_address[1]):
            self._refuse(403, {'error': 'This address is not allowed. Open the app at http://127.0.0.1:%d.' % self.server.server_address[1]})
            return False
        origin = self.headers.get('Origin')
        if origin is not None and origin.strip().lower() != 'http://' + host:
            self._refuse(403, {'error': 'This request came from another site and was refused.'})
            return False
        if self.command in ('POST', 'PUT'):
            ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if not (ctype == 'application/json' or (ctype == 'multipart/form-data' and self.path.split('?')[0] == UPLOAD_PATH)):
                self._refuse(415, {'error': 'The request must be sent as application/json.'})
                return False
        if self.path.split('?')[0].startswith('/api/') and not (self.command == 'GET' and self.path.split('?')[0] == '/api/health'):
            sent = (self.headers.get(TOKEN_HEADER) or '').encode('utf-8', 'replace')
            if not hmac.compare_digest(sent, TOKEN.encode('utf-8')):
                self._refuse(401, {'error': 'This request needs the token from the app page. Reload the page.'})
                return False
        return True

    def do_OPTIONS(self):
        self._send(403, {'error': 'Cross-site requests are not allowed.'})

    def _other(self):
        if self._gate():
            self._send(405, {'error': 'That method is not supported.'})

    do_HEAD = do_DELETE = do_PATCH = _other

    # A route that loads, changes and saves the profile runs inside _locked(): the request body is read first, before
    # the lock is taken, so a slow sender never holds it; the profile lock is held from the load to the save; and the
    # reply is built there but sent only after the lock is let go, so a slow reader of one reply never holds up a write
    # on another request. A route that only reads (or waits on a provider) takes no lock.
    _held = None
    _got = None

    def _preread(self):
        if getattr(self, 'headers', None) is not None:
            self._body(MAX_BODY)   # read now and kept for this request (_body), outside the lock

    @contextlib.contextmanager
    def _locked(self, yes=True):
        if not yes or self._held is not None:
            yield
            return
        self._preread()
        self._held = []
        try:
            with PROFILE_LOCK:
                yield
        finally:
            held, self._held = self._held, None
            for args, kw in held:   # the lock is released: now write the reply
                self._reply(*args, **kw)

    def _send(self, *args, **kw):
        if self._held is not None:
            self._held.append((args, kw))
            return
        self._reply(*args, **kw)

    def _reply(self, code, body, ctype='application/json', nonce=None, page=False, headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.split('/')[0] == 'text' or 'json' in ctype or 'svg' in ctype else ''))
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        if ctype != 'application/pdf':
            self.send_header('Content-Security-Policy', csp(nonce or new_nonce(), page))
        try:
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionResetError, BrokenPipeError):
            # the browser went away before the reply was written: one line, no traceback, keep serving
            sys.stderr.write('Shortlist: the client closed the connection before the reply to %s was sent\n' % self.path.split('?')[0])
            self.close_connection = True

    def do_GET(self):
        if not self._gate():
            return
        path = self.path.split('?')[0]
        if path == '/api/health':
            # old_data_folder: the folder from before the rename is in use (no path here: this route needs no token)
            return self._send(200, {'ok': True, 'profile': profile_mod.exists(), 'old_data_folder': bool(paths.data_dir_note())})
        if path == '/api/profile':
            if not profile_mod.exists():
                return self._send(404, {'error': 'no profile yet'})
            try:
                with PROFILE_LOCK:   # the revision of exactly the profile sent
                    data, rev = profile_mod.load(), profile_mod.revision()
                return self._send(200, data, headers={REVISION_HEADER: rev})
            except profile_mod.ProfileError as e:
                return self._send(500, {'error': 'The saved profile file is not valid.', 'errors': e.errors})
        if path == '/api/review-lists':
            return self._send(200, review_lists.load())
        if path == '/api/answer-bullets':
            return self._answer_bullets('view', '')
        if path == '/api/picks':
            return self._picks_list()
        if path == '/api/applications':
            return self._send(200, {'applications': track.listing(), 'archive_after_days': track.archive_after_days()})
        if path == '/api/interviews':
            return self._send(200, {'interviews': interviews.listing()})
        if path == '/api/modules':
            return self._send(200, {'modules': modules.listing()})
        if path == '/api/mail/state':
            return self._mail('state')
        if path == '/api/coach/sessions':
            return self._coach('list', '')
        m = re.match(r'^/api/coach/sessions/([^/]+)$', path)
        if m:
            return self._coach('get', urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/questions/([^/]+)$', path)
        if m:
            return self._coach('study', urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/practice/([^/]+)$', path)
        if m:
            return self._coach('practice', urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)))
        if path == '/api/coach/weak':
            return self._coach('weak', '')
        if path == '/api/postings':
            return self._send(200, [asdict(p) for p in postings.load_all()])
        if path == '/api/settings/sources':
            return self._send(200, postings.get_source_settings())
        if path == '/api/provider':
            return self._send(200, _provider_status())
        m = re.match(r'^/api/postings/(.+)/fit$', path)
        if m:
            return self._fit(urllib.parse.unquote(m.group(1)), 'view')
        m = re.match(r'^/api/postings/(.+)/questions$', path)
        if m:
            return self._questions(urllib.parse.unquote(m.group(1)), 'view')
        if path.startswith('/api/drafts/'):
            return self._draft_get(urllib.parse.unquote(path[len('/api/drafts/'):]))
        if path.startswith('/api/out/'):
            return self._out_get(path[len('/api/out/'):])
        rel = 'index.html' if path in ('/', '') else path.lstrip('/')
        f = (ROOT / 'web' / rel).resolve()
        if (ROOT / 'web') not in f.parents or not f.is_file():
            return self._send(404, {'error': 'not found'})
        data = f.read_bytes()
        nonce, page = new_nonce(), f == ROOT / 'web' / 'index.html'
        if page:
            # on a non-loopback bind the token is never written into the page; the person types it
            if not getattr(self.server, 'non_loopback', False):
                data = data.replace(TOKEN_META, b'<meta name="jobkit-token" content="' + TOKEN.encode('ascii', 'ignore') + b'">', 1)
            # this response's own style nonce: the preview frames (srcdoc, so under this page's policy) carry it
            data = data.replace(NONCE_META, b'<meta name="jobkit-style-nonce" content="' + nonce.encode('ascii') + b'">', 1)
        self._send(200, data, TYPES.get(f.suffix, 'application/octet-stream'), nonce=nonce, page=page)

    def do_PUT(self):
        if not self._gate():
            return
        if self.path.split('?')[0] == '/api/settings/sources':
            return self._put_sources()
        if self.path.split('?')[0] == '/api/provider':
            return self._put_provider()
        if self.path.split('?')[0] == '/api/review-lists':
            body = self._json_body()
            try:
                return self._send(200, review_lists.put(body))
            except review_lists.ReviewError as e:
                return self._send(422, {'error': str(e)})
            except OSError:
                return self._send(500, {'error': 'Could not save the review lists in the data folder.'})
        if self.path.split('?')[0].startswith('/api/drafts/'):
            return self._draft_put(urllib.parse.unquote(self.path.split('?')[0][len('/api/drafts/'):]))
        m = re.match(r'^/api/answers/([^/]+)$', self.path.split('?')[0])
        if m:
            return self._answer_change(urllib.parse.unquote(m.group(1)), 'edit')
        if self.path.split('?')[0] != '/api/profile':
            return self._send(404, {'error': 'not found'})
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            return self._send(413, {'error': 'The request body is missing or too large.'})
        try:
            raw = self.rfile.read(n)
        except OSError:
            return self._send(408, {'error': 'The request body did not arrive in time.'})
        self._got = (self.headers, raw)   # read in full before the lock; never read again under it
        with self._locked():
            return self._put_profile(raw)

    def _put_profile(self, raw):
        # a stale copy: the screen loaded an older revision, so something saved since (an answer, a bullet) would be
        # lost; refused, nothing written, and the screen reloads keeping the person's edits (web/profile.js)
        sent = self.headers.get(REVISION_HEADER)
        now = profile_mod.revision()
        if sent is None:   # a caller that cannot say which copy it saves (an open tab on an older app.js): nothing written
            return self._send(428, {'error': 'This page is out of date, so nothing was saved. Reload the page, then save again.',
                                    'revision_required': True})
        if sent != now:
            return self._send(409, {'error': 'Your profile changed since this page loaded it, so nothing was saved.',
                                    'stale': True, 'revision': now})
        text, ledger, bank = _split_ledger(raw.decode('utf-8', errors='replace'))
        data, errors = profile_mod.parse(text)
        changes = []
        if not errors:
            # the person's own answers get the fit-question routes' checks: the size cap, the deny list, and the
            # saved drafts follow the edit (core/fitq.profile_answers, core/tailor.sync_answer)
            try:
                old = profile_mod.load() if profile_mod.exists() else {}
            except profile_mod.ProfileError:
                old = {}
            data, errors, changes = fitq.profile_answers(old, data)
        if not errors:
            try:
                profile_mod.save(data)
            except (profile_mod.ProfileError, OSError) as e:
                errors = getattr(e, 'errors', None) or [{'path': '', 'message': 'Could not save the profile (%s).' % e}]
        if errors:
            return self._send(422, {'error': 'The profile was not saved. Fix the listed fields and try again.', 'errors': errors})
        why = _save_ledger(ledger)
        if why:
            return self._send(500, {'error': 'The profile was saved, but the claims and deny patterns were not: %s.' % why})
        why = _commit_bank(bank)
        if why:
            return self._send(500, {'error': why})
        if changes:
            try:
                for dpid, d in tailor_mod.all_drafts():
                    nd, changed = d, False
                    for aid, text in changes:
                        nd, ch = tailor_mod.sync_answer(nd, aid, text)
                        changed = changed or ch
                    if changed:
                        tailor_mod.save_draft(nd, dpid)
            except (tailor_mod.TailorError, OSError):
                return self._send(500, {'error': 'The profile was saved, but a saved resume could not be updated to match your answers. Re-tailor it.'})
        self._send(200, {'ok': True, 'revision': profile_mod.revision()})

    def _body(self, limit):
        """The request body (None when missing, too large or not received in time). Read once per request: a later
        call gets the same bytes, so a body read before the profile lock is not read again under it."""
        got = self._got
        if got is not None and got[0] is self.headers:
            return got[1] if got[1] is None or len(got[1]) <= limit else None
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n < 0 or n > limit:
            return None
        try:
            data = self.rfile.read(n)
        except OSError:  # includes the read timeout
            data = None
        self._got = (self.headers, data)
        return data

    def do_POST(self):
        if not self._gate():
            return
        path = self.path.split('?')[0]
        if path in ('/api/import-history/preview', '/api/import-history/apply'):
            body = self._json_body()
            if not isinstance(body, dict):
                return self._send(400, {'error': 'Expected a JSON object.'})
            try:
                if path.endswith('/preview'):
                    result = import_history.preview(body.get('files'))
                else:
                    result = import_history.apply(body.get('files'), body.get('token'))
                    if result.get('over_cap'):   # kept in the data folder, so a reload still lists what to shorten
                        review_lists.add('over_cap', result['over_cap'])
            except ValueError as exc:
                return self._send(400, {'error': str(exc)})
            except (OSError, profile_mod.ProfileError):
                return self._send(500, {'error': 'Check the local data folder and saved profile.'})
            return self._send(200, result)
        if path == '/api/common-gaps':
            return self._common_gaps()
        if path == '/api/role-family':
            self._json_body()
            prof = self._picks_profile()
            if prof is not None:
                self._send(200, {'inferred': match._infer_function(prof)})
            return
        if path == '/api/resume-preview':
            return self._resume_preview()
        if path == '/api/onboarding/extract':
            return self._extract()
        if path == '/api/onboarding/confirm':
            return self._confirm()
        if path.startswith('/api/picks/'):
            return self._picks_act(path)
        if path.startswith('/api/applications/'):
            return self._applications_act(path)
        if path in ('/api/mail/folder', '/api/mail/scan', '/api/mail/dismiss'):
            return self._mail(path.rsplit('/', 1)[1])
        m = re.match(r'^/api/modules/([^/]+)/(confirm-text|enable|disable)$', path)
        if m:
            return self._modules(urllib.parse.unquote(m.group(1)), m.group(2))
        m = re.match(r'^/api/postings/(.+)/coach-sessions$', path)
        if m:
            return self._coach('new', urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/delete$', path)
        if m:
            return self._coach('delete', urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/concepts$', path)
        if m:
            return self._coach('drill', urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/questions/([^/]+)/(notes|story)$', path)
        if m:
            return self._coach(m.group(3), urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/kb$', path)
        if m:   # "Save to my knowledge base": a practice answer or a debrief note, the person's own words only
            return self._coach_kb(urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/practice$', path)
        if m:
            return self._coach('start', urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/coach/sessions/([^/]+)/practice/([^/]+)/(answer|finish)$', path)
        if m:
            return self._coach(m.group(3), urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)))
        m = re.match(r'^/api/postings/(.+)/interviews$', path)
        if m:
            return self._interviews('add', urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/interviews/([^/]+)(/delete)?$', path)
        if m:
            return self._interviews('delete' if m.group(2) else 'edit', urllib.parse.unquote(m.group(1)))
        if path == '/api/kb/questions':
            return self._kb_questions()
        m = re.match(r'^/api/answers/([^/]+)/(bullet-draft|bullet|project-draft|project)$', path)
        if m:
            return self._answer_bullets(m.group(2), urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/answer-bullets/([^/]+)/undo$', path)
        if m:
            return self._answer_bullets('undo', urllib.parse.unquote(m.group(1)))
        m = re.match(r'^/api/postings/(.+)/fit/(answer|confirm|undo|draft)$', path)
        if m:
            return self._fit(urllib.parse.unquote(m.group(1)), m.group(2))
        m = re.match(r'^/api/postings/(.+)/questions(/skip|/undo|/use|/anyway)?$', path)
        if m:
            return self._questions(urllib.parse.unquote(m.group(1)), (m.group(2) or '/answer')[1:])
        m = re.match(r'^/api/answers/([^/]+)/delete$', path)
        if m:
            return self._answer_change(urllib.parse.unquote(m.group(1)), 'delete')
        m = re.match(r'^/api/(postings|drafts)/(.+)/(tailor|export|export-untailored|export-cover)$', path)
        if m and (m.group(1), m.group(3)) in (('postings', 'tailor'), ('postings', 'export-untailored'), ('drafts', 'export'), ('drafts', 'export-cover')):
            return getattr(self, '_' + m.group(3).replace('-', '_'))(urllib.parse.unquote(m.group(2)))
        if path in ('/api/postings/paste', '/api/postings/url', '/api/sources/refresh'):
            return self._postings(path)
        if path == '/api/provider/detect':
            return self._send(200, {'clis': harness.detect()})
        if path == '/api/provider/test':
            return self._send(*harness.test_connection())
        self._send(404, {'error': 'not found'})

    def _picks_profile(self):
        """The saved profile, or None after sending the error reply."""
        if not profile_mod.exists():
            self._send(409, {'error': 'There is no profile yet. Finish onboarding first.'})
            return None
        try:
            return profile_mod.load()
        except profile_mod.ProfileError:
            self._send(500, {'error': 'The saved profile file is not valid.'})
            return None

    def _picks_list(self):
        prof = self._picks_profile()
        if prof is None:
            return
        q = self.path.partition('?')[2]
        inc = any(kv in ('include_skipped=1', 'include_skipped=true') for kv in q.split('&'))
        excluded = {'dismissed', 'closed', 'rejected', 'applied', 'interviewing', 'withdrawn', 'offer'}
        records = track._load()
        stored = [asdict(p) for p in postings.load_all()
                  if p.origin != 'import' and records.get(p.id, {}).get('status') not in excluded]
        # the ranked rows come from the cache in the data folder; ranking runs only when what it reads has changed
        fp = rankcache.fingerprint(prof, stored)
        rows, ranked_at, stale, progress = rankcache.get(fp, len(stored), lambda job: _ranked_rows(prof, stored, job))
        # pick state is never part of the cache: it is merged here, so Pick, Skip and Restore never cause a ranking
        # During a background refresh the cache can still contain newly excluded rows.
        eligible = {p['id'] for p in stored}
        state = picks.list_state()
        out = [dict(r, state=state.get(r['posting_id'], 'new')) for r in rows
               if r['posting_id'] in eligible and (inc or state.get(r['posting_id']) != picks.SKIPPED)]
        reply = {'picks': out, 'ranked_at': ranked_at, 'stale': stale}
        if progress:
            reply['progress'] = progress
        self._send(200, reply)

    def _picks_act(self, path):
        parts = path.split('/')  # '', api, picks, <id>, <action>
        if len(parts) != 5 or parts[4] not in ('pick', 'skip', 'unskip'):
            return self._send(404, {'error': 'not found'})
        pid = urllib.parse.unquote(parts[3])
        if pid not in {p.id for p in postings.load_all()}:
            return self._send(404, {'error': 'No posting with that id.'})
        st = getattr(picks, parts[4])(pid)
        if parts[4] == 'pick':
            track.mark_picked(pid)
        self._send(200, {'ok': True, 'id': pid, 'state': st or 'new'})

    def _applications_act(self, path):
        parts = path.split('/')  # '', api, applications, <id>, <action>
        if len(parts) != 5 or parts[4] not in ('status', 'note', 'follow-up'):
            return self._send(404, {'error': 'not found'})
        pid = urllib.parse.unquote(parts[3])
        body = self._json_body()
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            if parts[4] == 'status':
                rec = track.set_status(pid, body.get('status'), body.get('applied_on'), body.get('note'),
                                       body.get('resume'), body.get('cover'))
            elif parts[4] == 'note':
                rec = track.set_note(pid, body.get('notes') if 'notes' in body else body.get('note'))
            else:
                rec = track.set_follow_up(pid, body.get('follow_up_on'))
        except track.TrackError as e:
            return self._send(e.code, {'error': str(e)})
        self._send(200, {'ok': True, 'id': pid, 'status': rec['status']})

    def _interviews(self, action, ident):
        body = self._json_body()
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            if action == 'add':
                res = interviews.add_round(ident, body)
                return self._send(200, dict(res, ok=True))
            if action == 'edit':
                return self._send(200, {'ok': True, 'round': interviews.edit_round(ident, body)})
            interviews.delete_round(ident)
        except interviews.InterviewError as e:
            return self._send(e.code, {'error': str(e)})
        self._send(200, {'ok': True, 'id': ident})

    def _modules(self, ident, action):
        body = self._json_body()
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            if action == 'confirm-text':
                modules._check(ident)
                return self._send(200, modules.start_confirm(ident))
            if action == 'enable':
                return self._send(200, {'ok': True, 'module': modules.enable(ident, body.get('nonce'), body.get('understood'))})
            res = modules.disable(ident)
            if ident == mailtriage.MODULE:
                mailtriage.forget_scan()
            return self._send(200, {'ok': True, 'module': res})
        except modules.ModuleError as e:
            return self._send(e.code, {'error': str(e)})

    def _coach(self, action, ident, qid=''):
        body = self._json_body() if action in ('new', 'delete', 'drill', 'notes', 'story', 'start', 'answer', 'finish') else {}
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            if action == 'list':
                return self._send(200, {'sessions': coach.list_sessions()})
            if action == 'get':
                return self._send(200, {'session': coach.get_session(ident)})
            if action == 'new':
                return self._send(200, {'ok': True, 'session': coach.new_session(ident, body)})
            if action == 'study':
                return self._send(200, {'study': coach.study_question(ident, qid)})
            if action == 'notes':
                return self._send(200, {'ok': True, 'notes': coach.save_notes(ident, qid, body)})
            if action == 'story':
                return self._send(200, {'ok': True, 'study': coach.make_story(ident, qid)})
            if action == 'drill':
                return self._send(200, {'ok': True, 'drill': coach.drill_concept(ident, body)})
            if action == 'practice':
                page = coach.practice_page(ident, qid)
                try:
                    prof = profile_mod.load() if profile_mod.exists() else profile_mod.empty_profile()
                except profile_mod.ProfileError:
                    prof = profile_mod.empty_profile()
                page['kb'] = coach_kb.status(prof, ident)   # what was saved to the knowledge base from this session
                return self._send(200, {'practice': page})
            if action == 'weak':
                return self._send(200, {'weak': coach.weak_concepts()})
            if action == 'start':
                return self._send(200, {'ok': True, 'run': coach.start_practice(ident, body)})
            if action == 'answer':
                return self._send(200, {'ok': True, 'run': coach.practice_answer(ident, qid, body)})
            if action == 'finish':
                return self._send(200, {'ok': True, 'run': coach.finish_practice(ident, qid)})
            coach.delete_session(ident)
            return self._send(200, {'ok': True, 'id': ident})
        except modules.ModuleOff as e:
            return self._send(409, {'error': str(e), 'enabled': False})
        except coach.CoachError as e:
            return self._send(e.code, {'error': str(e)})
        except OSError:
            return self._send(500, {'error': 'The prep session could not be read or saved. Check the data folder.'})

    def _coach_kb(self, sid):
        with self._locked():
            return self._coach_kb_in(sid)

    def _coach_kb_in(self, sid):
        prof = self._picks_profile()
        if prof is None:
            return
        body = self._json_body()
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            out, saved, new = coach_kb.act(prof, sid, body)
            if saved is not None:
                out['places'] = answer_bullets.places(new)
            return self._send(200, out)
        except modules.ModuleOff as e:
            return self._send(409, {'error': str(e), 'enabled': False})
        except coach_kb.CoachKbError as e:
            return self._send(e.code, {'error': str(e)})
        except coach.CoachError as e:
            return self._send(e.code, {'error': str(e)})
        except OSError:
            return self._send(500, {'error': 'Could not save to your knowledge base. Check the data folder.'})

    def _mail(self, action):
        body = self._json_body() if action != 'state' else {}
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            if action == 'state':
                return self._send(200, mailtriage.state())
            if action == 'folder':
                return self._send(200, mailtriage.set_folder(body.get('path')))
            if action == 'scan':
                return self._send(200, mailtriage.scan())
            return self._send(200, mailtriage.dismiss(body.get('message_ref')))
        except modules.ModuleOff as e:
            return self._send(409, {'error': str(e), 'enabled': False})
        except mailtriage.MailError as e:
            return self._send(e.code, {'error': str(e)})

    def _json_body(self):
        body = self._body(MAX_BODY)
        try:
            obj = json.loads(body.decode('utf-8')) if body else {}
        except (ValueError, UnicodeError, RecursionError):
            return None
        return obj

    def _put_sources(self):
        obj = self._json_body()
        ok, err = postings.put_source_settings(obj)
        if not ok:
            return self._send(422, {'error': err})
        self._send(200, postings.get_source_settings())

    def _postings(self, path):
        obj = self._json_body()
        if not isinstance(obj, dict):
            return self._send(422, {'error': 'The request body must be a JSON object.'})
        if path == '/api/sources/refresh':
            return self._send(200, {'sources': postings.refresh(search=obj.get('search'))})
        if path == '/api/postings/paste':
            try:
                p = postings.add_from_text(obj.get('text'), obj.get('title'), obj.get('company'))
            except ValueError as e:
                return self._send(422, {'error': str(e)})
            return self._send(200, {'ok': True, 'posting': asdict(postings.display_posting(p))})
        r = postings.add_from_url(str(obj.get('url') or ''))
        if not r.ok:
            return self._send(200, {'ok': False, 'message': r.message})
        self._send(200, {'ok': True, 'duplicate': r.duplicate, 'posting': asdict(postings.display_posting(r.posting))})

    # ---- provider, tailor, drafts, export ---------------------------------

    def _put_provider(self):
        obj = self._json_body()
        if not isinstance(obj, dict):
            return self._send(422, {'error': 'The request body must be a JSON object.'})
        if any(k in obj for k in ('key', 'api_key', 'apikey', 'token', 'secret')):
            return self._send(422, {'error': 'Keys are read from the environment only. Remove the key field and set ANTHROPIC_API_KEY or OPENAI_API_KEY there.'})
        kind = obj.get('kind') or ('command' if ('argv' in obj or 'command' in obj) else '')
        path = provider_mod.provider_path()
        if kind == 'off':
            if path.exists():
                path.unlink()
            return self._send(200, _provider_status())
        if kind == 'command':
            argv = obj.get('argv', obj.get('command'))
            try:
                provider_mod.check_argv(argv)
            except provider_mod.ProviderConfigError as e:
                return self._send(422, {'error': str(e)})
            _write_json(path, {'kind': 'command', 'argv': argv})
        elif kind == 'api':
            api, base, model = obj.get('api'), str(obj.get('base_url') or ''), str(obj.get('model') or '')
            if api not in ('anthropic', 'openai'):
                return self._send(422, {'error': 'The api setting must be "anthropic" or "openai".'})
            bad = provider_mod.check_base_url(base)
            if bad:
                return self._send(422, {'error': bad})
            if not model.strip():
                return self._send(422, {'error': 'The provider model name is not set.'})
            _write_json(path, {'kind': 'api', 'api': api, 'base_url': base, 'model': model.strip()})
        else:
            return self._send(422, {'error': 'Set a command (a list of arguments), an api, or kind "off".'})
        self._send(200, _provider_status())

    def _need_profile_posting(self, pid):
        """(profile, posting dict) or None after sending the error reply."""
        prof = self._picks_profile()
        if prof is None:
            return None
        prof = profile_mod.restore_titles(prof)   # tailoring and export see each role's real title, never as a bullet
        sp = next((p for p in postings.load_all() if p.id == pid), None)
        if sp is None:
            self._send(404, {'error': 'No posting with that id.'})
            return None
        return prof, asdict(sp)

    def _fit(self, pid, action):
        with self._locked(action not in ('view', 'draft')):
            return self._fit_in(pid, action)

    def _fit_in(self, pid, action):
        got = self._need_profile_posting(pid)
        if got is None:
            return
        prof, posting = got
        posting['posting_id'] = pid
        try:
            if action == 'view':
                return self._send(200, fit.view(prof, posting, pid))
            body = self._json_body()
            if not isinstance(body, dict):
                return self._send(400, {'error': 'The request body must be a JSON object.'})
            rid = body.get('row_id')
            if not isinstance(rid, str):
                return self._send(422, {'error': 'row_id is required.'})
            if action == 'answer':
                return self._send(200, fit.answer(prof, posting, rid, body.get('answer'), body.get('evidence', ''), pid))
            if action == 'undo':   # reopen a declined question, once
                return self._send(200, fit.undo(prof, posting, rid, pid))
            if action == 'draft':   # "Make this a bullet": the proposed wording, nothing saved
                prop = next((p for p in fit.view(prof, posting, pid)['proposals'] if p['row_id'] == rid), None)
                if prop is None or prop['kind'] != 'bullet':
                    return self._send(409, {'error': 'There is no yes answer waiting to become a bullet for that row.'})
                ev = fit._load().get(pid, {}).get('answers', {}).get(rid, {}).get('evidence') or prop['text']
                return self._send(200, answer_bullets.draft(prof, rid, _bullet_provider(),
                                                            answer={'text': ev, 'role': prop['role_id']}))
            added, new = fit.confirm(prof, posting, rid, body.get('text'), body.get('role_id'), pid, body.get('skill'))
            out = fit.view(new, posting, pid)
            out['added'] = added
            self._send(200, out)
        except fit.FitError as e:
            self._send(e.code, {'error': str(e)})
        except OSError:
            self._send(500, {'error': 'Could not save the fit answers.'})

    # ---- fit questions: gaps on a pick, answered in the person's own words (core/fitq.py) ----------------
    # Everything here reads and writes only the data folder (profile.json, fit.json, drafts/); no provider and no
    # network. The draft is re-made locally: the answer is placed word for word and the page is re-fitted.

    def _common_gaps(self):
        with self._locked():
            return self._common_gaps_in()

    def _common_gaps_in(self):
        prof = self._picks_profile()
        if prof is None:
            return
        body = self._json_body()
        ids = body.get('ids') if isinstance(body, dict) else None
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return self._send(422, {'error': 'Expected a list of posting ids.'})
        if body.get('action') == 'bank':
            offset = body.get('offset', 0)
            if type(offset) is not int or offset < 0:
                return self._send(422, {'error': 'Invalid bullet bank offset.'})
            return self._send(200, bullet_bank.page(offset))
        wanted, state = set(ids), picks.list_state()
        jobs = [asdict(p) for p in postings.load_all() if p.id in wanted and state.get(p.id) != picks.SKIPPED]
        try:
            out = fitq.common(prof, jobs, body)
            if isinstance(out, dict) and 'profile' in out:   # it saved the profile: the Profile copy's new revision
                out['revision'] = profile_mod.revision()
            return self._send(200, out)
        except fitq.QuestionError as e:
            return self._send(e.code, {'error': str(e)})

    def _questions_view(self, prof, posting, pid):
        labels = _labels(prof)
        roles = [{'id': r['id'], 'label': labels.get(r['id'], r['id'])} for r in prof.get('roles') or []]
        # answered_before and skipped: the questions not asked as new because a similar one was answered or declined
        # before (core/similar.py); the person decides, and the counts are shown
        v = fitq.view(prof, posting, pid)
        return {'posting_id': pid, 'questions': v['questions'], 'answers': _answers_list(prof), 'roles': roles,
                'declined': v['declined'], 'answered_before': v['answered_before'], 'skipped': v['skipped'],
                'max_text': fitq.MAX_TEXT, 'places': answer_bullets.places(prof)}

    def _answer_bullets(self, action, ident):
        """Answers are evidence; a bullet is what the person confirms from one (core/answer_bullets.py).
        view: What was added, the answers waiting and the notice. bullet-draft: the proposed wording (with a provider
        set it may be tightened, and falls back to the answer's own words if the fact guard fails). bullet: confirm.
        undo: take a confirmed bullet off; the answer stays."""
        with self._locked(action not in ('view', 'bullet-draft', 'project-draft')):
            return self._answer_bullets_in(action, ident)

    def _answer_bullets_in(self, action, ident):
        prof = self._picks_profile()
        if prof is None:
            return
        body = self._json_body() if action != 'view' else {}
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            if action == 'bullet-draft':
                return self._send(200, answer_bullets.draft(prof, ident, _bullet_provider()))
            if action == 'bullet':
                bid, prof = answer_bullets.confirm(prof, ident, body.get('text'), body.get('entry_id') or '')
                return self._send(200, dict(answer_bullets.view(prof), bullet_id=bid, answers=_answers_list(prof)))
            if action == 'project-draft':   # "Make this a project": name, dates and one bullet, nothing saved
                return self._send(200, answer_bullets.project_draft(prof, ident, _bullet_provider()))
            if action == 'project':
                bid, prof = answer_bullets.confirm_project(prof, ident, body.get('name'), body.get('start'),
                                                           body.get('end'), body.get('text'))
                return self._send(200, dict(answer_bullets.view(prof), bullet_id=bid, answers=_answers_list(prof)))
            note = ''
            if action == 'undo':
                prof, note = answer_bullets.undo_note(prof, ident)
            self._send(200, dict(answer_bullets.view(prof), answers=_answers_list(prof), note=note))
        except answer_bullets.BulletError as e:
            self._send(e.code, {'error': str(e)})
        except OSError:
            self._send(500, {'error': 'Could not save the change.'})

    def _kb_questions(self):
        """Build your knowledge base (core/kb_questions.py): questions from the person's own profile, outside any
        posting, opened only from the Profile screen. A saved answer is evidence; the reply offers "Make this a
        bullet" for a job or project, or "Make this a project" for something else."""
        with self._locked():
            return self._kb_questions_in()

    def _kb_questions_in(self):
        prof = self._picks_profile()
        if prof is None:
            return
        body = self._json_body()
        if not isinstance(body, dict):
            return self._send(400, {'error': 'The request body must be a JSON object.'})
        try:
            if body.get('action', 'view') == 'view':
                out, saved, new = kb_questions.view(prof), None, prof
            else:
                out, saved, new = kb_questions.act(prof, body)
            out['places'] = answer_bullets.places(new)
            if saved is not None:
                out['saved'] = saved
                out['make'] = 'bullet' if answer_bullets.target(new, saved) else 'project'
            self._send(200, out)
        except kb_questions.KbError as e:
            self._send(e.code, {'error': str(e)})
        except OSError:
            self._send(500, {'error': 'Could not save your answer.'})

    def _design_measure(self, prof):
        opts = resume_design.design()
        # content is chosen at the tightest spacing in the bands: trim cuts only what no spacing step can hold, and
        # fill adds what the loosest step could not use; the export then fits the spacing (core/page_fit.py)
        tight = dict(style=opts['style'], rgb=opts.get('rgb', ''), fit=page_fit.knobs(-1, opts.get('exact_size')))
        measure = tailor_mod.measured(prof, options=tight)

        def count(draft):
            try:
                return measure(draft)
            except tailor_mod.MeasureError:
                if render_resume.find_browser():
                    raise
                doc = tailor_mod.render(draft, prof, options=opts)
                return resume_preview.estimated_count(doc, opts['style'])
        return count

    def _refit(self, d, prof):
        tpl = render_resume.DEFAULT_TEMPLATE
        return tailor_mod.trim_to_pages(d, d.max_pages or 2, pages=self._design_measure(prof), profile=prof, template=tpl)

    def _questions(self, pid, action):
        with self._locked(action != 'view'):
            return self._questions_in(pid, action)

    def _questions_in(self, pid, action):
        got = self._need_profile_posting(pid)
        if got is None:
            return
        prof, posting = got
        posting['posting_id'] = pid
        try:
            if action == 'view':
                return self._send(200, self._questions_view(prof, posting, pid))
            body = self._json_body()
            if not isinstance(body, dict) or not isinstance(body.get('row_id'), str):
                return self._send(422, {'error': 'row_id is required.'})
            if action == 'skip':   # a skip, or exit "never": "I have never done that"
                fitq.skip(prof, posting, pid, body['row_id'], body.get('exit'))
                return self._send(200, self._questions_view(prof, posting, pid))
            if action == 'undo':   # reopen a declined question, once
                fitq.undo(prof, posting, pid, body['row_id'])
                return self._send(200, self._questions_view(prof, posting, pid))
            if action == 'use':   # "Use that answer": the similar answer counts here too, linked, never copied
                new = fitq.use_answer(prof, posting, pid, body['row_id'], body.get('answer_id'))
                return self._send(200, dict(self._questions_view(new, posting, pid), linked=body.get('answer_id')))
            if action == 'anyway':   # "Answer anyway": asked as usual
                fitq.answer_anyway(prof, posting, pid, body['row_id'])
                return self._send(200, self._questions_view(prof, posting, pid))
            # role_confirmed: the person changed the job selector or pressed "Yes, at <role>"; the app's preselection
            # alone is not their answer
            entry, new = fitq.save_answer(prof, posting, pid, body['row_id'], body.get('text'), body.get('role'),
                                          body.get('exit'), body.get('role_confirmed') is True)
            out = self._questions_view(new, posting, pid)
            if entry is None:   # thin: the one follow-up is open, nothing is saved to the profile yet
                return self._send(200, out)
            out['saved'] = entry
            # an answer is evidence: it counts toward the fit now, and reaches the resume only as a bullet the person
            # confirms ("Make this a bullet", core/answer_bullets.py); the draft is not changed here
            out['bullet'] = answer_bullets.draft(new, entry['id'])
            self._send(200, out)
        except fitq.QuestionError as e:
            self._send(e.code, {'error': str(e)})
        except tailor_mod.TailorError as e:
            self._send(500, {'error': str(e)})
        except OSError:
            self._send(500, {'error': 'Could not save your answer.'})

    def _answer_change(self, aid, action):
        with self._locked():
            return self._answer_change_in(aid, action)

    def _answer_change_in(self, aid, action):
        prof = self._picks_profile()
        if prof is None:
            return
        body = self._json_body() if action == 'edit' else {}
        if not isinstance(body, dict):
            return self._send(422, {'error': 'The request body must be a JSON object.'})
        try:
            before = next((a for a in prof.get('answers') or [] if a.get('id') == aid), None)
            if action == 'edit':
                _old, entry, new = fitq.edit_answer(prof, aid, body.get('text'), body.get('role'))
                moved = before is not None and (before.get('role') or '') != (entry.get('role') or '')
            else:
                new, entry, moved = fitq.delete_answer(prof, aid), None, True
            for dpid, d in tailor_mod.all_drafts():   # a draft made before answers became evidence follows the edit
                nd, changed = tailor_mod.sync_answer(d, aid, None if moved else entry['text'])
                if changed:
                    tailor_mod.save_draft(nd, dpid)
            self._send(200, {'ok': True, 'answer': entry, 'answers': _answers_list(new)})
        except fitq.QuestionError as e:
            self._send(e.code, {'error': str(e)})
        except OSError:
            self._send(500, {'error': 'Could not save the change.'})

    def _draft_dict(self, d, prof):
        d = tailor_mod.without_evidence(d, prof)   # the draft as it prints: a line resting on an answer is listed as trimmed
        out = d.to_dict()
        out['labels'] = _labels(prof)
        out['report'] = tailor_mod.report(d, prof)
        out['headlines'] = [{'id': h['id'], 'text': h['text']} for h in prof.get('headlines') or []]
        return out

    def _draft_reply(self, d, prof, code=200):
        # with what is not on the page and what is worded differently, shown before export
        self._send(code, self._draft_dict(d, prof))

    def _tailor(self, pid):
        got = self._need_profile_posting(pid)
        if got is None:
            return
        prof, posting = got
        try:
            prov = provider_mod.load()
        except provider_mod.ProviderConfigError as e:
            return self._send(409, {'error': str(e), 'hint': 'Open the Provider settings and fix it.', 'settings': 'provider'})
        if prov is None:
            return _no_provider(self)
        body = self._json_body()
        pages = 3 if isinstance(body, dict) and body.get('max_pages') == 3 else 2   # a third page only when allowed
        try:
            d = tailor_mod.tailor(prof, posting, prov)
            d.max_pages = pages
            d = tailor_mod.fill_to_target(d, prof, pages, self._design_measure(prof))
            tailor_mod.save_draft(d, pid)
            resume_design.record_use(pid)
        except provider_mod.ProviderOff:
            return _no_provider(self)
        except (tailor_mod.TailorError, render_resume.RenderError) as e:
            return self._send(502, {'error': str(e)})
        except OSError:
            return self._send(502, {'error': 'The provider command could not be started or the draft could not be saved.'})
        d.posting_id = pid
        self._draft_reply(d, prof)

    def _draft_get(self, pid):
        prof = self._picks_profile()
        if prof is None:
            return
        try:
            d = tailor_mod.load_draft(pid)
        except tailor_mod.TailorError as e:
            return self._send(500, {'error': str(e)})
        if d is None:
            return self._send(404, {'error': 'There is no draft for that posting yet.'})
        self._draft_reply(d, prof)

    def _draft_put(self, pid):
        prof = self._picks_profile()
        if prof is None:
            return
        obj = self._json_body()
        if not isinstance(obj, dict):
            return self._send(422, {'error': 'The request body must be a JSON object.'})
        try:
            old = tailor_mod.load_draft(pid)
        except tailor_mod.TailorError as e:
            return self._send(500, {'error': str(e)})
        if old is None:
            return self._send(404, {'error': 'There is no draft for that posting yet.'})
        keep = ('rejected', 'ask', 'trimmed', 'notice', 'posting_id', 'headline', 'max_pages', 'added', 'projects_cut')
        merged = old.to_dict()
        for k in merged:
            if k not in keep and k in obj:
                merged[k] = obj[k]
        want = obj.get('headline')
        want = want.get('id') if isinstance(want, dict) else want
        pick = next((h for h in prof.get('headlines') or [] if h.get('id') == want), None)
        if pick is not None:   # only one of the person's own headlines, by id; the text always comes from the profile
            merged['headline'] = {'id': pick['id'], 'text': pick['text'].strip(), 'cites': [pick['id']]}
        try:
            new = tailor_mod.Draft.from_dict(merged)
            roles = {r['id'] for r in prof.get('roles') or []}
            if not all(isinstance(r, dict) and r.get('role_id') in roles and isinstance(r.get('bullets'), list)
                       and all(isinstance(b, dict) and isinstance(b.get('text'), str) for b in r['bullets'])
                       for r in new.roles):
                raise tailor_mod.TailorError('A role in the draft is not in the profile.')
            if not isinstance(new.summary.get('text', ''), str):
                raise tailor_mod.TailorError('The summary must be text.')
        except tailor_mod.TailorError as e:
            return self._send(422, {'error': str(e)})
        idx, vocab = tailor_mod._item_index(prof), tailor_mod._vocab(prof)
        posting = next((asdict(p) for p in postings.load_all() if p.id == pid), {})
        old_texts = {t for _s, _l, t, _c in _draft_lines(old)}
        for i, c in enumerate(new.cover):
            if i >= len(old.cover) or c.get('text') != old.cover[i].get('text'):
                c['sentences'] = [{'text': c.get('text') or '', 'cites': c.get('cites') or []}]
        for _sec, label, text, cites in _draft_lines(new):
            if _sec == 'summary' and not text:
                continue
            if not isinstance(cites, list) or not text.strip():
                return self._send(422, {'error': 'The line in %s is empty or has no cites. Delete it instead.' % label})
            bad = [c for c in cites if c not in idx]
            if bad:
                return self._send(422, {'error': 'The line in %s cites an id that is not in your profile (%s): "%s"' % (label, ', '.join(map(str, bad)), text[:80])})
            if text not in old_texts:
                why = tailor_mod.check_line(text, cites, prof, idx, vocab, posting)
                if why:
                    return self._send(422, {'error': 'The edited line in %s was not saved because %s: "%s"' % (label, why, text[:80])})
        for k in ('skills', 'education'):
            kind = 'skill' if k == 'skills' else 'education'
            if not all(isinstance(x, str) and x in idx and idx[x]['kind'] == kind for x in getattr(new, k)):
                return self._send(422, {'error': 'The %s list holds an id that is not in your profile.' % k})
        tailor_mod.save_draft(new, pid)
        self._draft_reply(new, prof)

    def _resume_options(self, body):
        if not isinstance(body, dict):
            raise ValueError('Expected a JSON object.')
        if 'template' in body and not isinstance(body['template'], str):
            raise ValueError('Use a template name or a versioned style.')
        if 'preset' in body:
            name = body['preset']
            if not isinstance(name, str) or name not in resume_style.PRESETS or 'style' in body or 'rgb' in body:
                raise ValueError('Choose a built-in design or a custom style.')
            return {'style': resume_style.PRESETS[name]}
        if 'style' not in body:
            if 'rgb' in body:
                raise ValueError('Choose a template for the picture.')
            return None
        style = resume_style.loads(body['style'])
        rgb = body.get('rgb', '')
        if rgb != '':
            if style['image'] == 'off':
                raise ValueError('Enable the picture slot first.')
            resume_style.picture(rgb)
        return {'style': style, 'rgb': rgb}

    def _resume_preview(self):
        body = self._json_body()
        if not isinstance(body, dict) or not isinstance(body.get('posting', ''), str):
            return self._send(422, {'error': 'Expected a profile or posting preview.'})
        pid = body.get('posting')
        sample = False
        try:
            saved = resume_design.design()
            if body.get('design_only'):
                name = next((k for k, v in resume_style.PRESETS.items() if v == saved['style']), 'Custom')
                return self._send(200, {'name': name})
            if pid:
                got = self._need_profile_posting(pid)
                if got is None:
                    return
                prof, posting = got
            else:
                sample = not profile_mod.exists()
                prof = json.loads((ROOT / 'fixtures/robin-profile.json').read_text()) if sample else self._picks_profile()
                if prof is None:
                    return
                prof, posting = profile_mod.restore_titles(prof), {}
            opts = dict(self._resume_options(body) or saved)
            exact = body.get('exact_size', saved.get('exact_size', False))
            if not isinstance(exact, bool):
                raise ValueError('Exact size is on or off.')
            opts.pop('exact_size', None)
            if exact:
                opts['exact_size'] = True
            cover = body.get('cover_layout', saved['cover_layout'])
            if cover not in render_cover.templates():
                raise ValueError('Choose a cover layout.')
            draft = tailor_mod.load_draft(pid) if pid and body.get('draft') else None
            if body.get('draft') and draft is None:
                raise ValueError('Save the draft before previewing it.')
            shown = _checked_resume(prof, posting, draft)
            limit = draft.max_pages if draft else 2
            fitted = None
            if render_resume.find_browser():
                # the same rule as the export: measured on the PDF, spacing first, then content (core/page_fit.py)
                fitted = page_fit.fit_resume(prof, opts, limit, draft, posting.get('description', ''), shown=shown)
                doc, pages = fitted.doc, fitted.layout.count()
            else:
                doc = render_resume.render_html(shown, options=opts)
                pages = resume_preview.estimated_count(doc, opts['style'])
                if pages > limit:
                    base = draft or tailor_mod.whole_draft(prof, posting.get('description', ''))

                    def count(d):
                        return resume_preview.estimated_count(tailor_mod.render(d, prof, options=opts), opts['style'])

                    cut, _, pages = tailor_mod.fit_export(base, prof, limit, count)
                    doc = tailor_mod.render(cut, prof, options=opts)
            data = resume_preview.paged(doc, opts['style'], PREVIEW_NONCE_SLOT, pages)
            if fitted is not None:
                data['fit'] = fitted.report()
            latest = None
            if not sample and not body.get('style'):
                for file in sorted(paths.drafts_dir().glob('*.json'), key=lambda f: f.stat().st_mtime_ns, reverse=True):
                    try:
                        latest = tailor_mod.Draft.from_dict(json.loads(file.read_text('utf-8'))).posting_id
                    except (ValueError, tailor_mod.TailorError):
                        continue
                    if latest:
                        break
            data.update(style=opts['style'], rgb=opts.get('rgb', ''), exact_size=bool(opts.get('exact_size')),
                        presets=resume_style.PRESETS,
                        sample=sample, cover_layout=cover, covers=render_cover.templates(),
                        latest=latest)
            if body.get('save') is True:
                resume_design.design(dict(opts, cover_layout=cover))
        except (ValueError, tailor_mod.TailorError, tailor_mod.TooLong, tailor_mod.MeasureError, render_resume.RenderError) as e:
            return self._send(422, {'error': str(e)})
        except OSError:
            return self._send(500, {'error': 'Could not read or save the resume design.'})
        self._send(200, data)

    def _resume_export(self, prof, posting, draft=None, pid=None):
        self._json_body()  # consume legacy options, always use Settings
        try:
            opts = resume_design.design()
            if opts['style'] == resume_style.PLAIN:
                opts['template_name'] = render_resume.DEFAULT_TEMPLATE
            shown = _checked_resume(prof, posting, draft)
        except ValueError as e:
            return self._send(422, {'error': str(e)})
        self._export_result(prof, shown, render_resume.DEFAULT_TEMPLATE, posting.get('description', ''),
                            draft.max_pages if draft else 2, draft, pid, opts)

    def _export_result(self, prof, shown, tpl, posting_text, max_pages=2, draft=None, pid=None, opts=None):
        """shown: the profile-shaped dict that is rendered (the whole profile, or a draft's choice of it); draft: the
        tailored draft it came from (None for the whole profile). The file is never over max_pages: an export over the
        limit is cut by the trim order, measured in this layout, and further by the hard cuts: refused only when nothing is left to cut."""
        name = ats_check.upload_name(prof)
        out_dir, rel = _out_target(pid, name)
        # Keep unmeasured files out of the download route, including on measurement failure.
        with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix='.export-') as folder:
            pdf = Path(folder) / name
            cuts, before = [], None
            fitted, cut, base = None, None, None
            try:
                if opts and opts.get('style') and render_resume.find_browser():
                    # render, measure the PDF, fit the spacing in its bands, and only then cut (core/page_fit.py)
                    try:
                        fitted = page_fit.fit_resume(prof, opts, max_pages, draft, posting_text, shown=shown)
                    except tailor_mod.TooLong as e:
                        return self._send(422, {'error': str(e), 'pages': getattr(e, 'pages', None), 'max_pages': max_pages})
                    except tailor_mod.MeasureError as e:
                        raise render_resume.RenderError(str(e))
                    shown, cut, base = fitted.shown, fitted.cut, fitted.base
                    pdf.write_bytes(fitted.layout.pdf)   # the very print that was measured
                    pages = render_resume.page_count(pdf)
                    while pages > max_pages:
                        # never a file over the limit: one more cut of the same order, measured again
                        nxt = tailor_mod.cut_one_more(cut, base, max_pages, prof) if cut is not None else None
                        if nxt is None:
                            return self._send(422, {'error': 'The file came out at %d pages, over the limit of %d, so it was not kept. '
                                                    'Remove something by hand, then export again.' % (pages, max_pages), 'pages': pages, 'max_pages': max_pages})
                        cut = nxt
                        fitted = page_fit.fit_resume(prof, opts, max_pages, cut, posting_text)
                        shown, cut = fitted.shown, fitted.cut or cut
                        pdf.write_bytes(fitted.layout.pdf)
                        pages = render_resume.page_count(pdf)
                    if cut is not None:
                        before = fitted.before
                        cuts = cut.trimmed[len(base.trimmed):]
                        if draft is not None and pid:
                            tailor_mod.save_draft(cut, pid)
                    doc = fitted.doc
                else:
                    doc = render_resume.render_html(shown, tpl, opts)
                    render_resume.export_pdf(doc, pdf)
                    pages = render_resume.page_count(pdf)
                if fitted is None and pages > max_pages:
                    base = draft if draft is not None else tailor_mod.whole_draft(prof, posting_text)
                    try:
                        cut, before, pages = tailor_mod.fit_export(base, prof, max_pages, tailor_mod.measured(prof, tpl, opts))
                    except tailor_mod.TooLong as e:
                        return self._send(422, {'error': str(e), 'pages': pages, 'max_pages': max_pages})
                    except tailor_mod.MeasureError as e:
                        raise render_resume.RenderError(str(e))
                    while True:
                        shown = tailor_mod.draft_to_profile(cut, prof)
                        doc = render_resume.render_html(shown, tpl, opts)
                        render_resume.export_pdf(doc, pdf)
                        pages = render_resume.page_count(pdf)
                        if pages <= max_pages:
                            break
                        # the measure and the file disagree: never hand out a file over the limit; cut one more and retry
                        nxt = tailor_mod.cut_one_more(cut, base, max_pages, prof)
                        if nxt is None:
                            return self._send(422, {'error': 'The file came out at %d pages, over the limit of %d, so it was not kept. '
                                                    'Remove something by hand, then export again.' % (pages, max_pages), 'pages': pages, 'max_pages': max_pages})
                        cut = nxt
                    cuts = cut.trimmed[len(base.trimmed):]
                    if draft is not None and pid:
                        tailor_mod.save_draft(cut, pid)   # the pick shows each cut, with its reason
                pdf.chmod(0o600)
                pdf.replace(out_dir / name)
                pdf = out_dir / name
            except render_resume.RenderError as e:
                return self._send(503, {'error': str(e)})
        style = opts and opts['style']
        one_column = style['layout'] == 'single' if style else tpl not in render_resume.MULTI_COLUMN
        order = resume_style.visible(style) if style else None
        res = {'ok': True, 'file': rel, 'name': name, 'url': '/api/out/' + urllib.parse.quote(rel), 'template': tpl, 'pages': pages, 'max_pages': max_pages,
               'ats': _ats(prof, pdf, posting_text, order_of=shown if one_column else None, order=order),
               'left_out': render_resume.left_out(shown), 'stripped': render_resume.stripped(shown)}
        if before is not None:
            res['pages_before'] = before
            res['trimmed'] = [{'text': t['text'], 'reason': t['reason']} for t in cuts]
        if fitted is not None:
            res['fit'] = fitted.report()
            if fitted.defects:   # a page-break defect no spacing step removed: reported in the cut list
                res.setdefault('trimmed', []).extend({'text': d['text'], 'reason': 'page break'} for d in fitted.defects)
        if style:
            res['template'] = next((k for k, v in resume_style.PRESETS.items() if v == style), 'Custom')
            if 'template_name' in opts:
                res['template'] = opts['template_name']
            if resume_style.warning(style):
                res['layout_warning'] = 'Two columns or a picture may parse poorly in ATS.'
        elif not one_column:
            res['layout_warning'] = render_resume.LAYOUT_WARNING
        if pid:
            resume_design.record_use(pid)
        self._send(200, res)

    def _export(self, pid):
        got = self._need_profile_posting(pid)
        if got is None:
            return
        prof, posting = got
        try:
            d = tailor_mod.load_draft(pid)
        except tailor_mod.TailorError as e:
            return self._send(500, {'error': str(e)})
        if d is None:
            return self._send(404, {'error': 'There is no draft for that posting yet.'})
        self._resume_export(prof, posting, d, pid)

    def _export_cover(self, pid):
        got = self._need_profile_posting(pid)
        if got is None:
            return
        prof, posting = got
        try:
            d = tailor_mod.load_draft(pid)
        except tailor_mod.TailorError as e:
            return self._send(500, {'error': str(e)})
        if d is None:
            return self._send(404, {'error': 'There is no draft for that posting yet.'})
        self._json_body()
        tpl = resume_design.design()['cover_layout']
        d = tailor_mod.without_evidence(d, prof)   # an answer never prints by itself, in the cover note either
        try:
            idx, vocab = tailor_mod._item_index(prof), tailor_mod._vocab(prof)
            deny = fact_guard.deny_list(prof)
            for paragraph in d.cover:
                text = paragraph.get('text') or ''
                if fact_guard.deny_match(text, deny) or tailor_mod.check_line(
                        text, paragraph.get('cites'), prof, idx, vocab, posting):
                    return self._send(422, {'error': 'Check the cover note citations before exporting.'})
            html = render_cover.render_cover_html(d, prof, posting, tpl)
            why = render_cover.fit_problem(d, tpl)
        except render_resume.RenderError as e:
            return self._send(422, {'error': str(e)})
        if why:
            return self._send(422, {'error': why})
        name = ats_check.cover_name(prof)
        out_dir, rel = _out_target(pid, name)
        pdf = out_dir / name
        try:
            with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix='.export-') as folder:
                tmp = Path(folder) / name
                render_cover.export_pdf(html, tmp)
                tmp.chmod(0o600)
                tmp.replace(pdf)
        except render_cover.TooLong as e:
            return self._send(422, {'error': str(e)})
        except render_resume.RenderError as e:
            return self._send(503, {'error': str(e)})
        resume_design.record_use(pid)
        self._send(200, {'ok': True, 'file': rel, 'name': name, 'url': '/api/out/' + urllib.parse.quote(rel),
                         'ats': _ats(prof, pdf, posting.get('description', ''), 'cover')})

    def _export_untailored(self, pid):
        got = self._need_profile_posting(pid)
        if got is None:
            return
        prof, posting = got
        self._resume_export(prof, posting, pid=pid)

    def _out_get(self, raw):
        # "<posting folder>/<file name>" (or a bare file name from before per-posting folders); never a dot folder,
        # which is where unmeasured files are made
        parts = urllib.parse.unquote(raw).split('/')
        out_dir = paths.out_dir().resolve()
        ok = 1 <= len(parts) <= 2 and all(p and not p.startswith('.') and not re.search(r'[\\\x00]|\.\.', p) for p in parts)
        want = out_dir.joinpath(*parts) if ok else None
        f = want.resolve() if want is not None else None
        if f is None or f != want or f.suffix.lower() != '.pdf' or not f.is_file():
            return self._send(404, {'error': 'not found'})
        self._send(200, f.read_bytes(), 'application/pdf')

    def _extract(self):
        body = self._body(MAX_UPLOAD)
        if body is None:
            return self._send(422, {'error': 'That upload is missing or larger than the 10 MB limit.'})
        try:
            files = _read_files(self.headers.get('Content-Type') or '', body)
            draft, unplaced, how = None, [], {'by': 'reader'}
            asked = (self.headers.get('X-Jobkit-Import') or '').strip().lower() == 'provider'
            if kb_import.is_kb(files):
                # a markdown knowledge base (and its claims.json) keeps its structure; the model is not asked
                bank = []
                draft, unplaced = kb_import.import_kb(files, bank=bank)
                # held until the import is confirmed: the bank is written only by the confirm (or the profile save)
                staged = bullet_bank.stage(bank)
                if staged:
                    draft['bank_import'] = staged
                asked = False
            elif asked:
                # opt-in: the person's own provider reads the text; a code check keeps only what the files say
                draft, unplaced, how = _model_import(files)
            if draft is None:
                draft, unplaced = extract.extract_files_report(files)  # reads only the posted bytes; writes nothing
        except extract.ExtractError as e:
            return self._send(422, {'error': str(e)})
        except (ValueError, TypeError, AttributeError, binascii.Error, UnicodeError):
            return self._send(422, {'error': 'The upload could not be read. Choose the file again and retry.'})
        except Exception:
            return self._send(422, {'error': 'That file could not be read. Try another file, or start with an empty profile.'})
        # a line the person has said is not true of them is never imported again: it is stripped and reported
        deny, stripped = [], []
        try:
            deny = fact_guard.deny_list(profile_mod.load() if profile_mod.exists() else {})
        except profile_mod.ProfileError:
            deny = fact_guard.deny_list({})
        if deny:
            for key in ('roles', 'projects'):
                for e in draft.get(key) or []:
                    keep = [b for b in e['bullets'] if not fact_guard.deny_match(b['text'], deny)]
                    stripped += [{'text': b['text'], 'phrase': fact_guard.deny_match(b['text'], deny)} for b in e['bullets'] if b not in keep]
                    e['bullets'] = keep
            if stripped:
                unplaced = list(unplaced) + [{'section': 'Not true of me', 'text': 'Stripped: %s (matches "%s")' % (x['text'][:300], x['phrase'])} for x in stripped]
        if unplaced:  # lines that could not be placed; shown on the review screen, never part of the profile
            draft = dict(draft, unplaced=unplaced)
        if asked:  # how it was read, for the review screen; never part of the profile
            draft = dict(draft, **{'import': how})
        self._send(200, draft)

    def _confirm(self):
        body = self._body(MAX_BODY)
        if body is None:
            return self._send(413, {'error': 'The request body is missing or too large.'})
        with self._locked():
            return self._confirm_in(body)

    def _confirm_in(self, body):
        if profile_mod.exists():
            return self._send(409, {'error': 'A profile already exists. Edit it instead of starting onboarding again.'})
        text, ledger, bank = _split_ledger(body.decode('utf-8', errors='replace'))
        data, errors = profile_mod.parse(text)
        if not errors:
            try:
                profile_mod.save(data)
            except (profile_mod.ProfileError, OSError) as e:
                errors = getattr(e, 'errors', None) or [{'path': '', 'message': 'Could not save the profile (%s).' % e}]
        if errors:
            return self._send(422, {'error': 'The profile was not saved. Fix the listed fields and try again.', 'errors': errors})
        why = _save_ledger(ledger)
        if why:
            return self._send(500, {'error': 'The profile was saved, but the claims and deny patterns were not: %s.' % why})
        why = _commit_bank(bank)
        if why:
            return self._send(500, {'error': why})
        self._send(200, {'ok': True, 'revision': profile_mod.revision()})   # the new profile's revision, for the Profile copy

    def log_message(self, *a):
        pass

def main():
    if is_non_loopback(HOST) and not appinfo.env('TOKEN'):
        print('Refusing to start: SHORTLIST_HOST is not a loopback address, so set SHORTLIST_TOKEN to a long random secret first.', file=sys.stderr)
        return 1
    data = paths.data_dir()
    data.mkdir(parents=True, exist_ok=True, mode=0o700)   # a new folder is private to this user
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.non_loopback = is_non_loopback(HOST)
    print('Shortlist listening on http://%s:%d (data: %s)' % (HOST, PORT, data), flush=True)
    note = paths.data_dir_note()
    if note:
        print(note, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == '__main__':
    sys.exit(main())
