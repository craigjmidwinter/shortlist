"""Offline shortlist and resume measurements for the hands-on round."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import match, paths, postings, profile, render_resume, resume_style, tailor
from server import app

TARGET = ['Engineering Manager', 'Director of Engineering', 'Head of Platform', 'VP Engineering', 'Staff Engineer']
OTHER = ['Sales Director', 'Marketing Lead', 'Head of Customer Success', 'Account Executive',
         'Director of Finance', 'Recruiting Lead', 'Product Marketing Manager', 'Cashier', 'Cook', 'Driver']


def shortlist(family='Engineering leadership', floor='senior', infer=False):
    p = profile.empty_profile()
    p['preferences'].update(role_family=family, seniority_floor=floor)
    p['roles'] = [dict(id='r', title='Director of Engineering', company='Example Corp', bullets=[])]
    if infer:
        p['headlines'] = [dict(id='h', text='Engineering leader')]
        p['roles'][:0] = [dict(id=t, title=t, company='Example Corp', bullets=[])
                         for t in ('Software Engineer', 'Engineering Manager')]
    return match.rank(p, [dict(id=t, title=t, location='Remote', description='Manage teams and projects.') for t in TARGET + OTHER])


def fixture():
    return json.loads((ROOT / 'tests/fixtures/robin-full.json').read_text())


def spacing():
    p = fixture()
    p['preferences']['render'] = {'page': 'Letter'}
    p['roles'] = [dict(id='r', title='Engineering Manager', company='Example Corp', bullets=[
        dict(id='b%d' % i, text='Reviewed   platform\n changes for module %d.' % i) for i in range(65)])]
    p.update(skills=[], education=[], projects=[], competencies=[], summary='Reviewed platform changes.', headlines=[])
    job = dict(id='demo', title='Engineering Manager', description='Platform reviews')
    reply = dict(bullets=[dict(text=b['text'], cites=[b['id']]) for b in p['roles'][0]['bullets']])
    d = tailor.build_draft(p, job, reply)
    assert not d.rejected
    d.roles[0]['bullets'].append(dict(text='  ', cites=['b1']))
    doc = tailor.render(d, p, options={'style': resume_style.PLAIN})
    top, side = map(float, re.search(r'@page\{[^}]*margin:([.\d]+)in ([.\d]+)in', doc).groups())
    size = float(re.search(r'--size:([.\d]+)pt', doc)[1])
    line = float(re.search(r'var\(--size\)/([.\d]+)', doc)[1])
    gap, unit = re.search(r'h2\{[^}]*margin:calc\(([.\d]+)(em|pt)', doc).groups()
    gap = float(gap) * (.84 * size if unit == 'em' else 1)
    bullet = float(re.search(r'ul\.rest\{margin-top:([.\d]+)pt', doc)[1])
    empty = len(re.findall(r'<(p|li|section)\b[^>]*>\s*</\1>', doc))
    # One-line fixture. Estimate the first page from CSS line boxes and inter-block space.
    height = (11 - 2 * top) * 72
    header = 21 * 1.1 + 4 + size * line * 2.08
    headings = doc.count('<h2>') * (gap + .84 * size * 1.2 + 7.6)
    used = header + headings + size * 3 * line + 2  # summary, employer, title, list margin
    count = min(doc.count('<li '), int((height - used) / (size * line + bullet)))
    return doc, (top, side, gap, bullet, line, empty, count, (used + count * (size * line + bullet)) / height)


class HandsOn(unittest.TestCase):
    def test_function(self):
        for rows in (shortlist(), shortlist('software engineering', ''), shortlist('', '')):
            self.assertEqual({r.posting_id for r in rows if not r.below_floor}, set(TARGET))
            self.assertTrue(all(r.score <= 0 for r in rows if r.posting_id in OTHER))

    def test_inferred_family(self):
        rows = shortlist('', '', True)
        self.assertEqual({r.posting_id for r in rows if not r.below_floor}, set(TARGET))
        for row in rows:
            if row.posting_id in OTHER:
                self.assertIn('outside your role family', row.reasons)
                self.assertLessEqual(row.score, 0)

    def test_inferred_headline(self):
        p = profile.empty_profile()
        p['headlines'] = [dict(id='h', text='Engineering leader')]
        off = ['AI Sales Director', 'Marketing Lead', 'Talent Lead', 'Finance Director', 'Accounting Manager',
               'Head of Customer Support', 'HR Director', 'People Lead', 'Legal Counsel', 'Senior Director']
        on = ['Software Engineer', 'Engineering Manager', 'Director of Engineering', 'Software Engineer, Finance']
        rows = match.rank(p, [dict(id=t, title=t) for t in off + on])
        self.assertEqual({r.posting_id for r in rows if r.below_floor}, set(off))

    def test_spacing(self):
        doc, (top, side, gap, bullet, line, empty, count, fill) = spacing()
        self.assertTrue(.5 <= top <= .6 and .5 <= side <= .6)
        self.assertEqual((gap, bullet, line), (10, 1.5, 1.30))
        self.assertEqual(empty, 0)
        self.assertEqual(doc.count('Reviewed platform changes for module'), 65)
        self.assertNotIn('data-section="skills"', doc)
        self.assertGreater(fill, .96)
        self.assertEqual(doc.count('<h2>'), 2)
        self.assertGreaterEqual(count, 38)
        self.assertNotIn('break-before:avoid', doc)


if __name__ == '__main__':
    for row in shortlist():
        print(row.posting_id, row.score, row.below_floor, row.reasons)
    print(spacing()[1], render_resume.find_browser())


class LocalData(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = patch.object(paths, 'data_dir', return_value=self.root)
        folder.start()
        self.addCleanup(folder.stop)
        self.h = object.__new__(app.Handler)
        self.h._send = Mock()
        self.h._picks_profile = Mock(return_value=fixture())
        self.h._need_profile_posting = Mock(return_value=(fixture(), {}))

    def test_entities(self):
        bodies = [json.loads(f.read_text())['description'] for f in (ROOT / 'tests/fixtures/postings').glob('*.json')]
        bodies.extend(f.read_text() for f in (ROOT / 'tests/fixtures/rehearsal/postings').glob('*.txt'))
        self.assertTrue(bodies)
        bodies.append('&lt;p&gt;A&amp;nbsp;B&amp;mdash;&amp;#8212;&amp;#x2014;&amp;amp;&lt;/p&gt;')
        for body in bodies:
            shown = postings.display_posting(postings.StoredPosting('', '', '', '', '', description=body)).description
            self.assertNotRegex(shown, r'(?i)&(?:[a-z]+|#[0-9]+|#x[0-9a-f]+);')
        self.assertEqual(shown.replace('\xa0', ' '), 'A B———&')

    def test_posting(self):
        old = '&lt;div class=&quot;content-intro&quot;&gt;&lt;p&gt;Build &amp; test&lt;/p&gt;&lt;/div&gt;'
        nested = old.replace('&', '&amp;').replace('&amp;amp;', '&amp;')
        bodies = [old, nested, '&amp;lt;script&amp;gt;alert(1)&amp;lt;/script&amp;gt;',
                  '&lt;script&gt;alert(1)&lt;/script&gt;', '&lt;img src=x onerror=alert(1)&gt;Safe', '&amp;amp;']
        for body in bodies:
            postings.add_from_text(body, title='Engineer', company='Example Corp')
        raw = postings.store_path().read_bytes()
        for _ in range(2):
            texts = [p.description for p in postings.load_all()]
            self.assertEqual(texts[:2], ['Build & test'] * 2)
            self.assertEqual(texts[2:], ['alert(1)', 'alert(1)', 'Safe', '&'])
            self.assertNotRegex(''.join(texts), '<(?:script|img)')
            self.assertEqual(postings.store_path().read_bytes(), raw)
        js = (ROOT / 'web/triage.js').read_text()
        self.assertIn("text: p.description", js)
        self.assertNotRegex(js, r'innerHTML|outerHTML|insertAdjacentHTML|document\.write')
        helper = (ROOT / 'web/app.js').read_text()
        self.assertIn('n.textContent = attrs[k]', helper)
        self.assertIn('document.createElement(tag)', helper)

    def preview(self, **payload):
        self.h._json_body = Mock(return_value=payload)
        self.h._resume_preview()
        code, data = self.h._send.call_args.args
        self.assertEqual(code, 200, data)
        return data

    def test_columns(self):
        with patch.object(render_resume, 'find_browser', return_value=None):
            for layout in ('single', 'two-column', 'single'):
                data = self.preview(posting='demo', style=json.dumps(dict(resume_style.PLAIN, layout=layout)))
                self.assertIn('Robin Example', str(data['nodes']))
                self.assertEqual('aside' in str(data['nodes']), layout == 'two-column')

    def test_migrate(self):
        paths.drafts_dir().mkdir(mode=0o700)
        for i, name in enumerate(['classic', 'two-rail', 'ledger']):
            path = tailor.draft_path(str(i))
            app._write_json(path, dict(template=name))
            os.utime(path, (100+i, 100+i))
        for _ in range(2):
            self.assertEqual(self.preview()['style'], resume_style.PRESETS['Ledger'])
            backup = self.root / 'resume-choices.backup.json'
            self.assertEqual([v['template'] for k, v in json.loads(backup.read_text()).items() if k != '_global'],
                             ['classic', 'two-rail', 'ledger'])
            for path in (backup, self.root / 'resume-design.json'):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        snapshot = backup.read_bytes()
        tailor.save_draft(tailor.Draft(), '2')
        self.preview(preset='Index', save=True)
        self.assertEqual(backup.read_bytes(), snapshot)
        self.assertEqual(self.preview()['style'], resume_style.PRESETS['Index'])

    def test_default_and_tailor(self):
        for _ in range(2):
            self.assertEqual(self.preview()['style'], resume_style.PLAIN)
            self.assertTrue((self.root / 'resume-design.json').exists())
        self.preview(preset='Margin', save=True)
        self.h._json_body = Mock(return_value={})
        self.h._draft_reply = Mock()
        with patch.object(app.provider_mod, 'load', return_value=object()), \
                patch.object(tailor, 'tailor', return_value=tailor.whole_draft(fixture())), \
                patch.object(tailor, 'measured', return_value=lambda d: 1) as measure:
            self.h._tailor('new')
            self.assertEqual(measure.call_args.kwargs['options']['style'], resume_style.PRESETS['Margin'])
        with patch.object(self.h, '_export_result') as export:
            self.h._resume_export(fixture(), {})
            self.assertEqual(export.call_args.args[-1]['style'], resume_style.PRESETS['Margin'])
        self.assertIn('JK.resumeEditor()', (ROOT / 'web/profile.js').read_text())
        self.assertNotIn('const editor = resumeEditor', (ROOT / 'web/pick.js').read_text())

    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_refresh(self):
        result = subprocess.run(['node', str(ROOT / 'tests/js/preview.test.js')], check=True, timeout=10,
                                text=True, stdout=subprocess.PIPE)
        self.assertEqual(resume_style.loads(result.stdout), resume_style.PLAIN)
