#!/usr/bin/env python3
"""Write the invented onboarding fixtures into tests/fixtures/onboarding/ (standard library only).

Everything here is made up: Robin Example, Example Corp, Sample Labs, Springfield. Output is deterministic.
Usage: python tools/make_fixtures.py [output-dir]
"""
import io
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent.parent / 'tests' / 'fixtures' / 'onboarding'

RESUME = [
    'Robin Example',
    'robin@example.com | +1 555 0100 | Springfield | profile.example.com/in/robin-example',
    '',
    'SUMMARY',
    'Platform engineer with ten years of experience building reliable internal tools.',
    '',
    'EXPERIENCE',
    'Senior Engineer, Example Corp',
    'Jan 2020 - Present',
    '- Built the deploy pipeline used by twelve teams.',
    '- Cut build times by forty percent.',
    '',
    'Engineer, Sample Labs',
    'Jun 2015 - Dec 2019',
    '- Wrote the lab scheduling service.',
    '',
    'EDUCATION',
    'BSc Computer Science, Springfield University, 2011 - 2015',
    '',
    'SKILLS',
    'Python, SQL, Docker, Testing',
]

LINKEDIN_PDF_TEXT = [
    'Contact',
    'robin@example.com',
    'profile.example.com/in/robin-example (LinkedIn)',
    'Top Skills',
    'Python',
    'SQL',
    'Mentoring',
    'Robin Example',
    'Platform Engineer',
    'Springfield',
    'Summary',
    'Platform engineer who builds reliable internal tools.',
    'Experience',
    'Example Corp',
    'Senior Engineer',
    'January 2020 - Present (6 years)',
    'Springfield',
    'Built the deploy pipeline used by twelve teams.',
    'Sample Labs',
    'Engineer',
    'June 2015 - December 2019 (4 years 7 months)',
    'Springfield',
    'Wrote the lab scheduling service.',
    'Education',
    'Springfield University',
    'Bachelor of Science, Computer Science \u00b7 (2011 - 2015)',
]

CSVS = {
    'Profile.csv': 'First Name,Last Name,Headline,Summary,Industry,Geo Location,Websites\n'
                   'Robin,Example,Platform Engineer,Platform engineer who builds reliable internal tools.,'
                   'Software,Springfield,[PERSONAL:https://example.com/robin]\n',
    'Email Addresses.csv': 'Email Address,Confirmed,Primary\nrobin@example.com,Yes,Yes\n',
    'Positions.csv': 'Company Name,Title,Description,Location,Started On,Finished On\n'
                     'Example Corp,Senior Engineer,Built the deploy pipeline used by twelve teams.,Springfield,Jan 2020,\n'
                     'Sample Labs,Engineer,Wrote the lab scheduling service.,Springfield,Jun 2015,Dec 2019\n',
    'Education.csv': 'School Name,Start Date,End Date,Notes,Degree Name,Activities\n'
                     'Springfield University,2011,2015,,BSc Computer Science,\n',
    'Skills.csv': 'Name\nPython\nSQL\nMentoring\n',
}


def _pdf_escape(s):
    return s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


def make_pdf(lines):
    """A hand-written one-page PDF (Helvetica, one Tj per line)."""
    parts = ['BT', '/F1 11 Tf', '14 TL', '56 780 Td']
    for ln in lines:
        parts.append('(%s) Tj T*' % _pdf_escape(ln.encode('latin-1', 'replace').decode('latin-1')))
    parts.append('ET')
    stream = '\n'.join(parts).encode('latin-1')
    objs = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R '
        b'/Resources << /Font << /F1 5 0 R >> >> >>',
        b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
    ]
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
    for off in offsets:
        out += b'%010d 00000 n \n' % off
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
    return bytes(out)


def _zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            zi = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    return buf.getvalue()


def make_docx(lines):
    paras = []
    for ln in lines:
        if ln.startswith('- '):
            paras.append('<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
                         '<w:r><w:t>%s</w:t></w:r></w:p>' % escape(ln[2:]))
        else:
            paras.append('<w:p><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % escape(ln))
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>%s</w:body>'
           '</w:document>' % ''.join(paras))
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    return _zip([('[Content_Types].xml', ct), ('_rels/.rels', rels), ('word/document.xml', doc)])


def main(argv):
    out = Path(argv[1]) if len(argv) > 1 else OUT
    out.mkdir(parents=True, exist_ok=True)
    files = {
        'resume.txt': ('\n'.join(RESUME) + '\n').encode('utf-8'),
        'resume.docx': make_docx(RESUME),
        'resume.pdf': make_pdf(RESUME),
        'linkedin-profile.txt': ('\n'.join(LINKEDIN_PDF_TEXT) + '\n').encode('utf-8'),
        'linkedin-profile.pdf': make_pdf(LINKEDIN_PDF_TEXT),
        'corrupt.pdf': make_pdf(RESUME)[:150],
        'empty.txt': b'',
    }
    for name, text in CSVS.items():
        files[name] = text.encode('utf-8')
    files['linkedin-export.zip'] = _zip([(n, t) for n, t in CSVS.items()])
    for name, data in files.items():
        (out / name).write_bytes(data)
    print('wrote %d fixtures to %s' % (len(files), out))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
