# Running KorrectBot on a VPS (Ubuntu + Docker)

This guide takes a fresh Ubuntu 24.04 VPS (written for InterServer, but any provider works) to a bot running 24/7 with an HTTPS dashboard. Allow about 45 minutes.

**You need**

- A VPS with Ubuntu 22.04 or 24.04, 1 vCPU and 1 GB RAM or more. The bot itself uses under 150 MB.
- Its IP address and root password (from the provider's welcome email or control panel).
- Admin rights in the Telegram group you want to protect.
- Optional, for the dashboard: a domain or subdomain you control, such as `bot.example.com`.

Commands to type are in grey boxes. Replace anything in `<angle brackets>`.

---

## Part 1: Telegram

### 1.1 Create the bot

1. In Telegram, open **@BotFather** and send `/newbot`. Pick a name and a username ending in `bot`.
2. Copy the **token** it gives you. This is `BOT_TOKEN`, so keep it private.
3. Send `/setprivacy`, choose your bot, then **Disable**. The bot needs to read every message to filter it.
4. Optional: `/setuserpic` and `/setdescription` (for example "Official safety bot. Admins never DM first.").

### 1.2 Create a private admin chat

Create a new **private group** containing only your admins, and add the bot to it. Alerts, reports, held links and review buttons appear here.

### 1.3 Add the bot to your main group as an admin

Add the bot to the group, promote it to admin, and give it these rights:

| Right | Why |
|---|---|
| Delete messages | removes spam, phishing and scam messages |
| Ban users | mute, kick, ban, and the join gate |
| Pin messages | `/pinrules` |
| Invite users via link | lets you create named invite links that the bot uses to attribute joins |

Keep "Remain anonymous" **off** for the bot.

After the bot is in all the groups it needs, send BotFather `/setjoingroups` → **Disable**, so strangers can't add your bot to their groups.

### 1.4 Find your IDs

You fill these in after the first start (Part 4): send `/id` in the main group, in the admin chat, and in a private chat with the bot. Have each admin who wants alerts by DM open the bot and press **Start** once.

---

## Part 2: Prepare the server

### 2.1 Log in

From a terminal on your computer (Windows: PowerShell or Windows Terminal):

```bash
ssh root@<server-ip>
```

Type `yes` the first time, then the root password.

### 2.2 Update the system and create a user

```bash
apt update && apt -y upgrade
adduser korrect                       # pick a strong password
usermod -aG sudo korrect
```

### 2.3 Use SSH keys (recommended)

On **your own computer**, not the server:

```bash
ssh-keygen -t ed25519                  # press Enter to accept the defaults
ssh-copy-id korrect@<server-ip>        # Windows: type C:\Users\<you>\.ssh\id_ed25519.pub | ssh korrect@<server-ip> "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
ssh korrect@<server-ip>                # should log in without a password
```

Once that works, turn off password and root logins on the server:

```bash
sudo sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/; s/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
sudo systemctl restart ssh
```

Keep your current session open and test a new login in a second terminal before closing it.

### 2.4 Firewall and automatic security updates

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo apt -y install unattended-upgrades fail2ban
sudo dpkg-reconfigure -plow unattended-upgrades    # choose Yes
```

### 2.5 Install Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker korrect
exit                                   # log out and back in so the group change applies
ssh korrect@<server-ip>
docker run --rm hello-world            # should print "Hello from Docker!"
```

> Docker publishes ports in a way that bypasses `ufw`. That's why this repo's compose files publish the bot only on `127.0.0.1` and put Caddy in front for HTTPS.

---

## Part 3: Install KorrectBot

```bash
git clone https://github.com/shykeys-data/korrectbot.git
cd korrectbot/python        # or: cd korrectbot/node   (see the README to choose)
cp .env.example .env
openssl rand -hex 32        # copy this output: it's your dashboard token
nano .env
```

In `.env`, fill in:

- `BOT_TOKEN`: from BotFather
- `GROUP_CHAT_ID`: put `-1` for now (you'll get the real ID in Part 4)
- `ADMIN_LOG_CHAT_ID`: leave as is for now
- `OWNER_IDS`: leave as is for now
- `DASHBOARD_TOKEN`: the `openssl rand -hex 32` output

Save with `Ctrl+O`, `Enter`, then exit with `Ctrl+X`.

Now set up your community in the config file (`config.yaml` for Python, `config.js` for Node). Every line marked `CHANGE ME` needs your values. See [CONFIGURATION.md](CONFIGURATION.md).

```bash
nano config.yaml            # node: nano config.js
```

Start it:

```bash
docker compose up -d --build
docker compose logs -f      # Ctrl+C stops watching; the bot keeps running
```

You should see `KorrectBot v1.1.0 running as @<yourbot>`.

---

## Part 4: Connect the IDs

1. Send `/id` in the **main group**, in the **admin chat**, and in a **private chat** with the bot. Note the three numbers.
2. Put them in `.env`: `GROUP_CHAT_ID`, `ADMIN_LOG_CHAT_ID`, and your personal ID in `OWNER_IDS` (comma-separate several owners).
3. Restart:

```bash
nano .env
docker compose up -d
```

4. In the admin chat, send `/status`. It should list the bot's rights with ✅ and show the phishing feeds loaded.
5. Test from a second account: join the group, complete the button check, and post `free usdt at <your-brand>-airdrop.xyz`. The message should vanish, and the admin chat should get a 🚨 alert.

---

## Part 5: HTTPS dashboard (optional)

1. At your domain's DNS provider, add an **A record**: `bot` → `<server-ip>`. Wait until `ping bot.example.com` shows your server's IP.
2. Install Caddy, which gets and renews the HTTPS certificate automatically:

```bash
sudo apt -y install debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt -y install caddy
```

3. Point Caddy at the bot. The Python build listens on port **8080** and the Node build on **3000**:

```bash
sudo tee /etc/caddy/Caddyfile >/dev/null <<'EOF'
bot.example.com {
    reverse_proxy 127.0.0.1:8080
    header Strict-Transport-Security "max-age=31536000"
}
EOF
sudo systemctl reload caddy
```

4. Open `https://bot.example.com/?token=<your DASHBOARD_TOKEN>` once. The bot swaps the token for a secure cookie and removes it from the address bar. Bookmark `https://bot.example.com/` from then on.

**Node build only, webhook mode (optional).** With HTTPS working, you can switch from polling to webhooks by setting `WEBHOOK_URL=https://bot.example.com` and a random `WEBHOOK_SECRET` (`openssl rand -hex 24`) in `.env`, then `docker compose up -d`. Polling works fine on a VPS, so this is not required.

---

## Day-to-day

| Task | Command (inside `korrectbot/python` or `korrectbot/node`) |
|---|---|
| See logs | `docker compose logs -f --tail 100` |
| Restart | `docker compose restart` |
| Stop | `docker compose down` (data is kept) |
| Change settings | edit `config.yaml` / `config.js`, then send `/reload` in Telegram |
| Change secrets | edit `.env`, then `docker compose up -d` |
| Update to the latest version | `git pull && docker compose up -d --build` |
| Check health | `curl -s 127.0.0.1:8080/health` (Node: port 3000) |

### Backups

Everything the bot learns (members, warnings, audit log, analytics) is in one SQLite file inside the `korrectbot-data` Docker volume. To copy it out safely while the bot runs:

```bash
mkdir -p ~/backups
docker compose cp korrectbot:/app/data/korrectbot.db ~/backups/korrectbot-$(date +%F).db
```

To back up nightly, run `crontab -e` and add (adjust the folder):

```
30 2 * * * cd /home/korrect/korrectbot/python && docker compose cp korrectbot:/app/data/korrectbot.db /home/korrect/backups/korrectbot-$(date +\%F).db && find /home/korrect/backups -name 'korrectbot-*.db' -mtime +14 -delete
```

Download a copy to your computer now and then: `scp korrect@<server-ip>:~/backups/*.db .`

## Troubleshooting

| Symptom | Fix |
|---|---|
| `BOT_TOKEN is missing` | `.env` isn't filled in, or you ran the command outside the `python/` or `node/` folder. |
| Bot doesn't react in the group | Is it an admin with "Delete messages" and "Ban users"? Is privacy mode disabled in BotFather? Is `GROUP_CHAT_ID` the real ID (not `-1`)? |
| `Conflict: terminated by other getUpdates request` | The same token is running somewhere else (an old server, or your laptop). Stop the other copy. |
| No alerts in the admin chat | Check `ADMIN_LOG_CHAT_ID`, and that the bot is a member of that chat. |
| Admins don't get DMs | Each admin must open the bot and press **Start** once. |
| Dashboard says Unauthorized | Open the link with `?token=` again (the cookie lasts 30 days). After 10 wrong tokens, an IP is blocked for 15 minutes. |
| Caddy can't get a certificate | The DNS record must point at the server, and ports 80 and 443 must be open in `ufw` and in the provider's firewall. |
| Container keeps restarting | Run `docker compose logs --tail 50`. A YAML/JS syntax error in the config is the usual cause. |
