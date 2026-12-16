#!/usr/bin/env python3
"""G5 route: clean checkout, no container. Standard library only.

Clones this repo into a fresh temp dir, runs the README quickstart command exactly as written, waits for the
port, checks /api/health and that the first page is the onboarding host, then stops only the process it started.
  python3 tools/quickstart_check.py            check HEAD of this repo
  python3 tools/quickstart_check.py --control  delete one quickstart line from a scratch copy; must print FAIL
"""
import json, os, re, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OK = 'G5 PASS (route: clean checkout, no container)'


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def quickstart_commands(readme):
    """Indented command lines under the '## Quickstart' heading, except the container one."""
    m = re.search(r'^## Quickstart\n(.*?)(?=^## )', readme, re.S | re.M)
    if not m:
        return []
    cmds = [l.strip() for l in m.group(1).splitlines() if l.startswith('    ') and l.strip()]
    return [c for c in cmds if not c.startswith('docker')]


def get(url, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=3) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, ''
    except OSError:
        return None, ''


def stop(proc):
    if proc.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], capture_output=True)
    else:
        proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()


def rmtree(p):
    def onerr(f, path, exc):
        os.chmod(path, 0o700)
        f(path)
    shutil.rmtree(p, onerror=onerr, ignore_errors=False)


def check(control):
    tmp = Path(tempfile.mkdtemp(prefix='jobkit-g5-'))
    proc = None
    try:
        clone = tmp / 'clone'
        r = subprocess.run(['git', 'clone', '--quiet', str(REPO), str(clone)], capture_output=True, text=True)
        if r.returncode:
            return 'clone failed: ' + r.stderr.strip()
        readme_path = clone / 'README.md'
        readme = readme_path.read_text(encoding='utf-8')
        cmds = quickstart_commands(readme)
        if control and cmds:
            readme = readme.replace('    ' + cmds[-1] + '\n', '', 1)
            readme_path.write_text(readme, encoding='utf-8')
            cmds = quickstart_commands(readme)
        if not cmds:
            return 'no quickstart command found in README'
        cmd = cmds[-1]
        port = free_port()
        env = dict(os.environ, SHORTLIST_PORT=str(port), SHORTLIST_DATA=str(tmp / 'data'))
        proc = subprocess.Popen(cmd, shell=True, cwd=clone, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        base = 'http://127.0.0.1:%d' % port
        end = time.time() + 30
        while time.time() < end and get(base + '/api/health')[0] is None:
            if proc.poll() is not None:
                return 'quickstart command exited with code %s' % proc.returncode
            time.sleep(0.3)
        code, body = get(base + '/api/health')
        if code != 200 or json.loads(body or '{}').get('ok') is not True:
            return '/api/health did not answer ok (got %s)' % code
        code, page = get(base + '/')
        if code != 200 or 'id="app"' not in page:
            return 'first page did not load'
        tok = re.search(r'name="jobkit-token" content="([^"]+)"', page)
        if not tok or get(base + '/api/profile')[0] != 401:
            return 'the page has no token, or /api/profile answered without one'
        if get(base + '/api/profile', {'X-Jobkit-Token': tok.group(1)})[0] != 404:
            return '/api/profile is not 404 on a fresh data dir'
        js = get(base + '/app.js')[1]
        if "upload()" not in js or "data-screen': 'onboarding'" not in js:
            return 'first page is not the onboarding host'
        return None
    finally:
        if proc:
            stop(proc)
        rmtree(tmp)


def main():
    control = '--control' in sys.argv
    why = check(control)
    if why:
        print('G5 FAIL: ' + why)
        return 0 if control else 1
    print(OK)
    return 1 if control else 0


if __name__ == '__main__':
    sys.exit(main())
