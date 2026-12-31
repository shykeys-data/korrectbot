// ==================================================================
//  KorrectBot — rules & thresholds (edit everything marked CHANGE ME)
//  Edit this file, then send /reload in Telegram (config admins only).
//  Secrets (token, chat IDs, passwords) go in environment variables / .env — never here.
//  Lists you add with bot commands (/blockdomain, /blockword, ...) are stored in the
//  database and are ADDED to the lists below.
// ==================================================================

module.exports = {
  group: {
    name: "My Community",       // CHANGE ME: shown in welcome, rules and dashboard
    timezone: "Africa/Lagos",   // CHANGE ME if needed (IANA name)
    news_channel: "",           // optional: your announcements channel username (forwards from it are allowed)
  },

  // Real admins to protect from impersonation. Live group admins are protected automatically too.
  protected_admins: [
    // CHANGE ME, e.g. { username: "your_admin_username", name: "Admin Name" },
  ],

  links: [
    { label: "🌐 Website", url: "https://example.com" },               // CHANGE ME
    { label: "🆘 Official Support", url: "https://example.com/support" }, // CHANGE ME
  ],

  // ---------------------------------------------------------------- join gate + anti-raid
  join_gate: {
    enabled: true,
    timeout_seconds: 180,          // unverified members are removed after this
    max_wrong_answers: 2,
    mode: "button",                // button = "tap the 🛡" (4 choices) | math = simple sum
    delete_service_messages: true, // hide "X joined / left" messages
    delete_captcha_after_pass: true,
  },

  raid: {
    enabled: true,
    joins_threshold: 25,           // this many joins ...
    window_seconds: 60,            // ... within this window = raid
    duration_minutes: 20,          // raid mode stays on this long after the last burst
    gate_mode: "math",             // stricter challenge during a raid
    timeout_seconds: 90,
    kick_all_new_joins: false,     // emergency lockdown: remove every new joiner while raid mode is on
    skip_welcome: true,
  },

  // ---------------------------------------------------------------- links
  links_policy: {
    allowlist: [                   // official links — never blocked (subdomains included)
      "example.com", "t.me/YourGroup", // CHANGE ME: your official domains and group/channel links
      "coinmarketcap.com", "coingecko.com", "tradingview.com",
    ],
    blacklist: [],                 // extra known-bad domains (feeds below add thousands more)
    promo_domains: [               // other exchanges / referral hubs / shorteners = promo spam
      "binance.com", "bybit.com", "okx.com", "bitget.com", "mexc.com", "kucoin.com", "gate.io",
      "bingx.com", "htx.com", "lbank.com", "linktr.ee", "bit.ly", "tinyurl.com", "wa.me", "chat.whatsapp.com",
    ],
    allowed_referral_codes: [],         // your own referral codes; official links carrying any other code = referral spam
    block_telegram_invites: true,       // t.me/+..., other groups/bots not on the allowlist
    lookalike_keywords: [],             // CHANGE ME: your brand name(s); non-official domains containing them = phishing
    unknown_links_established: "allow",    // allow | quarantine — members past probation
    unknown_links_probation: "quarantine", // quarantine | delete — new/unverified members
  },

  // Phishing / wallet-drainer feeds, refreshed automatically. format: lines | json_list | json_key:<key>
  feeds: {
    refresh_hours: 6,
    sources: [
      { name: "MetaMask eth-phishing-detect", url: "https://raw.githubusercontent.com/MetaMask/eth-phishing-detect/main/src/config.json", format: "json_key:blacklist" },
      { name: "ScamSniffer", url: "https://raw.githubusercontent.com/scamsniffer/scam-database/main/blacklist/domains.json", format: "json_list" },
      { name: "Phishing.Database (active)", url: "https://raw.githubusercontent.com/mitchellkrogza/Phishing.Database/master/phishing-domains-ACTIVE.txt", format: "lines" },
    ],
  },

  // ---------------------------------------------------------------- impersonation
  impersonation: {
    enabled: true,
    keywords: ["admin", "support", "official", "moderator", "customercare", "helpdesk", "customerservice"],
    name_similarity: 0.85,         // 0–1, how close a name must be to an admin's
    check_photos: true,            // compare profile photos with admins' photos (needs the jpeg-js package)
    photo_distance: 6,             // lower = stricter (0–64)
    action: "restrict",            // restrict | ban — restrict lets an admin review first
  },

  // ---------------------------------------------------------------- spam & flood
  flood: {
    messages: 7, seconds: 10,              // more than 7 messages in 10 s
    repeat_count: 3, repeat_seconds: 120,  // same text 3x in 2 min
    cross_user_repeat: 3, cross_user_seconds: 300, cross_user_min_length: 15, // same text from 3 accounts
    max_mentions: 5,
    max_emojis: 15,
    sticker_limit: 4, sticker_seconds: 30,
    block_channel_forwards: true,
    mute_ladder: ["10m", "1h", "24h", "7d"], // escalating mutes for repeat offences within 24h
  },

  // ---------------------------------------------------------------- content filters
  content: {
    scam_phrases: [
      "dm me", "inbox me", "message me privately", "chat me privately", "seed phrase", "recovery phrase",
      "private key", "secret phrase", "connect your wallet", "validate your wallet", "sync your wallet",
      "wallet rectification", "claim your airdrop", "double your", "guaranteed profit", "account manager",
      "investment manager", "contact support on whatsapp", "whatsapp me", "giveaway via dm",
    ],
    banned_words: [],              // whole-word match; prefix "re:" for a regex, e.g. "re:\\bscam+er\\b"
    banned_words_action: "delete", // delete | warn
  },

  // ---------------------------------------------------------------- probation
  probation: {
    enabled: true,
    hours: 24,
    messages: 10,
    end_when: "both",              // both = X hours AND Y messages | either = whichever first
    block_links: true,
    block_media: true,
    block_forwards: true,
  },

  // ---------------------------------------------------------------- warnings
  warnings: {
    expire_days: 30,
    ladder: [
      { at: 2, action: "mute", duration: "1h" },
      { at: 3, action: "mute", duration: "24h" },
      { at: 4, action: "kick" },
      { at: 5, action: "ban" },
    ],
  },

  notices: { enabled: true, delete_after_seconds: 20, per_user_cooldown_seconds: 60 },

  // ---------------------------------------------------------------- onboarding & reminders
  welcome: {
    enabled: true,
    delete_after_seconds: 300,
    message:
`👋 Welcome to <b>{group}</b>, {mention}!

🛡 <b>Stay safe:</b>
• Admins <b>NEVER</b> DM first.
• <b>No giveaways via DM</b> — ever.
• Nobody from our team will ask for your password, 2FA code or seed phrase.
• Only use official links. Not sure if someone is an admin? Type /verify @username

Please read the /rules. Enjoy the community! 🌍`,
  },

  rules:
`📜 <b>{group} — Community Rules</b>

1️⃣ <b>Admins NEVER DM first. No giveaways via DM.</b> Anyone who does is a scammer — block and /report.
2️⃣ No links except our official links. New members can't post links or media for the first 24 hours.
3️⃣ No referral codes, promotions or other exchanges/groups.
4️⃣ No spam, flooding, mass-tagging or sticker floods.
5️⃣ Be respectful. English, Pidgin and local languages are all welcome — insults are not.
6️⃣ Never share your password, 2FA code or seed phrase with anyone.
7️⃣ Warnings expire after 30 days. 2 warnings = 1h mute · 3 = 24h mute · 4 = removed · 5 = ban.

🔎 Check if someone is a real admin: /verify @username
🚩 See something suspicious? Reply to it with /report`,

  reminders: {
    enabled: true,
    times: ["09:00", "15:00", "21:00"], // in group.timezone
    messages: [
`🛡 <b>Safety reminder</b>
Admins <b>NEVER</b> DM first and there are <b>no giveaways via DM</b>.
If someone messages you claiming to be our support team, it's a scam. Block & report.`,
`🔐 <b>Protect your account</b>
Nobody from our team will ever ask for your password, 2FA code or seed phrase.
Turn on 2FA today and only sign in on our official website.`,
`🔎 <b>Is that really an admin?</b>
Type /verify @username to check. Scammers copy admin names and photos — always verify.`,
`🚩 <b>See something, say something</b>
Reply to any suspicious message with /report and the admin team will review it fast.`,
    ],
  },

  // ---------------------------------------------------------------- alerts
  alerts: {
    dm_admins_on_high: true,       // also DM ALERT_USER_IDS for high-severity events
    min_dm_interval_seconds: 30,
  },

  digest_time: "23:55",            // nightly summary to the admin chat (group.timezone)
};
