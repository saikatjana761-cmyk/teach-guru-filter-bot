
# ==========================================
# TEACH GURU FILTER BOT
# VERSION 3 - PART 1/15
# IMPORTS & CONFIGURATION
# ==========================================

import os
import re
import sqlite3
import logging
import asyncio

from collections import defaultdict, deque
from time import monotonic
from datetime import datetime, timedelta, timezone

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ChatPermissions,
)

from telegram.constants import ChatType
from telegram.error import TelegramError, Forbidden, RetryAfter

from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ChatMemberHandler,
    ChatJoinRequestHandler,
    ContextTypes,
    filters,
)

# ==========================================
# CONFIGURATION
# ==========================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

OWNER_ID = int(os.getenv("OWNER_ID", "2117701445"))

DB_NAME = os.getenv("DB_NAME", "filters_v3.db")

SPAM_MESSAGE_LIMIT = 6
SPAM_TIME_WINDOW = 5
SPAM_MUTE_SECONDS = 60

SUPPORTED_MEDIA_TYPES = [
    "photo",
    "video",
    "document",
    "audio",
    "voice",
    "animation",
]

# ==========================================
# LOGGER
# ==========================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("TeachGuruFilterBot")

spam_tracker = defaultdict(deque)
# ==========================================
# VERSION 3 - PART 2/15
# DATABASE SETUP
# ==========================================

def db():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def setup_db():
    with db() as conn:

        conn.execute("""
        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY,
            title TEXT,
            chat_type TEXT
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS user_selection (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER,
            chat_type TEXT
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            keyword TEXT,
            reply TEXT,
            UNIQUE(chat_id, keyword)
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS button_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            keyword TEXT,
            reply TEXT,
            button_text TEXT,
            button_url TEXT,
            UNIQUE(chat_id, keyword)
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS media_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            keyword TEXT,
            file_id TEXT,
            media_type TEXT,
            caption TEXT,
            UNIQUE(chat_id, keyword)
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            chat_id INTEGER PRIMARY KEY,
            auto_filter INTEGER DEFAULT 1,
            antispam INTEGER DEFAULT 0,
            welcome TEXT DEFAULT '',
            welcome_enabled INTEGER DEFAULT 1,
            welcome_mode TEXT DEFAULT 'always',
            last_welcome_message_id INTEGER DEFAULT 0,
            approval_mode INTEGER DEFAULT 0
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS welcome_seen (
            chat_id INTEGER,
            user_id INTEGER,
            PRIMARY KEY(chat_id, user_id)
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS start_config (
            id INTEGER PRIMARY KEY CHECK(id=1),
            message TEXT
        )
        """)

        conn.execute("""
        INSERT OR IGNORE INTO start_config(id, message)
        VALUES(1, 'Welcome to Teach Guru Filter Bot!')
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS start_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            button_text TEXT,
            button_url TEXT
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS welcome_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            button_text TEXT,
            button_url TEXT
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS bot_stats (
            key TEXT PRIMARY KEY,
            value INTEGER DEFAULT 0
        )
        """)


def ensure_settings(chat_id):
    with db() as conn:
        conn.execute("""
        INSERT OR IGNORE INTO settings(chat_id)
        VALUES(?)
        """, (chat_id,))


def get_settings(chat_id):
    ensure_settings(chat_id)

    with db() as conn:
        return conn.execute(
            "SELECT * FROM settings WHERE chat_id=?",
            (chat_id,)
        ).fetchone()
# ==========================================
# VERSION 3 - PART 3/15
# ADMIN & CHAT MANAGEMENT
# ==========================================

def is_owner(update):
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


async def is_admin(chat_id, user_id, context):
    try:
        member = await context.bot.get_chat_member(
            chat_id, user_id
        )
        return member.status in ("administrator", "creator")
    except TelegramError:
        return False


async def is_bot_admin(chat_id, context):
    try:
        bot_id = context.bot.id
        member = await context.bot.get_chat_member(
            chat_id, bot_id
        )
        return member.status in ("administrator", "creator")
    except TelegramError:
        return False


def save_chat(chat):
    with db() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO chats
        (chat_id, title, chat_type)
        VALUES (?, ?, ?)
        """, (
            chat.id,
            chat.title or str(chat.id),
            chat.type
        ))


async def track_chat(update, context):
    chat = update.effective_chat

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL,
    ):
        save_chat(chat)


async def register_command(update, context):
    chat = update.effective_chat
    user = update.effective_user

    if not chat or chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL,
    ):
        await update.effective_message.reply_text(
            "এই কমান্ড Group অথবা Channel-এ ব্যবহার করো।"
        )
        return

    if not await is_admin(chat.id, user.id, context):
        await update.effective_message.reply_text(
            "শুধুমাত্র Group/Channel Admin Register করতে পারবে।"
        )
        return

    if not await is_bot_admin(chat.id, context):
        await update.effective_message.reply_text(
            "প্রথমে Bot-কে Admin করো।"
        )
        return

    save_chat(chat)

    await update.effective_message.reply_text(
        f"✅ Registered Successfully!\n"
        f"Name: {chat.title}\n"
        f"ID: {chat.id}"
    )


async def get_user_chats(user_id, chat_type, context):
    with db() as conn:
        rows = conn.execute("""
        SELECT * FROM chats WHERE chat_type=?
        """, (chat_type,)).fetchall()

    result = []

    for row in rows:
        chat_id = row["chat_id"]

        if (
            await is_admin(chat_id, user_id, context)
            and await is_bot_admin(chat_id, context)
        ):
            result.append(row)

    return result


def save_selected_chat(user_id, chat_id, chat_type):
    with db() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO user_selection
        (user_id, chat_id, chat_type)
        VALUES (?, ?, ?)
        """, (user_id, chat_id, chat_type))


def get_selected_chat(user_id):
    with db() as conn:
        return conn.execute("""
        SELECT * FROM user_selection
        WHERE user_id=?
        """, (user_id,)).fetchone()


async def get_managed_chat(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if not user:
        return None

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL,
    ):
        chat_id = chat.id
    else:
        selected = get_selected_chat(user.id)

        if not selected:
            await update.effective_message.reply_text(
                "প্রথমে /start থেকে Group বা Channel Select করো।"
            )
            return None

        chat_id = selected["chat_id"]

    if not await is_admin(chat_id, user.id, context):
        await update.effective_message.reply_text(
            "তুমি এই Chat-এর Admin নও।"
        )
        return None

    if not await is_bot_admin(chat_id, context):
        await update.effective_message.reply_text(
            "Bot-কে Admin করতে হবে।"
        )
        return None

    return chat_id
# ==========================================
# VERSION 3 - PART 3/15
# ADMIN & CHAT MANAGEMENT
# ==========================================

def is_owner(update):
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


async def is_admin(chat_id, user_id, context):
    try:
        member = await context.bot.get_chat_member(
            chat_id, user_id
        )
        return member.status in ("administrator", "creator")
    except TelegramError:
        return False


async def is_bot_admin(chat_id, context):
    try:
        bot_id = context.bot.id
        member = await context.bot.get_chat_member(
            chat_id, bot_id
        )
        return member.status in ("administrator", "creator")
    except TelegramError:
        return False


def save_chat(chat):
    with db() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO chats
        (chat_id, title, chat_type)
        VALUES (?, ?, ?)
        """, (
            chat.id,
            chat.title or str(chat.id),
            chat.type
        ))


async def track_chat(update, context):
    chat = update.effective_chat

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL,
    ):
        save_chat(chat)


async def register_command(update, context):
    chat = update.effective_chat
    user = update.effective_user

    if not chat or chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL,
    ):
        await update.effective_message.reply_text(
            "এই কমান্ড Group অথবা Channel-এ ব্যবহার করো।"
        )
        return

    if not await is_admin(chat.id, user.id, context):
        await update.effective_message.reply_text(
            "শুধুমাত্র Group/Channel Admin Register করতে পারবে।"
        )
        return

    if not await is_bot_admin(chat.id, context):
        await update.effective_message.reply_text(
            "প্রথমে Bot-কে Admin করো।"
        )
        return

    save_chat(chat)

    await update.effective_message.reply_text(
        f"✅ Registered Successfully!\n"
        f"Name: {chat.title}\n"
        f"ID: {chat.id}"
    )


async def get_user_chats(user_id, chat_type, context):
    with db() as conn:
        rows = conn.execute("""
        SELECT * FROM chats WHERE chat_type=?
        """, (chat_type,)).fetchall()

    result = []

    for row in rows:
        chat_id = row["chat_id"]

        if (
            await is_admin(chat_id, user_id, context)
            and await is_bot_admin(chat_id, context)
        ):
            result.append(row)

    return result


def save_selected_chat(user_id, chat_id, chat_type):
    with db() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO user_selection
        (user_id, chat_id, chat_type)
        VALUES (?, ?, ?)
        """, (user_id, chat_id, chat_type))


def get_selected_chat(user_id):
    with db() as conn:
        return conn.execute("""
        SELECT * FROM user_selection
        WHERE user_id=?
        """, (user_id,)).fetchone()


async def get_managed_chat(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if not user:
        return None

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL,
    ):
        chat_id = chat.id
    else:
        selected = get_selected_chat(user.id)

        if not selected:
            await update.effective_message.reply_text(
                "প্রথমে /start থেকে Group বা Channel Select করো।"
            )
            return None

        chat_id = selected["chat_id"]

    if not await is_admin(chat_id, user.id, context):
        await update.effective_message.reply_text(
            "তুমি এই Chat-এর Admin নও।"
        )
        return None

    if not await is_bot_admin(chat_id, context):
        await update.effective_message.reply_text(
            "Bot-কে Admin করতে হবে।"
        )
        return None

    return chat_id
# ==========================================
# VERSION 3 - PART 4/15
# TEXT FILTER SYSTEM
# ==========================================

async def add_filter(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    if "|" not in raw:
        await update.effective_message.reply_text(
            "ব্যবহার:\n/add keyword | reply message"
        )
        return

    keyword, reply = raw.split("|", 1)
    keyword = keyword.strip().lower()
    reply = reply.strip()

    if not keyword or not reply:
        await update.effective_message.reply_text(
            "Keyword এবং Reply দুটোই দিতে হবে।"
        )
        return

    with db() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO filters(chat_id, keyword, reply)
        VALUES (?, ?, ?)
        """, (chat_id, keyword, reply))

    await update.effective_message.reply_text(
        f"✅ Text Filter Added: {keyword}"
    )


async def delete_filter(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args:
        await update.effective_message.reply_text(
            "ব্যবহার: /del keyword"
        )
        return

    keyword = " ".join(context.args).lower()

    with db() as conn:
        cursor = conn.execute("""
        DELETE FROM filters
        WHERE chat_id=? AND keyword=?
        """, (chat_id, keyword))

    await update.effective_message.reply_text(
        "✅ Deleted." if cursor.rowcount else "Filter পাওয়া যায়নি।"
    )


async def list_filters(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    with db() as conn:
        rows = conn.execute("""
        SELECT keyword FROM filters
        WHERE chat_id=? ORDER BY keyword
        """, (chat_id,)).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "কোনো Text Filter নেই।"
        )
        return

    result = "\n".join(
        f"• {row['keyword']}" for row in rows
    )

    await update.effective_message.reply_text(
        "🔎 TEXT FILTERS\n\n" + result
    )


async def auto_command(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args or context.args[0].lower() not in ("on", "off"):
        await update.effective_message.reply_text(
            "ব্যবহার: /auto on অথবা /auto off"
        )
        return

    status = int(context.args[0].lower() == "on")

    with db() as conn:
        conn.execute("""
        UPDATE settings SET auto_filter=?
        WHERE chat_id=?
        """, (status, chat_id))

    await update.effective_message.reply_text(
        f"Auto Filter {'ON' if status else 'OFF'}"
    )


# ==========================================
# BUTTON FILTERS
# ==========================================

async def add_button_filter(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()
    parts = [x.strip() for x in raw.split("|")]

    if len(parts) != 4:
        await update.effective_message.reply_text(
            "ব্যবহার:\n"
            "/addbutton keyword | reply | button text | URL"
        )
        return

    keyword, reply, button_text, url = parts

    if not keyword or not reply or not button_text:
        await update.effective_message.reply_text(
            "সব তথ্য পূরণ করো।"
        )
        return

    if not re.match(r"^https?://", url, re.I):
        await update.effective_message.reply_text(
            "সঠিক http/https URL দিতে হবে।"
        )
        return

    with db() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO button_filters
        (chat_id, keyword, reply, button_text, button_url)
        VALUES (?, ?, ?, ?, ?)
        """, (chat_id, keyword.lower(), reply, button_text, url))

    await update.effective_message.reply_text(
        f"✅ Button Filter Added: {keyword}"
    )


async def delete_button_filter(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args:
        await update.effective_message.reply_text(
            "ব্যবহার: /delbutton keyword"
        )
        return

    keyword = " ".join(context.args).lower()

    with db() as conn:
        cursor = conn.execute("""
        DELETE FROM button_filters
        WHERE chat_id=? AND keyword=?
        """, (chat_id, keyword))

    await update.effective_message.reply_text(
        "Deleted." if cursor.rowcount else "Filter পাওয়া যায়নি।"
    )


async def list_button_filters(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    with db() as conn:
        rows = conn.execute("""
        SELECT keyword, button_text FROM button_filters
        WHERE chat_id=?
        """, (chat_id,)).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "কোনো Button Filter নেই।"
        )
        return

    text = "\n".join(
        f"• {r['keyword']} → {r['button_text']}"
        for r in rows
    )

    await update.effective_message.reply_text(
        "🔘 BUTTON FILTERS\n\n" + text
    )
# ==========================================
# VERSION 3 - PART 5/15
# KEYWORD MEDIA FILTER
# ==========================================

def extract_media(message):
    if message.photo:
        return message.photo[-1].file_id, "photo"

    if message.video:
        return message.video.file_id, "video"

    if message.document:
        return message.document.file_id, "document"

    if message.audio:
        return message.audio.file_id, "audio"

    if message.voice:
        return message.voice.file_id, "voice"

    if message.animation:
        return message.animation.file_id, "animation"

    return None, None


async def add_media_filter(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    message = update.effective_message

    if not message.reply_to_message:
        await message.reply_text(
            "প্রথমে Group-এ একটি Media পাঠাও।\n"
            "তারপর সেই Media-তে Reply করে লিখো:\n"
            "/addmedia mic | Here is your Mic"
        )
        return

    raw = message.text.partition(" ")[2].strip()

    if "|" in raw:
        keyword, caption = raw.split("|", 1)
    else:
        keyword, caption = raw, ""

    keyword = keyword.strip().lower()
    caption = caption.strip()

    if not keyword:
        await message.reply_text("Keyword দিতে হবে।")
        return

    file_id, media_type = extract_media(
        message.reply_to_message
    )

    if not file_id:
        await message.reply_text(
            "Reply করা Message-এ supported Media নেই।"
        )
        return

    with db() as conn:
        conn.execute("""
        INSERT OR REPLACE INTO media_filters
        (chat_id, keyword, file_id, media_type, caption)
        VALUES (?, ?, ?, ?, ?)
        """, (chat_id, keyword, file_id, media_type, caption))

    await message.reply_text(
        f"✅ Media Filter Added!\nKeyword: {keyword}"
    )


async def delete_media_filter(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args:
        await update.effective_message.reply_text(
            "ব্যবহার: /delmedia keyword"
        )
        return

    keyword = " ".join(context.args).lower()

    with db() as conn:
        cursor = conn.execute("""
        DELETE FROM media_filters
        WHERE chat_id=? AND keyword=?
        """, (chat_id, keyword))

    await update.effective_message.reply_text(
        "Media Filter Deleted."
        if cursor.rowcount else "Filter পাওয়া যায়নি।"
    )


async def list_media_filters(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    with db() as conn:
        rows = conn.execute("""
        SELECT keyword, media_type FROM media_filters
        WHERE chat_id=?
        """, (chat_id,)).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "কোনো Media Filter নেই।"
        )
        return

    text = "\n".join(
        f"• {r['keyword']} ({r['media_type']})"
        for r in rows
    )

    await update.effective_message.reply_text(
        "📁 MEDIA FILTERS\n\n" + text
    )


async def send_saved_media(chat_id, row, context):
    file_id = row["file_id"]
    media_type = row["media_type"]
    caption = row["caption"] or None

    if media_type == "photo":
        await context.bot.send_photo(
            chat_id, file_id, caption=caption
        )
    elif media_type == "video":
        await context.bot.send_video(
            chat_id, file_id, caption=caption
        )
    elif media_type == "document":
        await context.bot.send_document(
            chat_id, file_id, caption=caption
        )
    elif media_type == "audio":
        await context.bot.send_audio(
            chat_id, file_id, caption=caption
        )
    elif media_type == "voice":
        await context.bot.send_voice(
            chat_id, file_id, caption=caption
        )
    elif media_type == "animation":
        await context.bot.send_animation(
            chat_id, file_id, caption=caption
        )
# ==========================================
# VERSION 3 - PART 6/15
# ADVANCED AUTO FILTER
# ==========================================

async def advanced_auto_filter_message(update, context):
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    ):
        return

    if message.from_user and message.from_user.is_bot:
        return

    if message.text and message.text.startswith("/"):
        return

    settings = get_settings(chat.id)

    if not settings["auto_filter"]:
        return

    content = (
        message.text
        or message.caption
        or ""
    ).lower().strip()

    if not content:
        return

    try:
        with db() as conn:

            media_rows = conn.execute("""
            SELECT * FROM media_filters
            WHERE chat_id=?
            """, (chat.id,)).fetchall()

            button_rows = conn.execute("""
            SELECT * FROM button_filters
            WHERE chat_id=?
            """, (chat.id,)).fetchall()

            text_rows = conn.execute("""
            SELECT * FROM filters
            WHERE chat_id=?
            """, (chat.id,)).fetchall()

        for row in media_rows:
            if row["keyword"] in content:
                await send_saved_media(chat.id, row, context)
                return

        for row in button_rows:
            if row["keyword"] in content:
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

        for row in text_rows:
            if row["keyword"] in content:
                await message.reply_text(row["reply"])
                return

    except TelegramError:
        logger.exception("Auto filter Telegram error")
    except Exception:
        logger.exception("Auto filter error")
# ==========================================
# VERSION 3 - PART 7/15
# WELCOME MANAGEMENT
# ==========================================

async def set_welcome(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    text = update.effective_message.text.partition(" ")[2].strip()

    if not text:
        await update.effective_message.reply_text(
            "ব্যবহার: /setwelcome Welcome {name}"
        )
        return

    with db() as conn:
        conn.execute("""
        UPDATE settings SET welcome=?
        WHERE chat_id=?
        """, (text, chat_id))

    await update.effective_message.reply_text(
        "✅ Welcome Message Saved."
    )


async def delete_welcome(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    with db() as conn:
        conn.execute("""
        UPDATE settings SET welcome=''
        WHERE chat_id=?
        """, (chat_id,))

    await update.effective_message.reply_text(
        "Welcome Message Deleted."
    )


async def welcome_command(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args or context.args[0] not in ("on", "off"):
        await update.effective_message.reply_text(
            "ব্যবহার: /welcome on অথবা /welcome off"
        )
        return

    status = int(context.args[0] == "on")

    with db() as conn:
        conn.execute("""
        UPDATE settings SET welcome_enabled=?
        WHERE chat_id=?
        """, (status, chat_id))

    await update.effective_message.reply_text(
        f"Welcome {'Enabled' if status else 'Disabled'}."
    )


async def welcome_mode_command(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args or context.args[0] not in (
        "always", "once"
    ):
        await update.effective_message.reply_text(
            "ব্যবহার: /welcomemode always অথবা /welcomemode once"
        )
        return

    mode = context.args[0]

    with db() as conn:
        conn.execute("""
        UPDATE settings SET welcome_mode=?
        WHERE chat_id=?
        """, (mode, chat_id))

    await update.effective_message.reply_text(
        f"Welcome Mode: {mode}"
    )


async def show_welcome_message(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    settings = get_settings(chat_id)

    await update.effective_message.reply_text(
        "👋 WELCOME SETTINGS\n\n"
        f"Status: {'ON' if settings['welcome_enabled'] else 'OFF'}\n"
        f"Mode: {settings['welcome_mode']}\n\n"
        f"Message:\n{settings['welcome'] or 'Not Set'}"
    )


def format_welcome_message(text, user, chat):
    name = user.full_name or "Friend"
    username = f"@{user.username}" if user.username else "No username"

    return (
        text.replace("{name}", name)
        .replace("{username}", username)
        .replace("{group}", chat.title or "")
        .replace("{id}", str(user.id))
    )
# ==========================================
# VERSION 3 - PART 8/15
# CUSTOM WELCOME BUTTONS
# ==========================================

async def add_welcome_button(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()
    parts = [p.strip() for p in raw.split("|")]

    if len(parts) != 2:
        await update.effective_message.reply_text(
            "ব্যবহার:\n/addwelcomebutton Button Text | URL"
        )
        return

    button_text, url = parts

    if not button_text or not re.match(r"^https?://", url, re.I):
        await update.effective_message.reply_text(
            "Button Text এবং সঠিক URL দাও।"
        )
        return

    with db() as conn:
        conn.execute("""
        INSERT INTO welcome_buttons
        (chat_id, button_text, button_url)
        VALUES (?, ?, ?)
        """, (chat_id, button_text, url))

    await update.effective_message.reply_text(
        "Welcome Button Added."
    )


async def delete_welcome_buttons(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    with db() as conn:
        conn.execute("""
        DELETE FROM welcome_buttons WHERE chat_id=?
        """, (chat_id,))

    await update.effective_message.reply_text(
        "All Welcome Buttons Deleted."
    )


async def new_member_welcome(update, context):
    message = update.effective_message
    chat = update.effective_chat

    if not message or not message.new_chat_members:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    ):
        return

    settings = get_settings(chat.id)

    if not settings["welcome_enabled"]:
        return

    welcome_text = settings["welcome"]

    if not welcome_text:
        return

    with db() as conn:
        buttons = conn.execute("""
        SELECT button_text, button_url
        FROM welcome_buttons WHERE chat_id=?
        """, (chat.id,)).fetchall()

    keyboard = None

    if buttons:
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    row["button_text"],
                    url=row["button_url"]
                )
            ]
            for row in buttons
        ])

    for user in message.new_chat_members:
        if user.is_bot:
            continue

        if settings["welcome_mode"] == "once":
            with db() as conn:
                existing = conn.execute("""
                SELECT 1 FROM welcome_seen
                WHERE chat_id=? AND user_id=?
                """, (chat.id, user.id)).fetchone()

                if existing:
                    continue

                conn.execute("""
                INSERT OR IGNORE INTO welcome_seen
                (chat_id, user_id) VALUES (?, ?)
                """, (chat.id, user.id))

        text = format_welcome_message(
            welcome_text, user, chat
        )

        try:
            sent = await context.bot.send_message(
                chat_id=chat.id,
                text=text,
                reply_markup=keyboard
            )

            with db() as conn:
                conn.execute("""
                UPDATE settings
                SET last_welcome_message_id=?
                WHERE chat_id=?
                """, (sent.message_id, chat.id))

        except TelegramError:
            logger.exception("Welcome send failed")


async def reset_welcome_seen(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    with db() as conn:
        conn.execute("""
        DELETE FROM welcome_seen WHERE chat_id=?
        """, (chat_id,))

    await update.effective_message.reply_text(
        "Welcome Once History Reset."
    )


async def delete_last_welcome(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    settings = get_settings(chat_id)
    message_id = settings["last_welcome_message_id"]

    if message_id:
        try:
            await context.bot.delete_message(
                chat_id, message_id
            )
        except TelegramError:
            pass

    with db() as conn:
        conn.execute("""
        UPDATE settings
        SET last_welcome_message_id=0
        WHERE chat_id=?
        """, (chat_id,))

    await update.effective_message.reply_text(
        "Last Welcome Message Deleted (if possible)."
    )
# ==========================================
# VERSION 3 - PART 9/15
# ANTI-SPAM SYSTEM
# ==========================================

async def antispam_command(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args or context.args[0] not in ("on", "off"):
        await update.effective_message.reply_text(
            "ব্যবহার: /antispam on অথবা /antispam off"
        )
        return

    status = int(context.args[0] == "on")

    with db() as conn:
        conn.execute("""
        UPDATE settings SET antispam=?
        WHERE chat_id=?
        """, (status, chat_id))

    await update.effective_message.reply_text(
        f"Anti-Spam {'ON' if status else 'OFF'}"
    )


async def antispam_message(update, context):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    ):
        return

    if user.is_bot or (
        message.text and message.text.startswith("/")
    ):
        return

    settings = get_settings(chat.id)

    if not settings["antispam"]:
        return

    if await is_admin(chat.id, user.id, context):
        return

    key = (chat.id, user.id)
    now = monotonic()
    timestamps = spam_tracker[key]

    while timestamps and now - timestamps[0] > SPAM_TIME_WINDOW:
        timestamps.popleft()

    timestamps.append(now)

    if len(timestamps) <= SPAM_MESSAGE_LIMIT:
        return

    try:
        await message.delete()

        until_date = datetime.now(timezone.utc) + timedelta(
            seconds=SPAM_MUTE_SECONDS
        )

        await context.bot.restrict_chat_member(
            chat_id=chat.id,
            user_id=user.id,
            permissions=ChatPermissions(
                can_send_messages=False
            ),
            until_date=until_date
        )

        await context.bot.send_message(
            chat_id=chat.id,
            text=f"🚫 {user.full_name} muted for spam."
        )

    except TelegramError:
        logger.exception("Anti-spam action failed")

    finally:
        spam_tracker.pop(key, None)
# ==========================================
# VERSION 3 - PART 10/15
# APPROVAL MODE
# ==========================================

async def approval_mode_command(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    if not context.args or context.args[0] not in ("on", "off"):
        await update.effective_message.reply_text(
            "ব্যবহার: /approval on অথবা /approval off"
        )
        return

    status = int(context.args[0] == "on")

    with db() as conn:
        conn.execute("""
        UPDATE settings SET approval_mode=?
        WHERE chat_id=?
        """, (status, chat_id))

    await update.effective_message.reply_text(
        f"Join Approval Mode {'ON' if status else 'OFF'}"
    )


async def approval_join_request(update, context):
    request = update.chat_join_request

    if not request:
        return

    settings = get_settings(request.chat.id)

    if not settings["approval_mode"]:
        return

    if not await is_bot_admin(request.chat.id, context):
        return

    try:
        await context.bot.send_message(
            chat_id=OWNER_ID,
            text=(
                "📩 NEW JOIN REQUEST\n\n"
                f"Chat: {request.chat.title}\n"
                f"User: {request.from_user.full_name}\n"
                f"User ID: {request.from_user.id}"
            )
        )
    except TelegramError:
        logger.exception("Could not notify owner")

# ==========================================
# VERSION 3 - PART 11/15
# START MESSAGE & START BUTTONS
# ==========================================


# ==========================================
# GET START MESSAGE
# ==========================================

def get_start_message():

    with db() as conn:
        row = conn.execute("""
            SELECT value
            FROM start_config
            WHERE key = 'start_message'
        """).fetchone()

    if row and row["value"]:
        return row["value"]

    return (
        "👋 Welcome to Teach Guru Filter Bot!\n\n"
        "🤖 I can manage filters, media, buttons, "
        "welcome messages and anti-spam.\n\n"
        "👇 Choose an option below."
    )


# ==========================================
# BUILD START KEYBOARD
# ==========================================

def build_start_keyboard(bot_username):

    keyboard = [

        [
            InlineKeyboardButton(
                "➕ Add me to a Group ➕",
                url=(
                    f"https://t.me/"
                    f"{bot_username}?startgroup=true"
                )
            )
        ],

        [
            InlineKeyboardButton(
                "👥 Select Group",
                callback_data="menu:groups"
            )
        ],

        [
            InlineKeyboardButton(
                "📢 Select Channel",
                callback_data="menu:channels"
            )
        ],

        [
            InlineKeyboardButton(
                "📚 Help & Guide",
                callback_data="menu:help"
            )
        ],

    ]

    # CUSTOM START BUTTONS

    with db() as conn:

        rows = conn.execute("""
            SELECT button_text, button_url
            FROM start_buttons
            ORDER BY id
        """).fetchall()

    for row in rows:

        keyboard.append([
            InlineKeyboardButton(
                row["button_text"],
                url=row["button_url"]
            )
        ])

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# START COMMAND
# ==========================================

async def start_command(update, context):

    message = update.effective_message

    if not message:
        return

    text = get_start_message()

    # GET REAL BOT USERNAME

    bot_info = await context.bot.get_me()

    if not bot_info.username:

        await message.reply_text(
            "❌ Bot username পাওয়া যায়নি। "
            "BotFather থেকে username সেট করো।"
        )

        return

    keyboard = build_start_keyboard(
        bot_info.username
    )

    await message.reply_text(
        text,
        reply_markup=keyboard
    )


# ==========================================
# SET START MESSAGE
# OWNER ONLY
# ==========================================

async def setstart_command(update, context):

    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ Only bot owner can change start message."
        )
        return

    message = update.effective_message

    new_text = message.text.partition(" ")[2].strip()

    if not new_text:

        await message.reply_text(
            "Usage:\n"
            "/setstart Your new start message"
        )

        return

    with db() as conn:

        conn.execute("""
            INSERT OR REPLACE INTO start_config
            (key, value)
            VALUES ('start_message', ?)
        """, (new_text,))

    await message.reply_text(
        "✅ Start message updated successfully."
    )


# ==========================================
# ADD START BUTTON
# OWNER ONLY
# ==========================================

async def addstartbutton_command(update, context):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Only bot owner can add start buttons."
        )

        return

    message = update.effective_message

    data = message.text.partition(" ")[2].strip()

    parts = data.split("|", 1)

    if len(parts) != 2:

        await message.reply_text(
            "Usage:\n"
            "/addstartbutton Button Text | https://example.com"
        )

        return

    button_text = parts[0].strip()
    button_url = parts[1].strip()

    if not button_text or not button_url:

        await message.reply_text(
            "❌ Button text and URL are required."
        )

        return

    if not button_url.startswith(
        ("https://", "http://")
    ):

        await message.reply_text(
            "❌ URL must start with https:// or http://"
        )

        return

    with db() as conn:

        conn.execute("""
            INSERT INTO start_buttons
            (button_text, button_url)
            VALUES (?, ?)
        """, (button_text, button_url))

    await message.reply_text(
        "✅ Start button added successfully."
    )


# ==========================================
# DELETE START BUTTON
# OWNER ONLY
# ==========================================

async def delstartbutton_command(update, context):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Only bot owner can delete start buttons."
        )

        return

    message = update.effective_message

    data = message.text.partition(" ")[2].strip()

    if not data.isdigit():

        await message.reply_text(
            "Usage:\n"
            "/delstartbutton BUTTON_ID"
        )

        return

    button_id = int(data)

    with db() as conn:

        result = conn.execute("""
            DELETE FROM start_buttons
            WHERE id = ?
        """, (button_id,))

    if result.rowcount:

        await message.reply_text(
            "✅ Start button deleted."
        )

    else:

        await message.reply_text(
            "❌ Button ID not found."
        )


# ==========================================
# LIST START BUTTONS
# OWNER ONLY
# ==========================================

async def startbuttons_command(update, context):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Only bot owner can view start buttons."
        )

        return

    with db() as conn:

        rows = conn.execute("""
            SELECT id, button_text, button_url
            FROM start_buttons
            ORDER BY id
        """).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "No custom start buttons found."
        )

        return

    text = "📌 CUSTOM START BUTTONS\n\n"

    for row in rows:

        text += (
            f"🆔 ID: {row['id']}\n"
            f"🔘 Text: {row['button_text']}\n"
            f"🔗 URL: {row['button_url']}\n\n"
        )

    await update.effective_message.reply_text(
        text
    )


# ==========================================
# MOVE START BUTTON
# OWNER ONLY
# ==========================================

async def movestartbutton_command(update, context):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Only bot owner can move start buttons."
        )

        return

    message = update.effective_message

    data = message.text.partition(" ")[2].strip()

    parts = data.split()

    if len(parts) != 2 or not all(
        item.isdigit() for item in parts
    ):

        await message.reply_text(
            "Usage:\n"
            "/movestartbutton BUTTON_ID NEW_POSITION"
        )

        return

    button_id = int(parts[0])
    new_position = int(parts[1])

    if new_position < 1:

        await message.reply_text(
            "❌ Position must be 1 or greater."
        )

        return

    with db() as conn:

        rows = conn.execute("""
            SELECT id
            FROM start_buttons
            ORDER BY id
        """).fetchall()

        ids = [row["id"] for row in rows]

        if button_id not in ids:

            await message.reply_text(
                "❌ Button ID not found."
            )

            return

        ids.remove(button_id)

        index = min(new_position - 1, len(ids))

        ids.insert(index, button_id)

        # Rebuild ordering using temporary IDs

        conn.execute("""
            CREATE TABLE IF NOT EXISTS
            start_button_order (
                button_id INTEGER PRIMARY KEY,
                position INTEGER NOT NULL
            )
        """)

        conn.execute("""
            DELETE FROM start_button_order
        """)

        for position, item_id in enumerate(ids, start=1):

            conn.execute("""
                INSERT INTO start_button_order
                (button_id, position)
                VALUES (?, ?)
            """, (item_id, position))

    await message.reply_text(
        "✅ Button order saved.\n"
        "⚠️ To display this order, the start keyboard "
        "query must use start_button_order."
    )

# ==========================================
# VERSION 3 - PART 12/15
# DASHBOARD & CHAT SELECTION
# ==========================================

def chat_list_keyboard(chats, chat_type):
    keyboard = []

    for chat in chats:
        keyboard.append([
            InlineKeyboardButton(
                f"📁 {chat['title'][:35]}",
                callback_data=f"choose:{chat_type}:{chat['chat_id']}"
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            "🔄 Refresh",
            callback_data=f"refresh:{chat_type}"
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            "🏠 Main Menu",
            callback_data="menu:home"
        )
    ])

    return InlineKeyboardMarkup(keyboard)


def chat_dashboard_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔎 Text Filters", callback_data="feature:text"),
            InlineKeyboardButton("🔘 Button Filters", callback_data="feature:button")
        ],
        [
            InlineKeyboardButton("📁 Media Filters", callback_data="feature:media"),
            InlineKeyboardButton("⚙️ Settings", callback_data="feature:settings")
        ],
        [
            InlineKeyboardButton("👋 Welcome", callback_data="feature:welcome"),
            InlineKeyboardButton("🛡 Anti-Spam", callback_data="feature:antispam")
        ],
        [
            InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")
        ]
    ])


async def show_main_dashboard(query):
    await query.edit_message_text(
        "🤖 TEACH GURU FILTER BOT\n\n"
        "Select an option below:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("👥 Select Group", callback_data="menu:groups")],
            [InlineKeyboardButton("📢 Select Channel", callback_data="menu:channels")],
            [InlineKeyboardButton("📚 Help & Guide", callback_data="menu:help")]
        ])
    )


async def show_group_list(query, context):
    user_id = query.from_user.id

    chats = await get_user_chats(
        user_id, ChatType.SUPERGROUP, context
    )

    chats += await get_user_chats(
        user_id, ChatType.GROUP, context
    )

    if not chats:
        await query.edit_message_text(
            "কোনো Registered Group পাওয়া যায়নি।\n"
            "Bot-কে Admin করে Group-এ /register চালাও।",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")
            ]])
        )
        return

    await query.edit_message_text(
        "👥 SELECT YOUR GROUP",
        reply_markup=chat_list_keyboard(chats, "group")
    )


async def show_channel_list(query, context):
    chats = await get_user_chats(
        query.from_user.id, ChatType.CHANNEL, context
    )

    if not chats:
        await query.edit_message_text(
            "কোনো Registered Channel পাওয়া যায়নি।\n"
            "Bot-কে Admin করে Channel-এ /register চালাও।",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")
            ]])
        )
        return

    await query.edit_message_text(
        "📢 SELECT YOUR CHANNEL",
        reply_markup=chat_list_keyboard(chats, "channel")
    )


async def show_chat_dashboard(query, context, chat_id, chat_type):
    chat = await context.bot.get_chat(chat_id)

    save_chat(chat)
    save_selected_chat(query.from_user.id, chat_id, chat_type)

    await query.edit_message_text(
        "✅ CHAT SELECTED!\n\n"
        f"Name: {chat.title}\n"
        f"ID: {chat_id}\n"
        f"Type: {chat_type}\n\n"
        "Select a management option:",
        reply_markup=chat_dashboard_keyboard()
    )


async def dashboard_callback(update, context):
    query = update.callback_query
    data = query.data

    await query.answer()

    if data == "menu:home":
        await show_main_dashboard(query)

    elif data == "menu:groups":
        await show_group_list(query, context)

    elif data == "menu:channels":
        await show_channel_list(query, context)

    elif data == "menu:help":
        await query.edit_message_text(
            "📚 HELP & GUIDE\n\n"
            "/register - Register Group/Channel\n"
            "/add - Add Text Filter\n"
            "/del - Delete Text Filter\n"
            "/filters - List Text Filters\n"
            "/addbutton - Add Button Filter\n"
            "/addmedia - Add Keyword Media\n"
            "/welcome on/off - Welcome Control\n"
            "/antispam on/off - Anti-Spam\n"
            "/approval on/off - Join Approval",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")
            ]])
        )


async def select_chat_callback(update, context):
    query = update.callback_query
    await query.answer()

    try:
        _, chat_type, raw_id = query.data.split(":")
        chat_id = int(raw_id)
    except (ValueError, TypeError):
        await query.answer("Invalid selection!", show_alert=True)
        return

    if chat_type not in ("group", "channel"):
        await query.answer("Invalid chat type!", show_alert=True)
        return

    if not await is_admin(chat_id, query.from_user.id, context):
        await query.answer("You are not an admin!", show_alert=True)
        return

    if not await is_bot_admin(chat_id, context):
        await query.answer("Bot is not admin!", show_alert=True)
        return

    try:
        await show_chat_dashboard(
            query, context, chat_id, chat_type
        )
    except TelegramError:
        await query.edit_message_text(
            "Chat পাওয়া যায়নি অথবা Bot-এর Permission নেই।"
        )


async def refresh_chat_callback(update, context):
    query = update.callback_query
    await query.answer()

    try:
        chat_type = query.data.split(":")[1]
    except IndexError:
        return

    if chat_type == "group":
        await show_group_list(query, context)
    elif chat_type == "channel":
        await show_channel_list(query, context)
    else:
        await query.edit_message_text("Invalid chat type.")
# ==========================================
# VERSION 3 - PART 13/15
# SETTINGS, CLONE & STATISTICS
# ==========================================

async def settings_command(update, context):
    chat_id = await get_managed_chat(update, context)
    if not chat_id:
        return

    s = get_settings(chat_id)

    await update.effective_message.reply_text(
        "⚙️ SETTINGS\n\n"
        f"Auto Filter: {'ON' if s['auto_filter'] else 'OFF'}\n"
        f"Anti-Spam: {'ON' if s['antispam'] else 'OFF'}\n"
        f"Welcome: {'ON' if s['welcome_enabled'] else 'OFF'}\n"
        f"Approval: {'ON' if s['approval_mode'] else 'OFF'}"
    )


async def clone_command(update, context):
    destination = await get_managed_chat(update, context)
    if not destination:
        return

    if not context.args:
        await update.effective_message.reply_text(
            "ব্যবহার: /clone SOURCE_CHAT_ID"
        )
        return

    try:
        source = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text(
            "সঠিক Chat ID দাও।"
        )
        return

    if source == destination:
        await update.effective_message.reply_text(
            "Source এবং Destination একই হতে পারবে না।"
        )
        return

    if not await is_admin(source, update.effective_user.id, context):
        await update.effective_message.reply_text(
            "Source Chat-এ তোমার Admin Permission নেই।"
        )
        return

    if not await is_bot_admin(source, context):
        await update.effective_message.reply_text(
            "Source Chat-এ Bot Admin নয়।"
        )
        return

    try:
        source_chat = await context.bot.get_chat(source)
        save_chat(source_chat)
    except TelegramError:
        await update.effective_message.reply_text(
            "Source Chat পাওয়া যায়নি।"
        )
        return

    with db() as conn:
        for table in (
            "filters",
            "button_filters",
            "media_filters",
        ):
            conn.execute(
                f"DELETE FROM {table} WHERE chat_id=?",
                (destination,)
            )

        for table in (
            "filters",
            "button_filters",
            "media_filters",
        ):
            columns = {
                "filters": "keyword, reply",
                "button_filters": "keyword, reply, button_text, button_url",
                "media_filters": "keyword, file_id, media_type, caption",
            }[table]

            conn.execute(
                f"""
                INSERT OR REPLACE INTO {table}
                (chat_id, {columns})
                SELECT ?, {columns} FROM {table}
                WHERE chat_id=?
                """,
                (destination, source)
            )

        source_settings = conn.execute("""
        SELECT * FROM settings WHERE chat_id=?
        """, (source,)).fetchone()

        if source_settings:
            conn.execute("""
            UPDATE settings SET
            auto_filter=?,
            antispam=?,
            welcome=?,
            welcome_enabled=?,
            welcome_mode=?,
            approval_mode=?
            WHERE chat_id=?
            """, (
                source_settings["auto_filter"],
                source_settings["antispam"],
                source_settings["welcome"],
                source_settings["welcome_enabled"],
                source_settings["welcome_mode"],
                source_settings["approval_mode"],
                destination
            ))

        conn.execute("""
        DELETE FROM welcome_buttons WHERE chat_id=?
        """, (destination,))

        conn.execute("""
        INSERT INTO welcome_buttons(chat_id, button_text, button_url)
        SELECT ?, button_text, button_url
        FROM welcome_buttons WHERE chat_id=?
        """, (destination, source))

    await update.effective_message.reply_text(
        "✅ Clone Completed.\n"
        "Destination-এর পুরোনো filters replace করা হয়েছে।"
    )


async def stats_command(update, context):
    if not is_owner(update):
        await update.effective_message.reply_text(
            "Owner Only Command."
        )
        return

    with db() as conn:
        chats = conn.execute(
            "SELECT COUNT(*) AS n FROM chats"
        ).fetchone()["n"]

        text_filters = conn.execute(
            "SELECT COUNT(*) AS n FROM filters"
        ).fetchone()["n"]

        button_filters = conn.execute(
            "SELECT COUNT(*) AS n FROM button_filters"
        ).fetchone()["n"]

        media_filters = conn.execute(
            "SELECT COUNT(*) AS n FROM media_filters"
        ).fetchone()["n"]

    await update.effective_message.reply_text(
        "📊 BOT STATISTICS\n\n"
        f"Registered Chats: {chats}\n"
        f"Text Filters: {text_filters}\n"
        f"Button Filters: {button_filters}\n"
        f"Media Filters: {media_filters}"
    )


async def broadcast_command(update, context):
    if not is_owner(update):
        return

    text = update.effective_message.text.partition(" ")[2].strip()

    if not text:
        await update.effective_message.reply_text(
            "ব্যবহার: /broadcast Your Message"
        )
        return

    with db() as conn:
        chats = conn.execute(
            "SELECT chat_id FROM chats"
        ).fetchall()

    success = 0
    failed = 0

    for row in chats:
        try:
            await context.bot.send_message(
                row["chat_id"], text
            )
            success += 1
            await asyncio.sleep(0.05)

        except RetryAfter as error:
            await asyncio.sleep(error.retry_after + 1)
            try:
                await context.bot.send_message(
                    row["chat_id"], text
                )
                success += 1
            except TelegramError:
                failed += 1

        except TelegramError:
            failed += 1

    await update.effective_message.reply_text(
        f"Broadcast Finished.\nSuccess: {success}\nFailed: {failed}"
    )
# ==========================================
# VERSION 3 - PART 14/15
# HELP, GUIDE & FEATURE CALLBACKS
# ==========================================

async def help_command(update, context):
    await update.effective_message.reply_text(
        "🤖 TEACH GURU FILTER BOT\n\n"
        "GROUP COMMANDS\n"
        "/register - Register Group/Channel\n"
        "/add keyword | reply\n"
        "/del keyword\n"
        "/filters\n"
        "/addbutton keyword | reply | button | URL\n"
        "/delbutton keyword\n"
        "/addmedia keyword | caption (reply to media)\n"
        "/delmedia keyword\n"
        "/welcome on/off\n"
        "/setwelcome message\n"
        "/delwelcome\n"
        "/welcomemode always/once\n"
        "/addwelcomebutton Text | URL\n"
        "/delwelcomebuttons\n"
        "/resetwelcomeseen\n"
        "/deletelastwelcome\n"
        "/auto on/off\n"
        "/antispam on/off\n"
        "/approval on/off\n"
        "/settings\n"
        "/clone SOURCE_ID\n\n"
        "OWNER COMMANDS\n"
        "/setstart message\n"
        "/resetstart\n"
        "/addstartbutton Text | URL\n"
        "/delstartbutton ID\n"
        "/stats\n"
        "/broadcast message"
    )


async def guide_command(update, context):
    await update.effective_message.reply_text(
        "📚 TEACH GURU FILTER BOT GUIDE\n\n"
        "1. Bot-কে Group/Channel-এ Admin করো।\n"
        "2. Group/Channel-এ /register চালাও।\n"
        "3. Private Bot-এ /start চালাও।\n"
        "4. Select Group বা Select Channel চাপো।\n"
        "5. Text Filter: /add hello | Hello Friend\n"
        "6. Button Filter: /addbutton hello | Welcome | Open | https://example.com\n"
        "7. Media Filter: Media-তে Reply করে /addmedia mic | Here is your Mic\n"
        "8. Welcome: /setwelcome Welcome {name}\n"
        "9. Anti-Spam: /antispam on\n"
        "10. Auto Filter: /auto on\n\n"
        "Placeholder: {name}, {username}, {group}, {id}"
    )


async def feature_callback(update, context):
    query = update.callback_query
    await query.answer()

    selected = get_selected_chat(query.from_user.id)

    if not selected:
        await query.edit_message_text(
            "প্রথমে একটি Group বা Channel Select করো।"
        )
        return

    chat_id = selected["chat_id"]

    if not await is_admin(chat_id, query.from_user.id, context):
        await query.edit_message_text(
            "তুমি এই Chat-এর Admin নও।"
        )
        return

    feature = query.data.split(":")[1]

    descriptions = {
        "text": (
            "🔎 TEXT FILTERS\n\n"
            "/add keyword | reply\n"
            "/del keyword\n"
            "/filters"
        ),
        "button": (
            "🔘 BUTTON FILTERS\n\n"
            "/addbutton keyword | reply | button text | URL\n"
            "/delbutton keyword\n"
            "/listbuttons"
        ),
        "media": (
            "📁 MEDIA FILTERS\n\n"
            "Media-তে Reply করে:\n"
            "/addmedia keyword | caption\n"
            "/delmedia keyword\n"
            "/listmedia"
        ),
        "settings": (
            "⚙️ SETTINGS\n\n"
            "/auto on/off\n"
            "/settings"
        ),
        "welcome": (
            "👋 WELCOME SETTINGS\n\n"
            "/setwelcome Welcome {name}\n"
            "/welcome on/off\n"
            "/welcomemode always/once\n"
            "/delwelcome\n"
            "/addwelcomebutton Text | URL\n"
            "/delwelcomebuttons\n"
            "/resetwelcomeseen\n"
            "/deletelastwelcome"
        ),
        "antispam": (
            "🛡 ANTI-SPAM\n\n"
            "/antispam on\n"
            "/antispam off"
        ),
    }

    await query.edit_message_text(
        descriptions.get(feature, "Unknown Feature."),
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "🔙 Dashboard",
                callback_data="menu:home"
            )
        ]])
    )


async def unknown_command(update, context):
    await update.effective_message.reply_text(
        "Unknown command. /help ব্যবহার করো।"
    )


async def error_handler(update, context):
    logger.error(
        "Unhandled error: %s",
        context.error,
        exc_info=context.error
    )
# ==========================================
# VERSION 3 - PART 15/15
# FINAL HANDLERS & BOT STARTUP
# ==========================================

def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN Environment Variable Missing!"
        )

    setup_db()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    # ======================================
    # COMMAND HANDLERS
    # ======================================

    application.add_handler(
        CommandHandler("start", start_command)
    )

    application.add_handler(
        CommandHandler("help", help_command)
    )

    application.add_handler(
        CommandHandler("guide", guide_command)
    )

    application.add_handler(
        CommandHandler("register", register_command)
    )

    application.add_handler(
        CommandHandler("add", add_filter)
    )

    application.add_handler(
        CommandHandler("del", delete_filter)
    )

    application.add_handler(
        CommandHandler("filters", list_filters)
    )

    application.add_handler(
        CommandHandler("auto", auto_command)
    )

    application.add_handler(
        CommandHandler("addbutton", add_button_filter)
    )

    application.add_handler(
        CommandHandler("delbutton", delete_button_filter)
    )

    application.add_handler(
        CommandHandler("listbuttons", list_button_filters)
    )

    application.add_handler(
        CommandHandler("addmedia", add_media_filter)
    )

    application.add_handler(
        CommandHandler("delmedia", delete_media_filter)
    )

    application.add_handler(
        CommandHandler("listmedia", list_media_filters)
    )

    application.add_handler(
        CommandHandler("setwelcome", set_welcome)
    )

    application.add_handler(
        CommandHandler("delwelcome", delete_welcome)
    )

    application.add_handler(
        CommandHandler("welcome", welcome_command)
    )

    application.add_handler(
        CommandHandler("welcomemode", welcome_mode_command)
    )

    application.add_handler(
        CommandHandler("showwelcome", show_welcome_message)
    )

    application.add_handler(
        CommandHandler("addwelcomebutton", add_welcome_button)
    )

    application.add_handler(
        CommandHandler("delwelcomebuttons", delete_welcome_buttons)
    )

    application.add_handler(
        CommandHandler("resetwelcomeseen", reset_welcome_seen)
    )

    application.add_handler(
        CommandHandler("deletelastwelcome", delete_last_welcome)
    )

    application.add_handler(
        CommandHandler("antispam", antispam_command)
    )

    application.add_handler(
        CommandHandler("approval", approval_mode_command)
    )

    application.add_handler(
        CommandHandler("setstart", set_start_message)
    )

    application.add_handler(
        CommandHandler("resetstart", reset_start_message)
    )

    application.add_handler(
        CommandHandler("addstartbutton", add_start_button)
    )

    application.add_handler(
        CommandHandler("delstartbutton", delete_start_button)
    )

    application.add_handler(
        CommandHandler("clone", clone_command)
    )

    application.add_handler(
        CommandHandler("settings", settings_command)
    )

    application.add_handler(
        CommandHandler("stats", stats_command)
    )

    application.add_handler(
        CommandHandler("broadcast", broadcast_command)
    )

    # ======================================
    # CALLBACK HANDLERS
    # ======================================

    application.add_handler(
        CallbackQueryHandler(
            dashboard_callback,
            pattern=r"^menu:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            select_chat_callback,
            pattern=r"^choose:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            refresh_chat_callback,
            pattern=r"^refresh:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            feature_callback,
            pattern=r"^feature:"
        )
    )

    # ======================================
    # GROUP / CHANNEL TRACKING
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS,
            track_chat
        ),
        group=-2
    )

    # ======================================
    # NEW MEMBER WELCOME
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            new_member_welcome
        ),
        group=0
    )

    # ======================================
    # ANTI-SPAM
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.COMMAND,
            antispam_message
        ),
        group=1
    )

    # ======================================
    # AUTO FILTER
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS
            & (filters.TEXT | filters.CAPTION)
            & ~filters.COMMAND,
            advanced_auto_filter_message
        ),
        group=2
    )

    # ======================================
    # JOIN APPROVAL
    # ======================================

    application.add_handler(
        ChatJoinRequestHandler(
            approval_join_request
        )
    )

    # ======================================
    # ERROR HANDLER
    # ======================================

    application.add_error_handler(error_handler)

    logger.info("Teach Guru Filter Bot Version 3 starting...")

    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
