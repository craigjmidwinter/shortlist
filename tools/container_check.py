#!/usr/bin/env python3
"""G5 container route. Standard library only.
  container_check.py            clean clone, README container quickstart as written, then check (CHECKS): health,
                                the first page, no token in it, the environment token accepted, no token refused;
                                then (EXPORT_CHECKS) an invented profile and posting go in through the API, the resume
                                is exported as a PDF of 1 or 2 pages, and pdftotext inside the container reads the
                                name and a bullet back from the file. On any failure it prints `docker compose ps` and
                                `docker compose logs`. Every compose call gets the same environment, with the run's
                                token in it. Afterwards `docker compose down -v` must succeed and leave no container,
                                volume or network named for the project, or the run FAILs.
  container_check.py --control  two runs that must each FAIL: the container quickstart line dropped from a scratch
                                README; and the route as written with CHROME_BIN pointed at a missing path (a compose
                                override in the clone), where only the export checks may fail
Without a reachable container daemon it prints 'G5 unproven' and exits 2. It never starts a daemon."""
import json, os, re, secrets, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def container_commands(readme):
    m = re.search(r'^## Quickstart\n(.*?)(?=^## )', readme, re.S | re.M)
    if not m:
        return []
    return [l.strip() for l in m.group(1).splitlines() if l.startswith('    ') and l.strip().startswith('docker')]


def daemon_up():
    try:
        return subprocess.run(['docker', 'info'], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


TOKEN_META = re.compile(r'name="jobkit-token" content="([^"]*)"')
# Every check the container route makes, in the order it reports them. The compose file binds 0.0.0.0 inside the
# container, so the app never writes its token into the page (server/app.py): the person types it. The check sends
# the token it set in the environment, as that person would.
CHECKS = ('health is 200', 'the page loads app.js', 'the page does not carry the token',
          'the environment token is accepted (200)', 'a request with no token is refused (401)')


def _status(opener, url, headers=None, timeout=3):
    """(status, body text) of one GET. An HTTP error status is an answer, not a failure; OSError means no answer."""
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with opener(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        try:
            return e.code, ''
        finally:
            e.close()


def probe(base, token, opener=None):
    """{check: bool} for every name in CHECKS, from one pass over the running app at base. Raises OSError while
    the app does not answer yet (the caller retries). `opener` stands in for urllib.request.urlopen in tests."""
    opener = opener or urllib.request.urlopen
    health, _ = _status(opener, base + '/api/health')
    status, text = _status(opener, base + '/')
    m = TOKEN_META.search(text)
    carried = bool(token) and (token in text or bool(m and m.group(1)))
    authed, _ = _status(opener, base + '/api/provider', {'X-Jobkit-Token': token})
    bare, _ = _status(opener, base + '/api/provider')
    return dict(zip(CHECKS, (health == 200, status == 200 and 'app.js' in text, status == 200 and not carried,
                             authed == 200, bare == 401)))


def failed(checks, names=CHECKS):
    """The names of the checks that did not hold ([] when all of them did; a missing check counts as failed)."""
    return [c for c in names if not checks.get(c)]


# The export from inside the container: Chrome or Chromium makes the PDF and pdftotext reads it back, both from the
# image. The profile is the invented fixture the ATS gate uses; the posting is invented here.
EXPORT_CHECKS = ('export makes a PDF of 1 or 2 pages', 'the PDF reads back in the container (pdftotext: the name and a bullet)')
FIXTURE = REPO / 'tests' / 'fixtures' / 'robin-full.json'
DATA_IN_CONTAINER = '/data'   # docker-compose.yml mounts the data volume here, and the image sets the data folder to it
POSTING = ('Developer\nSample Labs, Springfield\n\nRequirements:\n- Experience with billing pipelines\n'
           '- Clear written documentation\n')
_PAGE_RX = re.compile(rb'/Type\s*/Page(?![A-Za-z])')


def _call(opener, base, path, token, method='GET', body=None, headers=None, timeout=180):
    """(status, raw bytes) of one request with the token; an HTTP error status is an answer."""
    h = {'X-Jobkit-Token': token}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with opener(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read() or b''
        finally:
            e.close()


def _json(raw):
    try:
        v = json.loads(raw.decode('utf-8', 'replace'))
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def export_probe(base, token, profile, opener=None):
    """Seed the profile and one posting through the API, export the untailored resume (no AI provider is needed) and
    download the file. (passed: bool, the file's path under the data folder or None, why it failed or '')."""
    opener = opener or urllib.request.urlopen
    st, raw = _call(opener, base, '/api/profile', token, 'PUT', profile, {'X-Profile-Revision': ''})
    if st != 200:
        return False, None, 'saving the profile answered %d' % st
    st, raw = _call(opener, base, '/api/postings/paste', token, 'POST',
                    {'text': POSTING, 'title': 'Developer', 'company': 'Sample Labs'})
    pid = (_json(raw).get('posting') or {}).get('id')
    if st != 200 or not pid:
        return False, None, 'adding the posting answered %d' % st
    st, raw = _call(opener, base, '/api/postings/%s/export-untailored' % urllib.parse.quote(pid), token, 'POST', {})
    res = _json(raw)
    if st != 200 or not res.get('url') or not res.get('file'):
        return False, None, 'the export answered %d: %s' % (st, str(res.get('error') or '')[:200])
    st, pdf = _call(opener, base, res['url'], token)
    pages = len(_PAGE_RX.findall(pdf or b''))
    if st != 200 or not pdf.startswith(b'%PDF') or not 1 <= pages <= 2:
        return False, res['file'], 'the exported file is not a PDF of 1 or 2 pages (%d, %d pages)' % (st, pages)
    return True, res['file'], ''


def reads_back(text, profile):
    """The fixture's name and the start of its first bullet are in the text pdftotext read (spacing and line breaks
    folded)."""
    flat = ' '.join((text or '').split())
    name = profile['contact']['name']
    bullet = ' '.join(profile['roles'][0]['bullets'][0]['text'].split()[:5])
    return bool(name) and name in flat and bullet in flat


def container_text(proj, cwd, rel, runner=None, env=None):
    """pdftotext, run inside the app container on the exported file: the image's own reader, not the host's."""
    runner = runner or subprocess.run
    r = runner(['docker', 'compose', '-p', proj, 'exec', '-T', 'app', 'pdftotext', '-layout',
                DATA_IN_CONTAINER + '/out/' + rel, '-'], cwd=cwd, env=env, capture_output=True, timeout=120)
    out = r.stdout or b''
    return out.decode('utf-8', 'replace') if isinstance(out, bytes) else str(out)


def export_checks(base, token, proj, cwd, opener=None, runner=None, env=None):
    """({name: bool} for EXPORT_CHECKS, why the export failed or ''). env: the run's compose environment."""
    profile = json.loads(FIXTURE.read_text('utf-8'))
    ok, rel, why = export_probe(base, token, profile, opener)
    read = bool(ok and rel and reads_back(container_text(proj, cwd, rel, runner, env), profile))
    return dict(zip(EXPORT_CHECKS, (ok, read))), why


MASK = '[token hidden]'


def redact(text, token):
    """The text with the run's token masked: compose output can echo the environment, and CI logs are public."""
    return text.replace(token, MASK) if token else text


def diagnostics(proj, cwd, runner=None, say=print, token='', env=None):
    """Print `docker compose ps` and `docker compose logs` for the project, so a failure in CI shows why; the run's
    token never reaches the output. env: the run's compose environment (the compose file needs the token to load)."""
    runner = runner or subprocess.run
    for args in (['ps', '-a'], ['logs', '--no-color', '--tail', '200']):
        say('--- docker compose %s' % ' '.join(args))
        try:
            r = runner(['docker', 'compose', '-p', proj] + args, cwd=cwd, env=env, capture_output=True, timeout=120)
            out = (r.stdout or b'') + (r.stderr or b'')
            say(redact(out.decode('utf-8', 'replace').rstrip() if isinstance(out, bytes) else str(out).rstrip(), token))
        except (OSError, subprocess.SubprocessError) as e:
            say(redact('(could not run: %s)' % str(e)[:200], token))


def wait_and_probe(base, token, opener=None, tries=60, sleep=time.sleep):
    """probe() once the app answers; None when it never answered in `tries` attempts."""
    for _ in range(tries):
        try:
            return probe(base, token, opener)
        except OSError:
            sleep(1)
    return None


OVERRIDE = 'docker-compose.override.yml'
# What a run may leave behind, listed by name: compose names each container, volume and network after the project.
LEFTOVER_LISTS = (('container', ['docker', 'ps', '-a', '--format', '{{.Names}}']),
                  ('volume', ['docker', 'volume', 'ls', '--format', '{{.Name}}']),
                  ('network', ['docker', 'network', 'ls', '--format', '{{.Name}}']))


def leftovers(proj, env=None, runner=None):
    """['container x', 'volume y', ...] still there for the project, or a line saying a list could not be read."""
    runner = runner or subprocess.run
    left = []
    for kind, argv in LEFTOVER_LISTS:
        try:
            r = runner(argv, env=env, capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            left.append('%s list could not be read (%s)' % (kind, str(e)[:100]))
            continue
        if r.returncode != 0:
            left.append('%s list could not be read (rc %d)' % (kind, r.returncode))
            continue
        out = r.stdout.decode('utf-8', 'replace') if isinstance(r.stdout, bytes) else str(r.stdout or '')
        left += ['%s %s' % (kind, n) for n in out.split() if n == proj or n.startswith((proj + '_', proj + '-'))]
    return left


def teardown(proj, cwd, env, runner=None):
    """`docker compose down -v` with the run's environment, then the leftover check: '' when nothing is left, else
    why the teardown failed."""
    runner = runner or subprocess.run
    try:
        r = runner(['docker', 'compose', '-p', proj, 'down', '-v'], cwd=cwd, env=env, capture_output=True, timeout=300)
        if r.returncode != 0:
            err = r.stderr.decode('utf-8', 'replace') if isinstance(r.stderr, bytes) else str(r.stderr or '')
            return 'docker compose down -v failed (rc %d): %s' % (r.returncode, ' '.join(err.split())[:200])
    except (OSError, subprocess.SubprocessError) as e:
        return 'docker compose down -v failed: %s' % str(e)[:200]
    left = leftovers(proj, env, runner)
    return ('left behind after down -v: ' + ', '.join(left)) if left else ''


def run(root, require_daemon=True, override=None, report=None):
    """override: the text of a compose override file written into the clone before the route runs (the control's
    missing CHROME_BIN). report: a dict that receives 'failed', the names of the checks that did not hold."""
    cmds = container_commands((Path(root) / 'README.md').read_text('utf-8'))
    if not cmds:
        print('G5 FAIL: no container quickstart command found in README')
        return 1
    if not daemon_up():
        print('G5 unproven: no container daemon is reachable here (it is never started by this tool)')
        return 2
    tmp = tempfile.mkdtemp(prefix='ctrcheck-')
    proj = 'jobkitcheck%d' % int(time.time())
    port = free_port()
    why = ''
    # One environment, built once, for every compose call (up, exec, ps, logs, down): the compose file needs the
    # token to load at all, so a call without it fails before it does anything.
    token = secrets.token_urlsafe(32)
    env = dict(os.environ, SHORTLIST_PUBLISH_PORT=str(port), COMPOSE_PROJECT_NAME=proj, SHORTLIST_TOKEN=token)
    try:
        subprocess.run(['git', 'clone', '-q', str(root), tmp + '/c'], check=True)
        if override:
            Path(tmp, 'c', OVERRIDE).write_text(override, 'utf-8')
        cmd = cmds[0].split() + ['-d'] if '-d' not in cmds[0].split() else cmds[0].split()
        subprocess.run(cmd, cwd=tmp + '/c', env=env, check=True, timeout=900)
        base = 'http://127.0.0.1:%d' % port
        checks = wait_and_probe(base, token)
        if checks is None:
            why = 'the app did not answer with the onboarding page (no answer in 60 tries)'
            if report is not None:
                report['failed'] = list(CHECKS)
        elif failed(checks):
            why = 'the app did not answer with the onboarding page: ' + '; '.join('NOT ' + c for c in failed(checks))
            if report is not None:
                report['failed'] = failed(checks)
        else:
            got, detail = export_checks(base, token, proj, tmp + '/c', env=env)
            bad = failed(got, EXPORT_CHECKS)
            if report is not None:
                report['failed'] = bad
            if bad:
                why = 'PDF export in the container: ' + '; '.join('NOT ' + c for c in bad) + (' (%s)' % detail if detail else '')
    except (subprocess.SubprocessError, OSError) as e:
        why = str(e)[:200]
    finally:
        where = tmp + '/c' if os.path.isdir(tmp + '/c') else tmp
        if why:   # every failure once the container route started: show what compose ran and what the app said
            diagnostics(proj, where, token=token, env=env)
        left = teardown(proj, where, env)
        shutil.rmtree(tmp, ignore_errors=True)
    if left:   # a teardown that failed or left something behind fails the run, whatever the checks said
        why = (why + '; ' if why else '') + left
        if report is not None:
            report['failed'] = list(report.get('failed') or []) + ['teardown']
    if why:
        print('G5 FAIL: ' + redact(why, token))
        return 1
    print('G5 PASS (route: container, clean clone): ' + '; '.join(CHECKS + EXPORT_CHECKS))
    return 0


# The export check must be able to fail: with CHROME_BIN at a path that does not exist the app finds no browser.
MISSING_BROWSER = 'services:\n  app:\n    environment:\n      CHROME_BIN: /nonexistent/chromium\n'


def control(root=REPO):
    tmp = tempfile.mkdtemp(prefix='ctrctl-')
    try:
        shutil.copytree(root, tmp + '/c', ignore=shutil.ignore_patterns('.git', 'node_modules', 'data', '__pycache__'))
        rd = Path(tmp, 'c', 'README.md')
        text = rd.read_text('utf-8')
        rd.write_text('\n'.join(l for l in text.splitlines() if not l.strip().startswith('docker compose')) + '\n', 'utf-8')
        rc = run(tmp + '/c')
        first = rc == 1
        print('control (no container quickstart line): ' + ('fired (FAIL as required)' if first else 'DID NOT FIRE'))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    report = {}
    rc = run(root, override=MISSING_BROWSER, report=report)
    if rc == 2:   # no daemon here: the export control is unproven, as the route itself is
        print('control (CHROME_BIN at a missing path): unproven (no container daemon is reachable here)')
        return 2 if first else 1
    second = rc == 1 and bool(report.get('failed')) and set(report['failed']) <= set(EXPORT_CHECKS)
    print('control (CHROME_BIN at a missing path): ' + ('fired (the export check FAILs as required)' if second else
                                                         'DID NOT FIRE (%s)' % (report.get('failed') or 'rc %d' % rc)))
    return 0 if first and second else 1


if __name__ == '__main__':
    if '--control' in sys.argv:
        sys.exit(control())
    sys.exit(run(REPO))
