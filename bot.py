import os
import re
import json
import discord
from discord.ext import commands, tasks
from discord import app_commands
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from collections import defaultdict
import aiosqlite
import asyncio
import gc
import aiohttp
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont, ImageOps

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID", "0"))
POKEMON_TRAINER_ROLE_ID = int(os.getenv("POKEMON_TRAINER_ROLE_ID", "0"))
POKEMON_HUNTER_ROLE_ID = int(os.getenv("POKEMON_HUNTER_ROLE_ID", "1536417497589219358"))
HUNTING_NOOB_ROLE_ID = int(os.getenv("HUNTING_NOOB_ROLE_ID", "1545534878907629728"))
ADMIN_ROLE_ID = int(os.getenv("ADMIN_ROLE_ID", "0"))
MOD_ROLE_ID = int(os.getenv("MOD_ROLE_ID", "0"))
ANNOUNCEMENTS_CHANNEL_ID = int(os.getenv("ANNOUNCEMENTS_CHANNEL_ID", "1502087476305461349"))
GETROLES_CHANNEL_ID = int(os.getenv("GETROLES_CHANNEL_ID", "1502144792358817933"))
GENERAL_CHAT_CHANNEL_ID = int(os.getenv("GENERAL_CHAT_CHANNEL_ID", "0"))
OPEN_HUNTING_CHANNEL_ID = int(os.getenv("OPEN_HUNTING_CHANNEL_ID", "0"))
MOD_CHAT_CHANNEL_ID = int(os.getenv("MOD_CHAT_CHANNEL_ID", "0"))
PULLS_CHANNEL_ID = int(os.getenv("PULLS_CHANNEL_ID", "0"))
SUCCESS_CHANNEL_ID = int(os.getenv("SUCCESS_CHANNEL_ID", "0"))
MEE6_SILVER_ROLE_ID = int(os.getenv("MEE6_SILVER_ROLE_ID", "0"))
# Owner to ping when unauthorized users try staff-only commands
AZTEK_USER_ID = int(os.getenv("AZTEK_USER_ID", "638486065430265877"))
# Rules acknowledgment (check mark on rules message) → Trainer + Hunting Noob
# Official #rules-and-guidelines post (Sapphire "Rules of the Discord")
RULES_CHANNEL_ID = int(os.getenv("RULES_CHANNEL_ID", "1496203694994227313"))
RULES_MESSAGE_ID = int(os.getenv("RULES_MESSAGE_ID", "1514825112598089799"))
# Staff review role (Professor Oak) — can run !pingreport
PROFESSOR_OAK_ROLE_ID = int(os.getenv("PROFESSOR_OAK_ROLE_ID", "0"))
# Members who can NEVER be kicked by !removeinactives (matched against
# username/nick/display name). dfwpokeman is unavailable — permanent.
KICK_EXEMPT_USERNAMES = ("dfwpokeman",)

DB_PATH = "data/pokehunt.db"

with open("config.json", "r") as f:
    CONFIG = json.load(f)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
scan_in_progress = False


# ─── Database ────────────────────────────────────────────────────────────────

async def init_db():
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS pings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                store TEXT,
                mention_type TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                message_content TEXT,
                location TEXT,
                message_id INTEGER,
                channel_name TEXT,
                has_photo INTEGER DEFAULT 0,
                counts_for_grant INTEGER DEFAULT 1,
                reject_reason TEXT,
                added_by INTEGER
            );
            CREATE TABLE IF NOT EXISTS media (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                image_hash TEXT
            );
            CREATE TABLE IF NOT EXISTS chat (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                message_content TEXT
            );
            CREATE TABLE IF NOT EXISTS flagged_pings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ping_id INTEGER NOT NULL,
                reported_by INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                reason TEXT,
                timestamp TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS whitelist (
                user_id INTEGER PRIMARY KEY,
                added_by INTEGER NOT NULL,
                timestamp TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS location_aliases (
                alias TEXT PRIMARY KEY,
                store TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                timestamp TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS hunter_role_earned (
                user_id INTEGER PRIMARY KEY,
                earned_at TEXT NOT NULL,
                grant_reason TEXT
            );
            CREATE TABLE IF NOT EXISTS admin_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                target_id INTEGER,
                detail TEXT,
                timestamp TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS role_grant_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                reason TEXT,
                source TEXT,
                actor_id INTEGER,
                ping_count INTEGER,
                timestamp TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS user_activity (
                user_id INTEGER PRIMARY KEY,
                last_seen TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS kick_whitelist (
                user_id INTEGER PRIMARY KEY,
                added_by INTEGER,
                timestamp TEXT
            );
            CREATE TABLE IF NOT EXISTS inactive_scan (
                user_id INTEGER PRIMARY KEY,
                last_seen TEXT,
                inactive_days INTEGER,
                scanned_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS photo_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                user_name TEXT,
                channel_id INTEGER NOT NULL,
                channel_name TEXT,
                original_message_id INTEGER,
                repost_message_id INTEGER,
                content TEXT,
                attachments TEXT,
                ping_store TEXT,
                ping_type TEXT,
                counts_for_grant INTEGER DEFAULT 0,
                timestamp TEXT NOT NULL
            );
        """)
        # Migrations for existing database schemas
        try:
            await db.execute("ALTER TABLE pings ADD COLUMN location TEXT")
        except Exception:
            pass  # Column already exists
        try:
            await db.execute("ALTER TABLE media ADD COLUMN image_hash TEXT")
        except Exception:
            pass  # Column already exists
        try:
            await db.execute("ALTER TABLE chat ADD COLUMN message_content TEXT")
        except Exception:
            pass  # Column already exists
        # Migration: add message_id column for jump links
        try:
            await db.execute("ALTER TABLE pings ADD COLUMN message_id INTEGER")
        except Exception:
            pass  # Column already exists
        for col_sql in (
            "ALTER TABLE pings ADD COLUMN channel_name TEXT",
            "ALTER TABLE pings ADD COLUMN has_photo INTEGER DEFAULT 0",
            "ALTER TABLE pings ADD COLUMN counts_for_grant INTEGER DEFAULT 1",
            "ALTER TABLE pings ADD COLUMN reject_reason TEXT",
            "ALTER TABLE pings ADD COLUMN added_by INTEGER",
            "ALTER TABLE hunter_role_earned ADD COLUMN grant_reason TEXT",
        ):
            try:
                await db.execute(col_sql)
            except Exception:
                pass
        try:
            await db.execute("ALTER TABLE pings ADD COLUMN ping_weight REAL DEFAULT 1.0")
        except Exception:
            pass

        # Backfill ping weights: 0.5 for pulls/success, 0.0 for store channels
        half_channels = [c.lower() for c in CONFIG.get("half_ping_channels", [])]
        store_channels = [c.lower() for c in CONFIG.get("store_channels", [])]
        if store_channels:
            await db.execute(
                f"UPDATE pings SET ping_weight = 0.0 WHERE lower(channel_name) IN ({','.join('?' * len(store_channels))})",
                tuple(store_channels),
            )
        if half_channels:
            await db.execute(
                f"UPDATE pings SET ping_weight = 0.5 WHERE lower(channel_name) IN ({','.join('?' * len(half_channels))}) AND ping_weight != 0.0",
                tuple(half_channels),
            )
        await db.commit()

        # Recover pings lost to the old !resetleaderboard (DELETE FROM pings).
        # photo_log captured ping info at watermark time; rebuild pings from it.
        cursor = await db.execute("""
            SELECT pl.user_id, pl.channel_id, pl.channel_name, pl.content,
                   pl.original_message_id, pl.repost_message_id,
                   pl.ping_store, pl.ping_type, pl.counts_for_grant, pl.timestamp
            FROM photo_log pl
            WHERE pl.ping_store IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM pings p
                  WHERE p.user_id = pl.user_id
                    AND p.message_id IN (pl.original_message_id, pl.repost_message_id)
              )
        """)
        recovered = await cursor.fetchall()
        if recovered:
            for (uid, cid, cname, content, orig_id, repost_id,
                 store, ptype, counted, ts) in recovered:
                pw = ping_weight_for_channel(cname)
                await db.execute(
                    "INSERT INTO pings (user_id, channel_id, store, mention_type, timestamp, "
                    "message_content, message_id, channel_name, counts_for_grant, ping_weight) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (uid, cid, store, ptype, ts, (content or "")[:500],
                     repost_id or orig_id, cname, counted, pw),
                )
            await db.commit()
            print(f"[init_db] Recovered {len(recovered)} lost pings from photo_log")
        for key, value in CONFIG.items():
            await db.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, str(value))
            )
        await db.commit()

        # Seed user_activity from existing chat/ping/media history so
        # !inactivesearch has a baseline on first run (keeps the newest stamp).
        cursor = await db.execute("""
            SELECT user_id, MAX(timestamp) FROM (
                SELECT user_id, timestamp FROM chat
                UNION ALL SELECT user_id, timestamp FROM pings
                UNION ALL SELECT user_id, timestamp FROM media
            ) GROUP BY user_id
        """)
        activity_rows = await cursor.fetchall()
        if activity_rows:
            await db.executemany(
                "INSERT INTO user_activity (user_id, last_seen) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET last_seen = MAX(user_activity.last_seen, excluded.last_seen)",
                activity_rows,
            )
        await db.commit()


async def get_setting(key):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cursor.fetchone()
        return row[0] if row else CONFIG.get(key)


async def set_setting(key, value):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (key, str(value))
        )
        await db.commit()


# ─── Helpers ─────────────────────────────────────────────────────────────────

def now_iso():
    return datetime.now(timezone.utc).isoformat()


def fmt_pings(n):
    """Format weighted ping count for display: 10, 0.5, 4.5"""
    return f"{float(n):g}"


def ping_weight_for_channel(channel_name):
    """Return the ping weight for a channel: 0.5 for pulls/success, 0.0 for store channels, 1.0 otherwise."""
    if not channel_name:
        return 1.0
    name = channel_name.lower()
    if name in {c.lower() for c in CONFIG.get("half_ping_channels", [])}:
        return 0.5
    if name in {c.lower() for c in CONFIG.get("store_channels", [])}:
        return 0.0
    return 1.0


# Reports display times in DFW local time (stored timestamps stay UTC)
DISPLAY_TZ = ZoneInfo("America/Chicago")


def fmt_local(ts, fmt="%m/%d %I:%M %p"):
    """Format a stored UTC ISO timestamp in DFW local time for display
    (matches how Discord shows message times to the mods)."""
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return dt.astimezone(DISPLAY_TZ).strftime(fmt)
    except (ValueError, TypeError):
        return str(ts)[:16].replace("T", " ")


async def record_hunter_role_earned(user_id, reason="threshold"):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute(
            "INSERT OR REPLACE INTO hunter_role_earned (user_id, earned_at, grant_reason) VALUES (?, ?, ?)",
            (user_id, now_iso(), reason)
        )
        await db.commit()


async def log_role_grant(user_id, action, reason=None, source=None, actor_id=None, ping_count=None):
    """Permanent grant/revoke audit: who got Hunter, why, and from which path."""
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute(
            "INSERT INTO role_grant_log (user_id, action, reason, source, actor_id, ping_count, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, action, reason, source, actor_id, ping_count, now_iso())
        )
        await db.commit()


async def log_admin_action(actor_id, action, target_id=None, detail=None):
    """Audit trail for admin/mod commands (!addping, !whitelist, etc.)."""
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute(
            "INSERT INTO admin_actions (actor_id, action, target_id, detail, timestamp) VALUES (?, ?, ?, ?, ?)",
            (actor_id, action, target_id, detail, now_iso())
        )
        await db.commit()


async def upsert_user_activity(user_id):
    """Record a member's latest comment/reaction for inactivity scans."""
    try:
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            await db.execute(
                "INSERT INTO user_activity (user_id, last_seen) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET last_seen = excluded.last_seen",
                (user_id, now_iso())
            )
            await db.commit()
    except Exception:
        pass  # activity tracking must never break message/reaction handling


def is_name_kick_exempt(member):
    """Built-in permanent kick exemptions, matched by username/nick/display name."""
    names = {member.name.casefold(), member.display_name.casefold()}
    if member.nick:
        names.add(member.nick.casefold())
    return any(n in names for n in KICK_EXEMPT_USERNAMES)


async def is_kick_protected(member):
    """True if this member can never be kicked by !removeinactives."""
    if is_name_kick_exempt(member):
        return True
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT 1 FROM kick_whitelist WHERE user_id = ?", (member.id,))
        return await cursor.fetchone() is not None


# ─── Photo Watermarking ──────────────────────────────────────────────────────

WATERMARK_TEXT = "DFW TCG SYNDICATE"

# Serialize watermark processing so overlapping multi-photo posts can't
# accumulate decode buffers and OOM the 256MB VM
_WATERMARK_LOCK = asyncio.Lock()

# channel_id -> webhook used for user-attributed reposts
WATERMARK_WEBHOOKS = {}


async def _get_watermark_webhook(channel):
    """Find or create the channel webhook that reposts under the user's name."""
    target = channel.parent if isinstance(channel, discord.Thread) else channel
    cached = WATERMARK_WEBHOOKS.get(target.id)
    if cached is not None:
        return cached
    try:
        hook = discord.utils.get(await target.webhooks(), name="PokeHunt Watermark")
        if hook is None:
            hook = await target.create_webhook(
                name="PokeHunt Watermark", reason="Watermarked photo reposts"
            )
        WATERMARK_WEBHOOKS[target.id] = hook
        return hook
    except (discord.HTTPException, discord.Forbidden):
        return None


def is_watermark_channel(channel):
    """Whether photos in this channel get the watermark repost treatment.

    watermark_channels in config.json takes explicit channel names, or "*"
    for the whole server. watermark_exclude_channels / watermark_exclude_categories
    carve out exceptions (admin/mod channels, Resource Channels). System
    channels are always excluded — deleting and reposting there would break
    reaction-role menus and pinned posts."""
    names = CONFIG.get("watermark_channels", [])
    if not names:
        return False
    if channel.id in (ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID):
        return False
    name = getattr(channel, "name", "")
    if name == CONFIG.get("rules_channel_name", "rules-and-guidelines"):
        return False
    parent = getattr(channel, "parent", None)
    excluded = set(CONFIG.get("watermark_exclude_channels", []))
    if name in excluded or (parent and parent.name in excluded):
        return False
    category = getattr(channel, "category", None) or getattr(parent, "category", None)
    if category and category.name in CONFIG.get("watermark_exclude_categories", []):
        return False
    return "*" in names or name in names


def _watermark_font(size):
    for path in (
        "DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "Arial Bold.ttf",
        "Arial.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def watermark_bytes(data):
    """Tile WATERMARK_TEXT diagonally across a photo.

    Returns the watermarked bytes, or None to pass the file through untouched
    (animated images and anything PIL can't decode)."""
    try:
        img = Image.open(BytesIO(data))
        fmt = (img.format or "").upper()
        if fmt not in ("JPEG", "PNG", "WEBP") or getattr(img, "is_animated", False):
            return None  # keep output format == input format; GIFs pass through

        w0, h0 = img.size
        if fmt != "JPEG" and w0 * h0 > 8_000_000:
            return None  # big non-JPEG needs a full RGBA decode — OOM risk on 256MB VM
        # Scaled JPEG decode for big photos: a full decode plus copies of a 48MP
        # photo blew past the 256MB VM and OOM-killed the bot mid-repost. The
        # budget keeps every standard phone photo (12MP / 4032x3024) at FULL
        # resolution; only larger camera modes are scaled to fit the VM.
        decode_budget = 40 * 1024 * 1024
        if fmt == "JPEG" and w0 * h0 * 3 > decode_budget:
            n = 2
            while n < 8 and (w0 // n) * (h0 // n) * 3 > decode_budget:
                n *= 2
            img.draft("RGB", (max(1, w0 // n), max(1, h0 // n)))
        max_side = 4096
        if max(img.size) > max_side:
            scale = max_side / max(img.size)
            img = img.resize(
                (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                Image.LANCZOS,
            )
        if img.getexif().get(0x0112) not in (None, 1):
            img = ImageOps.exif_transpose(img)  # copy only when actually rotated
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            img = img.convert("RGBA")
        elif img.mode != "RGB":
            img = img.convert("RGB")
        # Materialize now: if the first in-place edit forces the lazy decode,
        # PIL copies the whole image defensively (~36MB extra on a 12MP photo).
        img.load()
    except Exception:
        return None

    try:
        w, h = img.size
        if not w or not h:
            return None

        # Build ONE small rotated text tile and composite it in a staggered
        # grid straight onto the photo (in place). A full-canvas diagonal
        # overlay layer needed 100MB+ on large photos and OOM-killed the bot.
        # Modest, consistent watermark size — fonts scaling with big photos
        # cost memory and look different per photo
        font = _watermark_font(min(64, max(24, min(w, h) // 14)))
        # Measure via the font, NOT ImageDraw on the photo — Draw(img).textbbox()
        # allocated ~93MB on a 12MP photo and pushed the VM into OOM kills.
        tb = font.getbbox(WATERMARK_TEXT)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        pad = 12
        text_img = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(text_img).text(
            (pad, pad), WATERMARK_TEXT, font=font,
            fill=(255, 255, 255, 125),
            stroke_width=2, stroke_fill=(0, 0, 0, 89),
        )
        tile = text_img.rotate(30, resample=Image.BICUBIC, expand=True)
        tile_w, tile_h = tile.size
        step_x = max(int(tile_w * 1.25), 1)
        step_y = max(int(tile_h * 1.5), 1)

        row = 0
        for y in range(0, h, step_y):
            offset = (row % 2) * step_x // 2  # stagger rows like brickwork
            for x in range(-offset, w, step_x):
                dx, dy = max(0, x), y
                cw, ch = min(tile_w, w - dx), min(tile_h, h - dy)
                if cw <= 0 or ch <= 0:
                    continue
                src = tile if (cw == tile_w and ch == tile_h) else tile.crop((0, 0, cw, ch))
                if img.mode == "RGBA":
                    img.alpha_composite(src, (dx, dy))
                else:
                    img.paste(src, (dx, dy), src)  # no RGBA copy needed for plain photos
            row += 1

        buf = BytesIO()
        if fmt == "JPEG":
            if img.mode != "RGB":  # convert() copies even for same mode — avoid it
                img = img.convert("RGB")
            img.save(buf, "JPEG", quality=95)
        elif fmt == "WEBP":
            img.save(buf, "WEBP", quality=90)
        else:
            img.save(buf, "PNG")
        return buf.getvalue()
    except Exception:
        return None


async def repost_with_watermark(message):
    """Repost a photo post with watermarked images, then delete the original.

    The repost repeats the user's verbiage and @ mentions (so role pings still
    fire) and the original ping record is kept and re-pointed at the repost.
    It is sent via a webhook under the user's own name/avatar for quick
    reference; if webhooks aren't available it falls back to a bot post.

    Serialized via _WATERMARK_LOCK so overlapping multi-photo posts can't
    accumulate PIL decode buffers and OOM the VM."""
    async with _WATERMARK_LOCK:
        await _repost_with_watermark_locked(message)


async def _repost_with_watermark_locked(message):
    print(f"[watermark] processing {len(message.attachments)} attachment(s) in #{message.channel.name} from {message.author}")

    # Size guard: pass through rather than risk OOM on huge files
    total_bytes = sum(a.size or 0 for a in message.attachments)
    if total_bytes > 80 * 1024 * 1024:
        print(f"[watermark] skip: total {total_bytes // (1024*1024)}MB exceeds 80MB limit")
        return

    payloads = []  # (bytes, filename) — kept raw so a failed send can retry
    for att in message.attachments:
        if (att.size or 0) > 30 * 1024 * 1024:
            print(f"[watermark] pass through {att.filename}: {att.size // (1024*1024)}MB > 30MB")
            payloads.append((await att.read(), att.filename))
            gc.collect()  # free any intermediate buffers
            continue
        try:
            data = await att.read()
        except discord.HTTPException as e:
            print(f"[watermark] failed to read attachment {att.filename}: {e}")
            return
        is_image = (att.content_type or "").startswith("image/") or att.filename.lower().endswith(
            (".jpg", ".jpeg", ".png", ".webp", ".bmp")
        )
        if is_image:
            watermarked = watermark_bytes(data)
            if watermarked is not None:
                data = watermarked
            gc.collect()  # free PIL intermediates before next attachment
        payloads.append((data, att.filename))

    def build_files():
        return [discord.File(BytesIO(d), filename=n) for d, n in payloads]

    allowed = discord.AllowedMentions(roles=True, users=True, everyone=False)

    repost = None
    hook = await _get_watermark_webhook(message.channel)
    if hook is not None:
        content = f"{message.content}\n-# 📸 Watermarked repost" if message.content else "-# 📸 Watermarked repost"
        kwargs = {}
        if isinstance(message.channel, discord.Thread):
            kwargs["thread"] = message.channel
        try:
            repost = await hook.send(
                content,
                files=build_files(),
                username=message.author.display_name,
                avatar_url=message.author.display_avatar.url,
                allowed_mentions=allowed,
                wait=True,
                **kwargs,
            )
        except discord.HTTPException as e:
            print(f"[watermark] webhook repost failed in #{message.channel.name}: {e}")
            target = message.channel.parent if isinstance(message.channel, discord.Thread) else message.channel
            WATERMARK_WEBHOOKS.pop(target.id, None)
            repost = None

    if repost is None:
        attribution = f"-# 📸 Watermarked repost · original by {message.author.display_name}"
        content = f"{message.content}\n{attribution}" if message.content else attribution
        try:
            repost = await message.channel.send(
                content,
                files=build_files(),
                reference=message.reference,
                mention_author=False,
                allowed_mentions=allowed,
            )
        except (discord.HTTPException, discord.Forbidden) as e:
            print(f"[watermark] repost failed in #{message.channel.name}: {e}")
            return  # leave the original alone if the repost can't be sent

    try:
        await message.delete()
    except (discord.HTTPException, discord.Forbidden) as e:
        print(f"[watermark] could not delete original in #{message.channel.name}: {e}")

    # Keep ping jump-links (and ping counts) pointed at the surviving message;
    # grab the ping info first so the photo archive entry has it.
    ping_info = None
    try:
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            cursor = await db.execute(
                "SELECT store, mention_type, counts_for_grant FROM pings WHERE message_id = ? AND user_id = ? ORDER BY id DESC LIMIT 1",
                (message.id, message.author.id),
            )
            ping_info = await cursor.fetchone()
            await db.execute(
                "UPDATE pings SET message_id = ? WHERE message_id = ? AND user_id = ?",
                (repost.id, message.id, message.author.id),
            )
            await db.commit()
    except Exception:
        pass

    await log_photo_repost(message, repost, ping_info)
    payloads.clear()
    gc.collect()  # free all attachment buffers before the next message


async def _photo_log_channel(guild):
    """Staff-only channel for photo repost audit entries (created on first use)."""
    name = CONFIG.get("photo_log_channel_name", "photo-log")
    ch = discord.utils.get(guild.text_channels, name=name)
    if ch is not None:
        return ch
    try:
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
        for rid in (ADMIN_ROLE_ID, MOD_ROLE_ID, PROFESSOR_OAK_ROLE_ID):
            role = guild.get_role(rid) if rid else None
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True)
        ch = await guild.create_text_channel(name, overwrites=overwrites, reason="Photo watermark audit log")
        print(f"[watermark] created #{name} for photo audit logging")
        return ch
    except (discord.HTTPException, discord.Forbidden) as e:
        print(f"[watermark] could not create #{name}: {e}")
        return None


async def log_photo_repost(message, repost, ping_info):
    """Archive a watermarked repost to photo_log and post an audit entry.

    The original message is deleted, so this is the durable record of who
    posted what, where, and whether it counted toward their pings."""
    attachments = [
        {"filename": a.filename, "url": a.url, "size": a.size, "content_type": a.content_type}
        for a in message.attachments
    ]
    store = mention_type = None
    counts = 0
    if ping_info:
        store, mention_type = ping_info[0], ping_info[1]
        counts = int(ping_info[2] or 0)

    try:
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            await db.execute(
                "INSERT INTO photo_log (user_id, user_name, channel_id, channel_name, "
                "original_message_id, repost_message_id, content, attachments, "
                "ping_store, ping_type, counts_for_grant, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (message.author.id, str(message.author), message.channel.id,
                 getattr(message.channel, "name", ""), message.id, repost.id,
                 message.content[:2000], json.dumps(attachments),
                 store, mention_type, counts, now_iso()),
            )
            await db.commit()
    except Exception as e:
        print(f"[watermark] photo_log insert failed: {e}")

    channel = await _photo_log_channel(message.guild)
    if channel is None:
        return
    try:
        embed = discord.Embed(
            description=(message.content or "*(photo only)*")[:1500],
            color=discord.Color.blurple(),
        )
        embed.set_author(name=f"{message.author} — photo post", icon_url=message.author.display_avatar.url)
        jump = f"https://discord.com/channels/{message.guild.id}/{message.channel.id}/{repost.id}"
        embed.add_field(
            name="Where",
            value=f"#{getattr(message.channel, 'name', '?')} · [jump to repost]({jump})",
            inline=True,
        )
        embed.add_field(
            name="Ping",
            value=(f"{store or '?'}/{mention_type or '?'} · counted {'✅' if counts else '❌'}"
                   if ping_info else "no ping recorded"),
            inline=True,
        )
        if repost.attachments:
            embed.set_thumbnail(url=repost.attachments[0].url)
        embed.set_footer(text=f"original deleted · {len(message.attachments)} attachment(s) · archived to photo_log")
        embed.timestamp = datetime.now(timezone.utc)
        # Plain-text header (Discord search does NOT index embed text) so each
        # entry is findable in-channel by username, channel, or ping type
        ping_txt = f"{store or '?'}/{mention_type or '?'}" if ping_info else "no ping"
        await channel.send(
            f"📸 **{message.author}** · #{getattr(message.channel, 'name', '?')} · {ping_txt}",
            embed=embed,
        )
    except Exception as e:
        print(f"[watermark] photo_log post failed: {e}")


async def remove_hunting_noob(member):
    """Remove Hunting Noob role when user earns Hunter role."""
    noob_role = member.guild.get_role(HUNTING_NOOB_ROLE_ID)
    if noob_role and noob_role in member.roles:
        try:
            await member.remove_roles(noob_role, reason="Earned Pokemon Hunter role")
        except discord.Forbidden:
            pass


async def assign_hunting_noob(member):
    """Assign Hunting Noob role when user loses Hunter role (only if they have Pokemon Trainer role)."""
    noob_role = member.guild.get_role(HUNTING_NOOB_ROLE_ID)
    trainer_role = member.guild.get_role(POKEMON_TRAINER_ROLE_ID)
    if noob_role and noob_role not in member.roles and trainer_role and trainer_role in member.roles:
        try:
            await member.add_roles(noob_role, reason="Lost Pokemon Hunter role")
        except discord.Forbidden:
            pass


async def assign_rules_ack_roles(member) -> bool:
    """
    Rules check mark on the official rules message → Pokemon Trainer + Hunting Noob.
    Hunting Noob stays until the user earns Pokemon Hunter.
    Returns True if any role was newly assigned.
    """
    guild = member.guild
    trainer_role = guild.get_role(POKEMON_TRAINER_ROLE_ID)
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    noob_role = guild.get_role(HUNTING_NOOB_ROLE_ID)
    assigned = False

    if trainer_role and trainer_role not in member.roles:
        try:
            await member.add_roles(trainer_role, reason="Rules acknowledged (check mark)")
            assigned = True
        except discord.HTTPException as e:
            print(f"ERROR assigning Trainer to {member} ({member.id}): {e}")

    # Hunting Noob until Pokemon Hunter
    if noob_role and noob_role not in member.roles and not (hunter_role and hunter_role in member.roles):
        try:
            await member.add_roles(noob_role, reason="Rules acknowledged (check mark)")
            assigned = True
        except discord.HTTPException as e:
            print(f"ERROR assigning Hunting Noob to {member} ({member.id}): {e}")
    return assigned


async def reassert_rules_roles_later(user_id: int, delay: int):
    """Re-check a new member after `delay` seconds and repair missing starter roles.
    Guards against role writes being lost in the race with rules-gate completion."""
    await asyncio.sleep(delay)
    guild = bot.get_guild(GUILD_ID)
    if not guild:
        return
    member = guild.get_member(user_id)
    if not member:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return
    if member.bot or member.pending:
        return
    trainer_role = guild.get_role(POKEMON_TRAINER_ROLE_ID)
    noob_role = guild.get_role(HUNTING_NOOB_ROLE_ID)
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    missing = (trainer_role and trainer_role not in member.roles) or (
        noob_role and noob_role not in member.roles
        and not (hunter_role and hunter_role in member.roles)
    )
    if missing and await assign_rules_ack_roles(member):
        await log_role_grant(member.id, "grant", "rules_ack", "rules_recheck", member.id)
        print(f"Recheck: repaired missing roles for {member} ({member.id})")


@tasks.loop(seconds=60)
async def connection_watchdog():
    """Monitor Discord gateway health. Force restart if the connection is stale.

    If the gateway WebSocket dies (e.g. network blip), discord.py may fail to
    reconnect and the bot goes silent while the process stays alive. This
    watchdog detects that state and exits so Fly auto-restarts the machine."""
    try:
        if bot.is_closed():
            print("[watchdog] Bot client is closed — forcing restart")
            os._exit(1)

        ws = getattr(bot, "ws", None)
        if ws is not None and getattr(ws, "closed", False):
            print("[watchdog] Gateway WebSocket is closed — forcing restart")
            os._exit(1)

        latency = bot.latency
        if latency == float("inf"):
            print("[watchdog] Latency is infinite (no heartbeat ACK) — forcing restart")
            os._exit(1)
        if isinstance(latency, (int, float)) and latency > 120:
            print(f"[watchdog] Latency {latency:.0f}s too high (stale connection) — forcing restart")
            os._exit(1)
    except Exception as e:
        print(f"[watchdog] Error: {e}")


@connection_watchdog.before_loop
async def before_connection_watchdog():
    await bot.wait_until_ready()


@tasks.loop(minutes=10)
async def role_sweep():
    """Safety net: give Trainer + Hunting Noob to members who passed the rules gate
    but are missing them (covers write races, restarts, and lost gateway events)."""
    guild = bot.get_guild(GUILD_ID)
    if not guild:
        return
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    fixed = 0
    for member in list(guild.members):
        if member.bot or member.pending:
            continue
        if member.joined_at and member.joined_at < cutoff:
            continue
        if await assign_rules_ack_roles(member):
            await log_role_grant(member.id, "grant", "rules_ack", "sweep", member.id)
            print(f"Sweep: assigned missing roles to {member} ({member.id})")
            fixed += 1
    if fixed:
        print(f"Role sweep repaired {fixed} member(s)")


RULES_ACK_EMOJIS = {"✅", "☑️", "☑", "✔️", "✔", "white_check_mark", "heavy_check_mark", "ballot_box_with_check"}


def is_rules_ack_emoji(emoji) -> bool:
    name = getattr(emoji, "name", None) or str(emoji)
    return name in RULES_ACK_EMOJIS or str(emoji) in RULES_ACK_EMOJIS


# Distinctive text from the official Sapphire rules post in #rules-and-guidelines
RULES_MESSAGE_SIGNATURES = (
    "rules of the discord",
    "clicking the check mark",
    "clicking the checkmark",
    "pokemon trainer role",
)

_rules_msg_cache = {}  # guild_id -> (message_id, channel_id)


def _is_official_rules_message(msg) -> bool:
    low = (msg.content or "").lower()
    # Must be the real rules post (title + check-mark instruction)
    return (
        ("rules of the discord" in low or "rules and guidelines" in low)
        and ("check mark" in low or "checkmark" in low)
    )


async def resolve_rules_message(guild):
    """
    Bind to the official rules message in #rules-and-guidelines.
    Priority: env IDs → settings table → discover Sapphire's rules post → persist.
    Returns (message_id, channel_id) or (None, None).
    """
    if RULES_MESSAGE_ID:
        return RULES_MESSAGE_ID, RULES_CHANNEL_ID or None

    # Cached in-process
    cached = _rules_msg_cache.get(guild.id)
    if cached and cached[0]:
        return cached

    # Previously resolved & saved (survives restarts)
    saved_msg = await get_setting("rules_message_id")
    saved_ch = await get_setting("rules_channel_id")
    if saved_msg and str(saved_msg) not in ("0", "", "None"):
        try:
            result = (int(saved_msg), int(saved_ch) if saved_ch else None)
            _rules_msg_cache[guild.id] = result
            return result
        except (TypeError, ValueError):
            pass

    channel = None
    if RULES_CHANNEL_ID:
        channel = guild.get_channel(RULES_CHANNEL_ID)
    if not channel:
        rules_name = await get_setting("rules_channel_name") or CONFIG.get("rules_channel_name", "rules-and-guidelines")
        channel = discord.utils.get(guild.text_channels, name=rules_name)
    if not channel:
        return None, None

    result = (None, channel.id)
    try:
        async for msg in channel.history(limit=50):
            if _is_official_rules_message(msg):
                result = (msg.id, channel.id)
                break
    except (discord.Forbidden, discord.HTTPException):
        pass

    if result[0]:
        _rules_msg_cache[guild.id] = result
        await set_setting("rules_message_id", str(result[0]))
        await set_setting("rules_channel_id", str(result[1]))
    return result


async def find_rules_message(guild):
    """Back-compat wrapper around resolve_rules_message."""
    return await resolve_rules_message(guild)


def parse_message_link(link: str):
    """
    Parse https://discord.com/channels/<guild>/<channel>/<message>
    or a bare 'channel_id/message_id' / 'message_id' pair.
    Returns (channel_id, message_id) or (None, None).
    """
    if not link:
        return None, None
    link = link.strip()
    m = re.search(r'discord(?:app)?\.com/channels/\d+/(\d+)/(\d+)', link)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.fullmatch(r'(\d{15,25})[/:](\d{15,25})', link)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.fullmatch(r'(\d{15,25})', link)
    if m:
        return None, int(m.group(1))
    return None, None


def days_ago_iso(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def is_admin_or_mod(member):
    return any(r.id in (ADMIN_ROLE_ID, MOD_ROLE_ID) for r in member.roles)


def is_staff_or_oak(member):
    """Admin, Mod, or Professor Oak (review) can run staff report tools."""
    allowed = {ADMIN_ROLE_ID, MOD_ROLE_ID}
    if PROFESSOR_OAK_ROLE_ID:
        allowed.add(PROFESSOR_OAK_ROLE_ID)
    return any(r.id in allowed for r in member.roles)


def get_announcement_channel(guild):
    for ch in guild.text_channels:
        if ch.name == "poke-hunter-access":
            return ch
    return guild.get_channel(ANNOUNCEMENTS_CHANNEL_ID)


async def count_in_window(table, user_id, window_days, only_counted=False):
    cutoff = days_ago_iso(window_days)
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        if table == "pings":
            sql = f"SELECT COALESCE(SUM(ping_weight), 0) FROM {table} WHERE user_id = ? AND timestamp >= ?"
            if only_counted:
                sql += " AND counts_for_grant = 1"
        else:
            sql = f"SELECT COUNT(*) FROM {table} WHERE user_id = ? AND timestamp >= ?"
        cursor = await db.execute(sql, (user_id, cutoff))
        row = await cursor.fetchone()
        return row[0] if row else 0


async def count_total(table, user_id, only_counted=False):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        if table == "pings":
            sql = f"SELECT COALESCE(SUM(ping_weight), 0) FROM {table} WHERE user_id = ?"
            if only_counted:
                sql += " AND counts_for_grant = 1"
        else:
            sql = f"SELECT COUNT(*) FROM {table} WHERE user_id = ?"
        cursor = await db.execute(sql, (user_id,))
        row = await cursor.fetchone()
        return row[0] if row else 0


QUESTION_STARTERS = (
    "anyone", "anybody", "has anyone", "is there", "is it", "are there",
    "did anyone", "does anyone", "who's", "whos", "where is", "when is",
    "what time", "how many", "why is", "can someone", "would someone",
)


def _strip_mentions_for_body(content):
    c = content or ""
    c = re.sub(r'<@!?\d+>', ' ', c)
    c = re.sub(r'<@&\d+>', ' ', c)
    c = re.sub(r'<a?:\w+:\d+>', ' ', c)
    c = re.sub(r'https?://\S+', ' ', c)
    c = re.sub(r'@(location|oos|other)\s*', ' ', c, flags=re.I)
    return re.sub(r'\s+', ' ', c).strip()


def validate_ping(message, store, has_store_role, has_other_tag):
    """
    Official rules (staff announcements):
    - Real store role ping OR @Other + store details
    - Meaningful body (location / stock) OR a photo (photo is the report)
    - Unique message_id (caller enforces)
    - Trainers in #open-hunting must include a photo
    Returns (counts_for_grant, reject_reason)
    """
    content = message.content or ""
    body = _strip_mentions_for_body(content)
    channel_name = getattr(message.channel, "name", "") or ""
    has_photo = bool(message.attachments)

    # Official format: store role + details
    if has_store_role:
        # Photo + store role is a valid report (common: @Target + shelf pic, no caption).
        if has_photo:
            if body.endswith("?") and len(body) < 40:
                return False, "question"
            return True, None
        # body is message text after stripping mentions/links.
        # Short place names are OK ("Watauga", "NRH", "121") — that's the location line.
        if not body:
            return False, "empty_report"
        if len(body) < 2:
            return False, "empty_report"
        if body.lower().replace(" ", "-") in {s.lower() for s in CONFIG.get("store_channels", [])}:
            return False, "store_name_only"
        if body.lower() in {s.lower() for s in CONFIG.get("store_channels", [])}:
            return False, "store_name_only"
        if body.endswith("?") and len(body) < 40:
            return False, "question"
        low = body.lower()
        if any(low.startswith(q) for q in QUESTION_STARTERS) and "?" in body:
            return False, "question"
        if re.fullmatch(r'https?://\S+', content.strip() or ""):
            return False, "link_only"
        return True, None

    # @Other with store spelled out + details (or photo)
    if has_other_tag and store:
        if has_photo:
            return True, None
        if len(body) < 8:
            return False, "empty_report"
        return True, None

    # Everything else (bare store words, abbreviations, chat) does NOT count
    return False, "no_store_role"


def extract_location_from_text(content):
    """Extract location words from a ping message."""
    if not content:
        return None
    c = content.lower()
    # Strip Discord mentions: <@!123>, <@&123>, <@123>
    c = re.sub(r'<@!?\d+>', ' ', c)
    c = re.sub(r'<@&\d+>', ' ', c)
    # Strip @location/@oos prefix
    c = re.sub(r'@(location|oos)\s*', ' ', c)
    # Remove store names
    store_list = CONFIG.get("store_channels", [])
    for store in store_list:
        c = c.replace(store, ' ').replace(store.replace('-', ' '), ' ')
    # Remove abbreviations
    for abbr in STORE_ABBREVIATIONS:
        c = c.replace(abbr, ' ')
    # Clean common words
    stop_words = [
        'at', 'on', 'in', 'the', 'has', 'have', 'stock', 'restock', 'found',
        'just', 'got', 'etb', 'etbs', 'blisters', 'pc', 'exclusive', 'tin',
        'tins', 'box', 'boxes', 'packs', 'collection', 'nothing', 'yet',
        'fresh', 'drop', 'hits', 'hit', 'securing', 'secured', 'available',
        'left', 'only', 'none', 'empty', 'cleared', 'wiped', 'asking',
        'price', 'sell', 'selling', 'trade', 'want', 'oos', 'location',
        'pokémon', 'pokemon', 'is', 'stocking', 'stock', 'no', 'not',
        'but', 'and', 'or', 'with', 'for', 'to', 'of', 'it', 'be',
        'supposedly', 'outside', 'waiting', 'people', 'line', 'about',
        'drove', 'asking', 'deep', 'back', 'front'
    ]
    for w in stop_words:
        c = re.sub(r'\b' + re.escape(w) + r'\b', ' ', c)
    # Remove non-alpha characters
    c = re.sub(r'[^\w\s]', ' ', c).strip()
    c = re.sub(r'\s+', ' ', c).strip()
    # Take only first few words as location (max 2 words)
    words = c.split()[:2]
    return ' '.join(words) if words else None


def parse_mentioned_stores(message):
    store_mentions = []
    for role in message.role_mentions:
        name_lower = role.name.lower()
        if name_lower in ("location", "oos"):
            for channel in CONFIG.get("store_channels", []):
                if message.channel.name == channel or message.channel.name in CONFIG.get("store_channels", []):
                    store_mentions.append({
                        "role_type": name_lower,
                        "channel": message.channel.name,
                        "store": message.channel.name
                    })
                    break
            if not store_mentions:
                store_mentions.append({
                    "role_type": name_lower,
                    "channel": message.channel.name,
                    "store": message.channel.name
                })
    return store_mentions


STORE_ABBREVIATIONS = {
    "dg": "dollar-tree-dollar-general-family-dollar",
    "dt": "dollar-tree-dollar-general-family-dollar",
    "fd": "dollar-tree-dollar-general-family-dollar",
    "dollar general": "dollar-tree-dollar-general-family-dollar",
    "dollar-general": "dollar-tree-dollar-general-family-dollar",
    "dollar tree": "dollar-tree-dollar-general-family-dollar",
    "dollar-tree": "dollar-tree-dollar-general-family-dollar",
    "family dollar": "dollar-tree-dollar-general-family-dollar",
    "family-dollar": "dollar-tree-dollar-general-family-dollar",
    "familydollar": "dollar-tree-dollar-general-family-dollar",
    "familydollars": "dollar-tree-dollar-general-family-dollar",
    "@familydollar": "dollar-tree-dollar-general-family-dollar",
    "@familydollars": "dollar-tree-dollar-general-family-dollar",
    "@dollar general": "dollar-tree-dollar-general-family-dollar",
    "@dollar tree": "dollar-tree-dollar-general-family-dollar",
    "@dollar-general": "dollar-tree-dollar-general-family-dollar",
    "@dollar-tree": "dollar-tree-dollar-general-family-dollar",
    "@dollargeneral": "dollar-tree-dollar-general-family-dollar",
    "@dollartree": "dollar-tree-dollar-general-family-dollar",
    "ace": "others",
    "ace hardware": "others",
    "bn": "barnes-and-noble",
    "b&n": "barnes-and-noble",
    "barnes noble": "barnes-and-noble",
    "barnesandnoble": "barnes-and-noble",
    "@barnesandnoble": "barnes-and-noble",
    "bb": "best-buy",
    "bestbuy": "best-buy",
    "@bestbuy": "best-buy",
    "gs": "gamestop",
    "@gamestop": "gamestop",
    "mc": "micro-center",
    "microcenter": "micro-center",
    "@microcenter": "micro-center",
    "sam": "sam's-costco",
    "costco": "sam's-costco",
    "sams": "sam's-costco",
    "sam's": "sam's-costco",
    "@sams": "sam's-costco",
    "@costco": "sam's-costco",
    "wc": "walgreens-cvs",
    "wag": "walgreens-cvs",
    "walgreens": "walgreens-cvs",
    "cvs": "walgreens-cvs",
    "@walgreens": "walgreens-cvs",
    "@cvs": "walgreens-cvs",
    "pc": "pokemon-center",
    "pk": "pokemon-center",
    "pokemoncenter": "pokemon-center",
    "@pokemoncenter": "pokemon-center",
    "km": "kroger",
    "@kroger": "kroger",
    "@walmart": "walmart",
    "@target": "target",
    "@aldi": "aldi",
    "@academy": "academy",
    "@amazon": "amazon",
    "@mitsuwa": "mitsuwa",
    "@scheels": "scheels",
    "@gamestop": "gamestop",
    # Server store role names that don't normalize to store_channels keys
    "barnes": "barnes-and-noble",
    "barnes & noble": "barnes-and-noble",
    "bjs": "bjs-wholesale",
    "bj's": "bjs-wholesale",
    "bjs wholesale": "bjs-wholesale",
    "bj's wholesale": "bjs-wholesale",
    "bjswholesale": "bjs-wholesale",
    "@bjs": "bjs-wholesale",
    "@bjswholesale": "bjs-wholesale",
    "samsclub": "sam's-costco",
    "sams club": "sam's-costco",
    "sam's club": "sam's-costco",
    # Store roles without a dedicated store channel → others bucket (like Ace Hardware)
    "5below": "others",
    "five below": "others",
    "dickssg": "others",
    "dicks sporting goods": "others",
    "heb": "others",
    "h-e-b": "others",
    "localcardstore": "others",
    "lcs": "others",
    "popshelf": "others",
    "pop shelf": "others",
    "qt": "others",
    "quiktrip": "others",
}

# Location aliases — vague location words that map to a specific store
LOCATION_WORDS = [
    "alliance", "glade", "custer", "watauga", "beach", "carroll",
    "lakewood", "richardson", "plano", "mesa", "hulen", "west7th",
    "sunset", "highland", "park", "lake", "north", "south", "east", "west",
    "keller", "grapevine", "flower", "mound", "hurst", "bedford", "euless",
    "arlington", "mansfield", "cedar", "hill", "duncan", "denton",
    # common hunt spots (so predict groups them as one place)
    "eastchase", "east", "chase", "nrh", "saginaw", "arbrook", "alta", "mere",
    "overton", "precinct", "macarthur", "colony", "lewisville", "irving",
    "garland", "mesquite", "rockwall", "rowlett", "frisco", "mckinney",
    "burleson", "crowley", "azle", "haslet", "white", "settlement", "berry",
    "firewheel", "i30", "i20", "121", "360", "287", "183", "161",
]

# Explicit place aliases → one canonical label
LOCATION_ALIASES = {
    "eastchase": ["eastchase", "east chase", "east-chase", "east chase pkwy"],
    "alta mere": ["alta mere", "altamere", "alta", "mere"],
    "lake worth": ["lake worth", "lakeworth", "lw"],
    "nrh": ["nrh", "north richland", "north richland hills"],
    "cedar hill": ["cedar hill", "cedarhill"],
    "flower mound": ["flower mound", "flowermound"],
    "north tarrant": ["north tarrant", "n tarrant", "n. tarrant", "tarrant", "n tarrant davis", "davis"],
    "white settlement": ["white settlement", "white settlment", "white"],
    "beach": ["beach", "n beach", "north beach", "beach st", "beach street"],
    "alliance": ["alliance"],
    "watauga": ["watauga"],
    "hurst": ["hurst"],
    "mansfield": ["mansfield"],
    "grapevine": ["grapevine"],
    "glade": ["glade"],
    "overton": ["overton"],
    "saginaw": ["saginaw"],
    "arbrook": ["arbrook"],
    "carroll": ["carroll"],
    "precinct": ["precinct"],
    "mesquite": ["mesquite"],
    "garland": ["garland"],
    "macarthur": ["macarthur"],
    "colony": ["colony", "lewisville"],
}


def location_search_terms(location: str):
    """Expand a filter (lw, n tarrant) into SQL LIKE terms (lake worth, lakeworth, …)."""
    if not location:
        return []
    fl = location.lower().strip()
    terms = {fl}
    flat = re.sub(r'[^a-z0-9]+', '', fl)
    for canon, alts in LOCATION_ALIASES.items():
        canon_flat = re.sub(r'[^a-z0-9]+', '', canon)
        if fl in alts or flat == canon_flat or flat in {re.sub(r'[^a-z0-9]+', '', a) for a in alts}:
            terms.add(canon)
            terms.update(alts)
    return sorted(terms)


def resolve_location_label(location: str) -> str:
    """User filter → pretty place name (lw → Lake Worth, n tarrant → North Tarrant)."""
    if not location:
        return "General"
    fl = location.lower().strip()
    fl_flat = re.sub(r'[^a-z0-9]+', '', fl)
    for canon, alts in LOCATION_ALIASES.items():
        canon_flat = re.sub(r'[^a-z0-9]+', '', canon)
        if fl == canon or fl in alts or fl_flat == canon_flat:
            return canon.title()
        for a in alts:
            if fl_flat == re.sub(r'[^a-z0-9]+', '', a):
                return canon.title()
    return location.replace('-', ' ').title()


def canonical_location(stored_loc=None, content=None, filter_loc=None):
    """Collapse location variants (Eastchase Magic / 17 Eastchase) into one place name."""
    text = f"{stored_loc or ''} {content or ''}".lower()
    flat = re.sub(r'[^a-z0-9]+', ' ', text)
    if filter_loc:
        label = resolve_location_label(filter_loc)
        fl = filter_loc.lower().strip()
        fl_flat = re.sub(r'[^a-z0-9]+', '', fl)
        label_flat = re.sub(r'[^a-z0-9]+', '', label)
        # any mention of the requested place (or its aliases) rolls into that bucket
        if fl_flat and fl_flat in re.sub(r'[^a-z0-9]+', '', flat):
            return label
        if label_flat and label_flat in re.sub(r'[^a-z0-9]+', '', flat):
            return label
        for a in location_search_terms(filter_loc):
            if re.sub(r'[^a-z0-9]+', '', a) in re.sub(r'[^a-z0-9]+', '', flat):
                return label
        if not text.strip() or text.strip() == '':
            return label  # empty sample text + filter → the filter itself
    # alias table
    for canon, alts in LOCATION_ALIASES.items():
        for a in alts:
            if re.search(rf'\b{re.escape(a)}\b', flat):
                return canon.title()
    # known location words (prefer 2-word phrases like cedar hill)
    words = flat.split()
    if not words:
        return "General"
    for phrase in ("cedar hill", "lake worth", "flower mound", "white settlement", "alta mere", "east chase", "north tarrant"):
        if phrase in flat:
            return phrase.title()
    for w in words:
        if w in LOCATION_WORDS and w not in {
            "east", "west", "north", "south", "park", "lake", "hill", "mere", "chase", "white"
        }:
            return w.title()
    # fallback: first 2 words of stored location, else General
    s = (stored_loc or "").strip()
    if s:
        parts = s.split()[:2]
        return " ".join(parts).title()
    return "General"


def _norm_store_key(name):
    """Normalize store/role names: 'Best Buy' / 'BestBuy' / 'best-buy' → 'bestbuy'."""
    return re.sub(r'[^a-z0-9]', '', (name or "").lower())


def match_store_role_name(role_name):
    """Map a Discord role name to a store_channels key, or None."""
    store_list = CONFIG.get("store_channels", [])
    if not role_name:
        return None
    rn = role_name.lower().strip()
    key = rn.replace(" ", "-")
    if rn in store_list or key in store_list:
        return key if key in store_list else rn
    # BestBuy / Best Buy / best.buy all match best-buy
    rn_norm = _norm_store_key(rn)
    for store in store_list:
        if _norm_store_key(store) == rn_norm:
            return store
    # Abbreviation-style role names (BestBuy, GameStop, MicroCenter…)
    for abbr, store in STORE_ABBREVIATIONS.items():
        if _norm_store_key(abbr) == rn_norm:
            return store
    return None


def extract_store_from_text(message):
    """
    Official rule: ping the STORE role (or @Other + store details).
    Does NOT count bare store words, abbreviations, or chat mentioning stores.
    """
    store_mentions = []
    content_lower = (message.content or "").lower()
    store_list = CONFIG.get("store_channels", [])
    has_other_tag = bool(re.search(r'@other\b', content_lower)) or any(
        (r.name or "").lower() == "other" for r in message.role_mentions
    )

    # 1) Real store role mentions — the official format
    store_role_pings = []
    for role in message.role_mentions:
        matched = match_store_role_name(role.name)
        if matched:
            store_role_pings.append(matched)

    if store_role_pings:
        for store in store_role_pings:
            store_mentions.append({
                "role_type": "location",
                "channel": message.channel.name,
                "store": store,
                "has_store_role": True,
                "has_other_tag": False,
            })
        return store_mentions

    # 2) @Other (role or text) + a known store spelled in the body
    if has_other_tag:
        for store in store_list:
            spaced = store.replace("-", " ")
            if f"@{store}" in content_lower or f"@{spaced}" in content_lower:
                continue  # text @store alone is not enough
            if store in content_lower or spaced in content_lower:
                store_mentions.append({
                    "role_type": "location",
                    "channel": message.channel.name,
                    "store": store,
                    "has_store_role": False,
                    "has_other_tag": True,
                })
                break

    # Abbreviations / bare names / @location text intentionally NOT counted
    return store_mentions


import hashlib

async def log_ping(user_id, channel_id, store, mention_type, content=None, location=None, message_id=None,
                   channel_name=None, has_photo=False, counts_for_grant=True, reject_reason=None, added_by=None,
                   ping_weight=1.0):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        if message_id:
            cursor = await db.execute(
                "SELECT id FROM pings WHERE message_id = ? AND user_id = ?", (message_id, user_id)
            )
            if await cursor.fetchone():
                return None  # already logged this Discord message
        cursor = await db.execute(
            "INSERT INTO pings (user_id, channel_id, store, mention_type, timestamp, message_content, location, message_id, channel_name, has_photo, counts_for_grant, reject_reason, added_by, ping_weight) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, channel_id, store, mention_type, now_iso(), content, location, message_id,
             channel_name, 1 if has_photo else 0, 1 if counts_for_grant else 0, reject_reason, added_by, ping_weight)
        )
        ping_id = cursor.lastrowid
        await db.commit()
        return ping_id


async def log_media(user_id, channel_id, attachment=None):
    img_hash = None
    if attachment:
        try:
            # Generate MD5 hash of attachment bytes to detect duplicate image uploads
            data = await attachment.read()
            img_hash = hashlib.md5(data).hexdigest()
        except Exception:
            pass

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        if img_hash:
            # Check if this exact image hash was already logged by this user (or any user) in recent history
            cursor = await db.execute(
                "SELECT id FROM media WHERE image_hash = ?", (img_hash,)
            )
            if await cursor.fetchone():
                return False  # Duplicate image detected, ignore

        await db.execute(
            "INSERT INTO media (user_id, channel_id, timestamp, image_hash) VALUES (?, ?, ?, ?)",
            (user_id, channel_id, now_iso(), img_hash)
        )
        await db.commit()
        return True


async def log_chat(user_id, channel_id, content=""):
    if not content:
        return False

    clean_content = content.strip()
    
    # Requirement: 15+ character minimum for chat tracking
    if len(clean_content) < 15:
        return False

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        # Anti-Spam: Check if user sent the EXACT same message content in the last 24 hours
        cutoff = days_ago_iso(1)
        cursor = await db.execute(
            "SELECT id FROM chat WHERE user_id = ? AND message_content = ? AND timestamp >= ?",
            (user_id, clean_content[:500], cutoff)
        )
        if await cursor.fetchone():
            return False  # Duplicate message detected, ignore

        await db.execute(
            "INSERT INTO chat (user_id, channel_id, timestamp, message_content) VALUES (?, ?, ?, ?)",
            (user_id, channel_id, now_iso(), clean_content[:500])
        )
        await db.commit()
        return True


# ─── Access Engine ───────────────────────────────────────────────────────────

async def check_grant_access(user_id, guild):
    """Only GRANT access when ping threshold is reached. Never revoke on message."""
    member = guild.get_member(user_id)
    if not member:
        return

    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        return

    if hunter_role in member.roles:
        return

    total_pings = await count_total("pings", user_id, only_counted=True)
    required = int(await get_setting("pings_to_gain"))
    chat_count = await count_total("chat", user_id)
    chat_required = int(await get_setting("messages_to_gain"))
    if total_pings >= required or chat_count >= chat_required:
        await member.add_roles(hunter_role, reason="Reached ping/chat threshold")
        await record_hunter_role_earned(user_id, "threshold")
        await log_role_grant(user_id, "grant", f"{fmt_pings(total_pings)}/{required} pings · {chat_count}/{chat_required} chats", "threshold", None, total_pings)
        await remove_hunting_noob(member)
        channel = get_announcement_channel(guild)
        if channel:
            try:
                await channel.send(
                    f"🎉 {member.mention} has earned the **Pokemon Hunter** role! "
                    f"You now have access to all store channels."
                )
            except discord.Forbidden:
                pass


async def check_access(user_id, guild):
    """Full check — used only by daily maintenance task."""
    member = guild.get_member(user_id)
    if not member:
        return

    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        return

    if hunter_role in member.roles:
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            cursor = await db.execute(
                "SELECT user_id FROM whitelist WHERE user_id = ?", (user_id,)
            )
            if await cursor.fetchone():
                return

        # Don't revoke until user has had the role for the full maintenance window.
        # If there's no record (role granted outside the bot, e.g. MEE6/manual), treat the
        # user as newly earned so they always get the full grace period before removal.
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            cursor = await db.execute(
                "SELECT earned_at FROM hunter_role_earned WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()
            if not row:
                await db.execute(
                    "INSERT OR REPLACE INTO hunter_role_earned (user_id, earned_at, grant_reason) VALUES (?, ?, ?)",
                    (user_id, now_iso(), "grace_external")
                )
                await db.commit()
                return  # give them the full grace period
            earned_at = datetime.fromisoformat(row[0])
            window = int(await get_setting("maintenance_window_days"))
            if datetime.now(timezone.utc) < earned_at + timedelta(days=window):
                return

        window = int(await get_setting("maintenance_window_days"))
        # Official rules: only counted pings (store role / @Other + report) satisfy maintain
        pings = await count_in_window("pings", user_id, window, only_counted=True)
        media_count = await count_in_window("media", user_id, window)
        chat_count = await count_in_window("chat", user_id, int(await get_setting("chat_window_days")))

        min_pings = int(await get_setting("pings_to_maintain"))
        min_media = int(await get_setting("media_to_maintain"))
        min_chat = int(await get_setting("chat_to_maintain"))

        if pings >= min_pings or media_count >= min_media or chat_count >= min_chat:
            return

        await member.remove_roles(hunter_role, reason="Failed activity maintenance")
        await assign_hunting_noob(member)
        await log_role_grant(user_id, "revoke", f"failed maintenance pings={fmt_pings(pings)} media={media_count} chat={chat_count}", "maintenance", None, pings)
        channel = get_announcement_channel(guild)
        if channel:
            try:
                await channel.send(
                    f"⚠️ {member.mention} has lost the **Pokemon Hunter** role due to inactivity. "
                    f"You need to keep posting pings to maintain access."
                )
            except discord.Forbidden:
                pass
    else:
        total_pings = await count_total("pings", user_id, only_counted=True)
        required = int(await get_setting("pings_to_gain"))
        chat_count = await count_total("chat", user_id)
        chat_required = int(await get_setting("messages_to_gain"))
        if total_pings >= required or chat_count >= chat_required:
            await member.add_roles(hunter_role, reason="Reached ping/chat threshold")
            await record_hunter_role_earned(user_id, "threshold")
            await log_role_grant(user_id, "grant", f"{fmt_pings(total_pings)}/{required} pings · {chat_count}/{chat_required} chats", "threshold", None, total_pings)
            await remove_hunting_noob(member)
            channel = get_announcement_channel(guild)
            if channel:
                try:
                    await channel.send(
                        f"🎉 {member.mention} has earned the **Pokemon Hunter** role! "
                        f"You now have access to all store channels."
                    )
                except discord.Forbidden:
                    pass


# ─── Events ──────────────────────────────────────────────────────────────────

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print(f"Guild: {bot.guilds[0].name if bot.guilds else 'No guild'}")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} slash commands")
    except Exception as e:
        print(f"Failed to sync slash commands: {e}")

    # Record bot start time (only set once, never overwritten)
    existing_start = await get_setting("bot_start_time")
    if not existing_start:
        await set_setting("bot_start_time", datetime.now(timezone.utc).isoformat())

    if not daily_maintenance.is_running():
        daily_maintenance.start()

    # Safety net: repairs any recent member missing Trainer/Hunting Noob
    if not role_sweep.is_running():
        role_sweep.start()

    # Watchdog: auto-restarts if the Discord gateway connection goes stale
    if not connection_watchdog.is_running():
        connection_watchdog.start()

    # Bind to the official rules message so check-mark → Hunting Noob works
    if bot.guilds:
        rules_msg_id, rules_channel_id = await resolve_rules_message(bot.guilds[0])
        if rules_msg_id:
            print(f"Rules message bound: channel={rules_channel_id} message={rules_msg_id}")
        else:
            print("WARNING: rules message not found — run !setrules with the message link")

    # One-time startup access sync: grant Hunter to anyone who qualifies but
    # missed the role (e.g. chat-based gaining added after their messages).
    global _startup_sync_done
    if not _startup_sync_done and bot.guilds:
        _startup_sync_done = True
        bot.loop.create_task(_startup_access_sync(bot.guilds[0]))


_startup_sync_done = False


async def _startup_access_sync(guild):
    """Grant Hunter to qualifying members who don't have it yet (runs once)."""
    await asyncio.sleep(5)  # let member cache settle
    granted = 0
    for member in guild.members:
        if member.bot:
            continue
        try:
            hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
            if not hunter_role or hunter_role in member.roles:
                continue
            total_pings = await count_total("pings", member.id, only_counted=True)
            chat_count = await count_total("chat", member.id)
            required = int(await get_setting("pings_to_gain"))
            chat_required = int(await get_setting("messages_to_gain"))
            if total_pings >= required or chat_count >= chat_required:
                await member.add_roles(hunter_role, reason="Startup access sync")
                await record_hunter_role_earned(member.id, "startup_sync")
                await log_role_grant(member.id, "grant", f"{fmt_pings(total_pings)}/{required} pings · {chat_count}/{chat_required} chats", "startup_sync", None, total_pings)
                await remove_hunting_noob(member)
                granted += 1
        except Exception:
            pass
    if granted:
        print(f"[startup_sync] Granted Hunter role to {granted} member(s)")


@bot.event
async def on_member_join(member):
    if member.bot:
        return
    # Role writes made while a member is still pending (rules gate not yet passed)
    # can be silently washed out when they complete screening. Defer all role
    # assignment to the rules-gate handler in on_member_update for pending members.
    if member.pending:
        print(f"Member {member} ({member.id}) joined pending — deferring roles to rules gate")
        return

    if MEE6_SILVER_ROLE_ID:
        silver_role = member.guild.get_role(MEE6_SILVER_ROLE_ID)
        hunter_role = member.guild.get_role(POKEMON_HUNTER_ROLE_ID)
        if silver_role and hunter_role and silver_role in member.roles:
            try:
                await member.add_roles(hunter_role, reason="MEE6 Silver+ head start")
                await record_hunter_role_earned(member.id, "mee6_silver")
                await log_role_grant(member.id, "grant", "MEE6 Silver+ head start", "mee6_silver")
                await remove_hunting_noob(member)
                channel = get_announcement_channel(member.guild)
                if channel:
                    await channel.send(
                        f"🌟 Welcome {member.mention}! You have the MEE6 Silver role, "
                        f"so you've been granted **Pokemon Hunter** access right away."
                    )
            except discord.Forbidden:
                pass

    trainer_role = member.guild.get_role(POKEMON_TRAINER_ROLE_ID)
    if trainer_role:
        try:
            await member.add_roles(trainer_role, reason="Auto-assign Trainer on join")
        except discord.Forbidden:
            pass
        # Auto-assign Hunting Noob to new Trainers (unless they already have Hunter)
        hunter_role = member.guild.get_role(POKEMON_HUNTER_ROLE_ID)
        noob_role = member.guild.get_role(HUNTING_NOOB_ROLE_ID)
        if noob_role and not (hunter_role and hunter_role in member.roles):
            try:
                await member.add_roles(noob_role, reason="New member with Pokemon Trainer role")
            except discord.Forbidden:
                pass


@bot.event
async def on_member_update(before, after):
    """Keep Hunting Noob in sync whenever Pokemon Hunter changes for ANY reason
    (maintenance revoke, admin edit, other bots): loss → Hunting Noob, gain → remove it."""
    if after.bot:
        return

    # ── Rules gate (membership screening) passed = rules acknowledged ──
    # Same effect as reacting to the official rules post: Trainer + Hunting Noob.
    if before.pending and not after.pending:
        try:
            if await assign_rules_ack_roles(after):
                await log_role_grant(after.id, "grant", "rules_ack", "rules_gate", after.id)
                print(f"Rules gate passed: assigned roles to {after} ({after.id})")
        except discord.HTTPException as e:
            print(f"ERROR assigning roles after rules gate for {after.id}: {e}")
        # Re-assert shortly after: role writes made in the same second as the gate
        # flip can race screening completion and be washed out (see changelog).
        asyncio.create_task(reassert_rules_roles_later(after.id, 90))

    hunter_role = after.guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        return
    had_hunter = hunter_role in before.roles
    has_hunter = hunter_role in after.roles
    if had_hunter and not has_hunter:
        await assign_hunting_noob(after)
    elif has_hunter and not had_hunter:
        await remove_hunting_noob(after)


@bot.event
async def on_message(message):
    # Check for MEE6 achievement announcements (Gold/Diamond)
    if message.author.bot and message.author.name == "MEE6":
        content = message.content.lower()
        if "(gold)" in content or "(diamond)" in content:
            if message.mentions:
                guild = message.guild
                hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
                if hunter_role:
                    for user in message.mentions:
                        member = guild.get_member(user.id)
                        if member and hunter_role not in member.roles:
                            try:
                                await member.add_roles(hunter_role, reason="MEE6 Gold/Diamond achievement")
                                await record_hunter_role_earned(member.id, "mee6_gold_diamond")
                                await log_role_grant(member.id, "grant", "MEE6 Gold/Diamond achievement", "mee6_gold_diamond")
                                await remove_hunting_noob(member)
                                # Post to #poke-hunter-access
                                for ch in guild.text_channels:
                                    if ch.name == "poke-hunter-access":
                                        await ch.send(
                                            f"🏆 {member.mention} earned a MEE6 Gold/Diamond achievement and has been granted **Pokemon Hunter** access!"
                                        )
                                        break
                            except discord.Forbidden:
                                pass
        return

    if message.author.bot:
        return
    if message.webhook_id:  # webhook posts (including our own watermark reposts)
        return
    if not message.guild:
        return

    await upsert_user_activity(message.author.id)

    await bot.process_commands(message)

    channel_id = message.channel.id
    user_id = message.author.id

    # Track pings in all channels except server-announcements, get-roles, and general-chat (max 1 ping per message)
    if message.channel.id not in (ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID) and message.channel.name != "general-chat":
        ch_name = getattr(message.channel, "name", "") or ""
        half_channels = [c.lower() for c in CONFIG.get("half_ping_channels", [])]
        is_half_channel = ch_name.lower() in half_channels

        if is_half_channel and message.attachments:
            # Half-ping channels: photo + text = 0.5 ping (no store mention needed)
            body = _strip_mentions_for_body(message.content)
            if body and len(body) >= 2:
                pw = ping_weight_for_channel(ch_name)
                await log_ping(
                    user_id, channel_id, "photo_post", "photo",
                    message.content[:500], None, message.id,
                    channel_name=ch_name,
                    has_photo=True,
                    counts_for_grant=True,
                    reject_reason=None,
                    ping_weight=pw,
                )
                if pw > 0:
                    await check_grant_access(user_id, message.guild)
        else:
            store_mentions = extract_store_from_text(message)
            if store_mentions:
                mention = store_mentions[0]
                counts, reject = validate_ping(
                    message,
                    mention["store"],
                    mention.get("has_store_role", False),
                    mention.get("has_other_tag", False),
                )
                # Official rule: Trainers (non-Hunters) must include a photo in #open-hunting.
                # Hunters may text-report there without a photo.
                if counts and message.channel.name == "open-hunting":
                    hunter_role = message.guild.get_role(POKEMON_HUNTER_ROLE_ID) if message.guild else None
                    is_hunter = bool(hunter_role and hunter_role in message.author.roles)
                    if not is_hunter and not message.attachments:
                        counts, reject = False, "no_photo"
                loc = extract_location_from_text(message.content)
                pw = ping_weight_for_channel(getattr(message.channel, "name", None))
                await log_ping(
                    user_id, channel_id, mention["store"], mention["role_type"],
                    message.content[:500], loc, message.id,
                    channel_name=getattr(message.channel, "name", None),
                    has_photo=bool(message.attachments),
                    counts_for_grant=counts,
                    reject_reason=reject,
                    ping_weight=pw,
                )
                if counts:
                    await check_grant_access(user_id, message.guild)

    # Track media (attachments) only in media channels
    media_channels = CONFIG.get("media_channels", [])
    if message.channel.name in media_channels:
        if message.attachments:
            for attachment in message.attachments:
                logged = await log_media(user_id, channel_id, attachment)
                if logged:
                    await check_grant_access(user_id, message.guild)

    # Track chat messages in all channels except server-announcements and get-roles
    if message.channel.id not in (ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID):
        logged_chat = await log_chat(user_id, channel_id, message.content)
        if logged_chat:
            await check_grant_access(user_id, message.guild)

    # Watermark channels: repost photo posts with watermarked images (original is
    # deleted so only the protected copy survives). Ping tracking above already
    # credited the author before the swap.
    if message.attachments and is_watermark_channel(message.channel):
        try:
            await repost_with_watermark(message)
        except Exception as e:
            print(f"[watermark] unexpected error in #{message.channel.name}: {e}")


@bot.event
async def on_raw_reaction_add(payload):
    """Rules check mark → Trainer + Hunting Noob. ❌ (Admin/Mod) flags fake pings."""
    if payload.user_id == (bot.user.id if bot.user else None):
        return

    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return

    # payload.member is populated for reaction events — reliable for brand-new
    # members that may not be in the cache yet. Fetch as a last resort.
    user = payload.member or guild.get_member(payload.user_id)
    if not user:
        try:
            user = await guild.fetch_member(payload.user_id)
        except discord.HTTPException:
            return
    if user.bot:
        return

    await upsert_user_activity(payload.user_id)

    # ── Rules acknowledgment (ANY reaction on the official rules message) ──
    # Users react with ✅ / ❤️ / 🫡 etc. on the pinned access post — all count.
    rules_msg_id, rules_channel_id = await resolve_rules_message(guild)
    if rules_msg_id and payload.message_id == rules_msg_id:
        if not rules_channel_id or payload.channel_id == rules_channel_id:
            try:
                if await assign_rules_ack_roles(user):
                    await log_role_grant(user.id, "grant", "rules_ack", "rules_ack", user.id)
            except discord.Forbidden:
                pass
        return

    # Non-rules check marks do nothing; ❌ continues to fake-ping flag
    if is_rules_ack_emoji(payload.emoji):
        return

    # ── Fake-ping flag (❌) ─────────────────────────────────────────────────
    if str(payload.emoji) != "❌":
        return

    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return

    user = guild.get_member(payload.user_id)
    if not user or user.bot:
        return

    # Only Admins and Mods can flag fake pings
    is_authorized = is_admin_or_mod(user)
    if not is_authorized:
        return

    channel = guild.get_channel(payload.channel_id)
    if not channel:
        return

    try:
        message = await channel.fetch_message(payload.message_id)
    except Exception:
        return

    if message.author.bot:
        return

    # Check if this message contained a recorded ping in SQLite
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT id, user_id FROM pings WHERE channel_id = ? AND timestamp LIKE ?",
            (channel.id, f"{message.created_at.strftime('%Y-%m-%d')}%")
        )
        ping_rows = await cursor.fetchall()
        
        # Match ping content if possible
        matched_ping = None
        for pid, p_uid in ping_rows:
            if p_uid == message.author.id:
                matched_ping = (pid, p_uid)
                break

        if matched_ping:
            ping_id, author_id = matched_ping
            # Check if already flagged
            c_check = await db.execute("SELECT id FROM flagged_pings WHERE ping_id = ?", (ping_id,))
            if await c_check.fetchone():
                return  # Already flagged

            # Record flag
            await db.execute(
                "INSERT INTO flagged_pings (ping_id, reported_by, user_id, reason, timestamp) VALUES (?, ?, ?, ?, ?)",
                (ping_id, user.id, author_id, "Reaction ❌ flag", now_iso())
            )
            # Remove original ping from table
            await db.execute("DELETE FROM pings WHERE id = ?", (ping_id,))
            # Deduct double points (Insert penalty dummy ping or remove extra ping)
            # To deduct double ping points (-2 pings penalty): delete 1 extra ping if exists
            await db.execute(
                "DELETE FROM pings WHERE id IN (SELECT id FROM pings WHERE user_id = ? ORDER BY id DESC LIMIT 1)",
                (author_id,)
            )
            await db.commit()

            flag_channel = get_announcement_channel(guild)
            if flag_channel:
                try:
                    await flag_channel.send(
                        f"❌ **Ping Flagged & Removed:** {user.mention} flagged a suspicious ping by {message.author.mention} in {channel.mention}. "
                        f"Double ping points (-2) deducted as a penalty."
                    )
                except discord.Forbidden:
                    pass


# ─── Maintenance Task ────────────────────────────────────────────────────────

@tasks.loop(hours=24)
async def daily_maintenance():
    guild = bot.guilds[0] if bot.guilds else None
    if not guild:
        return

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT DISTINCT user_id FROM pings")
        rows = await cursor.fetchall()
        for (user_id,) in rows:
            await check_access(user_id, guild)


@daily_maintenance.before_loop
async def before_daily_maintenance():
    await bot.wait_until_ready()
    hour = int(await get_setting("daily_maintenance_hour"))
    minute = int(await get_setting("daily_maintenance_minute"))
    now = datetime.now(timezone.utc)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    await asyncio.sleep((target - now).total_seconds())


# ─── User Commands ───────────────────────────────────────────────────────────

@bot.command(name="pings")
async def pings_cmd(ctx, member: discord.Member = None):
    target = member or ctx.author
    window = int(await get_setting("maintenance_window_days"))
    count = await count_in_window("pings", target.id, window, only_counted=True)
    embed = discord.Embed(
        title="Ping Count",
        description=f"**{target.display_name}** has **{count}** pings in the last {window} days.",
        color=discord.Color.green()
    )
    await ctx.send(embed=embed)


@bot.command(name="pingtotal")
async def pingtotal_cmd(ctx, member: discord.Member = None):
    target = member or ctx.author
    total = await count_total("pings", target.id)
    embed = discord.Embed(
        title="Total Pings",
        description=f"**{target.display_name}** has **{total}** total lifetime pings.",
        color=discord.Color.blue()
    )
    await ctx.send(embed=embed)


@bot.command(name="pingleaderboard")
async def pingleaderboard_cmd(ctx):
    limit = int(await get_setting("ping_leaderboard_size"))
    required = int(await get_setting("pings_to_gain"))
    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID)
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        lb_start = await get_setting("leaderboard_start")
        cursor = await db.execute(
            "SELECT user_id, COALESCE(SUM(ping_weight), 0) as cnt FROM pings WHERE timestamp >= ? GROUP BY user_id ORDER BY cnt DESC LIMIT ?",
            (lb_start or "2020-01-01T00:00:00+00:00", limit)
        )
        rows = await cursor.fetchall()

    if not rows:
        await ctx.send("No pings recorded yet.")
        return

    embed = discord.Embed(
        title="Ping Leaderboard",
        description=f"**{required}** pings needed for **Pokemon Hunter** role",
        color=discord.Color.gold()
    )
    description = ""
    medals = ["🥇", "🥈", "🥉"]
    for i, (user_id, count) in enumerate(rows):
        prefix = medals[i] if i < 3 else f"**{i+1}.**"
        member = ctx.guild.get_member(user_id)
        has_hunter = hunter_role in member.roles if member and hunter_role else False
        status = "✅" if has_hunter else f"({count}/{required})"
        description += f"{prefix} <@{user_id}> — {count} pings {status}\n"
    embed.description = description
    await ctx.send(embed=embed)


@bot.command(name="mylevel", aliases=["mystatus", "status", "me"])
async def mylevel_cmd(ctx):
    user = ctx.author
    total = await count_total("pings", user.id)
    window = int(await get_setting("maintenance_window_days"))
    recent = await count_in_window("pings", user.id, window, only_counted=True)
    media_count = await count_in_window("media", user.id, window)
    chat_count = await count_in_window("chat", user.id, int(await get_setting("chat_window_days")))
    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID)
    has_hunter = hunter_role in user.roles if hunter_role else False
    required = int(await get_setting("pings_to_gain"))

    counted_total = await count_total("pings", user.id, only_counted=True)

    embed = discord.Embed(title=f"Your Activity — {user.display_name}", color=discord.Color.purple())
    embed.add_field(name="Total Pings", value=str(total), inline=True)
    embed.add_field(name="Counted Pings", value=str(counted_total), inline=True)
    embed.add_field(name=f"Pings ({window}d)", value=str(recent), inline=True)
    embed.add_field(name="Media Posts", value=str(media_count), inline=True)
    embed.add_field(name="Chat Messages", value=str(chat_count), inline=True)
    embed.add_field(name="Pokemon Hunter", value="✅ Yes" if has_hunter else "❌ No", inline=True)

    if has_hunter:
        status = "✅ Maintaining"
    else:
        # Eligibility uses counted pings only (same rule as Hunter grant).
        needed = max(0, required - counted_total)
        if needed > 0:
            status = f"⏳ {needed} more counted ping(s) needed ({counted_total}/{required})"
        else:
            # Members cannot run !sync (admin-only). Auto-grant attempt instead.
            await check_grant_access(user.id, ctx.guild)
            has_hunter = bool(hunter_role and hunter_role in user.roles)
            status = (
                "✅ Hunter granted"
                if has_hunter
                else "⏳ Eligible — Hunter will be granted automatically"
            )
    embed.add_field(name="Status", value=status, inline=False)
    await ctx.send(embed=embed)


# ─── Help Command ───────────────────────────────────────────────────────────

@bot.command(name="helpme")
async def helpme_cmd(ctx):
    embed = discord.Embed(
        title="PokeHunt Bot — Commands",
        description="Track your activity and earn the **Pokemon Hunter** role!",
        color=discord.Color.gold()
    )

    embed.add_field(
        name="📊 Your Stats",
        value=(
            "`!pings` — Your ping count (last 14 days)\n"
            "`!pings @user` — Check someone else's pings\n"
            "`!pingtotal` — Your total lifetime pings\n"
            "`!pingtotal @user` — Someone else's total pings\n"
            "`!pingleaderboard` — Top ping contributors\n"
            "`!mylevel` — Full activity breakdown\n"
            "`!helpme` — Show this message"
        ),
        inline=False
    )

    embed.add_field(
        name="🎯 How to Earn Pokemon Hunter",
        value=(
            "• Ping a **store role** + place (e.g. `@Target` Dallas pkwy has PB)\n"
            "• No store role? Use `@Other` + store name in the message\n"
            "• Trainers: **photo required** in `#open-hunting`\n"
            "• Questions / bare store words / typed `@walmart` **do not count**\n"
            "• Or reach **50 chat messages** to unlock via activity\n"
            "• Once you hit **10 weighted pings** or **50 chats**, you unlock Hunter\n"
            "• Use `!pings` to check your progress"
        ),
        inline=False
    )

    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID) if ctx.guild else None
    has_hunter = bool(hunter_role and hunter_role in ctx.author.roles)

    if has_hunter or is_staff_or_oak(ctx.author):
        embed.add_field(
            name="📊 Restock Tracking (Hunter+)",
            value=(
                "`!predict <store>` — Predict next restock\n"
                "`!predict <store> <location>` — e.g. `!predict target alliance`\n"
                "`!rh <store>` — Recent restock dates\n"
                "`!rh <store> <location>` — e.g. `!rh walmart beach`\n"
                "`!rh <store> 60` — Look back 60 days"
            ),
            inline=False
        )
    else:
        embed.add_field(
            name="📊 Restock Tracking",
            value="Unlocks with **Pokemon Hunter** — `!predict` / `!rh`\nEarn 10 counted store pings to get the role.",
            inline=False
        )

    if is_staff_or_oak(ctx.author):
        embed.add_field(
            name="🛡️ Admin Commands",
            value=(
                "`!whitelist add/remove @user` — Grant/remove permanent Hunter access\n"
                "`!resetpings @user` — Clear a user's ping history\n"
                "`!resetallpings` — Clear ALL ping history\n"
                "`!stats @user` — Detailed stats for a user\n"
                "`!pingreport @user` — Full ping history (mention, username, or ID)\n"
                "`!allStats` — Server-wide Hunter access & activity overview\n"
                "`!sync` — Run manual access check\n"
                "`!syncdry` — Preview who would gain/lose Hunter (no changes)\n"
                "`!addping @user <count>` — Add pings (Admin only)\n"
                "`!givehunter @user [reason]` — Grant Hunter (Admin only)\n"
                "`!removehunter @user [reason]` — Remove Hunter (Admin only)\n"
                "`!restorehunters` — Restore Hunter role for removed users"
            ),
            inline=False
        )
        embed.add_field(
            name="🛡️ Admin Tools",
            value=(
                "`!inactivesearch [days]` — List inactive members (default 60d)\n"
                "`!removeinactives [except @user]` — Kick inactive list\n"
                "`!photolog [@user] [days]` — Archived photo posts\n"
                "`!photoreport @user [limit]` — One user's photo history\n"
                "`!kickwhitelist add/remove @user` — Protect user from kicks\n"
                "`!resetleaderboard` — Reset ping leaderboard (Admin/Mod)\n"
                "`!deepbackfill [days]` — Scan for past pings\n"
                "`!addlocation <word>` — Add a location word\n"
                "`!removelocation <word>` — Remove a location word\n"
                "`!listlocations` — Show all location words"
            ),
            inline=False
        )

    embed.set_footer(text="PokeHunt Bot • DFW TCG Syndicate")
    await ctx.send(embed=embed)


# ─── Admin Commands ──────────────────────────────────────────────────────────

@bot.command(name="whitelist")
@commands.has_role(ADMIN_ROLE_ID)
async def whitelist_cmd(ctx, action: str = None, target: str = None):
    if action == "view":
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            cursor = await db.execute("SELECT user_id, added_by, timestamp FROM whitelist ORDER BY timestamp DESC")
            rows = await cursor.fetchall()
        if not rows:
            await ctx.send("📋 No users are whitelisted.")
            return
        embed = discord.Embed(title="Whitelisted Users", color=discord.Color.green())
        for user_id, added_by, timestamp in rows:
            member = ctx.guild.get_member(user_id)
            if member:
                name = member.display_name
            else:
                try:
                    user = await ctx.bot.fetch_user(user_id)
                    name = f"{user.name} (left server)"
                except (discord.NotFound, discord.HTTPException):
                    name = f"Unknown ({user_id})"
            added_by_member = ctx.guild.get_member(added_by)
            if added_by_member:
                admin_name = added_by_member.display_name
            else:
                try:
                    admin_user = await ctx.bot.fetch_user(added_by)
                    admin_name = admin_user.name
                except (discord.NotFound, discord.HTTPException):
                    admin_name = "Unknown"
            try:
                date_str = fmt_local(timestamp, "%m/%d/%Y")
            except (ValueError, TypeError):
                date_str = timestamp[:10]
            embed.add_field(name=name, value=f"Added by {admin_name} on {date_str}", inline=False)
        await ctx.send(embed=embed)
        return

    if action not in ("add", "remove") or not target:
        await ctx.send("Usage: `!whitelist add/remove @user` or `!whitelist add/remove userid`")
        return

    # Resolve to a Member (not just a User) so add_roles works
    member = None
    if ctx.message.mentions:
        mentioned = ctx.message.mentions[0]
        member = ctx.guild.get_member(mentioned.id) or mentioned if isinstance(mentioned, discord.Member) else ctx.guild.get_member(mentioned.id)
    else:
        try:
            user_id = int(target)
            member = ctx.guild.get_member(user_id)
            if not member:
                member = await ctx.guild.fetch_member(user_id)
        except (ValueError, discord.NotFound):
            await ctx.send("❌ Could not find that user. Use `@mention` or their user ID.")
            return

    if not member:
        await ctx.send("❌ Could not find that user in this server.")
        return

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        if action == "add":
            await db.execute(
                "INSERT OR REPLACE INTO whitelist (user_id, added_by, timestamp) VALUES (?, ?, ?)",
                (member.id, ctx.author.id, now_iso())
            )
            await db.commit()  # commit before role assignment so the entry is never lost
            hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID)
            if hunter_role and hunter_role not in member.roles:
                try:
                    await member.add_roles(hunter_role, reason="Whitelisted by admin")
                    await record_hunter_role_earned(member.id, "whitelist")
                    await log_role_grant(member.id, "grant", f"whitelisted by {ctx.author.id}", "whitelist", ctx.author.id)
                    await remove_hunting_noob(member)
                except discord.Forbidden:
                    await ctx.send(f"⚠️ {member.mention} whitelisted, but I can't grant the Hunter role (check role hierarchy).")
                    await log_admin_action(ctx.author.id, "whitelist_add", member.id, "role_grant_failed")
                    return
            await ctx.send(f"✅ {member.mention} has been whitelisted (permanent Hunter access).")
            await log_admin_action(ctx.author.id, "whitelist_add", member.id, None)
        else:
            await db.execute("DELETE FROM whitelist WHERE user_id = ?", (member.id,))
            await db.commit()
            await ctx.send(f"✅ {member.mention} has been removed from the whitelist.")
            await log_admin_action(ctx.author.id, "whitelist_remove", member.id, None)


@bot.command(name="resetpings")
@commands.has_role(ADMIN_ROLE_ID)
async def resetpings_cmd(ctx, member: discord.Member = None):
    if not member:
        await ctx.send("Usage: `!resetpings @user`")
        return
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("DELETE FROM pings WHERE user_id = ?", (member.id,))
        await db.commit()
    await ctx.send(f"✅ All pings cleared for {member.mention}.")


@bot.command(name="resetallpings")
@commands.has_role(ADMIN_ROLE_ID)
async def resetallpings_cmd(ctx):
    confirm_msg = await ctx.send("⚠️ Are you sure? Type `!confirm` in the next 30 seconds to proceed.")

    def check(m):
        return m.author.id == ctx.author.id and m.content.lower() == "!confirm"

    try:
        await bot.wait_for("message", check=check, timeout=30)
    except asyncio.TimeoutError:
        await confirm_msg.edit(content="❌ Reset cancelled (timed out).")
        return

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("DELETE FROM pings")
        await db.commit()
    await ctx.send("✅ All ping history has been cleared.")


@bot.command(name="confirm", hidden=True)
async def confirm_cmd(ctx):
    pass  # Used by resetallpings confirmation flow


@bot.command(name="resetleaderboard", aliases=["resetlb", "resetleaderboardpings"])
@commands.has_any_role(ADMIN_ROLE_ID, MOD_ROLE_ID)
async def resetleaderboard_cmd(ctx):
    """Reset the ping leaderboard display only (Admin / Mod only).
    Does NOT delete actual ping data — users keep their counts for Hunter access."""
    confirm_msg = await ctx.send(
        "⚠️ **Reset ping leaderboard display?**\n"
        "This clears the **leaderboard ranking only** — users keep their actual ping counts "
        "for gaining/maintaining Hunter access.\n"
        "Type `!confirmleaderboard` in the next 30 seconds to proceed."
    )

    def check(m):
        return m.author.id == ctx.author.id and m.content.lower() == "!confirmleaderboard"

    try:
        await bot.wait_for("message", check=check, timeout=30)
    except asyncio.TimeoutError:
        await confirm_msg.edit(content="❌ Leaderboard reset cancelled (timed out).")
        return

    await set_setting("leaderboard_start", now_iso())

    await log_admin_action(ctx.author.id, "resetleaderboard", None, "leaderboard display reset (pings preserved)")
    await ctx.send(
        "✅ **Ping leaderboard display reset.** Rankings start fresh from now.\n"
        "All user ping counts are preserved for Hunter access."
    )


@bot.command(name="confirmleaderboard", hidden=True)
async def confirmleaderboard_cmd(ctx):
    pass  # confirmation gate for !resetleaderboard


@bot.command(name="settings")
@commands.has_role(ADMIN_ROLE_ID)
async def settings_cmd(ctx):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT key, value FROM settings ORDER BY key")
        rows = await cursor.fetchall()

    embed = discord.Embed(title="Bot Settings", color=discord.Color.orange())
    for key, value in rows:
        embed.add_field(name=key, value=f"`{value}`", inline=True)
    await ctx.send(embed=embed)


@bot.command(name="set")
@commands.has_role(ADMIN_ROLE_ID)
async def set_cmd(ctx, key: str = None, value: str = None):
    if not key or not value:
        await ctx.send("Usage: `!set <key> <value>`\nUse `!settings` to see available keys.")
        return

    valid_keys = list(CONFIG.keys())
    if key not in valid_keys:
        await ctx.send(f"❌ Unknown setting `{key}`. Valid keys: {', '.join(valid_keys)}")
        return

    await set_setting(key, value)
    CONFIG[key] = value
    await ctx.send(f"✅ Setting `{key}` updated to `{value}`.")


@bot.command(name="sync")
@commands.has_role(ADMIN_ROLE_ID)
async def sync_cmd(ctx):
    await ctx.send("🔄 Re-scoring pings + access check on all members...")
    await rescore_pings_for_official_rules()
    guild = ctx.guild
    count = 0
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT DISTINCT user_id FROM pings")
        rows = await cursor.fetchall()
        for (user_id,) in rows:
            member = guild.get_member(user_id)
            if member:
                await check_access(user_id, guild)
                count += 1
    await ctx.send(f"✅ Access check complete (official rules). Processed {count} members.")


async def rescore_pings_for_official_rules():
    """Re-apply current ping rules to existing rows (counts_for_grant + reject_reason)."""
    ROLE_MENTION = re.compile(r'<@&\d+>')
    updated = 0
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT id, message_content, store, has_photo, channel_name FROM pings"
        )
        rows = await cursor.fetchall()
        for pid, content, store, has_photo, ch_name in rows:
            if store == "manual":
                counts, reject = True, None
            else:
                text = content or ""
                has_role = bool(ROLE_MENTION.search(text))
                has_other = bool(re.search(r'@other\b', text.lower()))
                body = _strip_mentions_for_body(text)
                photo = bool(has_photo)
                if has_role:
                    if photo:
                        counts, reject = True, None
                    elif not body or len(body) < 2:
                        counts, reject = False, "empty_report"
                    elif body.lower().replace(" ", "-") in {s.lower() for s in CONFIG.get("store_channels", [])}:
                        counts, reject = False, "store_name_only"
                    elif body.endswith("?") and len(body) < 40:
                        counts, reject = False, "question"
                    else:
                        counts, reject = True, None
                elif has_other and (photo or len(body) >= 8):
                    counts, reject = True, None
                else:
                    counts, reject = False, "no_store_role"
            await db.execute(
                "UPDATE pings SET counts_for_grant = ?, reject_reason = ?, ping_weight = ? WHERE id = ?",
                (1 if counts else 0, reject, ping_weight_for_channel(ch_name), pid),
            )
            updated += 1
        await db.commit()
    return updated


@bot.command(name="syncdry", aliases=["drysync", "syncpreview", "syncdryrun"])
@commands.has_any_role(ADMIN_ROLE_ID, MOD_ROLE_ID)
async def syncdry_cmd(ctx):
    """DRY RUN: show who would gain/lose Hunter under official rules. Changes NOTHING."""
    await ctx.send("🧪 **Dry-run sync** — no roles will be changed.")
    await rescore_pings_for_official_rules()
    guild = ctx.guild
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    required = int(await get_setting("pings_to_gain"))
    window = int(await get_setting("maintenance_window_days"))
    maintain_req = int(await get_setting("pings_to_maintain"))
    min_media = int(await get_setting("media_to_maintain"))
    min_chat = int(await get_setting("chat_to_maintain"))

    would_grant, would_revoke, would_keep, watch = [], [], [], []

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT DISTINCT user_id FROM pings")
        ping_users = [r[0] for r in await cursor.fetchall()]
        cursor = await db.execute("SELECT user_id FROM whitelist")
        whitelist = {r[0] for r in await cursor.fetchall()}
        cursor = await db.execute("SELECT user_id FROM hunter_role_earned")
        earned = {r[0] for r in await cursor.fetchall()}

        user_ids = set(ping_users) | whitelist | earned
        for user_id in user_ids:
            member = guild.get_member(user_id)
            if not member:
                continue
            cursor = await db.execute(
                "SELECT COALESCE(SUM(ping_weight), 0) FROM pings WHERE user_id = ? AND counts_for_grant = 1",
                (user_id,),
            )
            counted = (await cursor.fetchone())[0]
            cursor = await db.execute(
                "SELECT COALESCE(SUM(ping_weight), 0) FROM pings WHERE user_id = ? AND counts_for_grant = 1 AND timestamp >= ?",
                (user_id, days_ago_iso(window)),
            )
            recent_p = (await cursor.fetchone())[0]
            cursor = await db.execute(
                "SELECT COUNT(*) FROM media WHERE user_id = ? AND timestamp >= ?",
                (user_id, days_ago_iso(window)),
            )
            recent_m = (await cursor.fetchone())[0]
            cursor = await db.execute(
                "SELECT COUNT(*) FROM chat WHERE user_id = ? AND timestamp >= ?",
                (user_id, days_ago_iso(int(await get_setting("chat_window_days")))),
            )
            recent_c = (await cursor.fetchone())[0]

            has = bool(hunter_role and hunter_role in member.roles)
            is_wl = user_id in whitelist
            line = f"• {member.mention} (`{user_id}`) counted={fmt_pings(counted)}/{required} · {window}d pings={fmt_pings(recent_p)}/{maintain_req}"

            if is_wl:
                would_keep.append(f"⭐ WL {line}")
                continue
            if has:
                if counted >= required:
                    would_keep.append(f"✅ KEEP {line}")
                elif recent_p >= maintain_req or recent_m >= min_media or recent_c >= min_chat:
                    watch.append(f"👀 WATCH (maintain) {line} media={recent_m} chat={recent_c}")
                else:
                    would_revoke.append(f"🔻 WOULD REVOKE {line} media={recent_m} chat={recent_c}")
            else:
                if counted >= required:
                    would_grant.append(f"🔺 WOULD GRANT {line}")
                elif counted >= max(1, required - 3):
                    watch.append(f"👀 NEAR ({counted}/{required}) {line}")

    def chunk(items, title, empty="*(none)*"):
        if not items:
            return f"**{title}**\n{empty}"
        body = "\n".join(items)
        if len(body) > 1900:
            body = "\n".join(items[:25]) + f"\n… (+{len(items)-25} more)"
        return f"**{title} ({len(items)})**\n{body}"

    summary = (
        f"🧪 **Dry-run complete — 0 roles changed**\n"
        f"Would grant: **{len(would_grant)}** · Would revoke: **{len(would_revoke)}** · "
        f"Keep: **{len(would_keep)}** · Watch/near: **{len(watch)}**"
    )
    await ctx.send(summary)
    await ctx.send(chunk(would_grant, "🔺 Would GRANT Hunter"))
    await ctx.send(chunk(would_revoke, "🔻 Would REVOKE Hunter"))
    await ctx.send(chunk(watch, "👀 Watch / near threshold"))
    await ctx.send(chunk(would_keep, "✅ Would KEEP", empty="*(none in scan)*"))
    await log_admin_action(ctx.author.id, "syncdry", None, f"grant={len(would_grant)} revoke={len(would_revoke)} keep={len(would_keep)} watch={len(watch)}")


def staff_or_oak():
    async def predicate(ctx):
        if is_staff_or_oak(ctx.author):
            return True
        raise commands.MissingAnyRole(
            [r for r in (ADMIN_ROLE_ID, MOD_ROLE_ID, PROFESSOR_OAK_ROLE_ID) if r]
        )
    return commands.check(predicate)


def hunter_or_staff():
    """Pokemon Hunter (or Admin/Mod/Prof. Oak) can use store intel commands."""
    async def predicate(ctx):
        hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID) if ctx.guild else None
        if hunter_role and hunter_role in ctx.author.roles:
            return True
        if is_staff_or_oak(ctx.author):
            return True
        raise commands.CheckFailure("You need the **Pokemon Hunter** role to use this.")
    return commands.check(predicate)


async def resolve_member(ctx, target: str = None):
    """Resolve @mention, user id, username, or display name to a Member."""
    if not target or target.lower() in ("me", "self"):
        return ctx.author
    if ctx.message.mentions:
        return ctx.message.mentions[0]
    # raw snowflake
    try:
        uid = int(str(target).strip("<@!>"))
        member = ctx.guild.get_member(uid) or await ctx.guild.fetch_member(uid)
        return member
    except (ValueError, discord.NotFound, discord.HTTPException):
        pass
    name = target.strip()
    # exact username / display name / nick
    for m in ctx.guild.members:
        if name.lower() in (
            (m.name or "").lower(),
            (m.display_name or "").lower(),
            (m.global_name or "").lower() if m.global_name else "",
            (m.nick or "").lower() if m.nick else "",
        ):
            return m
    # partial username (trenguyen85 style)
    matches = [
        m for m in ctx.guild.members
        if name.lower() in (m.name or "").lower()
        or name.lower() in (m.display_name or "").lower()
        or (m.nick and name.lower() in m.nick.lower())
    ]
    if len(matches) == 1:
        return matches[0]
    return None


@bot.command(name="pingreport", aliases=["pingrep", "phistory"])
@staff_or_oak()
async def pingreport_cmd(ctx, target: str = None, limit: int = 15):
    """Staff/Professor Oak: full ping history report for a user.
    Usage: !pingreport @user | username | user-id [limit]
    Also: !pingreport me
    """
    member = await resolve_member(ctx, target)
    if not member:
        await ctx.send("❌ Could not find that user. Use `@mention`, username (e.g. `trenguyen85`), or user ID.")
        return
    target = member
    limit = max(5, min(limit or 15, 25))

    window = int(await get_setting("maintenance_window_days"))
    required = int(await get_setting("pings_to_gain"))
    maintain_req = int(await get_setting("pings_to_maintain"))

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM pings WHERE user_id = ?", (target.id,)
        )
        raw_total = (await cursor.fetchone())[0]
        cursor = await db.execute(
            "SELECT COALESCE(SUM(ping_weight), 0) FROM pings WHERE user_id = ? AND counts_for_grant = 1",
            (target.id,),
        )
        counted_total = (await cursor.fetchone())[0]
        cursor = await db.execute(
            "SELECT COALESCE(SUM(ping_weight), 0) FROM pings WHERE user_id = ? AND message_id IS NOT NULL AND counts_for_grant = 1",
            (target.id,),
        )
        counted_uniqueish = (await cursor.fetchone())[0]
        cursor = await db.execute(
            "SELECT COUNT(*) FROM pings WHERE user_id = ? AND (store = 'manual' OR source = 'manual')",
            (target.id,),
        )
        manual_n = (await cursor.fetchone())[0]
        cursor = await db.execute(
            """SELECT COALESCE(reject_reason, CASE WHEN counts_for_grant = 1 THEN 'PASS' ELSE 'unknown' END) AS r, COUNT(*) AS n
               FROM pings WHERE user_id = ? GROUP BY r ORDER BY n DESC""",
            (target.id,),
        )
        reject_break = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT id, timestamp, store, mention_type, channel_id, channel_name, has_photo, counts_for_grant, reject_reason, message_id, message_content "
            "FROM pings WHERE user_id = ? ORDER BY timestamp DESC LIMIT ?",
            (target.id, limit),
        )
        recent = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT user_id FROM whitelist WHERE user_id = ?", (target.id,)
        )
        is_wl = await cursor.fetchone() is not None
        cursor = await db.execute(
            "SELECT earned_at, grant_reason FROM hunter_role_earned WHERE user_id = ?",
            (target.id,),
        )
        earned_row = await cursor.fetchone()
        cursor = await db.execute(
            "SELECT actor_id, action, detail, timestamp FROM admin_actions "
            "WHERE target_id = ? OR (action LIKE 'addping%' AND target_id = ?) "
            "ORDER BY timestamp DESC LIMIT 8",
            (target.id, target.id),
        )
        admin_hist = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT actor_id, action, reason, source, ping_count, timestamp FROM role_grant_log "
            "WHERE user_id = ? ORDER BY timestamp DESC LIMIT 8",
            (target.id,),
        )
        grant_hist = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT COALESCE(SUM(ping_weight), 0) FROM pings WHERE user_id = ? AND counts_for_grant = 1 AND timestamp >= ?",
            (target.id, days_ago_iso(window)),
        )
        recent_counted = (await cursor.fetchone())[0]

    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID) if ctx.guild else None
    has_hunter = bool(hunter_role and hunter_role in target.roles)

    embed = discord.Embed(
        title=f"Ping report — {target.display_name}",
        color=discord.Color.blurple(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name="Hunter", value="✅ Yes" if has_hunter else "❌ No", inline=True)
    embed.add_field(name="Whitelist", value="✅" if is_wl else "—", inline=True)
    embed.add_field(
        name="Earned",
        value=(f"{earned_row[1] or '?'}\n{fmt_local(earned_row[0], '%m/%d/%Y')}" if earned_row else "—"),
        inline=True,
    )
    embed.add_field(name="Raw rows", value=str(raw_total), inline=True)
    embed.add_field(name="Counted (official)", value=f"**{counted_total}** / {required}", inline=True)
    embed.add_field(name=f"Counted ({window}d)", value=f"{recent_counted} / {maintain_req} to keep", inline=True)
    embed.add_field(name="Manual !addping", value=str(manual_n), inline=True)
    embed.add_field(name="User ID", value=str(target.id), inline=True)

    if reject_break:
        embed.add_field(
            name="Score breakdown",
            value="\n".join(f"• `{r}`: {n}" for r, n in reject_break[:8]),
            inline=False,
        )

    if recent:
        lines = []
        for row in recent:
            (
                _id, ts, store, mtype, ch_id, ch_name, has_photo, counts, reject, msg_id, content,
            ) = row
            flag = "✅" if counts else f"❌ {reject or ''}"
            photo = "📷" if has_photo else ""
            link = ""
            if msg_id and ch_id and ctx.guild:
                link = f" [jump](https://discord.com/channels/{ctx.guild.id}/{ch_id}/{msg_id})"
            snippet = (content or "Manually added ping").replace("\n", " ")[:70]
            lines.append(
                f"`{fmt_local(ts)}` {flag} {photo} **{store or '?'}**/{mtype or '?'}"
                f"{' #' + (ch_name or '') if ch_name else ''}{link}\n{snippet}"
            )
        embed.add_field(name=f"Last {len(recent)} pings", value="\n".join(lines)[:1020], inline=False)

    if grant_hist:
        glines = [
            f"• `{fmt_local(g[5])}` **{g[1]}** · {g[3] or g[2] or ''} · actor {g[0] or 'bot'}"
            for g in grant_hist
        ]
        embed.add_field(name="Grant/revoke log", value="\n".join(glines)[:1020], inline=False)

    if admin_hist:
        alines = [
            f"• `{fmt_local(a[3])}` {a[1]} · by {a[0]} · {a[2] or ''}"
            for a in admin_hist
        ]
        embed.add_field(name="Admin actions (targeted)", value="\n".join(alines)[:1020], inline=False)

    embed.set_footer(text=f"Requested by {ctx.author} · times in CT (DFW) · only counted pings earn Hunter")
    await ctx.send(embed=embed)
    await log_admin_action(ctx.author.id, "pingreport", target.id, f"limit={limit}")


@bot.command(name="photolog", aliases=["photos", "photohistory"])
@commands.has_any_role(ADMIN_ROLE_ID, MOD_ROLE_ID)
async def photolog_cmd(ctx, target: discord.Member = None, days: int = 30):
    """Show archived photo posts (watermarked reposts) with jump links.
    Usage: !photolog [@user] [days]"""
    days = days if days and days > 0 else 30
    sql = (
        "SELECT user_name, channel_name, content, ping_store, ping_type, counts_for_grant, "
        "repost_message_id, channel_id, timestamp FROM photo_log WHERE timestamp >= ?"
    )
    params = [days_ago_iso(days)]
    if target:
        sql += " AND user_id = ?"
        params.append(target.id)
    sql += " ORDER BY timestamp DESC LIMIT 25"

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(sql, params)
        rows = await cursor.fetchall()

    if not rows:
        await ctx.send(f"📋 No photo posts found in the last {days} day(s).")
        return

    embed = discord.Embed(title=f"📸 Photo Log — last {days} day(s)", color=discord.Color.blurple())
    lines = []
    for uname, cname, content, store, ptype, counted, rm_id, cid, ts in rows:
        jump = f"https://discord.com/channels/{ctx.guild.id}/{cid}/{rm_id}"
        snippet = (content or "*(photo only)*").replace("\n", " ")[:60]
        ping = f"{store or '?'}/{ptype or '?'}{'✅' if counted else '❌'}"
        lines.append(f"`{fmt_local(ts)}` **{uname}** in #{cname} — {ping} — [jump]({jump})\n{snippet}")
    embed.description = "\n".join(lines)[:3900]
    if target:
        embed.set_thumbnail(url=target.display_avatar.url)
    embed.set_footer(text=f"{len(rows)} shown · originals are deleted; links open the watermarked reposts")
    await ctx.send(embed=embed)
    await log_admin_action(ctx.author.id, "photolog", target.id if target else None, f"days={days}")


@bot.command(name="photoreport", aliases=["preport"])
@commands.has_any_role(ADMIN_ROLE_ID, MOD_ROLE_ID)
async def photoreport_cmd(ctx, target: discord.Member, limit: int = 25):
    """Full photo post history for one user — for investigating pings.
    Usage: !photoreport @user [limit]"""
    limit = max(1, min(limit or 25, 25))
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT COUNT(*), COALESCE(SUM(counts_for_grant), 0) FROM photo_log WHERE user_id = ?",
            (target.id,),
        )
        total, counted = await cursor.fetchone()
        cursor = await db.execute(
            "SELECT channel_name, content, attachments, ping_store, ping_type, counts_for_grant, "
            "repost_message_id, channel_id, timestamp FROM photo_log WHERE user_id = ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (target.id, limit),
        )
        rows = await cursor.fetchall()

    if not rows:
        await ctx.send(f"📋 No photo posts archived for {target.mention}.")
        return

    embed = discord.Embed(title=f"📸 Photo Report — {target}", color=discord.Color.blurple())
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(
        name="Totals",
        value=(f"**{total}** photo posts archived · **{counted}** counted toward pings · "
               f"**{total - counted}** not counted"),
        inline=False,
    )
    lines = []
    for cname, content, atts_json, store, ptype, counted_row, rm_id, cid, ts in rows:
        jump = f"https://discord.com/channels/{ctx.guild.id}/{cid}/{rm_id}"
        snippet = (content or "*(photo only)*").replace("\n", " ")[:70]
        ping = f"{store or '?'}/{ptype or '?'}{'✅' if counted_row else '❌'}"
        try:
            atts = json.loads(atts_json or "[]")
        except Exception:
            atts = []
        att_note = ""
        if atts:
            names = ", ".join(a.get("filename", "?") for a in atts[:2])
            att_note = f" · 📎 {names}" + (f" (+{len(atts) - 2})" if len(atts) > 2 else "")
        lines.append(f"`{fmt_local(ts)}` **#{cname}** — {ping} — [jump]({jump}){att_note}\n{snippet}")
    embed.description = "\n".join(lines)[:3900]
    embed.set_footer(
        text=f"{min(limit, len(rows))} of {total} shown · originals deleted; links open watermarked reposts · !pingreport for full ping history"
    )
    await ctx.send(embed=embed)
    await log_admin_action(ctx.author.id, "photoreport", target.id, f"limit={limit}")


@bot.command(name="stats")
@commands.has_role(ADMIN_ROLE_ID)
async def stats_cmd(ctx, target: discord.Member = None):
    """Show detailed stats for a specific user.
    Usage: !stats @user"""
    if not target:
        target = ctx.author

    window = int(await get_setting("maintenance_window_days"))
    total_pings = await count_total("pings", target.id)
    recent_pings = await count_in_window("pings", target.id, window, only_counted=True)
    media_count = await count_in_window("media", target.id, window)
    chat_count = await count_in_window("chat", target.id, int(await get_setting("chat_window_days")))
    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID)
    has_hunter = hunter_role in target.roles if hunter_role else False

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT store, COUNT(*) as cnt FROM pings WHERE user_id = ? GROUP BY store ORDER BY cnt DESC LIMIT 10",
            (target.id,)
        )
        store_rows = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT mention_type, COUNT(*) as cnt FROM pings WHERE user_id = ? GROUP BY mention_type",
            (target.id,)
        )
        type_rows = await cursor.fetchall()
        cursor = await db.execute("SELECT user_id FROM whitelist WHERE user_id = ?", (target.id,))
        is_whitelisted = await cursor.fetchone()

    embed = discord.Embed(
        title=f"Stats — {target.display_name}",
        color=discord.Color.green() if has_hunter else discord.Color.red()
    )
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name="Pokemon Hunter", value="✅ Yes" if has_hunter else "❌ No", inline=True)
    embed.add_field(name="Whitelisted", value="✅ Yes" if is_whitelisted else "❌ No", inline=True)
    embed.add_field(name="Total Pings", value=fmt_pings(total_pings), inline=True)
    embed.add_field(name=f"Pings ({window}d)", value=fmt_pings(recent_pings), inline=True)
    embed.add_field(name=f"Required ({window}d)", value=str(await get_setting("pings_to_maintain")), inline=True)
    embed.add_field(name="Media Posts", value=str(media_count), inline=True)
    embed.add_field(name="Chat Messages", value=str(chat_count), inline=True)

    if type_rows:
        type_display = ", ".join([f"{t}: {c}" for t, c in type_rows])
        embed.add_field(name="Ping Types", value=type_display, inline=False)

    if store_rows:
        store_display = "\n".join([f"• **{s}**: {c}" for s, c in store_rows])
        embed.add_field(name="Top Stores", value=store_display, inline=False)

    await ctx.send(embed=embed)


@bot.command(name="allstats")
@commands.has_role(ADMIN_ROLE_ID)
async def allstats_cmd(ctx):
    """Show a server-wide overview of Hunter access and ping activity."""
    guild = ctx.guild
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    window = int(await get_setting("maintenance_window_days"))
    required = int(await get_setting("pings_to_gain"))

    await ctx.send("🔄 Gathering stats...")

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT user_id, COALESCE(SUM(ping_weight), 0) as cnt FROM pings GROUP BY user_id ORDER BY cnt DESC"
        )
        all_pingers = await cursor.fetchall()

        cursor = await db.execute(
            "SELECT user_id, COALESCE(SUM(ping_weight), 0) as cnt FROM pings WHERE timestamp >= ? GROUP BY user_id",
            (days_ago_iso(window),)
        )
        recent_pingers = {uid: cnt for uid, cnt in await cursor.fetchall()}

        cursor = await db.execute(
            "SELECT user_id, COALESCE(SUM(ping_weight), 0) as cnt FROM pings WHERE counts_for_grant = 1 GROUP BY user_id"
        )
        counted_pingers = {uid: cnt for uid, cnt in await cursor.fetchall()}

        cursor = await db.execute("SELECT user_id FROM whitelist")
        whitelisted = {row[0] for row in await cursor.fetchall()}

    # Hunter access comes from the role itself (whitelist, MEE6, and manual
    # grants), so count role holders across the whole roster — not only
    # members who happen to have pings on record.
    hunter_members = (
        {m.id for m in guild.members if hunter_role in m.roles} if hunter_role else set()
    )
    wl_members = {uid for uid in whitelisted if guild.get_member(uid)}
    access_members = hunter_members | wl_members

    hunter_count = len(hunter_members)
    ready_count = 0
    near_count = 0
    inactive_count = 0
    entries = []

    for user_id, total in all_pingers:
        member = guild.get_member(user_id)
        if not member:
            continue

        has_hunter = user_id in hunter_members
        is_wl = user_id in wl_members
        recent = recent_pingers.get(user_id, 0)
        counted = counted_pingers.get(user_id, 0)

        if has_hunter or is_wl or counted >= required:
            ready_count += 1
        elif counted >= required * 0.7:
            near_count += 1
        else:
            inactive_count += 1

        entries.append((member.display_name, total, recent, has_hunter, is_wl, user_id))

    total_active = len(entries)
    access_count = len(access_members)
    ready_pct = (ready_count / total_active) if total_active else 0.0

    def bar(pct, length=10):
        filled = round(pct * length)
        return "🟩" * filled + "⬛" * (length - filled)

    embed = discord.Embed(
        title="🏆 Hunter Access Report",
        color=discord.Color.gold(),
        description=(
            f"🎯 **{access_count}** members currently have Hunter access "
            f"({hunter_count} with the role · {len(wl_members)} whitelisted)\n"
            f"👥 **{total_active}** members with ping history · 🌐 **{guild.member_count}** total members"
        ),
    )
    embed.add_field(name="🎖️ Hunter Role Holders", value=f"**{hunter_count}**", inline=True)
    embed.add_field(name="⭐ Whitelisted (in server)", value=f"**{len(wl_members)}**", inline=True)
    embed.add_field(name="🔓 Total With Access", value=f"**{access_count}**", inline=True)
    embed.add_field(
        name=f"✅ Ready ({required}+ counted pings)",
        value=f"**{ready_count}** {bar(ready_pct)}",
        inline=False,
    )
    embed.add_field(name="👀 Nearly Ready (70%+)", value=f"**{near_count}**", inline=True)
    embed.add_field(name="🔻 Below Threshold", value=f"**{inactive_count}**", inline=True)

    top20 = entries[:20]
    if top20:
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, (name, total, recent, has_h, is_wl, uid) in enumerate(top20):
            prefix = medals[i] if i < 3 else f"**#{i+1}**"
            status = "✅" if has_h else ("⭐" if is_wl else "🔹")
            lines.append(f"{prefix} {status} **{name}** — {total} total · {recent} in {window}d")
        embed.add_field(name="📊 Top 20 by Total Pings", value="\n".join(lines)[:1020], inline=False)

    embed.set_footer(
        text=(
            f"✅ = Hunter · ⭐ = Whitelisted · 🔹 = no access yet · "
            f"Req: {required} counted pings · Window: {window}d · times in CT (DFW)"
        )
    )
    embed.timestamp = datetime.now(timezone.utc)
    await ctx.send(embed=embed)


@bot.command(name="mee6sync")
@commands.has_role(ADMIN_ROLE_ID)
async def mee6sync_cmd(ctx):
    if not MEE6_SILVER_ROLE_ID:
        await ctx.send("❌ MEE6 Silver Role ID not configured in .env")
        return

    await ctx.send("🔄 Syncing MEE6 Silver+ members...")
    guild = ctx.guild
    silver_role = guild.get_role(MEE6_SILVER_ROLE_ID)
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not silver_role or not hunter_role:
        await ctx.send("❌ Could not find Silver or Hunter role.")
        return

    count = 0
    for member in guild.members:
        if silver_role in member.roles and hunter_role not in member.roles:
            try:
                await member.add_roles(hunter_role, reason="MEE6 sync")
                await record_hunter_role_earned(member.id, "mee6_sync")
                await log_role_grant(member.id, "grant", f"MEE6 sync by {ctx.author.id}", "mee6_sync", ctx.author.id)
                await remove_hunting_noob(member)
                count += 1
            except discord.Forbidden:
                pass
    await ctx.send(f"✅ Sync complete. Granted Hunter role to {count} MEE6 Silver+ members.")


@bot.command(name="mee6import")
@commands.has_role(ADMIN_ROLE_ID)
async def mee6import_cmd(ctx, level_threshold: int = None):
    """Import MEE6 level data via API and grant Hunter to members at or above threshold.
    Usage: !mee6import [level_threshold]
    Example: !mee6import 10  (grants Hunter to everyone level 10+)
    If no threshold given, uses the mee6_level_threshold setting from config."""
    guild = ctx.guild
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        await ctx.send("❌ Could not find Pokemon Hunter role. Check POKEMON_HUNTER_ROLE_ID in .env")
        return

    if level_threshold is None:
        level_threshold = int(await get_setting("mee6_level_threshold"))

    await ctx.send(f"🔄 Fetching MEE6 level data (granting Hunter to level {level_threshold}+)...")

    mee6_levels = {}
    page = 0
    limit = 1000

    async with aiohttp.ClientSession() as session:
        while True:
            url = f"https://mee6.xyz/api/plugins/levels/leaderboard/{guild.id}?page={page}"
            async with session.get(url) as resp:
                if resp.status == 429:
                    await ctx.send("⏳ Rate limited by MEE6 API, waiting 10 seconds...")
                    await asyncio.sleep(10)
                    continue
                if resp.status != 200:
                    await ctx.send(
                        f"❌ MEE6 API returned status {resp.status}. "
                        f"Make sure the leaderboard is set to **public** in MEE6 dashboard → Levels → "
                        f"'Make my server's leaderboard public'"
                    )
                    return
                data = await resp.json()

            members = data.get("members", [])
            if not members:
                break

            for m in members:
                user_id = int(m.get("id", 0))
                xp = m.get("xp", 0)
                level = m.get("level", 0)
                mee6_levels[user_id] = {"xp": xp, "level": level}

            if len(members) < limit:
                break
            page += 1
            await asyncio.sleep(1)

    if not mee6_levels:
        await ctx.send("❌ No MEE6 data found. Is MEE6 Levels plugin enabled in this server?")
        return

    granted = 0
    skipped = 0
    not_in_server = 0
    below_threshold = 0
    level_breakdown = {}

    for user_id, data in mee6_levels.items():
        lvl = data["level"]
        level_breakdown[lvl] = level_breakdown.get(lvl, 0) + 1

        member = guild.get_member(user_id)
        if not member:
            not_in_server += 1
            continue

        if hunter_role in member.roles:
            skipped += 1
            continue

        if lvl >= level_threshold:
            try:
                await member.add_roles(hunter_role, reason=f"MEE6 import: Level {lvl}")
                await record_hunter_role_earned(member.id, f"mee6_import_l{lvl}")
                await log_role_grant(member.id, "grant", f"MEE6 import level {lvl}", "mee6_import", ctx.author.id)
                await remove_hunting_noob(member)
                granted += 1
            except discord.Forbidden:
                pass
        else:
            below_threshold += 1

    top_levels = sorted(level_breakdown.items(), reverse=True)[:10]
    top_display = ", ".join([f"Lvl {lvl}: {count}" for lvl, count in top_levels])

    summary = (
        f"✅ MEE6 import complete! (threshold: level {level_threshold})\n"
        f"• **{granted}** members granted Hunter role\n"
        f"• **{skipped}** already had Hunter\n"
        f"• **{below_threshold}** below level {level_threshold}\n"
        f"• **{not_in_server}** MEE6 members not in server\n"
        f"• **{len(mee6_levels)}** total MEE6 members processed\n"
        f"• Top levels: {top_display}"
    )
    await ctx.send(summary)


@bot.command(name="mee6scan")
@commands.has_role(ADMIN_ROLE_ID)
async def mee6scan_cmd(ctx, level_threshold: int = None):
    """Scan message history for MEE6 level-up messages and grant Hunter to members at or above threshold.
    Usage: !mee6scan [level_threshold]
    Example: !mee6scan 10  (grants Hunter to everyone who reached level 10+)"""
    guild = ctx.guild
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        await ctx.send("❌ Could not find Pokemon Hunter role.")
        return

    global scan_in_progress
    if scan_in_progress:
        await ctx.send("❌ A scan is already running. Wait for it to finish.")
        return
    scan_in_progress = True

    if level_threshold is None:
        level_threshold = int(await get_setting("mee6_level_threshold"))

    await ctx.send(f"🔄 Scanning message history for MEE6 level-up messages (threshold: level {level_threshold})...")

    mee6_users = {}
    scanned_channels = 0
    total_messages = 0
    level_ups_found = 0
    progress_msg = await ctx.send("📡 Starting scan...")
    last_update = 0

    mee6_keywords = ["reached level", "level up", "just reached", "is now level", "has reached level", "leveled up"]

    channels_to_scan = [ch for ch in guild.text_channels]
    total_channels = len(channels_to_scan)

    for channel in channels_to_scan:
        try:
            permissions = channel.permissions_for(guild.me)
            if not permissions.read_message_history:
                continue
        except discord.Forbidden:
            continue

        scanned_channels += 1

        if scanned_channels - last_update >= 3 or scanned_channels == total_channels:
            try:
                await progress_msg.edit(
                    content=f"📡 Scanning... Channel **{scanned_channels}/{total_channels}** | "
                            f"Messages: {total_messages:,} | Level-ups found: {level_ups_found} | "
                            f"Users: {len(mee6_users)}"
                )
                last_update = scanned_channels
            except discord.Forbidden:
                pass

        try:
            async for message in channel.history(limit=5000, oldest_first=False):
                total_messages += 1

                if message.author.bot is not True:
                    continue

                if message.author.id != 159962941502783488:
                    continue

                content_lower = message.content.lower()
                is_level_up = any(kw in content_lower for kw in mee6_keywords)

                if not is_level_up:
                    continue

                level_ups_found += 1

                import re
                level_match = re.search(r'level\s+(\d+)', content_lower)
                if not level_match:
                    continue

                level = int(level_match.group(1))

                if message.mentions:
                    for user in message.mentions:
                        if user.bot:
                            continue
                        if user.id in mee6_users:
                            mee6_users[user.id] = max(mee6_users[user.id], level)
                        else:
                            mee6_users[user.id] = level

        except discord.Forbidden:
            continue
        except Exception as e:
            continue

    try:
        await progress_msg.edit(content=f"✅ Scan complete! Processing results...")
    except discord.Forbidden:
        pass

    if not mee6_users:
        await ctx.send(
            f"❌ No MEE6 level-up messages found.\n"
            f"• Scanned {scanned_channels} channels, {total_messages} messages\n"
            f"• Make sure MEE6 is posting level-up messages in your server"
        )
        scan_in_progress = False
        return

    granted = 0
    skipped = 0
    below_threshold = 0
    not_in_server = 0
    level_breakdown = {}

    for user_id, level in mee6_users.items():
        level_breakdown[level] = level_breakdown.get(level, 0) + 1

        member = guild.get_member(user_id)
        if not member:
            not_in_server += 1
            continue

        if hunter_role in member.roles:
            skipped += 1
            continue

        if level >= level_threshold:
            try:
                await member.add_roles(hunter_role, reason=f"MEE6 scan: Level {level}")
                await record_hunter_role_earned(member.id, f"mee6_scan_l{level}")
                await log_role_grant(member.id, "grant", f"MEE6 scan level {level}", "mee6_scan", ctx.author.id)
                await remove_hunting_noob(member)
                granted += 1
            except discord.Forbidden:
                pass
        else:
            below_threshold += 1

    top_levels = sorted(level_breakdown.items(), reverse=True)[:10]
    top_display = ", ".join([f"Lvl {lvl}: {count}" for lvl, count in top_levels])

    summary = (
        f"✅ MEE6 scan complete! (threshold: level {level_threshold})\n"
        f"• Scanned **{scanned_channels}** channels, **{total_messages}** messages\n"
        f"• Found **{level_ups_found}** level-up messages\n"
        f"• **{granted}** members granted Hunter role\n"
        f"• **{skipped}** already had Hunter\n"
        f"• **{below_threshold}** below level {level_threshold}\n"
        f"• **{not_in_server}** members not in server\n"
        f"• **{len(mee6_users)}** unique users found\n"
        f"• Top levels: {top_display}"
    )
    await ctx.send(summary)
    scan_in_progress = False


@bot.command(name="messagescan")
@commands.has_role(ADMIN_ROLE_ID)
async def messagescan_cmd(ctx, msg_threshold: int = None):
    """Scan message history and grant Hunter to members above a message count threshold.
    Usage: !messagescan [threshold]
    Example: !messagescan 50  (grants Hunter to everyone with 50+ messages)"""
    global scan_in_progress
    if scan_in_progress:
        await ctx.send("❌ A scan is already running. Wait for it to finish.")
        return
    scan_in_progress = True

    guild = ctx.guild
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        await ctx.send("❌ Could not find Pokemon Hunter role.")
        scan_in_progress = False
        return

    if msg_threshold is None:
        msg_threshold = int(await get_setting("messages_to_gain"))

    await ctx.send(f"🔄 Scanning message history (threshold: {msg_threshold} messages)...")

    user_messages = {}
    scanned_channels = 0
    total_messages = 0
    progress_msg = await ctx.send("📡 Starting scan...")
    last_update = 0

    channels_to_scan = [ch for ch in guild.text_channels]
    total_channels = len(channels_to_scan)

    for channel in channels_to_scan:
        try:
            permissions = channel.permissions_for(guild.me)
            if not permissions.read_message_history:
                continue
        except discord.Forbidden:
            continue

        scanned_channels += 1

        if scanned_channels - last_update >= 3 or scanned_channels == total_channels:
            try:
                await progress_msg.edit(
                    content=f"📡 Scanning... Channel **{scanned_channels}/{total_channels}** | "
                            f"Messages: {total_messages:,} | Users tracked: {len(user_messages)}"
                )
                last_update = scanned_channels
            except discord.Forbidden:
                pass

        try:
            async for message in channel.history(limit=10000, oldest_first=False):
                total_messages += 1
                if message.author.bot:
                    continue
                uid = message.author.id
                user_messages[uid] = user_messages.get(uid, 0) + 1
        except discord.Forbidden:
            continue
        except Exception:
            continue

    try:
        await progress_msg.edit(content="✅ Scan complete! Processing results...")
    except discord.Forbidden:
        pass

    if not user_messages:
        await ctx.send("❌ No messages found.")
        scan_in_progress = False
        return

    granted = 0
    skipped = 0
    below_threshold = 0
    not_in_server = 0

    for user_id, count in user_messages.items():
        member = guild.get_member(user_id)
        if not member:
            not_in_server += 1
            continue

        if hunter_role in member.roles:
            skipped += 1
            continue

        if count >= msg_threshold:
            try:
                await member.add_roles(hunter_role, reason=f"Message scan: {count} messages")
                await record_hunter_role_earned(member.id, f"message_scan_{count}")
                await log_role_grant(member.id, "grant", f"message scan {count} msgs", "message_scan", ctx.author.id)
                await remove_hunting_noob(member)
                granted += 1
            except discord.Forbidden:
                pass
        else:
            below_threshold += 1

    top_users = sorted(user_messages.items(), key=lambda x: x[1], reverse=True)[:10]
    top_display = ", ".join([f"<@{uid}>: {cnt}" for uid, cnt in top_users])

    summary = (
        f"✅ Message scan complete! (threshold: {msg_threshold})\n"
        f"• Scanned **{scanned_channels}** channels, **{total_messages:,}** messages\n"
        f"• **{granted}** members granted Hunter role\n"
        f"• **{skipped}** already had Hunter\n"
        f"• **{below_threshold}** below {msg_threshold} messages\n"
        f"• **{not_in_server}** members not in server\n"
        f"• **{len(user_messages)}** unique users\n"
        f"• Top chatters: {top_display}"
    )
    await ctx.send(summary)
    scan_in_progress = False


def embed_char_count(embed: discord.Embed) -> int:
    n = len(embed.title or "") + len(embed.description or "")
    for f in embed.fields:
        n += len(f.name or "") + len(f.value or "")
    n += len((embed.footer.text if embed.footer else "") or "")
    return n


async def send_embed_safe(ctx, embed: discord.Embed):
    """Send an embed, splitting fields if over Discord's 6000-char limit."""
    if embed_char_count(embed) <= 5800 and len(embed.fields) <= 25:
        await ctx.send(embed=embed)
        return
    title = embed.title or "Result"
    color = embed.color
    desc = embed.description or ""
    fields = list(embed.fields)
    footer = embed.footer.text if embed.footer else None

    batch = discord.Embed(title=title, description=desc[:4000] if desc else None, color=color)
    sent = 0
    for field in fields:
        name = (field.name or "")[:256]
        value = (field.value or "")[:1024]
        # next field would overflow this batch
        if embed_char_count(batch) + len(name) + len(value) > 5800 or len(batch.fields) >= 25:
            if footer and sent == 0:
                batch.set_footer(text=footer[:2048])
            await ctx.send(embed=batch)
            sent += 1
            batch = discord.Embed(title=f"{title} (cont.)", color=color)
        batch.add_field(name=name, value=value or "\u200b", inline=bool(field.inline))
    if batch.fields or batch.description:
        if footer:
            batch.set_footer(text=footer[:2048])
        await ctx.send(embed=batch)


@bot.command(name="predict")
@hunter_or_staff()
async def predict_cmd(ctx, *args):
    """Analyze ping patterns and predict next restock (Pokemon Hunter+).
    Usage: !predict target
    Usage: !predict target watauga (specific location)
    Usage: !predict (shows all stores)"""
    store_list = CONFIG.get("store_channels", [])
    days = 30
    store = None
    location = None

    non_digit_args = [a for a in args if not a.isdigit()]
    digit_args = [a for a in args if a.isdigit()]

    if digit_args:
        days = int(digit_args[0])
    if non_digit_args:
        # Check if first arg is a role mention — resolve to role name
        if ctx.message.role_mentions:
            store = ctx.message.role_mentions[0].name.lower()
            if len(non_digit_args) > 1:
                location = " ".join(non_digit_args[1:]).lower()
        else:
            # Try multi-word store first (e.g. "dollar general", "best buy")
            joined = " ".join(a.lower().lstrip("@").strip("<&>") for a in non_digit_args)
            store = None
            location = None
            # Try progressively shorter prefixes as store names
            for i in range(len(non_digit_args), 0, -1):
                candidate = " ".join(a.lower().lstrip("@").strip("<&>") for a in non_digit_args[:i])
                if candidate in STORE_ABBREVIATIONS or candidate in store_list:
                    store = candidate
                    if i < len(non_digit_args):
                        location = " ".join(non_digit_args[i:]).lower()
                    break
            if store is None:
                store = non_digit_args[0].lower().lstrip("@").strip("<&>")
                if len(non_digit_args) > 1:
                    location = " ".join(non_digit_args[1:]).lower()

        # Resolve abbreviations
        if store and store in STORE_ABBREVIATIONS:
            store = STORE_ABBREVIATIONS[store]

    if store and store not in store_list:
        await ctx.send(f"❌ Unknown store. Valid stores: {', '.join(store_list)}")
        return

    stores_to_check = [store] if store else store_list
    await ctx.send(f"🔄 Analyzing restock patterns...")

    DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        for s in stores_to_check:
            if location:
                terms = location_search_terms(location)
                # (store LIKE ? OR store = ?) AND (loc/content matches any alias)
                or_clauses = " OR ".join(
                    ["LOWER(location) LIKE ? OR LOWER(message_content) LIKE ?"] * len(terms)
                )
                sql = (
                    "SELECT timestamp, message_content, store, location FROM pings "
                    f"WHERE (store LIKE ? OR store = ?) AND ({or_clauses}) "
                    "AND channel_id NOT IN (?, ?) ORDER BY timestamp ASC"
                )
                params = [f"%{s}%", s]
                for t in terms:
                    params.append(f"%{t}%")
                    params.append(f"%{t}%")
                params.extend([ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID])
                cursor = await db.execute(sql, params)
            else:
                cursor = await db.execute(
                    "SELECT timestamp, message_content, store, location FROM pings WHERE store LIKE ? AND channel_id NOT IN (?, ?) ORDER BY timestamp ASC",
                    (f"%{s}%", ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID)
                )
            rows = await cursor.fetchall()

            embed = discord.Embed(
                title=f"Predict — {s.title()}",
                color=discord.Color.blue()
            )
            if len(rows) == 0:
                embed.description = "No pings found."
                await send_embed_safe(ctx, embed)
                continue

            # Group pings by location
            location_data = defaultdict(lambda: {
                "dates": set(), "day_counts": defaultdict(int),
                "hour_counts": defaultdict(int), "gaps": [], "pings": 0,
                "timestamps": []
            })

            for (ts, content, ping_store, stored_loc) in rows:
                try:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    from zoneinfo import ZoneInfo
                    dt = dt.astimezone(ZoneInfo("America/Chicago"))
                except (ValueError, TypeError):
                    continue
                loc = canonical_location(stored_loc, content, filter_loc=location)
                date_str = dt.strftime("%Y-%m-%d")
                ld = location_data[loc]
                ld["pings"] += 1
                ld["timestamps"].append(dt)
                if date_str not in ld["dates"]:
                    ld["dates"].add(date_str)
                    ld["day_counts"][dt.weekday()] += 1
                    ld["hour_counts"][dt.hour] += 1

            # Filtered query = one place only (Eastchase Magic + Eastchase PB → Eastchase)
            if location and rows:
                agg = {"dates": set(), "day_counts": defaultdict(int),
                       "hour_counts": defaultdict(int), "gaps": [], "pings": 0,
                       "timestamps": []}
                for (ts, content, ping_store, stored_loc) in rows:
                    try:
                        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                        from zoneinfo import ZoneInfo
                        dt = dt.astimezone(ZoneInfo("America/Chicago"))
                    except (ValueError, TypeError):
                        continue
                    date_str = dt.strftime("%Y-%m-%d")
                    agg["pings"] += 1
                    agg["timestamps"].append(dt)
                    if date_str not in agg["dates"]:
                        agg["dates"].add(date_str)
                        agg["day_counts"][dt.weekday()] += 1
                        agg["hour_counts"][dt.hour] += 1
                label = canonical_location(None, None, filter_loc=location)
                location_data = {label: agg}

            def build_location_prediction(loc_name, ld):
                loc_dates = sorted(ld["dates"])
                lines = []
                ping_count = ld["pings"]
                date_count = len(loc_dates)
                today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

                if date_count >= 2:
                    loc_gaps = []
                    for i in range(1, len(loc_dates)):
                        d1 = datetime.strptime(loc_dates[i-1], "%Y-%m-%d")
                        d2 = datetime.strptime(loc_dates[i], "%Y-%m-%d")
                        loc_gaps.append((d2 - d1).days)
                    avg_gap = sum(loc_gaps) / len(loc_gaps)
                    gap_std = (sum((g - avg_gap) ** 2 for g in loc_gaps) / len(loc_gaps)) ** 0.5 if len(loc_gaps) > 1 else avg_gap
                    last_dt = datetime.strptime(loc_dates[-1], "%Y-%m-%d")
                    days_since_last = (today - last_dt).days
                    next_dt = last_dt + timedelta(days=max(1, round(avg_gap)))
                    days_until = (next_dt - today).days

                    # Confidence: need several gaps AND a stable cycle (not daily chat)
                    cv = (gap_std / avg_gap) if avg_gap > 0 else 2.0
                    if date_count >= 8 and len(loc_gaps) >= 6 and avg_gap >= 2 and cv < 0.45:
                        confidence, conf_pct = "High", 78
                    elif date_count >= 5 and len(loc_gaps) >= 3 and avg_gap >= 1.5 and cv < 0.8:
                        confidence, conf_pct = "Medium", 52
                    else:
                        confidence, conf_pct = "Low", 22

                    # Never scream "NOW" just because a short cycle is overdue
                    if days_since_last == 0:
                        prediction = "🟢 **Activity today** — watch for updates"
                    elif days_since_last == 1:
                        prediction = "👀 **Active yesterday** — possible today/tomorrow"
                    elif avg_gap < 2 and days_since_last >= 1:
                        # chatter-heavy store (many pings, short gaps) — not a restock clock
                        prediction = "📊 **Frequent activity** — no clear restock cycle"
                        confidence, conf_pct = "Low", 15
                    elif days_until <= 0 and days_since_last <= 4:
                        prediction = f"⏰ **Possible in next 1–2 days** (was due {next_dt.strftime('%a %b %d')})"
                    elif days_until <= 0:
                        prediction = f"⏳ **Overdue** — last activity {days_since_last}d ago; likely soon"
                    elif days_until <= 2:
                        prediction = f"⏰ **Possible ~{next_dt.strftime('%A, %b %d')}** ({days_until}d)"
                    else:
                        prediction = f"📅 **{next_dt.strftime('%A, %b %d')}** (~{days_until}d)"

                    lines.append(f"Prediction: {prediction}")
                    lines.append(f"Avg cycle: **{avg_gap:.1f} days** (±{gap_std:.1f})")
                    lines.append(f"Last activity: **{loc_dates[-1]}** ({days_since_last}d ago)" if days_since_last else f"Last activity: **{loc_dates[-1]}** (today)")
                else:
                    avg_gap = 7
                    confidence = "Low"
                    conf_pct = 12
                    lines.append(f"Prediction: Need more data ({date_count} date(s))")

                if ld["day_counts"]:
                    top_day_idx = max(ld["day_counts"], key=ld["day_counts"].get)
                    top_day = DAY_NAMES[top_day_idx]
                    day_pct = round(ld["day_counts"][top_day_idx] / date_count * 100) if date_count else 0
                    if day_pct >= 35:
                        lines.append(f"Best day: **{top_day}** ({day_pct}%)")
                    else:
                        lines.append(f"Most common day: **{top_day}** ({day_pct}% — not strong)")

                if ld["hour_counts"]:
                    top_hour = max(ld["hour_counts"], key=ld["hour_counts"].get)
                    hour_pct = round(ld["hour_counts"][top_hour] / date_count * 100) if date_count else 0
                    hour_end = (top_hour + 3) % 24
                    if hour_pct >= 30:
                        lines.append(f"Best window: **{top_hour}:00-{hour_end}:00** ({hour_pct}%)")

                lines.append(f"Confidence: **{confidence}** ({conf_pct}%)")
                lines.append(f"Data: {ping_count} pings across {date_count} days")
                if confidence == "Low":
                    lines.append("_Estimate only — sparse/noisy history. Use `!rh` for actual dates._")
                return "\n".join(lines)

            if location:
                # Already filtered by alias terms — show the one place prediction
                label = resolve_location_label(location)
                if not location_data:
                    embed.description = f"No pings found for **{label}** at {s.title()}."
                    await send_embed_safe(ctx, embed)
                    continue

                # Prefer the aggregated label; fall back to whatever buckets we have
                matched = [(n, ld) for n, ld in location_data.items() if n != "General"]
                if not matched:
                    matched = list(location_data.items())

                for loc_name, ld in matched[:8]:
                    pred_text = build_location_prediction(loc_name, ld)
                    embed.add_field(name=f"📍 {loc_name}"[:256], value=pred_text[:1024], inline=False)
                if len(matched) > 8:
                    embed.set_footer(text=f"Showing top 8 of {len(matched)} groups.")

            else:
                # Show all locations
                embed.description = f"**{len(rows)}** total pings across **{len(location_data)}** locations"

                sorted_locs = sorted(location_data.items(), key=lambda x: x[1]["pings"], reverse=True)
                real_locs = [(n, ld) for n, ld in sorted_locs if n != "General" and len(n) <= 30]

                if real_locs:
                    for loc_name, ld in real_locs[:8]:
                        pred_text = build_location_prediction(loc_name, ld)
                        embed.add_field(name=f"📍 {loc_name}"[:256], value=pred_text[:1024], inline=False)
                    if len(real_locs) > 8:
                        remaining = len(real_locs) - 8
                        embed.set_footer(text=f"...and {remaining} more locations. Use !predict {s} <location> for details.")
                else:
                    embed.add_field(name="No locations found", value="Pings found but no location data extracted yet.", inline=False)

            await send_embed_safe(ctx, embed)


@bot.command(name="restockhistory", aliases=["rh"])
@hunter_or_staff()
async def restockhistory_cmd(ctx, *args):
    """View recent ping history for a store (Pokemon Hunter+).
    Usage: !restockhistory (all stores)
    Usage: !restockhistory target
    Usage: !restockhistory target alliance (specific location)
    Usage: !restockhistory target 60 (last 60 days)"""
    store_list = CONFIG.get("store_channels", [])
    days = 14
    store = None
    location = None

    non_digit_args = [a for a in args if not a.isdigit()]
    digit_args = [a for a in args if a.isdigit()]

    if digit_args:
        days = int(digit_args[0])
    if non_digit_args:
        if ctx.message.role_mentions:
            store = ctx.message.role_mentions[0].name.lower()
            if len(non_digit_args) > 1:
                location = " ".join(non_digit_args[1:]).lower()
        else:
            joined = " ".join(a.lower().lstrip("@").strip("<&>") for a in non_digit_args)
            store = None
            location = None
            for i in range(len(non_digit_args), 0, -1):
                candidate = " ".join(a.lower().lstrip("@").strip("<&>") for a in non_digit_args[:i])
                if candidate in STORE_ABBREVIATIONS or candidate in store_list:
                    store = candidate
                    if i < len(non_digit_args):
                        location = " ".join(non_digit_args[i:]).lower()
                    break
            if store is None:
                store = non_digit_args[0].lower().lstrip("@").strip("<&>")
                if len(non_digit_args) > 1:
                    location = " ".join(non_digit_args[1:]).lower()

        if store and store in STORE_ABBREVIATIONS:
            store = STORE_ABBREVIATIONS[store]

    if store and store not in store_list:
        await ctx.send(f"❌ Unknown store. Valid stores: {', '.join(store_list)}")
        return

    cutoff = days_ago_iso(days)
    stores_to_check = [store] if store else store_list
    await ctx.send(f"🔄 Loading restock history...")
    found_any = False

    # Hard cap on rows pulled per store so a single busy store/location can't
    # blow up memory or embed size. We only ever display the most recent
    # ~15 dates anyway, so recent rows are all that matter.
    ROW_LIMIT = 400

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        for s in stores_to_check:
            if location:
                terms = location_search_terms(location)
                or_clauses = " OR ".join(
                    ["LOWER(location) LIKE ? OR LOWER(message_content) LIKE ?"] * len(terms)
                )
                sql = (
                    "SELECT timestamp, message_content, user_id, store, location, channel_id, message_id FROM pings "
                    f"WHERE (store LIKE ? OR store = ?) AND ({or_clauses}) AND timestamp >= ? "
                    "AND channel_id NOT IN (?, ?) ORDER BY timestamp DESC LIMIT ?"
                )
                params = [f"%{s}%", s]
                for t in terms:
                    params.append(f"%{t}%")
                    params.append(f"%{t}%")
                params.extend([cutoff, ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID, ROW_LIMIT])
                cursor = await db.execute(sql, params)
                rows = list(reversed(await cursor.fetchall()))
                if not rows:
                    cursor = await db.execute(
                        "SELECT timestamp, message_content, user_id, store, location, channel_id, message_id FROM pings WHERE store LIKE ? AND timestamp >= ? AND channel_id NOT IN (?, ?) ORDER BY timestamp DESC LIMIT ?",
                        (f"%{s}%", cutoff, ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID, ROW_LIMIT)
                    )
                    rows = list(reversed(await cursor.fetchall()))
                    location_not_found = True
                else:
                    location_not_found = False
            else:
                cursor = await db.execute(
                    "SELECT timestamp, message_content, user_id, store, location, channel_id, message_id FROM pings WHERE store LIKE ? AND timestamp >= ? AND channel_id NOT IN (?, ?) ORDER BY timestamp DESC LIMIT ?",
                    (f"%{s}%", cutoff, ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID, ROW_LIMIT)
                )
                rows = list(reversed(await cursor.fetchall()))
                location_not_found = False

            if not rows:
                continue

            found_any = True
            daily_data = {}
            guild_id = ctx.guild.id if ctx.guild else None
            for (ts, content, uid, ping_store, stored_loc, channel_id, message_id) in rows:
                try:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    # Convert to Central Time (CST/CDT)
                    from zoneinfo import ZoneInfo
                    dt = dt.astimezone(ZoneInfo("America/Chicago"))
                except (ValueError, TypeError):
                    continue
                date_key = dt.strftime("%Y-%m-%d (%a)")
                time_str = dt.strftime("%I:%M %p CT")
                if date_key not in daily_data:
                    daily_data[date_key] = []
                daily_data[date_key].append({
                    "time": time_str,
                    "content": content[:100] if content else None,
                    "user": uid,
                    "channel_id": channel_id,
                    "message_id": message_id,
                    "guild_id": guild_id
                })

            sorted_dates = sorted(daily_data.items())
            recent_dates = sorted_dates[-15:]
            recent_dates.reverse()  # newest first

            # Build per-date text blocks, then pack them into embed-safe chunks.
            # This avoids blindly truncating (and losing/mangling data) once we
            # cross Discord's 4096-char description / 6000-char total limits.
            SAFE_DESC_LIMIT = 3500  # margin below Discord's 4096 hard cap
            MAX_EMBEDS = 4

            blocks = []
            for date_key, entries in recent_dates:
                entries_rev = list(reversed(entries))  # newest pings first
                times = [e["time"] for e in entries_rev]
                time_range = f"{times[0]}" if len(times) == 1 else f"{times[0]} - {times[-1]}"
                block = f"**{date_key}** — {len(entries)} ping(s) @ {time_range}\n"

                for e in entries_rev[:3]:
                    if e["content"]:
                        short = e["content"][:80].replace("\n", " ")
                        if e.get("message_id") and e.get("channel_id") and e.get("guild_id"):
                            jump_url = f"https://discord.com/channels/{e['guild_id']}/{e['channel_id']}/{e['message_id']}"
                            block += f"└ [{e['time']}]({jump_url}) <@{e['user']}>: {short}\n"
                        else:
                            block += f"└ `{e['time']}` <@{e['user']}>: {short}\n"

                if len(entries) > 3:
                    block += f"└ ...and {len(entries) - 3} more\n"
                block += "\n"
                blocks.append(block)

            chunks = []
            current = ""
            for block in blocks:
                if current and len(current) + len(block) > SAFE_DESC_LIMIT:
                    chunks.append(current)
                    current = block
                else:
                    current += block
            if current:
                chunks.append(current)
            if not chunks:
                chunks = ["No history to display."]

            total_chunks = len(chunks)
            shown_chunks = chunks[:MAX_EMBEDS]

            for idx, chunk_text in enumerate(shown_chunks):
                title = f"Restock History — {s.title()} (last {days}d)"
                if total_chunks > 1:
                    title += f" [{idx + 1}/{min(total_chunks, MAX_EMBEDS)}]"
                embed = discord.Embed(title=title, description=chunk_text, color=discord.Color.green())

                if idx == len(shown_chunks) - 1:
                    if location_not_found and location:
                        embed.set_footer(text=f"No pings found mentioning '{location}'. Try `!rh {s}` to see all {s} pings.")
                    else:
                        footer = f"Total: {len(rows)} pings across {len(daily_data)} days"
                        if len(sorted_dates) > 15:
                            footer += f" • Showing last 15 of {len(sorted_dates)} dates"
                        if total_chunks > MAX_EMBEDS:
                            footer += f" • Truncated: use `!rh {s} <location>` to narrow results"
                        embed.set_footer(text=footer)

                try:
                    await ctx.send(embed=embed)
                except discord.HTTPException:
                    await ctx.send(f"⚠️ Couldn't display part of the history for **{s}** (too large). Try narrowing with a location, e.g. `!rh {s} <location>`.")
                    break

    if not found_any:
        await ctx.send(f"No pings found in the last {days} days.")


@bot.command(name="addlocation")
@commands.has_role(ADMIN_ROLE_ID)
async def addlocation_cmd(ctx, location_word: str = None):
    """Add a location word so vague mentions get tracked.
    Usage: !addlocation alliance
    When someone says 'alliance' in a store channel, it'll be tracked as that store."""
    if not location_word:
        await ctx.send("Usage: `!addlocation <location_word>`\nExample: `!addlocation alliance`")
        return

    if location_word.lower() not in LOCATION_WORDS:
        LOCATION_WORDS.append(location_word.lower())
        await ctx.send(f"✅ Added **{location_word}** as a location word. When mentioned in a store/hunting channel, it'll be tracked as a ping for that store.")
    else:
        await ctx.send(f"**{location_word}** is already a tracked location word.")


@bot.command(name="removelocation")
@commands.has_role(ADMIN_ROLE_ID)
async def removelocation_cmd(ctx, location_word: str = None):
    """Remove a location word.
    Usage: !removelocation alliance"""
    if not location_word:
        await ctx.send("Usage: `!removelocation <location_word>`")
        return

    if location_word.lower() in LOCATION_WORDS:
        LOCATION_WORDS.remove(location_word.lower())
        await ctx.send(f"✅ Removed **{location_word}** from tracked location words.")
    else:
        await ctx.send(f"**{location_word}** is not a tracked location word.")


@bot.command(name="listlocations")
@commands.has_role(ADMIN_ROLE_ID)
async def listlocations_cmd(ctx):
    """Show all tracked location words."""
    if not LOCATION_WORDS:
        await ctx.send("No location words configured.")
        return

    lines = [f"• {loc}" for loc in sorted(LOCATION_WORDS)]
    embed = discord.Embed(title="Tracked Location Words", description="\n".join(lines), color=discord.Color.blue())
    embed.set_footer(text="When these appear in store/hunting channels, they're tracked as pings for that channel's store.")
    await ctx.send(embed=embed)


@bot.command(name="kickwhitelist", aliases=["kickwl", "inactivewhitelist"])
@commands.has_role(ADMIN_ROLE_ID)
async def kickwhitelist_cmd(ctx, action: str = None, target: str = None):
    """Manage users who can NEVER be kicked by !removeinactives.
    Usage: !kickwhitelist add @user | !kickwhitelist remove @user | !kickwhitelist list
    dfwpokeman is permanently exempt (built in — unavailable)."""
    if action in ("list", "show", None):
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            cursor = await db.execute(
                "SELECT user_id, added_by, timestamp FROM kick_whitelist ORDER BY timestamp DESC"
            )
            rows = await cursor.fetchall()
        lines = [
            f"• <@{r[0]}> (`{r[0]}`) — added by <@{r[1]}> {fmt_local(r[2])}"
            for r in rows
        ]
        lines += [
            f"• **{m.display_name}** (`{m.id}`) — 🛡️ built-in exempt"
            for m in ctx.guild.members if is_name_kick_exempt(m)
        ]
        embed = discord.Embed(
            title="🛡️ Kick Whitelist",
            description="\n".join(lines) if lines else "*No kick-whitelisted users.*",
            color=discord.Color.green(),
        )
        embed.set_footer(text="These users are never kicked by !removeinactives.")
        await ctx.send(embed=embed)
        return

    if action not in ("add", "remove") or not target:
        await ctx.send("Usage: `!kickwhitelist add/remove @user` or `!kickwhitelist list`")
        return

    member = None
    m = re.match(r"<@!?(\d+)>$", target)
    if m:
        member = ctx.guild.get_member(int(m.group(1)))
    elif target.isdigit():
        member = ctx.guild.get_member(int(target))
    if not member:
        member = ctx.guild.get_member_named(target)
    if not member:
        await ctx.send(f"❌ Could not find member **{target}**.")
        return

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        if action == "add":
            await db.execute(
                "INSERT OR REPLACE INTO kick_whitelist (user_id, added_by, timestamp) VALUES (?, ?, ?)",
                (member.id, ctx.author.id, now_iso()),
            )
            await db.commit()
            await log_admin_action(ctx.author.id, "kickwhitelist_add", member.id, None)
            await ctx.send(f"🛡️ {member.mention} can never be kicked by `!removeinactives`.")
        else:
            await db.execute("DELETE FROM kick_whitelist WHERE user_id = ?", (member.id,))
            await db.commit()
            await log_admin_action(ctx.author.id, "kickwhitelist_remove", member.id, None)
            await ctx.send(
                f"✅ Removed {member.mention} from the kick whitelist.\n"
                "(Built-in exempt users can only be unprotected by editing `KICK_EXEMPT_USERNAMES` in bot.py.)"
            )


@bot.command(name="inactivesearch", aliases=["inactivescan", "inactivelist"])
@commands.has_role(ADMIN_ROLE_ID)
async def inactivesearch_cmd(ctx, days: int = None):
    """List members with no comments or reactions for X days (default 60 = 2 months).
    Usage: !inactivesearch [days]
    Saves the list for !removeinactives."""
    days = days if days and days > 0 else 60
    guild = ctx.guild
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff = cutoff_dt.isoformat()
    scanned_at = now_iso()

    await ctx.send(f"🔄 Scanning for members with no activity since {cutoff_dt.strftime('%m/%d/%Y')}...")

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT user_id, last_seen FROM user_activity")
        last_seen_map = {row[0]: row[1] for row in await cursor.fetchall()}
        cursor = await db.execute("SELECT user_id FROM kick_whitelist")
        kick_wl = {row[0] for row in await cursor.fetchall()}

    results = []
    bots = staff = too_new = 0
    for member in guild.members:
        if member.bot:
            bots += 1
            continue
        if is_staff_or_oak(member):
            staff += 1
            continue
        joined = member.joined_at
        if joined and joined > cutoff_dt:
            too_new += 1
            continue
        last_seen = last_seen_map.get(member.id)
        if last_seen and last_seen >= cutoff:
            continue
        if last_seen:
            try:
                seen_dt = datetime.fromisoformat(last_seen.replace("Z", "+00:00"))
                days_inactive = max(0, (datetime.now(timezone.utc) - seen_dt).days)
            except ValueError:
                days_inactive = days
        else:
            days_inactive = (datetime.now(timezone.utc) - joined).days if joined else days
        results.append((member, last_seen, days_inactive))

    # Most inactive first: never-active entries before oldest last_seen
    results.sort(key=lambda r: (r[1] is not None, r[1] or ""))

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("DELETE FROM inactive_scan")
        await db.executemany(
            "INSERT OR REPLACE INTO inactive_scan (user_id, last_seen, inactive_days, scanned_at) VALUES (?, ?, ?, ?)",
            [(m.id, ls, di, scanned_at) for m, ls, di in results],
        )
        await db.commit()

    embed = discord.Embed(
        title=f"💤 Inactive Members — no activity for {days}+ days",
        color=discord.Color.orange(),
    )
    if not results:
        embed.description = "🎉 No inactive members found!"
    else:
        lines = []
        for member, last_seen, days_inactive in results[:100]:
            shield = " 🛡️" if (member.id in kick_wl or is_name_kick_exempt(member)) else ""
            if last_seen:
                lines.append(
                    f"• **{member.display_name}** (`{member.id}`) — last active "
                    f"{fmt_local(last_seen, '%m/%d/%Y')} ({days_inactive}d ago){shield}"
                )
            else:
                joined_txt = fmt_local(member.joined_at.isoformat(), "%m/%d/%Y") if member.joined_at else "?"
                lines.append(
                    f"• **{member.display_name}** (`{member.id}`) — no tracked activity "
                    f"(joined {joined_txt}){shield}"
                )
        body = "\n".join(lines)
        if len(results) > 100:
            body += f"\n… +{len(results) - 100} more (all saved for kicking)"
        embed.description = body[:3900]
        embed.add_field(name="💤 Inactive", value=f"**{len(results)}**", inline=True)
        embed.add_field(
            name="🚫 Skipped",
            value=f"{bots} bots · {staff} staff · {too_new} joined < {days}d",
            inline=True,
        )
    embed.set_footer(
        text=(
            "Activity = comments or reactions. Staff, bots & new joins excluded. "
            "🛡️ = never kicked. Next: `!removeinactives` (optional: `except @user`)."
        )
    )
    await ctx.send(embed=embed)
    await log_admin_action(ctx.author.id, "inactivesearch", None, f"days={days} results={len(results)}")


@bot.command(name="removeinactives")
@commands.has_role(ADMIN_ROLE_ID)
async def removeinactives_cmd(ctx, *, args: str = ""):
    """Kick members from the last !inactivesearch list (staff/bots/protected are never kicked).
    Usage: !removeinactives
           !removeinactives except @user @user ..."""
    guild = ctx.guild

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT user_id, last_seen, inactive_days, scanned_at FROM inactive_scan ORDER BY inactive_days DESC"
        )
        scan = await cursor.fetchall()

    if not scan:
        await ctx.send("ℹ️ No saved inactive list. Run `!inactivesearch` first.")
        return

    # Parse exceptions: !removeinactives except @user <name> <id> ...
    tokens = args.split()
    except_ids = set()
    if tokens:
        if tokens[0].lower().rstrip(":") != "except":
            await ctx.send("Usage: `!removeinactives` or `!removeinactives except @user @user ...`")
            return
        for token in tokens[1:]:
            uid = None
            m = re.match(r"<@!?(\d+)>$", token)
            if m:
                uid = int(m.group(1))
            elif token.isdigit():
                uid = int(token)
            else:
                named = guild.get_member_named(token)
                if named:
                    uid = named.id
                else:
                    folded = token.casefold()
                    for sid, _, _, _ in scan:
                        sm = guild.get_member(sid)
                        if sm and folded in (sm.name.casefold(), sm.display_name.casefold()):
                            uid = sid
                            break
            if uid is None:
                await ctx.send(
                    f"❌ Could not resolve `{token}` to a member on the inactive list. **No one was kicked.**"
                )
                return
            except_ids.add(uid)

    kicked, kept_except, kept_protected, gone, failed = [], [], [], [], []
    scanned_at = scan[0][3]

    for uid, last_seen, inactive_days, _ in scan:
        member = guild.get_member(uid)
        if not member:
            gone.append(uid)
            continue
        if member.bot or is_staff_or_oak(member):
            continue  # defensive — scan already excludes these
        if uid in except_ids:
            kept_except.append(member.display_name)
            continue
        if await is_kick_protected(member):
            kept_protected.append(member.display_name)
            continue
        try:
            await member.send(
                f"👋 You've been removed from **{guild.name}** for inactivity "
                f"(no messages or reactions for {inactive_days} days). "
                "You're welcome to rejoin if you'd like to participate again!"
            )
        except discord.HTTPException:
            pass
        try:
            await member.kick(
                reason=f"Inactive {inactive_days}d+ (no messages/reactions) — !removeinactives by {ctx.author}"
            )
            kicked.append(member.display_name)
            await log_admin_action(
                ctx.author.id, "kick_inactive", uid, f"inactive {inactive_days}d (scan {scanned_at})"
            )
        except discord.Forbidden:
            failed.append(f"{member.display_name} (missing permission/role hierarchy)")

    embed = discord.Embed(
        title="🧹 Inactive Cleanup",
        color=discord.Color.red() if kicked else discord.Color.blurple(),
        description=f"**Kicked {len(kicked)}** member(s) from a list scanned {fmt_local(scanned_at)}.",
    )
    if kicked:
        embed.add_field(name=f"👢 Kicked ({len(kicked)})", value="\n".join(f"• {n}" for n in kicked)[:1020], inline=False)
    if kept_except:
        embed.add_field(name=f"✋ Kept — except ({len(kept_except)})", value="\n".join(f"• {n}" for n in kept_except)[:1020], inline=False)
    if kept_protected:
        embed.add_field(name=f"🛡️ Protected ({len(kept_protected)})", value="\n".join(f"• {n}" for n in kept_protected)[:1020], inline=False)
    if failed:
        embed.add_field(name=f"❌ Failed ({len(failed)})", value="\n".join(f"• {n}" for n in failed)[:1020], inline=False)
    if gone:
        embed.add_field(name="👻 Already gone", value=f"{len(gone)} member(s) had already left the server.", inline=False)
    embed.set_footer(text=f"Kicked by {ctx.author} · run !inactivesearch to refresh the list")
    await ctx.send(embed=embed)


@bot.command(name="givehunter", aliases=["grantHunter", "addhunter", "huntergrant"])
@commands.has_role(ADMIN_ROLE_ID)
async def givehunter_cmd(ctx, member: discord.Member = None, *, reason: str = "manual grant"):
    """Manually grant Pokemon Hunter (Admin only). Logs who granted it.
    Usage: !givehunter @user [reason]
    Example: !givehunter @Member verified in ticket #123
    """
    if not member:
        await ctx.send("Usage: `!givehunter @user [reason]`")
        return
    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        await ctx.send("❌ Pokemon Hunter role not found.")
        return
    if hunter_role in member.roles:
        await ctx.send(f"ℹ️ {member.mention} already has **Pokemon Hunter**.")
        return
    try:
        await member.add_roles(hunter_role, reason=f"Manual grant by {ctx.author}: {reason}"[:500])
    except discord.Forbidden:
        await ctx.send("❌ I can't add that role (check role hierarchy / my permissions).")
        return
    await record_hunter_role_earned(member.id, f"manual:{reason}")
    await log_role_grant(member.id, "grant", reason, "manual_give", ctx.author.id, None)
    await remove_hunting_noob(member)
    await log_admin_action(ctx.author.id, "givehunter", member.id, reason)
    await ctx.send(f"✅ Granted **Pokemon Hunter** to {member.mention} by {ctx.author.mention}.\nReason: {reason}")


@bot.command(name="removehunter", aliases=["revokeHunter", "delhunter", "hunterremove"])
@commands.has_role(ADMIN_ROLE_ID)
async def removehunter_cmd(ctx, member: discord.Member = None, *, reason: str = "manual revoke"):
    """Manually remove Pokemon Hunter (Admin only). Logs who removed it.
    Usage: !removehunter @user [reason]
    Example: !removehunter @Member fake pings — see #mod-log
    """
    if not member:
        await ctx.send("Usage: `!removehunter @user [reason]`")
        return
    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        await ctx.send("❌ Pokemon Hunter role not found.")
        return
    if hunter_role not in member.roles:
        await ctx.send(f"ℹ️ {member.mention} does not have **Pokemon Hunter**.")
        return
    # Protect whitelist unless admin explicitly removes
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT 1 FROM whitelist WHERE user_id = ?", (member.id,))
        is_wl = await cursor.fetchone() is not None
    if is_wl and not any(r.id == ADMIN_ROLE_ID for r in ctx.author.roles):
        await ctx.send(f"⛔ {member.mention} is **whitelisted**. Only Admin can remove them.")
        return
    try:
        await member.remove_roles(hunter_role, reason=f"Manual revoke by {ctx.author}: {reason}"[:500])
    except discord.Forbidden:
        await ctx.send("❌ I can't remove that role (check role hierarchy / my permissions).")
        return
    await log_role_grant(member.id, "revoke", reason, "manual_remove", ctx.author.id, None)
    await assign_hunting_noob(member)
    await log_admin_action(ctx.author.id, "removehunter", member.id, reason)
    await ctx.send(f"🔻 Removed **Pokemon Hunter** from {member.mention} by {ctx.author.mention}.\nReason: {reason}")


@bot.command(name="restorehunters")
@commands.has_role(ADMIN_ROLE_ID)
async def restorehunters_cmd(ctx, *names):
    """Restore the Pokemon Hunter role (and verify pings) for listed users.
    Usage: !restorehunters <name> <name> ...
    With no names, restores the last batch removed by maintenance."""
    DEFAULT_NAMES = [
        "Reaper120", "Dan Wormald", "AnjunaMami", "Squeak3k", "mg1309",
        "TheBlse", "mattie lite", "ValentinesLay", "PullGameStrong", "Britt",
        "Kcapdog", "justhh.", "BAKA", "DucaDoan", "fboriginal",
    ]
    names = list(names) if names else DEFAULT_NAMES

    hunter_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID)
    if not hunter_role:
        await ctx.send("❌ Pokemon Hunter role not found.")
        return

    await ctx.send("🔄 Restoring Pokemon Hunter role...")
    restored = []
    not_found = []
    for name in names:
        member = ctx.guild.get_member_named(name)
        if not member:
            member = discord.utils.get(ctx.guild.members, name=name)
        if not member:
            not_found.append(name)
            continue
        if hunter_role not in member.roles:
            await member.add_roles(hunter_role, reason="Manual restore by admin")
        await record_hunter_role_earned(member.id, "manual_restore")
        await log_role_grant(member.id, "grant", f"manual restore by {ctx.author.id}", "manual_restore", ctx.author.id)
        total = await count_total("pings", member.id, only_counted=True)
        await remove_hunting_noob(member)
        restored.append(f"<@{member.id}> ({name}) — {total} pings")

    msg = "✅ **Restored Pokemon Hunter:**\n" + "\n".join(restored)
    if not_found:
        msg += "\n\n⚠️ **Not found (check spelling):** " + ", ".join(not_found)
    await ctx.send(msg)


@bot.command(name="setrules", aliases=["bindrules", "rulesmsg"])
@commands.has_role(ADMIN_ROLE_ID)
async def setrules_cmd(ctx, *args):
    """Bind the official rules message (check mark → Trainer + Hunting Noob).

    Usage:
      !setrules <message link>
      !setrules (reply to the rules message)
      !setrules force <link>
      !setrules status
    """
    args = list(args or [])
    force = False
    if args and args[0].lower() == "force":
        force = True
        args = args[1:]
    link_or_id = args[0] if args else None

    if link_or_id and link_or_id.lower() in ("status", "show", "info"):
        msg_id, ch_id = await resolve_rules_message(ctx.guild)
        if msg_id:
            await ctx.send(
                f"✅ Rules message bound\n"
                f"Channel: `{ch_id}`\nMessage: `{msg_id}`\n"
                f"Jump: https://discord.com/channels/{ctx.guild.id}/{ch_id}/{msg_id}"
            )
        else:
            await ctx.send("❌ No rules message bound. Use `!setrules <message link>`.")
        return

    channel_id = None
    message_id = None

    if link_or_id:
        channel_id, message_id = parse_message_link(link_or_id)
        if not message_id:
            await ctx.send("❌ Could not parse that. Paste a Discord message link.")
            return
    elif ctx.message.reference and ctx.message.reference.message_id:
        message_id = ctx.message.reference.message_id
        channel_id = ctx.message.reference.channel_id
    else:
        await ctx.send(
            "Usage: `!setrules <message link>` or reply to the rules post with `!setrules`.\n"
            "Right-click the rules message → **Copy Message Link**."
        )
        return

    # Verify it really is the rules post
    channel = ctx.guild.get_channel(channel_id) if channel_id else ctx.channel
    if not channel:
        await ctx.send("❌ Channel not found.")
        return
    try:
        msg = await channel.fetch_message(message_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        await ctx.send("❌ Could not fetch that message.")
        return

    if not force and not _is_official_rules_message(msg):
        await ctx.send(
            "⚠️ That message doesn't look like the official rules post "
            "(needs \"Rules of the Discord\" + check-mark text). "
            "Use `!setrules force <link>` to bind anyway."
        )
        return

    await set_setting("rules_channel_id", str(channel.id))
    await set_setting("rules_message_id", str(msg.id))
    _rules_msg_cache[ctx.guild.id] = (msg.id, channel.id)
    await log_admin_action(ctx.author.id, "setrules", None, f"channel={channel.id} message={msg.id}")
    await ctx.send(
        f"✅ Bound rules message.\n"
        f"Channel: `{channel.id}` (`#{getattr(channel, 'name', '?')}`)\n"
        f"Message: `{msg.id}`\n"
        f"Check mark on this post → **Pokemon Trainer** + **Hunting Noob** (until Hunter)."
    )


@bot.command(name="assignnoobs")
@commands.has_role(ADMIN_ROLE_ID)
async def assignnoobs_cmd(ctx):
    """Assign Hunting Noob role to all Pokemon Trainer users without Hunter role."""
    guild = ctx.guild
    trainer_role = guild.get_role(POKEMON_TRAINER_ROLE_ID)
    hunter_role = guild.get_role(POKEMON_HUNTER_ROLE_ID)
    noob_role = guild.get_role(HUNTING_NOOB_ROLE_ID)
    if not trainer_role or not hunter_role or not noob_role:
        await ctx.send("❌ Could not find Trainer, Hunter, or Noob role.")
        return

    assigned = 0
    skipped = 0
    for member in guild.members:
        if member.bot:
            continue
        if trainer_role not in member.roles:
            skipped += 1
            continue
        if hunter_role in member.roles:
            skipped += 1
            continue
        if noob_role in member.roles:
            skipped += 1
            continue
        try:
            await member.add_roles(noob_role, reason="Hunting Noob assignment for Trainers")
            assigned += 1
        except discord.Forbidden:
            pass

    await ctx.send(f"✅ Assigned **Hunting Noob** to {assigned} users (Pokemon Trainer role holders). Skipped {skipped}.")


@bot.command(name="addping")
@commands.has_role(ADMIN_ROLE_ID)
async def addping_cmd(ctx, member: discord.Member = None, count: int = None):
    """Add pings to a user's record (Admin only).
    Usage: !addping @user <count>
    Example: !addping @Reaper120 5"""
    if not member or count is None:
        await ctx.send("Usage: `!addping @user <count>`\nExample: `!addping @Reaper120 5`")
        return
    if count < 0:
        await ctx.send("❌ Count must be 0 or more.")
        return
    if count > 100:
        await ctx.send("❌ Max 100 pings per call.")
        return

    now = now_iso()
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        for _ in range(count):
            await db.execute(
                "INSERT INTO pings (user_id, channel_id, store, mention_type, timestamp, message_content, location, message_id, channel_name, has_photo, counts_for_grant, reject_reason, added_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (member.id, ctx.channel.id, "manual", "manual", now, "Manually added ping", None, None,
                 getattr(ctx.channel, "name", None), 0, 1, None, ctx.author.id)
            )
        await db.commit()

    await log_admin_action(ctx.author.id, "addping", member.id, f"count={count} channel={ctx.channel.id}")
    total = await count_total("pings", member.id, only_counted=True)
    await ctx.send(
        f"✅ Added **{count}** ping(s) to {member.mention} (by {ctx.author.mention}). "
        f"Counted total: **{total}**."
    )
    await check_grant_access(member.id, ctx.guild)


@bot.command(name="fixlocations")
@commands.has_role(ADMIN_ROLE_ID)
async def fixlocations_cmd(ctx):
    """Re-extract location data for all existing pings without deleting anything."""
    await ctx.send("🔄 Fixing locations for existing pings...")
    updated = 0
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT id, message_content FROM pings")
        rows = await cursor.fetchall()
        for (ping_id, content) in rows:
            new_loc = extract_location_from_text(content)
            await db.execute("UPDATE pings SET location = ? WHERE id = ?", (new_loc, ping_id))
            updated += 1
        await db.commit()
    await ctx.send(f"✅ Updated location data for **{updated}** pings.")


@bot.command(name="stopscan")
@commands.has_role(ADMIN_ROLE_ID)
async def stopscan_cmd(ctx):
    """Force-reset the scan lock if a previous scan got stuck.
    Usage: !stopscan"""
    global scan_in_progress
    scan_in_progress = False
    await ctx.send("✅ Scan lock reset. You can now run `!fixlinks` or `!backfill`.")


@bot.command(name="fixlinks")
@commands.has_role(ADMIN_ROLE_ID)
async def fixlinks_cmd(ctx, days: int = 14):
    """Add jump-link message IDs to existing pings that don't have them.
    Usage: !fixlinks
    Usage: !fixlinks 7  (only last 7 days)"""
    global scan_in_progress
    if scan_in_progress:
        await ctx.send("❌ A scan is already running. Use `!stopscan` if it's stuck.")
        return
    scan_in_progress = True

    await ctx.send(f"🔄 Adding jump links to pings from the last {days} days...")
    if days > 14:
        await ctx.send("💡 Tip: Use `!fixlinks <days>` to scan a smaller window if this hangs.")
    progress_msg = await ctx.send("📡 Starting...")
    updated = 0

    cutoff = days_ago_iso(days)

    try:
        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
            cursor = await db.execute(
                "SELECT id, user_id, channel_id, timestamp, message_content FROM pings WHERE message_id IS NULL AND timestamp >= ? ORDER BY timestamp DESC",
                (cutoff,)
            )
            pings_to_fix = await cursor.fetchall()

        if not pings_to_fix:
            await ctx.send("✅ All pings already have jump links.")
            return

        await ctx.send(f"Found **{len(pings_to_fix)}** pings missing jump links. Scanning channels...")

        # Group pings by channel so we fetch each channel's history only once
        pings_by_channel = defaultdict(list)
        for ping in pings_to_fix:
            pings_by_channel[ping[2]].append(ping)

        channels_total = len(pings_by_channel)
        channels_done = 0

        for channel_id, channel_pings in pings_by_channel.items():
            channel = ctx.guild.get_channel(channel_id)
            if not channel:
                continue
            if channel.id in (ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID):
                continue
            try:
                if not channel.permissions_for(ctx.guild.me).read_message_history:
                    continue
            except discord.Forbidden:
                continue

            # Sort pending pings by timestamp so we can walk history once
            channel_pings.sort(key=lambda p: p[3])
            pending = list(channel_pings)

            try:
                oldest_dt = datetime.fromisoformat(channel_pings[0][3].replace("Z", "+00:00"))
                newest_dt = datetime.fromisoformat(channel_pings[-1][3].replace("Z", "+00:00"))
            except (ValueError, TypeError):
                continue

            try:
                async for msg in channel.history(limit=None, after=oldest_dt, before=newest_dt + timedelta(minutes=5)):
                    if msg.author.bot:
                        continue

                    # Try to match this message against remaining pending pings by user + timestamp.
                    # We don't require @location/@oos here because some pings are triggered by store role
                    # mentions (e.g. @Walmart) and don't include those tags.
                    matched_ping = None
                    for ping in pending:
                        ping_id, user_id, _, timestamp, _ = ping
                        if msg.author.id != user_id:
                            continue
                        try:
                            dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                        except (ValueError, TypeError):
                            continue
                        ts_diff = abs((msg.created_at - dt).total_seconds())
                        if ts_diff < 120:
                            matched_ping = ping
                            break

                    if matched_ping:
                        ping_id = matched_ping[0]
                        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
                            await db.execute(
                                "UPDATE pings SET message_id = ? WHERE id = ?",
                                (msg.id, ping_id)
                            )
                            await db.commit()
                        updated += 1
                        pending.remove(matched_ping)
                        if not pending:
                            break
            except Exception as e:
                print(f"fixlinks error in channel {channel_id}: {e}")
                continue

            channels_done += 1
            try:
                await progress_msg.edit(content=f"📡 Channels scanned: {channels_done}/{channels_total} | Updated: {updated}")
            except discord.Forbidden:
                pass

        await progress_msg.edit(content=f"✅ Jump links added! Updated {updated} of {len(pings_to_fix)} pings.")
    except Exception as e:
        await ctx.send(f"❌ Error during fixlinks: {e}")
        raise
    finally:
        scan_in_progress = False


@bot.command(name="backfill")
@commands.has_role(ADMIN_ROLE_ID)
async def backfill_cmd(ctx):
    """Backfill message content for old pings that don't have it.
    Scans Discord history and matches messages to existing ping records."""
    global scan_in_progress
    if scan_in_progress:
        await ctx.send("❌ A scan is already running. Wait for it to finish.")
        return
    scan_in_progress = True

    # Clean up pings from server-announcements
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT id, channel_id FROM pings"
        )
        all_pings = await cursor.fetchall()
        removed = 0
        for (pid, ch_id) in all_pings:
            ch = ctx.guild.get_channel(ch_id)
            if ch and ch.id == 1502087476305461349:
                await db.execute("DELETE FROM pings WHERE id = ?", (pid,))
                removed += 1
        await db.commit()
    if removed > 0:
        await ctx.send(f"🗑️ Removed {removed} pings from server-announcements.")

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("DELETE FROM pings WHERE channel_id IN (?, ?)", (ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID))
        await db.commit()
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute("SELECT id, message_content FROM pings WHERE message_content IS NOT NULL AND message_content != ''")
        all_pings = await cursor.fetchall()
        cleared = 0
        for (pid, content) in all_pings:
            if content and '@location' not in content.lower() and '@oos' not in content.lower():
                await db.execute("DELETE FROM pings WHERE id = ?", (pid,))
                cleared += 1
        await db.commit()
    if cleared > 0:
        await ctx.send(f"🗑️ Deleted {cleared} pings with invalid content.")

    await ctx.send("🔄 Backfilling message content for old pings...")
    progress_msg = await ctx.send("📡 Starting...")
    updated = 0
    scanned = 0

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cursor = await db.execute(
            "SELECT id, user_id, channel_id, store, timestamp FROM pings WHERE message_content IS NULL OR message_content = '' OR message_content = 'None' OR message_id IS NULL"
        )
        pings_to_fix = await cursor.fetchall()

    if not pings_to_fix:
        await ctx.send("✅ All pings already have message content and jump links.")
        scan_in_progress = False
        return

    await ctx.send(f"Found **{len(pings_to_fix)}** pings missing content or jump links. Scanning channels...")

    channel_cache = {}
    for ping_id, user_id, channel_id, store, timestamp in pings_to_fix:
        try:
            dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue

        if channel_id not in channel_cache:
            channel = ctx.guild.get_channel(channel_id)
            if not channel:
                continue
            # Skip excluded channels
            if channel.id in (ANNOUNCEMENTS_CHANNEL_ID, GETROLES_CHANNEL_ID):
                continue
            try:
                if not channel.permissions_for(ctx.guild.me).read_message_history:
                    continue
            except discord.Forbidden:
                continue
            channel_cache[channel_id] = channel

        channel = channel_cache[channel_id]
        scanned += 1

        if scanned % 50 == 0:
            try:
                await progress_msg.edit(content=f"📡 Scanned {scanned}/{len(pings_to_fix)} | Updated: {updated}")
            except discord.Forbidden:
                pass

        try:
            async for msg in channel.history(limit=50, around=dt):
                if msg.author.id == user_id and not msg.author.bot:
                    content_lower = msg.content.lower()
                    if '@location' not in content_lower and '@oos' not in content_lower:
                        continue
                    ts_diff = abs((msg.created_at - dt).total_seconds())
                    if ts_diff < 120:
                        async with aiosqlite.connect(DB_PATH, timeout=30) as db:
                            await db.execute(
                                "UPDATE pings SET message_content = ?, message_id = ? WHERE id = ?",
                                (msg.content[:500], msg.id, ping_id)
                            )
                            await db.commit()
                        updated += 1
                        break
        except (discord.Forbidden, Exception):
            continue

    await progress_msg.edit(content=f"✅ Backfill complete! Updated {updated} of {len(pings_to_fix)} pings.")
    scan_in_progress = False


@bot.command(name="deepbackfill")
@commands.has_role(ADMIN_ROLE_ID)
async def deepbackfill_cmd(ctx, days: int = 7):
    """Scan store channels for past messages and create ping records.
    Usage: !deepbackfill (7 days default)
    Usage: !deepbackfill 14 (last 14 days)"""
    global scan_in_progress
    if scan_in_progress:
        await ctx.send("❌ A scan is already running. Wait for it to finish.")
        return
    scan_in_progress = True

    store_list = CONFIG.get("store_channels", [])
    scan_channels = [s for s in store_list]  # walmart, target, etc.
    half_channels = [c.lower() for c in CONFIG.get("half_ping_channels", [])]
    scan_channels.extend(half_channels)  # success, pulls-and-hits

    # Dynamically find all channels under Ft Worth Area Hunts and Dallas Area Hunts categories
    location_categories = ["ft worth area hunts", "dallas area hunts", "others", "store general info"]
    for cat_name in location_categories:
        category = discord.utils.get(ctx.guild.categories, name=cat_name)
        if not category:
            # Try case-insensitive match
            for cat in ctx.guild.categories:
                if cat.name.lower() == cat_name.lower():
                    category = cat
                    break
        if category:
            for ch in category.text_channels:
                if ch.name not in scan_channels:
                    scan_channels.append(ch.name)

    # Always include these hunting channels
    for ch_name in ["open-hunting"]:
        if ch_name not in scan_channels:
            scan_channels.append(ch_name)

    cutoff = datetime.utcnow() - timedelta(days=days)
    total_added = 0
    total_skipped = 0
    progress_msg = await ctx.send(f"📡 Deep backfilling last {days} days across {len(scan_channels)} channels...")

    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        for channel_name in scan_channels:
            channel = discord.utils.get(ctx.guild.text_channels, name=channel_name)
            if not channel:
                continue
            try:
                if not channel.permissions_for(ctx.guild.me).read_message_history:
                    continue
            except discord.Forbidden:
                continue

            added = 0
            skipped = 0
            seen_messages = set()
            is_store_or_hunting = channel_name in store_list or channel_name in ["open-hunting"] or channel.category and channel.category.name.lower() in location_categories
            async for message in channel.history(limit=2000, after=cutoff):
                if message.author.bot:
                    continue

                content_lower = message.content.lower()

                # Check actual Discord role mentions (like real-time handler does)
                role_names = [r.name.lower() for r in message.role_mentions]
                has_ping = "location" in role_names or "oos" in role_names

                # Also check text-based fallback for users who can't ping the role
                if not has_ping:
                    has_ping = "@location" in content_lower or "@oos" in content_lower

                msg_key = f"{message.author.id}:{message.channel.id}:{message.content[:200]}"
                if msg_key in seen_messages:
                    continue
                seen_messages.add(msg_key)

                matched_stores = []

                if has_ping:
                    # Real store role mentions first (same matching as the live handler)
                    for r in message.role_mentions:
                        m = match_store_role_name(r.name)
                        if m and m not in matched_stores:
                            matched_stores.append(m)
                    for store in store_list:
                        if store in content_lower or store.replace("-", " ") in content_lower:
                            matched_stores.append(store)
                    for abbr, store_channel in STORE_ABBREVIATIONS.items():
                        if abbr in content_lower.split() and store_channel not in matched_stores:
                            matched_stores.append(store_channel)
                    if not matched_stores and channel_name in store_list:
                        matched_stores.append(channel_name)
                    # Also detect pings with location words but no store name
                    if not matched_stores:
                        for loc_word in LOCATION_WORDS:
                            if loc_word in content_lower.split():
                                matched_stores.append(channel_name if channel_name in store_list else "unknown")
                                break

                if not matched_stores and is_store_or_hunting:
                    words = content_lower.split()
                    for loc_word in LOCATION_WORDS:
                        if loc_word in words:
                            if channel_name in store_list:
                                matched_stores.append(channel_name)
                            break
                    if not matched_stores:
                        for store in store_list:
                            if store in content_lower or store.replace("-", " ") in content_lower:
                                matched_stores.append(store)
                    # If in a store channel with a ping, count the channel as the store
                    if not matched_stores and has_ping and channel_name in store_list:
                        matched_stores.append(channel_name)

                # Half-ping channels: photo + text = 0.5 ping (no store mention needed)
                if (channel_name and channel_name.lower() in half_channels and 
                        message.attachments):
                    body = _strip_mentions_for_body(message.content)
                    if body and len(body) >= 2:
                        pw = ping_weight_for_channel(channel_name)
                        logged = await log_ping(
                            message.author.id, message.channel.id, "photo_post", "photo",
                            message.content[:500], None, message.id,
                            channel_name=channel_name,
                            has_photo=True,
                            counts_for_grant=True,
                            reject_reason=None,
                            ping_weight=pw,
                        )
                        if logged:
                            total_added += 1
                        continue

                if not matched_stores:
                    continue

                # In open-hunting, Trainers (non-Hunters) need a photo; Hunters may text-report
                if channel_name == "open-hunting" and not message.attachments:
                    h_role = ctx.guild.get_role(POKEMON_HUNTER_ROLE_ID) if ctx.guild else None
                    author_roles = getattr(message.author, "roles", [])
                    if not (h_role and h_role in author_roles):
                        continue

                mention_type = "location" if has_ping else "location"

                cursor = await db.execute(
                    "SELECT id FROM pings WHERE user_id = ? AND channel_id = ? AND timestamp >= ?",
                    (message.author.id, message.channel.id, cutoff.isoformat())
                )
                existing = await cursor.fetchall()
                existing_times = set()
                for (eid,) in existing:
                    pass

                msg_time = message.created_at
                skip = False
                for (eid,) in existing:
                    cursor2 = await db.execute("SELECT timestamp, message_content FROM pings WHERE id = ?", (eid,))
                    row = await cursor2.fetchone()
                    if row:
                        try:
                            existing_dt = datetime.fromisoformat(row[0].replace("Z", "+00:00")).replace(tzinfo=None)
                            existing_content = (row[1] or "")[:200]
                            if abs((msg_time - existing_dt).total_seconds()) < 60 and existing_content == message.content[:200]:
                                skip = True
                                break
                        except (ValueError, TypeError):
                            pass

                if skip:
                    skipped += 1
                    continue

                mention_type = "location" if "location" in role_names else "oos"

                # Extract location from message
                loc = extract_location_from_text(message.content)

                for store in matched_stores:
                    await db.execute(
                        "INSERT INTO pings (user_id, channel_id, store, mention_type, timestamp, message_content, location, message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (message.author.id, message.channel.id, store, mention_type, message.created_at.isoformat(), message.content[:500], loc, message.id)
                    )
                    added += 1
                await db.commit()  # release DB lock after each message

            total_added += added
            total_skipped += skipped
            if added > 0:
                try:
                    await progress_msg.edit(content=f"📡 Scanned #{channel_name}: +{added} pings | Total: {total_added}")
                except discord.Forbidden:
                    pass

        await db.commit()

    await progress_msg.edit(content=f"✅ Deep backfill complete! Added **{total_added}** pings across {len(scan_channels)} channels ({total_skipped} skipped as duplicates).")
    scan_in_progress = False


@bot.event
async def on_command_error(ctx, error):
    unauthorized_cmds = ("addping", "whitelist", "resetpings", "resetallpings", "resetleaderboard", "restorehunters", "set", "settings", "pingreport", "pingrep", "phistory", "photolog", "photos", "photohistory", "photoreport", "preport")
    cmd_name = ctx.command.qualified_name if ctx.command else ""

    if isinstance(error, (commands.MissingRole, commands.MissingAnyRole)):
        if cmd_name in unauthorized_cmds or isinstance(error, (commands.MissingRole, commands.MissingAnyRole)):
            await log_admin_action(
                ctx.author.id, f"denied:{cmd_name}", None,
                f"tried {ctx.message.content[:200]}"
            )
            # Reply to the attempt (same message tags offender + @aztekbeast for the audit log)
            try:
                await ctx.message.reply(
                    f"🚫 {ctx.author.mention} tried `!{cmd_name}` without Admin/Mod. "
                    f"<@{AZTEK_USER_ID}> — unauthorized access attempt.",
                    mention_author=True,
                )
            except discord.HTTPException:
                await ctx.send(
                    f"🚫 {ctx.author.mention} tried `!{cmd_name}` without Admin/Mod. "
                    f"<@{AZTEK_USER_ID}> — unauthorized access attempt."
                )
            return
        await ctx.send("❌ You don't have permission to use that command.")
    elif isinstance(error, commands.CheckFailure):
        await ctx.send(f"❌ {error}")
    elif isinstance(error, commands.MemberNotFound):
        await ctx.send("❌ Member not found. Try `@mention`, username, or user ID.")
    else:
        await ctx.send(f"❌ Error: {error}")


# ─── Run ─────────────────────────────────────────────────────────────────────

async def main():
    await init_db()
    async with bot:
        await bot.start(TOKEN)

if __name__ == "__main__":
    asyncio.run(main())
