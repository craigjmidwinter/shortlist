"""ATS check: does the exported resume PDF read cleanly to an applicant-tracking parser?

Looks at page count, extractable text, contact details, standard section order, date ranges and whether the
user's name leads the text, and reports coverage of the posting's keywords. The upload file name comes from
the profile's contact name ("Resume.pdf" when blank). Job folders live under the data folder.
"""
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

from . import paths
from . import profile as _profile

MAX_PAGES = 2
EXPECTED_SECTIONS = ['experience', 'skills', 'education']
DATE_RX = re.compile('\\b(19|20)\\d{2}\\s*[-–—]\\s*((?:[A-Za-z]{3,9}\\.?\\s+)?(19|20)\\d{2}|present)\\b', re.I)
STOPWORDS = set('\na an and are as at be by for from has have in is it its of on or that the this to with\nyou your we our will can able should would about across into their they them los more\nmost other than then there these those what when where which who why how any all each\nrole team work working experience years year strong plus etc via using use used need\n'.split())

def contact_name(profile=None):
    if profile is None:
        try:
            profile = _profile.load()
        except _profile.ProfileError:
            return ''
    c = profile.get('contact') if isinstance(profile, dict) else None
    n = c.get('name') if isinstance(c, dict) else ''
    return n.strip() if isinstance(n, str) else ''


def upload_name(profile=None):
    """File name of the exported resume: "<Name> Resume.pdf", or "Resume.pdf" when the name is blank."""
    n = re.sub('[^\\w .-]+', '', contact_name(profile)).strip().lstrip('.').strip()
    return f'{n} Resume.pdf' if n else 'Resume.pdf'


def cover_name(profile=None):
    """File name of the exported cover note: "<Name> Cover Note.pdf", or "Cover Note.pdf" when the name is blank."""
    n = re.sub('[^\\w .-]+', '', contact_name(profile)).strip().lstrip('.').strip()
    return f'{n} Cover Note.pdf' if n else 'Cover Note.pdf'


class NoExtractor(RuntimeError):
    """Neither pdftotext nor pypdf is on this computer, so a PDF's text cannot be read back."""


NO_EXTRACTOR = ('The reading-order check needs pdftotext (from poppler) or the Python package pypdf, and neither is '
                'on this computer. Install one of them, then export again.')


def extractor():
    """'pdftotext' when that program is installed, else 'pypdf' when it can be imported, else ''."""
    if shutil.which('pdftotext'):
        return 'pdftotext'
    try:
        import pypdf  # noqa: F401
        return 'pypdf'
    except ImportError:
        return ''


def extract_text(path, layout=True):
    """(text, pages, tool) of a PDF as an applicant-tracking system would read it: `pdftotext -layout` when it is
    installed, else pypdf. Raises NoExtractor when neither is available; this check never passes by being skipped."""
    tool = extractor()
    if tool == 'pdftotext':
        argv = ['pdftotext'] + (['-layout'] if layout else []) + ['-enc', 'UTF-8', str(path), '-']
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        if r.returncode != 0:
            raise RuntimeError('pdftotext could not read the PDF.')
        text = r.stdout.decode('utf-8', 'replace')
        return text, max(1, text.count('\f')), tool
    if tool == 'pypdf':
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return '\n'.join((p.extract_text() or '' for p in reader.pages)), len(reader.pages), tool
    raise NoExtractor(NO_EXTRACTOR)


def pdf_text(path):
    text, pages, _tool = extract_text(path)
    return text, pages


def _flat(s):
    return re.sub(r'\s+', ' ', re.sub('[\u2022\u25cf\u25aa\u00b7\f]', ' ', s or '')).strip()


def reading_order(text, lines):
    """Problems (plain sentences) when the extracted text does not hold `lines` in order: the name, the contact
    line, then each section's lines, every one exactly once. [] when the order is right."""
    flat, problems, at = _flat(text).lower(), [], 0   # headings print in capitals: case does not matter
    for ln in lines:
        want = _flat(ln).lower()
        if not want:
            continue
        i = flat.find(want, at)
        if i == -1:
            where = flat.find(want)
            problems.append(('out of order in the PDF text: "%s"' if where != -1 else 'missing from the PDF text: "%s"') % _flat(ln)[:70])
            continue
        at = i + len(want)
    counts = Counter(_flat(x) for x in lines)
    for want, n in counts.items():
        if len(want) > 25 and flat.count(want.lower()) > n:
            problems.append('read more than once in the PDF text: "%s"' % want[:70])
    return problems


def order_check(pdf, profile, order=None):
    """Reading order of an exported classic resume against the profile it was rendered from.
    Returns {'ok', 'problems', 'tool'}; raises NoExtractor when the PDF text cannot be read on this computer."""
    from . import render_resume
    text, _pages, tool = extract_text(pdf)
    problems = reading_order(text, render_resume.source_lines(profile, order))
    return {'ok': not problems, 'problems': problems, 'tool': tool}

def jd_keywords(job_md, top=40):
    m = re.search('## Full posting\\n(.*)', job_md, re.S)
    text = m.group(1) if m else job_md
    words = re.findall('[A-Za-z][A-Za-z0-9+#./-]{2,}', text.lower())
    counts = Counter((w.strip('.') for w in words if w not in STOPWORDS and len(w) > 2))
    return [w for w, _ in counts.most_common(top)]

def check(job_dir, profile=None, say=print, kind='resume'):
    """kind='cover' checks a cover note PDF: one page, readable text, contact details, name first; no resume sections or dates."""
    job_dir = Path(job_dir)
    cover = kind == 'cover'
    pdf = job_dir / 'upload' / (cover_name(profile) if cover else upload_name(profile))
    if not pdf.exists():
        say(f'  {job_dir.name}: no PDF yet, export the resume first')
        return
    text, pages = pdf_text(pdf)
    flat = re.sub('\\s+', ' ', text).lower()
    problems, notes = ([], [])
    say(f'\n{job_dir.name}')
    say(f'  pages: {pages}   extracted: {len(text):,} chars')
    if len(text) < (150 if cover else 800):
        problems.append('very little text extracted; the PDF may be rendering as an image')
    if cover and pages > 1:
        problems.append(f'{pages} pages; a cover note should fit one page')
    elif pages > MAX_PAGES:
        problems.append(f'{pages} pages; trim to {MAX_PAGES}. Page 3 is rarely read')
    if not re.search('[\\w.+-]+@[\\w-]+\\.[\\w.]+', text):
        problems.append('no parseable email address')
    if not re.search('\\+?\\d[\\d\\s().-]{7,}\\d', text):
        problems.append('no parseable phone number')
    positions = {}
    for s in ([] if cover else EXPECTED_SECTIONS):
        i = flat.find(s)
        if i == -1:
            problems.append(f"missing a standard '{s.title()}' heading")
        else:
            positions[s] = i
    if 'experience' in positions and 'education' in positions:
        if positions['experience'] > positions['education']:
            problems.append('Education appears before Experience; parsers expect the reverse')
    dates = DATE_RX.findall(text)
    if cover:
        pass
    elif len(dates) < 2:
        problems.append(f'only {len(dates)} parseable employment date ranges found')
    else:
        notes.append(f'{len(dates)} parseable date ranges')
    head = re.sub('\\s+', ' ', text[:200]).strip()
    name = contact_name(profile)
    parts = [w for w in re.split('\\s+', name.lower()) if len(w) > 1]
    if not parts:
        notes.append('no name in the profile, name position not checked')
    elif not any(w in head.lower() for w in parts):
        problems.append(f'name not at the top of extracted text; got {head[:60]!r}')
    else:
        notes.append('name extracts first, reading order is correct')
    if 'gaps' in flat or 'do not paper over' in flat:
        problems.append('INTERNAL NOTES LEAKED INTO THE PDF')
    for leak in ('borderline', 'tailored:', 'branch:'):
        if leak in flat:
            problems.append(f'internal field {leak!r} leaked into the PDF')
    job_md = job_dir / 'job.md'
    if job_md.exists():
        kws = jd_keywords(job_md.read_text('utf-8'))
        hit = [k for k in kws if k in flat]
        miss = [k for k in kws if k not in flat]
        pct = len(hit) / len(kws) * 100 if kws else 0
        say(f'  JD keyword coverage: {len(hit)}/{len(kws)} ({pct:.0f}%)')
        say(f'    missing: {', '.join(miss[:18])}')
    for n in notes:
        say(f'  ok   {n}')
    for p in problems:
        say(f'  WARN {p}')
    if not problems:
        say('  no ATS problems found')

def page_count(job_dir, profile=None):
    pdf = Path(job_dir) / 'upload' / upload_name(profile)
    try:
        return pdf_text(pdf)[1] if pdf.exists() else 0
    except Exception:
        return 0

def _unsent(job_dir):
    m = re.search('^status:\\s*(\\S+)', (job_dir / 'job.md').read_text('utf-8') if (job_dir / 'job.md').exists() else '', re.M)
    return (m.group(1) if m else 'discovered') in ('discovered', 'tailored')

def all_rendered(profile=None):
    jobs = paths.jobs_dir()
    if not jobs.is_dir():
        return []
    name = upload_name(profile)
    return sorted((d for d in jobs.iterdir() if d.is_dir() and (d / 'upload' / name).exists()))


def overlong(profile=None):
    """Job folders with an unsent resume whose PDF runs past MAX_PAGES."""
    return [d for d in all_rendered(profile) if _unsent(d) and page_count(d, profile) > MAX_PAGES]
