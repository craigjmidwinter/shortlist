#!/usr/bin/env python3
"""G4 no-coupling scan and G8 scope scan. Usage: fleet_scan.py [scan|scope|control] [DIR]"""
import hashlib, re, secrets, subprocess, sys, tempfile, shutil, os
from pathlib import Path

# The words this gate refuses are not written here, whole or in pieces: only salted SHA-256 digests of their
# lower-cased forms. A file is cut into candidates (each word; each word with the character after it; each two
# neighbouring words with the character between them, whole and cut to JOINED; each run of WINDOW letters inside a
# word), and a candidate
# whose digest is in FORMS is a hit. Single words and two-word forms are matched the same way.
SALT = '90de575814bdcbb91391a88f4f5760c3'
FORMS = frozenset((
    '3509d3a0aa26a9b4722fb011aeecb710b076e1db0ff63e176e6a57c83e566a3e',
    'a07e214ec14fbf00593b6f0d9ac6a9e0b02fc87d28b9bbfbf29178a0d26949a0',
    '707006ea051475495155501976a31616473e00ea66daf59d19db755c4fcd1024',
    '5ca84461ddf4b5cf6184970245b185d61b3a02e5753c23161afe01919472fc6a',
    'aa2d8bf4639fb485d823f47fabdb780a30b4b0dc16c4f08186488d57f1df0328',
    'beb2b1fd6e10653fceccf0ea35883bef7f28895489beef7b94ffe9746defe4c1',
    '37e2c18ed8d5ee2572ff2d5e88997031003f8901eacc6bb15f2db3995f61d549',
    'f052f8288d337b109c21cc301751ee7fdece594bca65a8d8683c69aca99f1c21',
))
WINDOW = 8
JOINED = ((3, 7),)   # (letters kept from the end of one word, from the start of the next) for a two-word form inside longer words
_TOKEN = re.compile(r'[a-z0-9]+')
_seen = {}


def digest(text, salt=SALT):
    return hashlib.sha256((salt + '\0' + text.lower()).encode()).hexdigest()


def _is_form(cand, forms, salt):
    key = (salt, cand)
    if key not in _seen:
        _seen[key] = digest(cand, salt)
    return _seen[key] in forms


def word_hits(text, forms=FORMS, salt=SALT):
    """The pieces of the text whose digest is one of the forms, in order of appearance."""
    low, out, prev = text.lower(), [], None
    for m in _TOKEN.finditer(low):
        tok, end = m.group(0), m.end()
        cands = [tok]
        if end < len(low):
            cands.append(tok + low[end])
        if prev is not None and m.start() - prev.end() == 1:
            cands.append(prev.group(0) + low[prev.end()] + tok)
            cands += [prev.group(0)[-a:] + low[prev.end()] + tok[:b] for a, b in JOINED if len(prev.group(0)) > a or len(tok) > b]
        if len(tok) >= WINDOW and tok.isalpha():
            cands += [tok[i:i + WINDOW] for i in range(len(tok) - WINDOW + 1)]
        out += [c for c in dict.fromkeys(cands) if _is_form(c, forms, salt)]
        prev = m
    return out


class Words:
    """The word rule, with the same search() a regular expression rule has."""
    def __init__(self, forms=FORMS, salt=SALT):
        self.forms, self.salt = forms, salt

    def search(self, text):
        hits = word_hits(text, self.forms, self.salt)
        return _Hit(hits[0]) if hits else None


class _Hit:
    def __init__(self, text):
        self.text = text

    def group(self, _n=0):
        return self.text


FLEET = Words()
SCOPE = {
    'form post': re.compile(r'requests\.post\(|urlopen\([^)]*data\s*=|method\s*=\s*[\'"]POST[\'"]'),
    'login': re.compile(r'(?i)\b(?:login|log_in|signin|sign_in)\s*\(|/(?:login|signin)\b'),
    'cookie': re.compile(r'(?i)\bcookiejar\b|document\.cookie|\bbrowser_cookie|cookies\s*='),
    'browser profile': re.compile(r'(?i)\b(?:playwright|selenium|puppeteer)\b|user-data-dir|chrome[/\\]User Data'),
    'linkedin fetch': re.compile(r'(?i)linkedin\.com/(?:jobs-guest|voyager|jobs/view)'),
}
# This file is scanned like every other: it holds no word the gate refuses. Its own scope patterns are the one waiver.
SELF = ('tools/fleet_scan.py',)
# (rule name, path test, reason). A rule is waived only where its path test holds.
ALLOW = [
    ('browser profile', lambda f: f in ('core/render_resume.py', 'tests/gates_test.py'),
     'headless export uses a fresh mkdtemp --user-data-dir removed after, never a real profile (proved by tests/gates_test.py, which names the flag to check it)'),
    ('browser profile', lambda f: f == 'tools/screenshots.py',
     'the screenshot tool drives a local headless browser over a pipe (no port) with a fresh mkdtemp browser data folder that it deletes, never a real profile, and it opens only the local app with demo data (proved by tests/gates_test.py)'),
    ('form post', lambda f: f.startswith('tests/') and f.endswith('.py'),
     'tests POST to the local 127.0.0.1 server only'),
]

def files(root):
    out = subprocess.run(['git', '-C', root, 'ls-files'], capture_output=True, text=True).stdout.split('\n')
    return [f for f in out if f and not f.endswith(('.png', '.pdf')) and not f.startswith('web/vendor/')]

def scan(root, rules):
    hits = []
    for f in files(root):
        t = Path(root, f).read_text('utf-8', errors='replace')
        for name, rx in rules.items():
            if name != 'fleet' and f in SELF:
                continue   # the scope patterns are written out in this file; the word rule still reads it
            if rx.search(t) and not any(n == name and ok(f) for n, ok, _ in ALLOW):
                hits.append((f, name, rx.search(t).group(0)))
    return hits

def show(label, hits):
    for h in hits:
        print('  HIT %s [%s] %s' % h)
    print('%s %s (%d hits)' % (label, 'FAIL' if hits else 'PASS', len(hits)))
    return 1 if hits else 0

def control():
    tmp = tempfile.mkdtemp(prefix='fleetctl-')
    ok = True
    try:
        subprocess.run(['git', '-C', tmp, 'init', '-q'], check=True)
        Path(tmp, 'a.py').write_text('import requests\nrequests' + '.post("https://careers.example.com/apply", data={})\n')
        # the word rule is proved with words made up here and now: nothing the gate refuses is written in this file.
        # One of each kind of form: a whole word, a word and the character after it, two words, a run inside a word.
        salt = secrets.token_hex(8)
        made = ['q' + secrets.token_hex(4) for _ in range(4)]
        run = ''.join(secrets.choice('bcdfghjkmnpqrstvwxz') for _ in range(WINDOW))
        planted = Words(frozenset(digest(x, salt) for x in (made[0], made[1] + '-', made[2] + '-' + made[3], run)), salt)
        lines = [made[0] + ' hello', made[1] + '-send hello', made[2] + '-' + made[3], 'pre' + run + 'post']
        for n, line in enumerate(lines):
            Path(tmp, 'b%d.sh' % n).write_text(line + '\n')
        Path(tmp, 'clean.sh').write_text('x' + made[0] + ' ' + made[1] + ' send ' + made[3] + '-' + made[2] + ' ' + run[1:] + '\n')
        subprocess.run(['git', '-C', tmp, 'add', '-A'], check=True)
        found = sorted(h[0] for h in scan(tmp, {'fleet': planted}))
        g4 = found == ['b0.sh', 'b1.sh', 'b2.sh', 'b3.sh'] and not scan(tmp, {'fleet': FLEET})   # each plant fires; near misses and the real list do not
        g8 = bool(scan(tmp, SCOPE))
        Path(tmp, 'tests').mkdir(); Path(tmp, 'tests', 't.py').write_text("method" + "='POST'\n")
        subprocess.run(['git', '-C', tmp, 'add', '-A'], check=True)
        hits = scan(tmp, SCOPE)
        a1 = not any(h[0] == 'tests/t.py' for h in hits)
        a2 = any(h[0] == 'a.py' for h in hits)
        print('control allow: tests/ POST waived %s, same pattern elsewhere flagged %s' % (a1, a2))
        print('control G4 %s, control G8 %s' % ('fired' if g4 else 'DID NOT FIRE', 'fired' if g8 else 'DID NOT FIRE'))
        ok = g4 and g8 and a1 and a2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('CONTROL ' + ('PASS' if ok else 'FAIL'))
    return 0 if ok else 1

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'scan'
    root = sys.argv[2] if len(sys.argv) > 2 else '.'
    if mode == 'scan':
        sys.exit(show('G4', scan(root, {'fleet': FLEET})))
    if mode == 'scope':
        sys.exit(show('G8', scan(root, SCOPE)))
    sys.exit(control())
