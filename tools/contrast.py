#!/usr/bin/env python3
"""WCAG contrast gate. Reads colour tokens from web/app.css (light and dark) and each template's tokens.json.

Every text/background pair must reach 4.5:1. `--control` plants a 3:1 pair that must FAIL (exit 0 when it does).
"""
import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN = 4.5
CSS_PAIRS = [('fg', 'bg'), ('fg', 'surface'), ('muted', 'bg'), ('muted', 'surface'), ('accent', 'bg'),
             ('accent', 'surface'), ('success', 'bg'), ('success', 'surface'), ('warn', 'bg'), ('warn', 'surface'),
             ('error', 'bg'), ('error', 'surface'), ('on-accent', 'accent')]
TPL_PAIRS = [('ink', 'paper'), ('muted', 'paper'), ('accent', 'paper'), ('ink', 'rail'), ('muted', 'rail'),
             ('accent', 'rail')]


def parse_hex(v):
    v = v.strip().lstrip('#')
    if len(v) == 3:
        v = ''.join(c * 2 for c in v)
    if not re.fullmatch(r'[0-9a-fA-F]{6}', v):
        raise ValueError('not a hex colour: %r' % v)
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def luminance(rgb):
    def lin(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    la, lb = luminance(parse_hex(a)), luminance(parse_hex(b))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def css_themes(text):
    """Return {'light': {...}, 'dark': {...}} from app.css. Dark must be declared identically for the media query
    and for data-theme="dark"; a mismatch is reported as an error token set."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    light, dark_media, dark_attr = {}, {}, {}
    for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', text):
        sel = sel.strip()
        decls = dict(re.findall(r'--([\w-]+)\s*:\s*(#[0-9a-fA-F]{3,6})\s*;', body))
        if not decls or ':root' not in sel:
            continue
        if '[data-theme="dark"]' in sel:
            dark_attr.update(decls)
        elif ':not(' in sel:
            dark_media.update(decls)
        else:
            light.update(decls)
    return light, dark_media, dark_attr


def check(pairs, tokens, label):
    rows = []
    for fg, bg in pairs:
        if fg not in tokens or bg not in tokens:
            rows.append((label, fg, bg, tokens.get(fg), tokens.get(bg), 0.0, False, 'missing token'))
            continue
        r = ratio(tokens[fg], tokens[bg])
        rows.append((label, fg, bg, tokens[fg], tokens[bg], r, r >= MIN, ''))
    return rows


def gather(css_text, tpl_dir):
    rows, problems = [], []
    light, dm, da = css_themes(css_text)
    if dm != da:
        problems.append('dark theme differs between prefers-color-scheme and data-theme="dark"')
    rows += check(CSS_PAIRS, light, 'app.css light')
    rows += check(CSS_PAIRS, da, 'app.css dark')
    for d in sorted(Path(tpl_dir).glob('*/tokens.json')):
        t = json.loads(d.read_text('utf-8'))
        flat = dict(t.get('colors', {}))
        rows += check(TPL_PAIRS, flat, 'template %s' % d.parent.name)
    return rows, problems


def report(rows, problems):
    bad = 0
    for label, fg, bg, fv, bv, r, ok, note in rows:
        print('%s  %-22s %-10s on %-8s %s on %s  %5.2f:1 %s' % ('PASS' if ok else 'FAIL', label, fg, bg, fv, bv, r, note))
        bad += not ok
    for p in problems:
        print('FAIL  ' + p)
        bad += 1
    return bad


def main(argv):
    css_text = (ROOT / 'web' / 'app.css').read_text('utf-8')
    tpl_dir = ROOT / 'templates' / 'resume'
    if '--control' in argv:
        rows = check([('fg', 'bg')], {'fg': '#959595', 'bg': '#ffffff'}, 'control (3:1 planted)')
        bad = report(rows, [])
        if bad:
            print('control: FAIL fired as required')
            return 0
        print('control: the planted 3:1 pair did not fail, so the gate is broken')
        return 1
    rows, problems = gather(css_text, tpl_dir)
    if not rows:
        print('FAIL  no colour tokens found')
        return 1
    bad = report(rows, problems)
    print('contrast %s (%d pairs, minimum %.1f:1)' % ('FAIL' if bad else 'PASS', len(rows), MIN))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
