"""Render a profile (docs/PROFILE-SCHEMA.md) to a resume as HTML, and to PDF through a local headless browser.

Every rendered claim comes from a profile item; each block carries its item id in a data attribute
(`data-item` for list items, `data-source` for fields such as contact and summary).
Templates live in templates/resume/<name>/{template.html,tokens.json}.
"""
import html, json, os, re, shutil, string, subprocess, sys, tempfile, zlib
from pathlib import Path

from . import appinfo, fact_guard, fonts
from . import profile as profile_mod

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / 'templates' / 'resume'
PAGES = {'A4': ('A4', '210mm', '297mm'), 'Letter': ('Letter', '216mm', '279mm')}
SPACING = {'compact': 0.8, 'normal': 1.0, 'roomy': 1.15}
SECTIONS = ('summary', 'competencies', 'experience', 'projects', 'contact', 'skills', 'education')
DEFAULT_TEMPLATE = 'classic'
# Layouts with more than one column: still offered, but an applicant-tracking system can read them out of order.
MULTI_COLUMN = ('two-rail', 'ledger')
LAYOUT_WARNING = 'Two-column layouts can be misread by applicant-tracking systems. Classic is one column and reads in order.'
MIN_CONTRAST = 4.5
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


class RenderError(Exception):
    """A plain-sentence failure the caller can show as is."""


def templates():
    return sorted(p.name for p in TEMPLATES.iterdir() if (p / 'template.html').is_file())


def _lum(hexcol):
    v = hexcol.lstrip('#')
    out = []
    for i in (0, 2, 4):
        c = int(v[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def _ratio(a, b):
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _esc(s):
    return html.escape(' '.join(str(s or '').split()), quote=True)


def _one_date(v):
    m = re.fullmatch(r'(\d{4})-(\d{2})', v or '')
    if m and 1 <= int(m.group(2)) <= 12:
        return '%s %s' % (MONTHS[int(m.group(2)) - 1], m.group(1))
    return v or ''


def _project_when(pr):
    """A project's dates, when it has any: one date alone, or a range (a project made from an answer has them)."""
    s, e = pr.get('start') or '', pr.get('end') or ''
    if not s:
        return ''
    return _one_date(s) if not e or e == s else _when(s, e)


def _when(start, end):
    one = _one_date
    s, e = one(start), one(end)
    if not s and not e:
        return ''
    return '%s \u2013 %s' % (s, e or 'Present')


def resolve_tokens(profile, template, options):
    """Merge tokens: template defaults, then profile preferences.render (if present), then the options dict."""
    d = TEMPLATES / template
    if not (d / 'template.html').is_file():
        raise RenderError('There is no resume template called "%s". Choose one of: %s.' % (template, ', '.join(templates())))
    tokens = json.loads((d / 'tokens.json').read_text('utf-8'))
    tokens['page'] = page_for(profile, tokens['page'])   # a setting or an option below still wins
    prefs = (profile.get('preferences') or {}).get('render')
    for src in (prefs if isinstance(prefs, dict) else {}, options or {}):
        for k, v in src.items():
            if k in ('accent',):
                tokens['colors'][k] = v
            elif k in ('font_display', 'font_body', 'font_size_pt', 'spacing', 'page', 'section_order'):
                tokens[k] = v
    if tokens['page'] not in PAGES:
        raise RenderError('Page size must be A4 or Letter.')
    if tokens['spacing'] not in SPACING:
        raise RenderError('Spacing must be compact, normal or roomy.')
    order = tokens['section_order']
    if not isinstance(order, list) or any(s not in SECTIONS for s in order):
        raise RenderError('Section order may only list: %s.' % ', '.join(SECTIONS))
    for k in ('font_display', 'font_body'):
        if re.search(r'[{};<>]', str(tokens[k])):
            raise RenderError('A font family may not contain braces, semicolons or angle brackets.')
    accent = tokens['colors']['accent']
    if not re.fullmatch(r'#[0-9a-fA-F]{6}', str(accent)):
        raise RenderError('The accent colour must look like #8a3b12.')
    for bg in ('paper', 'rail'):
        if _ratio(accent, tokens['colors'][bg]) < MIN_CONTRAST:
            raise RenderError('That accent colour is too pale to read on the page (needs 4.5:1 contrast). Pick a darker one.')
    try:
        tokens['font_size_pt'] = float(tokens['font_size_pt'])
    except (TypeError, ValueError):
        raise RenderError('Font size must be a number of points.')
    return tokens


# Section builders. Each returns HTML for one section, or '' when the profile has nothing for it.

def _summary(p, tpl):
    if not (p.get('summary') or '').strip():
        return ''
    body = '<p data-source="summary">%s</p>' % _esc(p['summary'])
    if tpl == 'ledger':
        return '<section data-section="summary"><h2>Summary</h2><div class="entry"><div></div><div>%s</div></div></section>' % body
    return '<section data-section="summary"><h2>Summary</h2>%s</section>' % body


def _bullets(role):
    items = ''.join('<li data-item="%s">%s</li>' % (_esc(b.get('id')), _esc(b.get('text'))) for b in role.get('bullets') or [])
    return '<ul>%s</ul>' % items if items else ''


def _experience(p, tpl):
    roles = p.get('roles') or []
    if not roles:
        return ''
    out = []
    for r in roles:
        when = _when(r.get('start'), r.get('end'))
        org = ', '.join(x for x in (r.get('company'), r.get('location')) if x)
        head = '<h3>%s</h3><p class="org">%s</p>%s' % (_esc(r.get('title')), _esc(org), _bullets(r))
        if r.get('compact'):   # one line: title, company (the dates sit in their own column)
            head = '<h3>%s</h3>%s' % (_esc(', '.join(x for x in (r.get('title'), r.get('company')) if x)), _bullets(r))
        if tpl == 'ledger':
            out.append('<div class="entry" data-item="%s"><p class="when">%s</p><div>%s</div></div>' % (_esc(r.get('id')), _esc(when), head))
        else:
            out.append('<article class="role" data-item="%s"><p class="when">%s</p>%s</article>' % (_esc(r.get('id')), _esc(when), head))
    return '<section data-section="experience"><h2>Experience</h2>%s</section>' % ''.join(out)


def _contact(p, tpl):
    c = p.get('contact') or {}
    lines = [('location', c.get('location')), ('email', c.get('email')), ('phone', c.get('phone'))]
    lines += [('links[%d]' % i, v) for i, v in enumerate(c.get('links') or [])]
    ps = ''.join('<p data-source="contact.%s">%s</p>' % (_esc(k), _esc(v)) for k, v in lines if v)
    if not ps:
        return ''
    return '<section data-section="contact"><h2>Contact</h2>%s</section>' % ps


def _skills(p, tpl):
    skills = p.get('skills') or []
    if not skills:
        return ''
    groups = {}
    for s in skills:
        groups.setdefault(s.get('category') or '', []).append(s)
    out = []
    for cat, items in groups.items():
        lis = ''.join('<li data-item="%s">%s</li>' % (_esc(s.get('id')), _esc(s.get('name'))) for s in items)
        if tpl == 'ledger':
            names = ', '.join('<span data-item="%s">%s</span>' % (_esc(s.get('id')), _esc(s.get('name'))) for s in items)
            out.append('<div class="entry"><p class="when">%s</p><div><p>%s</p></div></div>' % (_esc(cat), names))
        else:
            label = '<p class="label">%s</p>' % _esc(cat) if cat else ''
            out.append('<div class="group">%s<ul>%s</ul></div>' % (label, lis))
    return '<section data-section="skills"><h2>Skills</h2>%s</section>' % ''.join(out)


def _education(p, tpl):
    edu = p.get('education') or []
    if not edu:
        return ''
    out = []
    for e in edu:
        when = _when(e.get('start'), e.get('end')).replace('Present', '') if (e.get('start') or e.get('end')) else ''
        if tpl == 'ledger':
            out.append('<div class="entry" data-item="%s"><p class="when">%s</p><div><h3>%s</h3><p class="org">%s</p></div></div>'
                       % (_esc(e.get('id')), _esc(when), _esc(e.get('degree')), _esc(e.get('school'))))
        else:
            out.append('<div class="group" data-item="%s"><p>%s</p><p class="label">%s</p><p class="label">%s</p></div>'
                       % (_esc(e.get('id')), _esc(e.get('degree')), _esc(e.get('school')), _esc(when)))
    return '<section data-section="education"><h2>Education</h2>%s</section>' % ''.join(out)


BUILDERS = {'summary': _summary, 'experience': _experience, 'contact': _contact, 'skills': _skills, 'education': _education,
            'competencies': lambda p, tpl: '', 'projects': lambda p, tpl: ''}


# ---- what is rendered, and what is left out ---------------------------------------------------------------

def _has_text(v):
    return isinstance(v, str) and bool(v.strip())


def _full_bullets(entry, deny=()):
    # a project line Common gaps wrote before answers became evidence (source "you", never confirmed as a bullet)
    # is an answer: it never prints by itself (core/answer_bullets.py)
    return [b for b in entry.get('bullets') or [] if isinstance(b, dict) and _has_text(b.get('text'))
            and not fact_guard.deny_match(b['text'], deny) and not (b.get('source') == 'you' and not b.get('answer'))]


def stripped(profile):
    """Lines that are never placed because they match the person's `deny` list: [{id, text, phrase}]."""
    deny, out = fact_guard.deny_list(profile), []
    if not deny:
        return out

    def see(i, text):
        ph = fact_guard.deny_match(text, deny) if _has_text(text) else ''
        if ph:
            out.append({'id': i or '', 'text': text.strip(), 'phrase': ph})
    see('summary', profile.get('summary'))
    for k in ('headlines', 'competencies'):
        for x in profile.get(k) or []:
            see(x.get('id'), x.get('text'))
    for k in ('roles', 'projects'):
        for e in profile.get(k) or []:
            for b in e.get('bullets') or []:
                see(b.get('id'), b.get('text'))
    for s in profile.get('skills') or []:
        see(s.get('id'), s.get('name'))
    for e in profile.get('education') or []:
        see(e.get('id'), _edu_words(e))
    return out


def _edu_words(e):
    """The words an education entry puts on the page (degree, school, place, status), for the deny check."""
    return ', '.join(str(x) for x in (e.get('degree'), e.get('school'), e.get('location'), e.get('status')) if x)


def omitted_ids(profile):
    """The ids of everything in the profile that render_html will not put on the page."""
    return [x['id'] for x in left_out(profile)] + [x['id'] for x in stripped(profile)]


_LETTER_RX = re.compile(r'\b(canada|usa|u\.s\.a?\.?|united states|america)\b|,\s*(?:AB|BC|MB|NB|NL|NS|NT|NU|ON|PE|QC|SK|YT|'
                        r'AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|'
                        r'ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b', re.I)
_A4_RX = re.compile(r'\b(united kingdom|uk|england|scotland|wales|ireland|france|germany|spain|italy|portugal|netherlands|'
                    r'belgium|switzerland|austria|sweden|norway|denmark|finland|poland|india|australia|new zealand|'
                    r'singapore|japan|china|brazil|south africa|israel|uae|europe)\b', re.I)


def page_for(profile, fallback):
    """Letter when the profile's location is in Canada or the United States, A4 when it names another country,
    and the template's own page size when the location does not say."""
    c = profile.get('contact') or {}
    prefs = ((profile.get('preferences') or {}).get('home_location') or {})
    where = ' '.join(str(x) for x in (c.get('location'), prefs.get('country'), prefs.get('region')) if x)
    if _LETTER_RX.search(where):
        return 'Letter'
    if _A4_RX.search(where):
        return 'A4'
    return fallback


def left_out(profile):
    """Entries that are never rendered because they have no content: a role or a project with no bullets, an
    education entry with neither a school nor a degree. [{id, kind, label}], in profile order."""
    out = []
    deny = fact_guard.deny_list(profile)
    for r in profile.get('roles') or []:
        if not _full_bullets(r, deny) and not r.get('compact'):
            out.append({'id': r.get('id') or '', 'kind': 'role',
                        'label': ' at '.join(x for x in (r.get('title'), r.get('company')) if x) or 'A role with no title'})
    for pr in profile.get('projects') or []:
        if not _full_bullets(pr, deny):
            out.append({'id': pr.get('id') or '', 'kind': 'project', 'label': pr.get('name') or 'A project with no name'})
    for e in profile.get('education') or []:
        if not (_has_text(e.get('school')) or _has_text(e.get('degree'))):
            out.append({'id': e.get('id') or '', 'kind': 'education', 'label': 'An education entry with no school or degree'})
    return out


def renderable(profile):
    """A shallow copy of the profile without the entries left_out() lists, and without empty bullets: a heading
    with nothing under it is never rendered, in any template."""
    out = dict(profile)
    deny = fact_guard.deny_list(profile)
    # a role with no bullets is printed only in its compact one-line form (title, company, dates), never as a full
    # heading with nothing under it
    out['roles'] = [dict(r, bullets=_full_bullets(r, deny)) for r in profile.get('roles') or []
                    if _full_bullets(r, deny) or r.get('compact')]
    out['projects'] = [dict(p, bullets=_full_bullets(p, deny)) for p in profile.get('projects') or [] if _full_bullets(p, deny)]
    if deny:
        if fact_guard.deny_match(out.get('summary') or '', deny):
            out['summary'] = ''
        for k in ('headlines', 'competencies'):
            out[k] = [x for x in profile.get(k) or [] if not fact_guard.deny_match(x.get('text') or '', deny)]
        out['skills'] = [s for s in profile.get('skills') or [] if not fact_guard.deny_match(s.get('name') or '', deny)]
    # education is deny-checked like every other section: a denied entry is never on the page, whoever picked it
    out['education'] = [e for e in profile.get('education') or [] if (_has_text(e.get('school')) or _has_text(e.get('degree')))
                        and not fact_guard.deny_match(_edu_words(e), deny)]
    return out


# ---- classic: one column, in reading order ------------------------------------------------------------------
# The page is built from a list of blocks, and the same list gives the lines an ATS should read, in order
# (source_lines). So the reading-order check compares the PDF with exactly what was laid out.

def _bar(parts):
    return ' | '.join(p for p in parts if p)


def _flagship_first(bullets):
    return [b for b in bullets if b.get('flagship')] + [b for b in bullets if not b.get('flagship')]


def contact_parts(profile):
    c = profile.get('contact') or {}
    parts = [('email', c.get('email')), ('phone', c.get('phone')), ('location', c.get('location'))]
    parts += [('links[%d]' % i, v) for i, v in enumerate(c.get('links') or [])]
    return [(k, str(v).strip()) for k, v in parts if _has_text(v)]


def classic_blocks(profile, order=None):
    """The classic resume as blocks, in the order they are laid out. Each block is a dict with `kind` and `text`
    (the plain text of one line), plus ids. Kinds: name, headline, contact, heading, para, line, org, title, bullet."""
    p = renderable(profile)
    blocks = []
    name = ((p.get('contact') or {}).get('name') or '').strip()
    if name:
        blocks.append({'kind': 'name', 'text': name})
    # A company remains an employer even when its role has no printable bullets.
    employers = [{'company': r.get('company')} for r in profile.get('roles') or []]
    head, head_id = profile_mod.headline(dict(p, roles=p['roles'] + employers))
    if head:
        blocks.append({'kind': 'headline', 'text': head, 'id': head_id})
    cp = contact_parts(p)
    if cp:
        blocks.append({'kind': 'contact', 'text': _bar(v for _k, v in cp), 'parts': cp})

    def section(key):
        out = []
        if key == 'summary' and _has_text(p.get('summary')):
            out = [{'kind': 'heading', 'text': 'Summary'}, {'kind': 'para', 'text': p['summary'].strip(), 'source': 'summary'}]
        elif key == 'competencies':
            items = [c for c in p.get('competencies') or [] if isinstance(c, dict) and _has_text(c.get('text'))]
            if items:
                out = [{'kind': 'heading', 'text': 'Core Competencies'},
                       {'kind': 'line', 'text': _bar(c['text'].strip() for c in items), 'items': [(c.get('id') or '', c['text'].strip()) for c in items]}]
        elif key == 'experience' and p['roles']:
            out = [{'kind': 'heading', 'text': 'Experience'}]
            for r in p['roles']:
                when = _when(r.get('start'), r.get('end')) or (r.get('url') or '').strip()
                if r.get('compact'):
                    # the compact form: one line, title, company and dates; any bullets the role kept follow it
                    line = ', '.join(x.strip() for x in (r.get('title') or '', r.get('company') or '') if x.strip())
                    out.append({'kind': 'org', 'text': _bar([line, when]), 'id': r.get('id') or '', 'entry': True,
                                'compact': True})
                    out += [{'kind': 'bullet', 'text': b['text'].strip(), 'id': b.get('id') or ''}
                            for b in _flagship_first(r['bullets'])]
                    continue
                org = ', '.join(x.strip() for x in (r.get('company') or '', r.get('location') or '') if x.strip())
                out.append({'kind': 'org', 'text': _bar([org, when]), 'id': r.get('id') or '', 'entry': True})
                title = (r.get('title') or '').strip()
                prev = [t.strip() for t in r.get('previous_titles') or [] if _has_text(t)]
                if title or prev:
                    out.append({'kind': 'title', 'text': (title + (' (prev. %s)' % ', '.join(prev) if prev else '')).strip(),
                                'title': title, 'prev': ', '.join(prev)})
                out += [{'kind': 'bullet', 'text': b['text'].strip(), 'id': b.get('id') or ''} for b in _flagship_first(r['bullets'])]
        elif key == 'projects' and p['projects']:
            out = [{'kind': 'heading', 'text': 'Projects'}]
            for pr in p['projects']:
                out.append({'kind': 'org', 'text': _bar([(pr.get('name') or '').strip(), _project_when(pr), (pr.get('url') or '').strip()]), 'id': pr.get('id') or '', 'entry': True})
                out += [{'kind': 'bullet', 'text': b['text'].strip(), 'id': b.get('id') or ''} for b in pr['bullets']]
        elif key == 'skills':
            skills = [s for s in p.get('skills') or [] if _has_text(s.get('name'))]
            if skills:
                groups, other = {}, []
                for s in skills:
                    cat = (s.get('category') or '').strip()
                    (groups.setdefault(cat, []) if cat else other).append(s)
                if not groups:
                    lines = [('', other)]
                else:
                    lines = list(groups.items()) + ([('Other', other)] if other else [])
                out = [{'kind': 'heading', 'text': 'Skills'}]
                for cat, items in lines:
                    names = ', '.join(s['name'].strip() for s in items)
                    out.append({'kind': 'line', 'text': ('%s: %s' % (cat, names)) if cat else names, 'label': cat,
                                'items': [(s.get('id') or '', s['name'].strip()) for s in items]})
        elif key == 'education' and p['education']:
            out = [{'kind': 'heading', 'text': 'Education'}]
            for e in p['education']:
                when = _when(e.get('start'), e.get('end')).replace(' \u2013 Present', '') if (e.get('start') or e.get('end')) else ''
                school = ', '.join(x.strip() for x in (e.get('school') or '', e.get('location') or '') if x.strip())
                out.append({'kind': 'org', 'text': _bar([school, when]), 'id': e.get('id') or '', 'entry': True})
                prog = (e.get('degree') or '').strip()
                status = (e.get('status') or '').strip()
                prog = (prog + (' (%s)' % status if status else '')).strip()
                if prog:
                    out.append({'kind': 'title', 'text': prog, 'title': prog, 'prev': '', 'plain': True})
        return out
    for key in order or ('summary', 'competencies', 'experience', 'projects', 'skills', 'education'):
        if key != 'contact':
            blocks.extend(dict(b, section=key) for b in section(key))
    return blocks


def source_lines(profile, order=None):
    """The text an ATS should read from a classic resume, one entry per laid-out line, in order."""
    return [b['text'] for b in classic_blocks(profile, order) if b['text']]


def _classic_html(blocks):
    """(headline html, main html) for the classic template. Text order in the document is the block order."""
    head, main, i, n = '', [], 0, len(blocks)
    open_section = False
    while i < n:
        b = blocks[i]
        k = b['kind']
        if k == 'name':
            pass
        elif k == 'headline':
            head += '<p class="headline" data-item="%s">%s</p>' % (_esc(b.get('id')), _esc(b['text']))
        elif k == 'contact':
            head += '<p class="contact">%s</p>' % ' | '.join('<span data-source="contact.%s">%s</span>' % (_esc(key), _esc(v)) for key, v in b['parts'])
        elif k == 'heading':
            if open_section:
                main.append('</section>')
            main.append('<section data-section="%s"><h2>%s</h2>' % (_esc(b['text'].lower().replace(' ', '-')), _esc(b['text'])))
            open_section = True
        elif k == 'para':
            main.append('<p data-source="%s">%s</p>' % (_esc(b.get('source')), _esc(b['text'])))
        elif k == 'line':
            inner = ', '.join('<span data-item="%s">%s</span>' % (_esc(i_), _esc(t)) for i_, t in b['items'])
            if 'label' in b:
                inner = ('<b>%s:</b> ' % _esc(b['label']) if b['label'] else '') + inner
            else:
                inner = ' | '.join('<span data-item="%s">%s</span>' % (_esc(i_), _esc(t)) for i_, t in b['items'])
            main.append('<p class="line">%s</p>' % inner)
        elif k == 'org':
            # one entry: its heading lines stay with the start of the first bullet; the other bullets follow
            j = i + 1
            heads = ['<p class="org">%s</p>' % _esc(b['text'])] if b['text'] else []
            if j < n and blocks[j]['kind'] == 'title':
                t = blocks[j]
                tag = 'p class="deg"' if t.get('plain') else 'h3'
                heads.append('<%s>%s%s</%s>' % (tag, _esc(t['title']), (' <span class="prev">(prev. %s)</span>' % _esc(t['prev'])) if t['prev'] else '', tag.split(' ')[0]))
                j += 1
            bullets = []
            while j < n and blocks[j]['kind'] == 'bullet':
                bullets.append('<li data-item="%s">%s</li>' % (_esc(blocks[j].get('id')), _esc(blocks[j]['text'])))
                j += 1
            first = '<ul>%s</ul>' % bullets[0] if bullets else ''
            rest = '<ul class="rest">%s</ul>' % ''.join(bullets[1:]) if len(bullets) > 1 else ''
            main.append('<article class="entry%s" data-item="%s"><div class="keep">%s%s</div>%s</article>'
                        % (' compact' if b.get('compact') else '', _esc(b.get('id')), ''.join(heads), first, rest))
            i = j
            continue
        i += 1
    if open_section:
        main.append('</section>')
    return head, ''.join(main)


def render_html(profile, template=DEFAULT_TEMPLATE, options=None):
    """Return the resume as one HTML document (no external resources: its fonts are embedded, see core/fonts.py).
    An entry with no content is never rendered (see left_out)."""
    if not isinstance(profile, dict):
        raise RenderError('The profile is not a JSON object.')
    if options and 'style' in options:
        from . import resume_style
        return resume_style.render(profile, options['style'], options.get('rgb', ''), options.get('fit'))
    tokens = resolve_tokens(profile, template, options)
    profile = renderable(profile)
    size, width, height = PAGES[tokens['page']]
    col = tokens['colors']
    css_vars = ';'.join('%s:%s' % (k, v) for k, v in (
        ('--paper', col['paper']), ('--rail', col['rail']), ('--ink', col['ink']), ('--muted', col['muted']),
        ('--accent', col['accent']), ('--font-display', tokens['font_display']), ('--font-body', tokens['font_body']),
        ('--size', '%gpt' % tokens['font_size_pt']), ('--k', SPACING[tokens['spacing']]), ('--rail-w', '66mm')))
    rail_set = set(tokens.get('rail_sections') or [])
    order = tokens['section_order']
    built = {s: BUILDERS[s](profile, template) for s in order}
    main = ''.join(built[s] for s in order if s not in rail_set)
    rail = ''.join(built[s] for s in order if s in rail_set)
    name = (profile.get('contact') or {}).get('name') or ''
    headline = ''
    if template == 'classic':
        headline, main = _classic_html(classic_blocks(profile, order))
        rail = ''
    elif template == 'ledger':
        c = profile.get('contact') or {}
        lines = [('location', c.get('location')), ('email', c.get('email')), ('phone', c.get('phone'))]
        lines += [('links[%d]' % i, v) for i, v in enumerate(c.get('links') or [])]
        headline = '<div class="contact">%s</div>' % ''.join(
            '<p data-source="contact.%s">%s</p>' % (_esc(k), _esc(v)) for k, v in lines if v)
    else:
        # the line under the name is a positioning line the person wrote, never an employer (profile.headline)
        head, head_id = profile_mod.headline(profile)
        if head:
            headline = '<p class="headline" data-item="%s">%s</p>' % (_esc(head_id), _esc(head))
    tpl = string.Template((TEMPLATES / template / 'template.html').read_text('utf-8'))
    return fonts.embed(tpl.substitute(title=_esc(name or 'Resume'), css_vars=css_vars, page_size=size, page_width=width,
                                      page_height=height, name=_esc(name), headline=headline, main=main, rail=rail))


def find_browser():
    """Return the path of a Chrome or Edge executable, or None. CHROME_BIN wins."""
    env = os.environ.get('CHROME_BIN')
    if env:
        return env if Path(env).is_file() else None
    for n in ('google-chrome', 'chromium', 'chromium-browser', 'chrome', 'msedge', 'microsoft-edge'):
        w = shutil.which(n)
        if w:
            return w
    bases = [os.environ.get(k) for k in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA')]
    cands = [os.path.join(b, *rest) for b in bases if b for rest in (
        ('Google', 'Chrome', 'Application', 'chrome.exe'), ('Microsoft', 'Edge', 'Application', 'msedge.exe'))]
    cands += ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
              '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge']
    return next((c for c in cands if os.path.isfile(c)), None)


def _sandbox_flags():
    """['--no-sandbox'] only when SHORTLIST_BROWSER_NO_SANDBOX=1 is set (JOBKIT_BROWSER_NO_SANDBOX=1 still works); unset,
    the browser keeps its sandbox, whoever runs it. The Docker image sets it, inside the container only (Dockerfile)."""
    return ['--no-sandbox'] if appinfo.env('BROWSER_NO_SANDBOX') == '1' else []


# The browser prints only Shortlist's own HTML, made here from the profile, and fetches nothing while it does: the
# document carries a policy that refuses every network load (fonts and the picture are embedded as data: URLs); every
# http(s) request, loopback included, goes to a proxy whose name can never resolve (.invalid), so it fails, a
# navigation too; no host name resolves; and the browser's own background traffic is off. A fresh temporary browser
# profile is made for each render and deleted after it (_shoot).
OFFLINE_CSP = ("default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; base-uri 'none'; "
               "form-action 'none'")
OFFLINE_FLAGS = ['--proxy-server=http://proxy.invalid:9', '--proxy-bypass-list=<-loopback>',
                 '--host-resolver-rules=MAP * ~NOTFOUND', '--disable-background-networking', '--disable-component-update',
                 '--disable-sync', '--disable-default-apps', '--no-first-run']
# Seconds one browser render may take before the export gives up.
RENDER_TIMEOUT = 90
_HEAD_RX = re.compile(r'<head(?:\s[^>]*)?>', re.I)


def offline(doc):
    """The document with the no-network policy as the first thing in its head."""
    meta = '<meta http-equiv="Content-Security-Policy" content="%s">' % OFFLINE_CSP
    m = _HEAD_RX.search(doc)
    return doc[:m.end()] + meta + doc[m.end():] if m else meta + doc


NO_SANDBOX_HINT = ('If the browser cannot use its sandbox here (a container, a locked-down system or an unprivileged '
                   'user namespace), set SHORTLIST_BROWSER_NO_SANDBOX=1 in the shell that starts the app and start it again.')


def _failed_text(e):
    """The export error for a browser run that failed. A sandbox failure names SHORTLIST_BROWSER_NO_SANDBOX=1 first
    (FIX-AUDIT2 #9); any other failure still names it, since a sandbox that cannot start often says nothing useful."""
    err = getattr(e, 'stderr', None) or b''
    err = err.decode('utf-8', 'replace') if isinstance(err, bytes) else str(err)
    sandboxed = not _sandbox_flags()
    if sandboxed and re.search(r'sandbox|namespace|zygote|setuid', err, re.I):
        return 'The browser could not start its sandbox, so no file was made. ' + NO_SANDBOX_HINT
    text = 'The browser could not make the file. Try again, or set CHROME_BIN to a different browser.'
    return text + (' ' + NO_SANDBOX_HINT if sandboxed else '')


def _shoot(doc, out, args, size):
    browser = find_browser()
    if not browser:
        raise RenderError('No Chrome or Edge was found, so a PDF cannot be made. Install one, or set CHROME_BIN to its path.')
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / 'resume.html'
        src.write_text(offline(doc), 'utf-8')
        cmd = ([browser, '--headless', '--disable-gpu'] + _sandbox_flags() + OFFLINE_FLAGS +
               ['--user-data-dir=' + str(Path(d) / 'profile')] + args + [src.as_uri()])
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=RENDER_TIMEOUT)
        except (subprocess.SubprocessError, OSError) as e:
            raise RenderError(_failed_text(e))
    if not Path(out).is_file() or Path(out).stat().st_size == 0:
        raise RenderError('The browser ran but wrote no file.')


def export_pdf(doc, out_path):
    """Write the HTML document to a PDF at out_path."""
    out_path = str(Path(out_path).resolve())
    _shoot(doc, out_path, ['--no-pdf-header-footer', '--print-to-pdf=' + out_path], None)
    return out_path


_PAGE_RX = re.compile(rb'/Type\s*/Page(?![A-Za-z])')


def page_count(pdf_path):
    """Pages in a PDF this app made, counted from the file itself (its page objects). Standard library only.
    Raises RenderError when the file has no readable page objects."""
    try:
        data = Path(pdf_path).read_bytes()
    except OSError:
        raise RenderError('The PDF could not be read to count its pages.')
    n = len(_PAGE_RX.findall(data))
    if not n:
        raise RenderError('The PDF has no page this app can count.')
    return n


class PageCount(int):
    """Keep the integer page-counter contract while sharing the same print's last baseline."""
    fill = first_gap = None
    estimated = False


def last_fill(pdf, pages, height, first=False):
    """Chrome text matrices use CSS pixels from the top of the printable area."""
    data = Path(pdf).read_bytes()
    objects = dict(re.findall(rb'(\d+) 0 obj(.*?)endobj', data, re.S))
    try:
        tree = next(v for v in objects.values() if b'/Type /Pages' in v)
        while b'/Kids' in tree:
            children = re.search(rb'/Kids\s*\[([^]]+)\]', tree)[1]
            tree = objects[re.findall(rb'(\d+) 0 R', children)[0 if first else -1]]
        stream = objects[re.search(rb'/Contents (\d+) 0 R', tree)[1]]
        raw = re.search(rb'stream\r?\n(.*?)\r?\nendstream', stream, re.S)[1]
        text = zlib.decompress(raw) if b'FlateDecode' in stream else raw
        last = max(map(float, re.findall(rb'1 0 0 -1 [-.\d]+ ([-.\d]+) Tm', text)))
    except (StopIteration, KeyError, TypeError, IndexError, ValueError, zlib.error):
        return None
    if last > height + 1:
        last -= (pages - 1) * height
    return min(1.0, max(0.0, last / height))


def pdf_layout(out, doc, pages):
    count = PageCount(pages)
    height = (297 / 25.4 - 1) * 96 if 'size:A4;' in doc else 960
    count.fill = last_fill(out, count, height)
    if pages > 1:
        first = last_fill(out, count, height, first=True)
        if first is not None:
            count.first_gap = (1 - first) * height * .75
    return count


def measure_pages(doc):
    """How many pages the document really takes: it is printed to a temporary PDF by the same browser call as an
    export, the pages are counted, and the file is removed. Raises RenderError when no browser is available."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / 'measure.pdf'
        export_pdf(doc, out)
        return pdf_layout(out, doc, page_count(out))


def export_png(doc, out_path, width=794, height=1123):
    """Write a screenshot (used for review renders). The page margin of a printed page is imitated with top padding."""
    out_path = str(Path(out_path).resolve())
    doc = doc.replace('</head>', '<style>html{padding-top:13mm}</style></head>', 1)
    _shoot(doc, out_path, ['--hide-scrollbars', '--screenshot=' + out_path, '--window-size=%d,%d' % (width, height)], None)
    return out_path


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description='Render a profile.json to a resume.')
    ap.add_argument('profile')
    ap.add_argument('--template', default=DEFAULT_TEMPLATE)
    ap.add_argument('--page', default=None, choices=sorted(PAGES))
    ap.add_argument('--accent')
    ap.add_argument('--out', required=True, help='.html, .pdf or .png')
    a = ap.parse_args(argv)
    opts = {k: v for k, v in (('page', a.page), ('accent', a.accent)) if v}
    try:
        prof = json.loads(Path(a.profile).read_text('utf-8'))
        doc = render_html(prof, a.template, opts)
        ext = Path(a.out).suffix.lower()
        if ext == '.pdf':
            export_pdf(doc, a.out)
        elif ext == '.png':
            export_png(doc, a.out)
        else:
            Path(a.out).write_text(doc, 'utf-8')
    except (RenderError, OSError, ValueError) as e:
        print(str(e) if isinstance(e, RenderError) else 'Could not render: %s' % e, file=sys.stderr)
        return 1
    print('wrote', a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
