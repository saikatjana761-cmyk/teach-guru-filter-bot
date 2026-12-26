
# ============================================================
# TEACH GURU FILTER BOT V4
# Python 3.10+ | python-telegram-bot 20+
# ============================================================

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

from telegram.error import (
    TelegramError,
    Forbidden,
    RetryAfter,
)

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

# -------------------- CONFIG --------------------

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

OWNER_ID = int(
    os.getenv("OWNER_ID", "2117701445")
)

DB_NAME = os.getenv(
    "DB_NAME",
    "teach_guru_v4.db"
)

SPAM_MESSAGE_LIMIT = 6
SPAM_TIME_WINDOW = 5
SPAM_MUTE_SECONDS = 60

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(
    "TeachGuruFilterBot"
)

spam_tracker = defaultdict(deque)


# -------------------- DATABASE --------------------

def db():

    conn = sqlite3.connect(DB_NAME)

    conn.row_factory = sqlite3.Row

    conn.execute(
        "PRAGMA foreign_keys = ON"
    )

    return conn


def setup_db():

    with db() as conn:

        conn.executescript("""
        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY,
            chat_type TEXT NOT NULL,
            title TEXT DEFAULT '',
            added_by INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS user_selection (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER
        );

        CREATE TABLE IF NOT EXISTS filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            reply TEXT NOT NULL,
            UNIQUE(chat_id, keyword)
        );

        CREATE TABLE IF NOT EXISTS button_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            reply TEXT NOT NULL,
            button_text TEXT NOT NULL,
            button_url TEXT NOT NULL,
            UNIQUE(chat_id, keyword)
        );

        CREATE TABLE IF NOT EXISTS media_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            media_type TEXT NOT NULL,
            file_id TEXT NOT NULL,
            caption TEXT DEFAULT '',
            UNIQUE(chat_id, keyword)
        );
        CREATE TABLE IF NOT EXISTS settings (
            chat_id INTEGER PRIMARY KEY,
            auto_filter INTEGER DEFAULT 1,
            antispam INTEGER DEFAULT 0,
            welcome_enabled INTEGER DEFAULT 1,
            welcome_text TEXT DEFAULT 'Welcome {name} to {chat}!',
            approval_mode INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS welcome_seen (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY(chat_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS start_config (
            id INTEGER PRIMARY KEY CHECK(id=1),
            message TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS start_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            button_text TEXT NOT NULL,
            button_url TEXT NOT NULL,
            position INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS welcome_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            button_text TEXT NOT NULL,
            button_url TEXT NOT NULL
        );
        """)

        conn.execute("""
        INSERT OR IGNORE INTO start_config(id, message)
        VALUES(
            1,
            'Welcome to Teach Guru Filter Bot!\nSelect an option below.'
        )
        """)


# -------------------- SETTINGS --------------------

def ensure_settings(chat_id):

    with db() as conn:

        conn.execute(
            "INSERT OR IGNORE INTO settings(chat_id) VALUES(?)",
            (chat_id,)
        )


def get_settings(chat_id):

    ensure_settings(chat_id)

    with db() as conn:

        return conn.execute(
            "SELECT * FROM settings WHERE chat_id=?",
            (chat_id,)
        ).fetchone()
# -------------------- OWNER CHECK --------------------

def is_owner(user_id):

    return user_id == OWNER_ID


# -------------------- ADMIN CHECK --------------------

async def is_admin(chat_id, user_id, context):

    if is_owner(user_id):
        return True

    try:

        member = await context.bot.get_chat_member(
            chat_id,
            user_id
        )

        return member.status in (
            "administrator",
            "creator"
        )

    except TelegramError:

        return False


# -------------------- BOT ADMIN CHECK --------------------

async def is_bot_admin(chat_id, context):

    try:

        me = await context.bot.get_me()

        member = await context.bot.get_chat_member(
            chat_id,
            me.id
        )

        return member.status in (
            "administrator",
            "creator"
        )

    except TelegramError:

        return False


# -------------------- SAVE CHAT --------------------

def save_chat(chat, user_id=0):

    if not chat:
        return

    with db() as conn:

        conn.execute("""
        INSERT INTO chats(
            chat_id,
            chat_type,
            title,
            added_by
        )
        VALUES(?,?,?,?)

        ON CONFLICT(chat_id)
        DO UPDATE SET
            chat_type=excluded.chat_type,
            title=excluded.title
        """, (
            chat.id,
            chat.type,
            chat.title or chat.username or str(chat.id),
            user_id
        ))

    ensure_settings(chat.id)


# -------------------- GET MANAGED CHAT --------------------

async def get_managed_chat(update, context):

    user = update.effective_user

    if not user:
        return None

    chat = update.effective_chat

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):

        if await is_admin(
            chat.id,
            user.id,
            context
        ):

            save_chat(chat, user.id)

            return chat.id

        await update.effective_message.reply_text(
            "Only group admins can use this command."
        )

        return None

    with db() as conn:

        row = conn.execute(
            """
            SELECT chat_id
            FROM user_selection
            WHERE user_id=?
            """,
            (user.id,)
        ).fetchone()

    if not row:

        await update.effective_message.reply_text(
            "First select a group from /start → Select Group."
        )

        return None

    chat_id = row["chat_id"]

    if not await is_admin(
        chat_id,
        user.id,
        context
    ):

        await update.effective_message.reply_text(
            "You are not an admin of the selected group."
        )

        return None

    return chat_id


# -------------------- TRACK GROUP --------------------

async def track_chat(update, context):

    chat = update.effective_chat

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):

        user_id = (
            update.effective_user.id
            if update.effective_user
            else 0
        )

        save_chat(chat, user_id)
# -------------------- MAIN KEYBOARD --------------------

def main_keyboard(bot_username):

    keyboard = [

        [
            InlineKeyboardButton(
                "➕ Add me to a Group",
                url=f"https://t.me/{bot_username}?startgroup=true"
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

    with db() as conn:

        rows = conn.execute("""
        SELECT button_text, button_url
        FROM start_buttons
        ORDER BY position, id
        """).fetchall()

    for row in rows:

        keyboard.append([
            InlineKeyboardButton(
                row["button_text"],
                url=row["button_url"]
            )
        ])

    return InlineKeyboardMarkup(keyboard)


# -------------------- GROUP DASHBOARD --------------------

def group_dashboard(chat_id):

    keyboard = [

        [
            InlineKeyboardButton(
                "🔎 Text Filters",
                callback_data="feature:filters"
            )
        ],

        [
            InlineKeyboardButton(
                "🔘 Button Filters",
                callback_data="feature:buttons"
            )
        ],

        [
            InlineKeyboardButton(
                "🖼 Media Filters",
                callback_data="feature:media"
            )
        ],

        [
            InlineKeyboardButton(
                "⚙️ Settings",
                callback_data="feature:settings"
            )
        ],

        [
            InlineKeyboardButton(
                "👋 Welcome",
                callback_data="feature:welcome"
            )
        ],

        [
            InlineKeyboardButton(
                "🛡 Anti-Spam",
                callback_data="feature:antispam"
            )
        ],

        [
            InlineKeyboardButton(
                "⬅️ Main Menu",
                callback_data="menu:home"
            )
        ],

    ]

    return InlineKeyboardMarkup(keyboard)


# -------------------- START COMMAND --------------------

async def start_command(update, context):

    chat = update.effective_chat

    if chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):

        save_chat(
            chat,
            update.effective_user.id
        )

        await update.effective_message.reply_text(
            "Teach Guru Filter Bot is active."
        )

        return

    bot = await context.bot.get_me()

    with db() as conn:

        row = conn.execute(
            "SELECT message FROM start_config WHERE id=1"
        ).fetchone()

    await update.effective_message.reply_text(
        row["message"],
        reply_markup=main_keyboard(bot.username)
    )
# -------------------- MENU CALLBACK --------------------

async def menu_callback(update, context):

    query = update.callback_query

    await query.answer()

    user_id = query.from_user.id
    data = query.data

    # MAIN MENU

    if data == "menu:home":

        bot = await context.bot.get_me()

        with db() as conn:

            row = conn.execute(
                "SELECT message FROM start_config WHERE id=1"
            ).fetchone()

        await query.edit_message_text(
            row["message"],
            reply_markup=main_keyboard(bot.username)
        )

        return

    # HELP MENU

    if data == "menu:help":

        await query.edit_message_text(
            help_text(),
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "⬅️ Main Menu",
                        callback_data="menu:home"
                    )
                ]
            ])
        )

        return

    # GROUP / CHANNEL LIST

    if data in (
        "menu:groups",
        "menu:channels"
    ):

        wanted = (
            "group"
            if data == "menu:groups"
            else "channel"
        )

        with db() as conn:

            if wanted == "group":

                rows = conn.execute("""
                SELECT chat_id, title
                FROM chats
                WHERE chat_type IN ('group','supergroup')
                ORDER BY title
                """).fetchall()

            else:

                rows = conn.execute("""
                SELECT chat_id, title
                FROM chats
                WHERE chat_type='channel'
                ORDER BY title
                """).fetchall()

        buttons = []

        for row in rows:

            chat_id = row["chat_id"]

            if await is_admin(
                chat_id,
                user_id,
                context
            ):

                buttons.append([
                    InlineKeyboardButton(
                        row["title"][:60],
                        callback_data=f"select:{chat_id}"
                    )
                ])

        if not buttons:

            await query.edit_message_text(
                "No accessible chats found.\n\n"
                "Add the bot to your group/channel "
                "and make it admin.",
                reply_markup=InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton(
                            "⬅️ Main Menu",
                            callback_data="menu:home"
                        )
                    ]
                ])
            )

            return

        buttons.append([
            InlineKeyboardButton(
                "⬅️ Main Menu",
                callback_data="menu:home"
            )
        ])

        await query.edit_message_text(
            "Select your chat:",
            reply_markup=InlineKeyboardMarkup(buttons)
        )

        return

    # SELECT GROUP / CHANNEL

    if data.startswith("select:"):

        chat_id = int(
            data.split(":", 1)[1]
        )

        if not await is_admin(
            chat_id,
            user_id,
            context
        ):

            await query.edit_message_text(
                "You are not an admin of this chat."
            )

            return

        with db() as conn:

            conn.execute("""
            INSERT INTO user_selection(
                user_id,
                chat_id
            )
            VALUES(?,?)

            ON CONFLICT(user_id)
            DO UPDATE SET
                chat_id=excluded.chat_id
            """, (
                user_id,
                chat_id
            ))

            row = conn.execute(
                "SELECT title FROM chats WHERE chat_id=?",
                (chat_id,)
            ).fetchone()

        ensure_settings(chat_id)

        title = (
            row["title"]
            if row
            else str(chat_id)
        )

        await query.edit_message_text(
            f"Selected: {title}\n\nChoose a feature:",
            reply_markup=group_dashboard(chat_id)
        )

        return

    # FEATURE MENU

    if data.startswith("feature:"):

        feature = data.split(":", 1)[1]

        descriptions = {

            "filters":
                "TEXT FILTERS\n\n"
                "/add keyword | reply\n"
                "/del keyword\n"
                "/filters",

            "buttons":
                "BUTTON FILTERS\n\n"
                "/addbutton keyword | reply | button text | URL\n"
                "/delbutton keyword",

            "media":
                "MEDIA FILTERS\n\n"
                "Reply to media and use:\n"
                "/addmedia keyword | caption\n"
                "/delmedia keyword\n"
                "/mediafilters",

            "settings":
                "SETTINGS\n\n"
                "/auto on\n"
                "/auto off\n"
                "/approval on\n"
                "/approval off",

            "welcome":
                "WELCOME SETTINGS\n\n"
                "/setwelcome Your message\n"
                "/welcome on\n"
                "/welcome off\n"
                "/addwelcomebutton text | URL\n"
                "/delwelcomebuttons",

            "antispam":
                "ANTI-SPAM SETTINGS\n\n"
                "/antispam on\n"
                "/antispam off",
        }

        await query.edit_message_text(
            descriptions.get(
                feature,
                "Unknown feature."
            ),
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "⬅️ Dashboard",
                        callback_data="menu:groups"
                    )
                ]
            ])
        )

        return
# -------------------- ADD TEXT FILTER --------------------

async def add_filter(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    if "|" not in raw:

        await update.effective_message.reply_text(
            "Usage:\n/add keyword | reply"
        )

        return

    keyword, reply = [
        item.strip()
        for item in raw.split("|", 1)
    ]

    if not keyword or not reply:

        await update.effective_message.reply_text(
            "Keyword and reply are required."
        )

        return

    with db() as conn:

        conn.execute("""
        INSERT INTO filters(
            chat_id,
            keyword,
            reply
        )
        VALUES(?,?,?)

        ON CONFLICT(chat_id, keyword)
        DO UPDATE SET
            reply=excluded.reply
        """, (
            chat_id,
            keyword.lower(),
            reply
        ))

    await update.effective_message.reply_text(
        f"✅ Text filter saved!\n\nKeyword: {keyword}"
    )


# -------------------- DELETE TEXT FILTER --------------------

async def del_filter(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    keyword = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
        .lower()
    )

    if not keyword:

        await update.effective_message.reply_text(
            "Usage:\n/del keyword"
        )

        return

    with db() as conn:

        cur = conn.execute("""
        DELETE FROM filters
        WHERE chat_id=? AND keyword=?
        """, (
            chat_id,
            keyword
        ))

    if cur.rowcount:

        result = "✅ Filter deleted."

    else:

        result = "❌ Filter not found."

    await update.effective_message.reply_text(
        result
    )


# -------------------- LIST TEXT FILTERS --------------------

async def list_filters(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        rows = conn.execute("""
        SELECT keyword
        FROM filters
        WHERE chat_id=?
        ORDER BY keyword
        """, (
            chat_id,
        )).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "No text filters found."
        )

        return

    result = "\n".join(
        f"• {row['keyword']}"
        for row in rows
    )

    await update.effective_message.reply_text(
        "📋 TEXT FILTERS\n\n" + result
    )
# -------------------- ADD BUTTON FILTER --------------------

async def add_button_filter(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    raw = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    parts = [
        item.strip()
        for item in raw.split("|")
    ]

    if len(parts) != 4:

        await update.effective_message.reply_text(
            "Usage:\n\n"
            "/addbutton keyword | reply | button text | URL"
        )

        return

    keyword, reply, button_text, button_url = parts

    if not keyword or not reply or not button_text:

        await update.effective_message.reply_text(
            "All fields are required."
        )

        return

    if not re.match(r"^https?://", button_url):

        await update.effective_message.reply_text(
            "❌ URL must start with http:// or https://"
        )

        return

    with db() as conn:

        conn.execute("""
        INSERT INTO button_filters(
            chat_id,
            keyword,
            reply,
            button_text,
            button_url
        )
        VALUES(?,?,?,?,?)

        ON CONFLICT(chat_id, keyword)
        DO UPDATE SET
            reply=excluded.reply,
            button_text=excluded.button_text,
            button_url=excluded.button_url
        """, (
            chat_id,
            keyword.lower(),
            reply,
            button_text,
            button_url
        ))

    await update.effective_message.reply_text(
        f"✅ Button filter saved!\n\n"
        f"Keyword: {keyword}\n"
        f"Button: {button_text}"
    )


# -------------------- DELETE BUTTON FILTER --------------------

async def del_button_filter(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    keyword = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
        .lower()
    )

    if not keyword:

        await update.effective_message.reply_text(
            "Usage:\n/delbutton keyword"
        )

        return

    with db() as conn:

        cur = conn.execute("""
        DELETE FROM button_filters
        WHERE chat_id=? AND keyword=?
        """, (
            chat_id,
            keyword
        ))

    await update.effective_message.reply_text(
        "✅ Button filter deleted."
        if cur.rowcount
        else "❌ Button filter not found."
    )
# -------------------- GET MEDIA FILE --------------------

def get_media_file(message):

    if message.photo:

        return (
            "photo",
            message.photo[-1].file_id
        )

    if message.video:

        return (
            "video",
            message.video.file_id
        )

    if message.document:

        return (
            "document",
            message.document.file_id
        )

    if message.audio:

        return (
            "audio",
            message.audio.file_id
        )

    if message.voice:

        return (
            "voice",
            message.voice.file_id
        )

    if message.animation:

        return (
            "animation",
            message.animation.file_id
        )

    return None


# -------------------- ADD MEDIA FILTER --------------------

async def add_media_filter(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    replied = message.reply_to_message

    if not replied:

        await message.reply_text(
            "Reply to a photo, video, document, audio, "
            "voice or animation with:\n\n"
            "/addmedia keyword | caption"
        )

        return

    media = get_media_file(replied)

    if not media:

        await message.reply_text(
            "❌ Supported media not found."
        )

        return

    raw = message.text.partition(" ")[2].strip()

    if "|" in raw:

        keyword, caption = [
            item.strip()
            for item in raw.split("|", 1)
        ]

    else:

        keyword = raw
        caption = ""

    if not keyword:

        await message.reply_text(
            "Usage:\n/addmedia keyword | caption"
        )

        return

    media_type, file_id = media

    with db() as conn:

        conn.execute("""
        INSERT INTO media_filters(
            chat_id,
            keyword,
            media_type,
            file_id,
            caption
        )
        VALUES(?,?,?,?,?)

        ON CONFLICT(chat_id, keyword)
        DO UPDATE SET
            media_type=excluded.media_type,
            file_id=excluded.file_id,
            caption=excluded.caption
        """, (
            chat_id,
            keyword.lower(),
            media_type,
            file_id,
            caption
        ))

    await message.reply_text(
        f"✅ Media filter saved!\n\n"
        f"Keyword: {keyword}\n"
        f"Type: {media_type}"
    )


# -------------------- DELETE MEDIA FILTER --------------------

async def del_media_filter(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    keyword = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
        .lower()
    )

    if not keyword:

        await update.effective_message.reply_text(
            "Usage:\n/delmedia keyword"
        )

        return

    with db() as conn:

        cur = conn.execute("""
        DELETE FROM media_filters
        WHERE chat_id=? AND keyword=?
        """, (
            chat_id,
            keyword
        ))

    await update.effective_message.reply_text(
        "✅ Media filter deleted."
        if cur.rowcount
        else "❌ Media filter not found."
    )


# -------------------- LIST MEDIA FILTERS --------------------

async def list_media_filters(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        rows = conn.execute("""
        SELECT keyword, media_type
        FROM media_filters
        WHERE chat_id=?
        ORDER BY keyword
        """, (
            chat_id,
        )).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "No media filters found."
        )

        return

    result = "\n".join(
        f"• {row['keyword']} ({row['media_type']})"
        for row in rows
    )

    await update.effective_message.reply_text(
        "🖼 MEDIA FILTERS\n\n" + result
    )
# -------------------- SEND SAVED MEDIA --------------------

async def send_saved_media(
    chat_id,
    media_type,
    file_id,
    caption,
    context
):

    if media_type == "photo":

        await context.bot.send_photo(
            chat_id=chat_id,
            photo=file_id,
            caption=caption or None
        )

    elif media_type == "video":

        await context.bot.send_video(
            chat_id=chat_id,
            video=file_id,
            caption=caption or None
        )

    elif media_type == "document":

        await context.bot.send_document(
            chat_id=chat_id,
            document=file_id,
            caption=caption or None
        )

    elif media_type == "audio":

        await context.bot.send_audio(
            chat_id=chat_id,
            audio=file_id,
            caption=caption or None
        )

    elif media_type == "voice":

        await context.bot.send_voice(
            chat_id=chat_id,
            voice=file_id,
            caption=caption or None
        )

    elif media_type == "animation":

        await context.bot.send_animation(
            chat_id=chat_id,
            animation=file_id,
            caption=caption or None
        )


# -------------------- AUTO FILTER HANDLER --------------------

async def auto_filter_handler(update, context):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    if message.from_user and message.from_user.is_bot:
        return

    if not message.text:
        return

    if message.text.startswith("/"):
        return

    with db() as conn:

        settings = conn.execute("""
        SELECT auto_filter
        FROM settings
        WHERE chat_id=?
        """, (
            chat.id,
        )).fetchone()

        if not settings or not settings["auto_filter"]:
            return

        text = message.text.lower().strip()

        # MEDIA FILTER FIRST

        media_rows = conn.execute("""
        SELECT keyword, media_type, file_id, caption
        FROM media_filters
        WHERE chat_id=?
        """, (
            chat.id,
        )).fetchall()

        for row in media_rows:

            if row["keyword"].lower() in text:

                await send_saved_media(
                    chat.id,
                    row["media_type"],
                    row["file_id"],
                    row["caption"],
                    context
                )

                return

        # BUTTON FILTER SECOND

        button_rows = conn.execute("""
        SELECT keyword, reply, button_text, button_url
        FROM button_filters
        WHERE chat_id=?
        """, (
            chat.id,
        )).fetchall()

        for row in button_rows:

            if row["keyword"].lower() in text:

                keyboard = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton(
                            row["button_text"],
                            url=row["button_url"]
                        )
                    ]
                ])

                await message.reply_text(
                    row["reply"],
                    reply_markup=keyboard
                )

                return

        # TEXT FILTER LAST

        text_rows = conn.execute("""
        SELECT keyword, reply
        FROM filters
        WHERE chat_id=?
        """, (
            chat.id,
        )).fetchall()

        for row in text_rows:

            if row["keyword"].lower() in text:

                await message.reply_text(
                    row["reply"]
                )

                return
# -------------------- SET WELCOME MESSAGE --------------------

async def set_welcome(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    welcome_text = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    if not welcome_text:

        await update.effective_message.reply_text(
            "Usage:\n/setwelcome Welcome {name} to {chat}!"
        )

        return

    ensure_settings(chat_id)

    with db() as conn:

        conn.execute("""
        UPDATE settings
        SET welcome_text=?
        WHERE chat_id=?
        """, (
            welcome_text,
            chat_id
        ))

    await update.effective_message.reply_text(
        "✅ Welcome message updated!"
    )


# -------------------- WELCOME ON/OFF --------------------

async def welcome_command(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args or context.args[0].lower() not in (
        "on",
        "off"
    ):

        await update.effective_message.reply_text(
            "Usage:\n/welcome on\n/welcome off"
        )

        return

    enabled = (
        1 if context.args[0].lower() == "on"
        else 0
    )

    ensure_settings(chat_id)

    with db() as conn:

        conn.execute("""
        UPDATE settings
        SET welcome_enabled=?
        WHERE chat_id=?
        """, (
            enabled,
            chat_id
        ))

    await update.effective_message.reply_text(
        "👋 Welcome enabled."
        if enabled
        else "👋 Welcome disabled."
    )


# -------------------- WELCOME BUTTON --------------------

async def add_welcome_button(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    parts = [
        item.strip()
        for item in raw.split("|", 1)
    ]

    if len(parts) != 2:

        await update.effective_message.reply_text(
            "Usage:\n/addwelcomebutton Button Text | URL"
        )

        return

    button_text, button_url = parts

    if not button_text or not re.match(
        r"^https?://",
        button_url
    ):

        await update.effective_message.reply_text(
            "❌ Enter valid button text and URL."
        )

        return

    with db() as conn:

        conn.execute("""
        INSERT INTO welcome_buttons(
            chat_id,
            button_text,
            button_url
        )
        VALUES(?,?,?)
        """, (
            chat_id,
            button_text,
            button_url
        ))

    await update.effective_message.reply_text(
        "✅ Welcome button added."
    )


# -------------------- DELETE WELCOME BUTTONS --------------------

async def delete_welcome_buttons(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        conn.execute("""
        DELETE FROM welcome_buttons
        WHERE chat_id=?
        """, (
            chat_id,
        ))

    await update.effective_message.reply_text(
        "✅ All welcome buttons deleted."
    )


# -------------------- NEW MEMBER WELCOME --------------------

async def welcome_new_member(update, context):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    for member in message.new_chat_members:

        if member.is_bot:
            continue

        with db() as conn:

            settings = conn.execute("""
            SELECT welcome_enabled, welcome_text
            FROM settings
            WHERE chat_id=?
            """, (
                chat.id,
            )).fetchone()

            if not settings or not settings["welcome_enabled"]:
                continue

            buttons = conn.execute("""
            SELECT button_text, button_url
            FROM welcome_buttons
            WHERE chat_id=?
            ORDER BY id
            """, (
                chat.id,
            )).fetchall()

        name = member.full_name

        welcome_text = (
            settings["welcome_text"]
            .replace("{name}", name)
            .replace("{chat}", chat.title or "Group")
            .replace("{id}", str(member.id))
            .replace("{username}", f"@{member.username}" if member.username else name)
        )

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

        await message.reply_text(
            welcome_text,
            reply_markup=keyboard
        )
# -------------------- ANTISPAM ON/OFF --------------------

async def antispam_command(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args or context.args[0].lower() not in (
        "on",
        "off"
    ):

        await update.effective_message.reply_text(
            "Usage:\n/antispam on\n/antispam off"
        )

        return

    enabled = (
        1 if context.args[0].lower() == "on"
        else 0
    )

    ensure_settings(chat_id)

    with db() as conn:

        conn.execute("""
        UPDATE settings
        SET antispam=?
        WHERE chat_id=?
        """, (
            enabled,
            chat_id
        ))

    await update.effective_message.reply_text(
        "🛡 Anti-Spam enabled."
        if enabled
        else "🛡 Anti-Spam disabled."
    )


# -------------------- SPAM DETECTION --------------------

async def antispam_handler(update, context):

    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    if user.is_bot:
        return

    # Do not punish group admins

    if await is_admin(
        chat.id,
        user.id,
        context
    ):
        return

    with db() as conn:

        settings = conn.execute("""
        SELECT antispam
        FROM settings
        WHERE chat_id=?
        """, (
            chat.id,
        )).fetchone()

    if not settings or not settings["antispam"]:
        return

    now = monotonic()

    key = (chat.id, user.id)

    queue = spam_tracker[key]

    queue.append(now)

    while queue and now - queue[0] > SPAM_TIME_WINDOW:

        queue.popleft()

    if len(queue) <= SPAM_MESSAGE_LIMIT:
        return

    if not await is_bot_admin(
        chat.id,
        context
    ):
        return

    try:

        until_date = (
            datetime.now(timezone.utc)
            + timedelta(seconds=SPAM_MUTE_SECONDS)
        )

        await context.bot.restrict_chat_member(
            chat_id=chat.id,
            user_id=user.id,
            permissions=ChatPermissions(
                can_send_messages=False
            ),
            until_date=until_date
        )

        await message.reply_text(
            f"⚠️ {user.mention_html()} muted for "
            f"{SPAM_MUTE_SECONDS} seconds due to spam.",
            parse_mode="HTML"
        )

        queue.clear()

    except RetryAfter as error:

        logger.warning(
            "Anti-spam rate limited: %s",
            error
        )

    except TelegramError as error:

        logger.warning(
            "Anti-spam error: %s",
            error
        )
# -------------------- APPROVAL MODE ON/OFF --------------------

async def approval_mode_command(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args or context.args[0].lower() not in (
        "on",
        "off"
    ):

        await update.effective_message.reply_text(
            "Usage:\n/approval on\n/approval off"
        )

        return

    enabled = (
        1 if context.args[0].lower() == "on"
        else 0
    )

    ensure_settings(chat_id)

    with db() as conn:

        conn.execute("""
        UPDATE settings
        SET approval_mode=?
        WHERE chat_id=?
        """, (
            enabled,
            chat_id
        ))

    await update.effective_message.reply_text(
        "✅ Approval mode enabled."
        if enabled
        else "❌ Approval mode disabled."
    )


# -------------------- JOIN REQUEST HANDLER --------------------

async def approval_join_request(update, context):

    request = update.chat_join_request

    if not request:
        return

    chat = request.chat

    save_chat(
        chat,
        request.from_user.id
    )

    settings = get_settings(chat.id)

    if not settings or not settings["approval_mode"]:
        return

    try:

        await context.bot.send_message(
            OWNER_ID,
            "🔔 NEW JOIN REQUEST\n\n"
            f"Group: {chat.title}\n"
            f"Group ID: {chat.id}\n"
            f"User: {request.from_user.full_name}\n"
            f"User ID: {request.from_user.id}\n\n"
            "Review this request in Telegram."
        )

    except TelegramError as error:

        logger.warning(
            "Join request notification failed: %s",
            error
        )


# -------------------- GET START MESSAGE --------------------

def get_start_message():

    with db() as conn:

        row = conn.execute("""
        SELECT message
        FROM start_config
        WHERE id=1
        """).fetchone()

    return row["message"]


# -------------------- SET START MESSAGE --------------------

async def setstart_command(update, context):

    if not is_owner(update.effective_user.id):
        return

    message = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    if not message:

        await update.effective_message.reply_text(
            "Usage:\n/setstart Your start message"
        )

        return

    with db() as conn:

        conn.execute("""
        UPDATE start_config
        SET message=?
        WHERE id=1
        """, (
            message,
        ))

    await update.effective_message.reply_text(
        "✅ Start message updated."
    )


# -------------------- RESET START MESSAGE --------------------

async def resetstart_command(update, context):

    if not is_owner(update.effective_user.id):
        return

    with db() as conn:

        conn.execute("""
        UPDATE start_config
        SET message=?
        WHERE id=1
        """, (
            "Welcome to Teach Guru Filter Bot!\n"
            "Select an option below.",
        ))

    await update.effective_message.reply_text(
        "✅ Start message reset."
    )


# -------------------- ADD START BUTTON --------------------

async def addstartbutton_command(update, context):

    if not is_owner(update.effective_user.id):
        return

    raw = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    parts = [
        item.strip()
        for item in raw.split("|", 1)
    ]

    if len(parts) != 2:

        await update.effective_message.reply_text(
            "Usage:\n/addstartbutton Button Text | URL"
        )

        return

    button_text, button_url = parts

    if not button_text or not re.match(
        r"^https?://",
        button_url
    ):

        await update.effective_message.reply_text(
            "❌ Enter valid button text and URL."
        )

        return

    with db() as conn:

        conn.execute("""
        INSERT INTO start_buttons(
            button_text,
            button_url,
            position
        )
        VALUES(?,?,?)
        """, (
            button_text,
            button_url,
            0
        ))

    await update.effective_message.reply_text(
        "✅ Start button added."
    )


# -------------------- DELETE START BUTTONS --------------------

async def delstartbutton_command(update, context):

    if not is_owner(update.effective_user.id):
        return

    with db() as conn:

        conn.execute(
            "DELETE FROM start_buttons"
        )

    await update.effective_message.reply_text(
        "✅ All start buttons deleted."
    )


# -------------------- LIST START BUTTONS --------------------

async def startbuttons_command(update, context):

    if not is_owner(update.effective_user.id):
        return

    with db() as conn:

        rows = conn.execute("""
        SELECT id, button_text, button_url
        FROM start_buttons
        ORDER BY position, id
        """).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "No start buttons found."
        )

        return

    result = "\n".join(
        f"{row['id']}. {row['button_text']} - {row['button_url']}"
        for row in rows
    )

    await update.effective_message.reply_text(
        "📋 START BUTTONS\n\n" + result
    )
# -------------------- CLONE COMMAND --------------------

async def clone_command(update, context):

    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    if len(context.args) != 2:

        await update.effective_message.reply_text(
            "Usage:\n/clone SOURCE_CHAT_ID DESTINATION_CHAT_ID"
        )
        return

    try:

        source_id = int(context.args[0])
        destination_id = int(context.args[1])

    except ValueError:

        await update.effective_message.reply_text(
            "❌ Both chat IDs must be numbers."
        )
        return

    if source_id == destination_id:

        await update.effective_message.reply_text(
            "❌ Source and destination cannot be the same."
        )
        return

    with db() as conn:

        source = conn.execute(
            "SELECT * FROM chats WHERE chat_id=?",
            (source_id,)
        ).fetchone()

        destination = conn.execute(
            "SELECT * FROM chats WHERE chat_id=?",
            (destination_id,)
        ).fetchone()

        if not source or not destination:

            await update.effective_message.reply_text(
                "❌ Source or destination chat not registered."
            )
            return

        # Copy text filters

        conn.execute("""
        INSERT OR REPLACE INTO filters(
            chat_id,
            keyword,
            reply
        )
        SELECT ?, keyword, reply
        FROM filters
        WHERE chat_id=?
        """, (
            destination_id,
            source_id
        ))

        # Copy button filters

        conn.execute("""
        INSERT OR REPLACE INTO button_filters(
            chat_id,
            keyword,
            reply,
            button_text,
            button_url
        )
        SELECT ?, keyword, reply, button_text, button_url
        FROM button_filters
        WHERE chat_id=?
        """, (
            destination_id,
            source_id
        ))

        # Copy media filters

        conn.execute("""
        INSERT OR REPLACE INTO media_filters(
            chat_id,
            keyword,
            media_type,
            file_id,
            caption
        )
        SELECT ?, keyword, media_type, file_id, caption
        FROM media_filters
        WHERE chat_id=?
        """, (
            destination_id,
            source_id
        ))

    await update.effective_message.reply_text(
        "✅ Clone completed!\n\n"
        f"Source: {source_id}\n"
        f"Destination: {destination_id}\n\n"
        "Copied: Text, Button and Media filters."
    )


# -------------------- STATISTICS --------------------

async def stats_command(update, context):

    if not is_owner(update.effective_user.id):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    with db() as conn:

        chats = conn.execute(
            "SELECT COUNT(*) AS total FROM chats"
        ).fetchone()["total"]

        text_filters = conn.execute(
            "SELECT COUNT(*) AS total FROM filters"
        ).fetchone()["total"]

        button_filters = conn.execute(
            "SELECT COUNT(*) AS total FROM button_filters"
        ).fetchone()["total"]

        media_filters = conn.execute(
            "SELECT COUNT(*) AS total FROM media_filters"
        ).fetchone()["total"]

    await update.effective_message.reply_text(
        "📊 TEACH GURU BOT STATISTICS\n\n"
        f"👥 Registered Chats: {chats}\n"
        f"🔎 Text Filters: {text_filters}\n"
        f"🔘 Button Filters: {button_filters}\n"
        f"🖼 Media Filters: {media_filters}"
    )


# -------------------- BROADCAST --------------------

async def broadcast_command(update, context):

    if not is_owner(update.effective_user.id):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    message_text = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    if not message_text:

        await update.effective_message.reply_text(
            "Usage:\n/broadcast Your message"
        )
        return

    with db() as conn:

        rows = conn.execute(
            "SELECT chat_id FROM chats"
        ).fetchall()

    success = 0
    failed = 0

    status = await update.effective_message.reply_text(
        "📢 Broadcast started..."
    )

    for row in rows:

        try:

            await context.bot.send_message(
                chat_id=row["chat_id"],
                text=message_text
            )

            success += 1

        except RetryAfter as error:

            await asyncio.sleep(
                error.retry_after
            )

            try:

                await context.bot.send_message(
                    chat_id=row["chat_id"],
                    text=message_text
                )

                success += 1

            except TelegramError:

                failed += 1

        except TelegramError:

            failed += 1

    await status.edit_text(
        "📢 BROADCAST FINISHED\n\n"
        f"✅ Successful: {success}\n"
        f"❌ Failed: {failed}"
    )
# -------------------- HELP TEXT --------------------

def help_text():

    return (
        "📚 TEACH GURU FILTER BOT GUIDE\n\n"

        "🔎 TEXT FILTERS\n"
        "/add keyword | reply\n"
        "/del keyword\n"
        "/filters\n\n"

        "🔘 BUTTON FILTERS\n"
        "/addbutton keyword | reply | button text | URL\n"
        "/delbutton keyword\n\n"

        "🖼 MEDIA FILTERS\n"
        "Reply to media:\n"
        "/addmedia keyword | caption\n"
        "/delmedia keyword\n"
        "/mediafilters\n\n"

        "⚙️ SETTINGS\n"
        "/auto on\n"
        "/auto off\n"
        "/approval on\n"
        "/approval off\n\n"

        "👋 WELCOME\n"
        "/setwelcome Your message\n"
        "/welcome on\n"
        "/welcome off\n"
        "/addwelcomebutton text | URL\n"
        "/delwelcomebuttons\n\n"

        "🛡 ANTI-SPAM\n"
        "/antispam on\n"
        "/antispam off\n\n"

        "👑 OWNER COMMANDS\n"
        "/setstart message\n"
        "/resetstart\n"
        "/addstartbutton text | URL\n"
        "/delstartbutton\n"
        "/startbuttons\n"
        "/clone source_id destination_id\n"
        "/stats\n"
        "/broadcast message"
    )


# -------------------- HELP COMMAND --------------------

async def help_command(update, context):

    await update.effective_message.reply_text(
        help_text()
    )


# -------------------- AUTO FILTER TOGGLE --------------------

async def auto_command(update, context):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args or context.args[0].lower() not in (
        "on",
        "off"
    ):

        await update.effective_message.reply_text(
            "Usage:\n/auto on\n/auto off"
        )

        return

    enabled = (
        1 if context.args[0].lower() == "on"
        else 0
    )

    ensure_settings(chat_id)

    with db() as conn:

        conn.execute("""
        UPDATE settings
        SET auto_filter=?
        WHERE chat_id=?
        """, (
            enabled,
            chat_id
        ))

    await update.effective_message.reply_text(
        "✅ Auto Filter enabled."
        if enabled
        else "❌ Auto Filter disabled."
    )


# -------------------- COMMAND REGISTRATION --------------------

def register_handlers(application):

    # BASIC

    application.add_handler(
        CommandHandler("start", start_command)
    )

    application.add_handler(
        CommandHandler("help", help_command)
    )

    application.add_handler(
        CommandHandler("guide", help_command)
    )

    # TEXT FILTERS

    application.add_handler(
        CommandHandler("add", add_filter)
    )

    application.add_handler(
        CommandHandler("del", del_filter)
    )

    application.add_handler(
        CommandHandler("filters", list_filters)
    )

    # BUTTON FILTERS

    application.add_handler(
        CommandHandler("addbutton", add_button_filter)
    )

    application.add_handler(
        CommandHandler("delbutton", del_button_filter)
    )

    # MEDIA FILTERS

    application.add_handler(
        CommandHandler("addmedia", add_media_filter)
    )

    application.add_handler(
        CommandHandler("delmedia", del_media_filter)
    )

    application.add_handler(
        CommandHandler("mediafilters", list_media_filters)
    )

    # SETTINGS

    application.add_handler(
        CommandHandler("auto", auto_command)
    )

    application.add_handler(
        CommandHandler("antispam", antispam_command)
    )

    application.add_handler(
        CommandHandler("approval", approval_mode_command)
    )

    # WELCOME

    application.add_handler(
        CommandHandler("setwelcome", set_welcome)
    )

    application.add_handler(
        CommandHandler("welcome", welcome_command)
    )

    application.add_handler(
        CommandHandler("addwelcomebutton", add_welcome_button)
    )

    application.add_handler(
        CommandHandler("delwelcomebuttons", delete_welcome_buttons)
    )

    # OWNER COMMANDS

    application.add_handler(
        CommandHandler("setstart", setstart_command)
    )

    application.add_handler(
        CommandHandler("resetstart", resetstart_command)
    )

    application.add_handler(
        CommandHandler("addstartbutton", addstartbutton_command)
    )

    application.add_handler(
        CommandHandler("delstartbutton", delstartbutton_command)
    )

    application.add_handler(
        CommandHandler("startbuttons", startbuttons_command)
    )

    application.add_handler(
        CommandHandler("clone", clone_command)
    )

    application.add_handler(
        CommandHandler("stats", stats_command)
    )

    application.add_handler(
        CommandHandler("broadcast", broadcast_command)
    )

    # CALLBACKS

    application.add_handler(
        CallbackQueryHandler(menu_callback)
    )

    # GROUP EVENTS

    application.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome_new_member
        )
    )

    application.add_handler(
        ChatJoinRequestHandler(
            approval_join_request
        )
    )

    # GROUP MESSAGE HANDLERS

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            antispam_handler
        ),
        group=1
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            auto_filter_handler
        ),
        group=2
    )

    application.add_handler(
        MessageHandler(
            filters.StatusUpdate.ALL,
            track_chat
        ),
        group=3
    )
# ============================================================
# BOT STARTUP
# ============================================================

async def post_init(application):

    bot = await application.bot.get_me()

    logger.info(
        "Bot started: @%s",
        bot.username
    )

    try:

        await application.bot.send_message(
            OWNER_ID,
            "✅ Teach Guru Filter Bot V4 is online!\n\n"
            f"Bot: @{bot.username}"
        )

    except TelegramError:

        logger.info(
            "Owner startup notification not delivered."
        )


def main():

    if not BOT_TOKEN:

        raise RuntimeError(
            "BOT_TOKEN environment variable is missing!"
        )

    # Initialize database

    setup_db()

    # Build application

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    # Register all handlers

    register_handlers(application)

    logger.info(
        "Teach Guru Filter Bot V4 is starting..."
    )

    # Start polling

    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True
    )


# ============================================================
# RUN BOT
# ============================================================

if __name__ == "__main__":

    main()
