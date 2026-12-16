try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import match, picks

ROOT = Path(__file__).resolve().parent.parent
PROFILE = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))
POSTINGS = [json.loads(p.read_text('utf-8')) for p in sorted((ROOT / 'tests' / 'fixtures' / 'postings').glob('*.json'))]


class PicksTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': self.tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_pick_skip_unskip(self):
        self.assertEqual(picks.list_state(), {})
        picks.pick('a')
        picks.skip('b')
        self.assertEqual(picks.list_state(), {'a': 'picked', 'b': 'skipped'})
        picks.unskip('b')
        picks.unskip('a')  # not skipped: stays picked
        self.assertEqual(picks.list_state(), {'a': 'picked'})
        with self.assertRaises(ValueError):
            picks.pick('')

    def test_state_persists_across_reload(self):
        picks.pick('example-corp-backend')
        picks.skip('acme-co-junior')
        self.assertTrue((Path(self.tmp.name) / 'picks.json').exists())
        fresh = importlib.reload(picks)
        self.assertEqual(fresh.list_state(), {'example-corp-backend': 'picked', 'acme-co-junior': 'skipped'})
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], ['picks.json'])

    def test_skip_hides_from_default_list(self):
        ranked = match.rank(PROFILE, POSTINGS)
        picks.skip('sample-labs-engineer')
        self.assertEqual([r.posting_id for r in picks.visible(ranked)], ['example-corp-backend', 'acme-co-junior'])
        self.assertEqual(len(picks.visible(ranked, include_skipped=True)), 3)
        picks.unskip('sample-labs-engineer')
        self.assertEqual(len(picks.visible(ranked)), 3)

    def test_corrupt_file_reads_as_empty(self):
        (Path(self.tmp.name) / 'picks.json').write_text('{nope', 'utf-8')
        self.assertEqual(picks.list_state(), {})


if __name__ == '__main__':
    unittest.main()
