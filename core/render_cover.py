"""Render the draft's cover note as HTML and PDF, in the same look as the resume template of the same name.

Every paragraph is a draft cover paragraph and carries its profile ids in data-item (space separated); the
fixed parts (date, salutation, sign-off) and the name and contact lines carry data-source. Nothing is added
and nothing is cut: a note that does not fit one page is reported by fit_problem(), never shortened.
Templates live in templates/cover/<name>/template.html; type, colours and spacing come from the resume tokens.
"""
import datetime, string
from pathlib import Path

from . import fonts, render_resume as rr
from .render_resume import RenderError, _esc

COVERS = rr.ROOT / 'templates' / 'cover'

# One-page line budget, calibrated like tailor.LINES_PER_PAGE against real A4 renders of both templates.
LINES_PER_PAGE = {'two-rail': 52, 'ledger': 52, 'classic': 42}
CHARS_PER_LINE = {'two-rail': 64, 'ledger': 78, 'classic': 88}
FIXED_LINES = 13  # name block, date, recipient, salutation, sign-off and the gaps between them


class TooLong(RenderError):
    """The note does not fit one page."""


def templates():
    return sorted(p.name for p in COVERS.iterdir() if (p / 'template.html').is_file())


def _paragraphs(draft):
    out = [c for c in (getattr(draft, 'cover', None) or []) if (c.get('text') or '').strip()]
    if not out:
        raise RenderError('The draft has no cover note yet. Tailor the posting first, or write a paragraph.')
    return out


def line_count(draft, template=rr.DEFAULT_TEMPLATE):
    width = CHARS_PER_LINE.get(template, 70)
    return FIXED_LINES + sum(-(-len(c['text']) // width) + 1 for c in _paragraphs(draft))


def fit_problem(draft, template=rr.DEFAULT_TEMPLATE):
    """'' when the note should fit one page; otherwise a plain sentence saying by how much it is over."""
    n, cap = line_count(draft, template), LINES_PER_PAGE.get(template, 40)
    if n <= cap:
        return ''
    return ('The cover note is too long for one page: it needs about %d lines and a page holds about %d. '
            'Shorten or delete a paragraph in the draft and export again. Nothing was cut for you.' % (n, cap))


def _contact_lines(profile):
    c = profile.get('contact') or {}
    lines = [('location', c.get('location')), ('email', c.get('email')), ('phone', c.get('phone'))]
    lines += [('links[%d]' % i, v) for i, v in enumerate(c.get('links') or [])]
    return ''.join('<p data-source="contact.%s">%s</p>' % (_esc(k), _esc(v)) for k, v in lines if v)


def _recipient(posting, template):
    posting = posting or {}
    company, title = (posting.get('company') or '').strip(), (posting.get('title') or '').strip()
    if not company and not title:
        return ''
    lines = ''.join(p for p in (
        '<p data-source="posting.company">Hiring team, %s</p>' % _esc(company) if company else '',
        '<p class="org" data-source="posting.title">Re: %s</p>' % _esc(title) if title else '') if p)
    if template == 'ledger':
        return '<div class="entry"><p class="lab">To</p><div>%s</div></div>' % lines
    return '<div class="to">%s</div>' % lines


def render_cover_html(draft, profile, posting=None, template=rr.DEFAULT_TEMPLATE, options=None):
    """Return the cover note as one HTML document (no external resources: its fonts are embedded, see core/fonts.py)."""
    if not isinstance(profile, dict):
        raise RenderError('The profile is not a JSON object.')
    if not (COVERS / template / 'template.html').is_file():
        raise RenderError('There is no cover note template called "%s". Choose one of: %s.' % (template, ', '.join(templates())))
    opts = options or {}
    tokens = rr.resolve_tokens(profile, template, opts)
    size, width, height = rr.PAGES[tokens['page']]
    col = tokens['colors']
    css_vars = ';'.join('%s:%s' % (k, v) for k, v in (
        ('--paper', col['paper']), ('--rail', col['rail']), ('--ink', col['ink']), ('--muted', col['muted']),
        ('--accent', col['accent']), ('--font-display', tokens['font_display']), ('--font-body', tokens['font_body']),
        ('--size', '%gpt' % tokens['font_size_pt']), ('--k', rr.SPACING[tokens['spacing']]), ('--rail-w', '66mm')))
    paras = ''.join('<p data-item="%s">%s</p>' % (_esc(' '.join(str(x) for x in c.get('cites') or [])), _esc(c['text']))
                    for c in _paragraphs(draft))
    name = (profile.get('contact') or {}).get('name') or ''
    headline = ''
    if template in ('two-rail', 'classic'):
        # the same positioning line as the resume: one of the person's own headlines, never an employer
        want = (getattr(draft, 'headline', None) or {}).get('id')
        chosen = dict(profile, headlines=[h for h in profile.get('headlines') or [] if h.get('id') == want]) if want else profile
        head, head_id = rr.profile_mod.headline(chosen)
        if head:
            headline = '<p class="headline" data-item="%s">%s</p>' % (_esc(head_id), _esc(head))
    contact = _contact_lines(profile)
    if template == 'classic':   # one contact line, as on the resume
        headline += '<p class="contact">%s</p>' % ' | '.join(
            '<span data-source="contact.%s">%s</span>' % (_esc(k), _esc(v)) for k, v in rr.contact_parts(profile))
    if template == 'ledger':
        headline = '<div class="contact">%s</div>' % contact
    day = opts.get('date')
    try:
        day = datetime.date.fromisoformat(day) if day else datetime.date.today()
    except (TypeError, ValueError):
        raise RenderError('The date must look like 2026-12-31.')
    tpl = string.Template((COVERS / template / 'template.html').read_text('utf-8'))
    return fonts.embed(tpl.substitute(title=_esc((name + ' Cover Note').strip()), css_vars=css_vars, page_size=size, page_width=width,
                          page_height=height, name=_esc(name), headline=headline, contact=contact,
                          date=_esc('%d %s %d' % (day.day, day.strftime('%B'), day.year)),
                          recipient=_recipient(posting, template), salutation='Dear hiring team,',
                          paragraphs=paras, signoff='Sincerely,'))


def export_pdf(doc, out_path):
    """Write the PDF, count its pages in the file itself, and when the note ran past one remove it and say so."""
    out = rr.export_pdf(doc, out_path)
    try:
        pages = rr.page_count(out)
    except rr.RenderError:
        return out
    if pages > 1:
        Path(out).unlink()
        raise TooLong('The cover note ran to %d pages and must fit one. Shorten or delete a paragraph in the draft and export again. '
                      'Nothing was cut for you.' % pages)
    return out


def export_png(doc, out_path, width=794, height=1123):
    return rr.export_png(doc, out_path, width, height)
