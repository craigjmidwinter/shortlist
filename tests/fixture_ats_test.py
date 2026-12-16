try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FixtureAtsTest(unittest.TestCase):
    def test_bullets_exclude_skill_names(self):
        for path in ('tests/fixtures/robin-long.json', 'fixtures/robin-profile.json'):
            profile = json.loads((ROOT / path).read_text(encoding='utf-8'))
            for role in profile['roles']:
                for bullet in role['bullets']:
                    text = bullet['text'].casefold()
                    for skill in profile['skills']:
                        name = skill['name']
                        with self.subTest(profile=path, bullet=bullet['id'], skill=name):
                            self.assertNotIn(name.casefold(), text)
