"""Draft-profile extraction from a resume or a LinkedIn export. Standard library only (PDF needs pypdf, or else the
pdftotext program from poppler).

Nothing here touches the network, and the disk only for the private temporary copy pdftotext reads (when pypdf is
not installed): every function takes bytes or text and returns a draft profile dict that passes
profile.validate(). Failures raise ExtractError with one plain-English sentence.
Heuristics are local and simple; the user reviews and edits the draft before anything is saved.
"""
import csv
import io
import logging
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from . import profile as profile_mod

MAX_FILE = 10 * 1024 * 1024
MAX_UNZIPPED = 30 * 1024 * 1024
MAX_ITEMS = 200
MAX_ZIP_ENTRIES = 2000


class ExtractError(Exception):
    """A problem the user can act on; str(e) is one plain-English sentence."""


# ---- dates and patterns ---------------------------------------------------

_MON = r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?'
_SEASON = r'(?:spring|summer|autumn|fall|winter)'
DATE = r'(?:(?:%s|%s)\s+\d{4}|\d{1,2}/\d{4}|\d{4}-\d{2}|\d{4})' % (_MON, _SEASON)
RANGE_RE = re.compile(r'(?P<s>%s)\s*(?:-|\u2013|\u2014|to)\s*(?P<e>%s|present|current|now|ongoing|today)' % (DATE, DATE), re.I)
_Y = r'(?:19|20)\d{2}'
_SDATE = r'(?:(?:%s|%s)\s+%s|\d{1,2}/%s|%s-\d{2}|%s)' % (_MON, _SEASON, _Y, _Y, _Y, _Y)
SINGLE_RE = re.compile(r'(?<![\w/-])(?:(?:since|from)\s+)?(?P<d>%s)(?![\w/-])|(?<!\w)(?P<p>present|current|ongoing)(?!\w)'
                       % _SDATE, re.I)
YEAR_RE = re.compile(r'\b(?:19|20)\d{2}\b')
EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
PHONE_RE = re.compile(r'(?<![\w/])\+?\d[\d\s().-]{6,}\d(?!\w)')
LINK_RE = re.compile(r'(?:https?://|www\.)\S+|(?:linkedin\.com|github\.com)/\S+', re.I)
BULLET_RE = re.compile(r'^\s*[-\u2022*\u2013\u00b7\u25aa\u2023]\s+')
# A date or a range of years has a phone's digits but is never a phone: 2026-11-02, 02/11/2026, 2019 - 2024
_DATE_SHAPE = re.compile(r'(?:19|20)\d{2}(?:\s*[./-]\s*\d{1,2}){1,2}|\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]\s*(?:19|20)?\d{2}|'
                         r'(?:19|20)\d{2}\s*[-\u2013\u2014]\s*(?:19|20)\d{2}|(?:19|20)\d{2}')


def phone_in(text):
    """The first phone-shaped match in the text that is not a date or a range of years, else None."""
    for m in PHONE_RE.finditer(text or ''):
        if not _DATE_SHAPE.fullmatch(m.group(0).strip()) and len(re.sub(r'\D', '', m.group(0))) >= 7:
            return m
    return None

_MONTHS = {m: i + 1 for i, m in enumerate('jan feb mar apr may jun jul aug sep oct nov dec'.split())}


def _norm_date(s):
    """Best-effort 'YYYY-MM' (or 'YYYY') so 'Jan 2020' and '2020-01' compare equal."""
    s = (s or '').strip().lower()
    m = re.match(r'([a-z]{3})[a-z]*\.?\s+(\d{4})$', s)
    if m and m.group(1) in _MONTHS:
        return '%s-%02d' % (m.group(2), _MONTHS[m.group(1)])
    m = re.match(r'(\d{1,2})/(\d{4})$', s)
    if m:
        return '%s-%02d' % (m.group(2), int(m.group(1)))
    return s


def _end(s):
    return '' if s.strip().lower() in ('present', 'current', 'now', 'ongoing', 'today') else s.strip()


# ---- section splitting ----------------------------------------------------

_HEADINGS = [
    ('summary', r'summary|professional summary|career summary|executive summary|profile|professional profile|about|'
                r'about me|objective|career objective|personal statement'),
    ('experience', r'experience|work experience|professional experience|relevant experience|employment|work history|'
                   r'employment history|career history|professional background|employment experience|'
                   r'experience and projects|career|work|where i have worked|where i worked|where i.ve worked|'
                   r'positions held|jobs|jobs held|relevant work experience|career experience'),
    ('education', r'education|education and training|education & training|academic background|academic qualifications'),
    ('skills', r'skills|technical skills|key skills|core skills|skills and tools|skills & tools|core competencies|'
               r'competencies|technologies|tools|skills & technologies|technical proficiencies'),
    ('topskills', r'top skills'),
    ('contact', r'contact|contact info|contact information|contact details'),
    ('projects', r'projects|personal projects|selected projects|side projects|independent projects|open source|'
                 r'open source projects|open-source projects|open source work'),
    ('other', r'targeting notes|targeting|target roles|standing answers|voice notes|voice|notes|additional notes|'
              r'certifications|certificates|'
              r'licenses|licenses & certifications|languages|awards|honors|honors-awards|honors & awards|interests|'
              r'hobbies|references|publications|volunteer|volunteering|volunteer experience|courses|training|'
              r'professional development|patents|recommendations|achievements|key achievements|accomplishments|'
              r'activities|memberships|additional information|portfolio'),
]
_SIDEBAR = ('languages', 'interests', 'hobbies')
_INLINE_OK = ('summary', 'skills', 'topskills', 'experience', 'education')
_INLINE_RX = re.compile(r'^([A-Za-z][A-Za-z &/-]{2,30}?)\s*:\s+(\S.*)$')


def _heading_info(line):
    t = line.strip().rstrip(':').strip().lower()
    if not t or len(t) > 40:
        return None, ''
    for kind, pat in _HEADINGS:
        if re.fullmatch(pat, t):
            return kind, t
    return None, ''


def _heading(line):
    return _heading_info(line)[0]


def _unknown_heading(ln, after, caps):
    """A short line that stands as a section heading but is not one this reader knows: 'Targeting notes:' on its
    own, or a line in capitals when the known headings are in capitals too. A line followed by dates is a role."""
    t = ln.strip()
    words = t.rstrip(':').split()
    if not words or len(words) > 5 or BULLET_RE.match(ln) or re.search(r'[|@\d,.;!?]', t.rstrip(':')):
        return False
    if any(_date_info(x) for x in after) or _SITE_RX.search(t) or profile_mod.looks_like_company(t.rstrip(':')) or _looks_title(t):
        return False
    if t.endswith(':'):
        return True
    return caps and t.isupper() and len(t) > 3


def _sections(lines, flags=None):
    """[(kind, name, lines)]. Handles 'Skills: a, b' on one line, and a sidebar block (Languages, Skills, Contact)
    that a two-column PDF dropped into the middle of Experience: a bullet, a long sentence or a dated header
    line that follows it goes back to Experience (with the header lines just above the date)."""
    out = [['pre', '', []]]
    caps = False  # the known headings seen so far are written in capitals
    for n, ln in enumerate(lines):
        k, name = _heading_info(ln)
        if k:
            caps = caps or (ln.strip().rstrip(':').isupper() and len(ln.strip()) > 3)
        elif len(out) > 1 and _unknown_heading(ln, lines[n + 1:n + 3], caps):
            # a heading this reader has no place for: its lines are listed as not placed, never dropped or
            # mixed into the section above
            k, name = 'other', ln.strip().rstrip(':').strip().lower()
        if not k:
            m = _INLINE_RX.match(ln)
            if m and _heading(m.group(1)) in _INLINE_OK:
                out.append([_heading(m.group(1)), m.group(1).strip().lower(), [m.group(2)]])
                continue
            prev = out[-1]
            has_exp = any(o[0] == 'experience' for o in out)
            side = prev[0] in ('skills', 'contact') or (prev[0] == 'other' and prev[1] in _SIDEBAR)
            if side and has_exp and prev[2]:
                if (prev[0] == 'other' and BULLET_RE.match(ln)
                        and all(len(x.split()) <= 4 and not BULLET_RE.match(x) for x in prev[2])):
                    out.append(['experience', 'experience', [ln]])
                    if flags is not None:
                        flags.append(ln)
                    continue
                di = _role_date(ln)
                long_text = bool(re.search(r'[.!?]$', ln) and len(ln.split()) > 3) or (BULLET_RE.match(ln) and len(ln.split()) > 6)
                if di or long_text:
                    back = []
                    if di and not (ln[:di[2]] + ln[di[3]:]).strip(' ,|()-\u2013\u2014'):
                        tail = prev[2][-2:]
                        if (len(tail) == 2 and any(_looks_title(x) for x in tail)
                                and all(len(x.split()) <= 8 and not BULLET_RE.match(x) for x in tail)):
                            back = tail
                            del prev[2][-2:]
                    out.append(['experience', 'experience', back + [ln]])
                    if flags is not None:
                        flags.append(ln)
                    continue
            out[-1][2].append(ln)
        else:
            out.append([k, name, []])
    return [tuple(o) for o in out]


def _clean_lines(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\x00', '').replace('\x0c', '\n')
    lines = []
    for ln in text.split('\n'):
        ln = ln.strip()
        if re.fullmatch(r'page \d+ of \d+', ln, re.I):
            continue
        if ln:
            lines.append(ln)
    return lines


def _join_wrapped(lines):
    """Bullet texts from description lines: a marked line starts a bullet; an unmarked line that continues a
    sentence (previous has no full stop and this one starts in lower case) is joined to the previous one."""
    out = []
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        marked = bool(BULLET_RE.match(ln))
        t = BULLET_RE.sub('', ln).strip()
        if (not marked and out and not re.search(r'[.!?:;]$', out[-1]) and (t[:1].islower() or out[-1].endswith(','))):
            out[-1] += ' ' + t
        elif t:
            out.append(t)
    return out


# ---- text parsing ---------------------------------------------------------

_TITLE_RX = profile_mod.TITLE_RX


def _looks_title(s):
    """A job title, and not an organisation's name: an employer is never taken for a title."""
    return profile_mod.looks_like_title(s)


# A web address in a header line: "Name | example.com". Only well-known endings count, so "Node.js" is not one.
_SITE_RX = re.compile(r'(?<![\w@.])(?:https?://|www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.'
                      r'(?:com|org|net|edu|gov|info|biz|app|dev|ai|io|co|me|uk|us|ca|de|fr|nl|se|no|es|it|ch|au|in)\b(?:/[^\s|,)]*)?(?![\w@])', re.I)


def _site_header(ln):
    """(rest of the line, web address) when a short header-like line carries a web address and no date; else None."""
    if BULLET_RE.match(ln) or len(ln.split()) > 10 or re.search(r'[.!?]$', ln) or EMAIL_RE.search(ln) or _date_info(ln):
        return None
    m = _SITE_RX.search(ln)
    if not m:
        return None
    rest = (ln[:m.start()] + ' ' + ln[m.end():]).strip(' ,|()-\u2013\u2014\t')
    return rest, m.group(0)


def _is_prose(ln):
    """A sentence, not a header: it ends like one or is too long to be a heading."""
    return bool(re.search(r'[.!?]$', ln)) or len(ln.split()) > 12


def _contact_from(lines, leftover=None):
    c = {'name': '', 'email': '', 'phone': '', 'location': '', 'links': []}
    joined = '\n'.join(lines)
    m = EMAIL_RE.search(joined)
    if m:
        c['email'] = m.group(0)
    for ln in lines:
        for lm in LINK_RE.findall(ln):
            lm = re.sub(r'\s*\(\w+\)$', '', lm.rstrip('.,;'))
            if lm not in c['links'] and '@' not in lm:
                c['links'].append(lm)
    for ln in lines:  # bare 'site.example.com/in/name' with no scheme
        for tok in re.split(r'\s*[|\u00b7\u2022\t]\s*|\s{3,}', ln):
            t = tok.strip()
            if re.fullmatch(r'[\w-]+(?:\.[\w-]+)+/\S*', t) and '@' not in t and t not in c['links']:
                c['links'].append(t)
    rest = []
    for ln in lines:
        for tok in re.split(r'\s*[|\u00b7\u2022\t]\s*|\s{3,}', ln):
            t = tok.strip()
            if not t or EMAIL_RE.search(t) or LINK_RE.search(t) or t in c['links']:
                continue
            pm = phone_in(t)
            if pm and not c['phone']:
                c['phone'] = pm.group(0).strip()
                t = (t[:pm.start()] + t[pm.end():]).strip(' ,;')
            if t:
                rest.append(t)
    for t in rest:  # a place is short, has no title word and no full stop; anything else is left for the user
        if (not c['location'] and len(t) <= 40 and len(t.split()) <= 4 and not _looks_title(t) and '.' not in t
                and not re.search(r'\d{3}', t)):
            c['location'] = t
        elif leftover is not None:
            leftover.append(t)
    return c


def _pieces(headers):
    """Split header lines into cells on tabs, pipes, spaced dashes and 'at'. A lone cell is split on commas."""
    cells = []
    for h in headers:
        for p in re.split(r'\t+|\s+[|\u2013\u2014-]\s+|\s+(?:at|@)\s+|\s{3,}', h):
            p = p.strip(' ,|-\u2013\u2014\t')
            if p:
                cells.append(p)
    if len(cells) == 1:
        cells = [p.strip() for p in re.split(r',\s+', cells[0]) if p.strip()]
    return cells


def _split_header(headers, known_loc=''):
    """(title, company, location) from header cells. A cell with a job-title word is the title; the next other
    cell is the company; further cells are a location. With no title word the order written is kept."""
    cells = _pieces(headers)
    if not cells:
        return '', '', ''
    if len(cells) == 1:
        # one cell alone: a title only when it reads as one; "Example Corp" above a date line is the employer
        return (cells[0], '', '') if _looks_title(cells[0]) else ('', cells[0], '')
    t = next((i for i, c in enumerate(cells) if _looks_title(c)), None)
    if t is None:
        # no cell reads as a job title, so none is stored as one: the employer, then what is left as the place
        c = next((i for i, x in enumerate(cells) if profile_mod.looks_like_company(x)), 0)
        return '', cells[c], ', '.join(cells[:c] + cells[c + 1:])
    title = cells[t]
    others = cells[:t] + cells[t + 1:]
    company, loc = others[0], ', '.join(others[1:])
    k = known_loc.strip().lower()
    if k and not loc and company.lower().endswith(', ' + k):
        company, loc = company[:-len(k) - 2].strip(), company[-len(k):]
    return title, company, loc


def _new_role(title, company, start, end, location='', bullets=None):
    return {'id': '', 'company': company, 'title': title, 'start': start, 'end': end, 'location': location,
            'bullets': [{'id': '', 'text': t, 'flagship': False} for t in (bullets or [])]}


def _date_info(ln):
    """(start, end, span_start, span_end) for a line that carries a date range, or one single date that stands at
    an edge of a short header-like line ('Acme Co, Analyst, 2019', 'Since 2021', 'Summer 2018', 'Present').
    A single date gives that date as the start and never invents an end; 'Present' alone gives neither."""
    m = RANGE_RE.search(ln)
    if m:
        return m.group('s'), _end(m.group('e')), m.start(), m.end()
    if BULLET_RE.match(ln) or len(ln.split()) > 12 or ln[:1].islower() or re.search(r'[.!?]$', ln):
        return None
    for m in SINGLE_RE.finditer(ln):
        before, after = ln[:m.start()].rstrip(), ln[m.end():].lstrip()
        if not before or before[-1] in ',|(\u2013\u2014-@' or not after or after[0] in ',|)\u2013\u2014-':
            return (m.group('d') or ''), '', m.start(), m.end()
    return None


def _role_date(ln, pending=False):
    """_date_info, but a single date must sit in a line that can be a role header: nothing else on it, a job-title
    word, a comma or dash separated pair, or header lines already waiting above it."""
    di = _date_info(ln)
    if di is None or RANGE_RE.search(ln):
        return di
    rest = (ln[:di[2]] + ' ' + ln[di[3]:]).strip(' ,|()-\u2013\u2014@')
    if not rest or pending or _looks_title(rest) or len(_pieces([rest])) >= 2:
        return di
    return None


def _parse_roles_generic(lines, known_loc='', unplaced=None, section='Experience'):
    roles, pending, cur = [], [], None
    unplaced = unplaced if unplaced is not None else []
    for i, ln in enumerate(lines):
        if BULLET_RE.match(ln):
            if cur is not None:
                cur['bullets'].append({'id': '', 'text': BULLET_RE.sub('', ln).strip(), 'flagship': False})
            else:
                pending.append(ln)
            continue
        site = _site_header(ln) if not _role_date(ln, bool(pending)) else None
        nxt = lines[i + 1] if i + 1 < len(lines) else ''
        if site and (site[0] or pending) and not (nxt and _role_date(nxt, True)):
            # "Name | example.com": an entry with a web address in place of dates (a side project) opens here,
            # so its lines do not join the role above
            heads = pending + ([site[0]] if site[0] else [])
            for stray in heads[:-2] if len(heads) > 2 else []:
                unplaced.append({'section': section, 'text': stray})
            title, company, loc = _split_header(heads[-2:], known_loc)
            cur = _new_role(title, company, '', '', loc)
            cur['url'] = site[1]
            roles.append(cur)
            pending = []
            continue
        if cur is not None and not pending and _is_prose(ln):
            # a sentence under a role is its text, never the next role's header
            if cur['bullets']:
                cur['bullets'][-1]['text'] += ' ' + ln
            else:
                cur['bullets'].append({'id': '', 'text': ln, 'flagship': False})
            continue
        di = _role_date(ln, bool(pending))
        if di:
            rest = (ln[:di[2]] + ' ' + ln[di[3]:]).strip(' ,|()-\u2013\u2014')
            heads = pending + ([rest] if rest else [])
            for stray in heads[:-2] if len(heads) > 2 else []:
                unplaced.append({'section': section, 'text': stray})
            title, company, loc = _split_header(heads[-2:], known_loc)
            cur = _new_role(title, company, di[0], di[1], loc)
            roles.append(cur)
            pending = []
            continue
        ahead = any(_role_date(lines[j]) for j in (i + 1, i + 2) if j < len(lines)
                    and (j == i + 1 or not (BULLET_RE.match(lines[i + 1]) or _is_prose(lines[i + 1]))))
        if (cur is not None and not pending and not ahead and not cur['bullets'] and (not cur['company'] or not cur['title'])
                and len(ln.split()) <= 8 and not re.search(r'[.!?]$', ln)):
            cells = _pieces([ln])
            first = cells[0] if cells else ''
            if first and ((not cur['title'] and _looks_title(first)) or (not cur['company'] and not _looks_title(first))):
                if not cur['title'] and _looks_title(first):
                    cur['title'] = first
                else:
                    cur['company'] = first
                if len(cells) > 1 and not cur['location']:
                    cur['location'] = ', '.join(cells[1:])
                continue
        if cur is not None and not pending and not ahead:
            if cur['bullets']:
                cur['bullets'][-1]['text'] += ' ' + ln
            else:
                cur['bullets'].append({'id': '', 'text': ln, 'flagship': False})
        else:
            pending.append(ln)
            cur = cur if not ahead else None
    for stray in pending:
        unplaced.append({'section': section, 'text': BULLET_RE.sub('', stray)})
    return roles


_DURATION_RX = re.compile(r'^\d+\s+(?:years?|yrs?|months?|mos?)(?:\s+\d+\s+(?:months?|mos?))?$', re.I)


def _parse_roles_linkedin(lines, unplaced=None):
    dates = [i for i, ln in enumerate(lines) if i >= 1 and RANGE_RE.search(lines[i])]
    roles, group, prev = [], '', -1
    for n, d in enumerate(dates):
        m = RANGE_RE.search(lines[d])
        title = lines[d - 1]
        before = lines[d - 2] if d >= 2 and d - 2 > prev else ''
        if before and _DURATION_RX.match(before):  # a company with several positions: Company / total time / Title
            group = lines[d - 3] if d >= 3 else ''
            company = group
        elif group and (not before or d - 2 <= prev + 1 or re.search(r'[.!?;:,]$', before) or len(before) > 70
                        or before[:1].islower()):
            company = group  # another position at the same company
        else:
            group, company = '', before
        stop = (dates[n + 1] - 1) if n + 1 < len(dates) else len(lines)
        if n + 1 < len(dates):
            nxt = dates[n + 1]
            nb = lines[nxt - 2] if nxt - 2 > d else ''
            nobody = not nb or nxt - 2 <= d + 1
            stop = nxt - 1 if (group and (nobody or re.search(r'[.!?;:,]$', nb) or len(nb) > 70 or nb[:1].islower())) \
                and not (nb and _DURATION_RX.match(nb)) else nxt - 2
            if nb and _DURATION_RX.match(nb):
                stop = nxt - 3
        body = lines[d + 1:max(stop, d + 1)]
        loc = ''
        if body and len(body[0]) <= 40 and '.' not in body[0] and not BULLET_RE.match(body[0]):
            loc, body = body[0], body[1:]
        if not _looks_title(title):
            # the line above the dates is not a job title (a resume laid out as Company / Dates / Title):
            # it is never stored as the title
            if company and _looks_title(company) and not group:
                title, company = company, title            # Title / Company / Dates
            else:
                if group:
                    stray, company = title, group
                elif not company or profile_mod.looks_like_company(title) or not profile_mod.looks_like_company(company):
                    stray, company = company, title        # the employer sits right above its dates
                else:
                    stray = title
                title = ''
                if stray and stray != company and unplaced is not None:
                    unplaced.append({'section': 'Experience', 'text': stray})
                if body and _looks_title(body[0]) and not _is_prose(body[0]) and len(body[0].split()) <= 8 and not BULLET_RE.match(body[0]):
                    title, body = body[0], body[1:]        # Company / Dates / Title
                elif loc and _looks_title(loc):
                    title, loc = loc, ''
        roles.append(_new_role(title, company, m.group('s'), _end(m.group('e')), loc, _join_wrapped(body)))
        prev = d
    return roles


_SCHOOL_RE = re.compile(r'university|college|institute|school|academy|polytechnic', re.I)
_EDU_SPLIT = re.compile(r'\s*[,|\u00b7\u2013\u2014\t]\s*|\s+at\s+|\s+-\s+')


def _edu_entry(school, degree, start, end, location='', status=''):
    out = {'id': '', 'school': school, 'degree': degree, 'start': start, 'end': end}
    if location:
        out['location'] = location
    if status:
        out['status'] = status
    return out


_EDU_STATUS = re.compile(r'\(?\b(incomplete|in progress|ongoing|not completed|not finished|unfinished|did not complete|'
                         r'deferred|withdrawn|expected(?:\s+\w+){0,2})\)?', re.I)
_DEGREE_RX = re.compile(r'\b(bachelor|master|b\.?sc?|m\.?sc?|b\.?a|m\.?a|b\.?eng|m\.?eng|ph\.?d|mba|diploma|certificate|'
                        r'degree|associate|program|programme|course|studies|engineering|science|arts|doctor)\b', re.I)


def _is_tagline(ln):
    """The line under the name when it is neither contact details nor a place: 'Engineering leader, platforms'."""
    t = ln.strip()
    if not t or EMAIL_RE.search(t) or PHONE_RE.search(t) or LINK_RE.search(t) or _SITE_RX.search(t) or _heading(t):
        return False
    if len(t) > 90 or re.search(r'[.!?]$', t):
        return False
    place = re.fullmatch(r"[A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,2}(?:, ?[A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,2}){0,2}", t)
    return _looks_title(t) or not place


def _parse_projects(lines, unplaced=None):
    """Entries under a Projects heading: a short header line ('Name | example.com', 'Name') and its bullets."""
    out, cur = [], None
    for ln in lines:
        one = re.match(r'^([^:]{2,60}):\s+(\S.*)$', ln)
        if one and not BULLET_RE.match(ln) and len(one.group(1).split()) <= 6 and not _SITE_RX.search(one.group(1)):   # 'Name: what it was' on one line
            cur = {'id': '', 'name': one.group(1).strip(), 'url': '', 'bullets': [{'id': '', 'text': one.group(2).strip()}]}
            out.append(cur)
            continue
        if BULLET_RE.match(ln) or (cur is not None and _is_prose(ln)):
            text = BULLET_RE.sub('', ln).strip()
            if cur is None:
                if unplaced is not None:
                    unplaced.append({'section': 'projects', 'text': text})
            elif cur['bullets'] and not BULLET_RE.match(ln):
                cur['bullets'][-1]['text'] += ' ' + text
            else:
                cur['bullets'].append({'id': '', 'text': text})
            continue
        m = _SITE_RX.search(ln)
        di = _date_info(ln)
        rest = ln
        if m:
            rest = ln[:m.start()] + ' ' + ln[m.end():]
        elif di:
            rest = ln[:di[2]] + ' ' + ln[di[3]:]
        cells = _pieces([rest.strip(' ,|()-\u2013\u2014\t')])
        name = cells[0] if cells else ''
        if not name and cur is not None and m and not cur['url']:
            cur['url'] = m.group(0)
            continue
        if not name:
            continue
        cur = {'id': '', 'name': name, 'url': m.group(0) if m else '', 'bullets': []}
        out.append(cur)
        for extra in cells[1:]:
            if unplaced is not None:
                unplaced.append({'section': 'projects', 'text': extra})
    return out


def _held_entry(held):
    return _edu_entry(held[1], '', '', '') if held[0] == 'school' else _edu_entry('', held[1], '', '')


def _parse_edu_generic(lines):
    out, held = [], None  # held: ('school'|'degree', text) from a line that had only one of the two
    held_loc = ''
    lines = [BULLET_RE.sub('', x) for x in lines]
    for n, ln in enumerate(lines):
        status = ''
        sm = _EDU_STATUS.search(ln)
        if sm:
            status = sm.group(1).lower()
            ln = (ln[:sm.start()] + ' ' + ln[sm.end():]).strip()
        m = RANGE_RE.search(ln)
        if m:
            start, end, rest = m.group('s'), _end(m.group('e')), ln[:m.start()] + ' ' + ln[m.end():]
        else:
            ys = YEAR_RE.findall(ln)
            start, end = '', (ys[-1] if ys else '')
            rest = YEAR_RE.sub('', ln)
        parts = [p.strip(' ()') for p in _EDU_SPLIT.split(rest) if p.strip(' ()')]
        if not parts:
            continue
        schools = [p for p in parts if _SCHOOL_RE.search(p)]
        location = ''
        nxt = lines[n + 1] if n + 1 < len(lines) else ''
        if schools:
            school = schools[0]
            others = [p for p in parts if p is not school]
            # "School, City": a short part that is not a program is where the school is, when a program is known
            if (held and held[0] == 'degree') or any(_DEGREE_RX.search(p) for p in others):
                place = [p for p in others if not _DEGREE_RX.search(p) and len(p.split()) <= 3]
                location = ', '.join(place)
                others = [p for p in others if p not in place]
            degree = ', '.join(others)
        elif (len(parts) >= 2 and not held and not start and not end and nxt
              and (_SCHOOL_RE.search(nxt) or RANGE_RE.search(nxt))):
            # "Program, City" above "School | dates": one entry, and the city is a place, not a school
            held, held_loc = ('degree', parts[0]), ', '.join(parts[1:])
            continue
        elif len(parts) >= 2:
            degree, school = parts[0], parts[1]
        else:
            degree, school = parts[0], ''
        if school and not degree and not start and not end:
            if held:
                out.append(_held_entry(held))
            held = ('school', school)
            continue
        if not school and degree and not start and not end and not held:
            held = ('degree', degree)
            continue
        if held:
            if held[0] == 'school' and not school:
                school, degree = held[1], degree
            elif held[0] == 'degree' and school and not degree:
                degree = held[1]
            else:
                out.append(_held_entry(held))
            held = None
        if not school and degree and not schools:
            school, degree = degree, ''  # a lone name is taken as the school, as before
        out.append(_edu_entry(school, degree, start, end, location or held_loc, status))
        held_loc = ''
    if held:
        out.append(_held_entry(held))
    return out


def _parse_edu_linkedin(lines):
    out = []
    for i, ln in enumerate(lines):
        m = re.search(r'\u00b7?\s*\((\d{4})?\s*(?:-|\u2013)?\s*(\d{4})?\)\s*$', ln)
        if m and i >= 1:
            degree = ln[:m.start()].strip(' \u00b7,')
            start, end = (m.group(1) or ''), (m.group(2) or '')
            if not m.group(2):
                start, end = '', start
            out.append(_edu_entry(lines[i - 1], degree, start, end))
    return out


def _split_items(text):
    """Split on commas, semicolons, bars and bullets, but not inside brackets: 'AWS (EC2, S3)' stays whole."""
    out, depth, cur = [], 0, ''
    for ch in text:
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth = max(0, depth - 1)
        if ch in ',;|\u2022\u00b7' and depth == 0:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    out.append(cur)
    return out


def _parse_skills(lines, unplaced=None):
    out, seen, cat = [], set(), ''
    for i, ln in enumerate(lines):
        ln = BULLET_RE.sub('', ln)
        m = re.match(r'^([A-Za-z][\w &/+-]{1,30}):\s+(.*)$', ln)
        line_cat = cat
        if m:
            line_cat, ln = m.group(1).strip(), m.group(2)
        elif (not re.search(r'[,;|\u2022\u00b7]', ln) and len(ln.split()) <= 4 and i + 1 < len(lines)
              and len([x for x in _split_items(lines[i + 1]) if x.strip()]) >= 2
              and not re.match(r'^[A-Za-z][\w &/+-]{1,30}:\s', lines[i + 1])):
            cat = ln.strip().rstrip(':')  # a group name on a line of its own
            continue
        for tok in _split_items(ln):
            t = tok.strip()
            if t and len(t) <= 60 and t.lower() not in seen:
                seen.add(t.lower())
                out.append({'id': '', 'name': t, 'category': line_cat})
            elif t and len(t) > 60 and unplaced is not None:
                unplaced.append({'section': 'Skills', 'text': t})
    return out


def _is_linkedin_layout(lines):
    low = [ln.lower() for ln in lines[:60]]
    return 'top skills' in low or any('(linkedin)' in ln for ln in low)


def _section_label(name):
    if re.search(r'project|portfolio|open source', name or ''):
        return 'projects'
    if re.search(r'certif|licen[cs]es', name or ''):
        return 'certifications'
    return name.title() if name else 'Other'


def _header_count(lines):
    """How many leading lines are the name and contact block: up to the last line (of the first six) holding an
    email, phone number or link; """
    n = 0
    for i, ln in enumerate(lines[:6]):
        if EMAIL_RE.search(ln) or LINK_RE.search(ln) or (PHONE_RE.search(ln) and not _role_date(ln)):
            n = i + 1
    if n and n < len(lines):  # a short Capitalised place name right under the contact lines belongs to it
        w = lines[n].split()
        if (n < 6 and len(w) <= 3 and all(x[:1].isupper() for x in w) and not _looks_title(lines[n])
                and not re.search(r'\d', lines[n]) and not _heading(lines[n])):
            n += 1
    return n


def _split_dated(lines, floor):
    """(head, experience_lines) for lines with no Experience heading above them: the experience part starts at the
    first dated header (and the header lines just above its date), never inside the first `floor` lines."""
    for d, ln in enumerate(lines):
        if d < floor:
            continue
        di = _role_date(ln, d > floor)
        if not di:
            continue
        rest = (ln[:di[2]] + ' ' + ln[di[3]:]).strip(' ,|()-\u2013\u2014@')
        if not rest:
            back = 2
        elif RANGE_RE.search(ln) or _looks_title(rest) or len(_pieces([rest])) >= 2:
            back = 0
        else:
            back = 1
        start = d
        while back and start > floor and not BULLET_RE.match(lines[start - 1]) and len(lines[start - 1].split()) <= 8:
            start -= 1
            back -= 1
        return lines[:start], lines[start:]
    return lines, []


def _rescue_name(secs):
    """A sidebar-first PDF puts the name after the sidebar blocks, so it ends up as the last line of one of them
    (followed by a headline). Returns (name, section index) or ('', -1)."""
    last_main = next((i for i, (k, _, _) in enumerate(secs) if k in ('summary', 'experience', 'education')), len(secs))
    for i in range(last_main - 1, 0, -1):
        k, nm, body = secs[i]
        if not (k in ('skills', 'contact') or (k == 'other' and nm in _SIDEBAR)):
            continue
        for j in range(len(body) - 1, -1, -1):
            w = body[j].split()
            if (2 <= len(w) <= 4 and all(x[:1].isupper() for x in w) and not re.search(r'\d|@', body[j])
                    and not _looks_title(body[j]) and j + 1 < len(body) and _looks_title(body[j + 1])
                    and len(body[j + 1].split()) <= 5 and j + 1 == len(body) - 1):
                return body[j], i
        return '', -1
    return '', -1


def _parse_text(text):
    """(draft profile, unplaced) where unplaced lists the lines that were read but not put anywhere."""
    lines = _clean_lines(text)
    draft = profile_mod.empty_profile()
    unplaced = []
    if not lines:
        return draft, unplaced
    linkedin = _is_linkedin_layout(lines)
    name = loc = ''
    if linkedin:
        h = next((i for i, ln in enumerate(lines) if _heading(ln) in ('summary', 'experience', 'education')), None)
        if h is not None and h >= 3:
            name, loc = lines[h - 3], lines[h - 1]
            if lines[h - 2].strip():
                unplaced.append({'section': 'Headline', 'text': lines[h - 2]})
            lines = lines[:h - 3] + lines[h:]
    back_in = []
    secs = _sections(lines, back_in)
    rescued = ''
    if not linkedin and not any(k == 'pre' and b for k, _, b in secs):
        rescued, ri = _rescue_name(secs)
        if rescued:
            k, nm, body = secs[ri]
            j = body.index(rescued)
            for t in body[j + 1:]:
                unplaced.append({'section': 'Headline', 'text': t})
            secs[ri] = (k, nm, body[:j])
    if len(back_in) >= 2 and not linkedin:  # sidebar headings with main-column lines coming back more than once
        unplaced.append({'section': 'two-column?', 'text': 'Lines from two columns look interleaved; check the '
                         'roles, skills and contact details in the draft against your resume.'})
    pre, by = [], {}
    for kind, sname, body in secs:
        if kind == 'pre':
            pre = body
        elif kind == 'other':
            for ln in body:
                unplaced.append({'section': _section_label(sname), 'text': ln})
        else:
            by.setdefault(kind, []).extend(body)
    if linkedin:
        cl = by.get('contact', [])
        joined = []
        for ln in cl:  # re-join URLs that the PDF wrapped
            if joined and joined[-1].endswith('-'):
                joined[-1] += ln
            else:
                joined.append(ln)
        draft['contact'] = _contact_from(joined)
        draft['contact']['name'] = name
        draft['contact']['location'] = loc
        skills_lines = by.get('topskills', []) + by.get('skills', [])
        roles = _parse_roles_linkedin(by.get('experience', []), unplaced)
        edu = _parse_edu_linkedin(by.get('education', []))
        for ln in pre:
            unplaced.append({'section': 'Header', 'text': ln})
    else:
        if rescued:
            name = rescued
        elif (pre and not EMAIL_RE.search(pre[0]) and len(pre[0]) < 60 and len(pre[0].split()) <= 6
                and not re.search(r'\d{3}', pre[0])):
            name, pre = pre[0], pre[1:]
            if name.lower() in ('resume', 'curriculum vitae', 'cv') and pre:
                name, pre = pre[0], pre[1:]
            # the line under the name is a positioning line (a tagline), not a place: it goes to `headlines`
            if pre and _is_tagline(pre[0]):
                draft['headlines'] = [{'id': '', 'text': pre[0].strip()}]
                pre = pre[1:]
        left = []
        if not by.get('experience'):  # no Experience heading: find the roles by their dates
            floor = _header_count(pre)
            head, exp_lines = _split_dated(pre, floor)
            if not exp_lines and by.get('summary'):
                sh, exp_lines = _split_dated(by['summary'], 0)
                by['summary'] = sh
            elif exp_lines:
                unplaced.extend({'section': 'Header', 'text': t} for t in head[floor:])
                pre = head[:floor]
            if not exp_lines:
                tail = pre[floor:]  # nothing dated: show the lines after the contact block instead of dropping them
                pre = pre[:floor]
                unplaced.extend({'section': 'experience?', 'text': BULLET_RE.sub('', t)} for t in tail)
            else:
                by['experience'] = exp_lines
        for kind in ('experience', 'education', 'skills'):  # an email or phone from a sidebar, stranded mid-column
            keep = []
            for ln in by.get(kind, []):
                if EMAIL_RE.fullmatch(ln.strip()) or (PHONE_RE.fullmatch(ln.strip()) and not _date_info(ln)):
                    by.setdefault('contact', []).append(ln)
                else:
                    keep.append(ln)
            if kind in by:
                by[kind] = keep
        draft['contact'] = _contact_from(pre + by.get('contact', []), left)
        draft['contact']['name'] = name
        unplaced.extend({'section': 'Header', 'text': t} for t in left)
        skills_lines = by.get('skills', []) + by.get('topskills', [])
        known = draft['contact']['location'].split(',')[0]
        roles = _parse_roles_generic(by.get('experience', []), known, unplaced)
        edu = _parse_edu_generic(by.get('education', []))
    draft['summary'] = ' '.join(by.get('summary', [])).strip()
    draft['roles'] = roles[:MAX_ITEMS]
    draft['skills'] = _parse_skills(skills_lines, unplaced)[:MAX_ITEMS]
    draft['education'] = edu[:MAX_ITEMS]
    projects = _parse_projects(by.get('projects', []), unplaced)[:MAX_ITEMS]
    if projects:
        draft['projects'] = projects
    return draft, unplaced


def parse_text(text):
    """A draft profile from resume text or LinkedIn 'Save to PDF' text."""
    return _parse_text(text)[0]


# ---- DOCX -----------------------------------------------------------------

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def _check_zip(zf):
    infos = zf.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ExtractError('That zip or Word file holds too many files to read.')
    if sum(i.file_size for i in infos) > MAX_UNZIPPED:
        raise ExtractError('That zip or Word file is too large to read.')


def parse_docx(data):
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        info = zf.getinfo('word/document.xml')
    except (zipfile.BadZipFile, KeyError):
        raise ExtractError('That file is not a readable Word (.docx) document. Save it again as .docx or PDF and retry.')
    _check_zip(zf)
    if info.file_size > MAX_UNZIPPED:
        raise ExtractError('That Word document is too large to read.')
    raw = zf.read(info)
    try:
        raw.decode('utf-8')  # plain UTF-8 only: no UTF-16/32 or other encodings that hide a DOCTYPE
        if b'\x00' in raw or raw[:2] in (b'\xff\xfe', b'\xfe\xff') or re.search(rb'encoding\s*=\s*["\'](?!utf-8["\'])', raw[:200], re.I):
            raise UnicodeError
    except UnicodeError:
        raise ExtractError('That Word document is not saved as plain UTF-8 text inside, so it was not read. Save it again as .docx or PDF and retry.')
    if re.search(rb'<!\s*(DOCTYPE|ENTITY)', raw, re.I):
        raise ExtractError('That Word document has content this app will not read. Save it again as .docx or PDF and retry.')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise ExtractError('That Word document is damaged and could not be read.')
    lines = []
    for p in root.iter(_W + 'p'):
        parts = []
        for el in p.iter():
            if el.tag == _W + 't':
                parts.append(el.text or '')
            elif el.tag == _W + 'tab':
                parts.append('\t')
            elif el.tag in (_W + 'br', _W + 'cr'):
                parts.append('\n')
        txt = ''.join(parts).strip()
        if txt and p.find('%spPr/%snumPr' % (_W, _W)) is not None and not BULLET_RE.match(txt):
            txt = '- ' + txt
        lines.append(txt)
    return '\n'.join(lines)


# ---- PDF ------------------------------------------------------------------

def _decolumn(text):
    """Layout-mode PDF text of one page. If many lines have a gap at the same column and some lines have text only
    right of it, the page is two columns: emit each run of rows as the left column, then the right column."""
    rows = text.split('\n')
    ends = sorted(m.end() for ln in rows for m in re.finditer(r'(?<=\S)\s{3,}(?=\S)', ln))
    if len(ends) < 3:
        return text
    mid = ends[len(ends) // 2]
    near = [e for e in ends if abs(e - mid) <= 12]
    c = min(near)  # the right column starts a few characters apart from row to row; split at the leftmost start
    gaps = sum(1 for ln in rows for m in re.finditer(r'(?<=\S)\s{3,}(?=\S)', ln) if m.start() < c <= m.end())
    right_only = [ln for ln in rows if ln[:c].strip() == '' and ln[c:].strip() and c >= 8]
    cells = [ln[c:].strip() for ln in rows if len(ln) > c and ln[c - 1:c].isspace() and ln[:c].strip() and ln[c:].strip()]
    if gaps < 3 or len(right_only) < 2 or all(_date_info(x) and not re.search(r'[a-z]{4}', x.replace('Present', ''))
                                                for x in cells):
        return text
    out, left, right = [], [], []

    def flush():
        out.extend(left + right)
        left.clear()
        right.clear()
    for ln in rows:
        if not ln.strip():
            continue
        if len(ln) <= c - 1 or (ln[c - 1].isspace() and (len(ln) < c + 1 or ln[c - 2:c].isspace() or not ln[:c].strip())):
            if ln[:c].strip():
                left.append(ln[:c].strip())
            if ln[c:].strip():
                right.append(ln[c:].strip())
        else:
            flush()
            out.append(ln.strip())
    flush()
    return '\n'.join(out)


def _page_text(pg):
    plain = pg.extract_text() or ''
    try:  # layout-aware extraction keeps columns apart where this pypdf has it
        lay = pg.extract_text(extraction_mode='layout') or ''
    except Exception:
        return plain
    if len(re.sub(r'\s', '', lay)) < 0.9 * len(re.sub(r'\s', '', plain)):
        return plain
    return _decolumn(lay)


PDF_READERS = ('pdftotext', 'pypdf')   # one order everywhere: import here, and the ATS check (ats_check.extractor)


def pdf_reader():
    """The first of PDF_READERS on this computer: 'pdftotext' (poppler) when that program is installed, else 'pypdf'
    when it can be imported, else ''."""
    if shutil.which('pdftotext'):
        return 'pdftotext'
    try:
        import pypdf  # noqa: F401
        return 'pypdf'
    except ImportError:
        return ''


PDF_PAGES = 40


def _pdftotext_pages(data, layout):
    """The text of each page (at most PDF_PAGES) as pdftotext reads it, run locally on a private temporary copy."""
    with tempfile.TemporaryDirectory() as d:
        src = str(Path(d) / 'in.pdf')
        with open(src, 'wb') as f:
            f.write(data)
        argv = ['pdftotext', '-q', '-l', str(PDF_PAGES)] + (['-layout'] if layout else []) + ['-enc', 'UTF-8', src, '-']
        try:
            r = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        except (subprocess.SubprocessError, OSError):
            raise ExtractError('That PDF could not be read; it may be damaged. Try another file or save it as PDF again.')
    if r.returncode != 0:
        # poppler's exit status 1 is "error opening a PDF file", which a password also gives (it says so on stderr)
        if b'password' in (r.stderr or b'').lower() or r.returncode == 3:
            raise ExtractError('That PDF is password-protected. Remove the password or upload another file.')
        raise ExtractError('That PDF could not be read; it may be damaged. Try another file or save it as PDF again.')
    return r.stdout.decode('utf-8', 'replace').split('\f')


def _pdftotext(data):
    """The same choice as _page_text, page by page: the layout text, column-split, unless it lost text."""
    plain, lay = _pdftotext_pages(data, False), _pdftotext_pages(data, True)
    out = []
    for i, p in enumerate(plain):
        lo = lay[i] if i < len(lay) else ''
        out.append(p if len(re.sub(r'\s', '', lo)) < 0.9 * len(re.sub(r'\s', '', p)) else _decolumn(lo))
    return '\n'.join(out)


def parse_pdf(data):
    tool = pdf_reader()
    if not tool:
        raise ExtractError('Reading PDF files needs the pypdf package or the pdftotext program (from poppler). Install one '
                           'with "pip install pypdf", or upload a .docx or .txt version instead.')
    if tool == 'pdftotext':
        text = _pdftotext(data)
        if not text.strip():
            raise ExtractError('That PDF has no readable text (it may be a scan). Try a text-based PDF, a .docx, or a .txt.')
        return text
    import pypdf
    logging.getLogger('pypdf').setLevel(logging.CRITICAL)
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractError('That PDF is password-protected. Remove the password or upload another file.')
        text = '\n'.join(_page_text(pg) for pg in reader.pages[:PDF_PAGES])
    except ExtractError:
        raise
    except Exception:
        raise ExtractError('That PDF could not be read; it may be damaged. Try another file or save it as PDF again.')
    if not text.strip():
        raise ExtractError('That PDF has no readable text (it may be a scan). Try a text-based PDF, a .docx, or a .txt.')
    return text


# ---- LinkedIn data export -------------------------------------------------

def _csv_rows(data):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('cp1252', errors='replace')
    rows = list(csv.DictReader(io.StringIO(text)))
    return [{(k or '').strip().lower(): (v or '').strip() for k, v in r.items()} for r in rows]


_CSV_NAME_KINDS = (('email', 'email'), ('position', 'positions'), ('education', 'education'),
                   ('skill', 'skills'), ('profile', 'profile'))


def _csv_name_kind(name):
    """The kind of an export CSV told by its file name alone, or None."""
    n = re.split(r'[\\/]', name or '')[-1].lower()
    for key, kind in _CSV_NAME_KINDS:
        if key in n:
            return kind
    return None


def _kind_of_csv(name, rows_head):
    kind = _csv_name_kind(name)
    if kind:
        return kind
    cols = set(rows_head[0]) if rows_head else set()
    if 'company name' in cols:
        return 'positions'
    if 'school name' in cols:
        return 'education'
    if 'first name' in cols:
        return 'profile'
    if 'email address' in cols:
        return 'email'
    if cols == {'name'}:
        return 'skills'
    return None


def parse_linkedin_csvs(named):
    """named: list of (filename, bytes) for the export's CSVs. Returns a draft profile."""
    return _csv_draft(named)[0]


def _csv_draft(named):
    """(draft, unplaced). Files that are not used (Certifications.csv, Projects.csv and so on) are named."""
    draft = profile_mod.empty_profile()
    unplaced = []
    found = False
    for name, data in named:
        if data is None:   # a member of an uploaded zip that was not read: only its name is known
            if len(unplaced) < 20:
                unplaced.append({'section': 'Files not used', 'text': re.split(r'[\\/]', name)[-1]})
            continue
        try:
            rows = _csv_rows(data)
        except (csv.Error, ValueError):
            raise ExtractError('One of the LinkedIn export files (%s) could not be read as a table.' % name.rsplit('/', 1)[-1])
        kind = _kind_of_csv(name, rows)
        if kind is None or not rows:
            if rows and len(unplaced) < 20:
                unplaced.append({'section': 'Files not used', 'text': name.rsplit('/', 1)[-1]})
            continue
        found = True
        if kind == 'profile':
            r = rows[0]
            c = draft['contact']
            c['name'] = ('%s %s' % (r.get('first name', ''), r.get('last name', ''))).strip()
            c['location'] = r.get('geo location', '')
            c['email'] = c['email'] or r.get('email address', '') or r.get('email', '')
            draft['summary'] = r.get('summary', '')
            for w in re.split(r'[\s,]+', r.get('websites', '').strip('[]')):
                w = re.sub(r'^\w+:(?=https?)', '', w)
                if w and w not in c['links']:
                    c['links'].append(w)
        elif kind == 'email':
            if not draft['contact']['email']:
                draft['contact']['email'] = rows[0].get('email address', '')
        elif kind == 'positions':
            for r in rows[:MAX_ITEMS]:
                bullets = _join_wrapped(r.get('description', '').split('\n'))
                draft['roles'].append(_new_role(r.get('title', ''), r.get('company name', ''), r.get('started on', ''),
                                                _end(r.get('finished on', '')), r.get('location', ''), bullets))
        elif kind == 'education':
            for r in rows[:MAX_ITEMS]:
                draft['education'].append(_edu_entry(r.get('school name', ''), r.get('degree name', ''),
                                                     r.get('start date', ''), r.get('end date', '')))
        elif kind == 'skills':
            draft['skills'] = _parse_skills([r.get('name', '') for r in rows if r.get('name')])[:MAX_ITEMS]
    if not found:
        raise ExtractError('None of those files look like a LinkedIn data export. Expect Profile.csv, Positions.csv, '
                           'Education.csv or Skills.csv.')
    return draft, unplaced


# ---- merge ----------------------------------------------------------------

def merge(a, b):
    """Merge draft b into draft a: a wins on conflicts; b fills blanks and adds new roles, skills, education."""
    out = profile_mod.empty_profile()
    for k in ('name', 'email', 'phone', 'location'):
        out['contact'][k] = a['contact'][k] or b['contact'][k]
    out['contact']['links'] = list(a['contact']['links']) + [x for x in b['contact']['links'] if x not in a['contact']['links']]
    out['summary'] = a['summary'] or b['summary']
    seen = {}
    for src in (a, b):
        for r in src['roles']:
            key = (r['company'].strip().lower(), r['title'].strip().lower(), _norm_date(r['start']))
            if key in seen:
                ex = seen[key]
                for f in ('end', 'location'):
                    ex[f] = ex[f] or r[f]
                have = {x['text'].strip().lower() for x in ex['bullets']}
                ex['bullets'] += [x for x in r['bullets'] if x['text'].strip().lower() not in have]
            else:
                seen[key] = {**r, 'bullets': list(r['bullets'])}
                out['roles'].append(seen[key])
    out['roles'] = _fold_empty_roles(out['roles'])
    for k, name in (('headlines', 'text'), ('projects', 'name')):
        got = []
        for src in (a, b):
            for x in src.get(k) or []:
                if x[name].strip().lower() not in {y[name].strip().lower() for y in got}:
                    got.append(dict(x))
        if got:
            out[k] = got
    sk = set()
    for src in (a, b):
        for s in src['skills']:
            if s['name'].lower() not in sk:
                sk.add(s['name'].lower())
                out['skills'].append(dict(s))
    ed = {}
    for src in (a, b):
        for e in src['education']:
            key = (e['school'].strip().lower(), e['degree'].strip().lower())
            if key in ed:
                ed[key]['start'] = ed[key]['start'] or e['start']
                ed[key]['end'] = ed[key]['end'] or e['end']
            else:
                ed[key] = dict(e)
                out['education'].append(ed[key])
    return out


def _title_words(t):
    return {w for w in re.findall(r'[a-z]+', (t or '').lower()) if w not in ('of', 'and', 'the', 'for', 'at', 'in')}


def _close_titles(x, y):
    a, b = _title_words(x), _title_words(y)
    if not a or not b:
        return True  # a missing title on one side does not keep two entries apart
    return a <= b or b <= a or len(a & b) / len(a | b) >= 0.5


def _fold_empty_roles(roles):
    """A position with no bullets (a LinkedIn position with no description) joins a role of the same company and
    a close title that has bullets, even when the dates are missing or differ. The bullets are kept; the entry that
    came first keeps its place and fills its blanks from the other."""
    out = list(roles)
    for r in [x for x in out if not x['bullets']]:
        co = r['company'].strip().lower()
        if not co:
            continue
        twin = next((x for x in out if x is not r and x['bullets'] and x['company'].strip().lower() == co
                     and _close_titles(x['title'], r['title'])), None)
        if twin is None:
            continue
        first, second = (r, twin) if out.index(r) < out.index(twin) else (twin, r)
        for f in ('title', 'start', 'end', 'location', 'url'):
            if not first.get(f) and second.get(f):
                first[f] = second[f]
        first['bullets'] = list(twin['bullets'])
        out.remove(second)
    return out


# ---- entry points ---------------------------------------------------------

def _assign_ids(d):
    d['roles'] = profile_mod.restore_titles(d)['roles']   # a title is a field, never a role's first bullet
    for i, r in enumerate(d['roles'], 1):
        r['id'] = 'role-%d' % i
        for j, b in enumerate(r['bullets'], 1):
            b['id'] = 'role-%d-b%d' % (i, j)
    for i, s in enumerate(d['skills'], 1):
        s['id'] = 'skill-%d' % i
    for i, e in enumerate(d['education'], 1):
        e['id'] = 'edu-%d' % i
    for i, h in enumerate(d.get('headlines') or [], 1):
        h['id'] = 'headline-%d' % i
    for i, p in enumerate(d.get('projects') or [], 1):
        p['id'] = 'project-%d' % i
        for j, b in enumerate(p['bullets'], 1):
            b['id'] = 'project-%d-b%d' % (i, j)
    return d


def _is_empty(d):
    c = d['contact']
    return not (c['name'] or c['email'] or c['phone'] or d['summary'] or d['roles'] or d['skills'] or d['education'])


def _decode_text(data):
    if b'\x00' in data[:4096]:
        raise ExtractError('That file is not plain text, a PDF, or a Word document. Try another file.')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('cp1252', errors='replace')


def _one(name, data):
    """Classify one upload. Returns ('resume', (draft, unplaced)) or ('csv', [(name, bytes), ...])."""
    kind, val = _raw(name, data)
    if kind != 'resume':
        return kind, val
    draft, unplaced = _parse_text(val)
    if data.startswith(b'PK'):
        # a bullet the person set in bold in a Word file is one they marked: it becomes a flagship bullet
        bold = docx_bold_lines(data)
        for r in draft['roles']:
            for b in r['bullets']:
                if re.sub(r'\s+', ' ', b['text']).strip() in bold:
                    b['flagship'] = True
    return kind, (draft, unplaced)


def docx_bold_lines(data):
    """The paragraphs of a Word file in which every run of text is bold, without their bullet marks. Set of text.
    Reads the bytes already checked by parse_docx; anything unexpected gives an empty set."""
    out = set()
    try:
        root = ET.fromstring(zipfile.ZipFile(io.BytesIO(data)).read('word/document.xml'))
    except Exception:
        return out
    off = ('0', 'false', 'off')
    for p in root.iter(_W + 'p'):
        runs = [(r, ''.join(t.text or '' for t in r.iter(_W + 't'))) for r in p.iter(_W + 'r')]
        runs = [(r, t) for r, t in runs if t.strip()]
        if not runs:
            continue

        def is_bold(r):
            b = r.find('%srPr/%sb' % (_W, _W))
            return b is not None and (b.get(_W + 'val') or '1').lower() not in off
        if all(is_bold(r) for r, _t in runs):
            text = BULLET_RE.sub('', re.sub(r'\s+', ' ', ''.join(t for _r, t in runs)).strip()).strip()
            if text:
                out.add(text)
    return out


NEEDED_CSVS = ('profile.csv', 'positions.csv', 'education.csv', 'skills.csv')
MAX_MODEL_TEXT = 120 * 1024


def upload_text(files):
    """The uploads as one plain text, for the opt-in model import: each resume's text as read from the posted
    bytes, and from a LinkedIn export only the four CSV files the reader uses. Nothing is fetched or written."""
    if not files:
        raise ExtractError('No file was received. Choose a resume or a LinkedIn export and try again.')
    parts = []
    for name, data in files:
        kind, val = _raw(name, data, want=lambda base: base in NEEDED_CSVS)
        if kind == 'resume':
            parts.append(('RESUME', '\n'.join(_clean_lines(val))))
        else:
            for cname, cdata in val:
                base = re.split(r'[\\/]', cname)[-1].lower()
                if cdata is not None and base in NEEDED_CSVS:
                    parts.append(('LINKEDIN EXPORT ' + base, _decode_text(cdata).strip()))
    if not parts:
        raise ExtractError('None of those files hold text this app can read.')
    text = '\n\n'.join('=== %s ===\n%s' % p for p in parts)
    if len(text.encode('utf-8')) > MAX_MODEL_TEXT:
        # the caller (server/app.py _model_import) falls back to the built-in reader and says so
        raise ExtractError('Those files hold too much text to send to the provider.')
    return text


def _raw(name, data, want=None):
    """Classify one upload without parsing it. Returns ('resume', text) or ('csv', [(name, bytes or None), ...]).
    From a zip only the CSV members that are wanted are read: want(lower-cased file name) decides, by default
    the export files the reader uses (Profile, Positions, Education, Skills, Email Addresses). Every other CSV
    member is listed by name with None, and its bytes are never read."""
    want = want or (lambda base: _csv_name_kind(base) is not None)
    if not data or not data.strip():
        raise ExtractError('That file is empty. Try another file, or start with an empty profile.')
    if len(data) > MAX_FILE:
        raise ExtractError('That file is larger than 10 MB. Try a smaller file.')
    lower = (name or '').lower()
    if data.startswith(b'%PDF'):
        return 'resume', parse_pdf(data)
    if data.startswith(b'PK'):
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
            names = zf.namelist()
        except zipfile.BadZipFile:
            raise ExtractError('That zip or Word file is damaged and could not be opened.')
        _check_zip(zf)
        if 'word/document.xml' in names:
            return 'resume', parse_docx(data)
        csvs, total = [], 0
        for info in zf.infolist():
            if info.filename.lower().endswith('.csv') and not info.is_dir():
                if not want(re.split(r'[\\/]', info.filename)[-1].lower()):
                    csvs.append((info.filename, None))
                    continue
                total += info.file_size
                if total > MAX_UNZIPPED:
                    raise ExtractError('That zip file is too large to read.')
                csvs.append((info.filename, zf.read(info)))
        if not any(d is not None for _n, d in csvs):
            raise ExtractError('That zip file holds no LinkedIn CSV files. Expect Profile.csv, Positions.csv and so on.')
        return 'csv', csvs
    if lower.endswith('.csv'):
        return 'csv', [(name, data)]
    if lower.endswith('.pdf'):
        raise ExtractError('That PDF could not be read; it may be damaged. Try another file or save it as PDF again.')
    if lower.endswith(('.docx', '.doc')):
        raise ExtractError('That file is not a readable Word (.docx) document. Save it again as .docx or PDF and retry.')
    return 'resume', _decode_text(data)


MAX_UNPLACED = 200
MAX_REVIEW_TEXT = 400   # characters: a review line longer than this is kept whole and marked over cap, never cut


def review_lines(unplaced):
    """The review list from [{'section', 'text'}]: empty lines dropped, the section name capped. A line is never
    stored cut, since the person may place it in the profile as it stands: one over MAX_REVIEW_TEXT is kept whole,
    its section marked "over cap" and `over_cap` set, so the review screen can say it needs shortening."""
    out = []
    for u in unplaced:
        text, section = str(u['text']), str(u['section'])[:60]
        if not text.strip():
            continue
        if len(text) > MAX_REVIEW_TEXT:
            out.append({'section': section[:47] + ' \u2014 over cap', 'text': text, 'over_cap': True})
        else:
            out.append({'section': section, 'text': text})
    return out


def cap_unplaced(lines, cap=None):
    """The review list, never cut in silence: up to the cap every line is kept; past it, the first cap - 1 lines are
    kept and the last entry says exactly how many more were read and not shown."""
    cap = MAX_UNPLACED if cap is None else cap
    if len(lines) <= cap:
        return list(lines)
    more = len(lines) - (cap - 1)
    return list(lines[:cap - 1]) + [{'section': 'Not shown', 'text': '%d more %s not shown' % (more, 'line' if more == 1 else 'lines')}]


def extract_files_report(files):
    """files: list of (filename, bytes). Returns (draft, unplaced): a validated draft profile and the lines that
    were read but could not be placed ([{'section', 'text'}]). The unplaced list is for the review screen only;
    it is never part of the profile. Raises ExtractError."""
    if not files:
        raise ExtractError('No file was received. Choose a resume or a LinkedIn export and try again.')
    resumes, csvs, unplaced = [], [], []
    for name, data in files:
        kind, val = _one(name, data)
        if kind == 'resume':
            resumes.append(val[0])
            unplaced.extend(val[1])
        else:
            csvs.extend(val)
    drafts = []
    if csvs:
        cd, cu = _csv_draft(csvs)
        drafts.append(cd)
        unplaced.extend(cu)
    drafts = resumes + drafts  # resume first, so it wins on conflicts
    draft = drafts[0]
    for other in drafts[1:]:
        draft = merge(draft, other)
    if _is_empty(draft):
        raise ExtractError('We could not find any profile details in that file. Try another file, or start with an empty profile.')
    _assign_ids(draft)
    if profile_mod.validate(draft):
        raise ExtractError('We could not turn that file into a profile. Try another file, or start with an empty profile.')
    return draft, cap_unplaced(review_lines(unplaced))


def extract_files(files):
    """files: list of (filename, bytes). Returns a validated draft profile; raises ExtractError."""
    return extract_files_report(files)[0]
