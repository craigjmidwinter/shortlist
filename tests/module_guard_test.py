"""Every public function of an optional module's code either starts with the guard or is on a named pure list.
A new public function fails this test until someone puts it in one place or the other."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# module code file -> public functions that touch nothing outside their arguments and may run when the module is off
PURE = {
    'core/mailtriage.py': {'state_path', 'escape_snippet', 'parse', 'flag_reason', 'classify', 'match_posting', 'forget_scan'},
    'core/coach.py': {'sessions_dir', 'rounds_text', 'build_prompt', 'clean_diagram', 'parse_reply', 'diagram_layout',
                      'build_concept_prompt', 'parse_concept_reply', 'kb_items', 'build_story_prompt',
                      'parse_story_reply', 'check_story', 'cite_labels', 'screen_question', 'screen_run',
                      'screen_session', 'transcript_text', 'build_followup_prompt', 'parse_followup_reply',
                      'build_feedback_prompt', 'parse_feedback_reply', 'tally_weak'},
}


def first_calls_guard(fn):
    body = [n for n in fn.body if not (isinstance(n, ast.Expr) and isinstance(getattr(n, 'value', None), ast.Constant))]
    if not body:
        return False
    first = body[0]
    return (isinstance(first, ast.Expr) and isinstance(first.value, ast.Call)
            and isinstance(first.value.func, ast.Attribute) and first.value.func.attr == 'require_enabled')


class ModuleGuardTest(unittest.TestCase):
    def test_every_public_function_is_guarded_or_named_pure(self):
        for rel, pure in PURE.items():
            tree = ast.parse((ROOT / rel).read_text('utf-8'))
            public = [n for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith('_')]
            self.assertTrue(public, rel)
            for fn in public:
                if fn.name in pure:
                    continue
                self.assertTrue(first_calls_guard(fn), '%s: %s() is public, not on the pure list, and does not start with require_enabled' % (rel, fn.name))

    def test_pure_functions_touch_no_files_or_network(self):
        banned = ('open(', 'scandir', 'listdir', 'urlopen', 'socket', 'Path(', 'iterdir', 'read_bytes', 'read_text')
        for rel, pure in PURE.items():
            src = (ROOT / rel).read_text('utf-8')
            tree = ast.parse(src)
            for fn in tree.body:
                if isinstance(fn, ast.FunctionDef) and fn.name in pure and fn.name not in ('state_path', 'forget_scan'):
                    seg = ast.get_source_segment(src, fn)
                    for b in banned:
                        self.assertNotIn(b, seg, '%s: pure function %s uses %s' % (rel, fn.name, b))

    def test_listed_files_exist(self):
        for rel in PURE:
            self.assertTrue((ROOT / rel).is_file())


if __name__ == '__main__':
    unittest.main()
