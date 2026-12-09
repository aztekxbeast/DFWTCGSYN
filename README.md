# PokeHunt Discord Bot

A single Python bot that tracks ping activity, media posts, and chat messages to automatically manage the **Pokemon Hunter** role in your Discord server. Deployed on Fly.io.

---

## Architecture

```mermaid
graph TB
    subgraph "Discord Server"
        A[User sends message] --> B{on_message event}
        B -->|@location / @OOS| C[Ping Tracker]
        B -->|Attachment in #pulls|#success| D[Media Tracker]
        B -->|Any channel| E[Chat Tracker]
    end

    subgraph "Bot Logic"
        C --> F[(SQLite Database)]
        D --> F
        E --> F
        F --> G[check_grant_access]
        G -->|10+ pings| H[Grant Hunter Role]
        G -->|Below threshold| I[Skip]
    end

    subgraph "Daily Maintenance"
        J[daily_maintenance task] --> K[check_access]
        K -->|Has role < 10 days| L[Skip - Grace Period]
        K -->|Has role 10+ days| M{Activity Check}
        M -->|4+ pings OR 4+ media OR 30+ chat| N[Keep Role]
        M -->|Below all thresholds| O[Remove Role]
    end

    subgraph "MEE6 Integration"
        P[MEE6 Silver+ on join] -->|Auto-grant| H
        Q[MEE6 Gold/Diamond achievement] -->|Auto-grant| H
    end

    subgraph "External Services"
        R[Fly.io Hosting] --> S[Persistent Volume]
        S --> F
        T[GitHub Repo] -->|Deploy| R
    end

    style H fill:#4CAF50,color:#fff
    style O fill:#f44336,color:#fff
    style L fill:#FFC107,color:#000
```

### Data Flow

1. **Message arrives** → `on_message` event fires
2. **Ping detection** → Checks for `@location`/`@OOS` mentions, store names, abbreviations, and location words
3. **Database write** → Stores ping/media/chat record with timestamp
4. **Access check** → If user has 10+ total pings, grant Hunter role automatically
5. **Daily maintenance** → At 3 AM UTC, checks all Hunter holders against activity thresholds (only after 10-day grace period per user)

---

## What This Bot Does

- Counts `@location` / `@OOS` role mentions per user (ping tracker)
- Counts attachment posts in #pulls / #success (media tracker)
- Counts chat messages (chat tracker)
- Auto-grants Pokemon Hunter role at 10 total pings
- Daily maintenance checks keep Hunters active
- Grants Hunter head-start to MEE6 Silver+ members on join
- Restock prediction engine with location-based pattern analysis
- Deep backfill to scan historical messages for past pings
- All admin settings adjustable via `!set` commands (no code edits)

---

## Channel Tracking

### Store Channels (Ping Tracking)
Ping tracking is active in all store channels — when someone mentions `@location` or `@OOS` (or types `@location` / `@OOS` as text) with a store name, it records a ping.

#### 📁 Category: General Store Info
| Channel | What Triggers a Ping |
|---------|---------------------|
| **#academy** | `@location academy` or `@oos academy` |
| **#aldi** | `@location aldi` or `@oos aldi` |
| **#amazon** | `@location amazon` or `@oos amazon` |
| **#barnes-and-noble** | `@location barnes and noble` or abbreviations `bn`, `b&n` |
| **#best-buy** | `@location best buy` or abbreviation `bb` |
| **#dollar-tree-dollar-general-family-dollar** | `@location` + store name or abbreviations `dg`, `dt`, `fd` |
| **#gamestop** | `@location gamestop` or abbreviation `gs` |
| **#kroger** | `@location kroger` or abbreviation `km` |
| **#micro-center** | `@location micro center` or abbreviation `mc` |
| **#mitsuwa** | `@location mitsuwa` |
| **#others** | `@location` + any store name |
| **#other-pokémon** | `@location` + any store name |
| **#pokemon-center** | `@location pokemon center` or abbreviations `pc`, `pk` |
| **#sam's-costco** | `@location sam's` or abbreviations `sam`, `sams`, `costco` |
| **#scheels** | `@location scheels` |
| **#target** | `@location target` |
| **#walgreens-cvs** | `@location walgreens` or abbreviations `wc`, `wag` |
| **#walmart** | `@location walmart` |

### Location Words
Vague location mentions (e.g. "alliance", "glade", "watauga", "beach") in store channels are tracked as pings for that store. Use `!addlocation` to add more.

### Other Tracked Channels

| Channel | Ping Tracking | Media Tracking | Chat Tracking |
|---------|---------------|----------------|---------------|
| **#server-announcements** | ❌ NOT tracked | ❌ | ❌ |
| **#get-roles** | ❌ NOT tracked | ❌ | ❌ |
| **#general-announcements** | ✅ Tracked | ❌ | ✅ |
| **#open-hunting** | ✅ Tracked | ❌ | ✅ |
| **#general-chat** | ✅ Tracked | ❌ | ✅ |
| **#ft-worth-area-hunts** | ✅ Tracked | ❌ | ✅ |
| **#dallas-area-hunts** | ✅ Tracked | ❌ | ✅ |
| **#pulls** | ✅ Tracked | ✅ | ✅ |
| **#success** | ✅ Tracked | ✅ | ✅ |

### Photo Watermarking

Photos posted in tracked channels are automatically reposted by the bot with
**"DFW TCG SYNDICATE"** tiled diagonally across the image, then the original
(un-watermarked) message is deleted so only the protected copy survives.

- The repost repeats the user's verbiage and @ role/user mentions — role pings still fire and the post still counts toward the author's ping totals
- Reposts appear under the original user's own name and avatar (via a channel webhook named "PokeHunt Watermark") for quick reference of who posted it; if webhooks aren't permitted in a channel it falls back to a bot post with an "original by" note
- Active server-wide via `watermark_channels: ["*"]` in `config.json`; list explicit channel names instead to restrict it. System channels (announcements, get-roles, rules-and-guidelines) are always excluded so reaction-role menus and pinned posts aren't disrupted
- Never watermarked: admin/mod channels (`admin-only`, `mods-chat`, `deleted-messages-privatemods`) and everything in the **Resource Channels** category — tune via `watermark_exclude_channels` / `watermark_exclude_categories`
- **Monitoring:** since originals are deleted, every repost is archived to `photo_log` (full text, original photo URLs, ping info) and announced in `#photo-logs` with a jump link and thumbnail. Each entry has a plain-text header (user · channel · ping) so Discord search can find it by user. Search with `!photolog [@user] [days]` or investigate one user with `!photoreport @user`
- Static images (JPEG/PNG/WebP) are watermarked; animated GIFs and other files pass through unchanged
- Quality policy: standard phone photos (up to ~13MP, e.g. 4032×3024) keep full resolution (JPEG quality 95); larger camera modes are scaled down to fit the server's 256MB memory
- Requires `Pillow` (listed in `requirements.txt`)

### Half-Ping Channels

`#success` and `#pulls-and-hits💥🔥` posts count as **0.5 pings** (half a full ping).
A photo + some words is all that's needed — **no store role mention required**.
These channels are configured via `half_ping_channels` in `config.json`.

### Categories Tracked

| Category | Ping Tracking | Chat Tracking |
|----------|---------------|---------------|
| **Ft Worth Area Hunts** | ✅ All channels | ✅ All channels |
| **Dallas Area Hunts** | ✅ All channels | ✅ All channels |
| **Others** | ✅ All channels | ✅ All channels |
| **Store General Info** | ✅ All channels | ✅ All channels |

---

## Access Rules

### Gaining Pokemon Hunter Role
- **10 weighted pings** OR **50 chat messages** to unlock
- Pings: area channel posts count as **1.0**, `#pulls-and-hits💥🔥` / `#success` posts count as **0.5**, and store channel posts count as **0** (post in area channels instead)
- Chat: any message 15+ characters counts (anti-spam deduplication applies)
- Once you hit the threshold, you get the role automatically
- Announcement posted in #server-announcements when granted

### Maintaining Pokemon Hunter Role (checked daily)
One of these must be true within the window:
- **4+ weighted pings** within 10 days, OR
- **4+ media posts** within 10 days, OR
- **30+ chat messages** within 7 days, OR
- **Whitelisted** by an admin (bypasses all checks)

### MEE6 Head Start
- Members joining with MEE6 **Silver role or higher** are auto-granted Hunter immediately

---

## Commands

### User Commands

| Command | Description |
|---------|-------------|
| `!pings` | Your ping count (last 10 days) |
| `!pings @user` | Check someone else's pings |
| `!pingtotal` | Your total lifetime pings |
| `!pingtotal @user` | Someone else's total pings |
| `!pingleaderboard` | Top ping contributors |
| `!mylevel` | Full activity breakdown + progress to Hunter |
| `!helpme` | Show all commands |

### Admin Commands

| Command | Description |
|---------|-------------|
| `!whitelist add/remove/view @user` | Grant, remove, or view permanent Hunter access |
| `!resetpings @user` | Clear a user's ping history |
| `!resetallpings` | Clear ALL ping history (requires `!confirm`) |
| `!stats @user` | Detailed stats for a user |
| `!pingreport @user [limit]` | Full ping history with jump links (Admin/Mod) |
| `!allstats` | Server-wide Hunter access & activity overview |
| `!photolog [@user] [days]` | Archived photo posts with jump links (Admin/Mod) |
| `!photoreport @user [limit]` | One user's full photo history for ping investigations (Admin/Mod) |
| `!sync` | Run manual access check |
| `!syncdry` | Preview who would gain/lose Hunter (no changes) |
| `!addping @user <count>` | Manually add pings (Admin only) |
| `!givehunter @user [reason]` | Grant Hunter role manually (Admin only) |
| `!removehunter @user [reason]` | Remove Hunter role manually (Admin only) |
| `!restorehunters` | Restore Hunter role for listed users |
| `!resetleaderboard` | Reset ping leaderboard (clears all pings, Admin/Mod) |
| `!set <key> <value>` | Change a setting |
| `!settings` | Show current settings |
| `!mee6sync` | Sync MEE6 Silver+ roles now |
| `!mee6import` | Import MEE6 level data via API |
| `!mee6scan` | Scan messages for MEE6 level-up history |
| `!messagescan` | Scan message history for access grants |
| `!inactivesearch [days]` | List members with no comments/reactions for X days (default 60) |
| `!removeinactives [except @user]` | Kick members from the inactive list, optionally excluding users |
| `!kickwhitelist add/remove/view @user` | Protect a user from ever being kicked by `!removeinactives` |
| `!deepbackfill [days]` | Scan message history for past pings |

### Restock & Location Commands

| Command | Description |
|---------|-------------|
| `!predict <store>` | Predict next restock with per-location breakdown |
| `!predict <store> <location>` | Predict for specific location (e.g. `!predict target alliance`) |
| `!rh <store>` | Recent restock dates (alias for `!restockhistory`) |
| `!rh <store> <location>` | Filter by location (e.g. `!rh walmart beach`) |
| `!addlocation <word>` | Add a location word (e.g. `!addlocation renaissance`) |
| `!removelocation <word>` | Remove a location word |
| `!listlocations` | Show all tracked location words |
| `!fixlocations` | Re-extract location data for existing pings in DB |
| `!deepbackfill` | Scan channels for past pings (7 days) |
| `!deepbackfill 14` | Scan last 14 days |
| `!backfill` | Backfill message content for old pings |

---

## Bot Settings

All settings stored in `config.json` and adjustable at runtime via `!set`:

```json
{
  "pings_to_gain": 10,
  "pings_to_maintain": 4,
  "maintenance_window_days": 10,
  "media_to_maintain": 4,
  "media_channels": ["pulls", "success"],
  "chat_to_maintain": 30,
  "chat_window_days": 7,
  "chat_channels": ["general-chat", "open-hunting", "general"],
  "store_channels": ["academy", "aldi", "amazon", "barnes-and-noble", "best-buy", "dollar-tree-dollar-general-family-dollar", "gamestop", "kroger", "micro-center", "mitsuwa", "others", "other-pokémon", "pokemon-center", "sam's-costco", "scheels", "target", "walgreens-cvs", "walmart"],
  "location_categories": ["ft worth area hunts", "dallas area hunts", "others", "store general info"],
  "mee6_level_threshold": 10,
  "messages_to_gain": 50,
  "mee6_silver_role_name": "Silver",
  "pokemon_trainer_role_name": "Pokemon Trainer",
  "pokemon_hunter_role_name": "Pokemon Hunter",
  "admin_role_name": "Admin",
  "mod_role_name": "Moderator",
  "ping_leaderboard_size": 15,
  "daily_maintenance_hour": 3,
  "daily_maintenance_minute": 0
}
```

---

## Desktop GUI (PokeHunt Controller)

A native macOS app to start/stop the bot, view live logs and stats, and manage settings — without retyping Discord credentials every time.

### Why you won't re-login

Discord **bot tokens do not expire** unless you reset them in the Developer Portal. The controller saves your token **once** to:

1. **macOS Keychain** (`pokehunt-discord-bot`)
2. `~/.config/pokehunt/credentials.json` (mode 600)
3. Project `.env` (so `python bot.py` still works)

Every later launch loads them automatically. You only re-enter a token if you click **Reset saved login** or revoke it in Discord.

### Run from an icon

```bash
# One-time setup (already done if .venv exists)
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-gui.txt
bash scripts/build_app.sh
open PokeHunt.app
# Optional: drag to Applications
cp -R PokeHunt.app ~/Applications/
```

Double-click **PokeHunt.app** (or `Open PokeHunt.command` in the project folder).

### First run

1. Open the app → it lands on **Connect Discord** (guided wizard)
2. Click **Open Developer Portal**, create an app, copy the **Bot Token**
3. Paste the token, check it, copy **Server ID**, **Save & finish**
4. Optional one-click **invite link** once you paste Application ID
5. **Dashboard → Start Bot**

Not a Discord developer? The wizard walks you through every click. Advanced users can use **Skip to advanced form** on the Credentials page.

### Pages

| Page | What it does |
|------|----------------|
| Dashboard | Start/Stop/Restart, live status, ping/hunter/media/chat stats |
| Logs | Live bot stdout/stderr stream |
| Settings | Edit `config.json` thresholds and role names |
| Credentials | Token + guild/role/channel IDs, validate, reset |

### Requirements

- macOS 11+
- Python 3.10+ on PATH (used to create `.venv`)

---

## Tech Stack

- **Language:** Python 3.14
- **Library:** discord.py 2.x
- **Database:** SQLite (auto-created, stored on Fly.io volume)
- **Hosting:** Fly.io (auto-deployed from GitHub)
- **Desktop GUI:** CustomTkinter + macOS Keychain (`gui/`, `PokeHunt.app`)

## Reliability

- **Connection watchdog** (`connection_watchdog`): checks every 60 seconds that the Discord gateway is alive. If the WebSocket is closed, latency exceeds 120s, or the client is shut down, the bot force-restarts (Fly auto-starts the machine). This prevents silent outages from stale gateway connections.
- **Startup access sync** (`_startup_access_sync`): on every boot, grants Hunter to any qualifying member (10 weighted pings OR 50 chats) who was missed by the live checks.
- **Ping recovery migration** (`init_db`): rebuilds missing ping records from `photo_log` on startup — idempotent and safe to run repeatedly.
- **Database busy timeout**: all 51 SQLite connections use `timeout=30` to prevent `database is locked` errors during concurrent writes.

---

## Setup

### Prerequisites
- Python 3.10+ (for local testing)
- Discord bot token (from Discord Developer Portal)
- Bot invited with: `Manage Roles`, `Read Message History`, `Send Messages`, `View Channels`, `Mention Everyone`

### 1. Clone & Install
```bash
git clone https://github.com/aztekxbeast/RepoHUB.git
cd RepoHUB
pip install -r requirements.txt
```

### 2. Configure
```bash
cp .env.example .env
# Edit .env with your bot token, guild ID, role IDs, channel IDs
```

### 3. Run Locally
```bash
python bot.py
```

### 4. Deploy to Fly.io
```bash
# Install flyctl: https://fly.io/docs/hands-on/install-flyctl/
flyctl auth login
flyctl launch    # First time only
flyctl deploy    # Deploy after changes
flyctl restart   # If bot is stuck
```

Bot data persists on a Fly.io volume mounted at `/app/data`.

---

## File Structure

```
RepoHUB/
  bot.py              # Main bot code (single file)
  config.json         # Tunable settings
  .env.example        # Environment variable template
  .env                # Your secrets (DO NOT commit)
  requirements.txt    # Python dependencies
  Dockerfile          # Docker config for Fly.io
  fly.toml            # Fly.io deployment config
  data/               # SQLite database (on Fly.io volume)
  README.md           # This file
```

---

## Database Schema

Everything stored in `data/pokehunt.db` (SQLite):

- **pings** — `(id, user_id, channel_id, store, mention_type, timestamp, message_content, location, channel_name, has_photo, counts_for_grant, reject_reason, added_by, ping_weight)` — `ping_weight` is 1.0 for area channels, 0.5 for pulls/success, 0.0 for store channels
- **media** — `(id, user_id, channel_id, timestamp)`
- **chat** — `(id, user_id, channel_id, timestamp)`
- **whitelist** — `(user_id, added_by, timestamp)`
- **settings** — `(key, value)` — mirrors config.json
- **location_aliases** — `(alias, store, added_by, timestamp)`
- **hunter_role_earned** — `(user_id, earned_at)` — tracks when user earned Hunter access
- **user_activity** — `(user_id, last_seen)` — last comment/reaction per member (inactivity scans)
- **kick_whitelist** — `(user_id, added_by, timestamp)` — users never kicked by `!removeinactives`
- **inactive_scan** — `(user_id, last_seen, inactive_days, scanned_at)` — saved results of the last `!inactivesearch`
- **photo_log** — `(user_id, user_name, channel_id, original/repost message ids, content, attachments, ping info, timestamp)` — durable archive of every watermarked repost

---

## Required Bots

| Bot | Purpose | Cost |
|-----|---------|------|
| **PokeHunt** (this bot) | Ping tracking + role access + restock predictions | Free (self-hosted) |
| **MEE6** | Chat XP + Silver role rewards | Free tier |
| **TicketTool** | Support tickets | Free |
| **Discord Onboarding** | Role questionnaire | Free (built-in) |

---

## Roadmap

- [x] Core ping tracker
- [x] Media tracker
- [x] Chat tracker
- [x] Activity-based role access
- [x] MEE6 Silver+ sync
- [x] Admin commands (no code edits needed)
- [x] Deploy to Fly.io (24/7 hosting)
- [x] Restock prediction engine
- [x] Deep backfill for historical pings
- [x] Location tracking and filtering
- [ ] Per-location prediction confidence windows
- [ ] Web admin dashboard (Phase 2 — only if needed)

---

## Issues Found & Solved

| Issue | Root Cause | Solution |
|-------|-----------|----------|
| **Multiple pings per message** | A single `@location @OOS` message counted as 2 pings | Changed to log only the first ping per message (`store_mentions[0]`) |
| **Premature role removal** | Daily maintenance ran before the 10-day window elapsed, removing users with only 1-2 days of data | Added `hunter_role_earned` table to track per-user role grant date; maintenance skips users who've had the role for less than the window |
| **SSL certificate error on macOS** | Python 3.14 on macOS doesn't include system CA certificates | Added `certifi` to requirements and `SSL_CERT_FILE` env var in Dockerfile |
| **Can't @mention users in whitelist** | Discord doesn't allow mentioning users in channels they don't have access to | Updated `!whitelist` to accept user IDs in addition to @mentions |
| **Training-hunting channel no longer needed** | Server reorganized channel structure | Removed all `training-hunting` references; added "Others" and "Store General Info" category tracking |
| **Fly.io machine sleeping** | Default Fly.io config stops machines when idle | Set `auto_stop_machines = false` and `min_machines_running = 1` in fly.toml |
| **Bot announcements in wrong channel** | Messages posted to #server-announcements cluttered admin channel | Created `get_announcement_channel()` helper; all bot messages go to #poke-hunter-access |
| **MEE6 role not syncing** | Bot only checked roles on member join | Added `!mee6sync` command and auto-grant for MEE6 Silver+ on join |
| **Historical pings not counted** | Bot only tracked messages after deployment | Added `!deepbackfill` command to scan message history for past pings |
| **Indentation crash killed deployment** | Tab/space mix in bot.py caused SyntaxError on Fly.io | Fixed indentation; added syntax check step before deploy |

---

## Credits

Built for the Pokemon TCG hunting community.
