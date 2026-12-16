"""Structure-keeping import of a markdown knowledge base: one or more .md files plus an optional claims.json.

A knowledge base is the person's own notes about their career, kept as markdown: resume variants with Summary,
Skills, Experience, Education and Projects sections, a bullet bank grouped by theme, and notes sections (Gaps,
Evidence, Internal notes, anything marked never-claim) that are for the person alone. This reader keeps the
structure: each role's company, title and dates become fields (never a title as the first bullet), fragments of the
same employer in several files become one role, and every bullet, skill, summary and education line is kept as
written, with the markdown taken off. Notes sections (a notes word in the heading, or prose about the file or a branch
of it), never-claim lines, theme framings and HTML comments are never read into the draft; only their headings and
line counts are listed on the review screen. A file's title and subtitle are never a headline, and a contact field
takes only an email, phone, web address or place, never a date. Two files' copies of one job (same company,
overlapping dates) become one role, and a project named like a role's employer is not also a project. A version or activity
range (v0.4 - v1.2, commits 2019 - 2024) is never a role's dates.

claims.json gives the fact ledger: verified claims and deny patterns. A deny entry that is a plain string becomes
a phrase of the profile's `deny` list; a {pattern, near, reason} entry stays in the ledger (core/fact_guard.py),
where tailoring and rendering enforce it. Nothing here touches the disk or the network except save_ledger().
"""
import json
import os
import re
import tempfile

from . import extract
from . import fact_guard
from . import paths
from . import profile as profile_mod

KB_EXT = ('.md', '.markdown')
MAX_LEDGER = 500
MAX_FACT = 500
MAX_PHRASE = 200

# Sections that are the person's own notes: never imported, whatever they hold
_NOTES = re.compile(r'(gaps?|evidence|internal notes?|private notes?|notes?|notes to self|to ?do|todo|'
                    r'interview prep(aration)?|targeting( notes)?|working notes)$', re.I)
# One word that names notes, or a thing (a product, a service) that the section is about: a project when the
# section has the shape of one named by its heading (see _named_section), else its lines are listed, never drafted
_WEAK_NOTES = re.compile(r'(sources?|questions?|reminders?|scratch|drafts?)$', re.I)
# A heading that ends in a notes word is notes whatever comes before it: "Product notes", "Site positioning"
_NOTES_TAIL = re.compile(r'\b(notes?|positioning|messaging|to ?do)$', re.I)
# Prose about the knowledge base itself: a file, a document or a branch of it ("this file is the long form", "the
# site branch trims it"). A section that holds it is the person's notes, never a project or a profile line.
_ABOUT_FILE = re.compile(r'\b(?:this|that|each|every|the other) (?:file|document|doc|kb|knowledge base|branch|variant)\b|'
                         r'\b(?:site|master|generic|long[- ]form|short[- ]form) (?:branch|file|variant)\b', re.I)
_HEADLINE = re.compile(r'(headlines?|taglines?)$', re.I)
_NEVER = re.compile(r'never[- ]?claim|do[- ]not[- ]claim|not true of me', re.I)
_THEME = re.compile(r'theme\b|framings?\b', re.I)
_FRAMING = re.compile(r'^(?:framing|frame|angle|use (?:for|when)|positioning|tone)\s*:', re.I)
# A range in a line that names a version, a release or an activity count is never a role's dates
_NOT_DATES = re.compile(r'\bv\d|\b(versions?|releases?|commits?|active|activity|contributions?|stars?|downloads?)\b', re.I)
_EXTRA_TITLE = re.compile(r'\b(maintainer|contributor|organi[sz]er|mentor|member)\b', re.I)
_SPLIT = re.compile(r'\s+[—–|·-]\s+|\s*\|\s*|\s*·\s*|\s*[()]\s*|,\s+|\s+at\s+|\s+@\s+')
# A heading that names a further experience section: Earlier experience, Volunteer roles, Previous positions
_MORE_EXP = re.compile(r'.*\b(experience|roles|positions|employment)$|volunteer(ing)?( work| roles)?$', re.I)
_MORE_PROJ = re.compile(r'(products?|product work)$', re.I)
# A bold run-in line inside a role: "**Atlas migration:** text" or "**Hiring**:". It never opens a role.
_RUN_IN = re.compile(r'^\s*(\*\*|__)[^*_]*?:\s*(\*\*|__)|^\s*(\*\*|__)[^*_]+?(\*\*|__)\s*:')
_TAG = re.compile(r'^\[([^\]]{2,60})\]\s*')
_HEAD = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')


class _Read:
    """What the files hold, before it becomes a draft."""

    def __init__(self):
        self.name, self.contact_lines, self.headlines = '', [], []
        self.summaries, self.skill_lines, self.roles, self.edu, self.projects = [], [], [], [], {}
        self.tagged, self.unplaced, self.skipped = [], [], []
        self.file = ''   # the file being read: a headline remembers which file wrote it (see _default_files)


def is_kb(files):
    """True when the upload holds a markdown file or a claims.json: it is read by this module."""
    return any((n or '').lower().endswith(KB_EXT + ('.json',)) for n, _d in files or [])


def md_text(s):
    """One line of markdown as plain text: no emphasis, code marks, links, quote marks or escapes."""
    s = re.sub(r'<!--.*?-->', '', s or '')
    s = re.sub(r'!\[([^\]]*)\]\([^)]*\)', r'\1', s)
    s = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', s)
    s = re.sub(r'(\*\*|__)(.+?)\1', r'\2', s)
    s = re.sub(r'(?<![\w*])([*_])(?!\s)(.+?)(?<!\s)\1(?![\w*])', r'\2', s)
    s = s.replace('`', '')
    # emphasis left unpaired (a bold opened in a bullet and closed on a later line, or never): the marks go
    s = s.replace('**', '')
    s = re.sub(r'(?<!\w)__|__(?!\w)', '', s)
    s = re.sub(r'(?<=\s)[*_](?=\w)|(?<=\w)[*_](?=\s|$|[.,;:!?)])|^[*_](?=\w)', '', s)
    s = re.sub(r'^\s*>\s?', '', s)
    s = re.sub(r'\\([\\`*_{}\[\]()#+.!-])', r'\1', s)
    return re.sub(r'\s+', ' ', s).strip()


def _bullet(raw):
    """(text, bold) when the markdown line is a list item, else None."""
    m = re.match(r'^\s*(?:[-*+•▪–—]|\d+[.)])\s+(.*)$', raw)
    if not m:
        return None
    body = m.group(1).strip()
    bold = bool(re.fullmatch(r'(\*\*|__).+\1[.!]?', body))
    return md_text(body), bold


def _norm(t):
    return ' '.join(re.findall(r'[a-z0-9%$]+', (t or '').lower()))


def _role_dates(line):
    """(start, end, rest of the line) when the line holds a role's date range, else None. Years must be plausible
    and the line must not be about versions, releases or activity."""
    if _NOT_DATES.search(line):
        return None
    m = extract.RANGE_RE.search(line)
    if not m:
        return None
    years = [int(y) for y in re.findall(r'\d{4}', m.group(0))]
    if not years or any(y < 1950 or y > 2100 for y in years) or years != sorted(years):
        return None
    rest = (line[:m.start()] + ' ' + line[m.end():]).strip()
    return extract._norm_date(m.group('s')), extract._norm_date(extract._end(m.group('e'))), rest


def _is_title(s):
    return profile_mod.looks_like_title(s) or bool(_EXTRA_TITLE.search(s or ''))


def _pieces(text):
    return [p.strip(' ,;:*—–|·-') for p in _SPLIT.split(text or '') if p and p.strip(' ,;:*—–|·-')]


def _sections(text):
    """[(level, heading, [lines])] of one markdown file, with HTML comments and front matter taken off.
    Level 0 holds the lines before the first heading."""
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'\A---\n.*?\n---\n', '', text, flags=re.S)
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    out = [[0, '', []]]
    fence = False
    for ln in text.split('\n'):
        if ln.strip().startswith('```'):
            fence = not fence
            continue
        m = _HEAD.match(ln) if not fence else None
        if m:
            out.append([len(m.group(1)), md_text(m.group(2)), []])
        elif ln.strip():
            out[-1][2].append(ln.rstrip())
    return out


def _kind(heading, bank):
    """summary, skills, experience, education, projects, notes, theme or other."""
    h = heading.strip().rstrip(':').strip()
    if _NEVER.search(h):
        return 'notes'
    if _NOTES.match(h) or _NOTES_TAIL.search(_base(h)):
        return 'notes'
    if _HEADLINE.match(h):
        return 'headline'
    if _WEAK_NOTES.match(h):
        return 'weaknotes'
    k = extract._heading(_base(h))   # "skills (by depth)": the parenthetical does not change the kind
    if k in ('summary', 'experience', 'education', 'skills', 'projects'):
        return k
    if k == 'topskills':
        return 'skills'
    if _THEME.match(h) or bank:
        return 'theme'
    if _MORE_EXP.match(h) and len(h) <= 40:
        return 'experience'
    if _MORE_PROJ.match(h):
        return 'projects'
    if k == 'contact':
        return 'contact'
    return 'other'


def _base(heading):
    """A heading without a trailing parenthetical: 'skills (core)' -> 'skills'."""
    return re.sub(r'\s*\([^()]*\)\s*$', '', heading or '').strip() or (heading or '').strip()


def _read_file(name, text, got):
    got.file = name
    secs = []
    for level, heading, lines in _sections(text):
        # A subheading for a role's or project's results is not a new employer or project.
        if (secs and level > secs[-1][0] >= 2
                and re.fullmatch(r'(?:key )?(?:results|highlights|achievements|accomplishments|bullets|impact|contributions):?', heading, re.I)):
            secs[-1][2].extend(lines)
        else:
            secs.append((level, heading, lines))
    bank = bool(re.search(r'bullet|bank', name, re.I)) or any(lv == 1 and re.search(r'\bbank\b', h, re.I) for lv, h, _ in secs)
    kind, entry_level = 'head', 0
    parents = {}   # level: the lines of an employer heading whose roles are the headings under it

    def skipped(heading, lines):
        got.skipped.append('%s (%s): %d %s' % (heading, name, len(lines), 'line' if len(lines) == 1 else 'lines'))

    for i, (lv, heading, lines) in enumerate(secs):
        k = _kind(heading, False) if lv else 'head'
        if lv == 0 or (lv == 1 and k in ('other', 'theme')):
            # the title of the file (the person's name, or "Bullet bank") and the lines under it
            if bank:
                _body('theme', None, lines, name, got, {'tag': ''})
                continue
            if lv == 1 and not got.name:
                cand = (_pieces(heading) or [''])[0]
                w = cand.split()
                if 2 <= len(w) <= 4 and all(x[:1].isupper() for x in w) and not _is_title(cand) and not re.search(r'\d|@', cand):
                    got.name = cand
            kind, entry_level = 'head', 0
            parents.clear()
            _head_lines([x for x in lines if not _skip(x, got, name)], got)
            continue
        if kind == 'head' or lv <= entry_level - 1 or (lv <= 2 and (bank or k != 'other')):
            # a section heading: what kind of section it is decides how its lines are read. Under a top-level
            # section (# Experience), a second-level heading opens an entry unless it names a section itself
            kind, entry_level = _kind(heading, bank), lv + 1
            parents.clear()
            if kind in ('other', 'weaknotes') or (kind == 'projects' and extract._heading(_base(heading)) != 'projects'):
                if _about_file(lines) or _framing(lines):
                    kind = 'notes'     # prose about the file or a branch of it: notes, whatever the heading says
                elif (kind == 'projects' or (kind == 'other' and any(_bullet(x) for x in lines))) and _notes_prose(lines):
                    kind = 'notes'     # bound for Projects by its heading alone ("Product"), but its lines are notes
            if kind == 'notes':
                skipped(heading, lines)
            elif kind == 'headline':
                for raw in lines:
                    t = md_text((_bullet(raw) or (raw,))[0]) if not _skip(raw, got, name) else ''
                    if t:
                        got.headlines.append((t, name))
            elif kind == 'weaknotes' and _named_section(heading, lines):
                _projects(heading, lines, name, got)      # a project named by its heading, by its shape
            elif kind == 'weaknotes':
                _body('other', heading, lines, name, got, None)   # listed for the person to place, never in the draft
            elif kind == 'theme':
                _body(kind, None, lines, name, got, {'tag': ''})
            elif kind == 'other':
                _other(heading, lines, name, got)
            elif kind == 'contact':
                _contact(lines, got, name)
            elif kind == 'projects':
                _projects(None, lines, name, got, heading)
            else:
                _body(kind, None, lines, name, got, None)
            continue
        # a heading below the section level opens an entry of that section
        if (kind in ('notes', 'weaknotes') or _NEVER.search(heading)
                or (kind in ('projects', 'other') and (_kind(heading, False) == 'notes' or _about_file(lines) or _framing(lines)))):
            skipped(heading, lines)
        elif kind == 'theme':
            _body(kind, None, lines, name, got, {'tag': heading})
        elif kind == 'experience':
            for x in [x for x in parents if x >= lv]:
                del parents[x]
            if i + 1 < len(secs) and secs[i + 1][0] > lv and not any(_bullet(x) for x in lines):
                # an employer heading with its roles as the headings under it: each role takes its company
                parents[lv] = [heading] + [md_text(x) for x in lines if not _skip(x, got, name)]
                continue
            _experience(heading, lines, name, got, parents[max(parents)] if parents else None)
        else:
            _body(kind, heading, lines, name, got, None)


def _contact_shape(p):
    """True when one piece of a line is a contact detail by its shape: an email, a phone (never a date), a web
    address, or a short place name (no digits, no title word)."""
    p = p.strip()
    return bool(p) and bool(extract.EMAIL_RE.search(p) or extract.phone_in(p) or extract.LINK_RE.search(p)
                            or re.fullmatch(r'[\w-]+(?:\.[\w-]+)+/\S*', p) or extract._SITE_RX.fullmatch(p)
                            or _place(p))


def _place(p):
    return (len(p) <= 40 and len(p.split()) <= 4 and not re.search(r'\d', p) and not _is_title(p)
            and bool(re.fullmatch(r"[A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,2}(?:, ?[A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,2}){0,2}", p)))


def _contact_pieces(t, got, section):
    """A header line that holds an email, a phone or a web address: its contact-shaped pieces become contact
    details, any other piece (a date, "Last updated") is listed for the person to place. A line with none is listed."""
    pieces = [x.strip() for x in re.split(r'\s*[|\u00b7\u2022\t]\s*|\s{3,}', t) if x.strip()]
    if not any(extract.EMAIL_RE.search(x) or extract.phone_in(x) or extract.LINK_RE.search(x)
               or re.fullmatch(r'[\w-]+(?:\.[\w-]+)+/\S*', x) for x in pieces):
        return False
    keep = [x for x in pieces if _contact_shape(x)]
    got.contact_lines.append(' | '.join(keep))
    got.unplaced += [{'section': section, 'text': x} for x in pieces if x not in keep]
    return True


_HEADLINE_LABEL = re.compile(r'^(?:headline|tagline)\s*:\s*(\S.*)$', re.I)


def _head_lines(lines, got):   # got.file names the file being read
    """The lines under a file's title. Contact details are kept by their shape. A headline comes only from a line the
    person labelled as one ("Headline: ..."): a file's subtitle ("Master resume, long form", "Version for the site,
    2026-10") is never a headline, so any other line is listed for the person to place."""
    for raw in lines:
        t = md_text(raw)
        if not t:
            continue
        m = _HEADLINE_LABEL.match(t)
        if m:
            got.headlines.append((m.group(1).strip(), got.file))
        elif not _contact_pieces(t, got, 'Header') and t not in got.contact_lines:
            got.unplaced.append({'section': 'Header', 'text': t})


def _skip(raw, got, where):
    """True when the line carries a never-claim marker: it is counted, never read."""
    if _NEVER.search(raw):
        got.skipped.append('a line marked never-claim (%s)' % where)
        return True
    return False


def _body(kind, heading, lines, name, got, theme):
    where = name
    if kind == 'summary':
        para = [md_text(x) for x in lines if not _skip(x, got, where) and md_text(x)]
        if para:
            got.summaries.append((' '.join(para), name))
    elif kind == 'skills':
        got.skill_lines += [md_text(re.sub(r'^\s*(?:[-*+•▪–—]|\d+[.)])\s+', '', x)) for x in lines if not _skip(x, got, where)]
    elif kind == 'experience':
        _experience(heading, lines, name, got)
    elif kind == 'education':
        _education(heading, lines, got)
    elif kind == 'projects':
        _projects(heading, lines, name, got)
    elif kind == 'theme':
        for raw in lines:
            if _skip(raw, got, where):
                continue
            b = _bullet(raw)
            if b is None:
                continue   # a framing or a note on the theme: guidance for the person, never a resume line
            text, bold = b
            m = _TAG.match(text)
            tag = m.group(1).strip() if m else theme.get('tag', '')
            text = _TAG.sub('', text).strip()
            if text:
                got.tagged.append({'company': tag, 'text': text, 'flagship': bold})
    else:
        for raw in lines:
            if _skip(raw, got, where):
                continue
            b = _bullet(raw)
            t = b[0] if b else md_text(raw)
            if t:   # a framing line too: listed, never dropped
                got.unplaced.append({'section': heading or 'Notes', 'text': t})


def _about_file(lines):
    """True when a section's lines are prose about the knowledge base itself (a file, a document, a branch)."""
    return any(_ABOUT_FILE.search(md_text(x)) for x in lines)


def _framing(lines):
    """True when a section holds a framing line ("Positioning: ...", "Use for: ..."): guidance for the person."""
    return any(_FRAMING.match(md_text((_bullet(x) or (x,))[0])) for x in lines)


_LABEL_VALUE = re.compile(r'^[A-Za-z][\w /&+-]{0,30}:\s*\S')


def _prose_line(raw):
    """A prose line: not a list item, not a 'Label: value' line, and not a dates line (a date range outside a
    sentence, such as "Mar 2021 - Present" or "Ledgerkit (2021 - 2023)")."""
    if _bullet(raw):
        return False
    t = md_text(raw)
    if not t or _LABEL_VALUE.match(t):
        return False
    sentence = len(t.split()) >= 6 and bool(re.search(r'[.!?]$', t))
    return sentence or not _role_dates(t)


def _notes_prose(lines):
    """True when a section bound for Projects by its heading alone is notes by its shape: prose lines are at least
    half of its non-empty lines (a tie is notes). Decided by share only: a line with a year or a date range never
    vetoes it. When in doubt it is notes, which shows in Not imported with its heading and count; a project
    called wrongly would print on the resume."""
    rows = [x for x in lines if md_text(x)]
    return bool(rows) and 2 * sum(1 for x in rows if _prose_line(x)) >= len(rows)


def _named_section(heading, lines):
    """True when a section whose one-word heading may name notes has the shape of a project named by that word:
    list lines, a year, and the heading word used as a name in its own prose ("Sources is the service ...")."""
    word = _base(heading)
    prose = ' '.join(md_text(x) for x in lines if not _bullet(x))
    return (any(_bullet(x) for x in lines) and bool(extract.YEAR_RE.search(' '.join(lines)))
            and bool(re.search(r'(?<!\w)' + re.escape(word[:1].upper() + word[1:]) + r'(?!\w)', prose)))


def _other(heading, lines, name, got):
    """A section whose heading names no known kind, read by its shape: a heading with a role's dates is a role; a
    dated role line followed by list lines makes the section experience; list lines under a heading that is not a
    generic section word (a product, a project) make a project named by the heading. Anything else is listed."""
    marks = [_bullet(x) for x in lines]
    if _role_dates(heading) and _role_line(heading):
        _experience(heading, lines, name, got)
    elif any(not marks[k] and _role_dates(md_text(x)) and _role_line(md_text(x)) and any(marks[k + 1:])
             for k, x in enumerate(lines)):
        _experience(None, lines, name, got)
    elif any(extract.EMAIL_RE.search(x) for x in lines):
        _contact(lines, got, name)      # a heading such as the person's name over their contact lines
    elif any(marks) and extract._heading(_base(heading)) is None:
        _projects(_base(heading), lines, name, got)
    else:
        _body('other', heading, lines, name, got, None)


def _contact(lines, got, name):
    """A contact section: lines with an email, a phone, a link or a labelled place are contact details; any other
    line (open to remote, languages) is listed."""
    for raw in lines:
        if _skip(raw, got, name):
            continue
        b = _bullet(raw)
        t = b[0] if b else md_text(raw)
        if not t:
            continue
        v = re.sub(r'^[A-Za-z][\w /-]{0,20}:\s*', '', t)
        label = t[:len(t) - len(v)].strip(' :').lower()
        if _FRAMING.match(t):
            got.unplaced.append({'section': 'Contact', 'text': t})
        elif label in ('location', 'city', 'based in', 'place') and v and not extract._DATE_SHAPE.search(v):
            got.contact_lines.append(v)
        elif not _contact_pieces(v, got, 'Contact'):
            # a contact field takes only an email, phone, web address or place: a bare date is never contact
            got.unplaced.append({'section': 'Contact', 'text': t})


def _role_line(t):
    """True when a line reads as a role's heading: it holds a role's dates, or splits into pieces one of which reads
    as a title or an employer."""
    if not t or len(t) > 160:
        return False
    ps = _pieces(t)
    return bool(_role_dates(t)) or (len(ps) >= 2 and any(_is_title(p) or profile_mod.looks_like_company(p) for p in ps))


def _opens_role(raw):
    """True when a line that is not a list item, met after a role's bullets, may open the next role: it is set in
    bold or reads as a role's heading."""
    t = md_text(raw)
    if not t or len(t) > 160 or _RUN_IN.match(raw):
        return False
    return bool(re.match(r'^\s*(\*\*|__)', raw)) or _role_line(t)


def _prose(raw):
    """True when a line under a role heading is a paragraph, not a heading line: not bold, no dates, and a
    sentence (ends with a full stop) or long."""
    t = md_text(raw)
    return (not re.match(r'^\s*(\*\*|__|_|\*)', raw) and not _role_dates(t)
            and (t.endswith('.') or len(t.split()) > 12))


def _head_fields(head, got):
    """(role fields, leftover pieces) from a role's heading lines: title, company, dates and location."""
    role = {'company': '', 'title': '', 'start': '', 'end': '', 'location': ''}
    other, left = [], []
    for h in head:
        d = _role_dates(h)
        if d:
            if not role['start'] and not role['end']:
                role['start'], role['end'] = d[0], d[1]
            h = d[2]
        elif extract.RANGE_RE.search(h) and _NOT_DATES.search(h):
            got.unplaced.append({'section': 'Experience', 'text': h + ' (not used as dates)'})
            continue
        for p in _pieces(h):
            if not role['title'] and _is_title(p) and not profile_mod.looks_like_company(p):
                role['title'] = p
            else:
                other.append(p)
    for p in other:
        if not role['company']:
            role['company'] = p
        elif not role['location'] and len(p.split()) <= 4 and not _is_title(p):
            role['location'] = p
        else:
            left.append(p)
    return role, left


def _experience(heading, lines, name, got, parent=None):
    """The roles of one Experience entry (or section body). One entry may hold several roles: a heading line set
    in bold, or a dated line, after a role's bullets opens the next one, and in a nested list each top-level item
    with items under it is a role's heading line. `parent` is the employer heading the entry sits under."""
    lines = [x for x in lines if not _skip(x, got, name)]
    depth = [len(x) - len(x.lstrip()) for x in lines]
    marks = [_bullet(x) for x in lines]
    top = min((d for d, b in zip(depth, marks) if b), default=0)
    nested = any(b and d > top for d, b in zip(depth, marks))
    cur = {'head': [heading] if heading else [], 'bullets': [], 'extra': []}
    chunks = [cur]
    # a heading that already holds a role's dates is one whole role: a bold line under it opens another role only
    # when it carries dates of its own (a run-in line such as "**Atlas migration:** ..." never does)
    whole = bool(heading and _role_dates(heading))
    for k, raw in enumerate(lines):
        b = marks[k]
        if (b and nested and depth[k] == top and k + 1 < len(lines) and marks[k + 1] and depth[k + 1] > top
                and _role_line(b[0])):
            cur = {'head': [b[0]], 'bullets': [], 'extra': []}
            chunks.append(cur)
        elif b:
            cur['bullets'].append(b)
        elif not cur['bullets'] and not cur['extra'] and not _RUN_IN.match(raw) and not _prose(raw):
            cur['head'].append(md_text(raw))
        elif _opens_role(raw) and not (whole and not _role_dates(md_text(raw))):
            cur = {'head': [md_text(raw)], 'bullets': [], 'extra': []}
            chunks.append(cur)
        else:
            cur['extra'].append(md_text(raw))
    chunks = [c for c in chunks if c['head'] or c['bullets']]
    if not chunks:
        return
    base, own = (parent or []), None
    if len(chunks) > 1 and not chunks[0]['bullets'] and not chunks[0]['extra']:
        base, chunks = base + chunks[0]['head'], chunks[1:]   # the entry heading names the employer of the roles under it
    elif len(chunks) > 1 and heading:
        own = _head_fields([heading], _Read())[0]             # later roles of the entry share its employer
    up = _head_fields(base, got)[0] if base else None
    last = None
    for n, c in enumerate(chunks):
        role, left = _head_fields(c['head'], got)
        if up:
            for f in role:
                if not role[f] and up[f]:
                    role[f] = up[f]
        if own and n and not role['company']:
            role['company'], role['location'] = own['company'], role['location'] or own['location']
        bullets = [{'id': '', 'text': t, 'flagship': bold} for t, bold in c['bullets'] if t]
        got.unplaced += [{'section': 'Experience', 'text': t} for t in c['extra'] if t]
        if last is not None and not role['start'] and not (role['title'] and role['company']):
            # a line such as "Key results" between bullets opens no role: it is listed, its bullets stay with the role
            got.unplaced += [{'section': 'Experience', 'text': t} for t in c['head'] if t]
            last['bullets'] += bullets
            continue
        got.unplaced += [{'section': 'Experience', 'text': p} for p in left]
        last = dict(role, bullets=bullets, previous_titles=[], _file=name)
        got.roles.append(last)


def _education(heading, lines, got):
    items = []
    if heading:
        items.append(' , '.join([heading] + [md_text(x) for x in lines if not _bullet(x)]))
        items += [b[0] for b in (_bullet(x) for x in lines) if b]
    else:
        items = [(_bullet(x) or (md_text(x), False))[0] for x in lines]
    last = None
    for t in items:
        if not t or _NEVER.search(t):
            continue
        t = re.sub(r'^\s*status\s*:\s*', '', t, flags=re.I)
        sm = extract._EDU_STATUS.search(t)
        if sm and last is not None and not re.sub(r'[\W_]+', '', t[:sm.start()] + t[sm.end():]):
            # a line that is only a status ("(Incomplete)", "Status: in progress") belongs to the entry above it
            last.setdefault('status', sm.group(1))
            continue
        start = end = ''
        d = extract.RANGE_RE.search(t)
        if d and not _NOT_DATES.search(t):
            start, end = extract._norm_date(d.group('s')), extract._norm_date(extract._end(d.group('e')))
            t = (t[:d.start()] + t[d.end():])
        else:
            y = extract.YEAR_RE.findall(t)
            if y:
                end = y[-1]
                t = extract.YEAR_RE.sub('', t)
        status = ''
        sm = extract._EDU_STATUS.search(t)
        if sm:
            status, t = sm.group(1), t[:sm.start()] + t[sm.end():]
        parts = [p for p in _pieces(t) if p]
        degree = next((p for p in parts if extract._DEGREE_RX.search(p)), '')
        rest = [p for p in parts if p != degree]
        school = rest[0] if rest else ''
        loc = rest[1] if len(rest) > 1 else ''
        if degree or school:
            last = extract._edu_entry(school, degree, start, end, loc, status)
            got.edu.append(last)


def _projects(heading, lines, name, got, section=''):
    """Projects: one under its own heading, or a section of them. In a section, a line led by a bold name is a
    project; a plain list line under a section that is not named as projects (product) is a bullet of a project
    named by the section."""
    if not heading and section and extract._heading(_base(section)) != 'projects' and any(_bullet(x) for x in lines):
        heading = _base(section)
    if heading:
        pname = re.sub(r'\s*\((?:[^)]*\d[^)]*)\)\s*$', '', heading).strip() or heading
        pname = re.split(r'\s+\|\s+', pname)[0].strip() or pname
        p = got.projects.setdefault(pname.lower(), {'id': '', 'name': pname, 'url': '', 'bullets': []})
        for raw in lines:
            if _skip(raw, got, name):
                continue
            b = _bullet(raw)
            if b:
                p['bullets'].append({'id': '', 'text': b[0]})
            else:
                t = md_text(raw)
                link = extract.LINK_RE.search(raw)
                if link and not p['url']:
                    p['url'] = link.group(0).rstrip(').,')
                elif t:
                    got.unplaced.append({'section': 'Projects', 'text': t})
        return
    # bold lines that are not list items ("**ledgerkit** — a tool ...") in a projects or open-source section are the
    # bullets of ONE body of work named by the section, never one project each
    one = current = None
    for i, raw in enumerate(lines):
        if _skip(raw, got, name):
            continue
        b = _bullet(raw)
        if current and b and (raw[0].isspace() or not re.match(r'^[-*+] +(?:\*\*|__)', raw)):
            current['bullets'].append({'id': '', 'text': b[0]})
            continue
        current = None
        followed_by_list = i + 1 < len(lines) and _bullet(lines[i + 1])
        if b is None and section and not followed_by_list and re.match(r'^\s*(?:\*\*|__)[^*_\s]', raw):
            if one is None:
                sname = _base(section)
                sname = sname[:1].upper() + sname[1:]
                one = got.projects.setdefault(sname.lower(), {'id': '', 'name': sname, 'url': '', 'bullets': []})
            t = md_text(raw)
            if t:
                one['bullets'].append({'id': '', 'text': t})
            continue
        m = re.match(r'^\s*(?:(?:[-*+•▪–—]|\d+[.)])\s+)?(?:\*\*|__)(.+?)(?:\*\*|__)\s*[:—–-]*\s*(.*)$', raw)
        if m:
            pname = md_text(m.group(1))
            p = got.projects.setdefault(pname.lower(), {'id': '', 'name': pname, 'url': '', 'bullets': []})
            current = p
            if md_text(m.group(2)):
                p['bullets'].append({'id': '', 'text': md_text(m.group(2))})
        elif b or md_text(raw):
            got.unplaced.append({'section': 'Projects', 'text': b[0] if b else md_text(raw)})


def _same_role(a, b):
    if _norm(a['company']) != _norm(b['company']) or not a['company']:
        return False
    if not extract._close_titles(a['title'], b['title']):
        return False
    sa, sb = extract._norm_date(a['start'])[:4], extract._norm_date(b['start'])[:4]
    return not (sa and sb and sa != sb)


def _span(role):
    """((year, month or None), (year, month or None)) for a role's start and end, or None when it has no start. An
    open end is the present."""
    def num(v):
        m = re.match(r'^(\d{4})(?:-(\d{1,2}))?', extract._norm_date(v or ''))
        if not m:
            return None
        return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    s = num(role.get('start'))
    if not s:
        return None
    e = num(role.get('end')) or (9999, 12)
    return s, e


def _overlap(a, b):
    """True when two roles' date ranges share time: by month when all four dates have one, else by year."""
    sa, sb = _span(a), _span(b)
    if not sa or not sb:
        return False
    if all(x[1] for x in sa + sb):
        key = lambda x: x[0] * 12 + x[1]
    else:
        key = lambda x: x[0]
    return key(sa[0]) < key(sb[1]) and key(sb[0]) < key(sa[1])


def _same_role_across(a, b):
    """The same job written up in two files of the knowledge base: the same company and dates that overlap, whatever
    the titles say ("Staff Engineer" and "Staff Software Engineer"). Within one file, overlapping roles at one company
    are the person's own choice and stay apart."""
    return (bool(a['company']) and _norm(a['company']) == _norm(b['company'])
            and a.get('_file') != b.get('_file') and _overlap(a, b))


def _merge_roles(roles):
    """Fragments of one employer (same company, close titles, no conflicting start) become one role, and so do two
    files' copies of one job (same company, overlapping dates). The first copy (a master or main resume is read
    first) keeps its title and dates; the other only fills what it lacks, and adds the bullets it alone has."""
    out = []
    for r in roles:
        twin = next((x for x in out if _same_role(x, r)), None) or next((x for x in out if _same_role_across(x, r)), None)
        if twin is None:
            out.append(dict(r, bullets=list(r['bullets'])))
            continue
        for f in ('title', 'start', 'end', 'location'):
            if not twin[f] and r[f]:
                twin[f] = r[f]
            elif f in ('start', 'end') and r[f] and len(r[f]) > len(twin[f]) and r[f].startswith(twin[f]):
                twin[f] = r[f]   # the same year, said more precisely ('2021' and '2021-03')
        have = {_norm(b['text']): b for b in twin['bullets']}
        for b in r['bullets']:
            if _norm(b['text']) in have:
                have[_norm(b['text'])]['flagship'] = have[_norm(b['text'])]['flagship'] or b['flagship']
            else:
                twin['bullets'].append(dict(b))
                have[_norm(b['text'])] = twin['bullets'][-1]
    return out


def _sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+(?=[A-Z0-9])', text or '') if s.strip()]


def clean_ledger(obj):
    """(ledger {'claims', 'deny'}, phrases, rejected count) from untrusted JSON: claims need a `fact`, deny entries
    a non-empty pattern (or a plain phrase, returned in phrases for the profile's deny list). A pattern the linear-time
    matcher refuses is still kept, as literal text, and refused_patterns() says why. Strings are capped; unknown
    fields are dropped."""
    claims, deny, phrases, bad = [], [], [], 0
    if not isinstance(obj, dict):
        return {'claims': [], 'deny': []}, [], 1
    for c in obj.get('claims') if isinstance(obj.get('claims'), list) else []:
        if isinstance(c, dict) and isinstance(c.get('fact'), str) and c['fact'].strip() and len(claims) < MAX_LEDGER:
            claims.append({'id': str(c.get('id') or '')[:64], 'fact': c['fact'].strip()[:MAX_FACT],
                           'status': str(c.get('status') or '')[:32]})
        else:
            bad += 1
    for d in obj.get('deny') if isinstance(obj.get('deny'), list) else []:
        if isinstance(d, str) and d.strip() and len(phrases) < MAX_LEDGER:
            phrases.append(d.strip()[:MAX_PHRASE])
        elif (isinstance(d, dict) and isinstance(d.get('pattern'), str) and d['pattern'].strip()
              and isinstance(d.get('near') or '', str) and len(deny) < MAX_LEDGER):
            # every pattern is kept: one the matcher refuses is matched as literal text and listed (refused_patterns)
            deny.append({'id': str(d.get('id') or '')[:64], 'pattern': d['pattern'], 'near': str(d.get('near') or ''),
                         'reason': str(d.get('reason') or '')[:300]})
        else:
            bad += 1
    return {'claims': claims, 'deny': deny}, phrases, bad


def refused_patterns(deny):
    """[{'id', 'pattern', 'reason'}] for each deny pattern (or its `near`) that is matched as literal text instead
    of as a regular expression, with the reason, for the review screen."""
    out = []
    for d in deny:
        for field in ('pattern', 'near'):
            why = fact_guard.pattern_problem(d.get(field)) if d.get(field) else ''
            if why:
                out.append({'id': d.get('id') or '', 'pattern': d[field][:80] + ('…' if len(d[field]) > 80 else ''),
                            'reason': ('near: ' if field == 'near' else '') + why})
    return out


_MASTER = re.compile(r'master|main', re.I)
_VARIANT = re.compile(r'(?:^|[/\\_. -])(?:generic|site|website|variants?|short|tailored)(?:$|[/\\_. -])', re.I)


def _default_files(names):
    """The base names of the files whose labelled headline may be the default: the master or main resume. With no
    file named so, every file that is not a variant by its name or folder (generic/..., site, variant). A variant's
    headline is the person's own words, so it is offered, but never as the default."""
    master = {os.path.basename(n) for n in names if _MASTER.search(os.path.basename(n))}
    return master or {os.path.basename(n) for n in names if not _VARIANT.search(n)}


def import_kb(files, *, bank=None):
    """(draft, unplaced) from the uploaded markdown files and claims.json. Pass a list in bank to collect unassigned bullets.
    The draft passes profile.validate() once
    its 'ledger' key (the claims and deny patterns, not a profile field) is taken off. Raises ExtractError."""
    if not files:
        raise extract.ExtractError('No file was received. Choose a resume or a LinkedIn export and try again.')
    got = _Read()
    ledger, phrases = {'claims': [], 'deny': []}, []
    md = []
    for name, data in files:
        lower = (name or '').lower()
        if lower.endswith('.json'):
            if len(data or b'') > extract.MAX_FILE:
                raise extract.ExtractError('That file is larger than 10 MB. Try a smaller file.')
            try:
                obj = json.loads((data or b'').decode('utf-8-sig'))
            except (ValueError, UnicodeError):
                raise extract.ExtractError('%s is not valid JSON. Check the file and try again.' % os.path.basename(name)[:80])
            lg, ph, bad = clean_ledger(obj)
            ledger['claims'] += lg['claims']
            ledger['deny'] += lg['deny']
            phrases += [p for p in ph if p not in phrases]
            if bad:
                got.unplaced.append({'section': 'Claims', 'text': '%d %s in %s could not be used (a claim with no fact, or a deny entry with no pattern).'
                                     % (bad, 'entry' if bad == 1 else 'entries', os.path.basename(name)[:80])})
        elif lower.endswith(KB_EXT):
            md.append((name, data))
        else:
            kind, val = extract._one(name, data)   # a resume or export uploaded with the KB: the reader's draft joins it
            if kind == 'resume':
                got.unplaced += val[1]
                md.append((name, val[0]))
            else:
                cd, cu = extract._csv_draft(val)
                got.unplaced += cu
                md.append((name, cd))
    # resume files first, a bullet bank last, so its tagged bullets join roles the resumes have named
    # and a master or main resume before the other variants, so its wording leads
    md.sort(key=lambda x: (bool(re.search(r'bullet|bank', x[0] or '', re.I)), not re.search(r'master|main', x[0] or '', re.I)))
    drafts = []
    for name, data in md:
        if isinstance(data, dict):
            drafts.append(data)
            continue
        if len(data or b'') > extract.MAX_FILE:
            raise extract.ExtractError('That file is larger than 10 MB. Try a smaller file.')
        _read_file(os.path.basename(name or 'file.md'), extract._decode_text(data), got)

    deny = phrases + ledger['deny']
    stripped = []

    def ok(text, where):
        hit = fact_guard.deny_match(text, deny)
        if hit:
            stripped.append({'section': 'Not true of me', 'text': 'Stripped: %s (matches "%s")' % (text[:300], hit)})
        return not hit

    draft = profile_mod.empty_profile()
    draft['contact'] = extract._contact_from(got.contact_lines)
    draft['contact']['name'] = got.name
    roles = _merge_roles(got.roles)
    for r in roles:
        r.pop('_file', None)
    for t in got.tagged:   # a bank bullet goes under the employer it names; one with none is listed to place
        role = next((r for r in roles if t['company'] and _norm(r['company']) == _norm(t['company'])), None)
        if not t['company']:
            if bank is not None:
                bank.append(t['text'])
        elif role is None:
            got.unplaced.append({'section': 'Unmatched employer', 'text': t['text']})
        elif _norm(t['text']) not in {_norm(b['text']) for b in role['bullets']}:
            role['bullets'].append({'id': '', 'text': t['text'], 'flagship': t['flagship']})
    for r in roles:
        r['bullets'] = [b for b in r['bullets'] if ok(b['text'], 'role')]
        if not r['previous_titles']:
            del r['previous_titles']
    roles.sort(key=lambda r: (not r['start'], [-int(x) for x in re.findall(r'\d+', r['start'])]))   # newest first, undated last
    draft['roles'] = roles[:extract.MAX_ITEMS]
    if got.summaries:
        first = got.summaries[0][0]
        if ok(first, 'summary'):
            draft['summary'] = first
        seen = {_norm(s) for s in _sentences(draft['summary'])}
        for i, (text, fname) in enumerate(got.summaries[1:], 1):
            # another file's summary is kept as a story the tailor may cite, never merged into the one summary
            if _norm(text) not in seen and ok(text, 'summary'):
                draft['stories'].append({'id': '', 'title': 'Summary (%s)' % fname, 'text': text, 'tags': ['summary']})
                seen.add(_norm(text))
    skills, have = [], set()
    for ln in got.skill_lines:   # line by line: a one-item list line is a skill, never a group name
        for s in extract._parse_skills([ln], got.unplaced) if ln else []:
            if s['name'].lower() not in have and ok(s['name'], 'skill'):
                have.add(s['name'].lower())
                skills.append(s)
    draft['skills'] = skills[:extract.MAX_ITEMS]
    edu, seen = [], set()
    for e in got.edu:
        k = (_norm(e['school']), _norm(e['degree']))
        if k in seen:
            twin = next(x for x in edu if (_norm(x['school']), _norm(x['degree'])) == k)
            if e.get('status') and not twin.get('status'):
                twin['status'] = e['status']     # the same entry in another file: its status is kept
        elif ok(', '.join(x for x in (e['degree'], e['school']) if x), 'education'):
            seen.add(k)
            edu.append(e)
    draft['education'] = edu[:extract.MAX_ITEMS]
    # the default headline is the first one: only the master file's own labelled line can be it. Another file's
    # labelled line is an alternative after it, or, with no master headline, waits on the review list to be placed
    defaults = _default_files([n for n, _d in md if not isinstance(_d, dict)])
    heads, alts = [], []
    for h, fname in got.headlines:
        if not ok(h, 'headline') or _norm(h) in {_norm(x) for x in heads + alts}:
            continue
        (heads if fname in defaults else alts).append(h)
    if heads:
        draft['headlines'] = [{'id': '', 'text': h} for h in heads + alts]
    else:
        got.unplaced += [{'section': 'Alternative headline', 'text': h} for h in alts]
    projects = []
    for p in got.projects.values():
        role = next((r for r in roles if r['company'] and _norm(r['company']) == _norm(p['name'])), None)   # newest first
        if role is not None:
            # one product printed as a role and as a project: the role stays and the project is left out; its lines
            # go under the role (a line the role already has is not repeated), so nothing it said is lost
            have, moved = {_norm(b['text']) for b in role['bullets']}, 0
            for b in p['bullets']:
                if _norm(b['text']) not in have and ok(b['text'], 'role'):
                    have.add(_norm(b['text']))
                    role['bullets'].append({'id': '', 'text': b['text'], 'flagship': False})
                    moved += 1
            got.unplaced.append({'section': 'Project kept as a role', 'text': '%s is also an employer in Experience, so it is not a project too: %d %s moved under that role.'
                                 % (p['name'], moved, 'line' if moved == 1 else 'lines')})
            continue
        uniq, have = [], set()
        for b in p['bullets']:
            if _norm(b['text']) not in have and ok(b['text'], 'project'):
                have.add(_norm(b['text']))
                uniq.append(b)
        p['bullets'] = uniq
        projects.append(p)
    if projects:
        draft['projects'] = projects[:extract.MAX_ITEMS]
    if phrases:
        draft['deny'] = phrases
    for other in drafts:   # a resume or an export uploaded with the KB: the KB wins on conflicts
        keep = {k: draft[k] for k in ('stories', 'deny') if draft.get(k)}
        draft = extract.merge(draft, other)
        draft.update(keep)
    for entry in roles[extract.MAX_ITEMS:] + projects[extract.MAX_ITEMS:]:
        got.unplaced.append({'section': 'Over import limit', 'text': entry.get('name') or entry.get('title') or entry.get('company') or 'Role'})
        got.unplaced.extend({'section': 'Over import limit', 'text': b['text']} for b in entry['bullets'])
    if extract._is_empty(draft) and not projects and not got.tagged and not ledger['claims'] and not ledger['deny'] and not phrases:
        raise extract.ExtractError('We could not find any profile details in those files. Try another file, or start with an empty profile.')
    extract._assign_ids(draft)
    for i, s in enumerate(draft['stories'], 1):
        s['id'] = 'story-%d' % i
    errors = profile_mod.validate(draft)
    if errors:
        raise extract.ExtractError('We could not turn those files into a profile. Try another file, or start with an empty profile.')
    # what was stripped or left out on purpose comes first, so a long list never hides it
    refused = refused_patterns(ledger['deny'])
    unplaced = stripped + [{'section': 'Deny pattern kept as text',
                            'text': 'Deny pattern %s"%s" is matched as literal text, not as a pattern: %s.'
                                    % ((r['id'] + ' ') if r['id'] else '', r['pattern'], r['reason'])} for r in refused]
    if got.skipped:
        # what was left out on purpose: the heading and a count, never the notes themselves
        unplaced.append({'section': 'Not imported', 'text': 'Notes are never part of the profile: ' + '; '.join(got.skipped)})
    unplaced += got.unplaced
    draft['ledger'] = dict(ledger, refused=refused)
    return draft, extract.cap_unplaced(extract.review_lines(unplaced))


def save_ledger(new):
    """Add a cleaned ledger to claims.json in the data folder (0600, atomic). Existing entries are never removed or
    changed: a claim is new when its id and fact are new, a deny pattern when its id and pattern are. Returns
    {'claims': added, 'deny': added}."""
    new, _ph, _bad = clean_ledger(new)
    if not new['claims'] and not new['deny']:
        return {'claims': 0, 'deny': 0}
    path = paths.claims_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text('utf-8'))
        except (OSError, ValueError):
            raise OSError('claims.json could not be read, so nothing was added to it')
        if not isinstance(data, dict):
            raise OSError('claims.json is not a JSON object, so nothing was added to it')
    added = {'claims': 0, 'deny': 0}
    for key, field in (('claims', 'fact'), ('deny', 'pattern')):
        have = data.get(key) if isinstance(data.get(key), list) else []
        ids = {x.get('id') for x in have if isinstance(x, dict) and x.get('id')}
        vals = {x.get(field) for x in have if isinstance(x, dict)}
        for x in new[key]:
            if (x['id'] and x['id'] in ids) or x[field] in vals:
                continue
            have.append(x)
            ids.add(x['id'])
            vals.add(x[field])
            added[key] += 1
        data[key] = have
    if not added['claims'] and not added['deny']:
        return added
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.claims-', suffix='.tmp')
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return added
