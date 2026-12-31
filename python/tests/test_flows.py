"""End-to-end handler simulations against a fake Telegram API.   python -m unittest discover -s tests -v"""
import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))
import fake_telegram
from brand import apply_test_brand

fake_telegram.install()

from telegram import ChatMember
from telegram.ext import ApplicationHandlerStop

from bot.config import Settings, read_yaml
from bot.dashboard import Dashboard
from bot.db import Database
from bot.handlers import guard, info, joingate, moderation, review
from bot.safety.links import FeedStore
from bot.state import State

GROUP, ADMIN_CHAT, OWNER = -1001, -2002, 1
ROOT = os.path.join(os.path.dirname(__file__), "..")


def user(uid, first, username=None, last=None, lang="en", is_bot=False):
    return NS(id=uid, first_name=first, last_name=last, username=username, language_code=lang, is_bot=is_bot)


class FakeBot:
    def __init__(self):
        self.calls = []
        self._mid = 1000
        self.admins = [user(1, "Kingsley", "kingsley_dev"), user(2, "Sam", "Sam_ACME"),
                       user(999, "Safety Bot", "korrectbot_test", is_bot=True)]

    def _log(self, name, *a, **k):
        self.calls.append((name, a, k))

    def named(self, name):
        return [c for c in self.calls if c[0] == name]

    async def send_message(self, chat_id, text, **k):
        self._log("send_message", chat_id, text, **k)
        self._mid += 1
        return Msg(self, message_id=self._mid, chat_id=chat_id, text=text)

    async def delete_message(self, chat_id, mid):
        self._log("delete_message", chat_id, mid)

    async def restrict_chat_member(self, chat_id, uid, perms, until_date=None):
        self._log("restrict", chat_id, uid, perms.can_send_messages, until_date)

    async def ban_chat_member(self, chat_id, uid, **k):
        self._log("ban", chat_id, uid, **k)

    async def unban_chat_member(self, chat_id, uid, **k):
        self._log("unban", chat_id, uid)

    async def get_chat(self, chat_id):
        from telegram import ChatPermissions
        return NS(permissions=ChatPermissions.all_permissions())

    async def get_chat_administrators(self, chat_id):
        return [NS(user=u) for u in self.admins]

    async def get_user_profile_photos(self, uid, limit=1):
        return NS(total_count=0, photos=[])

    async def send_document(self, chat_id, doc, caption=None):
        self._log("send_document", chat_id, caption)


class Msg:
    def __init__(self, bot, **k):
        self._bot = bot
        defaults = dict(message_id=1, chat_id=GROUP, text=None, caption=None, from_user=None, sender_chat=None,
                        is_automatic_forward=False, entities=[], caption_entities=[], reply_markup=None,
                        forward_origin=None, sticker=None, animation=None, reply_to_message=None, photo=None)
        defaults.update(k)
        for a in ("video", "document", "audio", "voice", "video_note", "contact", "location", "venue", "poll", "story"):
            defaults.setdefault(a, None)
        self.__dict__.update(defaults)
        self.chat = NS(id=self.chat_id, username=None, type="supergroup")
        self.text_html = self.text

    async def delete(self):
        self._bot._log("delete_message", self.chat_id, self.message_id)

    async def reply_text(self, text, **k):
        return await self._bot.send_message(self.chat_id, text, **k)

    reply_html = reply_text


class FakeJobQueue:
    def __init__(self):
        self.once = []

    def run_once(self, cb, when, data=None, name=None):
        self.once.append(NS(callback=cb, when=when, data=data, name=name))

    def jobs(self):
        return []


class Flows(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.settings = Settings(
            token="x", group_chat_id=GROUP, admin_log_chat_id=ADMIN_CHAT, owner_ids={OWNER}, config_admin_ids=set(),
            alert_user_ids={OWNER}, safe_browsing_key="", dashboard_token="t", dashboard_host="127.0.0.1",
            dashboard_port=0, db_path=os.path.join(tmp, "db.sqlite"), config_path=os.path.join(ROOT, "config.yaml"),
            log_level="INFO", cfg=apply_test_brand(read_yaml(os.path.join(ROOT, "config.yaml"))))
        db = Database(self.settings.db_path, self.settings.tz)
        self.state = State(settings=self.settings, db=db, feeds=FeedStore(os.path.join(tmp, "feeds.json")))
        self.state.feeds.domains.add("drainer-claim.top")
        self.state.rebuild_lists()
        self.bot = FakeBot()
        self.jq = FakeJobQueue()
        self.loop = asyncio.new_event_loop()

    def tearDown(self):
        self.loop.close()

    def ctx(self, args=None):
        return NS(bot=self.bot, bot_data={"state": self.state}, job_queue=self.jq, args=args or [], user_data={},
                  application=None)

    def go(self, coro):
        return self.loop.run_until_complete(coro)

    def say(self, u, text, edited=False, **k):
        m = Msg(self.bot, from_user=u, text=text, message_id=self.bot._mid + 1, **k)
        self.bot._mid += 1
        upd = NS(effective_message=m, effective_user=u, effective_chat=m.chat, message=None if edited else m,
                 edited_message=m if edited else None)
        stopped = False
        try:
            self.go(guard.track(upd, self.ctx()))
            self.go(guard.guard(upd, self.ctx()))
        except ApplicationHandlerStop:
            stopped = True
        return m, stopped

    def join(self, u, invite_name=None, creator=None):
        link = NS(name=invite_name, invite_link="https://t.me/+abc", creator=creator) if invite_name else None
        upd = NS(chat_member=NS(chat=NS(id=GROUP), old_chat_member=NS(status=ChatMember.LEFT, user=u),
                                new_chat_member=NS(status=ChatMember.MEMBER, user=u), from_user=u,
                                invite_link=link, via_join_request=False, via_chat_folder_invite_link=False))
        self.go(joingate.on_member_update(upd, self.ctx()))

    def deleted(self, m):
        return any(c[1][1] == m.message_id for c in self.bot.named("delete_message"))

    # ------------------------------------------------------------------ tests
    def test_join_gate_and_invite_attribution(self):
        newbie = user(500, "Chidi", "chidi_trader")
        self.join(newbie, "KOL-Ismail", creator=user(2, "Sam", "Sam_ACME"))
        self.assertTrue(any(c[1][1] == 500 and c[1][2] is False for c in self.bot.named("restrict")))
        cap = self.state.db.get_captcha(500)
        self.assertIsNotNone(cap)
        row = self.state.db.get_user(500)
        self.assertEqual((row["join_source"], row["join_label"], row["invited_by"]), ("invite_link", "KOL-Ismail", 2))

        # wrong button from someone else is ignored, right answer passes
        answers = []

        async def answer(text=None, show_alert=False):
            answers.append(text)
        q = NS(from_user=newbie, data=f"cap|500|{cap['answer']}", answer=answer, message=Msg(self.bot))
        self.go(joingate.on_captcha(NS(callback_query=q), self.ctx()))
        self.assertIsNone(self.state.db.get_captcha(500))
        self.assertEqual(self.state.db.get_user(500)["verified"], 1)
        self.assertTrue(any("Stay safe" in c[1][1] for c in self.bot.named("send_message")))

        # captcha timeout path for a second user
        lazy = user(501, "Bot Account")
        self.join(lazy)
        job = [j for j in self.jq.once if j.data == 501][0]
        self.go(job.callback(NS(job=job, bot=self.bot, bot_data={"state": self.state})))
        self.assertTrue(any(c[1][1] == 501 for c in self.bot.named("ban")))

    def test_new_member_phishing_link_is_banned_and_alerted(self):
        newbie = user(510, "Ade")
        self.join(newbie)
        self.state.db.set_verified(510, True)
        m, stopped = self.say(newbie, "Free 500 USDT 👉 acme-airdrop[.]xyz/claim")
        self.assertTrue(stopped and self.deleted(m))
        self.assertTrue(any(c[1][1] == 510 for c in self.bot.named("ban")))
        alerts = [c for c in self.bot.named("send_message") if c[1][0] == ADMIN_CHAT and "Dangerous link" in c[1][1]]
        self.assertTrue(alerts)
        self.assertTrue(any(c[1][0] == OWNER for c in self.bot.named("send_message")))  # high severity DM

    def test_feed_domain_blocked_for_established_member(self):
        old = user(600, "Bola")
        m, stopped = self.say(old, "connect here https://drainer-claim.top/x")
        self.assertTrue(stopped and self.deleted(m))
        self.assertEqual(len(self.state.db.active_warnings(600, 30)), 1)

    def test_official_and_unknown_links_for_established_member(self):
        old = user(601, "Kemi")
        for text in ("Sign up: https://www.acme.com/register?ref=official", "read randomblog.com/post",
                     "How far, wetin dey happen for market today?"):
            m, stopped = self.say(old, text)
            self.assertFalse(stopped, text)
            self.assertFalse(self.deleted(m), text)
        langs = dict(self.state.db.chat_languages(self.state.db.today(), self.state.db.today()))
        self.assertIn("pcm", langs)

    def test_unknown_link_from_new_member_is_quarantined(self):
        newbie = user(520, "Musa")
        self.join(newbie)
        self.state.db.set_verified(520, True)
        m, stopped = self.say(newbie, "see randomblog.com/post")
        self.assertTrue(stopped and self.deleted(m))
        self.assertEqual(self.state.db.open_reviews("quarantine")[0]["domain"], "randomblog.com")

    def test_referral_hijack_and_hidden_text_link(self):
        old = user(602, "Tunde")
        m, stopped = self.say(old, "Use my code https://acme.com/register?ref=tunde99")
        self.assertTrue(stopped)
        ent = NS(type="text_link", url="https://acrne-support.io/login", offset=0, length=5)
        m2, stopped2 = self.say(old, "click", entities=[ent])
        self.assertTrue(stopped2 and self.deleted(m2))

    def test_edit_in_a_link_is_caught(self):
        old = user(603, "Femi")
        m, stopped = self.say(old, "now visit acme-bonus.site", edited=True)
        self.assertTrue(stopped and self.deleted(m))

    def test_impersonator_join_restricted_and_reviewed(self):
        fake = user(700, "Sam ACME Support", "sam_acme_help")
        self.join(fake)
        self.assertTrue(any(c[1][1] == 700 and c[1][2] is False and c[1][3] is None for c in self.bot.named("restrict")))
        rev = self.state.db.open_reviews("impersonation")
        self.assertEqual(rev[0]["target_id"], 700)
        self.assertIsNone(self.state.db.get_captcha(700))

        # admin taps "Not a threat" → trusted & unmuted
        answers = []

        async def answer(text=None, show_alert=False):
            answers.append(text)

        async def edit(*a, **k):
            pass
        q = NS(from_user=user(1, "Kingsley", "kingsley_dev"), data=f"act|trust|700|{rev[0]['id']}",
               answer=answer, edit_message_text=edit, message=NS(text_html="alert"))
        self.go(review.on_action(NS(callback_query=q), self.ctx()))
        self.assertTrue(self.state.is_trusted(700))
        self.assertEqual(self.state.db.get_review(rev[0]["id"])["status"], "resolved")

    def test_name_change_to_admin_clone_is_caught(self):
        u = user(701, "Grace")
        self.say(u, "hello everyone")
        u.first_name, u.username = "Kings1ey", "kingsley_deV_"
        m, stopped = self.say(u, "dm me for help")
        self.assertTrue(stopped and self.deleted(m))
        self.assertEqual(self.state.db.open_reviews("impersonation")[0]["target_id"], 701)

    def test_scam_phrase_and_normal_pidgin(self):
        u = user(702, "Ifeanyi")
        m, stopped = self.say(u, "Abeg una, I dey enjoy this group o")
        self.assertFalse(stopped)
        m, stopped = self.say(u, "Send your recovery phrase to validate your wallet")
        self.assertTrue(stopped and self.deleted(m))

    def test_flood_mass_mention_and_cross_user_spam(self):
        u = user(703, "Spammy")
        results = [self.say(u, f"msg {i} hi")[1] for i in range(9)]
        self.assertTrue(any(results))
        self.assertTrue(any(c[1][1] == 703 for c in self.bot.named("restrict")))
        ents = [NS(type="mention", offset=0, length=3) for _ in range(6)]
        _, stopped = self.say(user(704, "Tagger"), "@a @b @c @d @e @f", entities=ents)
        self.assertTrue(stopped)
        text = "Claim your free 200 USDT bonus now quickly"
        outs = [self.say(user(800 + i, f"Bot{i}"), text)[1] for i in range(3)]
        self.assertTrue(outs[-1])

    def test_report_and_one_tap_ban(self):
        bad, reporter = user(705, "Scammer"), user(706, "Good member")
        bad_msg = Msg(self.bot, from_user=bad, text="I can help you recover funds", message_id=4242)
        rep = Msg(self.bot, from_user=reporter, text="/report", reply_to_message=bad_msg, message_id=4243)
        upd = NS(effective_message=rep, effective_user=reporter, effective_chat=rep.chat)
        self.go(moderation.cmd_report(upd, self.ctx()))
        rid = self.state.db.open_reviews("report")[0]["id"]

        async def noop(*a, **k):
            pass
        q = NS(from_user=user(2, "Sam", "Sam_ACME"), data=f"act|ban|705|{rid}", answer=noop, edit_message_text=noop,
               message=NS(text_html="report"))
        self.go(review.on_action(NS(callback_query=q), self.ctx()))
        self.assertTrue(any(c[1][1] == 705 for c in self.bot.named("ban")))
        hist = self.state.db.user_history(705)
        self.assertEqual(hist[0]["action"], "ban")
        self.assertEqual(hist[0]["actor_name"], "Sam")

    def test_warning_ladder(self):
        admin = user(1, "Kingsley", "kingsley_dev")
        target = user(707, "Rude")
        for _ in range(2):
            m = Msg(self.bot, from_user=admin, text="/warn", reply_to_message=Msg(self.bot, from_user=target, text="x"))
            upd = NS(effective_message=m, effective_user=admin, effective_chat=m.chat)
            self.go(moderation.cmd_warn(upd, self.ctx(["spam"])))
        mutes = [c for c in self.bot.named("restrict") if c[1][1] == 707]
        self.assertTrue(mutes and mutes[-1][1][3] is not None)  # timed mute after 2nd warning

    def test_verify_command(self):
        asker = user(708, "Curious")
        m = Msg(self.bot, from_user=asker, text="/verify")
        upd = NS(effective_message=m, effective_user=asker, effective_chat=m.chat)
        self.go(info.cmd_verify(upd, self.ctx(["@Sam_ACME"])))
        self.go(info.cmd_verify(upd, self.ctx(["@Sam_ACMEE"])))
        texts = [c[1][1] for c in self.bot.named("send_message")]
        self.assertTrue(any("official admin" in t for t in texts))
        self.assertTrue(any("NOT" in t and "copy of the real admin" in t for t in texts))

    def test_raid_mode_and_reports_render(self):
        self.state.settings.cfg["raid"]["joins_threshold"] = 5
        for i in range(6):
            self.join(user(900 + i, f"Raider{i}"))
        self.assertTrue(self.state.raid_active)
        self.assertTrue(any("Raid detected" in c[1][1] for c in self.bot.named("send_message")))
        text = info.summary_text(self.state, 7)
        self.assertIn("DAU", text)
        dash = Dashboard(self.settings)
        html = dash.overview(7)
        self.assertIn("How members joined", html)
        self.assertIn("raid_mode_on", dash.audit(7))
        self.assertIn("Most active members", dash.members(7))
        self.assertIn("Member profile", dash.member(900, 7))
        self.assertTrue(dash.members_csv(7).startswith(b"\xef\xbb\xbfuser_id"))


if __name__ == "__main__":
    unittest.main()
