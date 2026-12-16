try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import fact_guard as g
from core import profile

BANK = ('Led Example Project, a Kubernetes-native MLOps platform at Example Corp, growing the team to about 15\n'
        'developers plus an offshore team. Led an engineering organization of ~50. Built with TypeScript, Go and\n'
        'Terraform. Managed 4,000+ nodes. 19 years in technology, 11 in full-time engineering. Springfield College.')
POSTING = 'We run Kafka and Acme Co. Remote, Canada. 2 million ads a day.'


def robin():
    p = profile.empty_profile()
    p['contact']['name'] = 'Robin Example'
    p['summary'] = BANK
    p['preferences']['skip_lists']['companies'] = ['Sample Skip Co']
    return p


class Base(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(self.tmp.name)
        self.job = self.root / 'jobs' / 'acme'
        self.job.mkdir(parents=True)
        (self.job / 'job.md').write_text(POSTING)
        self.profile = robin()

    def resume(self, body, name='resume.md'):
        (self.job / name).write_text('---\ntarget: Acme\n---\n\n# Robin Example\ncontact: robin@example.com\n\n## Experience\n' + body)
        return g.check_job(self.job, self.profile)[name]


class FlagsTest(Base):

    def kinds(self, found):
        return {(k, t.lower()) for k, t, _c in found}

    def test_invented_number_name_and_credential_are_flagged(self):
        found = self.resume('- Cut deploy time by 40% at Fakeco using Rust\n- Certified scrum master with a PhD\n')
        self.assertEqual(self.kinds(found), {('number', '40%'), ('name', 'fakeco'), ('name', 'rust'), ('credential', 'certified'), ('credential', 'phd')})

    def test_sourced_claims_are_quiet_whatever_their_formatting(self):
        found = self.resume('- Led Example Project at Example Corp with about 15 developers on TypeScript, Go and Terraform\n- Ran 4000 nodes; led an organization of 50; 19 years in technology\n- Runs Kafka and Acme Co at 2 million ads a day, remote from Canada\n')
        self.assertEqual(found, [])

    def test_a_number_only_the_posting_states_backs_a_claim_about_that_posting(self):
        self.assertEqual(self.resume('- Familiar with the 2 million ads a day Kafka pipeline\n'), [])

    def test_fit_answers_back_claims(self):
        (self.root / 'fit-answers.json').write_text(json.dumps({'answers': [{'rounds': [{'answer': 'Ran Terraform across 4 accounts at Example Corp, 2021-2023'}]}]}))
        self.assertEqual(self.resume('- Terraform across 4 accounts at Example Corp from 2021\n'), [])

    def test_preferences_do_not_back_claims(self):
        found = self.resume('- Worked closely with the vendor Sample Skip Co on migrations\n')
        self.assertIn(('name', 'sample'), self.kinds(found))

    def test_a_missing_profile_does_not_raise(self):
        (self.job / 'resume.md').write_text('# Robin\n- Cut cost by 40%\n')
        found = g.check_job(self.job)['resume.md']
        self.assertEqual([k for k, _t, _c in found], ['number'])

    def test_citation_markers_headings_contact_and_gaps_are_not_claims(self):
        found = self.resume('- Led Example Project (answer:team-standards) (bank:exampleproject-v1) (id:role-1)\n\n## Gaps\n- No evidence of Snowflake or 12 years of Azure\n')
        self.assertEqual(found, [])

    def test_cover_letter_notes_are_internal(self):
        (self.job / 'cover-letter.md').write_text('---\nx: y\n---\nI led Example Project.\n\n## Notes\nNo Snowflake, 99 years.\n')
        self.assertEqual(g.check_job(self.job, self.profile)['cover-letter.md'], [])

    def test_sentence_starts_title_case_lists_and_compounds_do_not_cry_wolf(self):
        found = self.resume('- Coordinated a Terraform-based rollout. Mentoring followed.\nDistributed & Event-Driven Backends  •  Reusable Platforms, Terraform & Libraries\n')
        self.assertEqual(found, [])

    def test_a_title_case_line_still_flags_a_name_shaped_token(self):
        found = self.resume('Distributed Systems  •  RocksDB  •  Platform Leadership\n')
        self.assertIn(('name', 'rocksdb'), self.kinds(found))
        self.assertEqual(self.resume('Distributed Systems  •  Snowflake  •  Platform Leadership\n'), [])

    def test_report_counts_and_never_raises(self):
        self.resume('- Saved $3m at Fakeco\n')
        lines = []
        n = g.report(self.job, self.profile, say=lines.append)
        self.assertEqual(n, 2)
        self.assertTrue(any(('FACT GUARD' in x for x in lines)))

    def test_the_admitted_blind_spot(self):
        found = self.resume('- Led Example Project to a Kubernetes-native platform serving Kafka and Acme Co in Canada\n')
        self.assertEqual(found, [], "presence test: documented in fact_guard's docstring")


class DenyListTest(Base):

    def ledger(self, deny):
        (self.root / 'claims.json').write_text(json.dumps({'deny': deny, 'claims': []}))

    def test_a_retired_phrase_is_a_denied_finding(self):
        self.ledger([{'id': 'x', 'pattern': 'no inbound request', 'reason': 'retracted'}])
        found = self.resume('- Pull-only runners, so no inbound request can trigger execution\n')
        self.assertEqual([k for k, _t, _c in found if k == 'denied'], ['denied'])

    def test_near_gates_the_match(self):
        self.ledger([{'id': 'd', 'pattern': '1,437', 'near': 'download', 'reason': 'use 492'}])
        self.assertFalse([f for f in self.resume('- Managed 1,437 nodes\n') if f[0] == 'denied'])
        self.assertTrue([f for f in self.resume('- 1,437 downloads of the app\n') if f[0] == 'denied'])

    def test_verified_claim_backs_its_numbers(self):
        (self.root / 'claims.json').write_text(json.dumps({'deny': [], 'claims': [{'id': 'g', 'fact': 'Example Project has 492 installer downloads.', 'status': 'verified'}]}))
        self.assertFalse([f for f in self.resume('- Example Project has 492 installer downloads\n') if f[0] == 'number'])

    def test_no_ledger_is_quiet(self):
        self.assertFalse([f for f in self.resume('- Managed 4,000+ nodes\n') if f[0] == 'denied'])


if __name__ == '__main__':
    unittest.main()
