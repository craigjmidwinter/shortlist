#!/usr/bin/env python3
"""G1/G2 leak scan. Usage: leak_scan.py tree [DIR] | history [DIR] | control"""
import ipaddress, re, subprocess, sys, tempfile, shutil, os
from pathlib import Path

EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)')
PHONE = re.compile(r'(?<![\d.])(?:\+?1[ .-]?)?\(?(\d{3})\)?[ .-](\d{3})[ .-](\d{4})(?![\d.])')
HOME = re.compile(r'(?:/Users/|/home/|[A-Za-z]:\\Users\\|[A-Za-z]:/Users/)([^/\\\s"\']+)')
IPV4 = re.compile(r'(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])')
HOST = re.compile(r'\b(?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|app|local|lan|internal|ts\.net|co|ca|ai|us|uk|me|so|gg|xyz|tech)\b', re.I)
URLHOST = re.compile(r'[A-Za-z][A-Za-z0-9+.-]*://(?:[^/\s"\'<>@]*@)?([A-Za-z0-9.-]+)', re.I)
TOKENS = {
    'sk-': re.compile(r'\bsk-[A-Za-z0-9_-]{16,}'),
    'ghp': re.compile(r'\bgh[pousr]_[A-Za-z0-9]{20,}'),
    'xox': re.compile(r'\bxox[abprs]-[A-Za-z0-9-]{10,}'),
    'aws': re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b'),
    'jwt': re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}'),
    'pem': re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    'cookie': re.compile(r'(?im)^\s*(?:set-)?cookie\s*:\s*\S'),
}
OK_MAIL = ('example.com', 'example.org')
OK_HOMEUSER = {'you', 'runner', '<user>', 'user', 'name', 'username'}
OK_NETS = [ipaddress.ip_network(n) for n in ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24')]
OK_HOSTS = ('example.com', 'example.org', 'example.net', 'localhost')
SKIP_SUFFIX = ('.min.js', '.png', '.jpg', '.pdf', '.woff2')
SKIP_PATH = ('web/vendor/', 'tools/leak_scan.py', 'tools/leak_allow.json')
OK_HOST_SUFFIX = ('.js', '.py', '.md', '.json', '.css', '.html', '.txt', '.yml')

COMMIT_ALLOW = set()
RESERVED_TLDS = ('invalid', 'test', 'example', 'localhost')

def load_allow():
    f = Path(__file__).with_name('leak_allow.json')
    if not f.exists():
        return {}
    import json
    allow = {}
    for e in json.loads(f.read_text('utf-8'))['entries']:
        if not e.get('reason') or '*' in e['host'] or IPV4.fullmatch(e['host']):
            raise SystemExit('leak_allow.json: entry needs a reason, no wildcard, no IP: ' + e['host'])
        if e.get('kind') == 'commit-message':
            if len(e.get('commit', '')) != 40:
                raise SystemExit('leak_allow.json: commit-message entry needs a full 40-char sha: ' + e['host'])
            COMMIT_ALLOW.add((e['commit'][:8], e['host'].lower()))
            continue
        allow.setdefault(e['host'].lower(), set()).update(e['paths'])   # a host may have one entry per reason
    return allow

ALLOW = load_allow()

def host_allowed(h, name):
    if h.rsplit('.', 1)[-1] in RESERVED_TLDS:
        return True
    if name.startswith('commit '):
        return (name.split()[1], h) in COMMIT_ALLOW
    return name.split('@')[0] in ALLOW.get(h, ())

def scan_text(name, text):
    out = []
    for m in EMAIL.finditer(text):
        if m.group(1).lower() not in OK_MAIL and not m.group(1).lower().endswith(('.example.com', '.example.org')):
            out.append((name, 'email', m.group(0)))
    for m in PHONE.finditer(text):
        if not (m.group(2) == '555' and m.group(3).startswith('01')) and not (m.group(1) == '555' and m.group(2).startswith('01')):
            if m.group(2) == '555' and m.group(3)[:2] == '01':
                continue
            out.append((name, 'phone', m.group(0)))
    for m in HOME.finditer(text):
        if m.group(1).lower() not in OK_HOMEUSER:
            out.append((name, 'home-path', m.group(0)))
    for m in IPV4.finditer(text):
        try:
            ip = ipaddress.ip_address(m.group(1))
        except ValueError:
            continue
        if ip.is_loopback or ip == ipaddress.ip_address('0.0.0.0') or any(ip in n for n in OK_NETS):
            continue
        out.append((name, 'ip', m.group(1)))
    for m in HOST.finditer(text):
        h = m.group(0).lower()
        if h.endswith(OK_HOST_SUFFIX) and not name.endswith(('.md',)) and '.' in h and h.rsplit('.', 1)[1] in ('js', 'py', 'md', 'json', 'css', 'html', 'txt'):
            continue
        if h.rsplit('.', 1)[1] in ('js', 'py', 'md', 'json', 'css', 'html', 'txt', 'yml'):
            continue
        if h.endswith(OK_HOSTS) or h in ('json.org',):
            continue
        if host_allowed(h, name):
            continue
        out.append((name, 'host', h))
    for m in URLHOST.finditer(text):
        h = m.group(1).lower().strip('.')
        if '.' not in h or h.endswith(OK_HOSTS) or host_allowed(h, name):
            continue
        try:
            ip = ipaddress.ip_address(h)
            continue
        except ValueError:
            pass
        out.append((name, 'host', h))
    for k, rx in TOKENS.items():
        for m in rx.finditer(text):
            out.append((name, 'token:' + k, m.group(0)[:12] + '...'))
    return out

def skip(name):
    return name.endswith(SKIP_SUFFIX) or any(name.startswith(p) for p in SKIP_PATH)

def git(root, *a, raw=False):
    r = subprocess.run(['git', '-C', str(root), *a], capture_output=True)
    if r.returncode:
        raise SystemExit('git failed: ' + ' '.join(a) + ' ' + r.stderr.decode(errors='replace'))
    return r.stdout if raw else r.stdout.decode('utf-8', errors='replace')

def scan_tree(root):
    hits = []
    for f in git(root, 'ls-files').splitlines():
        if skip(f):
            continue
        p = Path(root) / f
        if p.is_file():
            hits += scan_text(f, p.read_text('utf-8', errors='replace'))
    return hits

def scan_history(root):
    hits, seen = [], set()
    commits = git(root, 'rev-list', '--all').split()
    for c in commits:
        meta = git(root, 'log', '-1', '--format=%an <%ae>%n%cn <%ce>%n%B', c)
        hits += scan_text('commit ' + c[:8] + ' message/author', meta)
        for line in git(root, 'ls-tree', '-r', c).splitlines():
            info, path = line.split('\t', 1)
            blob = info.split()[2]
            if blob in seen or skip(path):
                continue
            seen.add(blob)
            hits += scan_text(path + '@' + c[:8], git(root, 'cat-file', 'blob', blob, raw=True).decode('utf-8', errors='replace'))
    return hits, len(commits), len(seen)

def report(label, hits):
    for h in hits:
        print('  HIT %s [%s] %s' % h)
    print('%s %s (%d hits)' % (label, 'FAIL' if hits else 'PASS', len(hits)))
    return 1 if hits else 0

PLANTS = {
    'email': 'contact: someone@gmail.' + 'com',
    'phone': 'call 416-' + '867-5309',
    'home-path': 'path /Users/' + 'alice/notes',
    'ip': 'server 10.' + '1.2.3',
    'host': 'see internal.' + 'acme.io',
    'host-url-tld': 'fetch https://x.example-' + 'co.co/path',
    'host-bare-ca': 'see host' + '.ca',
    'token:sk-': 'k=' + 'sk-' + 'a' * 24,
    'token:ghp': 'k=' + 'ghp_' + 'a' * 24,
    'token:xox': 'k=' + 'xoxb-' + '1' * 12,
    'token:aws': 'k=' + 'AKIA' + 'A' * 16,
    'token:jwt': 'k=' + 'eyJhbGciOiJIUzI1.eyJzdWIiOiJ4MTIz.abcdefghij',
    'token:pem': '-----BEGIN ' + 'RSA PRIVATE KEY-----',
    'token:cookie': 'Cookie' + ': session=abc',
}

def run_git(d, *a):
    subprocess.run(['git', '-C', d, '-c', 'user.name=t', '-c', 'user.email=noreply@example.com', *a], check=True, capture_output=True)

def control(root):
    ok = True
    tmp = tempfile.mkdtemp(prefix='leakctl-')
    try:
        d = os.path.join(tmp, 'c')
        os.mkdir(d)
        run_git(d, 'init', '-q')
        Path(d, 'clean.txt').write_text('mail robin@example.com tel +1 555 0100 host example.com\n')
        run_git(d, 'add', '-A'); run_git(d, 'commit', '-qm', 'clean')
        if scan_tree(d):
            print('control: clean tree flagged: FAIL'); ok = False
        fired = {}
        for k, v in PLANTS.items():
            fired[k] = bool(scan_text('x.txt', v))
        global ALLOW
        saved = ALLOW
        ALLOW = {'api.allowed-example.io': {'ok/path.py'}}
        cases = {'allowed host, allowed path passes': not scan_text('ok/path.py', 'x api.allowed-example.io'),
                 'allowed host, other path FAILS': bool(scan_text('other.py', 'x api.allowed-example.io')),
                 'unlisted host, allowed path FAILS': bool(scan_text('ok/path.py', 'x api.unlisted-example.io'))}
        ALLOW = saved
        cases['reserved .invalid host passes'] = not scan_text('x.txt', 'see https://a.b.invalid/x and svc.test')
        cases['real-TLD host still FAILS'] = bool(scan_text('x.txt', 'see https://a.b.example-corp.com/x'))
        COMMIT_ALLOW.add(('abcdef12', 'api.allowed-example.io'))
        cases['commit-message waiver: that commit passes'] = not scan_text('commit abcdef12 message/author', 'api.allowed-example.io')
        cases['commit-message waiver: other commit FAILS'] = bool(scan_text('commit 12345678 message/author', 'api.allowed-example.io'))
        COMMIT_ALLOW.discard(('abcdef12', 'api.allowed-example.io'))
        for k, f in cases.items():
            print('control allow-list %-36s %s' % (k, 'fired' if f else 'DID NOT FIRE'))
            ok &= f
        for k, f in fired.items():
            print('control tree %-14s %s' % (k, 'fired' if f else 'DID NOT FIRE'))
            ok &= f
        Path(d, 'secret.txt').write_text(PLANTS['token:ghp'] + '\n')
        run_git(d, 'add', '-A'); run_git(d, 'commit', '-qm', 'add')
        run_git(d, 'rm', '-q', 'secret.txt'); run_git(d, 'commit', '-qm', 'remove')
        tree_clean = not scan_tree(d)
        hist, _, _ = scan_history(d)
        print('control history: tree clean after removal=%s, history hit=%s' % (tree_clean, bool(hist)))
        ok &= tree_clean and bool(hist)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('CONTROL ' + ('PASS (every plant fired)' if ok else 'FAIL'))
    return 0 if ok else 1

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'tree'
    root = sys.argv[2] if len(sys.argv) > 2 else '.'
    if mode == 'tree':
        sys.exit(report('G1', scan_tree(root)))
    if mode == 'history':
        h, nc, nb = scan_history(root)
        print('scanned %d commits, %d unique blobs' % (nc, nb))
        sys.exit(report('G2', h))
    if mode == 'control':
        sys.exit(control(root))
    sys.exit('usage: leak_scan.py tree|history|control [DIR]')
