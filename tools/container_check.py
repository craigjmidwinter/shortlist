#!/usr/bin/env python3
"""G5 container route. Standard library only.
  container_check.py            clean clone, README container quickstart as written, check health and first page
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
    ok = False
    try:
        subprocess.run(['git', 'clone', '-q', str(root), tmp + '/c'], check=True)
        token = secrets.token_urlsafe(32)
        env = dict(os.environ, SHORTLIST_PUBLISH_PORT=str(port), COMPOSE_PROJECT_NAME=proj, SHORTLIST_TOKEN=token)
        cmd = cmds[0].split() + ['-d'] if '-d' not in cmds[0].split() else cmds[0].split()
        subprocess.run(cmd, cwd=tmp + '/c', env=env, check=True, timeout=900)
        for _ in range(60):
            try:
                with urllib.request.urlopen('http://127.0.0.1:%d/api/health' % port, timeout=3) as r:
                    health = r.status == 200
                with urllib.request.urlopen('http://127.0.0.1:%d/' % port, timeout=3) as r:
                    text = r.read().decode('utf-8', 'replace')
                    page = 'app.js' in text
                m = re.search(r'name="jobkit-token" content="([^"]*)"', text)
                page_token = m.group(1) if m else ''
                authed = False
                if page_token == token:
                    req = urllib.request.Request('http://127.0.0.1:%d/api/provider' % port, headers={'X-Jobkit-Token': page_token})
                    with urllib.request.urlopen(req, timeout=3) as r:
                        authed = r.status == 200
                try:
                    urllib.request.urlopen('http://127.0.0.1:%d/api/provider' % port, timeout=3)
                    refused = False
                except urllib.error.HTTPError as e:
                    refused = e.code == 401
                ok = health and page and authed and refused
                break
            except OSError:
                time.sleep(1)
    except (subprocess.SubprocessError, OSError) as e:
        print('G5 FAIL: ' + str(e)[:200])
        return 1
    finally:
        subprocess.run(['docker', 'compose', '-p', proj, 'down', '-v'], cwd=tmp + '/c', capture_output=True, timeout=300)
        shutil.rmtree(tmp, ignore_errors=True)
    print('G5 PASS (route: container, clean clone)' if ok else 'G5 FAIL: the app did not answer with the onboarding page')
    return 0 if ok else 1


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
