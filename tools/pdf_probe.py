"""Look inside a PDF this app made with the browser: where each run of text sits on its page, the fill colour it
is painted with, the page boxes, and whether each font is embedded. Standard library only.

This is for geometry and colour, which a text extractor cannot report (tests, and the pictures in docs). It is
not the reading-order check: that uses pdftotext or pypdf (core/ats_check.py), as an applicant-tracking system would.

  python3 tools/pdf_probe.py FILE.pdf [max items per page]
"""
import re, sys, zlib
OBJ = re.compile(rb'(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj', re.S)
def objects(data):
    out = {}
    for m in OBJ.finditer(data):
        out[int(m.group(1))] = m.group(3)
    return out
def stream(body):
    m = re.search(rb'stream\r?\n(.*?)\r?\nendstream', body, re.S)
    if not m: return b''
    raw = m.group(1)
    if b'FlateDecode' in body[:m.start()]:
        try: return zlib.decompress(raw)
        except zlib.error: return zlib.decompressobj().decompress(raw)
    return raw
def ref(body, key):
    m = re.search(rb'/' + key + rb'\s+(\d+)\s+0\s+R', body)
    return int(m.group(1)) if m else None
def cmap(body):
    s = stream(body).decode('latin-1'); out = {}
    for blk in re.findall(r'beginbfchar(.*?)endbfchar', s, re.S):
        for a, b in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', blk):
            out[int(a, 16)] = bytes.fromhex(b).decode('utf-16-be', 'replace')
    for blk in re.findall(r'beginbfrange(.*?)endbfrange', s, re.S):
        for a, b, c in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', blk):
            lo, hi, base = int(a, 16), int(b, 16), int(c, 16)
            for i in range(lo, hi + 1): out[i] = chr(base + i - lo)
    return out
def pages(objs):
    cat = next(b for b in objs.values() if re.search(rb'/Type\s*/Catalog', b))
    def walk(n):
        b = objs[n]
        if re.search(rb'/Type\s*/Pages', b):
            kids = re.search(rb'/Kids\s*\[(.*?)\]', b, re.S).group(1)
            for k in re.findall(rb'(\d+)\s+0\s+R', kids): yield from walk(int(k))
        else: yield n
    return list(walk(ref(cat, b'Pages')))
def read(path):
    data = open(path, 'rb').read(); objs = objects(data); out = []
    for pn in pages(objs):
        pb = objs[pn]
        box = [float(x) for x in re.search(rb'/MediaBox\s*\[([^\]]+)\]', pb).group(1).split()]
        res = pb
        r = ref(pb, b'Resources')
        if r: res = objs[r]
        fm = re.search(rb'/Font\s*<<(.*?)>>', res, re.S)
        fonts = {}
        if fm:
            for name, num in re.findall(rb'/(\w+)\s+(\d+)\s+0\s+R', fm.group(1)):
                tu = ref(objs[int(num)], b'ToUnicode')
                fonts[name.decode()] = cmap(objs[tu]) if tu else {}
        cm = re.search(rb'/Contents\s+(\d+)\s+0\s+R', pb)
        content = stream(objs[int(cm.group(1))]).decode('latin-1')
        items, fills = [], set()
        font, x, y, tm = None, 0, 0, (1, 0, 0, 1, 0, 0); stack = []; ctm = (1, 0, 0, 1, 0, 0); cur_fill = '0 g'
        toks = re.findall(r'\[(?:[^\]\\]|\\.)*\]|<[0-9A-Fa-f\s]*>|\((?:[^()\\]|\\.)*\)|/[^\s/\[\]<>()]+|[-+]?[\d.]+|[A-Za-z\'"*]+', content)
        ops = []
        def mul(a, b): return (a[0]*b[0]+a[1]*b[2], a[0]*b[1]+a[1]*b[3], a[2]*b[0]+a[3]*b[2], a[2]*b[1]+a[3]*b[3], a[4]*b[0]+a[5]*b[2]+b[4], a[4]*b[1]+a[5]*b[3]+b[5])
        def dec(tok):
            if tok.startswith('<'):
                h = re.sub(r'\s', '', tok[1:-1]); m = fonts.get(font, {})
                return ''.join(m.get(int(h[i:i+4], 16), '?') for i in range(0, len(h), 4))
            return tok[1:-1]
        for t in toks:
            if re.fullmatch(r'[A-Za-z\'"*]+', t):
                if t == 'q': stack.append(ctm)
                elif t == 'Q': ctm = stack.pop() if stack else ctm
                elif t == 'cm': ctm = mul(tuple(float(v) for v in ops[-6:]), ctm)
                elif t == 'Tf': font = ops[-2][1:]
                elif t == 'Tm': tm = tuple(float(v) for v in ops[-6:])
                elif t in ('Td', 'TD'): tm = mul((1, 0, 0, 1, float(ops[-2]), float(ops[-1])), tm)
                elif t == 'BT': tm = (1, 0, 0, 1, 0, 0)
                elif t in ('rg', 'g', 'k'): cur_fill = ' '.join(ops[-(3 if t == 'rg' else 1 if t == 'g' else 4):]) + ' ' + t
                elif t in ('Tj', 'TJ'):
                    s = ops[-1]
                    txt = ''.join(dec(p) for p in re.findall(r'<[0-9A-Fa-f\s]*>|\((?:[^()\\]|\\.)*\)', s)) if s.startswith('[') else dec(s)
                    full = mul(tm, ctm)
                    items.append((round(full[4], 1), round(full[5], 1), txt)); fills.add(cur_fill)
                ops = []
            else: ops.append(t)
        out.append({'box': box, 'items': items, 'fills': fills})
    fd = [b for b in objs.values() if re.search(rb'/Type\s*/FontDescriptor', b)]
    emb = [bool(re.search(rb'/FontFile[23]?\s', b)) for b in fd]
    names = [re.search(rb'/FontName\s*/([^\s/]+)', b).group(1).decode() for b in fd]
    return out, list(zip(names, emb))
def text_lines(page):
    rows = {}
    for x, y, t in page['items']: rows.setdefault(y, []).append((x, t))
    return [(y, min(x for x, _ in r), ''.join(t for _, t in sorted(r))) for y, r in sorted(rows.items(), key=lambda kv: -kv[0])] if page['box'] else []
if __name__ == '__main__':
    pgs, fonts = read(sys.argv[1])
    print('pages', len(pgs), 'fonts', fonts)
    for i, p in enumerate(pgs):
        print('--- page', i + 1, p['box'], 'fills', p['fills'])
        for it in p['items'][: int(sys.argv[2]) if len(sys.argv) > 2 else 400]: print(it)
