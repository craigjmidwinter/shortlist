#!/usr/bin/env python3
"""G5 container route. Standard library only.
  container_check.py            clean clone, README container quickstart as written, then check (CHECKS): health,
                                the first page, no token in it, the environment token accepted, no token refused.
                                On any failure it prints `docker compose ps` and `docker compose logs`.
  container_check.py --control  drop the container quickstart line from a scratch README: must print FAIL
Without a reachable container daemon it prints 'G5 unproven' and exits 2. It never starts a daemon."""
import os, re, secrets, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request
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


def failed(checks):
    """The names of the checks that did not hold ([] when all of them did; a missing check counts as failed)."""
    return [c for c in CHECKS if not checks.get(c)]


MASK = '[token hidden]'


def redact(text, token):
    """The text with the run's token masked: compose output can echo the environment, and CI logs are public."""
    return text.replace(token, MASK) if token else text


def diagnostics(proj, cwd, runner=None, say=print, token=''):
    """Print `docker compose ps` and `docker compose logs` for the project, so a failure in CI shows why; the run's
    token never reaches the output."""
    runner = runner or subprocess.run
    for args in (['ps', '-a'], ['logs', '--no-color', '--tail', '200']):
        say('--- docker compose %s' % ' '.join(args))
        try:
            r = runner(['docker', 'compose', '-p', proj] + args, cwd=cwd, capture_output=True, timeout=120)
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


def run(root, require_daemon=True):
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
    why, token = '', ''
    try:
        subprocess.run(['git', 'clone', '-q', str(root), tmp + '/c'], check=True)
        token = secrets.token_urlsafe(32)
        env = dict(os.environ, SHORTLIST_PUBLISH_PORT=str(port), COMPOSE_PROJECT_NAME=proj, SHORTLIST_TOKEN=token)
        cmd = cmds[0].split() + ['-d'] if '-d' not in cmds[0].split() else cmds[0].split()
        subprocess.run(cmd, cwd=tmp + '/c', env=env, check=True, timeout=900)
        checks = wait_and_probe('http://127.0.0.1:%d' % port, token)
        if checks is None:
            why = 'the app did not answer with the onboarding page (no answer in 60 tries)'
        elif failed(checks):
            why = 'the app did not answer with the onboarding page: ' + '; '.join('NOT ' + c for c in failed(checks))
    except (subprocess.SubprocessError, OSError) as e:
        why = str(e)[:200]
    finally:
        where = tmp + '/c' if os.path.isdir(tmp + '/c') else tmp
        if why:   # every failure once the container route started: show what compose ran and what the app said
            diagnostics(proj, where, token=token)
        subprocess.run(['docker', 'compose', '-p', proj, 'down', '-v'], cwd=where, capture_output=True, timeout=300)
        shutil.rmtree(tmp, ignore_errors=True)
    if why:
        print('G5 FAIL: ' + redact(why, token))
        return 1
    print('G5 PASS (route: container, clean clone): ' + '; '.join(CHECKS))
    return 0


def control():
    tmp = tempfile.mkdtemp(prefix='ctrctl-')
    try:
        shutil.copytree(REPO, tmp + '/c', ignore=shutil.ignore_patterns('.git', 'node_modules', 'data', '__pycache__'))
        rd = Path(tmp, 'c', 'README.md')
        text = rd.read_text('utf-8')
        rd.write_text('\n'.join(l for l in text.splitlines() if not l.strip().startswith('docker compose')) + '\n', 'utf-8')
        rc = run(tmp + '/c')
        print('control: ' + ('fired (FAIL as required)' if rc == 1 else 'DID NOT FIRE'))
        return 0 if rc == 1 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    if '--control' in sys.argv:
        sys.exit(control())
    sys.exit(run(REPO))
