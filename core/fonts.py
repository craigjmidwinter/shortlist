"""The resume and cover-note fonts, carried in the repository and embedded in every printed document.

Page count and last-page fill depend on glyph widths, so no system font may decide layout: each design names one
of the families below, and render_resume / resume_style / render_cover put its faces into the document's own
<style> as data: URIs (the document still loads nothing from outside). Files and licences: templates/fonts/.
"""
import base64
import re
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / 'templates' / 'fonts'

# family name -> folder. All four are SIL Open Font License 1.1 (templates/fonts/<folder>/OFL.txt).
FAMILIES = {'Arimo': 'arimo', 'Gelasio': 'gelasio', 'Inter': 'inter', 'Cousine': 'cousine'}

# The stacks a design may choose. The generic name after the embedded family is only reached for a character the
# embedded files do not hold.
SANS = '"Arimo", sans-serif'          # metrics of Arial / Helvetica
SERIF = '"Gelasio", serif'            # metrics of Georgia
SYSTEM = '"Inter", sans-serif'        # an interface sans, for the "system" choice
MONO = '"Cousine", monospace'         # metrics of Courier New

# Google Fonts' latin and latin-ext ranges, the subsets the files hold.
LATIN = ('U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,'
         'U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD')
LATIN_EXT = ('U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,'
             'U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF')
_EXT_TEXT = re.compile('[Ā-˿ᴀ-ᶿḀ-ỿⱠ-Ɀ꜠-ꟿ]')
_FAMILY = re.compile(r'''["']?\b(%s)\b["']?''' % '|'.join(FAMILIES))

# (subset, weight, style): regular and bold for every family (600 resolves to the bold), an italic regular where
# the document asks for italics, and the latin-ext faces only when the text holds such a letter.
_FACES = (('latin', 400, 'normal'), ('latin', 700, 'normal'), ('latin', 400, 'italic'),
          ('latin-ext', 400, 'normal'), ('latin-ext', 700, 'normal'))


@lru_cache(maxsize=None)
def _data(folder, subset, weight, style):
    raw = (DIR / folder / ('%s-%s-%d-%s.woff2' % (folder, subset, weight, style))).read_bytes()
    return 'data:font/woff2;base64,' + base64.b64encode(raw).decode('ascii')


def _style(doc):
    """The text of the document's first <style>: family names and italics count there, never in the page text."""
    m = re.search(r'<style\b[^>]*>(.*?)</style>', doc, re.S)
    return m.group(1) if m else ''


def families(doc):
    """The embedded families a document's style names, in FAMILIES order."""
    named = set(_FAMILY.findall(_style(doc)))
    return [f for f in FAMILIES if f in named]


def faces(doc):
    """@font-face rules for every embedded family the document names, as one CSS string ('' when none)."""
    ext = bool(_EXT_TEXT.search(doc))
    italic = 'italic' in _style(doc)
    out = []
    for fam in families(doc):
        for subset, weight, style in _FACES:
            if (subset == 'latin-ext' and not ext) or (style == 'italic' and not italic):
                continue
            out.append('@font-face{font-family:"%s";font-style:%s;font-weight:%d;font-display:block;src:url(%s) '
                       'format("woff2");unicode-range:%s}'
                       % (fam, style, weight, _data(FAMILIES[fam], subset, weight, style),
                          LATIN if subset == 'latin' else LATIN_EXT))
    return ''.join(out)


def embed(doc):
    """The document with its fonts at the start of its first <style>, so the preview's nonce covers them too."""
    css = faces(doc)
    return doc.replace('<style>', '<style>' + css, 1) if css else doc


_EMBEDDED = re.compile(r'@font-face\{font-family:"(?:%s)";[^{}]*?src:url\(data:font/woff2;base64,[A-Za-z0-9+/=]+\) '
                       r'format\("woff2"\);[^{}]*\}' % '|'.join(FAMILIES))


def without_faces(doc):
    """The document minus the embedded faces faces() writes, for checks that nothing else is loaded."""
    return _EMBEDDED.sub('', doc)
