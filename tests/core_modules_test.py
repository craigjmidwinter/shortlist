try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import ats_check, dedupe, jobmodel, profile, ranking, rolefamily, scoring, skips, stackfit, workmode

MODULES = ('scoring', 'ranking', 'rolefamily', 'workmode', 'stackfit', 'jobmodel', 'fact_guard', 'strength_check',
           'ats_check', 'skips', 'dedupe')
FIX = Path(__file__).resolve().parent.parent / 'fixtures' / 'robin-profile.json'


class ImportTest(unittest.TestCase):
    def test_every_ported_module_imports(self):
        for m in MODULES:
            importlib.import_module('core.' + m)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(self.tmp.name)
        self.profile = json.loads(FIX.read_text('utf-8'))


class WorkmodeTest(Base):
    def test_home_area_comes_from_the_profile(self):
        c = {'title': 'Developer', 'location': 'Springfield, XX', 'description': ''}
        self.assertTrue(workmode.classify(c, self.profile)['local'])
        self.assertFalse(workmode.classify(c)['local'], 'no profile: no home area')
        other = json.loads(FIX.read_text('utf-8'))
        other['preferences']['home_location'] = {'city': 'Shelbyville', 'region': '', 'country': '', 'city_pattern': ''}
        self.assertFalse(workmode.classify(c, other)['local'])
        self.assertTrue(workmode.classify(dict(c, location='Shelbyville'), other)['local'])

    def test_modes(self):
        self.assertEqual(workmode.classify({'title': 'Dev', 'description': 'This role is fully remote.'})['mode'], 'remote')
        self.assertEqual(workmode.classify({'title': 'Dev', 'description': 'This is a hybrid role: 3 days in office.'})['mode'], 'hybrid')

    def test_us_only_matters_only_outside_the_us(self):
        c = {'title': 'Dev', 'description': 'Fully remote. Must be based in the United States.'}
        self.assertFalse(workmode.classify(c)['us_only'])
        self.profile['preferences']['home_location']['country'] = 'Canada'
        self.assertTrue(workmode.classify(c, self.profile)['us_only'])
        self.profile['preferences']['home_location']['country'] = 'United States'
        self.assertFalse(workmode.classify(c, self.profile)['us_only'])


class StackRoleTest(Base):
    def test_stackfit_uses_the_profile_languages(self):
        c = {'title': 'Engineer', 'description': 'Required: 5 years of strong Rust. Must have Rust expertise.'}
        self.assertEqual(stackfit.primary_mismatch(c, self.profile), 'rust')
        self.assertIsNone(stackfit.primary_mismatch(c), 'no languages listed: nothing to compare')
        self.assertIsNone(stackfit.primary_mismatch(dict(c, description='Required: strong Python. Must have SQL.'), self.profile))

    def test_role_family_is_a_setting(self):
        c = {'title': 'Registered Nurse', 'description': ''}
        self.assertEqual(rolefamily.family(c, self.profile)[0], 'ambiguous')
        self.profile['preferences']['role_family'] = 'nursing'
        self.assertEqual(rolefamily.family(c, self.profile)[0], 'target')
        self.assertEqual(rolefamily.family({'title': 'Mobile iOS Developer', 'description': ''}, {})[0], 'other')


class DedupeSkipsTest(Base):
    def test_same_company_and_title_is_same(self):
        a = dedupe.from_candidate({'company': 'Example Corp Inc.', 'title': 'Developer (Remote)', 'description': 'x'})
        b = dedupe.from_candidate({'company': 'Example Corp', 'title': 'Developer', 'description': 'y'})
        self.assertEqual(dedupe.match(a, b), 'same')

    def test_posting_ids_come_from_known_board_patterns(self):
        self.assertEqual(dedupe.posting_ids('https://careers.example.com/open?gh_jid=1234567'), {'1234567'})
        self.assertEqual(dedupe.posting_ids('https://careers.example.com/jobs/view/123456789'), set())

    def test_skip_file_lives_in_the_data_folder(self):
        c = {'company': 'Example Corp', 'title': 'Developer'}
        self.assertFalse(skips.is_skipped(c))
        skips.record(c, 'wrong level')
        self.assertTrue((self.root / 'jobs' / '_skipped.json').is_file())
        self.assertTrue(skips.is_skipped(c))
        self.assertEqual(skips.count(), 1)
        self.assertEqual(ranking.worth_attention([dict(c, title='Developer')], n=None, prefs={}), [])


class JobModelTest(Base):
    def test_status_history_and_pipeline(self):
        d = self.root / 'jobs' / 'example-corp-developer'
        d.mkdir(parents=True)
        (d / 'job.md').write_text('---\ncompany: Example Corp\nrole: Developer\ndiscovered: 2026-01-02\nstatus: discovered\n---\n\n## Full posting\ntext\n', 'utf-8')
        jobs = jobmodel.all_jobs()
        self.assertEqual([j.name for j in jobs], ['example-corp-developer'])
        jobmodel.set_status(jobs[0], 'applied', 'sent', when='2026-01-05')
        again = jobmodel.load_job(d)
        self.assertEqual(again.status, 'applied')
        self.assertEqual(again.history[-1][:2], ('2026-01-05', 'applied'))
        self.assertEqual(jobmodel.write_pipeline(), 1)
        self.assertIn('Example Corp', (self.root / 'pipeline.md').read_text('utf-8'))


class ScoringAtsTest(Base):
    def test_first_pass_drops(self):
        why = scoring.reasons_to_drop({'title': 'Junior Civil Engineer', 'company': 'Example Corp'}, set(), 30)
        self.assertIn('not-software', why)
        self.assertIn('too-junior', why)
        self.assertEqual(scoring.reasons_to_drop({'title': 'Backend Developer', 'company': 'Example Corp'}, {'example corp'}, 30), ['already-applied'])

    def test_history_and_pipeline_feed_seen(self):
        (self.root / 'history').mkdir()
        (self.root / 'history' / 'applications.csv').write_text('Example Corp,Developer\n', 'utf-8')
        self.assertEqual(scoring.load_seen(), {'example corp'})

    def test_upload_name_comes_from_the_profile(self):
        self.assertEqual(ats_check.upload_name(self.profile), 'Robin Example Resume.pdf')
        self.assertEqual(ats_check.upload_name(profile.empty_profile()), 'Resume.pdf')

    def test_ats_check_reports_a_missing_pdf(self):
        d = self.root / 'jobs' / 'x'
        d.mkdir(parents=True)
        out = []
        ats_check.check(d, self.profile, say=out.append)
        self.assertTrue(any('no PDF' in x for x in out))


if __name__ == '__main__':
    unittest.main()
