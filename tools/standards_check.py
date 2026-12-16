#!/usr/bin/env python3
"""G9 standards check. Usage: standards_check.py [check|control] [DIR]"""
import re, shutil, subprocess, sys, tempfile
from pathlib import Path

REQUIRED = ['LICENSE', 'README.md', 'AGENTS.md', 'CLAUDE.md', 'SECURITY.md', 'CONTRIBUTING.md', '.github/workflows/ci.yml']

def check(root):
    root = Path(root)
    bad = []
    for f in REQUIRED:
        if not (root / f).is_file():
            bad.append('missing ' + f)
    if (root / 'LICENSE').is_file() and 'MIT License' not in (root / 'LICENSE').read_text('utf-8'):
        bad.append('LICENSE is not MIT')
    if (root / 'CLAUDE.md').is_file() and (root / 'CLAUDE.md').read_text('utf-8').strip() != '@AGENTS.md':
        bad.append('CLAUDE.md is not exactly @AGENTS.md')
    if (root / 'README.md').is_file():
        r = (root / 'README.md').read_text('utf-8')
        for h in ('## Quickstart', '## Outbound calls', '## Limits'):
            if h not in r:
                bad.append('README lacks ' + h)
    if (root / '.github/workflows/ci.yml').is_file():
        ci = (root / '.github/workflows/ci.yml').read_text('utf-8')
        for need in ('leak_scan.py tree', 'leak_scan.py history', 'fleet_scan.py scan', 'fleet_scan.py scope', 'unittest', 'quickstart_check'):
            if need not in ci:
                bad.append('CI does not run ' + need)
    return bad

def control():
    tmp = tempfile.mkdtemp(prefix='stdctl-')
    try:
        src = Path(__file__).resolve().parent.parent
        for f in REQUIRED:
            if (src / f).is_file():
                (Path(tmp) / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src / f, Path(tmp) / f)
        (Path(tmp) / 'SECURITY.md').unlink()
        bad = check(tmp)
        fired = any('SECURITY.md' in b for b in bad)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('control drop-a-file: ' + ('fired' if fired else 'DID NOT FIRE'))
    print('CONTROL ' + ('PASS' if fired else 'FAIL'))
    return 0 if fired else 1

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if mode == 'control':
        sys.exit(control())
    bad = check(sys.argv[2] if len(sys.argv) > 2 else '.')
    for b in bad:
        print('  PROBLEM ' + b)
    print('G9 standards %s (%d problems); contrast is checked by tools/contrast.py' % ('FAIL' if bad else 'PASS', len(bad)))
    sys.exit(1 if bad else 0)
