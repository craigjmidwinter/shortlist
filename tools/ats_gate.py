#!/usr/bin/env python3
"""Gate: the default resume layout reads back in the order it was laid out.

Renders the fixture profiles in the `classic` layout to PDF with the same browser call as an export, reads the
text back with `pdftotext -layout` (or pypdf when pdftotext is not installed) and fails when a line is missing,
out of order or read twice, when the two pdftotext modes disagree on the section headings, or when the contact
details are not within the first 300 characters. It FAILS, it does not skip, when this computer has no browser
or neither extractor: an unchecked resume is not a passing one.

  python3 tools/ats_gate.py
"""
import json, re, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import ats_check, render_resume as rr, tailor

FIXTURES = ['fixtures/robin-profile.json', 'tests/fixtures/robin-long.json', 'tests/fixtures/robin-full.json']
HEADINGS = ('Summary', 'Core Competencies', 'Experience', 'Projects', 'Skills', 'Education')


def headings(text):
    return [ln.strip() for ln in text.splitlines() if ln.strip().upper() in {h.upper() for h in HEADINGS}]


def check(profile, pdf):
    problems = list(ats_check.order_check(pdf, profile)['problems'])
    text, _pages, tool = ats_check.extract_text(pdf)
    flat = re.sub(r'\s+', ' ', text)
    c = profile.get('contact') or {}
    for k in ('email', 'phone'):
        if c.get(k) and c[k] not in flat[:300]:
            problems.append('the %s is not within the first 300 characters of the text' % k)
    if tool == 'pdftotext':
        plain = ats_check.extract_text(pdf, layout=False)[0]
        if headings(plain) != headings(text):
            problems.append('pdftotext and pdftotext -layout disagree on the order of the section headings')
    problems += ['a line of the text mixes a skill with a bullet: "%s"' % ln.strip()[:70] for ln in mixed_lines(text, profile)]
    return problems


def _outside(ln, bullet):
    """The text of a line with this bullet's own text taken out: from where the bullet's first 40 characters start,
    as far as the line keeps matching the bullet. None when the bullet does not start in this line."""
    i = ln.find(bullet[:40])
    if i < 0:
        return None
    j = i
    while j < len(ln) and j - i < len(bullet) and ln[j] == bullet[j - i]:
        j += 1
    return ln[:i] + ' ' + ln[j:]


def mixed_lines(text, profile):
    """Lines of the read-back text where a skill sits beside a bullet: a skill name in the line but outside that
    bullet's own text (a skill column read into the bullet's line). A bullet that names a skill in its own words
    ("built it in Python") is the person's line as written, never a mix."""
    skills = [s['name'] for s in profile.get('skills') or [] if len(s['name']) > 3]
    bullets = [b['text'] for r in rr.renderable(profile)['roles'] for b in r['bullets']]
    out = []
    for ln in text.splitlines():
        rests = [r for r in (_outside(ln, b) for b in bullets) if r is not None]
        if any(s in r for r in rests for s in skills):
            out.append(ln)
    return out


def gate_profile(profile, pdf):
    """(fitted profile, problems) for one profile: fit it to two pages as an export does, print it, and check the
    FITTED profile against the file. A bullet the fit took off is not on the page, so it is never 'missing'. A
    re-measure on another knowledge base calls this, so it checks the same thing as the gate."""
    fitted, _, _ = tailor.fit_export(tailor.whole_draft(profile), profile, 2, tailor.measured(profile, 'classic'))
    shown = tailor.draft_to_profile(fitted, profile)
    rr.export_pdf(rr.render_html(shown, 'classic'), pdf)
    return shown, check(shown, pdf)


def main():
    if not ats_check.extractor():
        print('FAIL ats: ' + ats_check.NO_EXTRACTOR)
        return 1
    if not rr.find_browser():
        print('FAIL ats: no browser was found to print the resume to PDF (set CHROME_BIN), so the reading order was not checked.')
        return 1
    bad = 0
    with tempfile.TemporaryDirectory() as d:
        for i, name in enumerate(FIXTURES):
            profile = json.loads((ROOT / name).read_text('utf-8'))
            pdf = Path(d) / ('resume-%d.pdf' % i)
            profile, problems = gate_profile(profile, pdf)
            bad += len(problems)
            print('%s ats: %s (%d pages, read with %s)' % ('FAIL' if problems else 'PASS', name, rr.page_count(pdf), ats_check.extractor()))
            for p in problems:
                print('     ' + p)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
