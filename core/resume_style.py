"""Portable resume styles. The only image input is a separate fixed-size RGB raster."""
import base64
import json
import re
import struct
import zlib

from . import fonts, render_resume as rr

SECTIONS = [s for s in rr.SECTIONS if s != 'contact']
# Each choice is a font carried in the repository and embedded in the document (core/fonts.py), so the page count and
# fill are the same on every machine.
FONTS = {'sans': fonts.SANS, 'system': fonts.SYSTEM, 'serif': fonts.SERIF, 'mono': fonts.MONO}
PLAIN = dict(version=1, layout='single', body='sans', display='sans', size=10.2, nameSize=21,
             spacing='normal', ink='#000000', accent='#000000', rules=True, caps=True, markers=True,
             order=SECTIONS, hidden=[], sidebar=['skills', 'education'], image='off')
PRESETS = {
    'Classic': PLAIN,
    'Folio': dict(PLAIN, display='serif', body='serif', size=11, nameSize=26, caps=False,
                  ink='#222832', accent='#78310f', spacing='roomy', rules=False),
    'Index': dict(PLAIN, display='mono', accent='#164b70', size=10, nameSize=23,
                  spacing='compact', ink='#202832', caps=False, markers=False,
                  order=['summary', 'skills', 'competencies', 'experience', 'projects', 'education']),
    'Margin': dict(PLAIN, layout='two-column', display='system', accent='#125550',
                   ink='#1f2430', caps=False, rules=False, spacing='compact',
                   sidebar=['competencies', 'skills', 'education']),
    'Two-rail': dict(PLAIN, layout='two-column', display='serif', body='serif', size=10.5,
                     ink='#1f2430', accent='#8a3b12'),
    'Ledger': dict(PLAIN, layout='two-column', display='system', body='serif', size=10.5,
                   ink='#16283a', accent='#2c4a6b', sidebar=['skills'], nameSize=23),
}
PRESETS['Margin + picture'] = dict(PRESETS['Margin'], image='circle')

# The page fit (core/page_fit.py) may move three things, each within its band around the design's own value and
# only in whole steps: line height (in 0.01), the gaps between sections and roles (in quarter steps: a step of g
# scales them by 1 + g/4) and the body size (in 0.1 pt; never with "Exact size").
FIT_BANDS = {'lh': (0.07, 0.01), 'gap': (1.0, 0.25), 'size': (0.3, 0.1)}


def fit_values(fit):
    """(lh, gap, size) from a fit dict, each checked against its band and step; (0, 0, 0) for None."""
    if fit is None:
        return 0.0, 0.0, 0.0
    if not isinstance(fit, dict) or not set(fit) <= set(FIT_BANDS):
        raise ValueError('Invalid page fit.')
    out = []
    for key in ('lh', 'gap', 'size'):
        v = fit.get(key, 0)
        band, step = FIT_BANDS[key]
        if type(v) not in (int, float) or abs(v) > band + 1e-9 or abs(v / step - round(v / step)) > 1e-6:
            raise ValueError('A page fit step is outside its band.')
        out.append(round(v / step) * step)
    return tuple(round(v, 2) for v in out)


def validate(s):
    if not isinstance(s, dict) or s.keys() != PLAIN.keys() or type(s['version']) is not int or s['version'] != 1:
        raise ValueError('Use a complete version 1 template with no extra fields.')
    for key, choices in [('layout', ('single', 'two-column')), ('body', FONTS), ('display', FONTS),
                         ('spacing', rr.SPACING), ('image', ('off', 'circle', 'square'))]:
        if not isinstance(s[key], str) or s[key] not in choices:
            raise ValueError('Invalid choice for ' + key + '.')
    if any(type(s[k]) is not bool for k in ('rules', 'caps', 'markers')):
        raise ValueError('Element switches must be true or false.')
    n = s['size']
    if (type(n) not in (float, int) or not 9.5 <= n <= 12 or round(n, 1) != n
            or type(s['nameSize']) is not int or not 16 <= s['nameSize'] <= 30):
        raise ValueError('Use 9.5–12 pt body text and a 16–30 pt name.')
    for k in ('ink', 'accent'):
        c = s[k]
        if not isinstance(c, str) or not re.fullmatch('#[0-9a-fA-F]{6}', c) or rr._ratio(c, '#ffffff') < 4.5:
            raise ValueError('Choose a darker ' + k + ' colour for 4.5 to 1 contrast on white.')
    for k in ('order', 'hidden', 'sidebar'):
        a = s[k]
        if (not isinstance(a, list) or len(a) > len(SECTIONS) or any(x not in SECTIONS for x in a)
                or len(set(a)) != len(a)):
            raise ValueError('Use each known section at most once in ' + k + '.')
    if len(s['order']) != len(SECTIONS) or len(s['hidden']) == len(SECTIONS):
        raise ValueError('Include all six sections in order and keep at least one visible.')
    return s


def loads(raw):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError('Duplicate template field.')
        return dict(pairs)

    if not isinstance(raw, str) or len(raw.encode()) > 16384:
        raise ValueError('Choose a JSON template up to 16 KiB.')
    try:
        return validate(json.loads(raw, object_pairs_hook=unique))
    except (json.JSONDecodeError, RecursionError):
        raise ValueError('Invalid template JSON.') from None


def picture(rgb):
    """Encode pixels ourselves. No uploaded container, metadata or URL reaches the renderer."""
    if not isinstance(rgb, str) or len(rgb) != 160 * 160 * 4:
        raise ValueError('Expected a 160 by 160 picture.')
    data = base64.b64decode(rgb, validate=True)

    def chunk(tag, body):
        return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body))

    if len(data) != 160 * 160 * 3:
        raise ValueError('Incomplete picture.')
    scan = b''.join(b'\0' + data[i:i+480] for i in range(0, len(data), 480))
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 160, 160, 8, 2, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(scan)) + chunk(b'IEND', b''))
    return 'data:image/png;base64,' + base64.b64encode(png).decode()


def visible(s):
    return [k for k in s['order'] if k not in s['hidden']]


def warning(s):
    return s['layout'] == 'two-column' or s['image'] != 'off'


def render(profile, style, rgb='', fit=None):
    """Use Classic's section builders and print rules in both columns. `fit` moves line height, gaps and body size
    within their bands (FIT_BANDS); None prints the design exactly."""
    import string
    from . import fact_guard, tailor

    s = validate(style)
    lh, gap, dsize = fit_values(fit)
    order = visible(s)
    sidebar = s['sidebar'] if s['layout'] == 'two-column' else []
    # Build and guard the canonical sequence once, before assigning whole sections.
    # Saved draft claims have already passed the original profile citation check.
    source = rr.classic_blocks(profile)
    deny = fact_guard.deny_list(profile)
    index, vocab = tailor._item_index(profile), tailor._vocab(profile)
    groups = {key: [] for key in [None] + order}
    for i, b in enumerate(source):
        section = b.get('section')
        if section not in groups:
            continue
        line = ' '.join(b['text'].split())
        if line:
            if b['kind'] in ('bullet', 'headline'):
                cites = [b['id']]
            elif b['kind'] == 'line':
                cites = [key for key, _ in b['items']]
            else:
                # Formatted fields (dates, contact, titles) and fixed section labels
                # have no searchable item of their own in the tailoring index.
                index[i] = b
                cites = [i]
            if fact_guard.deny_match(line, deny) or tailor.check_line(line, cites, profile, index, vocab, {}):
                raise rr.RenderError('A resume line failed the profile check. Review the profile and draft.')
        groups[section].append(b)
    blocks = groups[None]
    page = ((profile.get('preferences') or {}).get('render') or {}).get('page')
    size = rr.PAGES[page if page in rr.PAGES else rr.page_for(profile, 'Letter')][0]
    base_leading = 1.36 if s == PRESETS['Folio'] else 1.33 if s['body'] == 'serif' else 1.30
    leading = base_leading + lh
    size_pt = round(s['size'] + dsize, 2) if dsize else s['size']
    k = round(rr.SPACING[s['spacing']] * (1 + gap / 4), 4) if gap else rr.SPACING[s['spacing']]
    if sidebar:
        # Budget whole sections in document order. Leave overflow in the main sequence. The design's own size and
        # leading decide it, so a page-fit step never moves a section between the columns.
        import textwrap
        available = (770 if size == 'A4' else 720) - max(54, s['nameSize'] * 1.1 + 4 +
            sum(s['size'] * base_leading * len(textwrap.wrap(b['text'], 72)) for b in blocks if b['kind'] != 'name'))
        capacity = int(151.2 / (s['size'] * (0.65 if s['body'] == 'mono' else 0.55)))
        fitting = []
        for key in order:
            if key not in sidebar or not groups[key]:
                continue
            height = 24 + sum((s['size'] * base_leading + 2) * len(textwrap.wrap(b['text'], capacity))
                              for b in groups[key])
            if height > available:
                break
            fitting.append(key)
            available -= height
        sidebar = fitting
    head = rr._classic_html(blocks)[0]
    main = rr._classic_html([b for k in order if k not in sidebar for b in groups[k]])[1]
    rail = rr._classic_html([b for k in order if k in sidebar for b in groups[k]])[1]
    if main and rail:
        main = '<aside>' + rail + '</aside>' + main
    else:
        main = main or rail
    name = next((b['text'] for b in blocks if b['kind'] == 'name'), '')
    photo = ''
    if rgb and s['image'] != 'off':
        photo = '<img alt="" class="%s" src="%s">' % (s['image'], picture(rgb))
    variables = ('--font-display:%s;--font-body:%s;--size:%spt;--k:%s;--ink:%s;--accent:%s;--name:%spt'
                 % (FONTS[s['display']], FONTS[s['body']], size_pt, k,
                    s['ink'], s['accent'], s['nameSize']))
    css = """
body{overflow-wrap:anywhere}
header{display:flow-root}
header img{float:right;width:54pt;height:54pt;margin-left:12pt}
.circle{border-radius:50%}
body,h3,p,li,span,b{color:var(--ink)}
h1,h2,li::before{color:var(--accent)}
h1{font-size:var(--name)}
h2{border-color:var(--accent)}
aside{float:right;box-sizing:content-box;width:2.1in;margin-left:3pt;border-left:1pt solid var(--accent);padding-left:10pt}
aside + section{padding-top:calc(8pt * var(--k))}
aside + section h2{margin-top:0}
body>section h2{display:flow-root}
aside section:first-child h2{margin-top:0}
aside{margin-top:calc(8pt * var(--k))}
"""
    if s['layout'] == 'two-column' and s['body'] == 'serif' and s['display'] == 'system':
        css += 'body p,body li,body h3{line-height:%.2f}' % (1.33 + lh)
    if not s['rules']:
        css += 'h2{border:none}'
    if not s['caps']:
        css += 'h2{text-transform:none;letter-spacing:normal;font-size:1.15em}'
    if not s['markers']:
        css += 'ul{padding:0}li{padding-left:10pt;text-indent:-10pt}li::before{content:none}li + li,ul.rest{margin-top:3pt}'
    base = (rr.TEMPLATES / 'classic' / 'template.html').read_text('utf-8')
    base = base.replace('/1.30 var(--font-body)', '/%.2f var(--font-body)' % leading)
    if s == PRESETS['Folio']:
        base = base.replace('0.55in', '0.6in')
    base = base.replace('</style>', css + '</style>').replace('<header>', '<header>$photo')
    return fonts.embed(string.Template(base).substitute(title=rr._esc(name or 'Resume'), css_vars=variables,
                                                        page_size=size, name=rr._esc(name), photo=photo, headline=head,
                                                        main=main))
