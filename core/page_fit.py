"""Page fit: render, measure the PDF, fit with spacing first, and only then change content.

The rule, for every export and preview, in the chosen design and page size:
1. Render, then measure the PDF: the page count, the last-page fill (the share of the text area used, from
   `pdftotext -bbox-layout`) and the page-break defects (below).
2. Fit with spacing first, within each band around the design's own values (resume_style.FIT_BANDS): line height
   within +-0.07, the gaps between sections and roles in quarter steps from -1 to +1, the body size within +-0.3 pt
   (never with "Exact size"). At most SPACING_RENDERS renders. The goal: the page count is the target and the last
   page is LO to HI full, with no defect.
3. Only then change content: trim (the order of tailor._trim) is measured at the tightest spacing, so it cuts only
   what no spacing in the band can hold, and a bullet that fit before is never dropped. After a cut, back to 2.
4. Page-break defects, measured on the PDF, not only asked of CSS: a role or section heading as the last line of a
   page, a single bullet of a role alone at the top or the bottom of a page, a bullet split across pages. A defect
   drives a spacing retry; one that no step in the band removes is reported in the cut list.
5. Never a page over the target, clipped text, a full role heading with nothing under it, or a step outside its
   band (resume_style.fit_values refuses one).

Without pdftotext the fill comes from the PDF's own text positions (render_resume.pdf_layout) and defects are not
measured (None). Without a browser nothing here runs: the callers keep the estimate.
"""
import bisect
import html
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from . import render_resume as rr

LO, HI, MID = 0.85, 0.97, 0.91          # the last-page fill band, and the point the search aims at
SPACING_RENDERS = 6                      # renders the spacing fit may spend, the first (the design as is) included
MARGIN_Y = 36.0                          # @page margin, top and bottom (0.5 in), in PDF points
ASIDE_W = 151.2                          # the side column's text width (2.1 in)
ROLE_SECTIONS = ('experience', 'projects')


# ---- spacing -----------------------------------------------------------------------------------------------

def knobs(t, exact=False):
    """The spacing steps at looseness t in [-1, 1] (-1 the tightest, 0 the design as is, +1 the loosest), each
    snapped to its own step: line height in 0.01, gaps in quarter steps, size in 0.1 pt (0 with exact size)."""
    t = max(-1.0, min(1.0, float(t)))
    return {'lh': round(round(0.07 * t / 0.01) * 0.01, 2), 'gap': round(4 * t) / 4,
            'size': 0.0 if exact else round(round(0.3 * t / 0.1) * 0.1, 1)}


def _key(k):
    return (k['lh'], k['gap'], k['size'])


# ---- what the document holds -------------------------------------------------------------------------------

class Unit:
    """One laid-out block of the document: its kind, its text, the column it sits in, its section and entry."""
    __slots__ = ('kind', 'text', 'flow', 'section', 'entry', 'compact')

    def __init__(self, kind, flow, section, entry, compact):
        self.kind, self.text, self.flow, self.section, self.entry, self.compact = kind, '', flow, section, entry, compact

    def __repr__(self):
        return 'Unit(%s, %r)' % (self.kind, self.text[:30])


class _Units(HTMLParser):
    OWN = ('h1', 'h2', 'h3', 'p', 'li')
    KIND = {'org': 'org', 'deg': 'title', 'headline': 'header', 'contact': 'header', 'line': 'line'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.units, self.stack, self.body, self.cur, self.entries = [], [], False, None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'body':
            self.body = True
            return
        if not self.body or tag in ('br', 'img'):
            return
        cls = (a.get('class') or '').split()
        if tag == 'article':
            self.entries += 1
        self.stack.append((tag, cls, a.get('data-section')))
        if tag in self.OWN and self.cur is None:
            kind = {'h1': 'name', 'h2': 'heading', 'h3': 'title', 'li': 'bullet'}.get(tag) or next(
                (self.KIND[c] for c in cls if c in self.KIND), 'para')
            flow = 'aside' if any(t == 'aside' for t, _, _ in self.stack) else 'main'
            section = next((s for t, _, s in reversed(self.stack) if t == 'section' and s), '')
            art = next(((i, c) for i, (t, c, _) in enumerate(reversed(self.stack)) if t == 'article'), None)
            entry = self.entries if art is not None else 0
            self.cur = (tag, len(self.stack), Unit(kind, flow, section, entry, bool(art and 'compact' in art[1])))

    def handle_endtag(self, tag):
        if not self.body or not self.stack:
            return
        if self.cur is not None and tag == self.cur[0] and len(self.stack) == self.cur[1]:
            self.units.append(self.cur[2])
            self.cur = None
        while self.stack:
            t = self.stack.pop()[0]
            if t == tag:
                break

    def handle_data(self, data):
        if self.cur is not None:
            self.cur[2].text += data


def units(doc):
    """The document's blocks in order: [Unit], header, headings, entry lines, bullets, lines, paragraphs."""
    p = _Units()
    p.feed(doc)
    p.close()
    return [u for u in p.units if _norm(u.text)]


def empty_headings(us):
    """Role or project entries printed as a full heading with nothing under it (a compact one-line role is fine)."""
    seen, bullets = {}, set()
    for u in us:
        if u.entry and u.section in ROLE_SECTIONS:
            if u.kind in ('org', 'title') and not u.compact:
                seen.setdefault(u.entry, u.text)
            elif u.kind == 'bullet':
                bullets.add(u.entry)
    return [t for e, t in seen.items() if e not in bullets]


def _norm(s):
    return ''.join(c for c in (s or '').casefold() if c.isalnum())


# ---- what the PDF holds ------------------------------------------------------------------------------------

_PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
_LINE = re.compile(r'<line xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</line>', re.S)
_WORD = re.compile(r'<word [^>]*>(.*?)</word>', re.S)


def bbox_lines(pdf):
    """([(width, height)], [(page, xMin, yMin, yMax, text)]) from pdftotext -bbox-layout; None without pdftotext."""
    if not shutil.which('pdftotext'):
        return None
    r = subprocess.run(['pdftotext', '-q', '-bbox-layout', str(pdf), '-'], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=60)
    if r.returncode != 0:
        return None
    out = r.stdout.decode('utf-8', 'replace')
    sizes, lines = [], []
    for n, m in enumerate(_PAGE.finditer(out), 1):
        sizes.append((float(m.group(1)), float(m.group(2))))
        for x0, y0, _x1, y1, body in _LINE.findall(m.group(3)):
            text = ' '.join(html.unescape(w) for w in _WORD.findall(body))
            lines.append((n, float(x0), float(y0), float(y1), text))
    return sizes, lines


class Layout:
    """The measure of one print: pages, fill (0-1, of the last page's text area), defects ([{kind, page, text}] or
    None when not measured), empty (full role headings with nothing under them), coverage (the share of the
    document's text found in the PDF), how ('pdftotext' or 'pdf') and the PDF itself."""

    def __init__(self, pages, fill, defects, empty, coverage, how, pdf=b''):
        self.pages, self.fill, self.defects, self.empty = pages, fill, defects, empty
        self.coverage, self.how, self.pdf = coverage, how, pdf

    def count(self):
        """As a render_resume.PageCount, for the trim and fill code."""
        c = rr.PageCount(self.pages)
        c.fill = self.fill
        return c

    def summary(self):
        return {'pages': self.pages, 'fill': None if self.fill is None else round(100 * self.fill, 1),
                'defects': self.defects, 'empty_headings': len(self.empty), 'measured_by': self.how}


def analyse(doc, sizes, lines):
    """Layout fields from the document and the PDF's lines: fill, defects, coverage (see Layout)."""
    us = units(doc)
    pages = len(sizes)
    width, height = sizes[-1]
    side = 43.2 if 'margin:0.5in 0.6in' in doc else 39.6
    aside_x = width - side - ASIDE_W - 3 if '<aside>' in doc else float('inf')
    last = [y1 for p, _x, _y, y1, t in lines if p == pages and _norm(t)]
    fill = min(1.0, max(0.0, (max(last) - MARGIN_Y) / (height - 2 * MARGIN_Y))) if last else 0.0
    defects, matched, total = [], 0, 0
    for flow in ('main', 'aside'):
        idx = [i for i, u in enumerate(us) if u.flow == flow]
        if not idx:
            continue
        starts, stream = [], ''
        for i in idx:
            starts.append(len(stream))
            stream += _norm(us[i].text)
        total += len(stream)
        mine = sorted(((p, y0, x0, t) for p, x0, y0, _y1, t in lines
                       if (x0 >= aside_x) == (flow == 'aside') and _norm(t)), key=lambda l: (l[0], round(l[1], 1), l[2]))
        pos, placed = 0, []
        for p, _y, _x, t in mine:
            n = _norm(t)
            at = pos if stream.startswith(n, pos) else stream.find(n, pos, pos + len(n) + 400)
            if at < 0:
                continue
            placed.append((p, idx[bisect.bisect_right(starts, at) - 1]))
            matched += len(n)
            pos = at + len(n)
        defects += _defects(us, placed)
    coverage = matched / total if total else 1.0
    return fill, defects, coverage, empty_headings(us)


def _defects(us, placed):
    """Page-break defects of one column from its lines in order [(page, unit index)]."""
    out = []
    pages_of = {}
    for p, u in placed:
        pages_of.setdefault(u, set()).add(p)

    def add(kind, page, u):
        out.append({'kind': kind, 'page': page, 'entry': us[u].entry, 'text': ' '.join(us[u].text.split())[:80]})
    for (p, u), (q, v) in zip(placed, placed[1:]):
        if q == p:
            continue
        a, b = us[u], us[v]
        if a.kind in ('heading', 'org', 'title') and u != v:
            add('heading_at_page_end', p, u)
        if u == v and a.kind == 'bullet':
            add('bullet_split', p, u)
        if a.entry and a.entry == b.entry and a.kind in ('bullet', 'org', 'title') and b.kind == 'bullet':
            bullets = [i for i, x in enumerate(us) if x.entry == a.entry and x.kind == 'bullet' and i in pages_of]
            before = [i for i in bullets if min(pages_of[i]) <= p]
            after = [i for i in bullets if max(pages_of[i]) >= q]
            if len(bullets) > 1 and len(before) == 1:
                add('lone_bullet_at_page_end', p, before[0])
            if len(bullets) > 1 and len(after) == 1:
                add('lone_bullet_at_page_top', q, after[0])
    return out


def measure(doc):
    """Print the document with the local browser and measure the PDF (Layout). Raises RenderError without one."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / 'measure.pdf'
        rr.export_pdf(doc, out)
        pages = rr.page_count(out)
        data = out.read_bytes()
        got = bbox_lines(out)
        if got and got[0]:
            sizes, lines = got
            fill, defects, coverage, empty = analyse(doc, sizes, lines)
            return Layout(len(sizes), fill, defects, empty, coverage, 'pdftotext', data)
        count = rr.pdf_layout(out, doc, pages)
        return Layout(pages, count.fill, None, empty_headings(units(doc)), None, 'pdf', data)


# ---- defect repair: keep one entry together where the PDF showed a bad break ---------------------------------

HOLD_CSS = {
    'lone_bullet_at_page_top': '.hold-t>ul.rest>li:last-child{break-before:avoid}',
    'lone_bullet_at_page_end': '.hold-e>ul.rest>li:first-child{break-before:avoid}',
    'bullet_split': '.hold-s li{break-inside:avoid}',
    'heading_at_page_end': '.hold-h>.keep{break-inside:avoid}',
}
HOLD_CLASS = {'lone_bullet_at_page_top': 'hold-t', 'lone_bullet_at_page_end': 'hold-e', 'bullet_split': 'hold-s',
              'heading_at_page_end': 'hold-h'}


def holds_for(defects):
    """{(entry ordinal, defect kind)} for the measured defects that sit in an entry (a role or a project)."""
    return frozenset((d['entry'], d['kind']) for d in defects or () if d.get('entry'))


def hold(doc, holds):
    """The document with each held entry asked to keep together at the break the PDF showed: only those entries,
    only that break; a document with no defect is printed exactly as designed."""
    if not holds:
        return doc
    by_entry = {}
    for entry, kind in holds:
        by_entry.setdefault(entry, set()).add(HOLD_CLASS[kind])
    parts = doc.split('<article class="entry')
    for entry, classes in by_entry.items():
        if 0 < entry < len(parts):
            parts[entry] = ' ' + ' '.join(sorted(classes)) + parts[entry] if parts[entry][:1] in ('"', ' ') else parts[entry]
    css = ''.join(HOLD_CSS[k] for k in sorted({k for _e, k in holds}))
    return '<article class="entry'.join(parts).replace('</style>', css + '</style>', 1)


# ---- step 2: fit with spacing ------------------------------------------------------------------------------

class Trial:
    __slots__ = ('t', 'spacing', 'doc', 'layout', 'holds')

    def __init__(self, t, spacing, doc, layout, holds=frozenset()):
        self.t, self.spacing, self.doc, self.layout, self.holds = t, spacing, doc, layout, holds

    def height(self):
        """The printed length in pages: whole pages before the last, then the last page's fill."""
        return self.layout.pages - 1 + (self.layout.fill or 0)


def flaws(layout):
    return len(layout.defects or []) + len(layout.empty)


def in_band(layout, target):
    return layout.pages == target and layout.fill is not None and LO <= layout.fill <= HI


def good(layout, target):
    return in_band(layout, target) and not flaws(layout)


def rank(trial, target):
    """Sort key, best first: never over the target; in the band; fewest defects; then the closest to the middle
    of the band (for a short profile that is the loosest spacing, as the rule asks)."""
    lay = trial.layout
    return (lay.pages > target, not in_band(lay, target), flaws(lay),
            0 if in_band(lay, target) else abs(trial.height() - (target - 1 + MID)), -trial.t)


def pitch_ratio(style):
    """A function spacing -> the printed length relative to the design as is, from the line pitch and the gaps:
    the first guess of the search, so its renders go to the band and not to its ends."""
    from .resume_style import PRESETS
    from .render_resume import SPACING
    lead = 1.36 if style == PRESETS['Folio'] else 1.33 if style['body'] == 'serif' else 1.30
    size = style['size']

    def ratio(k):
        lines = ((lead + k['lh']) * (size + k['size'])) / (lead * size)
        return 0.85 * lines + 0.15 * (1 + k['gap'] / 4)
    return ratio


def fit_spacing(render, target, exact=False, measure_doc=None, seeds=(), budget=SPACING_RENDERS, ratio=None):
    """(best Trial, renders spent) within the spacing bands: render(spacing dict) -> document, measured with
    measure_doc. Starts from the design as is (t = 0), guesses the step that lands the last page in the band (from
    `ratio`, see pitch_ratio), then interpolates on the printed length; a defect left in the band is retried with
    nearby steps in the band; a short profile takes the loosest step that prints without a defect. Spends at most
    `budget` renders, seeds (Trials already measured) included."""
    measure_doc = measure_doc or measure
    tried = {_key(s.spacing): s for s in seeds}
    ratio = ratio or (lambda k: 1 + 0.12 * (k['lh'] / 0.07 + k['size'] / 0.3 + k['gap']) / 3)

    def at(t):
        t = max(-1.0, min(1.0, t))
        k = knobs(t, exact)
        if _key(k) in tried:
            return None
        if len(tried) >= budget:
            return None
        doc = render(k)
        tried[_key(k)] = Trial(t, k, doc, measure_doc(doc))
        return tried[_key(k)]

    def fresh(t):
        return -1 <= t <= 1 and _key(knobs(t, exact)) not in tried

    goal = target - 1 + MID
    held = set()
    first = tried.get(_key(knobs(0, exact))) or at(0)
    if not good(first.layout, target):
        base = first.height() / ratio(knobs(0, exact))
        guess = min((i / 100 for i in range(-100, 101)), key=lambda t: abs(base * ratio(knobs(t, exact)) - goal))
        if first.layout.pages <= target or guess < 0:
            at(guess)
    while len(tried) < budget:
        done = list(tried.values())
        if any(good(s.layout, target) for s in done):
            break
        nxt = None
        banded = sorted((s for s in done if in_band(s.layout, target)), key=lambda s: flaws(s.layout))
        below = [s for s in done if s.layout.pages <= target and s.height() < goal]
        above = [s for s in done if s.layout.pages > target or s.height() >= goal]
        todo = [b for b in banded if id(b) not in held and holds_for(b.layout.defects) - b.holds]
        if todo:
            # in the band with a defect inside an entry: the same step, that entry kept together at that break
            # (each trial is held once, so every pass spends a render)
            b = todo[0]
            held.add(id(b))
            hs = b.holds | holds_for(b.layout.defects)
            doc = hold(b.doc, hs - b.holds)
            trial = Trial(b.t, b.spacing, doc, measure_doc(doc), hs)
            tried[_key(b.spacing) + (hs, len(tried))] = trial
            continue
        if banded:
            # in the band with a defect: the nearest untried steps around it, still aiming for the band
            for d in (0.05, -0.05, 0.1, -0.1, 0.15, -0.15, 0.25, -0.25):
                if fresh(banded[0].t + d):
                    nxt = banded[0].t + d
                    break
        elif below and above:
            lo = max(below, key=lambda s: s.t)
            hi = min((s for s in above if s.t > lo.t), key=lambda s: s.t, default=None)
            if hi is not None:
                span = hi.height() - lo.height()
                t = lo.t + (hi.t - lo.t) * ((goal - lo.height()) / span if span > 0 else 0.5)
                for c in (t, (lo.t + hi.t) / 2, (2 * lo.t + hi.t) / 3, (lo.t + 2 * hi.t) / 3):
                    if lo.t < c < hi.t and fresh(c):
                        nxt = c
                        break
        elif below:
            # short of the band: the loosest step that prints without a defect
            ok = [s for s in below if not flaws(s.layout)]
            if fresh(1.0):
                nxt = 1.0
            elif ok and max(s.t for s in ok) < 1:
                top = max(s.t for s in ok)
                bad = min((s.t for s in below if s.t > top), default=1.0)
                if fresh((top + bad) / 2):
                    nxt = (top + bad) / 2
        elif above and fresh(-1.0):
            nxt = -1.0                    # long: the tightest end; if that is still long, content decides
        if nxt is None or at(nxt) is None:
            break
    best = min(tried.values(), key=lambda s: rank(s, target))
    return best, len(tried)


# ---- the whole rule, for an export or a preview -----------------------------------------------------------

DEFECT_TEXT = {'heading_at_page_end': 'a heading is the last line of page %d',
               'lone_bullet_at_page_end': 'a single bullet is alone at the bottom of page %d',
               'lone_bullet_at_page_top': 'a single bullet is alone at the top of page %d',
               'bullet_split': 'a bullet is split across pages %d and the next'}


class Result:
    """What fit_resume made: shown (the profile-shaped dict printed), cut (the trimmed draft, or None when nothing
    was cut), base (the draft the cuts start from, or None), doc and layout of the chosen print, spacing, before
    (pages of the design as is), renders, stop (target, all_used or page_cap), notice and reported defects."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def report(self):
        lay = self.layout
        return {'spacing': self.spacing, 'pages': lay.pages, 'fill': None if lay.fill is None else round(100 * lay.fill),
                'renders': self.renders, 'stop': self.stop, 'notice': self.notice, 'defects': self.defects,
                'kept_together': len(self.holds), 'measured_by': lay.how}


def fit_resume(prof, opts, max_pages, draft=None, posting_text='', measure_doc=None, shown=None):
    """Steps 1 to 5 for one resume in the saved design `opts` ({style, rgb, exact_size}). draft: the tailored draft
    (None for the whole profile). Raises tailor.TooLong when even the hard trim order at the tightest spacing
    leaves more than max_pages, and render_resume.RenderError when there is no browser."""
    from . import tailor
    measure_doc = measure_doc or measure
    exact = bool(opts.get('exact_size'))
    base_opts = {k: opts[k] for k in ('style', 'rgb') if k in opts}

    def render(shown_, k):
        return rr.render_html(shown_, options=dict(base_opts, fit=k))
    if shown is None:
        shown = tailor.draft_to_profile(draft, prof) if draft is not None else prof
    tight = knobs(-1, exact)
    first = Trial(0, knobs(0, exact), render(shown, knobs(0, exact)), None)
    first.layout = measure_doc(first.doc)
    before, seeds, base, cut = first.layout.pages, [first], None, None
    renders = 1
    if first.layout.pages > max_pages:
        tdoc = render(shown, tight)
        squeezed = Trial(-1, tight, tdoc, measure_doc(tdoc))
        seeds.append(squeezed)
        renders += 1
        if squeezed.layout.pages > max_pages:
            # step 3: content, measured at the tightest spacing, so only what no step can hold is cut
            base = draft if draft is not None else tailor.whole_draft(prof, posting_text)

            def count(d):
                nonlocal renders
                renders += 1
                return measure_doc(render(tailor.draft_to_profile(d, prof), tight)).count()
            try:
                cut, _, _ = tailor.fit_export(base, prof, max_pages, count)
            except tailor.TooLong as e:
                e.pages = before   # the pages of the design as is, for the refusal
                raise
            shown, seeds = tailor.draft_to_profile(cut, prof), []
    ratio = pitch_ratio(base_opts['style']) if 'style' in base_opts else None
    best, spent = fit_spacing(lambda k: render(shown, k), max_pages, exact, measure_doc, seeds, ratio=ratio)
    # trimmed and still over the band, or left with a defect no step removes: one more cut of the same order, then
    # back to step 2 (only after a trim: a resume that printed whole before keeps every line)
    for _ in range(3):
        lay = best.layout
        if cut is None or good(lay, max_pages) or lay.pages < max_pages or (
                (lay.fill or 0) < LO and not flaws(lay)):
            break
        nxt = tailor.cut_one_more(cut, base, max_pages, prof)
        # a skill off a line that does not get shorter moves nothing: take the next cut with it, up to one that can
        while nxt is not None and nxt.trimmed[-1].get('kind') == 'skill':
            more = tailor.cut_one_more(nxt, base, max_pages, prof)
            if more is None:
                break
            nxt = more
        if nxt is None:
            break
        renders += spent - len(seeds)
        cut, shown = nxt, tailor.draft_to_profile(nxt, prof)
        seeds = []
        best, spent = fit_spacing(lambda k: render(shown, k), max_pages, exact, measure_doc, ratio=ratio)
    lay = best.layout
    if in_band(lay, max_pages):
        stop, notice = 'target', ''
    else:
        stop = 'all_used' if draft is None or not tailor.fill_candidates(cut or draft, prof) else 'page_cap'
        notice = ('Page %d is %d%% full at the loosest spacing: there is nothing more to add.' % (lay.pages, round(100 * (lay.fill or 0)))
                  if lay.pages < max_pages or (lay.fill or 0) < LO else '')
    defects = [dict(d, text=DEFECT_TEXT[d['kind']] % d['page']) for d in lay.defects or []]
    return Result(shown=shown, cut=cut, base=base, doc=best.doc, layout=lay, spacing=best.spacing, before=before,
                  holds=sorted(best.holds),
                  renders=renders + spent - len(seeds), stop=stop, notice=notice, defects=defects)
