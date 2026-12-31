"""FR-10 allowlist / blacklist management for domains, words and users."""
from __future__ import annotations

from telegram import Update
from telegram.ext import CommandHandler, ContextTypes

from .. import enforce
from ..safety.text import parse_url
from ..utils import ST, config_admin_only, esc, full_name, mention, resolve_target

KINDS = {
    "allow_domain": "✅ Allowed domains (added by admins)",
    "block_domain": "🚫 Blacklisted domains (added by admins)",
    "word": "🤐 Banned words / regex (added by admins)",
    "trusted_user": "🤝 Trusted members (skip filters)",
    "blacklisted_user": "⛔ Blacklisted members (auto-ban)",
}


def _norm_domain(raw: str, keep_path: bool) -> str | None:
    host, path, _ = parse_url(raw.strip())
    if not host or "." not in host:
        return None
    path = path.strip("/")
    return f"{host}/{path}" if keep_path and path else host


def _actor(update: Update):
    return update.effective_user.id, full_name(update.effective_user)


async def _change(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str, value: str | None, add: bool,
                  label: str) -> None:
    st = ST(context)
    msg = update.effective_message
    if not value:
        await msg.reply_text(f"Usage: /{'' if add else 'un'}{label} <value>")
        return
    uid, uname = _actor(update)
    changed = st.db.list_add(kind, value, uid) if add else st.db.list_remove(kind, value)
    if changed:
        st.db.audit("list_add" if add else "list_remove", actor_id=uid, actor_name=uname,
                    reason=kind, detail=value)
        st.rebuild_lists()
        await msg.reply_html(f"{'➕ Added' if add else '➖ Removed'} <code>{esc(value)}</code> "
                             f"{'to' if add else 'from'} {KINDS[kind].split('(')[0].strip()}.")
    else:
        await msg.reply_html(f"<code>{esc(value)}</code> was {'already' if add else 'not'} in that list.")


@config_admin_only
async def allowdomain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v = _norm_domain(context.args[0], keep_path=True) if context.args else None
    await _change(update, context, "allow_domain", v, True, "allowdomain")


@config_admin_only
async def unallowdomain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v = _norm_domain(context.args[0], keep_path=True) if context.args else None
    await _change(update, context, "allow_domain", v, False, "allowdomain")


@config_admin_only
async def blockdomain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v = _norm_domain(context.args[0], keep_path=False) if context.args else None
    await _change(update, context, "block_domain", v, True, "blockdomain")


@config_admin_only
async def unblockdomain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v = _norm_domain(context.args[0], keep_path=False) if context.args else None
    await _change(update, context, "block_domain", v, False, "blockdomain")


@config_admin_only
async def blockword(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _change(update, context, "word", " ".join(context.args or []).strip().lower() or None, True, "blockword")


@config_admin_only
async def unblockword(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _change(update, context, "word", " ".join(context.args or []).strip().lower() or None, False, "blockword")


async def _user_list(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str, add: bool) -> None:
    st = ST(context)
    uid, name, _ = await resolve_target(update, context)
    if uid is None:
        await update.effective_message.reply_text("Reply to the member's message or give their user ID / @username.")
        return
    await _change(update, context, kind, str(uid), add, kind.split("_")[0])
    if kind == "trusted_user" and add:
        st.db.set_verified(uid, True)
        await enforce.unmute(context, uid, name or str(uid), "trusted by admin", actor=_actor(update), audit=False)
    if kind == "blacklisted_user" and add:
        await enforce.ban(context, uid, name or str(uid), "blacklisted", actor=_actor(update), severity="medium")
        await update.effective_message.reply_html(f"⛔ {mention(uid, name)} banned and will be auto-banned if they return.")


@config_admin_only
async def trust(update, context):
    await _user_list(update, context, "trusted_user", True)


@config_admin_only
async def untrust(update, context):
    await _user_list(update, context, "trusted_user", False)


@config_admin_only
async def blacklist(update, context):
    await _user_list(update, context, "blacklisted_user", True)


@config_admin_only
async def unblacklist(update, context):
    await _user_list(update, context, "blacklisted_user", False)


@config_admin_only
async def show_lists(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    cfg = st.settings
    parts = [
        "<b>From config.yaml</b>",
        "✅ Allowlist: " + ", ".join(f"<code>{esc(d)}</code>" for d in cfg.get("links_policy.allowlist", [])),
        "📣 Promo domains: " + str(len(cfg.get("links_policy.promo_domains", []))),
        "🎣 Scam phrases: " + str(len(cfg.get("content.scam_phrases", []))),
        f"🛰 Phishing feeds: {len(st.feeds.domains):,} domains (refreshed {esc(st.feeds.last_refresh or 'never')})",
        "",
        "<b>Added with commands</b>",
    ]
    for kind, title in KINDS.items():
        vals = st.db.list_values(kind)
        shown = ", ".join(f"<code>{esc(v)}</code>" for v in vals[:40]) or "—"
        more = f" … +{len(vals) - 40} more" if len(vals) > 40 else ""
        parts.append(f"{title}: {shown}{more}")
    await update.effective_message.reply_html("\n".join(parts))


def register(app) -> None:
    for name, fn in (("allowdomain", allowdomain), ("unallowdomain", unallowdomain), ("blockdomain", blockdomain),
                     ("unblockdomain", unblockdomain), ("blockword", blockword), ("unblockword", unblockword),
                     ("trust", trust), ("untrust", untrust), ("blacklist", blacklist), ("unblacklist", unblacklist),
                     ("lists", show_lists)):
        app.add_handler(CommandHandler(name, fn))
