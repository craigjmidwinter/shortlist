"""The one stored posting form, its store (<data>/postings.json), and the ways a posting comes in:
pasted text, a posting URL on a supported board, or a refresh of the user's enabled sources."""
from html import unescape
from html.parser import HTMLParser
import hashlib, json, os, re, tempfile, threading
from dataclasses import dataclass, asdict, fields, replace
from datetime import datetime, timezone

from core import dedupe, modules, paths
from sources.scrapers import SITES, Scraper
from sources import base
from sources.base import Posting, SourceOff
from sources.greenhouse import Greenhouse
from sources.lever import Lever
from sources.ashby import Ashby

PROVIDERS = (Greenhouse, Lever, Ashby)
PASTE_INSTEAD = 'That link is not a supported job board. Paste the text instead.'
MAX_TEXT = 200_000
_lock = threading.Lock()


@dataclass
class StoredPosting(Posting):
    """Posting plus store fields. `id` is the store id (hash prefix); `ext_id` is the board's own id."""
    ext_id: str = ''
    added_at: str = ''
    origin: str = 'paste'  # 'paste' | 'url' | 'source:<id>'
    status: str = 'new'
    hash: str = ''
    import_key: str = ''
    discovered: str = ''
    also_seen: str = ''    # links of reposts merged into this posting, space separated (see add())


@dataclass
class UrlResult:
    ok: bool
    message: str = ''
    posting: StoredPosting = None
    duplicate: bool = False


def store_path():
    return paths.data_dir() / 'postings.json'


def content_hash(p):
    norm = ' '.join(' '.join((p.company, p.description or p.title)).lower().split())
    return hashlib.sha256(norm.encode('utf-8')).hexdigest()


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class _BodyText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ('div', 'p', 'br', 'li', 'ul', 'ol', 'section', 'h1', 'h2', 'h3', 'h4'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        self.handle_starttag(tag, ())


def display_posting(posting):
    # Only the read copy changes. Hashes and subsequent store writes use the original.
    text = unescape(posting.description or '')
    # Remove encoded tags before the parser resolves the HTML body’s own references.
    if '&lt;' in text:
        text = re.sub(r'&lt;/?[a-zA-Z][\w:-]*(?:\s(?:(?!&lt;|&gt;).)*)?/?&gt;', '\n', text).strip()
    markup = re.search(r'</?[a-zA-Z]', text)
    if '&' in text or markup:
        parser = _BodyText()
        parser.feed(text)
        parser.close()
        body = ''.join(parser.parts)
        lines = (line.strip(' \t') for line in body.splitlines())
        text = '\n'.join(line for line in lines if line) if markup else body
    return replace(posting, description=text)


def load_all():
    return [display_posting(p) for p in _stored()]


def _stored():
    try:
        with open(store_path(), encoding='utf-8') as f:
            raw = json.load(f)
    except FileNotFoundError:
        return []
    names = {f.name for f in fields(StoredPosting)}
    return [StoredPosting(**{k: v for k, v in r.items() if k in names}) for r in raw if isinstance(r, dict)]


def _save_all(items):
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.postings-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump([asdict(i) for i in items], f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _record(p):
    return dedupe.from_candidate({'company': p.company, 'title': p.title, 'url': p.url, 'description': p.description})


def repost_of(posting, items):
    """The stored posting this one is a repost of, or None. core/dedupe decides: the same board posting id in a
    link, or the same company and the same title once suffixes and location tails are taken off. A near match
    ('possible') is never merged, so two different jobs are never folded into one."""
    rec = _record(posting)
    if not (rec.ids or (rec.company and rec.title)):
        return None
    for i in items:
        if posting.source == i.source and posting.id and posting.id == i.ext_id:
            return i
        if dedupe.match(rec, _record(i)) == 'same':
            return i
    return None


def add(posting, origin):
    """Store a posting unless it is already stored: the same content, or a repost of a stored posting (FIX-AUDIT2
    #17). A repost keeps the first posting (its id, status, draft and history) and adds its link to also_seen.
    Only a fetched posting (a source refresh or a posting URL) is merged as a repost: pasted text is the person's
    own explicit entry and is kept as given. Returns (stored, is_new)."""
    h = content_hash(posting)
    with _lock:
        items = _stored()
        for i in items:
            if i.hash == h:
                return i, False
        first = repost_of(posting, items) if origin != 'paste' else None
        if first is not None:
            link = (posting.url or '').strip()
            seen = first.also_seen.split()
            if link and link != first.url and link not in seen and len(seen) < 20:
                first.also_seen = ' '.join(seen + [link])
                _save_all(items)
            return first, False
        sp = StoredPosting(source=posting.source, id=h[:16], company=posting.company, title=posting.title,
                           url=posting.url, location=posting.location, description=posting.description,
                           posted_at=posting.posted_at, ext_id=posting.id, added_at=_now(), origin=origin,
                           status='new', hash=h)
        items.append(sp)
        _save_all(items)
        return sp, True


def add_from_text(text, title=None, company=None):
    """Pasted posting text. Only what was given is stored; the title falls back to the first non-empty line."""
    text = (text or '').strip()
    if not text:
        raise ValueError('There is no text to add.')
    if len(text) > MAX_TEXT:
        raise ValueError('That text is too long.')
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), '')
    p = Posting(source='paste', id='', company=(company or '').strip(), title=(title or '').strip() or first[:200],
                url='', description=text)
    return add(p, 'paste')[0]


def parse_posting_url(url):
    """(provider class, board, posting id) for a supported posting URL, else None. Makes no request."""
    for cls in PROVIDERS:
        hit = cls.parse_url(url or '')
        if hit:
            return (cls,) + hit
    return None


def add_from_url(url, opener=None):
    """Fetch one supported posting URL once (GET, app user agent). Anything else: no request at all."""
    hit = parse_posting_url(url)
    if not hit:
        return UrlResult(False, PASTE_INSTEAD)
    cls, board, job_id = hit
    # Pasting the link is the user's explicit request for this one fetch, so the source is not
    # required to be enabled for the refresh list. It is still GET-only, rate limited, own user agent.
    src = cls({'enabled': True}, opener=opener)
    try:
        p = src.fetch_posting(board, job_id)
    except SourceOff:
        return UrlResult(False, PASTE_INSTEAD)
    except Exception:
        return UrlResult(False, 'That posting could not be fetched. Paste the text instead.')
    if p is None:
        return UrlResult(False, 'No posting was found at that link. Paste the text instead.')
    sp, new = add(p, 'url')
    return UrlResult(True, '', sp, not new)


# ---- boards list (user setting, in <data>/sources.json) ----

def _providers():
    return {c.id: c for c in PROVIDERS}


_BOARD = re.compile(r'^[A-Za-z0-9._-]{1,100}$')


def get_source_settings():
    cfg = base.load_config()
    return [{'source': sid, 'boards': list((cfg.get(sid) or {}).get('boards', [])),
             'enabled': (cfg.get(sid) or {}).get('enabled') is True} for sid in _providers()] + [
                {'source': sid, 'enabled': True, 'module': True}
                for sid in SITES if modules.is_enabled('scraper-' + sid)]


def put_source_settings(items):
    """Validate [{source, boards[], enabled}] and merge into sources.json. Returns (ok, error)."""
    if not isinstance(items, list):
        return False, 'Expected a list of sources.'
    known, clean = _providers(), {}
    for it in items:
        if not isinstance(it, dict) or it.get('source') not in known:
            return False, 'Unknown source.'
        boards, enabled = it.get('boards', []), it.get('enabled', False)
        if not isinstance(enabled, bool) or not isinstance(boards, list) or len(boards) > 500:
            return False, 'Each source needs a true/false enabled and a list of boards.'
        seen = []
        for b in boards:
            b = b.strip() if isinstance(b, str) else ''
            if not _BOARD.match(b) or b in ('.', '..'):
                return False, 'A board name may only use letters, digits, dot, dash and underscore.'
            if b not in seen:
                seen.append(b)
        clean[it['source']] = {'boards': seen, 'enabled': enabled}
    with _lock:
        cfg = base.load_config()
        for sid, v in clean.items():
            cfg[sid] = dict(cfg.get(sid) or {}, **v)
        path = paths.data_dir() / 'sources.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.sources-', suffix='.tmp')
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, indent=1)
        os.replace(tmp, path)
    return True, ''


def refresh(opener=None, sleep=None, search=None):
    """Run each enabled source for its saved boards. A disabled source makes zero calls."""
    cfg, report = base.load_config(), []
    for sid, cls in _providers().items():
        conf = cfg.get(sid) or {}
        if conf.get('enabled') is not True or not conf.get('boards'):
            report.append({'source': sid, 'ran': False, 'added': 0, 'error': ''})
            continue
        kw = {'opener': opener}
        if sleep:
            kw['sleep'] = sleep
        src, added, err = cls(conf, **kw), 0, ''
        try:
            for p in src.list_postings():
                if add(p, 'source:' + sid)[1]:
                    added += 1
        except Exception:
            err = 'This source could not be read. Check the board names and try again.'
        report.append({'source': sid, 'ran': True, 'added': added, 'error': err})
    for sid in SITES:
        if not modules.is_enabled('scraper-' + sid):
            continue
        src = Scraper(sid, opener=opener, **({'sleep': sleep} if sleep else {}))
        added = 0
        try:
            for p in src.list_postings(search if isinstance(search, dict) else {}):
                if add(p, 'source:' + sid)[1]:
                    added += 1
            err = src.error
        except modules.ModuleOff:
            err = 'Module turned off.'
        except Exception:
            err = 'Could not read this source or its daily limits.'
        report.append({'source': sid, 'ran': True, 'added': added, 'error': err})
    return report
