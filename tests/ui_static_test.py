"""Static checks of the web UI files: what the page loads, the roles a screen reader relies on, and colours only from the tokens."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import re, unittest
from pathlib import Path

WEB = Path('web')
SCRIPTS = ['lib.js', 'app.js', 'triage.js', 'pick.js', 'sources.js', 'profile.js', 'working.js', 'speech.js', 'coach.js']


def read(name):
    return (WEB / name).read_text('utf-8')


class Page(unittest.TestCase):
    def test_the_page_loads_only_its_own_files_in_order(self):
        html = read('index.html')
        self.assertEqual([x.lstrip('/') for x in re.findall(r'<script src="([^"]+)"', html)], SCRIPTS)
        self.assertNotIn('http://', html)
        self.assertNotIn('https://', html)
        for s in SCRIPTS:
            self.assertTrue((WEB / s).is_file(), s)

    def test_shell_has_the_five_places_counts_search_and_provider_line(self):
        html = read('index.html')
        for need in ('href="#/new"', 'href="#/picks"', 'href="#/sources"', 'href="#/profile"', 'href="#/working"',
                     'id="count-new"', 'id="count-picks"', 'id="search"', 'id="provider-line"', 'id="provider-open"',
                     'class="skip"', '<main id="app"', 'id="live"'):
            self.assertIn(need, html)
        self.assertRegex(html, r'id="live"[^>]*role="status"|role="status"[^>]*id="live"')

    def test_no_script_writes_markup_from_text(self):
        for s in SCRIPTS:
            src = read(s)
            self.assertNotIn('innerHTML', src, s)
            self.assertNotIn('document.write', src, s)
            self.assertNotIn('eval(', src, s)


class States(unittest.TestCase):
    def test_errors_are_alerts_and_progress_is_status(self):
        core = read('app.js')
        self.assertIn("role: 'alert'", core)
        self.assertIn("role: 'status'", core)
        self.assertIn("'aria-busy'", core)
        self.assertIn('Retry', core)

    def test_every_screen_uses_the_one_action_helper(self):
        for s in ('triage.js', 'pick.js', 'sources.js', 'profile.js'):
            self.assertRegex(read(s), r'\baction\(', s)
            self.assertNotIn('fetch(', read(s), s + ' talks to the server only through the shared helpers')
        self.assertIn('L.runAction', read('app.js'))
        self.assertIn('15000', read('lib.js'))

    def test_unplaced_line_picker_starts_empty_and_the_button_waits_for_a_role(self):
        src = read('profile.js')
        part = src[src.index('function unplacedSection'):src.index('// -- re-read a resume')]
        self.assertIn("el('option', { value: '', text: 'Choose a role\u2026' })].concat(p.roles.map(", part)
        self.assertRegex(part, r"button\('Add as a bullet', \{[^}]*disabled: 'disabled'")
        self.assertIn('asBullet.disabled = !sel.value', part)
        self.assertIn('L.placeBullet(p, sel.value, u.text)', part)
        self.assertNotIn('.find(', part)

    def test_a_posting_address_reaches_a_link_only_through_the_http_check(self):
        src = read('triage.js')
        self.assertNotIn('href: row.url', src)
        self.assertNotIn('window.open(r.url', src)
        self.assertEqual(src.count('L.webLink('), 2)
        for s in SCRIPTS:
            self.assertNotRegex(read(s), r"href: (row|r|p|posting)\.url", s)

    def test_the_codex_preset_is_not_called_tools_off(self):
        for name in ('docs/guide.md', 'docs/UX-PASS.md', 'web/app.js'):   # the provider step moved to docs/guide.md
            text = Path(name).read_text('utf-8')
            self.assertNotIn('tools-off', text, name)
            self.assertIn('read-only sandbox', text, name)
        self.assertNotIn('tools-off', Path('README.md').read_text('utf-8'))

    def test_keyboard_map_is_on_the_list_screen(self):
        src = read('triage.js')
        for key in ("'j'", "'k'", "'p'", "'x'", "'o'", "'u'"):
            self.assertIn(key, src)


class Colours(unittest.TestCase):
    def test_colours_come_only_from_the_token_block(self):
        css = read('app.css')
        cut = css.index('}', css.rindex('--accent:')) + 1
        rest = re.sub(r'/\*.*?\*/', '', css[cut:], flags=re.S)
        self.assertEqual(re.findall(r'#[0-9a-fA-F]{3,8}\b', rest), [])
        self.assertEqual(re.findall(r'\b(?:rgba?|hsla?)\(', rest), [])


if __name__ == '__main__':
    unittest.main()
