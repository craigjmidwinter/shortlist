"""Page the print document and estimate its geometry when printing is unavailable."""
import re
from collections import deque
from html.parser import HTMLParser

from core import render_resume as rr


class Preview(HTMLParser):
    def __init__(self):
        super().__init__()
        self.css = ''
        self.nodes = []
        self.stack = []
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        if tag == 'style':
            self.in_style = True
        elif tag == 'body':
            self.stack.append(self.nodes)
        elif self.stack:
            if tag == 'br':
                self.stack[-1].append('\n')
                return
            if tag not in ('header', 'img', 'div', 'aside', 'section', 'article', 'h1', 'h2', 'h3',
                           'p', 'ul', 'li', 'span', 'b'):
                raise ValueError('Unexpected preview element.')
            children = []
            safe = {k: v for k, v in attrs if k == 'class' or (tag == 'img' and k in ('src', 'alt'))}
            self.stack[-1].append([tag, safe, children])
            if tag != 'img':
                self.stack.append(children)

    def handle_endtag(self, tag):
        if tag == 'style':
            self.in_style = False
        elif self.stack:
            self.stack.pop()

    def handle_data(self, data):
        if self.in_style:
            self.css += data
        elif self.stack:
            self.stack[-1].append(data)


def describe(doc):
    page = Preview()
    page.feed(doc)
    page.close()
    return {'nodes': page.nodes, 'css': page.css}


def block_minimum(style, role, lines, pitch):
    """With two orphans and widows, only bullets of four lines or more can split."""
    legal = lines if lines <= 3 else 2
    if role:
        return 6 * rr.SPACING[style['spacing']] + (2 + legal) * pitch
    return (1.5 if style['markers'] else 3) + legal * pitch


def estimate(nodes, style, width, height, first_break=None):
    """Fallback for machines without a print browser. Units are points."""
    from core.render_resume import SPACING
    from core.resume_style import PRESETS

    k = SPACING[style['spacing']]
    size = style['size']
    pitch = size * (1.36 if style == PRESETS['Folio'] else 1.33 if style['body'] == 'serif' else 1.30)

    # Approximate screen baselines on the CSS pixel grid.
    pitch = round(pitch / .75) * .75

    def words(children):
        return ''.join(c if isinstance(c, str) else words(c[2]) for c in children)

    def advance(text):
        if style['body'] == 'mono':
            return len(text) * .6 * size
        return sum(.25 if c in " il.,:!|'jtfr" else .8 if c in 'mwMW' else .65 if c.isupper()
                   else .54 for c in text) * size

    rail_end = 0
    pages = 1
    gaps = []

    first = {True: True, False: True}
    last = 0

    def flow(children, y, rail=False):
        nonlocal rail_end, pages, last
        for index, child in enumerate(children):
            if isinstance(child, str):
                continue
            tag, attrs, content = child
            if tag == 'aside':
                rail_end = flow(content, y, True)
            elif tag == 'header':
                photo = any(c[0] == 'img' for c in content if isinstance(c, list))
                y = max(flow(content, y), 54 if photo else 0)
            elif tag == 'h1':
                y += style['nameSize'] * 1.1
            elif tag == 'h2':
                gap = (8 if first[rail] else 10) * k
                first[rail] = False
                y += gap + 7 + (.6 if style['rules'] else 0) + (1.008 if style['caps'] else 1.38) * size
            elif tag in ('p', 'h3', 'li'):
                kind = attrs.get('class')
                if kind in ('headline', 'contact'):
                    y += 2
                if kind == 'line' and index > 1:
                    y += 1.5
                line = pitch * (1.08 if kind == 'headline' else 1)
                remaining = deque(None if word == '\n' else advance(word)
                                  for word in re.findall(r'\S+|\n', words(content)))
                lines = 0
                while remaining:
                    room = 151.2 if rail else width - (165.2 if pages == 1 and y + lines * line < rail_end else 0)
                    if tag == 'li':
                        room -= 12 if style['markers'] else 10 if lines else 0
                    if remaining[0] is None:
                        remaining.popleft()
                        continue
                    lines += 1
                    if remaining[0] > room:
                        remaining[0] -= room
                        continue
                    room -= remaining.popleft()
                    while remaining and remaining[0] is not None and remaining[0] + .25 * size <= room:
                        room -= remaining.popleft() + .25 * size
                if first_break is not None and not rail and tag == 'li':
                    if pages == 2 or (pages == 1 and y + lines * line > height):
                        first_break.setdefault('lines', lines)
                while not rail and y + lines * line > height:
                    fit = max(0, int((height - y) / line))
                    take = min(fit, lines - 2)
                    if take < 2 or (y > 0 and (tag == 'h3' or kind == 'org')):
                        take = 0
                    if take:
                        last = y + take * line
                    gaps.append(height - last + .2 * pitch)
                    lines -= take
                    pages += 1
                    y = last = 0
                y += lines * line
                if not rail:
                    last = y
            else:
                if tag == 'article':
                    if index > 1:
                        y += 6 * k
                    # Keep the employer and title with the start of the first bullet.
                    opening = content[0][2]
                    needed = sum(2 * pitch + 2 if item[0] == 'ul' else pitch for item in opening)
                    if not rail and y + needed > height:
                        if first_break is not None and pages == 1:
                            first_break['role'] = any(item[0] == 'h3' for item in opening)
                        gaps.append(height - last + .2 * pitch)
                        pages += 1
                        y = last = 0
                if tag == 'ul' and attrs:
                    for bullet in content:
                        y = flow([bullet], y + (1.5 if style['markers'] else 3), rail)
                else:
                    y = flow(content, y + (2 if tag == 'ul' else 0), rail)
        return y

    bottom = flow(nodes, 0)
    if pages == 1:
        bottom = max(bottom, rail_end)
    return pages, min(1, max(0, (bottom - .2 * pitch) / height)), gaps


def estimated_count(doc, style):
    width, height, side = dimensions(doc)
    first_break = {}
    pages, fill, gaps = estimate(describe(doc)['nodes'], style, width - 2 * side, height - 72, first_break)
    count = rr.PageCount(pages)
    count.fill = fill
    count.estimated = True
    count.next_role = first_break.get('role', False)
    count.lines = first_break.get('lines', 0)
    count.first_gap = gaps[0] if gaps else None
    return count


def dimensions(doc):
    a4 = 'size:A4;' in doc
    width, height = (210 * 72 / 25.4, 297 * 72 / 25.4) if a4 else (612, 792)
    return width, height, 43.2 if 'margin:0.5in 0.6in' in doc else 39.6


def paged(doc, style, nonce, pages=None):
    """A screen column is one print content box. Each frame exposes one column."""
    width, height, side = dimensions(doc)
    if pages is None:
        pages = rr.measure_pages(doc) if rr.find_browser() else estimated_count(doc, style)
    result = describe(doc)
    fill = getattr(pages, 'fill', None)
    estimated = getattr(pages, 'estimated', False)
    screen = ('@media screen{html{overflow:hidden}body{height:100vh;column-count:1;'
              'column-fill:auto;column-gap:0;transform:translateX(0%)}}')
    html = doc.replace('<style>', '<style nonce="' + nonce + '">', 1).replace('</style>', screen + '</style>', 1)
    result.update(html=html, width=width, height=height, side=side, pages=pages, estimated=estimated,
                  fill=round(100 * fill) if fill is not None else None)
    return result
