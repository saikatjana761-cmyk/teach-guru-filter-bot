
import os
import re
import sqlite3
import time
import logging

from collections import defaultdict, deque

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)

from telegram.constants import ChatType

from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    ContextTypes,
    filters
)

# =====================================
# CONFIGURATION
# =====================================

TOKEN = os.getenv("BOT_TOKEN")

OWNER_ID = 123456789  # Replace with your Telegram ID

DB_NAME = "filters.db"

ANTISPAM_LIMIT = 6
ANTISPAM_WINDOW = 10
ANTISPAM_MUTE_TIME = 60

spam_tracker = defaultdict(deque)
muted_users = {}

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

logger = logging.getLogger(__name__)


# =====================================
# DATABASE CONNECTION
# =====================================

def db():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# =====================================
# DATABASE SETUP
# =====================================

def setup_db():

    with db() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS filters (
                chat_id INTEGER,
                keyword TEXT,
                reply TEXT,
                PRIMARY KEY (chat_id, keyword)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS button_filters (
                chat_id INTEGER,
                keyword TEXT,
                reply TEXT,
                button_text TEXT,
                button_url TEXT,
                PRIMARY KEY (chat_id, keyword)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS media_filters (
                chat_id INTEGER,
                media_type TEXT,
                reply TEXT,
                PRIMARY KEY (chat_id, media_type)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                chat_id INTEGER PRIMARY KEY,
                welcome TEXT DEFAULT '',
                antispam INTEGER DEFAULT 0,
                auto_filter INTEGER DEFAULT 1
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_config (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS start_buttons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                button_text TEXT,
                button_url TEXT,
                position INTEGER
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                chat_type TEXT,
                title TEXT
            )
        """)

        # Database migration

        columns = [
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(settings)"
            ).fetchall()
        ]

        if "auto_filter" not in columns:
            conn.execute("""
                ALTER TABLE settings
                ADD COLUMN auto_filter INTEGER DEFAULT 1
            """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_filters_chat
            ON filters(chat_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_media_chat
            ON media_filters(chat_id)
        """)


# =====================================
# SETTINGS MANAGEMENT
# =====================================

def get_settings(chat_id):

    with db() as conn:

        conn.execute("""
            INSERT OR IGNORE INTO settings(chat_id)
            VALUES (?)
        """, (chat_id,))

        row = conn.execute("""
            SELECT welcome, antispam, auto_filter
            FROM settings
            WHERE chat_id=?
        """, (chat_id,)).fetchone()

    return tuple(row)


# =====================================
# CHAT TRACKING
# =====================================

def track_chat(update):

    chat = update.effective_chat

    if not chat or chat.type == ChatType.PRIVATE:
        return

    with db() as conn:

        conn.execute("""
            INSERT OR REPLACE INTO chats
            (chat_id, chat_type, title)
            VALUES (?, ?, ?)
        """, (
            chat.id,
            chat.type,
            chat.title or ""
        ))
# =====================================
# OWNER CHECK
# =====================================

def is_owner(update):

    user = update.effective_user

    return bool(user and user.id == OWNER_ID)


# =====================================
# ADMIN CHECK
# =====================================

async def is_admin(update, context):

    user = update.effective_user
    chat = update.effective_chat

    if not user or not chat:
        return False

    if user.id == OWNER_ID:
        return True

    if chat.type == ChatType.PRIVATE:
        return False

    try:

        member = await context.bot.get_chat_member(
            chat.id,
            user.id
        )

        return member.status in ("administrator", "creator")

    except Exception as error:

        logger.warning("Admin check: %s", error)
        return False


# =====================================
# ADMIN COMMAND DECORATION HELPER
# =====================================

async def require_admin(update, context):

    if not await is_admin(update, context):

        await update.effective_message.reply_text(
            "❌ Only group admins can use this command."
        )

        return False

    return True


# =====================================
# GROUP CHECK
# =====================================

async def require_group(update):

    chat = update.effective_chat

    if not chat or chat.type == ChatType.PRIVATE:

        await update.effective_message.reply_text(
            "❌ This command works only in groups."
        )

        return False

    return True


# =====================================
# SAFE MESSAGE HELPER
# =====================================

async def safe_reply(update, text, **kwargs):

    message = update.effective_message

    if message:
        return await message.reply_text(
            text,
            **kwargs
        )

    return None


# =====================================
# BOT CONFIGURATION
# =====================================

def get_config(key, default=""):

    with db() as conn:

        row = conn.execute("""
            SELECT value FROM bot_config
            WHERE key=?
        """, (key,)).fetchone()

    return row["value"] if row else default


def set_config(key, value):

    with db() as conn:

        conn.execute("""
            INSERT OR REPLACE INTO bot_config
            (key, value)
            VALUES (?, ?)
        """, (key, value))


# =====================================
# BUTTON KEYBOARD HELPER
# =====================================

def build_keyboard(buttons):

    keyboard = []

    for button in buttons:

        keyboard.append([
            InlineKeyboardButton(
                button["button_text"],
                url=button["button_url"]
            )
        ])

    return InlineKeyboardMarkup(keyboard) if keyboard else None
# =====================================
# START COMMAND
# =====================================

async def start(update, context):

    user = update.effective_user

    if not user:
        return

    message = get_config(
        "start_message",
        "👋 Hello {name}!\n\n"
        "Welcome to Teach Guru Filter Bot.\n"
        "Use /help to see available commands."
    )

    message = message.replace(
        "{name}",
        user.first_name or "User"
    )

    with db() as conn:

        buttons = conn.execute("""
            SELECT button_text, button_url
            FROM start_buttons
            ORDER BY position, id
        """).fetchall()

    keyboard = build_keyboard(buttons)

    await update.effective_message.reply_text(
        message,
        reply_markup=keyboard
    )


# =====================================
# HELP COMMAND
# =====================================

async def help_command(update, context):

    text = """
🤖 TEACH GURU FILTER BOT

📌 BASIC COMMANDS

/start - Start bot
/help - Show commands
/guide - Complete guide
/profile - Your profile

🔎 FILTER COMMANDS

/add keyword reply
/del keyword
/filters

🔘 BUTTON FILTER

/addbutton keyword | reply | button text | URL

🎞 MEDIA FILTER

/addmedia photo reply
/addmedia video reply
/addmedia document reply
/addmedia apk reply
/addmedia pdf reply

⚙️ GROUP SETTINGS

/auto on
/auto off
/welcome Your welcome message
/antispam on
/antispam off
/panel

👑 OWNER COMMANDS

/stats
/clone target_chat_id
/broadcast Your message

🚀 START BUTTONS

/setstart message
/addstartbutton Text | URL
/delstartbutton button_id
/startbuttons
/movestartbutton button_id position
"""

    await safe_reply(update, text)


# =====================================
# GUIDE COMMAND
# =====================================

async def guide(update, context):

    text = """
📖 TEACH GURU FILTER BOT GUIDE

1. Add the bot to your group.
2. Promote the bot as administrator.
3. Give permission to delete messages
   and restrict members if needed.

TEXT FILTER:
Use:
/add hello Welcome to our group

BUTTON FILTER:
Use:
/addbutton hello | Welcome | Visit | https://example.com

MEDIA FILTER:
Use:
/addmedia photo Photos are not allowed.

AUTO FILTER:
/auto on
/auto off

ANTI-SPAM:
/antispam on
/antispam off

WELCOME:
/welcome Welcome {name} to {chat}

ADMIN PANEL:
/panel

For more commands, use /help.
"""

    await safe_reply(update, text)


# =====================================
# PROFILE COMMAND
# =====================================

async def profile(update, context):

    user = update.effective_user

    if not user:
        return

    username = (
        f"@{user.username}"
        if user.username
        else "Not available"
    )

    text = (
        "👤 YOUR PROFILE\n\n"
        f"Name: {user.full_name}\n"
        f"Username: {username}\n"
        f"Telegram ID: {user.id}\n"
        f"Bot Owner: {'Yes' if user.id == OWNER_ID else 'No'}"
    )

    await safe_reply(update, text)
# =====================================
# SET WELCOME MESSAGE
# =====================================

async def set_welcome(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    welcome = update.effective_message.text.partition(" ")[2].strip()

    if not welcome:
        return await safe_reply(
            update,
            "Usage:\n/welcome Welcome {name} to {chat}"
        )

    with db() as conn:

        conn.execute("""
            INSERT OR IGNORE INTO settings(chat_id)
            VALUES (?)
        """, (update.effective_chat.id,))

        conn.execute("""
            UPDATE settings
            SET welcome=?
            WHERE chat_id=?
        """, (
            welcome,
            update.effective_chat.id
        ))

    await safe_reply(
        update,
        "✅ Welcome message updated."
    )


# =====================================
# WELCOME NEW MEMBERS
# =====================================

async def welcome_new_member(update, context):

    result = update.chat_member

    if not result:
        return

    old_status = result.old_chat_member.status
    new_status = result.new_chat_member.status

    if new_status not in ("member", "administrator"):
        return

    if old_status in ("member", "administrator", "creator"):
        return

    chat = update.effective_chat
    user = result.new_chat_member.user

    if not chat or user.is_bot:
        return

    welcome, _, _ = get_settings(chat.id)

    if not welcome:
        return

    message = welcome.replace(
        "{name}",
        user.first_name or "User"
    )

    message = message.replace(
        "{username}",
        f"@{user.username}" if user.username else "User"
    )

    message = message.replace(
        "{id}",
        str(user.id)
    )

    message = message.replace(
        "{chat}",
        chat.title or "Group"
    )

    try:

        await context.bot.send_message(
            chat_id=chat.id,
            text=message
        )

    except Exception as error:

        logger.warning("Welcome error: %s", error)


# =====================================
# SET START MESSAGE
# =====================================

async def set_start(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    message = update.effective_message.text.partition(" ")[2].strip()

    if not message:
        return await safe_reply(
            update,
            "Usage:\n/setstart Your start message"
        )

    set_config("start_message", message)

    await safe_reply(
        update,
        "✅ Start message updated."
    )


# =====================================
# ADD START BUTTON
# =====================================

async def add_start_button(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    raw = update.effective_message.text.partition(" ")[2]

    parts = [x.strip() for x in raw.split("|", 1)]

    if len(parts) != 2 or not all(parts):
        return await safe_reply(
            update,
            "Usage:\n/addstartbutton Text | https://example.com"
        )

    text, url = parts

    if not re.match(r"^https?://", url):
        return await safe_reply(update, "❌ Invalid URL.")

    with db() as conn:

        position = conn.execute("""
            SELECT COALESCE(MAX(position), 0) + 1
            FROM start_buttons
        """).fetchone()[0]

        conn.execute("""
            INSERT INTO start_buttons
            (button_text, button_url, position)
            VALUES (?, ?, ?)
        """, (text, url, position))

    await safe_reply(update, "✅ Start button added.")


# =====================================
# DELETE START BUTTON
# =====================================

async def delete_start_button(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    if not context.args or not context.args[0].isdigit():
        return await safe_reply(
            update,
            "Usage:\n/delstartbutton button_id"
        )

    with db() as conn:

        cursor = conn.execute("""
            DELETE FROM start_buttons
            WHERE id=?
        """, (int(context.args[0]),))

    await safe_reply(
        update,
        "✅ Button deleted."
        if cursor.rowcount
        else "❌ Button not found."
    )


# =====================================
# LIST START BUTTONS
# =====================================

async def list_start_buttons(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    with db() as conn:

        rows = conn.execute("""
            SELECT id, button_text, button_url, position
            FROM start_buttons
            ORDER BY position, id
        """).fetchall()

    if not rows:
        return await safe_reply(update, "No start buttons found.")

    text = "🔘 START BUTTONS\n\n"

    for row in rows:

        text += (
            f"ID: {row['id']}\n"
            f"Text: {row['button_text']}\n"
            f"URL: {row['button_url']}\n"
            f"Position: {row['position']}\n\n"
        )

    await safe_reply(update, text)


# =====================================
# MOVE START BUTTON
# =====================================

async def move_start_button(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    if len(context.args) != 2:
        return await safe_reply(
            update,
            "Usage:\n/movestartbutton button_id position"
        )

    try:
        button_id = int(context.args[0])
        position = int(context.args[1])
    except ValueError:
        return await safe_reply(update, "❌ Invalid numbers.")

    with db() as conn:

        cursor = conn.execute("""
            UPDATE start_buttons
            SET position=?
            WHERE id=?
        """, (position, button_id))

    await safe_reply(
        update,
        "✅ Position updated."
        if cursor.rowcount
        else "❌ Button not found."
    )
# =====================================
# ADD TEXT FILTER
# =====================================

async def add_filter(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    if not raw or " " not in raw:
        return await safe_reply(
            update,
            "Usage:\n/add keyword reply"
        )

    keyword, reply = raw.split(" ", 1)

    keyword = keyword.lower().strip()

    if not keyword or not reply.strip():
        return await safe_reply(update, "❌ Invalid filter.")

    with db() as conn:

        conn.execute("""
            INSERT OR REPLACE INTO filters
            (chat_id, keyword, reply)
            VALUES (?, ?, ?)
        """, (
            update.effective_chat.id,
            keyword,
            reply.strip()
        ))

    await safe_reply(
        update,
        f"✅ Filter added: {keyword}"
    )


# =====================================
# DELETE TEXT FILTER
# =====================================

async def delete_filter(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    if not context.args:
        return await safe_reply(
            update,
            "Usage:\n/del keyword"
        )

    keyword = " ".join(context.args).lower().strip()

    with db() as conn:

        cursor = conn.execute("""
            DELETE FROM filters
            WHERE chat_id=? AND keyword=?
        """, (
            update.effective_chat.id,
            keyword
        ))

    await safe_reply(
        update,
        "✅ Filter deleted."
        if cursor.rowcount
        else "❌ Filter not found."
    )


# =====================================
# LIST FILTERS
# =====================================

async def list_filters(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    with db() as conn:

        text_rows = conn.execute("""
            SELECT keyword FROM filters
            WHERE chat_id=?
            ORDER BY keyword
        """, (update.effective_chat.id,)).fetchall()

        button_rows = conn.execute("""
            SELECT keyword FROM button_filters
            WHERE chat_id=?
            ORDER BY keyword
        """, (update.effective_chat.id,)).fetchall()

        media_rows = conn.execute("""
            SELECT media_type FROM media_filters
            WHERE chat_id=?
            ORDER BY media_type
        """, (update.effective_chat.id,)).fetchall()

    text = "📋 GROUP FILTERS\n\n"

    text += "📝 TEXT FILTERS\n"

    text += (
        "\n".join(row["keyword"] for row in text_rows)
        if text_rows else "None"
    )

    text += "\n\n🔘 BUTTON FILTERS\n"

    text += (
        "\n".join(row["keyword"] for row in button_rows)
        if button_rows else "None"
    )

    text += "\n\n🎞 MEDIA FILTERS\n"

    text += (
        "\n".join(row["media_type"] for row in media_rows)
        if media_rows else "None"
    )

    await safe_reply(update, text[:4000])


# =====================================
# AUTO TEXT FILTER
# =====================================

async def auto_filter(update, context):

    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    if chat.type == ChatType.PRIVATE:
        return

    if user.is_bot:
        return

    _, _, enabled = get_settings(chat.id)

    if not enabled:
        return

    message_text = (message.text or "").lower()

    if not message_text:
        return

    with db() as conn:

        rows = conn.execute("""
            SELECT keyword, reply
            FROM filters
            WHERE chat_id=?
            ORDER BY LENGTH(keyword) DESC
        """, (chat.id,)).fetchall()

        button_rows = conn.execute("""
            SELECT keyword, reply, button_text, button_url
            FROM button_filters
            WHERE chat_id=?
            ORDER BY LENGTH(keyword) DESC
        """, (chat.id,)).fetchall()

    for row in rows:

        if row["keyword"].lower() in message_text:

            await message.reply_text(row["reply"])
            return

    for row in button_rows:

        if row["keyword"].lower() in message_text:

            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    row["button_text"],
                    url=row["button_url"]
                )
            ]])

            await message.reply_text(
                row["reply"],
                reply_markup=keyboard
            )
            return
# =====================================
# ADD BUTTON FILTER
# =====================================

async def add_button(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    raw = update.effective_message.text.partition(" ")[2]

    parts = [x.strip() for x in raw.split("|", 3)]

    if len(parts) != 4 or not all(parts):
        return await safe_reply(
            update,
            "Usage:\n/addbutton keyword | reply | button text | URL"
        )

    keyword, reply, button_text, button_url = parts

    if not re.match(r"^https?://", button_url):
        return await safe_reply(update, "❌ Invalid button URL.")

    with db() as conn:

        conn.execute("""
            INSERT OR REPLACE INTO button_filters
            (chat_id, keyword, reply, button_text, button_url)
            VALUES (?, ?, ?, ?, ?)
        """, (
            update.effective_chat.id,
            keyword.lower(),
            reply,
            button_text,
            button_url
        ))

    await safe_reply(update, "✅ Button filter added.")


# =====================================
# ADD MEDIA FILTER
# =====================================

async def add_media(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    if " " not in raw:
        return await safe_reply(
            update,
            "Usage:\n/addmedia photo Your reply"
        )

    media_type, reply = raw.split(" ", 1)

    media_type = media_type.lower()

    allowed = (
        "photo",
        "video",
        "document",
        "apk",
        "pdf",
        "audio",
        "voice",
        "animation",
        "sticker"
    )

    if media_type not in allowed:
        return await safe_reply(
            update,
            "❌ Allowed: " + ", ".join(allowed)
        )

    if not reply.strip():
        return await safe_reply(update, "❌ Reply cannot be empty.")

    with db() as conn:

        conn.execute("""
            INSERT OR REPLACE INTO media_filters
            (chat_id, media_type, reply)
            VALUES (?, ?, ?)
        """, (
            update.effective_chat.id,
            media_type,
            reply.strip()
        ))

    await safe_reply(update, "✅ Media filter added.")


# =====================================
# DETECT MEDIA TYPE
# =====================================

def detect_media(message):

    if message.photo:
        return "photo"

    if message.video:
        return "video"

    if message.document:

        name = (message.document.file_name or "").lower()

        if name.endswith(".apk"):
            return "apk"

        if name.endswith(".pdf"):
            return "pdf"

        return "document"

    if message.audio:
        return "audio"

    if message.voice:
        return "voice"

    if message.animation:
        return "animation"

    if message.sticker:
        return "sticker"

    return None


# =====================================
# AUTO MEDIA FILTER
# =====================================

async def auto_media(update, context):

    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    if chat.type == ChatType.PRIVATE or user.is_bot:
        return

    media_type = detect_media(message)

    if not media_type:
        return

    _, _, enabled = get_settings(chat.id)

    if not enabled:
        return

    with db() as conn:

        row = conn.execute("""
            SELECT reply
            FROM media_filters
            WHERE chat_id=? AND media_type=?
        """, (
            chat.id,
            media_type
        )).fetchone()

    if row:
        await message.reply_text(row["reply"])
# =====================================
# AUTO FILTER ON/OFF
# =====================================

async def auto_control(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    if not context.args:
        return await safe_reply(
            update,
            "Usage:\n/auto on\n/auto off"
        )

    value = context.args[0].lower()

    if value not in ("on", "off"):
        return await safe_reply(update, "Use on or off.")

    enabled = 1 if value == "on" else 0

    with db() as conn:

        conn.execute("""
            INSERT OR IGNORE INTO settings(chat_id)
            VALUES (?)
        """, (update.effective_chat.id,))

        conn.execute("""
            UPDATE settings
            SET auto_filter=?
            WHERE chat_id=?
        """, (
            enabled,
            update.effective_chat.id
        ))

    await safe_reply(
        update,
        "✅ Auto Filter ON"
        if enabled else "⛔ Auto Filter OFF"
    )


# =====================================
# ANTI-SPAM ON/OFF
# =====================================

async def antispam(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    if not context.args:
        return await safe_reply(
            update,
            "Usage:\n/antispam on\n/antispam off"
        )

    value = context.args[0].lower()

    if value not in ("on", "off"):
        return await safe_reply(update, "Use on or off.")

    enabled = 1 if value == "on" else 0

    with db() as conn:

        conn.execute("""
            INSERT OR IGNORE INTO settings(chat_id)
            VALUES (?)
        """, (update.effective_chat.id,))

        conn.execute("""
            UPDATE settings
            SET antispam=?
            WHERE chat_id=?
        """, (
            enabled,
            update.effective_chat.id
        ))

    await safe_reply(
        update,
        "🛡 Anti-Spam ON"
        if enabled else "⛔ Anti-Spam OFF"
    )


# =====================================
# ANTI-SPAM CHECK
# =====================================

async def anti_spam_check(update, context):

    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    if chat.type == ChatType.PRIVATE or user.is_bot:
        return

    _, antispam_enabled, _ = get_settings(chat.id)

    if not antispam_enabled:
        return

    try:

        member = await context.bot.get_chat_member(
            chat.id,
            user.id
        )

        if member.status in ("administrator", "creator"):
            return

    except Exception:
        return

    now = time.time()
    key = (chat.id, user.id)

    if muted_users.get(key, 0) > now:
        try:
            await message.delete()
        except Exception:
            pass
        return

    if muted_users.get(key, 0) <= now:
        muted_users.pop(key, None)

    history = spam_tracker[key]

    while history and now - history[0] > ANTISPAM_WINDOW:
        history.popleft()

    history.append(now)

    if len(history) < ANTISPAM_LIMIT:
        return

    history.clear()

    try:

        await message.delete()

        await context.bot.restrict_chat_member(
            chat.id,
            user.id,
            permissions=__import__(
                "telegram"
            ).ChatPermissions(
                can_send_messages=False
            ),
            until_date=int(now + ANTISPAM_MUTE_TIME)
        )

        muted_users[key] = now + ANTISPAM_MUTE_TIME

        await context.bot.send_message(
            chat.id,
            f"🛡 Anti-spam action\n"
            f"User: {user.first_name}\n"
            f"Muted for {ANTISPAM_MUTE_TIME} seconds."
        )

    except Exception as error:

        logger.warning("Anti-spam action failed: %s", error)
# =====================================
# ADMIN CONTROL PANEL
# =====================================

async def panel(update, context):

    if not await require_group(update):
        return

    if not await require_admin(update, context):
        return

    chat_id = update.effective_chat.id

    welcome, antispam, auto_filter_enabled = get_settings(chat_id)

    keyboard = InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "📋 Filters",
                callback_data="panel_filters"
            ),
            InlineKeyboardButton(
                "📊 Statistics",
                callback_data="panel_stats"
            )
        ],

        [
            InlineKeyboardButton(
                "🔄 Auto Filter: "
                + ("ON" if auto_filter_enabled else "OFF"),
                callback_data="panel_auto"
            )
        ],

        [
            InlineKeyboardButton(
                "🛡 Anti-Spam: "
                + ("ON" if antispam else "OFF"),
                callback_data="panel_spam"
            )
        ],

        [
            InlineKeyboardButton(
                "👋 Welcome Settings",
                callback_data="panel_welcome"
            )
        ],

        [
            InlineKeyboardButton(
                "❌ Close",
                callback_data="panel_close"
            )
        ]

    ])

    await update.effective_message.reply_text(
        "⚙️ TEACH GURU ADMIN PANEL\n\n"
        f"Group: {update.effective_chat.title}\n"
        f"Welcome: {'ON' if welcome else 'OFF'}\n"
        f"Auto Filter: {'ON' if auto_filter_enabled else 'OFF'}\n"
        f"Anti-Spam: {'ON' if antispam else 'OFF'}",
        reply_markup=keyboard
    )


# =====================================
# PANEL CALLBACK
# =====================================

async def panel_callback(update, context):

    query = update.callback_query

    if not query:
        return

    if not await is_admin(update, context):
        return await query.answer(
            "❌ Admin only.",
            show_alert=True
        )

    chat = update.effective_chat

    if not chat or chat.type == ChatType.PRIVATE:
        return await query.answer(
            "Group only.",
            show_alert=True
        )

    if query.message.chat_id != chat.id:
        return await query.answer()

    await query.answer()

    chat_id = chat.id

    if query.data == "panel_filters":

        with db() as conn:

            text_count = conn.execute("""
                SELECT COUNT(*) FROM filters
                WHERE chat_id=?
            """, (chat_id,)).fetchone()[0]

            button_count = conn.execute("""
                SELECT COUNT(*) FROM button_filters
                WHERE chat_id=?
            """, (chat_id,)).fetchone()[0]

            media_count = conn.execute("""
                SELECT COUNT(*) FROM media_filters
                WHERE chat_id=?
            """, (chat_id,)).fetchone()[0]

        await query.message.reply_text(
            "📋 FILTERS\n\n"
            f"Text: {text_count}\n"
            f"Button: {button_count}\n"
            f"Media: {media_count}"
        )

    elif query.data == "panel_stats":

        with db() as conn:

            counts = []

            for table in (
                "filters",
                "button_filters",
                "media_filters"
            ):

                count = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE chat_id=?",
                    (chat_id,)
                ).fetchone()[0]

                counts.append(count)

        await query.message.reply_text(
            "📊 GROUP STATISTICS\n\n"
            f"Text filters: {counts[0]}\n"
            f"Button filters: {counts[1]}\n"
            f"Media filters: {counts[2]}"
        )

    elif query.data == "panel_auto":

        _, _, current = get_settings(chat_id)

        new_value = 0 if current else 1

        with db() as conn:

            conn.execute("""
                UPDATE settings
                SET auto_filter=?
                WHERE chat_id=?
            """, (new_value, chat_id))

        await query.message.reply_text(
            "✅ Auto Filter ON"
            if new_value else "⛔ Auto Filter OFF"
        )

        await panel_refresh(query, chat_id)

    elif query.data == "panel_spam":

        _, current, _ = get_settings(chat_id)

        new_value = 0 if current else 1

        with db() as conn:

            conn.execute("""
                UPDATE settings
                SET antispam=?
                WHERE chat_id=?
            """, (new_value, chat_id))

        await query.message.reply_text(
            "🛡 Anti-Spam ON"
            if new_value else "⛔ Anti-Spam OFF"
        )

        await panel_refresh(query, chat_id)

    elif query.data == "panel_welcome":

        welcome, _, _ = get_settings(chat_id)

        await query.message.reply_text(
            "👋 WELCOME SETTINGS\n\n"
            f"Current message:\n{welcome or 'Not configured'}\n\n"
            "Change it using:\n"
            "/welcome Your message"
        )

    elif query.data == "panel_close":

        try:
            await query.message.delete()
        except Exception:
            pass


# =====================================
# REFRESH PANEL
# =====================================

async def panel_refresh(query, chat_id):

    welcome, antispam, auto_enabled = get_settings(chat_id)

    keyboard = InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "📋 Filters",
                callback_data="panel_filters"
            ),
            InlineKeyboardButton(
                "📊 Statistics",
                callback_data="panel_stats"
            )
        ],

        [
            InlineKeyboardButton(
                "🔄 Auto Filter: " + ("ON" if auto_enabled else "OFF"),
                callback_data="panel_auto"
            )
        ],

        [
            InlineKeyboardButton(
                "🛡 Anti-Spam: " + ("ON" if antispam else "OFF"),
                callback_data="panel_spam"
            )
        ],

        [
            InlineKeyboardButton(
                "👋 Welcome Settings",
                callback_data="panel_welcome"
            )
        ],

        [
            InlineKeyboardButton(
                "❌ Close",
                callback_data="panel_close"
            )
        ]

    ])

    await query.message.edit_reply_markup(
        reply_markup=keyboard
    )
# =====================================
# OWNER STATISTICS
# =====================================

async def stats(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    with db() as conn:

        chats = conn.execute("""
            SELECT COUNT(*) FROM chats
        """).fetchone()[0]

        text_filters = conn.execute("""
            SELECT COUNT(*) FROM filters
        """).fetchone()[0]

        button_filters = conn.execute("""
            SELECT COUNT(*) FROM button_filters
        """).fetchone()[0]

        media_filters = conn.execute("""
            SELECT COUNT(*) FROM media_filters
        """).fetchone()[0]

        total_buttons = conn.execute("""
            SELECT COUNT(*) FROM start_buttons
        """).fetchone()[0]

    await safe_reply(
        update,
        "📊 TEACH GURU BOT STATISTICS\n\n"
        f"👥 Groups: {chats}\n"
        f"📝 Text Filters: {text_filters}\n"
        f"🔘 Button Filters: {button_filters}\n"
        f"🎞 Media Filters: {media_filters}\n"
        f"🔗 Start Buttons: {total_buttons}"
    )


# =====================================
# CLONE GROUP SETTINGS
# =====================================

async def clone(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    if not context.args:
        return await safe_reply(
            update,
            "Usage:\n/clone target_chat_id"
        )

    try:
        target_id = int(context.args[0])
    except ValueError:
        return await safe_reply(update, "❌ Invalid chat ID.")

    source_id = update.effective_chat.id

    if source_id == target_id:
        return await safe_reply(update, "❌ Same chat ID.")

    try:

        with db() as conn:

            # Clone text filters
            rows = conn.execute("""
                SELECT keyword, reply
                FROM filters
                WHERE chat_id=?
            """, (source_id,)).fetchall()

            for row in rows:

                conn.execute("""
                    INSERT OR REPLACE INTO filters
                    (chat_id, keyword, reply)
                    VALUES (?, ?, ?)
                """, (
                    target_id,
                    row["keyword"],
                    row["reply"]
                ))

            # Clone button filters
            rows = conn.execute("""
                SELECT keyword, reply, button_text, button_url
                FROM button_filters
                WHERE chat_id=?
            """, (source_id,)).fetchall()

            for row in rows:

                conn.execute("""
                    INSERT OR REPLACE INTO button_filters
                    (chat_id, keyword, reply, button_text, button_url)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    target_id,
                    row["keyword"],
                    row["reply"],
                    row["button_text"],
                    row["button_url"]
                ))

            # Clone media filters
            rows = conn.execute("""
                SELECT media_type, reply
                FROM media_filters
                WHERE chat_id=?
            """, (source_id,)).fetchall()

            for row in rows:

                conn.execute("""
                    INSERT OR REPLACE INTO media_filters
                    (chat_id, media_type, reply)
                    VALUES (?, ?, ?)
                """, (
                    target_id,
                    row["media_type"],
                    row["reply"]
                ))

            # Clone settings
            settings = conn.execute("""
                SELECT welcome, antispam, auto_filter
                FROM settings
                WHERE chat_id=?
            """, (source_id,)).fetchone()

            if settings:

                conn.execute("""
                    INSERT OR REPLACE INTO settings
                    (chat_id, welcome, antispam, auto_filter)
                    VALUES (?, ?, ?, ?)
                """, (
                    target_id,
                    settings["welcome"],
                    settings["antispam"],
                    settings["auto_filter"]
                ))

        await safe_reply(
            update,
            "✅ CLONE COMPLETE\n\n"
            f"Source: {source_id}\n"
            f"Target: {target_id}\n\n"
            "Filters and group settings copied."
        )

    except Exception as error:

        logger.exception("Clone failed")

        await safe_reply(
            update,
            f"❌ Clone failed: {error}"
        )


# =====================================
# OWNER BROADCAST
# =====================================

async def broadcast(update, context):

    if not is_owner(update):
        return await safe_reply(update, "❌ Owner only.")

    message = update.effective_message.text.partition(" ")[2].strip()

    if not message:
        return await safe_reply(
            update,
            "Usage:\n/broadcast Your message"
        )

    with db() as conn:

        rows = conn.execute("""
            SELECT chat_id FROM chats
        """).fetchall()

    sent = 0
    failed = 0

    for row in rows:

        chat_id = row["chat_id"]

        try:

            await context.bot.send_message(
                chat_id=chat_id,
                text=message
            )

            sent += 1

        except Exception as error:

            logger.warning(
                "Broadcast failed for %s: %s",
                chat_id,
                error
            )

            failed += 1

    await safe_reply(
        update,
        "📢 BROADCAST COMPLETE\n\n"
        f"✅ Sent: {sent}\n"
        f"❌ Failed: {failed}\n"
        f"📊 Total: {sent + failed}"
    )
# =====================================
# TRACK GROUP UPDATES
# =====================================

async def track_updates(update, context):

    try:
        track_chat(update)

    except Exception as error:
        logger.warning("Tracking error: %s", error)


# =====================================
# BOT ERROR HANDLER
# =====================================

async def error_handler(update, context):

    logger.exception(
        "Bot error:",
        exc_info=context.error
    )


# =====================================
# MAIN FUNCTION
# =====================================

def main():

    if not TOKEN:
        raise RuntimeError(
            "BOT_TOKEN environment variable is missing."
        )

    if OWNER_ID == 123456789:
        logger.warning(
            "Replace the default OWNER_ID with your Telegram ID."
        )

    setup_db()

    app = (
        Application.builder()
        .token(TOKEN)
        .build()
    )

    # =================================
    # BASIC COMMANDS
    # =================================

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("help", help_command)
    )

    app.add_handler(
        CommandHandler("guide", guide)
    )

    app.add_handler(
        CommandHandler("profile", profile)
    )

    # =================================
    # FILTER COMMANDS
    # =================================

    app.add_handler(
        CommandHandler("add", add_filter)
    )

    app.add_handler(
        CommandHandler("del", delete_filter)
    )

    app.add_handler(
        CommandHandler("filters", list_filters)
    )

    app.add_handler(
        CommandHandler("addbutton", add_button)
    )

    app.add_handler(
        CommandHandler("addmedia", add_media)
    )

    # =================================
    # SETTINGS COMMANDS
    # =================================

    app.add_handler(
        CommandHandler("auto", auto_control)
    )

    app.add_handler(
        CommandHandler("welcome", set_welcome)
    )

    app.add_handler(
        CommandHandler("antispam", antispam)
    )

    app.add_handler(
        CommandHandler("panel", panel)
    )

    # =================================
    # START MESSAGE COMMANDS
    # =================================

    app.add_handler(
        CommandHandler("setstart", set_start)
    )

    app.add_handler(
        CommandHandler("addstartbutton", add_start_button)
    )

    app.add_handler(
        CommandHandler("delstartbutton", delete_start_button)
    )

    app.add_handler(
        CommandHandler("startbuttons", list_start_buttons)
    )

    app.add_handler(
        CommandHandler("movestartbutton", move_start_button)
    )

    # =================================
    # OWNER COMMANDS
    # =================================

    app.add_handler(
        CommandHandler("stats", stats)
    )

    app.add_handler(
        CommandHandler("clone", clone)
    )

    app.add_handler(
        CommandHandler("broadcast", broadcast)
    )

    # =================================
    # CALLBACK HANDLER
    # =================================

    app.add_handler(
        CallbackQueryHandler(panel_callback)
    )

    # =================================
    # WELCOME NEW MEMBERS
    # =================================

    app.add_handler(
        ChatMemberHandler(
            welcome_new_member,
            ChatMemberHandler.CHAT_MEMBER
        )
    )

    # =================================
    # TRACK GROUPS
    # =================================

    app.add_handler(
        MessageHandler(
            filters.ALL,
            track_updates
        ),
        group=-1
    )

    # =================================
    # ANTI-SPAM HANDLER
    # =================================

    app.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            anti_spam_check
        ),
        group=0
    )

    # =================================
    # AUTO MEDIA FILTER
    # =================================

    app.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            auto_media
        ),
        group=1
    )

    # =================================
    # AUTO TEXT FILTER
    # =================================

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            auto_filter
        ),
        group=1
    )

    # =================================
    # ERROR HANDLER
    # =================================

    app.add_error_handler(error_handler)

    # =================================
    # START BOT
    # =================================

    logger.info(
        "Teach Guru Filter Bot is running..."
    )

    print("================================")
    print(" TEACH GURU FILTER BOT")
    print(" STATUS: RUNNING")
    print("================================")

    app.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


# =====================================
# EXECUTION
# =====================================

if __name__ == "__main__":
    main()
