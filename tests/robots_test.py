try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import unittest
from core import robots

TEXT = """User-agent: *
Disallow: /private/
Disallow: /jobs/search
Allow: /jobs/view/
Crawl-delay: 4

User-agent: Shortlist
Disallow: /blocked/
"""
ALL_OFF = "User-agent: *\nDisallow: /\n"


class RobotsTest(unittest.TestCase):
    def test_disallowed_path_is_refused_with_a_reason(self):
        with self.assertRaises(robots.RobotsRefused) as cm:
            robots.require_allowed('Example Board', ALL_OFF, '/jobs')
        self.assertIn('does not allow', str(cm.exception))

    def test_our_own_group_wins_over_the_wildcard(self):
        self.assertFalse(robots.allowed(TEXT, '/blocked/x'))
        self.assertTrue(robots.allowed(TEXT, '/private/x'))   # only the wildcard group disallows this

    def test_allowed_path_passes(self):
        robots.require_allowed('Example Board', TEXT, '/jobs/view/1')

    def test_no_text_means_no(self):
        for t in (None, '', '   \n'):
            self.assertFalse(robots.allowed(t, '/anything'))
            with self.assertRaises(robots.RobotsRefused):
                robots.require_allowed('Example Board', t, '/anything')

    def test_crawl_delay_is_read(self):
        self.assertIsNone(robots.delay(TEXT))                 # our group sets none
        self.assertEqual(robots.delay("User-agent: *\nCrawl-delay: 4\n"), 4.0)
        self.assertIsNone(robots.delay(None))

    def test_module_never_fetches(self):
        with open(robots.__file__, encoding='utf-8') as fh:
            src = fh.read()
        for word in ('urlopen', 'socket', 'requests', 'http.client', '.read()'):
            self.assertNotIn(word, src)

    def test_query_wildcard(self):
        self.assertFalse(robots.allowed("User-agent: *\nDisallow: /*?q=", "/jobs?q=x"))

    def test_longest_query_rule(self):
        text = "User-agent: *\nAllow: /jobs\nDisallow: /jobs?q="
        self.assertFalse(robots.allowed(text, "/jobs?q=x"))
        self.assertTrue(robots.allowed(text, "/jobs"))
        self.assertTrue(robots.allowed(text, "/jobs/x"))

    def test_more_specific_allow(self):
        text = ALL_OFF + "Allow: /p"
        self.assertTrue(robots.allowed(text, "/page"))
        self.assertFalse(robots.allowed(text, "/other"))

    def test_allow_wins_tie(self):
        self.assertTrue(robots.allowed(ALL_OFF + "Allow: /", "/page"))

    def test_path_patterns(self):
        for pattern, blocked, permitted in [
            ("/fish", ["/fish", "/fishheads", "/fish?id=1"], ["/Fish", "/catfish"]),
            ("/fish*", ["/fish", "/fish/heads"], ["/Fish", "/catfish"]),
            ("/fish/", ["/fish/", "/fish/heads"], ["/fish", "/fishheads"]),
            ("/*.php", ["/index.php", "/dir/file.php?a"], ["/index.PHP"]),
            ("/*.php$", ["/index.php", "/a.php/b.php"], ["/index.php?a", "/index.php/"]),
            ("/fish*.php", ["/fish.php", "/fish/head.php?a"], ["/Fish.php", "/fish.html"]),
        ]:
            text = "User-agent: *\nDisallow: " + pattern
            for path in blocked + permitted:
                with self.subTest(pattern=pattern, path=path):
                    self.assertEqual(robots.allowed(text, path), path in permitted)

    def test_empty_disallow(self):
        self.assertTrue(robots.allowed("User-agent: *\nDisallow:", "/jobs"))

    def test_robots_always_allowed(self):
        self.assertTrue(robots.allowed(ALL_OFF, "/robots.txt"))

    def test_versioned_allow_cannot_override_wildcard(self):
        text = ALL_OFF + "\nUser-agent: otherbot/1.0\nAllow: /"
        self.assertFalse(robots.allowed(text, "/jobs"))

    def test_consecutive_agents_share_rules(self):
        text = """User-agent: a
# shared rules

User-agent: Shortlist
User-agent: b
Disallow: /shared
User-agent: c
User-agent: d
Disallow: /others
"""
        self.assertFalse(robots.allowed(text, "/shared"))
        self.assertTrue(robots.allowed(text, "/others"))

    def test_exact_product_token(self):
        for value in ("Shortlist/0.1.0", "shortlist/1.0", "SHORTLIST/2", "Shortlist extra/3", "Short/1.0",
                      "job-search-kit/1.0"):
            with self.subTest(value=value):
                text = f"User-Agent: {value}\nDisallow: /"
                self.assertEqual(robots.allowed(text, "/jobs"), value in ("Short/1.0", "job-search-kit/1.0"))

    def test_other_agents_isolate_both_rule_directions(self):
        for value in ("AB12bot", "Examplebot/2.1", "Sample.XY_Bot", "Example-Sample*", "", "/1.0"):
            with self.subTest(value=value):
                text = f"""User-agent: *
Disallow: /closed
User-agent: {value}
Allow: /closed
Disallow: /open
User-agent: *
Disallow: /last
"""
                self.assertFalse(robots.allowed(text, "/closed"))
                self.assertTrue(robots.allowed(text, "/open"))
                self.assertFalse(robots.allowed(text, "/last"))

    def test_search_policy_uses_wildcard_rules_and_delay(self):
        text = """User-agent: a/2
Disallow: /
Crawl-delay: 20
User-agent: b.c
Disallow: /jobs
Sitemap: /map
User-agent: *
Disallow: /*?q=
Disallow: /viewjob
Crawl-delay: 7
Sitemap: /jobs-map
User-agent: c*
Allow: /viewjob
Disallow: /public
Crawl-delay: 2
User-agent: d/1.0
Disallow: /search
"""
        self.assertFalse(robots.allowed(text, "/jobs?q=x"))
        self.assertFalse(robots.allowed(text, "/viewjob?id=1"))
        for path in ("/jobs", "/public", "/search"):
            self.assertTrue(robots.allowed(text, path))
        self.assertEqual(robots.delay(text), 7)

    def test_three_distinct_product_groups(self):
        text = """User-agent: AB12bot
Disallow: /first
User-agent: bot/1.0
Disallow: /second
User-agent: Shortlist/1.0
Disallow: /third
"""
        for agent, blocked in (("ab12bot", "/first"), ("bot", "/second"), (robots.AGENT, "/third")):
            for path in ("/first", "/second", "/third"):
                with self.subTest(agent=agent, path=path):
                    self.assertEqual(robots.allowed(text, path, agent), path != blocked)

    def test_other_allow_above_wildcard_disallow(self):
        text = "User-agent: AB12bot\nAllow: /\n\n" + ALL_OFF
        for path in ("/", "/jobs", "/jobs?q=x", "/robots.txt/other"):
            self.assertFalse(robots.allowed(text, path))
        self.assertTrue(robots.allowed(text, "/robots.txt"))

    def test_no_substring(self):
        self.assertTrue(robots.allowed("User-agent: short\nDisallow: /", "/jobs"))

    def test_token_case(self):
        self.assertFalse(robots.allowed("User-Agent: SHORTLIST\nDisallow: /", "/jobs"))

    def test_merged_groups(self):
        text = TEXT + "\nUser-agent: Shortlist\nDisallow: /more"
        self.assertFalse(robots.allowed(text, "/blocked/x"))
        self.assertFalse(robots.allowed(text, "/more"))

    def test_wildcard_fallback(self):
        self.assertFalse(robots.allowed(ALL_OFF + "User-agent: short\nAllow: /", "/jobs"))

    def test_shared_group(self):
        text = "User-agent: Shortlist\nUser-agent: other\nDisallow: /jobs"
        self.assertFalse(robots.allowed(text, "/jobs"))
        self.assertFalse(robots.allowed(text, "/jobs", "other"))

    def test_extensions_keep_group(self):
        text = "User-agent: Shortlist\nSitemap: /map\nCrawl-delay: 7\nOther: x\nUser-agent: other\nDisallow: /"
        self.assertFalse(robots.allowed(text, "/jobs"))
        self.assertEqual(robots.delay(text, "other"), 7)

    def test_percent_equivalence(self):
        for a, b in [("/foo/%62ar", "/foo/bar"), ("/%e2%82%ac", "/€"), ("/%2f", "/%2F")]:
            for pattern, path in [(a, b), (b, a)]:
                with self.subTest(pattern=pattern):
                    self.assertFalse(robots.allowed("User-agent: *\nDisallow: " + pattern, path))
        self.assertTrue(robots.allowed("User-agent: *\nDisallow: /%2F", "//"))

    def test_normalized_length(self):
        text = "User-agent: *\nAllow: /%62\nDisallow: /bar"
        self.assertFalse(robots.allowed(text, "/bar"))

    def test_comments_and_spacing(self):
        text = "\ufeff User-agent : * # comment\r\n\r\nbroken\r\n DISALLOW : /jobs # note\r\n"
        self.assertFalse(robots.allowed(text, "/jobs"))

    def test_status_rule(self):
        self.assertEqual(robots.status_rule(404), "allow-all")
        for status in (503, None):
            self.assertEqual(robots.status_rule(status), "disallow-all")

    def test_agent_is_the_user_agent_product_token(self):
        from core import appinfo
        self.assertEqual(robots.AGENT, appinfo.user_agent().split('/')[0])
        self.assertEqual(robots.AGENT, 'Shortlist')

    def test_selected_delay(self):
        self.assertEqual(robots.delay(TEXT + "Crawl-delay: 9"), 9)
        self.assertEqual(robots.delay(TEXT, "other"), 4)


if __name__ == '__main__':
    unittest.main()
