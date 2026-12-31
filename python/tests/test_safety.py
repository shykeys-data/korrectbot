"""Run with:  python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import yaml

from bot.db import Database
from bot.safety.flood import FloodTracker
from bot.safety.impersonation import Protected, check_identity, hamming, keyword_hits
from bot.safety.links import LinkChecker, parse_feed
from bot.safety.text import count_emojis, extract_urls, phrase_hit, skeleton, word_hit

sys.path.insert(0, os.path.dirname(__file__))
from brand import apply_test_brand

with open(os.path.join(os.path.dirname(__file__), "..", "config.yaml"), encoding="utf-8") as _fh:
    CFG = apply_test_brand(yaml.safe_load(_fh))


class TextTests(unittest.TestCase):
    def test_skeleton_folds_lookalikes(self):
        for s in ["ACME", "ACRNE", "4cme", "асме", "A.C.M.E"]:
            self.assertEqual(skeleton(s), "acme", s)

    def test_extract_urls_plain_and_obfuscated(self):
        urls = extract_urls("join https://acme.com/register?ref=abc and acme-airdrop[.]xyz/claim or hxxps://bad.top")
        hosts = [u.split("/")[0] for u in urls]
        self.assertIn("acme.com", hosts)
        self.assertIn("acme-airdrop.xyz", hosts)
        self.assertIn("bad.top", hosts)

    def test_no_false_urls_in_normal_chat(self):
        self.assertEqual(extract_urls("I dey come. e.g. the price go up. Abeg no vex"), [])

    def test_phrase_hit(self):
        self.assertTrue(phrase_hit("Pls D.M me for help", ["dm me"]))
        self.assertTrue(phrase_hit("Share your SEED PHRASE", ["seed phrase"]))
        self.assertIsNone(phrase_hit("I like admin team", ["dm me"]))

    def test_word_hit_whole_word_and_regex(self):
        self.assertTrue(word_hit("you are a scam", ["scam"]))
        self.assertIsNone(word_hit("scampi is nice", ["scam"]))
        self.assertTrue(word_hit("scammmer", ["re:scam+er"]))

    def test_emojis(self):
        self.assertEqual(count_emojis("🚀🚀🚀 moon"), 3)


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.lc = LinkChecker(CFG["links_policy"], [], ["evil-drainer.io"], {"phish.example.com"})

    def kind(self, url):
        return self.lc.check(url).kind

    def test_official_allowed(self):
        self.assertEqual(self.kind("https://www.acme.com/register?ref=official"), "allow")
        self.assertEqual(self.kind("support.acme.io/hc"), "allow")
        self.assertEqual(self.kind("t.me/AcmeNews"), "allow")
        self.assertEqual(self.kind("https://t.me/acmeofficial/123"), "allow")

    def test_referral_hijack(self):
        self.assertEqual(self.kind("https://acme.com/register?ref=myown"), "referral")

    def test_blacklist_and_feed(self):
        self.assertEqual(self.kind("https://app.evil-drainer.io/connect"), "blacklist")
        self.assertEqual(self.kind("phish.example.com"), "blacklist")

    def test_lookalike(self):
        self.assertEqual(self.kind("https://acme-airdrop.xyz"), "lookalike")
        self.assertEqual(self.kind("acrne.io/login"), "lookalike")
        self.assertEqual(self.kind("t.me/acme_support_desk"), "lookalike")

    def test_invite_promo_unknown(self):
        self.assertEqual(self.kind("t.me/+AbCdEf"), "invite")
        self.assertEqual(self.kind("https://www.binance.com/en"), "promo")
        self.assertEqual(self.kind("randomblog.com/post"), "unknown")
        self.assertEqual(self.kind("someexchange.io/?ref=123"), "referral")

    def test_parse_feed(self):
        self.assertEqual(parse_feed("# c\nbad.com\nhttp://x.bad.io/path\n", "lines"), {"bad.com", "x.bad.io"})
        self.assertEqual(parse_feed('{"blacklist":["a.com"]}', "json_key:blacklist"), {"a.com"})
        self.assertEqual(parse_feed('["b.com"]', "json_list"), {"b.com"})


class ImpersonationTests(unittest.TestCase):
    def setUp(self):
        self.prot = [Protected(1, [skeleton("kingsley_dev"), skeleton("Kingsley")]),
                     Protected(2, [skeleton("Sam_ACME"), skeleton("Sam")])]
        self.kw = CFG["impersonation"]["keywords"]

    def check(self, uid, first, username=None):
        return check_identity(uid, first, None, username, self.prot, self.kw, 0.85)

    def test_real_admin_not_flagged(self):
        self.assertFalse(self.check(2, "Sam", "Sam_ACME").suspicious)

    def test_clone_flagged(self):
        self.assertTrue(self.check(99, "Kings1ey", "kingsIey_dev").suspicious)
        self.assertTrue(self.check(99, "Sam", "Sam_ACME_help").suspicious)
        self.assertTrue(self.check(99, "ACME Support").suspicious)
        self.assertTrue(self.check(99, "Customer Care").suspicious)

    def test_normal_members_not_flagged(self):
        for name in ["Chinedu", "Badminton King", "Samuel Bello", "Ama Serwaa", "Michael O."]:
            self.assertFalse(self.check(99, name).suspicious, name)

    def test_keyword_word_edges(self):
        self.assertEqual(keyword_hits("badminton", ["admin"]), [])
        self.assertEqual(keyword_hits("AcmeAdmin", ["admin"]), ["admin"])

    def test_hamming(self):
        self.assertEqual(hamming(0b1011, 0b0011), 1)


class FloodTests(unittest.TestCase):
    def test_rate(self):
        f = FloodTracker()
        hits = [f.hit_rate(1, 7, 10, now=100 + i * 0.5) for i in range(9)]
        self.assertFalse(any(hits[:7]))
        self.assertTrue(hits[7])

    def test_repeat_and_cross_user(self):
        f = FloodTracker()
        self.assertFalse(f.hit_repeat(1, "buy now", 3, 120, now=1))
        self.assertFalse(f.hit_repeat(1, "Buy  now", 3, 120, now=2))
        self.assertTrue(f.hit_repeat(1, "buy now", 3, 120, now=3))
        msg = "Claim free 500 USDT airdrop today"
        self.assertEqual(f.hit_cross_user(1, msg, 3, 300, now=1), set())
        self.assertEqual(f.hit_cross_user(2, msg, 3, 300, now=2), set())
        self.assertEqual(f.hit_cross_user(3, msg, 3, 300, now=3), {1, 2, 3})

    def test_raid(self):
        f = FloodTracker()
        results = [f.record_join(25, 60, now=i) for i in range(25)]
        self.assertFalse(any(results[:24]))
        self.assertTrue(results[24])


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = Database(os.path.join(self.tmp, "t.db"))

    def test_probation_and_warnings(self):
        self.db.upsert_user(5, "Ade", "Ade", None)
        self.assertFalse(self.db.in_probation(5, 24, 10))      # pre-existing member
        self.db.mark_joined(5, verified=True)
        self.assertTrue(self.db.in_probation(5, 24, 10))
        self.assertTrue(self.db.in_probation(5, 0, 10))         # 'both': still needs 10 messages
        self.assertFalse(self.db.in_probation(5, 0, 10, "either"))
        self.db.add_warning(5, "spam", 0)
        self.db.add_warning(5, "spam", 0)
        self.assertEqual(len(self.db.active_warnings(5, 30)), 2)
        self.db.remove_last_warning(5)
        self.assertEqual(len(self.db.active_warnings(5, 30)), 1)

    def test_lists_audit_reviews_summary(self):
        self.assertTrue(self.db.list_add("block_domain", "bad.com", 1))
        self.assertFalse(self.db.list_add("block_domain", "bad.com", 1))
        self.assertEqual(self.db.list_values("block_domain"), ["bad.com"])
        self.db.audit("delete", severity="high", target_id=5, reason="phishing")
        self.db.audit("ban", actor_id=7, actor_name="admin", target_id=5)
        rid = self.db.add_review("report", reporter_id=9, target_id=5, excerpt="x")
        self.assertTrue(self.db.resolve_review(rid, 7, "ban"))
        self.assertFalse(self.db.resolve_review(rid, 7, "ban"))
        self.db.count_message(5)
        d = self.db.today()
        s = self.db.summary(d, d)
        self.assertEqual((s["deleted"], s["bans"], s["high"], s["messages"]), (1, 1, 1, 1))
        self.assertIn(b"phishing", self.db.audit_csv(days=1))
        self.assertEqual(len(self.db.daily_series(7)), 7)


if __name__ == "__main__":
    unittest.main()
