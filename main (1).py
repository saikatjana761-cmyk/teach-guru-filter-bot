
# ============================================================
# TEACH GURU FILTER BOT
# VERSION 6 - DATABASE & CORE REPAIRS
# IMPORTS, CONFIGURATION & DATABASE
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
    ChatPermissions
)

from telegram.constants import ChatType

from telegram.error import (
    TelegramError,
    RetryAfter,
    Forbidden
)

from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ChatMemberHandler,
    ChatJoinRequestHandler,
    ContextTypes,
    filters
)


# ============================================================
# CONFIGURATION
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

OWNER_ID = int(
    os.getenv("OWNER_ID", "2117701445")
)

DB_NAME = os.getenv(
    "DB_NAME",
    "teach_guru_v5.db"
)


# ============================================================
# ANTI-SPAM CONFIGURATION
# ============================================================

SPAM_MAX_MESSAGES = 6

SPAM_WINDOW_SECONDS = 5

SPAM_MUTE_SECONDS = 60


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

logger = logging.getLogger("TeachGuruFilterBot")


# ============================================================
# SPAM TRACKER
# ============================================================

spam_tracker = defaultdict(deque)


# ============================================================
# DATABASE CONNECTION
# ============================================================

def db():

    conn = sqlite3.connect(
        DB_NAME,
        timeout=30
    )

    conn.row_factory = sqlite3.Row

    conn.execute(
        "PRAGMA foreign_keys = ON"
    )

    return conn


# ============================================================
# DATABASE SETUP
# ============================================================

def setup_db():

    with db() as conn:

        conn.executescript("""

        CREATE TABLE IF NOT EXISTS chats (

            chat_id INTEGER PRIMARY KEY,

            title TEXT NOT NULL DEFAULT '',

            chat_type TEXT NOT NULL DEFAULT '',

            added_by INTEGER DEFAULT 0

        );

        CREATE TABLE IF NOT EXISTS user_selection (

            user_id INTEGER PRIMARY KEY,

            chat_id INTEGER NOT NULL

        );

        CREATE TABLE IF NOT EXISTS settings (

            chat_id INTEGER PRIMARY KEY,

            auto_filter INTEGER NOT NULL DEFAULT 1,

            antispam INTEGER NOT NULL DEFAULT 0,

            welcome_enabled INTEGER NOT NULL DEFAULT 1,

            welcome_text TEXT NOT NULL
            DEFAULT 'Welcome {name} to {chat}!',

            approval_mode INTEGER NOT NULL DEFAULT 0

        );

        CREATE TABLE IF NOT EXISTS text_filters (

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
        CREATE TABLE IF NOT EXISTS welcome_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            url TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS start_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            message TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS start_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            url TEXT NOT NULL,
            position INTEGER DEFAULT 0
        );

        """)

        conn.execute(
            """
            INSERT OR IGNORE INTO start_config (id, message)
            VALUES (1, ?)
            """,
                        (
                "Welcome to Teach Guru Filter Bot!\n"
                "Select a group or channel to manage.",
                        )
        )


# ==========================================
# DATABASE HELPERS
# ==========================================

def get_setting(chat_id, key, default=0):
    allowed = {
        "auto_filter",
        "antispam",
        "welcome",
        "approval_mode"
    }

    if key not in allowed:
        return default

    with db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
            (chat_id,)
        )

        row = conn.execute(
            f"SELECT {key} FROM settings WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()

    return row[key] if row else default


def set_setting(chat_id, key, value):
    allowed = {
        "auto_filter",
        "antispam",
        "welcome",
        "approval_mode"
    }

    if key not in allowed:
        return False

    with db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
            (chat_id,)
        )

        conn.execute(
            f"UPDATE settings SET {key} = ? WHERE chat_id = ?",
            (int(value), chat_id)
        )

    return True


# ==========================================
# CHAT HELPERS
# ==========================================

def save_chat(chat):
    if not chat:
        return

    chat_id = chat.id
    title = chat.title or str(chat_id)
    chat_type = str(chat.type)

    with db() as conn:
        conn.execute(
            """
            INSERT INTO chats (chat_id, title, chat_type)
            VALUES (?, ?, ?)
            ON CONFLICT(chat_id)
            DO UPDATE SET
                title = excluded.title,
                chat_type = excluded.chat_type
            """,
            (chat_id, title, chat_type)
        )


def get_chat_title(chat_id):
    with db() as conn:
        row = conn.execute(
            "SELECT title FROM chats WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()

    return row["title"] if row else str(chat_id)


def get_managed_chat(update, context):
    user = update.effective_user

    if not user:
        return None

    if update.effective_chat and update.effective_chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):
        return update.effective_chat.id

    with db() as conn:
        row = conn.execute(
            "SELECT chat_id FROM user_selection WHERE user_id = ?",
            (user.id,)
        ).fetchone()

    return row["chat_id"] if row else None


# ==========================================
# USER SELECTION
# ==========================================

def set_user_selection(user_id, chat_id):
    with db() as conn:
        conn.execute(
            """
            INSERT INTO user_selection (user_id, chat_id)
            VALUES (?, ?)
            ON CONFLICT(user_id)
            DO UPDATE SET chat_id = excluded.chat_id
            """,
            (user_id, chat_id)
        )


def get_user_selection(user_id):
    with db() as conn:
        row = conn.execute(
            "SELECT chat_id FROM user_selection WHERE user_id = ?",
            (user_id,)
        ).fetchone()

    return row["chat_id"] if row else None
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 3/15
# OWNER & ADMIN MANAGEMENT
# ==========================================


# ==========================================
# OWNER CHECK
# ==========================================

def is_owner(update):
    user = update.effective_user

    if not user:
        return False

    return user.id == OWNER_ID


# ==========================================
# CHECK USER ADMIN
# ==========================================

async def is_admin(context, chat_id, user_id):

    if user_id == OWNER_ID:
        return True

    try:
        member = await context.bot.get_chat_member(
            chat_id=chat_id,
            user_id=user_id
        )

        return member.status in (
            "administrator",
            "creator"
        )

    except TelegramError:
        return False


# ==========================================
# CHECK BOT ADMIN
# ==========================================

async def is_bot_admin(context, chat_id):

    try:
        bot_id = context.bot.id

        member = await context.bot.get_chat_member(
            chat_id=chat_id,
            user_id=bot_id
        )

        return member.status in (
            "administrator",
            "creator"
        )

    except TelegramError:
        return False


# ==========================================
# ADMIN ACCESS FOR SELECTED CHAT
# ==========================================

async def check_managed_admin(update, context):

    user = update.effective_user

    if not user:
        return None

    chat_id = get_managed_chat(update, context)

    if not chat_id:
        await update.effective_message.reply_text(
            "⚠️ First select a group or channel using /start."
        )
        return None

    if not await is_admin(context, chat_id, user.id):
        await update.effective_message.reply_text(
            "❌ You are not an administrator of this group."
        )
        return None

    if not await is_bot_admin(context, chat_id):
        await update.effective_message.reply_text(
            "⚠️ Please make the bot an administrator first."
        )
        return None

    return chat_id


# ==========================================
# SAVE CHAT WHEN BOT IS ADDED OR PROMOTED
# ==========================================

async def my_chat_member_update(update, context):

    result = update.my_chat_member

    if not result:
        return

    chat = result.chat
    save_chat(chat)

    new_status = result.new_chat_member.status

    bot_admin = new_status in (
        "administrator",
        "creator"
    )

    with db() as conn:
        conn.execute(
            """
            UPDATE chats
            SET bot_is_admin = ?
            WHERE chat_id = ?
            """,
            (int(bot_admin), chat.id)
        )

    if bot_admin:
        with db() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
                (chat.id,)
            )


# ==========================================
# TRACK GROUP MESSAGES
# ==========================================

async def track_group_message(update, context):

    chat = update.effective_chat

    if not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):
        return

    save_chat(chat)

    bot_admin = await is_bot_admin(
        context,
        chat.id
    )

    with db() as conn:
        conn.execute(
            """
            UPDATE chats
            SET bot_is_admin = ?
            WHERE chat_id = ?
            """,
            (int(bot_admin), chat.id)
        )


# ==========================================
# GET AVAILABLE CHATS
# ==========================================

def get_available_chats():

    with db() as conn:
        rows = conn.execute(
            """
            SELECT chat_id, title, chat_type
            FROM chats
            WHERE bot_is_admin = 1
            ORDER BY title COLLATE NOCASE
            """
        ).fetchall()

    return rows
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 4/15
# MAIN MENU & CHAT SELECTION
# ==========================================


# ==========================================
# MAIN MENU KEYBOARD
# ==========================================

def main_keyboard():

    keyboard = [
        [
            InlineKeyboardButton(
                "👥 Select Group",
                callback_data="menu:groups"
            ),
            InlineKeyboardButton(
                "📢 Select Channel",
                callback_data="menu:channels"
            )
        ],
        [
            InlineKeyboardButton(
                "📖 Help & Guide",
                callback_data="menu:help"
            )
        ]
    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# GROUP DASHBOARD KEYBOARD
# ==========================================

def dashboard_keyboard():

    keyboard = [
        [
            InlineKeyboardButton(
                "🔎 Text Filters",
                callback_data="feature:text"
            )
        ],
        [
            InlineKeyboardButton(
                "🔘 Button Filters",
                callback_data="feature:button"
            )
        ],
        [
            InlineKeyboardButton(
                "📁 Media Filters",
                callback_data="feature:media"
            )
        ],
        [
            InlineKeyboardButton(
                "⚙️ Group Settings",
                callback_data="feature:settings"
            )
        ],
        [
            InlineKeyboardButton(
                "👋 Welcome Settings",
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
                "🔙 Main Menu",
                callback_data="menu:home"
            )
        ]
    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# CHAT SELECTION KEYBOARD
# ==========================================

def chat_selection_keyboard(chat_type):

    chats = get_available_chats()

    keyboard = []

    for chat in chats:

        saved_type = chat["chat_type"]

        if chat_type == "group":
            if saved_type not in (
                "group",
                "supergroup"
            ):
                continue

        elif chat_type == "channel":
            if saved_type != "channel":
                continue

        keyboard.append([
            InlineKeyboardButton(
                f"📌 {chat['title']}",
                callback_data=f"selectchat:{chat['chat_id']}"
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            "🔙 Main Menu",
            callback_data="menu:home"
        )
    ])

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# SHOW MAIN MENU
# ==========================================

async def show_main_menu(update, context):

    message = update.effective_message

    text = (
        "🤖 Teach Guru Filter Bot\n\n"
        "Welcome!\n"
        "Select a group or channel to manage."
    )

    await message.reply_text(
        text,
        reply_markup=main_keyboard()
    )


# ==========================================
# SHOW GROUP DASHBOARD
# ==========================================

async def show_group_dashboard(
    query,
    context,
    chat_id
):

    title = get_chat_title(chat_id)

    await query.edit_message_text(
        f"📊 {title}\n\n"
        "Choose a feature:",
        reply_markup=dashboard_keyboard()
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 5/15
# START COMMAND & MENU CALLBACK
# ==========================================


# ==========================================
# START COMMAND
# ==========================================

async def start_command(update, context):

    chat = update.effective_chat

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        save_chat(chat)

        await update.effective_message.reply_text(
            "🤖 Teach Guru Filter Bot is active!\n\n"
            "Use /help to see available commands."
        )
        return

    await show_main_menu(update, context)


# ==========================================
# MAIN MENU CALLBACK
# ==========================================

async def menu_callback(update, context):

    query = update.callback_query
    await query.answer()

    data = query.data
    user = query.from_user

    if data == "menu:home":

        await query.edit_message_text(
            "🤖 Teach Guru Filter Bot\n\n"
            "Select a group or channel to manage.",
            reply_markup=main_keyboard()
        )
        return

    if data == "menu:groups":

        await query.edit_message_text(
            "👥 Select a Group\n\n"
            "Choose a group from the list:",
            reply_markup=chat_selection_keyboard("group")
        )
        return

    if data == "menu:channels":

        await query.edit_message_text(
            "📢 Select a Channel\n\n"
            "Choose a channel from the list:",
            reply_markup=chat_selection_keyboard("channel")
        )
        return

    if data == "menu:help":

        help_text = (
            "📖 Teach Guru Filter Bot Guide\n\n"
            "/start - Open main menu\n"
            "/help - Show commands\n"
            "/add keyword | reply - Add text filter\n"
            "/del keyword - Delete text filter\n"
            "/filters - List text filters\n"
            "/addbutton keyword | reply | button | URL\n"
            "/addmedia keyword - Add media filter\n"
            "/auto on/off - Toggle auto filter\n"
            "/welcome on/off - Toggle welcome\n"
            "/antispam on/off - Toggle anti-spam\n"
            "/panel - Open group dashboard"
        )

        await query.edit_message_text(
            help_text,
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🔙 Main Menu",
                        callback_data="menu:home"
                    )
                ]
            ])
        )
        return


# ==========================================
# SELECT GROUP OR CHANNEL CALLBACK
# ==========================================

async def choose_chat_callback(update, context):

    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    data = query.data

    try:
        chat_id = int(data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text(
            "❌ Invalid group selection."
        )
        return

    with db() as conn:
        row = conn.execute(
            """
            SELECT chat_id, title, chat_type, bot_is_admin
            FROM chats
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()

    if not row:
        await query.edit_message_text(
            "❌ This group or channel is not available."
        )
        return

    if not await is_admin(
        context,
        chat_id,
        user_id
    ):
        await query.edit_message_text("You are not an admin of this chat.")
        return

    if not await is_bot_admin(context, chat_id):
        await query.edit_message_text("Bot must be an administrator first.")
        return

    set_user_selection(user_id, chat_id)

    await show_group_dashboard(
        query,
        context,
        chat_id
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 6/15
# FEATURE MENUS & SUBMENUS
# ==========================================


# ==========================================
# FILTER SUBMENU KEYBOARD
# ==========================================

def filter_menu_keyboard(filter_type):

    keyboard = [
        [
            InlineKeyboardButton(
                "➕ Add Filter",
                callback_data=f"action:{filter_type}:add"
            )
        ],
        [
            InlineKeyboardButton(
                "🗑 Delete Filter",
                callback_data=f"action:{filter_type}:delete"
            )
        ],
        [
            InlineKeyboardButton(
                "📋 List Filters",
                callback_data=f"action:{filter_type}:list"
            )
        ],
        [
            InlineKeyboardButton(
                "🔙 Back to Dashboard",
                callback_data="menu:dashboard"
            )
        ]
    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# FEATURE CALLBACK
# ==========================================

async def feature_callback(update, context):

    query = update.callback_query
    await query.answer()

    data = query.data
    user_id = query.from_user.id

    chat_id = get_user_selection(user_id)

    if not chat_id:
        await query.edit_message_text(
            "⚠️ Please select a group first.",
            reply_markup=main_keyboard()
        )
        return

    if not await is_admin(context, chat_id, user_id):
        await query.edit_message_text("❌ You are not an admin of this group.")
        return

    if not await is_bot_admin(context, chat_id):
        await query.edit_message_text("⚠️ Bot must be an administrator.")
        return

    feature = data.split(":", 1)[1]

    # --------------------------------------
    # TEXT FILTERS
    # --------------------------------------

    if feature == "text":

        await query.edit_message_text(
            "🔎 TEXT FILTERS\n\n"
            "Choose what you want to do:",
            reply_markup=filter_menu_keyboard("text")
        )
        return

    # --------------------------------------
    # BUTTON FILTERS
    # --------------------------------------

    if feature == "button":

        await query.edit_message_text(
            "🔘 BUTTON FILTERS\n\n"
            "Choose what you want to do:",
            reply_markup=filter_menu_keyboard("button")
        )
        return

    # --------------------------------------
    # MEDIA FILTERS
    # --------------------------------------

    if feature == "media":

        await query.edit_message_text(
            "🎬 MEDIA FILTERS\n\n"
            "Choose what you want to do:",
            reply_markup=filter_menu_keyboard("media")
        )
        return

    # --------------------------------------
    # GROUP SETTINGS
    # --------------------------------------

    if feature == "settings":

        await query.edit_message_text(
            "⚙️ GROUP SETTINGS\n\n"
            "Manage your group settings here.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "📊 Statistics",
                        callback_data="setting:stats"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🔄 Toggle Auto Filter",
                        callback_data="setting:auto"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🔙 Back to Dashboard",
                        callback_data="menu:dashboard"
                    )
                ]
            ])
        )
        return

    # --------------------------------------
    # WELCOME SETTINGS
    # --------------------------------------

    if feature == "welcome":

        await query.edit_message_text(
            "👋 WELCOME SETTINGS\n\n"
            "Manage your group's welcome message.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "✅ Enable Welcome",
                        callback_data="welcome:on"
                    ),
                    InlineKeyboardButton(
                        "❌ Disable Welcome",
                        callback_data="welcome:off"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "📝 Set Welcome Message",
                        callback_data="welcome:set"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🔘 Add Welcome Button",
                        callback_data="welcome:addbutton"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🗑 Delete Welcome Buttons",
                        callback_data="welcome:deletebuttons"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🔙 Back to Dashboard",
                        callback_data="menu:dashboard"
                    )
                ]
            ])
        )
        return

    # --------------------------------------
    # ANTI-SPAM
    # --------------------------------------

    if feature == "antispam":

        status = get_setting(
            chat_id,
            "antispam",
            0
        )

        status_text = (
            "✅ Enabled" if status else "❌ Disabled"
        )

        await query.edit_message_text(
            "🛡 ANTI-SPAM SETTINGS\n\n"
            f"Current Status: {status_text}",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "✅ Enable",
                        callback_data="antispam:on"
                    ),
                    InlineKeyboardButton(
                        "❌ Disable",
                        callback_data="antispam:off"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🔙 Back to Dashboard",
                        callback_data="menu:dashboard"
                    )
                ]
            ])
        )
        return

    await query.edit_message_text("Unknown feature.")


# ==========================================
# DASHBOARD CALLBACK
# ==========================================

async def dashboard_callback(update, context):

    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    chat_id = get_user_selection(user_id)

    if not chat_id:
        await query.edit_message_text(
            "⚠️ Select a group first.",
            reply_markup=main_keyboard()
        )
        return

    if not await is_admin(context, chat_id, user_id):
        await query.edit_message_text("❌ Admin access required.")
        return

    await show_group_dashboard(
        query,
        context,
        chat_id
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 7/15
# TEXT FILTER SYSTEM
# ==========================================


# ==========================================
# ADD TEXT FILTER
# ==========================================

async def add_text_filter(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    raw_text = message.text.partition(" ")[2].strip()

    if "|" not in raw_text:
        await message.reply_text(
            "❌ Wrong format!\n\n"
            "Use:\n"
            "/add keyword | reply message\n\n"
            "Example:\n"
            "/add hello | Hello! Welcome."
        )
        return

    keyword, reply_text = [
        item.strip()
        for item in raw_text.split("|", 1)
    ]

    if not keyword or not reply_text:
        await message.reply_text(
            "❌ Keyword and reply message are required."
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO text_filters
            (chat_id, keyword, reply_text)
            VALUES (?, ?, ?)
            """,
            (
                chat_id,
                keyword.lower(),
                reply_text
            )
        )

    await message.reply_text(
        f"✅ Text filter added!\n\n"
        f"Keyword: {keyword}\n"
        f"Reply: {reply_text}"
    )


# ==========================================
# DELETE TEXT FILTER
# ==========================================

async def delete_text_filter(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    keyword = message.text.partition(" ")[2].strip().lower()

    if not keyword:
        await message.reply_text(
            "❌ Use:\n/del keyword"
        )
        return

    with db() as conn:
        cursor = conn.execute(
            """
            DELETE FROM text_filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat_id, keyword)
        )

        deleted = cursor.rowcount

    if deleted:
        await message.reply_text(
            f"✅ Deleted text filter: {keyword}"
        )
    else:
        await message.reply_text(
            f"❌ Filter not found: {keyword}"
        )


# ==========================================
# LIST TEXT FILTERS
# ==========================================

async def list_text_filters(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:
        rows = conn.execute(
            """
            SELECT keyword
            FROM text_filters
            WHERE chat_id = ?
            ORDER BY keyword COLLATE NOCASE
            """,
            (chat_id,)
        ).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "📭 No text filters found."
        )
        return

    text = "🔎 TEXT FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):
        text += f"{number}. {row['keyword']}\n"

    await update.effective_message.reply_text(text)


# ==========================================
# SEND TEXT FILTER LIST FROM MENU
# ==========================================

async def send_text_filter_list(query, chat_id):

    with db() as conn:
        rows = conn.execute(
            """
            SELECT keyword
            FROM text_filters
            WHERE chat_id = ?
            ORDER BY keyword COLLATE NOCASE
            """,
            (chat_id,)
        ).fetchall()

    if not rows:
        await query.edit_message_text(
            "📭 No text filters found.",
            reply_markup=filter_menu_keyboard("text")
        )
        return

    text = "🔎 TEXT FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):
        text += f"{number}. {row['keyword']}\n"

    await query.edit_message_text(
        text,
        reply_markup=filter_menu_keyboard("text")
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 8/15
# BUTTON FILTER SYSTEM
# ==========================================


# ==========================================
# ADD BUTTON FILTER
# ==========================================

async def add_button_filter(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    raw_text = message.text.partition(" ")[2].strip()

    parts = [
        item.strip()
        for item in raw_text.split("|")
    ]

    if len(parts) != 4:
        await message.reply_text(
            "❌ Wrong format!\n\n"
            "Use:\n"
            "/addbutton keyword | reply | button text | URL\n\n"
            "Example:\n"
            "/addbutton mic | Here is your Mic | CLICK HERE | https://t.me/Sharechatguru_bot/4786"
        )
        return

    keyword, reply_text, button_text, button_url = parts

    if not all(parts):
        await message.reply_text(
            "❌ All four fields are required."
        )
        return

    if not re.match(
        r"^https?://",
        button_url,
        re.IGNORECASE
    ):
        await message.reply_text(
            "❌ Button URL must start with http:// or https://"
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO button_filters
            (chat_id, keyword, reply_text, button_text, button_url)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                keyword.lower(),
                reply_text,
                button_text,
                button_url
            )
        )

    await message.reply_text(
        f"✅ Button filter added!\n\n"
        f"Keyword: {keyword}\n"
        f"Reply: {reply_text}\n"
        f"Button: {button_text}\n"
        f"URL: {button_url}"
    )


# ==========================================
# DELETE BUTTON FILTER
# ==========================================

async def delete_button_filter(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    keyword = message.text.partition(" ")[2].strip().lower()

    if not keyword:
        await message.reply_text(
            "❌ Use:\n/delbutton keyword"
        )
        return

    with db() as conn:
        cursor = conn.execute(
            """
            DELETE FROM button_filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat_id, keyword)
        )

    if cursor.rowcount:
        await message.reply_text(
            f"✅ Deleted button filter: {keyword}"
        )
    else:
        await message.reply_text(
            f"❌ Button filter not found: {keyword}"
        )


# ==========================================
# LIST BUTTON FILTERS
# ==========================================

async def list_button_filters(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:
        rows = conn.execute(
            """
            SELECT keyword, button_text, button_url
            FROM button_filters
            WHERE chat_id = ?
            ORDER BY keyword COLLATE NOCASE
            """,
            (chat_id,)
        ).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "📭 No button filters found."
        )
        return

    text = "🔘 BUTTON FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):
        text += (
            f"{number}. {row['keyword']}\n"
            f"   Button: {row['button_text']}\n"
            f"   URL: {row['button_url']}\n\n"
        )

    await update.effective_message.reply_text(text)


# ==========================================
# SEND BUTTON FILTER LIST FROM MENU
# ==========================================

async def send_button_filter_list(query, chat_id):

    with db() as conn:
        rows = conn.execute(
            """
            SELECT keyword, button_text
            FROM button_filters
            WHERE chat_id = ?
            ORDER BY keyword COLLATE NOCASE
            """,
            (chat_id,)
        ).fetchall()

    if not rows:
        await query.edit_message_text(
            "📭 No button filters found.",
            reply_markup=filter_menu_keyboard("button")
        )
        return

    text = "🔘 BUTTON FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):
        text += (
            f"{number}. {row['keyword']}\n"
            f"   Button: {row['button_text']}\n"
        )

    await query.edit_message_text(
        text,
        reply_markup=filter_menu_keyboard("button")
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 9/15
# MEDIA FILTER SYSTEM
# ==========================================


# ==========================================
# ADD MEDIA FILTER
# ==========================================

async def add_media_filter(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    media_message = message.reply_to_message

    if not media_message:
        await message.reply_text(
            "❌ Reply to a photo, video, document or audio with:\n\n"
            "/addmedia keyword\n\n"
            "Example: /addmedia mic"
        )
        return

    keyword = message.text.partition(" ")[2].strip().lower()

    if not keyword:
        await message.reply_text(
            "❌ Keyword is required.\n\n"
            "Use: /addmedia keyword"
        )
        return

    file_id = None
    media_type = None

    if media_message.photo:
        file_id = media_message.photo[-1].file_id
        media_type = "photo"

    elif media_message.video:
        file_id = media_message.video.file_id
        media_type = "video"

    elif media_message.document:
        file_id = media_message.document.file_id
        media_type = "document"

    elif media_message.audio:
        file_id = media_message.audio.file_id
        media_type = "audio"

    elif media_message.voice:
        file_id = media_message.voice.file_id
        media_type = "voice"

    elif media_message.animation:
        file_id = media_message.animation.file_id
        media_type = "animation"

    if not file_id:
        await message.reply_text(
            "❌ Unsupported media type."
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO media_filters
            (chat_id, keyword, media_type, file_id)
            VALUES (?, ?, ?, ?)
            """,
            (
                chat_id,
                keyword,
                media_type,
                file_id
            )
        )

    await message.reply_text(
        f"✅ Media filter added!\n\n"
        f"Keyword: {keyword}\n"
        f"Type: {media_type}"
    )


# ==========================================
# DELETE MEDIA FILTER
# ==========================================

async def delete_media_filter(update, context):

    chat_id = await check_managed_admin(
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
            "❌ Use:\n/delmedia keyword"
        )
        return

    with db() as conn:
        cursor = conn.execute(
            """
            DELETE FROM media_filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat_id, keyword)
        )

    if cursor.rowcount:
        await update.effective_message.reply_text(
            f"✅ Deleted media filter: {keyword}"
        )
    else:
        await update.effective_message.reply_text(
            f"❌ Media filter not found: {keyword}"
        )


# ==========================================
# LIST MEDIA FILTERS
# ==========================================

async def list_media_filters(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:
        rows = conn.execute(
            """
            SELECT keyword, media_type
            FROM media_filters
            WHERE chat_id = ?
            ORDER BY keyword COLLATE NOCASE
            """,
            (chat_id,)
        ).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "📭 No media filters found."
        )
        return

    text = "🎬 MEDIA FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):
        text += (
            f"{number}. {row['keyword']}\n"
            f"   Type: {row['media_type']}\n"
        )

    await update.effective_message.reply_text(text)


# ==========================================
# SEND MEDIA FILTER LIST FROM MENU
# ==========================================

async def send_media_filter_list(query, chat_id):

    with db() as conn:
        rows = conn.execute(
            """
            SELECT keyword, media_type
            FROM media_filters
            WHERE chat_id = ?
            ORDER BY keyword COLLATE NOCASE
            """,
            (chat_id,)
        ).fetchall()

    if not rows:
        await query.edit_message_text(
            "📭 No media filters found.",
            reply_markup=filter_menu_keyboard("media")
        )
        return

    text = "🎬 MEDIA FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):
        text += (
            f"{number}. {row['keyword']}\n"
            f"   Type: {row['media_type']}\n"
        )

    await query.edit_message_text(
        text,
        reply_markup=filter_menu_keyboard("media")
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 10/15
# AUTO FILTER SYSTEM
# ==========================================


# ==========================================
# TEXT FILTER RESPONSE
# ==========================================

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

    if not message.text:
        return

    if message.text.startswith("/"):
        return

    save_chat(chat)

    if not get_setting(chat.id, "auto_filter", 1):
        return

    keyword = message.text.strip().lower()

    # --------------------------------------
    # CHECK TEXT FILTER
    # --------------------------------------

    with db() as conn:
        text_row = conn.execute(
            """
            SELECT reply_text
            FROM text_filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat.id, keyword)
        ).fetchone()

    if text_row:
        await message.reply_text(
            text_row["reply_text"]
        )
        return

    # --------------------------------------
    # CHECK BUTTON FILTER
    # --------------------------------------

    with db() as conn:
        button_row = conn.execute(
            """
            SELECT reply_text, button_text, button_url
            FROM button_filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat.id, keyword)
        ).fetchone()

    if button_row:

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    button_row["button_text"],
                    url=button_row["button_url"]
                )
            ]
        ])

        await message.reply_text(
            button_row["reply_text"],
            reply_markup=keyboard
        )
        return

    # --------------------------------------
    # CHECK MEDIA FILTER
    # --------------------------------------

    with db() as conn:
        media_row = conn.execute(
            """
            SELECT media_type, file_id
            FROM media_filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat.id, keyword)
        ).fetchone()

    if not media_row:
        return

    media_type = media_row["media_type"]
    file_id = media_row["file_id"]

    if media_type == "photo":
        await message.reply_photo(file_id)

    elif media_type == "video":
        await message.reply_video(file_id)

    elif media_type == "document":
        await message.reply_document(file_id)

    elif media_type == "audio":
        await message.reply_audio(file_id)

    elif media_type == "voice":
        await message.reply_voice(file_id)

    elif media_type == "animation":
        await message.reply_animation(file_id)


# ==========================================
# AUTO FILTER ON/OFF COMMAND
# ==========================================

async def auto_command(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:
        status = get_setting(
            chat_id,
            "auto_filter",
            1
        )

        await update.effective_message.reply_text(
            "⚙️ Auto Filter Status: "
            + ("ON" if status else "OFF")
            + "\n\nUse /auto on or /auto off"
        )
        return

    value = context.args[0].lower()

    if value == "on":
        set_setting(chat_id, "auto_filter", 1)

        await update.effective_message.reply_text(
            "✅ Auto Filter Enabled."
        )

    elif value == "off":
        set_setting(chat_id, "auto_filter", 0)

        await update.effective_message.reply_text(
            "❌ Auto Filter Disabled."
        )

    else:
        await update.effective_message.reply_text(
            "❌ Use:\n/auto on\n/auto off"
        )
        # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 11/15
# WELCOME SYSTEM
# ==========================================


# ==========================================
# WELCOME SETTINGS COMMAND
# ==========================================

async def welcome_command(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:
        status = get_setting(chat_id, "welcome", 1)

        await update.effective_message.reply_text(
            "👋 Welcome Settings\n\n"
            f"Status: {'ON' if status else 'OFF'}\n\n"
            "Use /welcome on or /welcome off"
        )
        return

    value = context.args[0].lower()

    if value == "on":
        set_setting(chat_id, "welcome", 1)
        await update.effective_message.reply_text(
            "✅ Welcome enabled."
        )

    elif value == "off":
        set_setting(chat_id, "welcome", 0)
        await update.effective_message.reply_text(
            "❌ Welcome disabled."
        )

    else:
        await update.effective_message.reply_text(
            "❌ Use /welcome on or /welcome off"
        )


# ==========================================
# SET WELCOME MESSAGE
# ==========================================

async def set_welcome_command(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    welcome_text = message.text.partition(" ")[2].strip()

    if not welcome_text:
        await message.reply_text(
            "❌ Use:\n/setwelcome Your welcome message"
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO welcome_messages
            (chat_id, message)
            VALUES (?, ?)
            """,
            (chat_id, welcome_text)
        )

    await message.reply_text(
        "✅ Welcome message saved."
    )


# ==========================================
# ADD WELCOME BUTTON
# ==========================================

async def add_welcome_button(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    raw_text = update.effective_message.text.partition(" ")[2].strip()
    parts = [item.strip() for item in raw_text.split("|")]

    if len(parts) != 2 or not all(parts):
        await update.effective_message.reply_text(
            "❌ Use:\n"
            "/addwelcomebutton Button Text | URL"
        )
        return

    button_text, button_url = parts

    if not re.match(
        r"^https?://",
        button_url,
        re.IGNORECASE
    ):
        await update.effective_message.reply_text(
            "❌ URL must start with http:// or https://"
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT INTO welcome_buttons
            (chat_id, text, url)
            VALUES (?, ?, ?)
            """,
            (chat_id, button_text, button_url)
        )

    await update.effective_message.reply_text(
        "✅ Welcome button added."
    )


# ==========================================
# DELETE WELCOME BUTTONS
# ==========================================

async def delete_welcome_buttons(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:
        conn.execute(
            "DELETE FROM welcome_buttons WHERE chat_id = ?",
            (chat_id,)
        )

    await update.effective_message.reply_text(
        "🗑 All welcome buttons deleted."
    )


# ==========================================
# SHOW WELCOME MESSAGE
# ==========================================

async def show_welcome_message(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:
        row = conn.execute(
            """
            SELECT message
            FROM welcome_messages
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()

        buttons = conn.execute(
            """
            SELECT text, url
            FROM welcome_buttons
            WHERE chat_id = ?
            ORDER BY id
            """,
            (chat_id,)
        ).fetchall()

    welcome_text = (
        row["message"]
        if row
        else "Welcome {mention}!"
    )

    keyboard = []

    for button in buttons:
        keyboard.append([
            InlineKeyboardButton(
                button["text"],
                url=button["url"]
            )
        ])

    await update.effective_message.reply_text(
        welcome_text.replace(
            "{mention}",
            update.effective_user.mention_html()
        ),
        parse_mode="HTML",
        reply_markup=(
            InlineKeyboardMarkup(keyboard)
            if keyboard else None
        )
    )


# ==========================================
# NEW MEMBER WELCOME HANDLER
# ==========================================

async def new_member_welcome(update, context):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if not message.new_chat_members:
        return

    if not get_setting(chat.id, "welcome", 1):
        return

    with db() as conn:
        row = conn.execute(
            """
            SELECT message
            FROM welcome_messages
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchone()

        buttons = conn.execute(
            """
            SELECT text, url
            FROM welcome_buttons
            WHERE chat_id = ?
            ORDER BY id
            """,
            (chat.id,)
        ).fetchall()

    welcome_text = (
        row["message"]
        if row
        else "Welcome {mention}!"
    )

    keyboard = []

    for button in buttons:
        keyboard.append([
            InlineKeyboardButton(
                button["text"],
                url=button["url"]
            )
        ])

    for new_user in message.new_chat_members:

        if new_user.is_bot:
            continue

        text = welcome_text.replace(
            "{mention}",
            new_user.mention_html()
        )

        await message.reply_text(
            text,
            parse_mode="HTML",
            reply_markup=(
                InlineKeyboardMarkup(keyboard)
                if keyboard else None
            )
        )
        # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 12/15
# ANTI-SPAM SYSTEM
# ==========================================


# ==========================================
# ANTI-SPAM ON/OFF COMMAND
# ==========================================

async def antispam_command(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:
        status = get_setting(
            chat_id,
            "antispam",
            0
        )

        await update.effective_message.reply_text(
            "🛡 Anti-Spam Status: "
            + ("ON" if status else "OFF")
            + "\n\nUse /antispam on or /antispam off"
        )
        return

    value = context.args[0].lower()

    if value == "on":
        set_setting(chat_id, "antispam", 1)

        await update.effective_message.reply_text(
            "✅ Anti-Spam Enabled."
        )

    elif value == "off":
        set_setting(chat_id, "antispam", 0)

        spam_tracker.clear()

        await update.effective_message.reply_text(
            "❌ Anti-Spam Disabled."
        )

    else:
        await update.effective_message.reply_text(
            "❌ Use:\n/antispam on\n/antispam off"
        )


# ==========================================
# ANTI-SPAM MESSAGE HANDLER
# ==========================================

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

    if not get_setting(chat.id, "antispam", 0):
        return

    # Do not punish group administrators.
    if await is_admin(context, chat.id, user.id):
        return

    now = monotonic()
    key = (chat.id, user.id)

    history = spam_tracker[key]

    while history and now - history[0] > SPAM_WINDOW_SECONDS:
        history.popleft()

    history.append(now)

    if len(history) <= SPAM_MAX_MESSAGES:
        return

    try:
        mute_until = datetime.now(timezone.utc) + timedelta(seconds=SPAM_MUTE_SECONDS)

        await context.bot.restrict_chat_member(
            chat_id=chat.id,
            user_id=user.id,
            permissions=ChatPermissions(
                can_send_messages=False
            ),
            until_date=mute_until
        )

        await message.reply_text(
            f"🛡 {user.mention_html()} muted for spam.",
            parse_mode="HTML"
        )

        history.clear()

    except TelegramError as error:
        logger.warning(
            "Could not mute spammer %s in %s: %s",
            user.id,
            chat.id,
            error
        )
        # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 13/15
# CLONE & STATISTICS SYSTEM
# ==========================================


# ==========================================
# CLONE FILTERS
# ==========================================

async def clone_command(update, context):

    message = update.effective_message

    if not is_owner(update):
        await message.reply_text(
            "❌ Only the bot owner can use this command."
        )
        return

    if len(context.args) != 2:
        await message.reply_text(
            "❌ Wrong format!\n\n"
            "Use:\n"
            "/clone SOURCE_CHAT_ID TARGET_CHAT_ID"
        )
        return

    try:
        source_id = int(context.args[0])
        target_id = int(context.args[1])
    except ValueError:
        await message.reply_text(
            "❌ Both chat IDs must be numbers."
        )
        return

    if source_id == target_id:
        await message.reply_text(
            "❌ Source and target cannot be the same."
        )
        return

    try:
        source_member = await context.bot.get_chat_member(
            source_id,
            context.bot.id
        )
        target_member = await context.bot.get_chat_member(
            target_id,
            context.bot.id
        )

        if source_member.status not in ("administrator", "creator"):
            await message.reply_text(
                "❌ Bot is not an admin in the source group."
            )
            return

        if target_member.status not in ("administrator", "creator"):
            await message.reply_text(
                "❌ Bot is not an admin in the target group."
            )
            return

    except TelegramError as error:
        await message.reply_text(
            f"❌ Could not access both groups.\n{error}"
        )
        return

    with db() as conn:

        # Copy text filters
        conn.execute(
            """
            INSERT OR REPLACE INTO text_filters
            (chat_id, keyword, reply_text)
            SELECT ?, keyword, reply_text
            FROM text_filters
            WHERE chat_id = ?
            """,
            (target_id, source_id)
        )

        # Copy button filters
        conn.execute(
            """
            INSERT OR REPLACE INTO button_filters
            (chat_id, keyword, reply_text, button_text, button_url)
            SELECT ?, keyword, reply_text, button_text, button_url
            FROM button_filters
            WHERE chat_id = ?
            """,
            (target_id, source_id)
        )

        # Copy media filters
        conn.execute(
            """
            INSERT OR REPLACE INTO media_filters
            (chat_id, keyword, media_type, file_id)
            SELECT ?, keyword, media_type, file_id
            FROM media_filters
            WHERE chat_id = ?
            """,
            (target_id, source_id)
        )

    await message.reply_text(
        "✅ Clone completed!\n\n"
        f"Source: {source_id}\n"
        f"Target: {target_id}\n\n"
        "Text, Button and Media filters copied."
    )


# ==========================================
# GROUP STATISTICS
# ==========================================

async def group_stats_text(chat_id):

    with db() as conn:

        text_count = conn.execute(
            "SELECT COUNT(*) FROM text_filters WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()[0]

        button_count = conn.execute(
            "SELECT COUNT(*) FROM button_filters WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()[0]

        media_count = conn.execute(
            "SELECT COUNT(*) FROM media_filters WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()[0]

        welcome_count = conn.execute(
            "SELECT COUNT(*) FROM welcome_buttons WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()[0]

    auto_status = get_setting(
        chat_id,
        "auto_filter",
        1
    )

    spam_status = get_setting(
        chat_id,
        "antispam",
        0
    )

    welcome_status = get_setting(
        chat_id,
        "welcome",
        1
    )

    return (
        "📊 GROUP STATISTICS\n\n"
        f"Group: {get_chat_title(chat_id)}\n\n"
        f"🔎 Text Filters: {text_count}\n"
        f"🔘 Button Filters: {button_count}\n"
        f"🎬 Media Filters: {media_count}\n"
        f"👋 Welcome Buttons: {welcome_count}\n\n"
        f"Auto Filter: {'ON' if auto_status else 'OFF'}\n"
        f"Anti-Spam: {'ON' if spam_status else 'OFF'}\n"
        f"Welcome: {'ON' if welcome_status else 'OFF'}"
    )


# ==========================================
# GROUP STATISTICS COMMAND
# ==========================================

async def stats_command(update, context):

    message = update.effective_message

    if is_owner(update):
        with db() as conn:

            chats = conn.execute(
                "SELECT COUNT(*) FROM chats"
            ).fetchone()[0]

            text_count = conn.execute(
                "SELECT COUNT(*) FROM text_filters"
            ).fetchone()[0]

            button_count = conn.execute(
                "SELECT COUNT(*) FROM button_filters"
            ).fetchone()[0]

            media_count = conn.execute(
                "SELECT COUNT(*) FROM media_filters"
            ).fetchone()[0]

        await message.reply_text(
            "👑 OWNER STATISTICS\n\n"
            f"📢 Saved Groups/Channels: {chats}\n"
            f"🔎 Text Filters: {text_count}\n"
            f"🔘 Button Filters: {button_count}\n"
            f"🎬 Media Filters: {media_count}"
        )
        return

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    await message.reply_text(
        await group_stats_text(chat_id)
    )


# ==========================================
# PANEL COMMAND
# ==========================================

async def panel_command(update, context):

    chat_id = await check_managed_admin(
        update,
        context
    )

    if not chat_id:
        return

    await update.effective_message.reply_text(
        f"📊 {get_chat_title(chat_id)}\n\n"
        "Choose a feature:",
        reply_markup=dashboard_keyboard()
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 14/15
# HELP, START SETTINGS & BROADCAST
# ==========================================


# ==========================================
# HELP COMMAND
# ==========================================

async def help_command(update, context):

    help_text = (
        "🤖 TEACH GURU FILTER BOT\n"
        "📖 COMMAND GUIDE\n\n"

        "🔎 TEXT FILTERS\n"
        "/add keyword | reply\n"
        "/del keyword\n"
        "/filters\n\n"

        "🔘 BUTTON FILTERS\n"
        "/addbutton keyword | reply | button text | URL\n"
        "/delbutton keyword\n"
        "/listbuttons\n\n"

        "🎬 MEDIA FILTERS\n"
        "/addmedia keyword\n"
        "/delmedia keyword\n"
        "/listmedia\n\n"

        "⚙️ GROUP SETTINGS\n"
        "/auto on\n"
        "/auto off\n"
        "/panel\n"
        "/stats\n\n"

        "👋 WELCOME SETTINGS\n"
        "/welcome on\n"
        "/welcome off\n"
        "/setwelcome Your message\n"
        "/addwelcomebutton Button | URL\n"
        "/delwelcomebuttons\n"
        "/showwelcome\n\n"

        "🛡 ANTI-SPAM\n"
        "/antispam on\n"
        "/antispam off\n\n"

        "👑 OWNER COMMANDS\n"
        "/clone SOURCE_ID TARGET_ID\n"
        "/broadcast Your message\n\n"

        "Use /start to open the main menu."
    )

    await update.effective_message.reply_text(
        help_text
    )


# ==========================================
# GUIDE COMMAND
# ==========================================

async def guide_command(update, context):

    await update.effective_message.reply_text(
        "📖 TEACH GURU FILTER BOT GUIDE\n\n"
        "1. Open /start.\n"
        "2. Select Group or Channel.\n"
        "3. Open the Dashboard.\n"
        "4. Choose Text, Button or Media Filters.\n"
        "5. Add, Delete or List filters.\n"
        "6. Manage Welcome and Anti-Spam settings.\n\n"
        "For commands, use /help."
    )


# ==========================================
# SET START MESSAGE
# ==========================================

async def set_start_command(update, context):

    if not is_owner(update):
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
            "❌ Use:\n/setstart Your start message"
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO start_config (id, message)
            VALUES (1, ?)
            """,
            (message_text,)
        )

    await update.effective_message.reply_text(
        "✅ Start message updated."
    )


# ==========================================
# ADD START BUTTON
# ==========================================

async def add_start_button(update, context):

    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    raw_text = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    parts = [
        item.strip()
        for item in raw_text.split("|")
    ]

    if len(parts) != 2 or not all(parts):
        await update.effective_message.reply_text(
            "❌ Use:\n/addstartbutton Button Text | URL"
        )
        return

    button_text, button_url = parts

    if not re.match(
        r"^https?://",
        button_url,
        re.IGNORECASE
    ):
        await update.effective_message.reply_text(
            "❌ URL must start with http:// or https://"
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT INTO start_buttons (text, url, position)
            VALUES (?, ?, ?)
            """,
            (
                button_text,
                button_url,
                0
            )
        )

    await update.effective_message.reply_text(
        "✅ Start button added."
    )


# ==========================================
# DELETE START BUTTON
# ==========================================

async def delete_start_button(update, context):

    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    raw_text = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    if not raw_text.isdigit():
        await update.effective_message.reply_text(
            "❌ Use:\n/delstartbutton BUTTON_ID"
        )
        return

    button_id = int(raw_text)

    with db() as conn:
        cursor = conn.execute(
            "DELETE FROM start_buttons WHERE id = ?",
            (button_id,)
        )

    if cursor.rowcount:
        await update.effective_message.reply_text(
            "🗑 Start button deleted."
        )
    else:
        await update.effective_message.reply_text(
            "❌ Start button ID not found."
        )


# ==========================================
# LIST START BUTTONS
# ==========================================

async def list_start_buttons(update, context):

    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    with db() as conn:
        rows = conn.execute(
            """
            SELECT id, text, url
            FROM start_buttons
            ORDER BY position, id
            """
        ).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "📭 No start buttons found."
        )
        return

    text = "🔘 START BUTTONS\n\n"

    for row in rows:
        text += (
            f"ID: {row['id']}\n"
            f"Text: {row['text']}\n"
            f"URL: {row['url']}\n\n"
        )

    await update.effective_message.reply_text(text)


# ==========================================
# BROADCAST
# ==========================================

async def broadcast_command(update, context):

    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    broadcast_text = (
        update.effective_message.text
        .partition(" ")[2]
        .strip()
    )

    if not broadcast_text:
        await update.effective_message.reply_text(
            "❌ Use:\n/broadcast Your message"
        )
        return

    with db() as conn:
        rows = conn.execute(
            "SELECT chat_id FROM chats"
        ).fetchall()

    success = 0
    failed = 0

    status_message = await update.effective_message.reply_text(
        "📢 Broadcast started..."
    )

    for row in rows:

        chat_id = row["chat_id"]

        try:
            await context.bot.send_message(
                chat_id=chat_id,
                text=broadcast_text
            )
            success += 1

        except TelegramError:
            failed += 1

    await status_message.edit_text(
        "📢 BROADCAST COMPLETED\n\n"
        f"✅ Successful: {success}\n"
        f"❌ Failed: {failed}"
    )
    # ==========================================
# VERSION 6 - REPAIRED FROM VERSION 5 - PART 15/15
# FINAL DATABASE, CALLBACKS & BOT STARTUP
# ==========================================


# ==========================================
# FINAL DATABASE TABLE CHECK
# ==========================================

def ensure_schema():
    """
    Safe additive migration for databases created by earlier Version 5 builds.
    Existing data is preserved. Missing columns are added and old reply fields
    are copied into the column names used by the handlers.
    """
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS text_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            reply_text TEXT,
            UNIQUE(chat_id, keyword)
        );

        CREATE TABLE IF NOT EXISTS button_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            reply_text TEXT,
            button_text TEXT NOT NULL DEFAULT '',
            button_url TEXT NOT NULL DEFAULT '',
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

        CREATE TABLE IF NOT EXISTS welcome_messages (
            chat_id INTEGER PRIMARY KEY,
            message TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS welcome_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            url TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS start_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            message TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS start_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            url TEXT NOT NULL,
            position INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS user_selection (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY,
            title TEXT DEFAULT '',
            chat_type TEXT DEFAULT '',
            added_by INTEGER DEFAULT 0,
            bot_is_admin INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS settings (
            chat_id INTEGER PRIMARY KEY,
            auto_filter INTEGER DEFAULT 1,
            antispam INTEGER DEFAULT 0,
            welcome INTEGER DEFAULT 1,
            approval_mode INTEGER DEFAULT 0
        );
        """)

        def columns(table):
            return {
                row["name"]
                for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
            }

        def add_column(table, name, declaration):
            if name not in columns(table):
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN {name} {declaration}"
                )

        # Earlier V5 tables used a NOT NULL `reply` column. Merely adding
        # `reply_text` is not enough: old NOT NULL constraints would still
        # reject inserts made by the current handlers. Rebuild those tables.
        text_cols = columns("text_filters")
        if "reply" in text_cols:
            conn.execute("ALTER TABLE text_filters RENAME TO text_filters_v5_old")
            conn.execute("""
                CREATE TABLE text_filters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    keyword TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    UNIQUE(chat_id, keyword)
                )
            """)
            old_cols = columns("text_filters_v5_old")
            reply_col = "reply_text" if "reply_text" in old_cols else "reply"
            conn.execute(f"""
                INSERT OR REPLACE INTO text_filters (id, chat_id, keyword, reply_text)
                SELECT id, chat_id, keyword, COALESCE({reply_col}, '')
                FROM text_filters_v5_old
            """)
            conn.execute("DROP TABLE text_filters_v5_old")
        else:
            add_column("text_filters", "reply_text", "TEXT NOT NULL DEFAULT ''")

        button_cols = columns("button_filters")
        if "reply" in button_cols:
            conn.execute("ALTER TABLE button_filters RENAME TO button_filters_v5_old")
            conn.execute("""
                CREATE TABLE button_filters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    keyword TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    button_text TEXT NOT NULL,
                    button_url TEXT NOT NULL,
                    UNIQUE(chat_id, keyword)
                )
            """)
            old_cols = columns("button_filters_v5_old")
            reply_col = "reply_text" if "reply_text" in old_cols else "reply"
            conn.execute(f"""
                INSERT OR REPLACE INTO button_filters
                    (id, chat_id, keyword, reply_text, button_text, button_url)
                SELECT id, chat_id, keyword, COALESCE({reply_col}, ''),
                       COALESCE(button_text, ''), COALESCE(button_url, '')
                FROM button_filters_v5_old
            """)
            conn.execute("DROP TABLE button_filters_v5_old")
        else:
            add_column("button_filters", "reply_text", "TEXT NOT NULL DEFAULT ''")
            add_column("button_filters", "button_text", "TEXT NOT NULL DEFAULT ''")
            add_column("button_filters", "button_url", "TEXT NOT NULL DEFAULT ''")

        # Existing V5 chats/settings tables were created without these fields.
        add_column("chats", "bot_is_admin", "INTEGER DEFAULT 0")
        add_column("chats", "added_by", "INTEGER DEFAULT 0")
        add_column("settings", "auto_filter", "INTEGER DEFAULT 1")
        add_column("settings", "antispam", "INTEGER DEFAULT 0")
        add_column("settings", "welcome", "INTEGER DEFAULT 1")
        add_column("settings", "approval_mode", "INTEGER DEFAULT 0")

        # Preserve the old welcome flag when migrating.
        settings_columns = columns("settings")
        if "welcome_enabled" in settings_columns:
            conn.execute("""
                UPDATE settings
                SET welcome = welcome_enabled
            """)

        conn.execute("""
            INSERT OR IGNORE INTO start_config (id, message)
            VALUES (1, 'Welcome to Teach Guru Filter Bot!\\nSelect a group or channel to manage.')
        """)


# ==========================================
# FILTER ACTION CALLBACK
# ==========================================

async def filter_action_callback(update, context):

    query = update.callback_query
    await query.answer()

    parts = query.data.split(":")

    if len(parts) != 3:
        return

    filter_type = parts[1]
    action = parts[2]

    user_id = query.from_user.id
    chat_id = get_user_selection(user_id)

    if not chat_id:
        await query.edit_message_text(
            "⚠️ Please select a group first."
        )
        return

    if not await is_admin(context, chat_id, user_id):
        await query.edit_message_text("Admin access required.")
        return

    if not await is_bot_admin(context, chat_id):
        await query.edit_message_text("Bot must be an administrator.")
        return

    commands = {
        "text": {
            "add": "/add keyword | reply message",
            "delete": "/del keyword",
            "list": "/filters"
        },
        "button": {
            "add": "/addbutton keyword | reply | button text | URL",
            "delete": "/delbutton keyword",
            "list": "/listbuttons"
        },
        "media": {
            "add": "Reply to media with /addmedia keyword",
            "delete": "/delmedia keyword",
            "list": "/listmedia"
        }
    }

    if filter_type not in commands:
        return

    if action == "list":

        if filter_type == "text":
            await send_text_filter_list(query, chat_id)

        elif filter_type == "button":
            await send_button_filter_list(query, chat_id)

        elif filter_type == "media":
            await send_media_filter_list(query, chat_id)

        return

    instruction = commands[filter_type].get(action)

    if not instruction:
        return

    await query.edit_message_text(
        f"📝 {filter_type.upper()} FILTER\n\n"
        f"Send this command in the bot chat:\n\n"
        f"`{instruction}`\n\n"
        "The selected group will be used.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🔙 Back",
                    callback_data=f"feature:{filter_type}"
                )
            ]
        ])
    )


# ==========================================
# SETTINGS CALLBACK
# ==========================================

async def setting_callback(update, context):

    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    chat_id = get_user_selection(user_id)

    if not chat_id:
        return

    if not await is_admin(context, chat_id, user_id):
        await query.edit_message_text("Admin access required.")
        return

    if query.data == "setting:stats":

        await query.edit_message_text(
            await group_stats_text(chat_id),
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🔙 Dashboard",
                        callback_data="menu:dashboard"
                    )
                ]
            ])
        )

    elif query.data == "setting:auto":

        current = get_setting(
            chat_id,
            "auto_filter",
            1
        )

        new_value = 0 if current else 1

        set_setting(
            chat_id,
            "auto_filter",
            new_value
        )

        await query.edit_message_text(
            f"⚙️ Auto Filter: {'ON' if new_value else 'OFF'}",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🔄 Toggle Again",
                        callback_data="setting:auto"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🔙 Dashboard",
                        callback_data="menu:dashboard"
                    )
                ]
            ])
        )


# ==========================================
# WELCOME CALLBACK
# ==========================================

async def welcome_callback(update, context):

    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    chat_id = get_user_selection(user_id)

    if not chat_id:
        return

    if not await is_admin(context, chat_id, user_id):
        await query.edit_message_text("Admin access required.")
        return

    action = query.data.split(":")[1]

    if action == "on":
        set_setting(chat_id, "welcome", 1)
        response = "✅ Welcome enabled."

    elif action == "off":
        set_setting(chat_id, "welcome", 0)
        response = "❌ Welcome disabled."

    elif action == "set":
        response = (
            "📝 Set Welcome Message\n\n"
            "Send in the bot chat:\n"
            "/setwelcome Your message"
        )

    elif action == "addbutton":
        response = (
            "🔘 Add Welcome Button\n\n"
            "Send:\n"
            "/addwelcomebutton Button Text | URL"
        )

    elif action == "deletebuttons":
        with db() as conn:
            conn.execute(
                "DELETE FROM welcome_buttons WHERE chat_id = ?",
                (chat_id,)
            )

        response = "🗑 Welcome buttons deleted."

    else:
        return

    await query.edit_message_text(
        response,
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🔙 Welcome Settings",
                    callback_data="feature:welcome"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔙 Dashboard",
                    callback_data="menu:dashboard"
                )
            ]
        ])
    )


# ==========================================
# ANTISPAM CALLBACK
# ==========================================

async def antispam_callback(update, context):

    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    chat_id = get_user_selection(user_id)

    if not chat_id:
        return

    if not await is_admin(context, chat_id, user_id):
        await query.edit_message_text("Admin access required.")
        return

    action = query.data.split(":")[1]

    if action == "on":
        set_setting(chat_id, "antispam", 1)
        response = "✅ Anti-Spam enabled."

    elif action == "off":
        set_setting(chat_id, "antispam", 0)
        response = "❌ Anti-Spam disabled."

    else:
        return

    await query.edit_message_text(
        response,
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🔙 Anti-Spam Settings",
                    callback_data="feature:antispam"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔙 Dashboard",
                    callback_data="menu:dashboard"
                )
            ]
        ])
    )


# ==========================================
# UPDATED START MENU
# ==========================================

async def show_main_menu(update, context):

    with db() as conn:
        row = conn.execute(
            "SELECT message FROM start_config WHERE id = 1"
        ).fetchone()

        buttons = conn.execute(
            """
            SELECT text, url
            FROM start_buttons
            ORDER BY position, id
            """
        ).fetchall()

    start_text = (
        row["message"]
        if row
        else "Welcome to Teach Guru Filter Bot!"
    )

    keyboard = []

    for button in buttons:
        keyboard.append([
            InlineKeyboardButton(
                button["text"],
                url=button["url"]
            )
        ])

    keyboard.extend([
        [
            InlineKeyboardButton(
                "👥 Select Group",
                callback_data="menu:groups"
            ),
            InlineKeyboardButton(
                "📢 Select Channel",
                callback_data="menu:channels"
            )
        ],
        [
            InlineKeyboardButton(
                "📖 Help & Guide",
                callback_data="menu:help"
            )
        ]
    ])

    await update.effective_message.reply_text(
        start_text,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


# ==========================================
# COMMAND REGISTRATION
# ==========================================

def register_handlers(application):

    # Main commands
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
        CommandHandler("panel", panel_command)
    )

    # Text filters
    application.add_handler(
        CommandHandler("add", add_text_filter)
    )

    application.add_handler(
        CommandHandler("del", delete_text_filter)
    )

    application.add_handler(
        CommandHandler("filters", list_text_filters)
    )

    # Button filters
    application.add_handler(
        CommandHandler("addbutton", add_button_filter)
    )

    application.add_handler(
        CommandHandler("delbutton", delete_button_filter)
    )

    application.add_handler(
        CommandHandler("listbuttons", list_button_filters)
    )

    # Media filters
    application.add_handler(
        CommandHandler("addmedia", add_media_filter)
    )

    application.add_handler(
        CommandHandler("delmedia", delete_media_filter)
    )

    application.add_handler(
        CommandHandler("listmedia", list_media_filters)
    )

    # Group settings
    application.add_handler(
        CommandHandler("auto", auto_command)
    )

    application.add_handler(
        CommandHandler("stats", stats_command)
    )

    application.add_handler(
        CommandHandler("welcome", welcome_command)
    )

    application.add_handler(
        CommandHandler("setwelcome", set_welcome_command)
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
        CommandHandler("antispam", antispam_command)
    )

    # Owner commands
    application.add_handler(
        CommandHandler("clone", clone_command)
    )

    application.add_handler(
        CommandHandler("broadcast", broadcast_command)
    )

    application.add_handler(
        CommandHandler("setstart", set_start_command)
    )

    application.add_handler(
        CommandHandler("addstartbutton", add_start_button)
    )

    application.add_handler(
        CommandHandler("delstartbutton", delete_start_button)
    )

    application.add_handler(
        CommandHandler("startbuttons", list_start_buttons)
    )

    # Callback handlers
    application.add_handler(
        CallbackQueryHandler(
            choose_chat_callback,
            pattern=r"^selectchat:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            filter_action_callback,
            pattern=r"^action:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            setting_callback,
            pattern=r"^setting:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            welcome_callback,
            pattern=r"^welcome:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            antispam_callback,
            pattern=r"^antispam:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            dashboard_callback,
            pattern=r"^menu:dashboard$"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            feature_callback,
            pattern=r"^feature:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            menu_callback,
            pattern=r"^menu:"
        )
    )

    # Group tracking and new-member welcome
    application.add_handler(
        ChatMemberHandler(
            my_chat_member_update,
            ChatMemberHandler.MY_CHAT_MEMBER
        )
    )

    application.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            new_member_welcome
        )
    )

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
            filters.ALL & ~filters.COMMAND,
            track_group_message
        ),
        group=3
    )


# ==========================================
# MAIN FUNCTION
# ==========================================

def main():

    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing. Set BOT_TOKEN in hosting environment."
        )

    setup_db()
    ensure_schema()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    register_handlers(application)

    logger.info("Teach Guru Filter Bot starting...")

    application.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


# ==========================================
# START BOT
# ==========================================

if __name__ == "__main__":
    main()
