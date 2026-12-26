# ==========================================
# TEACH GURU FILTER BOT
# VERSION 2 - PART 1/15
# IMPORTS & CONFIGURATION
# ==========================================

import os
import re
import sqlite3
import logging

from collections import defaultdict, deque
from time import monotonic

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    KeyboardButton,
)

from telegram.constants import ChatType
from telegram.error import TelegramError

from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)


# ==========================================
# CONFIGURATION
# ==========================================

TOKEN = os.getenv("BOT_TOKEN", "").strip()

OWNER_ID = 2117701445

TARGET_GROUP_ID = int(
    os.getenv("TARGET_GROUP_ID", "2430366161")
)

DB_NAME = os.getenv(
    "DB_NAME",
    "filters.db"
)

BOT_NAME = "Teach Guru Filter Bot"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(BOT_NAME)

spam_tracker = defaultdict(deque)


# ==========================================
# DATABASE CONNECTION
# ==========================================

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


# ==========================================
# DATABASE SETUP
# ==========================================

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
                auto_filter INTEGER DEFAULT 1,
                welcome_enabled INTEGER DEFAULT 1,
                welcome_mode TEXT DEFAULT 'always',
                last_welcome_message_id INTEGER
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                chat_type TEXT,
                title TEXT DEFAULT ''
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
            CREATE TABLE IF NOT EXISTS welcome_seen (
                chat_id INTEGER,
                user_id INTEGER,
                PRIMARY KEY (chat_id, user_id)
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
                position INTEGER DEFAULT 1
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS button_sessions (
                user_id INTEGER PRIMARY KEY,
                action TEXT,
                chat_id INTEGER
            )
        """)

        logger.info("Database setup completed.")


# ==========================================
# GET CHAT SETTINGS
# ==========================================

def get_settings(chat_id):

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        return conn.execute(
            """
            SELECT *
            FROM settings
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()
        # ==========================================

# ==========================================
# TEACH GURU FILTER BOT
# VERSION 2 - PART 2/15
# ADMIN & CHAT MANAGEMENT
# ==========================================


# ==========================================
# OWNER CHECK
# ==========================================

def is_owner(update: Update):

    user = update.effective_user

    return bool(
        user and user.id == OWNER_ID
    )


# ==========================================
# CHECK USER ADMIN
# ==========================================

async def is_admin(
    chat_id,
    user_id,
    context
):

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

async def is_bot_admin(
    chat_id,
    context
):

    try:

        bot = await context.bot.get_me()

        member = await context.bot.get_chat_member(
            chat_id=chat_id,
            user_id=bot.id
        )

        return member.status in (
            "administrator",
            "creator"
        )

    except TelegramError:

        return False


# ==========================================
# SAVE GROUP / CHANNEL
# ==========================================

def save_chat(chat):

    if not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):
        return

    with db() as conn:

        conn.execute(
            """
            INSERT OR REPLACE INTO chats
            (
                chat_id,
                chat_type,
                title
            )
            VALUES (?, ?, ?)
            """,
            (
                chat.id,
                chat.type,
                chat.title or "Unnamed Chat"
            )
        )


# ==========================================
# TRACK GROUP / CHANNEL
# ==========================================

async def track_chat(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat

    if chat:

        save_chat(chat)


# ==========================================
# REGISTER GROUP / CHANNEL
# ==========================================

async def register_chat_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat
    user = update.effective_user

    if not chat or not user:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):

        await update.effective_message.reply_text(
            "❌ এই কমান্ড Group অথবা Channel-এ ব্যবহার করো।"
        )
        return

    if not await is_admin(
        chat.id,
        user.id,
        context
    ):

        await update.effective_message.reply_text(
            "❌ শুধু Group/Channel Admin Register করতে পারবেন।"
        )
        return

    if not await is_bot_admin(
        chat.id,
        context
    ):

        await update.effective_message.reply_text(
            "❌ আগে Bot-কে Admin করো।"
        )
        return

    save_chat(chat)

    await update.effective_message.reply_text(
        "✅ Successfully Registered!\n\n"
        f"Name: {chat.title}\n"
        f"ID: `{chat.id}`\n"
        f"Type: {chat.type}",
        parse_mode="Markdown"
    )


# ==========================================
# GET USER'S MANAGED GROUPS / CHANNELS
# ==========================================

async def get_user_chats(
    user_id,
    chat_type,
    context
):

    with db() as conn:

        chats = conn.execute(
            """
            SELECT chat_id, title, chat_type
            FROM chats
            WHERE chat_type = ?
            ORDER BY title COLLATE NOCASE
            """,
            (chat_type,)
        ).fetchall()

    result = []

    for chat in chats:

        chat_id = chat["chat_id"]

        user_admin = await is_admin(
            chat_id,
            user_id,
            context
        )

        bot_admin = await is_bot_admin(
            chat_id,
            context
        )

        if user_admin and bot_admin:

            result.append(chat)

    return result


# ==========================================
# SAVE SELECTED GROUP / CHANNEL
# ==========================================

def save_selected_chat(
    user_id,
    chat_id,
    chat_type
):

    with db() as conn:

        conn.execute(
            """
            INSERT OR REPLACE INTO user_selection
            (
                user_id,
                chat_id,
                chat_type
            )
            VALUES (?, ?, ?)
            """,
            (
                user_id,
                chat_id,
                chat_type
            )
        )


# ==========================================
# GET SELECTED CHAT
# ==========================================

def get_selected_chat(user_id):

    with db() as conn:

        return conn.execute(
            """
            SELECT chat_id, chat_type
            FROM user_selection
            WHERE user_id = ?
            """,
            (user_id,)
        ).fetchone()


# ==========================================
# GET MANAGED CHAT
# ==========================================

async def get_managed_chat(
    update,
    context,
    required_type=None
):

    chat = update.effective_chat
    user = update.effective_user

    if not user:
        return None

    # Direct Group / Channel command

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):

        if required_type and chat.type != required_type:

            await update.effective_message.reply_text(
                "❌ এই অপশনটি সঠিক Chat Type-এ ব্যবহার করো।"
            )
            return None

        if not await is_admin(
            chat.id,
            user.id,
            context
        ):

            await update.effective_message.reply_text(
                "❌ তোমাকে এই Chat-এর Admin হতে হবে।"
            )
            return None

        if not await is_bot_admin(
            chat.id,
            context
        ):

            await update.effective_message.reply_text(
                "❌ Bot-কে Admin করতে হবে।"
            )
            return None

        return chat.id

    # Private chat: use selected group/channel

    if chat and chat.type == ChatType.PRIVATE:

        selected = get_selected_chat(user.id)

        if not selected:

            await update.effective_message.reply_text(
                "❌ প্রথমে /start থেকে Group অথবা Channel Select করো।"
            )
            return None

        chat_id = selected["chat_id"]
        selected_type = selected["chat_type"]

        if required_type and selected_type != required_type:

            await update.effective_message.reply_text(
                "❌ আগে সঠিক Group অথবা Channel Select করো।"
            )
            return None

        if not await is_admin(
            chat_id,
            user.id,
            context
        ):

            await update.effective_message.reply_text(
                "❌ তুমি নির্বাচিত Chat-এর Admin নও।"
            )
            return None

        if not await is_bot_admin(
            chat_id,
            context
        ):

            await update.effective_message.reply_text(
                "❌ Bot-এর Admin Permission নেই।"
            )
            return None

        return chat_id

    return None


# ==========================================
# ADD ME TO A GROUP BUTTON
# ==========================================

async def get_add_to_group_button(context):

    bot = await context.bot.get_me()

    keyboard = [
        [
            InlineKeyboardButton(
                "➕ Add me to a Group ➕",
                url=f"https://t.me/{bot.username}?startgroup=true"
            )
        ]
    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# END OF VERSION 2 - PART 2/15
# ==========================================

# ==========================================
# VERSION 2 - PART 3/15
# MAIN DASHBOARD & CHAT SELECTION
# ==========================================


# ==========================================
# MAIN DASHBOARD KEYBOARD
# ==========================================

def main_dashboard_keyboard():

    keyboard = [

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
        ]

    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# CHAT LIST KEYBOARD
# ==========================================

def chat_list_keyboard(chats, chat_type):

    keyboard = []

    for chat in chats:

        keyboard.append([
            InlineKeyboardButton(
                f"📁 {chat['title'][:35]}",
                callback_data=(
                    f"choose:{chat_type}:{chat['chat_id']}"
                )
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


# ==========================================
# GROUP / CHANNEL DASHBOARD KEYBOARD
# ==========================================

def chat_dashboard_keyboard(chat_type):

    keyboard = [

        [
            InlineKeyboardButton(
                "🔎 Text Filters",
                callback_data="feature:text"
            ),
            InlineKeyboardButton(
                "🔘 Button Filters",
                callback_data="feature:button"
            )
        ],

        [
            InlineKeyboardButton(
                "📁 Media Filters",
                callback_data="feature:media"
            ),
            InlineKeyboardButton(
                "⚙️ Settings",
                callback_data="feature:settings"
            )
        ],

        [
            InlineKeyboardButton(
                "👋 Welcome",
                callback_data="feature:welcome"
            ),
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
# SHOW MAIN DASHBOARD
# ==========================================

async def show_main_dashboard(
    update,
    context
):

    text = (
        "🤖 TEACH GURU FILTER BOT\n\n"
        "Welcome to your control panel!\n\n"
        "Select an option below:\n\n"
        "👥 Manage your Telegram Groups\n"
        "📢 Manage your Telegram Channels\n"
        "📚 Read Help & Guide"
    )

    if update.callback_query:

        query = update.callback_query

        await query.answer()

        await query.edit_message_text(
            text,
            reply_markup=main_dashboard_keyboard()
        )

    else:

        await update.effective_message.reply_text(
            text,
            reply_markup=main_dashboard_keyboard()
        )


# ==========================================
# SHOW GROUP LIST
# ==========================================

async def show_group_list(
    query,
    context
):

    await query.answer()

    user_id = query.from_user.id

    chats = await get_user_chats(
        user_id,
        ChatType.SUPERGROUP,
        context
    )

    normal_groups = await get_user_chats(
        user_id,
        ChatType.GROUP,
        context
    )

    chats = chats + normal_groups

    if not chats:

        await query.edit_message_text(
            "❌ কোনো Registered Group পাওয়া যায়নি.\n\n"
            "প্রথমে Bot-কে Group-এ Admin করো।\n"
            "তারপর Group-এ /registergroup চালাও।",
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

    await query.edit_message_text(
        "👥 SELECT YOUR GROUP\n\n"
        "যে Group পরিচালনা করতে চাও সেটি নির্বাচন করো:",
        reply_markup=chat_list_keyboard(
            chats,
            "group"
        )
    )


# ==========================================
# SHOW CHANNEL LIST
# ==========================================

async def show_channel_list(
    query,
    context
):

    await query.answer()

    user_id = query.from_user.id

    chats = await get_user_chats(
        user_id,
        ChatType.CHANNEL,
        context
    )

    if not chats:

        await query.edit_message_text(
            "❌ কোনো Registered Channel পাওয়া যায়নি।\n\n"
            "Bot-কে Channel Admin করো।\n"
            "তারপর Channel-এ /registergroup চালাও।",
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

    await query.edit_message_text(
        "📢 SELECT YOUR CHANNEL\n\n"
        "যে Channel পরিচালনা করতে চাও সেটি নির্বাচন করো:",
        reply_markup=chat_list_keyboard(
            chats,
            "channel"
        )
    )


# ==========================================
# SHOW SELECTED CHAT DASHBOARD
# ==========================================

async def show_chat_dashboard(
    query,
    context,
    chat_id,
    chat_type
):

    try:

        chat = await context.bot.get_chat(
            chat_id
        )

        save_chat(chat)

        save_selected_chat(
            query.from_user.id,
            chat_id,
            chat_type
        )

        await query.edit_message_text(
            "✅ CHAT SELECTED SUCCESSFULLY!\n\n"
            f"Name: {chat.title}\n"
            f"ID: `{chat_id}`\n"
            f"Type: {chat_type}\n\n"
            "Select a management option:",
            parse_mode="Markdown",
            reply_markup=chat_dashboard_keyboard(
                chat_type
            )
        )

    except TelegramError:

        await query.edit_message_text(
            "❌ Chat পাওয়া যায়নি অথবা Bot-এর Permission নেই।"
        )


# ==========================================
# DASHBOARD CALLBACK
# ==========================================

async def dashboard_callback(
    update,
    context
):

    query = update.callback_query

    data = query.data

    if data == "menu:home":

        await show_main_dashboard(
            update,
            context
        )

    elif data == "menu:groups":

        await show_group_list(
            query,
            context
        )

    elif data == "menu:channels":

        await show_channel_list(
            query,
            context
        )

    elif data == "menu:help":

        await query.answer()

        await query.edit_message_text(
            "📚 HELP & GUIDE\n\n"
            "👥 Select Group - Manage Groups\n"
            "📢 Select Channel - Manage Channels\n\n"
            "Commands:\n"
            "/start - Open Dashboard\n"
            "/help - Help Menu\n"
            "/guide - Full Guide\n"
            "/registergroup - Register Group/Channel\n"
            "/add - Add Text Filter\n"
            "/del - Delete Text Filter\n"
            "/filters - View Filters\n"
            "/auto on - Enable Auto Filter\n"
            "/auto off - Disable Auto Filter\n"
            "/antispam on - Enable Anti-Spam\n"
            "/antispam off - Disable Anti-Spam",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🔙 Main Menu",
                        callback_data="menu:home"
                    )
                ]
            ])
        )


# ==========================================
# SELECT GROUP / CHANNEL CALLBACK
# ==========================================

async def select_chat_callback(
    update,
    context
):

    query = update.callback_query

    try:

        _, chat_type, chat_id = query.data.split(":")

        chat_id = int(chat_id)

    except (ValueError, TypeError):

        await query.answer(
            "Invalid selection!",
            show_alert=True
        )

        return

    if chat_type == "group":

        allowed_types = (
            ChatType.GROUP,
            ChatType.SUPERGROUP
        )

    elif chat_type == "channel":

        allowed_types = (
            ChatType.CHANNEL
        ,)

    else:

        await query.answer(
            "Invalid chat type!",
            show_alert=True
        )

        return

    if not await is_admin(
        chat_id,
        query.from_user.id,
        context
    ):

        await query.answer(
            "You are not an admin!",
            show_alert=True
        )

        return

    if not await is_bot_admin(
        chat_id,
        context
    ):

        await query.answer(
            "Bot is not an admin!",
            show_alert=True
        )

        return

    try:

        chat = await context.bot.get_chat(
            chat_id
        )

        if chat.type not in allowed_types:

            await query.answer(
                "Wrong chat type!",
                show_alert=True
            )

            return

    except TelegramError:

        await query.answer(
            "Chat not accessible!",
            show_alert=True
        )

        return

    await query.answer()

    await show_chat_dashboard(
        query,
        context,
        chat_id,
        chat_type
    )


# ==========================================
# REFRESH CHAT LIST
# ==========================================

async def refresh_chat_callback(
    update,
    context
):

    query = update.callback_query

    try:

        chat_type = query.data.split(":")[1]

    except IndexError:

        await query.answer("Invalid request!")

        return

    if chat_type == "group":

        await show_group_list(
            query,
            context
        )

    elif chat_type == "channel":

        await show_channel_list(
            query,
            context
        )
        # ==========================================
# VERSION 2 - PART 4/15
# TEXT FILTER SYSTEM
# ==========================================


# ==========================================
# ADD TEXT FILTER
# ==========================================

async def add_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if len(context.args) < 2:

        await update.effective_message.reply_text(
            "❌ Usage:\n"
            "/add keyword reply message\n\n"
            "Example:\n"
            "/add hello Hello Welcome!"
        )
        return

    keyword = context.args[0].strip().lower()

    reply = " ".join(context.args[1:]).strip()

    if not keyword or not reply:
        return

    with db() as conn:

        conn.execute(
            """
            INSERT OR REPLACE INTO filters
            (chat_id, keyword, reply)
            VALUES (?, ?, ?)
            """,
            (
                chat_id,
                keyword,
                reply
            )
        )

    await update.effective_message.reply_text(
        "✅ FILTER ADDED!\n\n"
        f"Keyword: {keyword}\n"
        f"Reply: {reply}\n\n"
        f"Chat ID: `{chat_id}`",
        parse_mode="Markdown"
    )


# ==========================================
# DELETE TEXT FILTER
# ==========================================

async def delete_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n/del keyword"
        )
        return

    keyword = context.args[0].strip().lower()

    with db() as conn:

        cursor = conn.execute(
            """
            DELETE FROM filters
            WHERE chat_id = ?
            AND keyword = ?
            """,
            (
                chat_id,
                keyword
            )
        )

        deleted = cursor.rowcount

    if deleted:

        await update.effective_message.reply_text(
            f"✅ Filter '{keyword}' deleted."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Filter not found."
        )


# ==========================================
# LIST TEXT FILTERS
# ==========================================

async def list_filters(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        rows = conn.execute(
            """
            SELECT keyword, reply
            FROM filters
            WHERE chat_id = ?
            ORDER BY keyword
            """,
            (chat_id,)
        ).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "📂 No text filters found."
        )
        return

    message = "📂 TEXT FILTER LIST\n\n"

    for index, row in enumerate(rows, 1):

        message += (
            f"{index}. {row['keyword']}\n"
            f"Reply: {row['reply'][:150]}\n\n"
        )

    await update.effective_message.reply_text(
        message
    )


# ==========================================
# AUTO FILTER COMMAND
# ==========================================

async def auto_filter_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        settings = get_settings(chat_id)

        status = (
            "ON" if settings["auto_filter"] else "OFF"
        )

        await update.effective_message.reply_text(
            f"⚙️ Auto Filter: {status}\n\n"
            "Enable: /auto on\n"
            "Disable: /auto off"
        )
        return

    action = context.args[0].lower()

    if action not in ("on", "off"):

        await update.effective_message.reply_text(
            "❌ Use /auto on or /auto off"
        )
        return

    value = 1 if action == "on" else 0

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        conn.execute(
            """
            UPDATE settings
            SET auto_filter = ?
            WHERE chat_id = ?
            """,
            (
                value,
                chat_id
            )
        )

    await update.effective_message.reply_text(
        f"✅ Auto Filter {action.upper()} successfully."
    )


# ==========================================
# AUTO FILTER MESSAGE HANDLER
# ==========================================

async def auto_filter_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):
        return

    if message.from_user and message.from_user.is_bot:
        return

    # Only process text and captions
    text = message.text or message.caption

    if not text:
        return

    with db() as conn:

        settings = conn.execute(
            """
            SELECT auto_filter
            FROM settings
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchone()

        if not settings or not settings["auto_filter"]:
            return

        rows = conn.execute(
            """
            SELECT keyword, reply
            FROM filters
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchall()

    message_text = text.lower()

    for row in rows:

        keyword = row["keyword"].lower()

        if keyword in message_text:

            try:

                await message.reply_text(
                    row["reply"]
                )

            except TelegramError:

                logger.exception(
                    "Auto filter reply failed."
                )

            return


# ==========================================
# TARGET GROUP CHECK
# ==========================================

def is_target_group(chat_id):

    return chat_id == TARGET_GROUP_ID
    # ==========================================
# VERSION 2 - PART 5/15
# BUTTON FILTER SYSTEM
# ==========================================


# ==========================================
# PARSE BUTTON FILTER INPUT
# ==========================================

def parse_button_input(text):

    parts = [
        item.strip()
        for item in text.split("|")
    ]

    if len(parts) != 4:
        return None

    keyword, reply, button_text, button_url = parts

    if not all(parts):
        return None

    if not button_url.startswith(("https://", "http://")):
        return None

    return (
        keyword.lower(),
        reply,
        button_text,
        button_url
    )


# ==========================================
# ADD BUTTON FILTER
# ==========================================

async def add_button_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    data = parse_button_input(raw)

    if not data:

        await update.effective_message.reply_text(
            "❌ Wrong Format!\n\n"
            "Use:\n"
            "/addbutton keyword | reply | button text | URL\n\n"
            "Example:\n"
            "/addbutton rules | Read rules below | Open Rules | https://example.com"
        )
        return

    keyword, reply, button_text, button_url = data

    with db() as conn:

        conn.execute(
            """
            INSERT OR REPLACE INTO button_filters
            (
                chat_id,
                keyword,
                reply,
                button_text,
                button_url
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                keyword,
                reply,
                button_text,
                button_url
            )
        )

    await update.effective_message.reply_text(
        "✅ BUTTON FILTER ADDED!\n\n"
        f"Keyword: {keyword}\n"
        f"Button: {button_text}"
    )


# ==========================================
# DELETE BUTTON FILTER
# ==========================================

async def delete_button_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n/delbutton keyword"
        )
        return

    keyword = context.args[0].strip().lower()

    with db() as conn:

        cursor = conn.execute(
            """
            DELETE FROM button_filters
            WHERE chat_id = ?
            AND keyword = ?
            """,
            (
                chat_id,
                keyword
            )
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            f"✅ Button filter '{keyword}' deleted."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button filter not found."
        )


# ==========================================
# EDIT BUTTON FILTER
# ==========================================

async def edit_button_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    data = parse_button_input(raw)

    if not data:

        await update.effective_message.reply_text(
            "❌ Wrong Format!\n\n"
            "/editbutton keyword | reply | button text | URL"
        )
        return

    keyword, reply, button_text, button_url = data

    with db() as conn:

        cursor = conn.execute(
            """
            UPDATE button_filters
            SET reply = ?,
                button_text = ?,
                button_url = ?
            WHERE chat_id = ?
            AND keyword = ?
            """,
            (
                reply,
                button_text,
                button_url,
                chat_id,
                keyword
            )
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            "✅ BUTTON FILTER UPDATED!\n\n"
            f"Keyword: {keyword}\n"
            f"Button: {button_text}"
        )

    else:

        await update.effective_message.reply_text(
            "❌ Filter not found. Add it first using /addbutton."
        )


# ==========================================
# LIST BUTTON FILTERS
# ==========================================

async def list_button_filters(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        rows = conn.execute(
            """
            SELECT keyword, button_text
            FROM button_filters
            WHERE chat_id = ?
            ORDER BY keyword
            """,
            (chat_id,)
        ).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "📂 No button filters found."
        )
        return

    text = "🔘 BUTTON FILTERS\n\n"

    for index, row in enumerate(rows, 1):

        text += (
            f"{index}. {row['keyword']}\n"
            f"Button: {row['button_text']}\n\n"
        )

    await update.effective_message.reply_text(text)


# ==========================================
# BUTTON FILTER AUTO REPLY
# ==========================================

async def button_filter_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):
        return

    if message.from_user and message.from_user.is_bot:
        return

    text = message.text or message.caption

    if not text:
        return

    with db() as conn:

        settings = conn.execute(
            """
            SELECT auto_filter
            FROM settings
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchone()

        if not settings or not settings["auto_filter"]:
            return

        rows = conn.execute(
            """
            SELECT keyword, reply, button_text, button_url
            FROM button_filters
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchall()

    message_text = text.lower()

    for row in rows:

        if row["keyword"].lower() in message_text:

            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        row["button_text"],
                        url=row["button_url"]
                    )
                ]
            ])

            try:

                await message.reply_text(
                    row["reply"],
                    reply_markup=keyboard
                )

            except TelegramError:

                logger.exception(
                    "Button filter reply failed."
                )

            return
            # ==========================================
# VERSION 2 - PART 6/15
# MEDIA FILTER SYSTEM
# ==========================================


# ==========================================
# SUPPORTED MEDIA TYPES
# ==========================================

SUPPORTED_MEDIA_TYPES = [
    "photo",
    "video",
    "apk",
    "pdf",
    "document"
]


# ==========================================
# ADD MEDIA FILTER
# ==========================================

async def add_media_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    if not raw:

        await update.effective_message.reply_text(
            "❌ Wrong Format!\n\n"
            "Use:\n"
            "/addmedia type | reply message\n\n"
            "Example:\n"
            "/addmedia apk | Here is the latest APK."
        )
        return

    if "|" not in raw:

        await update.effective_message.reply_text(
            "❌ Use this format:\n"
            "/addmedia type | reply message"
        )
        return

    media_type, reply = [
        item.strip()
        for item in raw.split("|", 1)
    ]

    media_type = media_type.lower()

    if media_type not in SUPPORTED_MEDIA_TYPES:

        await update.effective_message.reply_text(
            "❌ Unsupported media type.\n\n"
            "Available types:\n"
            "photo, video, apk, pdf, document"
        )
        return

    if not reply:

        await update.effective_message.reply_text(
            "❌ Reply message cannot be empty."
        )
        return

    with db() as conn:

        conn.execute(
            """
            INSERT OR REPLACE INTO media_filters
            (chat_id, media_type, reply)
            VALUES (?, ?, ?)
            """,
            (
                chat_id,
                media_type,
                reply
            )
        )

    await update.effective_message.reply_text(
        "✅ MEDIA FILTER ADDED!\n\n"
        f"Type: {media_type}\n"
        f"Reply: {reply}"
    )


# ==========================================
# DELETE MEDIA FILTER
# ==========================================

async def delete_media_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n/delmedia media_type"
        )
        return

    media_type = context.args[0].strip().lower()

    if media_type not in SUPPORTED_MEDIA_TYPES:

        await update.effective_message.reply_text(
            "❌ Invalid media type."
        )
        return

    with db() as conn:

        cursor = conn.execute(
            """
            DELETE FROM media_filters
            WHERE chat_id = ?
            AND media_type = ?
            """,
            (
                chat_id,
                media_type
            )
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            f"✅ {media_type} media filter deleted."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Media filter not found."
        )


# ==========================================
# LIST MEDIA FILTERS
# ==========================================

async def list_media_filters(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        rows = conn.execute(
            """
            SELECT media_type, reply
            FROM media_filters
            WHERE chat_id = ?
            ORDER BY media_type
            """,
            (chat_id,)
        ).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "📂 No media filters found."
        )
        return

    text = "📂 MEDIA FILTER LIST\n\n"

    for index, row in enumerate(rows, 1):

        text += (
            f"{index}. {row['media_type']}\n"
            f"Reply: {row['reply']}\n\n"
        )

    await update.effective_message.reply_text(text)


# ==========================================
# DETECT MEDIA TYPE
# ==========================================

def detect_media_type(message):

    if message.photo:
        return "photo"

    if message.video:
        return "video"

    if message.document:

        document = message.document

        file_name = (
            document.file_name or ""
        ).lower()

        mime_type = (
            document.mime_type or ""
        ).lower()

        if (
            file_name.endswith(".apk")
            or mime_type == "application/vnd.android.package-archive"
        ):
            return "apk"

        if (
            file_name.endswith(".pdf")
            or mime_type == "application/pdf"
        ):
            return "pdf"

        return "document"

    return None


# ==========================================
# MEDIA FILTER AUTO REPLY
# ==========================================

async def media_filter_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):
        return

    if message.from_user and message.from_user.is_bot:
        return

    media_type = detect_media_type(message)

    if not media_type:
        return

    with db() as conn:

        settings = conn.execute(
            """
            SELECT auto_filter
            FROM settings
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchone()

        if not settings or not settings["auto_filter"]:
            return

        row = conn.execute(
            """
            SELECT reply
            FROM media_filters
            WHERE chat_id = ?
            AND media_type = ?
            """,
            (
                chat.id,
                media_type
            )
        ).fetchone()

    if not row:
        return

    try:

        await message.reply_text(
            row["reply"]
        )

    except TelegramError:

        logger.exception(
            "Media filter reply failed."
        )
        # ==========================================
# VERSION 2 - PART 7/15
# WELCOME SYSTEM SETTINGS
# ==========================================


# ==========================================
# SET WELCOME MESSAGE
# ==========================================

async def set_welcome(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message
    welcome_text = message.text.partition(" ")[2].strip()

    if not welcome_text:

        await message.reply_text(
            "❌ Welcome message missing!\n\n"
            "Use:\n"
            "/setwelcome Welcome {name} to our group!"
        )
        return

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        conn.execute(
            """
            UPDATE settings
            SET welcome = ?
            WHERE chat_id = ?
            """,
            (
                welcome_text,
                chat_id
            )
        )

    await message.reply_text(
        "✅ Welcome message updated successfully!"
    )


# ==========================================
# DELETE WELCOME MESSAGE
# ==========================================

async def delete_welcome(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        conn.execute(
            """
            UPDATE settings
            SET welcome = ''
            WHERE chat_id = ?
            """,
            (chat_id,)
        )

    await update.effective_message.reply_text(
        "✅ Welcome message deleted."
    )


# ==========================================
# WELCOME ON / OFF
# ==========================================

async def welcome_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        with db() as conn:

            settings = conn.execute(
                """
                SELECT welcome, welcome_enabled, welcome_mode
                FROM settings
                WHERE chat_id = ?
                """,
                (chat_id,)
            ).fetchone()

        if not settings:
            return

        status = (
            "ON" if settings["welcome_enabled"] else "OFF"
        )

        await update.effective_message.reply_text(
            "👋 WELCOME SETTINGS\n\n"
            f"Status: {status}\n"
            f"Mode: {settings['welcome_mode']}\n"
            f"Message: {settings['welcome'] or 'Not set'}"
        )
        return

    option = context.args[0].lower()

    if option not in ("on", "off"):

        await update.effective_message.reply_text(
            "Use:\n/welcome on\n/welcome off"
        )
        return

    enabled = 1 if option == "on" else 0

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        conn.execute(
            """
            UPDATE settings
            SET welcome_enabled = ?
            WHERE chat_id = ?
            """,
            (
                enabled,
                chat_id
            )
        )

    await update.effective_message.reply_text(
        f"✅ Welcome system turned {option.upper()}."
    )


# ==========================================
# WELCOME MODE
# ==========================================

async def welcome_mode_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "Use:\n"
            "/welcomemode always\n"
            "/welcomemode once"
        )
        return

    mode = context.args[0].lower()

    if mode not in ("always", "once"):

        await update.effective_message.reply_text(
            "❌ Invalid mode.\n"
            "Choose: always or once."
        )
        return

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        conn.execute(
            """
            UPDATE settings
            SET welcome_mode = ?
            WHERE chat_id = ?
            """,
            (
                mode,
                chat_id
            )
        )

    await update.effective_message.reply_text(
        f"✅ Welcome mode set to: {mode}"
    )


# ==========================================
# SHOW CURRENT WELCOME MESSAGE
# ==========================================

async def show_welcome_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        row = conn.execute(
            """
            SELECT welcome
            FROM settings
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()

    welcome_text = (
        row["welcome"] if row else ""
    )

    await update.effective_message.reply_text(
        "👋 CURRENT WELCOME MESSAGE\n\n"
        + (welcome_text or "No welcome message configured.")
    )
    # ==========================================
# VERSION 2 - PART 8/15
# AUTO WELCOME SYSTEM
# ==========================================


# ==========================================
# FORMAT WELCOME MESSAGE
# ==========================================

def format_welcome_message(
    welcome_text,
    user,
    chat
):

    first_name = user.first_name or "Friend"

    username = (
        f"@{user.username}"
        if user.username
        else "Not set"
    )

    return (
        welcome_text
        .replace("{name}", first_name)
        .replace("{username}", username)
        .replace("{group}", chat.title or "Group")
        .replace("{id}", str(user.id))
    )


# ==========================================
# NEW MEMBER WELCOME HANDLER
# ==========================================

async def new_member_welcome(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    new_members = message.new_chat_members

    if not new_members:
        return

    with db() as conn:

        settings = conn.execute(
            """
            SELECT welcome,
                   welcome_enabled,
                   welcome_mode,
                   last_welcome_message_id
            FROM settings
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchone()

    if not settings:
        return

    if not settings["welcome_enabled"]:
        return

    welcome_text = settings["welcome"]

    if not welcome_text:
        return

    for user in new_members:

        if user.is_bot:
            continue

        # Check once mode
        if settings["welcome_mode"] == "once":

            with db() as conn:

                already_seen = conn.execute(
                    """
                    SELECT 1
                    FROM welcome_seen
                    WHERE chat_id = ?
                    AND user_id = ?
                    """,
                    (
                        chat.id,
                        user.id
                    )
                ).fetchone()

                if already_seen:
                    continue

                conn.execute(
                    """
                    INSERT OR IGNORE INTO welcome_seen
                    (chat_id, user_id)
                    VALUES (?, ?)
                    """,
                    (
                        chat.id,
                        user.id
                    )
                )

        # Format welcome message
        final_text = format_welcome_message(
            welcome_text,
            user,
            chat
        )

        try:

            # Delete previous welcome message
            old_message_id = settings["last_welcome_message_id"]

            if old_message_id:

                try:
                    await context.bot.delete_message(
                        chat_id=chat.id,
                        message_id=old_message_id
                    )

                except TelegramError:
                    pass

            # Send new welcome
            sent_message = await context.bot.send_message(
                chat_id=chat.id,
                text=final_text
            )

            # Save latest welcome message ID
            with db() as conn:

                conn.execute(
                    """
                    UPDATE settings
                    SET last_welcome_message_id = ?
                    WHERE chat_id = ?
                    """,
                    (
                        sent_message.message_id,
                        chat.id
                    )
                )

        except TelegramError:

            logger.exception(
                "Welcome message could not be sent."
            )


# ==========================================
# RESET WELCOME ONCE DATA
# ==========================================

async def reset_welcome_seen(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        conn.execute(
            """
            DELETE FROM welcome_seen
            WHERE chat_id = ?
            """,
            (chat_id,)
        )

    await update.effective_message.reply_text(
        "✅ Welcome once-history has been reset."
    )


# ==========================================
# DELETE LAST WELCOME MESSAGE
# ==========================================

async def delete_last_welcome(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        row = conn.execute(
            """
            SELECT last_welcome_message_id
            FROM settings
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()

    if not row or not row["last_welcome_message_id"]:

        await update.effective_message.reply_text(
            "❌ No previous welcome message found."
        )
        return

    try:

        await context.bot.delete_message(
            chat_id=chat_id,
            message_id=row["last_welcome_message_id"]
        )

        with db() as conn:

            conn.execute(
                """
                UPDATE settings
                SET last_welcome_message_id = NULL
                WHERE chat_id = ?
                """,
                (chat_id,)
            )

        await update.effective_message.reply_text(
            "✅ Previous welcome message deleted."
        )

    except TelegramError:

        await update.effective_message.reply_text(
            "❌ Could not delete welcome message. "
            "Check bot admin permissions."
        )
        # ==========================================
# VERSION 2 - PART 9/15
# ANTI-SPAM SYSTEM
# ==========================================


# ==========================================
# ANTI-SPAM CONFIGURATION
# ==========================================

SPAM_MESSAGE_LIMIT = 6
SPAM_TIME_WINDOW = 5

SPAM_MUTE_SECONDS = 60


# ==========================================
# ANTI-SPAM ON / OFF
# ==========================================

async def antispam_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_chat(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        with db() as conn:

            row = conn.execute(
                """
                SELECT antispam
                FROM settings
                WHERE chat_id = ?
                """,
                (chat_id,)
            ).fetchone()

        status = (
            "ON" if row and row["antispam"] else "OFF"
        )

        await update.effective_message.reply_text(
            f"🛡️ Anti-Spam Status: {status}\n\n"
            "Commands:\n"
            "/antispam on\n"
            "/antispam off"
        )
        return

    option = context.args[0].lower()

    if option not in ("on", "off"):

        await update.effective_message.reply_text(
            "❌ Use /antispam on or /antispam off"
        )
        return

    enabled = 1 if option == "on" else 0

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        conn.execute(
            """
            UPDATE settings
            SET antispam = ?
            WHERE chat_id = ?
            """,
            (
                enabled,
                chat_id
            )
        )

    await update.effective_message.reply_text(
        f"✅ Anti-Spam turned {option.upper()}."
    )


# ==========================================
# ANTI-SPAM MESSAGE HANDLER
# ==========================================

async def antispam_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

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

    # Ignore commands
    if message.text and message.text.startswith("/"):
        return

    # Do not punish administrators
    try:

        member = await context.bot.get_chat_member(
            chat.id,
            user.id
        )

        if member.status in ("administrator", "creator"):
            return

    except TelegramError:

        logger.warning(
            "Could not check member status for anti-spam."
        )
        return

    # Check Anti-Spam setting
    with db() as conn:

        row = conn.execute(
            """
            SELECT antispam
            FROM settings
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchone()

    if not row or not row["antispam"]:
        return

    # Track user messages
    now = monotonic()

    tracker_key = (
        chat.id,
        user.id
    )

    timestamps = spam_tracker[tracker_key]

    # Remove old timestamps
    while timestamps and (
        now - timestamps[0] > SPAM_TIME_WINDOW
    ):

        timestamps.popleft()

    timestamps.append(now)

    # Check spam limit
    if len(timestamps) <= SPAM_MESSAGE_LIMIT:
        return

    # Clear tracker after spam detection
    timestamps.clear()

    # Delete spam message
    try:

        await message.delete()

    except TelegramError:

        logger.warning(
            "Could not delete spam message."
        )

    # Try temporary restriction
    try:

        from telegram import ChatPermissions

        await context.bot.restrict_chat_member(
            chat_id=chat.id,
            user_id=user.id,
            permissions=ChatPermissions(
                can_send_messages=False
            ),
            until_date=int(
                __import__("time").time()
                + SPAM_MUTE_SECONDS
            )
        )

        await context.bot.send_message(
            chat_id=chat.id,
            text=(
                "🛡️ Anti-Spam Protection\n\n"
                f"User: {user.first_name}\n"
                "Reason: Too many messages.\n"
                "Action: Temporarily restricted."
            )
        )

    except TelegramError:

        logger.exception(
            "Could not restrict spam user."
        )

        try:

            await context.bot.send_message(
                chat_id=chat.id,
                text=(
                    "⚠️ Spam detected!\n"
                    f"User: {user.first_name}\n"
                    "Spam message deleted."
                )
            )

        except TelegramError:
            pass
            # ==========================================
# VERSION 2 - PART 10/15
# ADVANCED AUTO FILTER INTEGRATION
# ==========================================


# ==========================================
# TARGET GROUP AUTO FILTER SETUP
# ==========================================

async def setup_target_group_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (TARGET_GROUP_ID,)
        )

        conn.execute(
            """
            UPDATE settings
            SET auto_filter = 1
            WHERE chat_id = ?
            """,
            (TARGET_GROUP_ID,)
        )

    await update.effective_message.reply_text(
        "✅ Target group Auto Filter enabled.\n\n"
        f"Group ID: {TARGET_GROUP_ID}"
    )


# ==========================================
# TARGET GROUP FILTER STATUS
# ==========================================

async def target_group_filter_status(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    with db() as conn:

        settings = conn.execute(
            """
            SELECT auto_filter
            FROM settings
            WHERE chat_id = ?
            """,
            (TARGET_GROUP_ID,)
        ).fetchone()

        text_count = conn.execute(
            """
            SELECT COUNT(*)
            FROM filters
            WHERE chat_id = ?
            """,
            (TARGET_GROUP_ID,)
        ).fetchone()[0]

        button_count = conn.execute(
            """
            SELECT COUNT(*)
            FROM button_filters
            WHERE chat_id = ?
            """,
            (TARGET_GROUP_ID,)
        ).fetchone()[0]

        media_count = conn.execute(
            """
            SELECT COUNT(*)
            FROM media_filters
            WHERE chat_id = ?
            """,
            (TARGET_GROUP_ID,)
        ).fetchone()[0]

    enabled = (
        settings["auto_filter"]
        if settings else 0
    )

    await update.effective_message.reply_text(
        "📊 TARGET GROUP FILTER STATUS\n\n"
        f"Group ID: {TARGET_GROUP_ID}\n"
        f"Auto Filter: {'ON' if enabled else 'OFF'}\n\n"
        f"Text Filters: {text_count}\n"
        f"Button Filters: {button_count}\n"
        f"Media Filters: {media_count}"
    )


# ==========================================
# ADVANCED AUTO FILTER MESSAGE HANDLER
# ==========================================

async def advanced_auto_filter_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
        ChatType.CHANNEL
    ):
        return

    if message.from_user and message.from_user.is_bot:
        return

    # Check Auto Filter setting
    with db() as conn:

        settings = conn.execute(
            """
            SELECT auto_filter
            FROM settings
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchone()

        if not settings or not settings["auto_filter"]:
            return

        text_rows = conn.execute(
            """
            SELECT keyword, reply
            FROM filters
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchall()

        button_rows = conn.execute(
            """
            SELECT keyword, reply, button_text, button_url
            FROM button_filters
            WHERE chat_id = ?
            """,
            (chat.id,)
        ).fetchall()

        media_type = detect_media_type(message)

        media_row = None

        if media_type:

            media_row = conn.execute(
                """
                SELECT reply
                FROM media_filters
                WHERE chat_id = ?
                AND media_type = ?
                """,
                (
                    chat.id,
                    media_type
                )
            ).fetchone()

    # Media filter
    if media_row:

        try:
            await message.reply_text(
                media_row["reply"]
            )
        except TelegramError:
            logger.exception("Media auto filter failed.")

        return

    # Text and caption
    message_text = (
        message.text or message.caption or ""
    ).lower()

    if not message_text:
        return

    # Button filter first
    for row in button_rows:

        if row["keyword"].lower() in message_text:

            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        row["button_text"],
                        url=row["button_url"]
                    )
                ]
            ])

            try:
                await message.reply_text(
                    row["reply"],
                    reply_markup=keyboard
                )
            except TelegramError:
                logger.exception("Button auto filter failed.")

            return

    # Normal text filter
    for row in text_rows:

        if row["keyword"].lower() in message_text:

            try:
                await message.reply_text(
                    row["reply"]
                )
            except TelegramError:
                logger.exception("Text auto filter failed.")

            return


# ==========================================
# TARGET GROUP ID CHECK
# ==========================================

def is_target_group(chat_id):

    return chat_id == TARGET_GROUP_ID
    # ==========================================
# VERSION 2 - PART 11/15
# CUSTOM START MESSAGE & BUTTONS
# ==========================================


# ==========================================
# GET START MESSAGE
# ==========================================

def get_start_message():

    with db() as conn:

        row = conn.execute(
            """
            SELECT value
            FROM bot_config
            WHERE key = 'start_message'
            """
        ).fetchone()

    if row and row["value"]:
        return row["value"]

    return (
        "👋 Hello {name}!\n\n"
        "Welcome to Teach Guru Filter Bot.\n\n"
        "Use the buttons below to manage your groups and channels."
    )


# ==========================================
# SET START MESSAGE
# ==========================================

async def set_start_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    message = update.effective_message
    start_text = message.text.partition(" ")[2].strip()

    if not start_text:

        await message.reply_text(
            "❌ Start message missing!\n\n"
            "Example:\n"
            "/setstart Hello {name}! Welcome to my bot."
        )
        return

    with db() as conn:

        conn.execute(
            """
            INSERT OR REPLACE INTO bot_config
            (key, value)
            VALUES ('start_message', ?)
            """,
            (start_text,)
        )

    await message.reply_text(
        "✅ Start message updated successfully."
    )


# ==========================================
# RESET START MESSAGE
# ==========================================

async def reset_start_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    with db() as conn:

        conn.execute(
            """
            DELETE FROM bot_config
            WHERE key = 'start_message'
            """
        )

    await update.effective_message.reply_text(
        "✅ Default Start Message restored."
    )


# ==========================================
# ADD START BUTTON
# ==========================================

async def add_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    raw = update.effective_message.text.partition(" ")[2].strip()

    if "|" not in raw:

        await update.effective_message.reply_text(
            "❌ Wrong Format!\n\n"
            "Use:\n"
            "/addstartbutton Button Name | https://example.com"
        )
        return

    button_text, button_url = [
        item.strip()
        for item in raw.split("|", 1)
    ]

    if not button_text or not button_url:

        await update.effective_message.reply_text(
            "❌ Button name and URL are required."
        )
        return

    if not button_url.startswith(("https://", "http://")):

        await update.effective_message.reply_text(
            "❌ Invalid URL. Use HTTP or HTTPS."
        )
        return

    with db() as conn:

        position = conn.execute(
            """
            SELECT COALESCE(MAX(position), 0) + 1
            FROM start_buttons
            """
        ).fetchone()[0]

        conn.execute(
            """
            INSERT INTO start_buttons
            (button_text, button_url, position)
            VALUES (?, ?, ?)
            """,
            (
                button_text,
                button_url,
                position
            )
        )

    await update.effective_message.reply_text(
        "✅ Start button added!\n\n"
        f"Name: {button_text}\n"
        f"Position: {position}"
    )


# ==========================================
# DELETE START BUTTON
# ==========================================

async def delete_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    if not context.args:

        await update.effective_message.reply_text(
            "Use:\n/delstartbutton button_id"
        )
        return

    try:
        button_id = int(context.args[0])
    except ValueError:

        await update.effective_message.reply_text(
            "❌ Button ID must be a number."
        )
        return

    with db() as conn:

        cursor = conn.execute(
            """
            DELETE FROM start_buttons
            WHERE id = ?
            """,
            (button_id,)
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            "✅ Start button deleted."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button ID not found."
        )


# ==========================================
# LIST START BUTTONS
# ==========================================

async def list_start_buttons(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    with db() as conn:

        rows = conn.execute(
            """
            SELECT id, button_text, button_url, position
            FROM start_buttons
            ORDER BY position ASC, id ASC
            """
        ).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "📂 No Start Buttons found."
        )
        return

    text = "🔘 START BUTTON LIST\n\n"

    for row in rows:

        text += (
            f"ID: {row['id']}\n"
            f"Name: {row['button_text']}\n"
            f"Position: {row['position']}\n"
            f"URL: {row['button_url']}\n\n"
        )

    await update.effective_message.reply_text(text)


# ==========================================
# MOVE START BUTTON
# ==========================================

async def move_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    if len(context.args) != 2:

        await update.effective_message.reply_text(
            "Use:\n/movestartbutton button_id position"
        )
        return

    try:

        button_id = int(context.args[0])
        position = int(context.args[1])

    except ValueError:

        await update.effective_message.reply_text(
            "❌ Both values must be numbers."
        )
        return

    if position < 1:

        await update.effective_message.reply_text(
            "❌ Position must be 1 or greater."
        )
        return

    with db() as conn:

        cursor = conn.execute(
            """
            UPDATE start_buttons
            SET position = ?
            WHERE id = ?
            """,
            (
                position,
                button_id
            )
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            "✅ Start button position updated."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button ID not found."
        )


# ==========================================
# BUILD START BUTTON KEYBOARD
# ==========================================

def build_start_keyboard():

    with db() as conn:

        rows = conn.execute(
            """
            SELECT button_text, button_url
            FROM start_buttons
            ORDER BY position ASC, id ASC
            """
        ).fetchall()

    buttons = []

    for row in rows:

        buttons.append([
            InlineKeyboardButton(
                row["button_text"],
                url=row["button_url"]
            )
        ])

    return InlineKeyboardMarkup(buttons) if buttons else None


# ==========================================
# START COMMAND
# ==========================================

async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    user = update.effective_user
    message = update.effective_message

    if not user or not message:
        return

    start_text = get_start_message()

    final_text = (
        start_text
        .replace("{name}", user.first_name or "Friend")
        .replace("{username}", f"@{user.username}" if user.username else "Not set")
        .replace("{id}", str(user.id))
    )

    keyboard = main_dashboard_keyboard()

    custom_keyboard = build_start_keyboard()

    if custom_keyboard:

        keyboard_rows = list(keyboard.inline_keyboard)
        keyboard_rows.extend(custom_keyboard.inline_keyboard)

        keyboard = InlineKeyboardMarkup(keyboard_rows)

    await message.reply_text(
        final_text,
        reply_markup=keyboard
    )
    # ==========================================
# VERSION 2 - PART 12/15
# SETTINGS & DASHBOARD CALLBACKS
# ==========================================


# ==========================================
# CHAT SETTINGS KEYBOARD
# ==========================================

def settings_keyboard(chat_id):

    return InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "Auto Filter ON",
                callback_data=f"setting:auto:on:{chat_id}"
            ),
            InlineKeyboardButton(
                "Auto Filter OFF",
                callback_data=f"setting:auto:off:{chat_id}"
            )
        ],

        [
            InlineKeyboardButton(
                "Anti-Spam ON",
                callback_data=f"setting:spam:on:{chat_id}"
            ),
            InlineKeyboardButton(
                "Anti-Spam OFF",
                callback_data=f"setting:spam:off:{chat_id}"
            )
        ],

        [
            InlineKeyboardButton(
                "Welcome ON",
                callback_data=f"setting:welcome:on:{chat_id}"
            ),
            InlineKeyboardButton(
                "Welcome OFF",
                callback_data=f"setting:welcome:off:{chat_id}"
            )
        ],

        [
            InlineKeyboardButton(
                "Refresh Settings",
                callback_data=f"setting:refresh:{chat_id}"
            )
        ],

        [
            InlineKeyboardButton(
                "⬅ Main Menu",
                callback_data="menu:home"
            )
        ]

    ])


# ==========================================
# SHOW CHAT SETTINGS
# ==========================================

async def show_chat_settings(
    query,
    chat_id
):

    with db() as conn:

        row = conn.execute(
            """
            SELECT auto_filter, antispam, welcome_enabled
            FROM settings
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()

    if not row:

        with db() as conn:

            conn.execute(
                """
                INSERT OR IGNORE INTO settings (chat_id)
                VALUES (?)
                """,
                (chat_id,)
            )

        with db() as conn:

            row = conn.execute(
                """
                SELECT auto_filter, antispam, welcome_enabled
                FROM settings
                WHERE chat_id = ?
                """,
                (chat_id,)
            ).fetchone()

    text = (
        "⚙️ CHAT SETTINGS\n\n"
        f"Auto Filter: {'ON' if row['auto_filter'] else 'OFF'}\n"
        f"Anti-Spam: {'ON' if row['antispam'] else 'OFF'}\n"
        f"Welcome: {'ON' if row['welcome_enabled'] else 'OFF'}"
    )

    await query.edit_message_text(
        text,
        reply_markup=settings_keyboard(chat_id)
    )


# ==========================================
# SETTINGS CALLBACK
# ==========================================

async def settings_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    query = update.callback_query

    await query.answer()

    parts = query.data.split(":")

    if len(parts) < 3:
        return

    action = parts[1]

    if action == "refresh":

        chat_id = int(parts[2])

    else:

        if len(parts) != 4:
            return

        option = parts[2]
        status = parts[3]
        chat_id = int(status)

        if option not in ("on", "off"):
            return

    user_id = query.from_user.id

    selected = get_selected_chat(user_id)

    if not selected or selected["chat_id"] != chat_id:

        await query.answer(
            "❌ Select this chat first.",
            show_alert=True
        )
        return

    if not await is_admin(chat_id, user_id, context):
        await query.edit_message_text(
            "❌ You are not an administrator of this chat."
        )
        return

    if not await is_bot_admin(chat_id, context):
        await query.edit_message_text(
            "❌ Bot must be an administrator first."
        )
        return

    if action == "auto":

        column = "auto_filter"

    elif action == "spam":

        column = "antispam"

    elif action == "welcome":

        column = "welcome_enabled"

    elif action == "refresh":

        await show_chat_settings(
            query,
            chat_id
        )
        return

    else:
        return

    value = 1 if option == "on" else 0

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        conn.execute(
            f"""
            UPDATE settings
            SET {column} = ?
            WHERE chat_id = ?
            """,
            (
                value,
                chat_id
            )
        )

    await show_chat_settings(
        query,
        chat_id
    )


# ==========================================
# FEATURE CALLBACK
# ==========================================

async def feature_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    query = update.callback_query

    await query.answer()

    parts = query.data.split(":")

    if len(parts) != 2:
        return

    feature = parts[1]

    user_id = query.from_user.id

    selected = get_selected_chat(user_id)

    if not selected:

        await query.edit_message_text(
            "❌ Please select a Group or Channel first."
        )
        return

    chat_id = selected["chat_id"]
    chat_type = selected["chat_type"]

    if not await is_admin(chat_id, user_id, context):

        await query.edit_message_text(
            "❌ You are not an administrator of this chat."
        )
        return

    if not await is_bot_admin(chat_id, context):

        await query.edit_message_text(
            "❌ Bot must be an administrator first."
        )
        return

    if feature == "text":

        title = "📝 TEXT FILTERS"

        description = (
            "Add Text Filter:\n"
            "/add keyword reply\n\n"
            "Delete Text Filter:\n"
            "/del keyword\n\n"
            "List Text Filters:\n"
            "/filters"
        )

    elif feature == "button":

        title = "🔘 BUTTON FILTERS"

        description = (
            "Add Button Filter:\n"
            "/addbutton keyword | reply | button text | URL\n\n"
            "Edit Button Filter:\n"
            "/editbutton keyword | reply | button text | URL\n\n"
            "Delete Button Filter:\n"
            "/delbutton keyword\n\n"
            "List Button Filters:\n"
            "/listbutton"
        )

    elif feature == "media":

        title = "📁 MEDIA FILTERS"

        description = (
            "Add Media Filter:\n"
            "/addmedia type | reply\n\n"
            "Delete Media Filter:\n"
            "/delmedia type\n\n"
            "List Media Filters:\n"
            "/medialist\n\n"
            "Types: photo, video, apk, pdf, document"
        )

    elif feature == "settings":

        await show_chat_settings(
            query,
            chat_id
        )
        return

    elif feature == "welcome":

        title = "👋 WELCOME SETTINGS"

        description = (
            "Set Welcome:\n"
            "/setwelcome Welcome {name}!\n\n"
            "Welcome ON:\n"
            "/welcome on\n\n"
            "Welcome OFF:\n"
            "/welcome off\n\n"
            "Welcome Mode:\n"
            "/welcomemode always\n"
            "/welcomemode once\n\n"
            "Delete Welcome:\n"
            "/delwelcome"
        )

    elif feature == "antispam":

        title = "🛡️ ANTI-SPAM SETTINGS"

        description = (
            "Enable:\n"
            "/antispam on\n\n"
            "Disable:\n"
            "/antispam off\n\n"
            "Check Status:\n"
            "/antispam"
        )

    else:
        return

    await query.edit_message_text(
        f"{title}\n\n"
        f"Selected Chat ID: {chat_id}\n"
        f"Chat Type: {chat_type}\n\n"
        f"{description}",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "⚙️ Settings",
                    callback_data="feature:settings"
                )
            ],
            [
                InlineKeyboardButton(
                    "⬅ Main Menu",
                    callback_data="menu:home"
                )
            ]
        ])
    )
    # ==========================================
# VERSION 2 - PART 13/15
# GROUP / CHANNEL CLONE SYSTEM
# ==========================================


# ==========================================
# CHECK SOURCE CHAT ACCESS
# ==========================================

async def check_clone_access(
    chat_id,
    user_id,
    context
):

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


# ==========================================
# CLONE FILTERS
# ==========================================

async def clone_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.effective_message
    user = update.effective_user

    if not message or not user:
        return

    # Source chat ID required
    if not context.args:

        await message.reply_text(
            "❌ Source Chat ID missing!\n\n"
            "Usage:\n"
            "/clone SOURCE_CHAT_ID\n\n"
            "Example:\n"
            "/clone -1001234567890"
        )
        return

    try:

        source_chat_id = int(context.args[0])

    except ValueError:

        await message.reply_text(
            "❌ Invalid Source Chat ID."
        )
        return

    # Destination chat
    destination_chat_id = await get_managed_chat(
        update,
        context
    )

    if not destination_chat_id:
        return

    if source_chat_id == destination_chat_id:

        await message.reply_text(
            "❌ Source and destination cannot be the same."
        )
        return

    # Check source registered
    with db() as conn:

        source = conn.execute(
            """
            SELECT chat_id, chat_type, title
            FROM chats
            WHERE chat_id = ?
            """,
            (source_chat_id,)
        ).fetchone()

    if not source:

        await message.reply_text(
            "❌ Source chat is not registered with this bot.\n\n"
            "Add the bot to the source chat and register it first."
        )
        return

    # Check user is admin in source
    source_access = await check_clone_access(
        source_chat_id,
        user.id,
        context
    )

    if not source_access:

        await message.reply_text(
            "❌ You must be an administrator in the source chat."
        )
        return

    # Check user is admin in destination
    destination_access = await check_clone_access(
        destination_chat_id,
        user.id,
        context
    )

    if not destination_access:

        await message.reply_text(
            "❌ You must be an administrator in the destination chat."
        )
        return

    # Check bot admin in both chats
    source_bot_admin = await is_bot_admin(
        source_chat_id,
        context
    )

    destination_bot_admin = await is_bot_admin(
        destination_chat_id,
        context
    )

    if not source_bot_admin or not destination_bot_admin:

        await message.reply_text(
            "❌ Bot must be administrator in both chats."
        )
        return

    try:

        with db() as conn:

            # Copy text filters
            conn.execute(
                """
                DELETE FROM filters
                WHERE chat_id = ?
                """,
                (destination_chat_id,)
            )

            conn.execute(
                """
                INSERT INTO filters
                (chat_id, keyword, reply)
                SELECT ?, keyword, reply
                FROM filters
                WHERE chat_id = ?
                """,
                (
                    destination_chat_id,
                    source_chat_id
                )
            )

            # Copy button filters
            conn.execute(
                """
                DELETE FROM button_filters
                WHERE chat_id = ?
                """,
                (destination_chat_id,)
            )

            conn.execute(
                """
                INSERT INTO button_filters
                (
                    chat_id,
                    keyword,
                    reply,
                    button_text,
                    button_url
                )
                SELECT
                    ?,
                    keyword,
                    reply,
                    button_text,
                    button_url
                FROM button_filters
                WHERE chat_id = ?
                """,
                (
                    destination_chat_id,
                    source_chat_id
                )
            )

            # Copy media filters
            conn.execute(
                """
                DELETE FROM media_filters
                WHERE chat_id = ?
                """,
                (destination_chat_id,)
            )

            conn.execute(
                """
                INSERT INTO media_filters
                (chat_id, media_type, reply)
                SELECT ?, media_type, reply
                FROM media_filters
                WHERE chat_id = ?
                """,
                (
                    destination_chat_id,
                    source_chat_id
                )
            )

            # Copy selected settings
            conn.execute(
                """
                INSERT OR IGNORE INTO settings (chat_id)
                VALUES (?)
                """,
                (destination_chat_id,)
            )

            source_settings = conn.execute(
                """
                SELECT welcome,
                       antispam,
                       auto_filter,
                       welcome_enabled,
                       welcome_mode
                FROM settings
                WHERE chat_id = ?
                """,
                (source_chat_id,)
            ).fetchone()

            if source_settings:

                conn.execute(
                    """
                    UPDATE settings
                    SET welcome = ?,
                        antispam = ?,
                        auto_filter = ?,
                        welcome_enabled = ?,
                        welcome_mode = ?,
                        last_welcome_message_id = NULL
                    WHERE chat_id = ?
                    """,
                    (
                        source_settings["welcome"],
                        source_settings["antispam"],
                        source_settings["auto_filter"],
                        source_settings["welcome_enabled"],
                        source_settings["welcome_mode"],
                        destination_chat_id
                    )
                )

            # Reset destination once-welcome history
            conn.execute(
                """
                DELETE FROM welcome_seen
                WHERE chat_id = ?
                """,
                (destination_chat_id,)
            )

        await message.reply_text(
            "✅ CLONE COMPLETED!\n\n"
            f"Source Chat: {source_chat_id}\n"
            f"Destination Chat: {destination_chat_id}\n\n"
            "Copied:\n"
            "✅ Text Filters\n"
            "✅ Button Filters\n"
            "✅ Media Filters\n"
            "✅ Welcome Settings\n"
            "✅ Anti-Spam Settings\n"
            "✅ Auto Filter Settings"
        )

    except Exception:

        logger.exception(
            "Clone operation failed."
        )

        await message.reply_text(
            "❌ Clone failed. Check the bot logs and database."
        )
        # ==========================================
# VERSION 2 - PART 14/15
# HELP, GUIDE, STATS & BROADCAST
# ==========================================


# ==========================================
# HELP COMMAND
# ==========================================

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    text = (
        "📚 TEACH GURU FILTER BOT\n"
        "COMMAND HELP\n\n"

        "📝 TEXT FILTERS\n"
        "/add keyword reply\n"
        "/del keyword\n"
        "/filters\n"
        "/auto on\n"
        "/auto off\n\n"

        "🔘 BUTTON FILTERS\n"
        "/addbutton keyword | reply | button | URL\n"
        "/editbutton keyword | reply | button | URL\n"
        "/delbutton keyword\n"
        "/listbutton\n\n"

        "📁 MEDIA FILTERS\n"
        "/addmedia type | reply\n"
        "/delmedia type\n"
        "/medialist\n\n"

        "👋 WELCOME\n"
        "/setwelcome message\n"
        "/welcome on\n"
        "/welcome off\n"
        "/welcomemode always\n"
        "/welcomemode once\n"
        "/delwelcome\n"
        "/resetwelcome\n"
        "/dellastwelcome\n\n"

        "🛡️ ANTI-SPAM\n"
        "/antispam on\n"
        "/antispam off\n\n"

        "⚙️ DASHBOARD\n"
        "/start\n"
        "/panel\n"
        "/register\n"
        "/guide\n\n"

        "👑 OWNER COMMANDS\n"
        "/stats\n"
        "/broadcast message\n"
        "/setstart message\n"
        "/resetstart\n"
        "/addstartbutton name | URL\n"
        "/delstartbutton ID\n"
        "/startbuttons\n"
        "/movestartbutton ID position\n"
        "/targetfilter\n"
        "/targetstatus\n"
        "/clone SOURCE_CHAT_ID"
    )

    await update.effective_message.reply_text(text)


# ==========================================
# GUIDE COMMAND
# ==========================================

async def guide_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    text = (
        "📖 TEACH GURU FILTER BOT GUIDE\n\n"

        "STEP 1:\n"
        "Add the bot to your Telegram Group or Channel.\n\n"

        "STEP 2:\n"
        "Make the bot an Administrator.\n\n"

        "STEP 3:\n"
        "Open the bot and press /start.\n\n"

        "STEP 4:\n"
        "Select Group or Select Channel.\n\n"

        "STEP 5:\n"
        "Select your registered chat.\n\n"

        "STEP 6:\n"
        "Open Text Filters, Button Filters or Media Filters.\n\n"

        "STEP 7:\n"
        "Add your filters using the commands shown in the dashboard.\n\n"

        "IMPORTANT:\n"
        "Auto Filter must be ON.\n"
        "Bot must have the required admin permissions."
    )

    await update.effective_message.reply_text(text)


# ==========================================
# PANEL COMMAND
# ==========================================

async def panel_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    await show_main_dashboard(
        update,
        context
    )


# ==========================================
# BOT STATISTICS
# ==========================================

async def stats_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    with db() as conn:

        groups = conn.execute(
            """
            SELECT COUNT(*)
            FROM chats
            WHERE chat_type IN ('group', 'supergroup')
            """
        ).fetchone()[0]

        channels = conn.execute(
            """
            SELECT COUNT(*)
            FROM chats
            WHERE chat_type = 'channel'
            """
        ).fetchone()[0]

        text_filters = conn.execute(
            """
            SELECT COUNT(*)
            FROM filters
            """
        ).fetchone()[0]

        button_filters = conn.execute(
            """
            SELECT COUNT(*)
            FROM button_filters
            """
        ).fetchone()[0]

        media_filters = conn.execute(
            """
            SELECT COUNT(*)
            FROM media_filters
            """
        ).fetchone()[0]

    text = (
        "📊 TEACH GURU FILTER BOT STATS\n\n"
        f"👥 Groups: {groups}\n"
        f"📢 Channels: {channels}\n\n"
        f"📝 Text Filters: {text_filters}\n"
        f"🔘 Button Filters: {button_filters}\n"
        f"📁 Media Filters: {media_filters}\n\n"
        "✅ Database Status: Connected"
    )

    await update.effective_message.reply_text(text)


# ==========================================
# BROADCAST COMMAND
# ==========================================

async def broadcast_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )
        return

    message = update.effective_message

    broadcast_text = message.text.partition(" ")[2].strip()

    if not broadcast_text:

        await message.reply_text(
            "❌ Broadcast message missing!\n\n"
            "Use:\n"
            "/broadcast Your announcement here."
        )
        return

    with db() as conn:

        chats = conn.execute(
            """
            SELECT chat_id
            FROM chats
            """
        ).fetchall()

    success = 0
    failed = 0

    status_message = await message.reply_text(
        "📢 Broadcast started..."
    )

    for row in chats:

        chat_id = row["chat_id"]

        try:

            await context.bot.send_message(
                chat_id=chat_id,
                text=broadcast_text
            )

            success += 1

        except TelegramError:

            failed += 1

            logger.warning(
                "Broadcast failed for chat %s",
                chat_id
            )

    await status_message.edit_text(
        "📢 BROADCAST COMPLETED\n\n"
        f"✅ Successful: {success}\n"
        f"❌ Failed: {failed}\n"
        f"📊 Total: {len(chats)}"
    )


# ==========================================
# REGISTER COMMAND
# ==========================================

async def register_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat

    if not chat:

        await update.effective_message.reply_text(
            "❌ Chat not found."
        )
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):

        await update.effective_message.reply_text(
            "Use /register inside your Group."
        )
        return

    await register_chat_command(
        update,
        context
    )


# ==========================================
# REGISTER CHANNEL BY ID
# ==========================================

async def register_channel_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if update.effective_chat.type != ChatType.PRIVATE:

        await update.effective_message.reply_text(
            "Use this command in the bot's private chat."
        )
        return

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n/registerchannel CHANNEL_ID"
        )
        return

    try:

        channel_id = int(context.args[0])

    except ValueError:

        await update.effective_message.reply_text(
            "❌ Invalid Channel ID."
        )
        return

    user_id = update.effective_user.id

    try:

        channel = await context.bot.get_chat(
            channel_id
        )

        if channel.type != ChatType.CHANNEL:

            await update.effective_message.reply_text(
                "❌ This ID is not a channel."
            )
            return

        user_member = await context.bot.get_chat_member(
            channel_id,
            user_id
        )

        if user_member.status not in (
            "administrator",
            "creator"
        ):

            await update.effective_message.reply_text(
                "❌ You must be a channel administrator."
            )
            return

        bot_member = await context.bot.get_chat_member(
            channel_id,
            context.bot.id
        )

        if bot_member.status not in (
            "administrator",
            "creator"
        ):

            await update.effective_message.reply_text(
                "❌ Make the bot a channel administrator first."
            )
            return

        save_chat(channel)

        await update.effective_message.reply_text(
            "✅ CHANNEL REGISTERED!\n\n"
            f"Name: {channel.title}\n"
            f"ID: {channel.id}"
        )

    except TelegramError:

        logger.exception(
            "Channel registration failed."
        )

        await update.effective_message.reply_text(
            "❌ Could not register channel.\n"
            "Check the Channel ID and bot permissions."
        )
        # ==========================================
# VERSION 2 - PART 15/15
# FINAL HANDLERS & BOT STARTUP
# ==========================================


# ==========================================
# FIXED SETTINGS CALLBACK
# Replaces Part 12 settings_callback
# ==========================================

async def settings_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    query = update.callback_query
    await query.answer()

    parts = query.data.split(":")

    if len(parts) < 3:
        return

    action = parts[1]

    if action == "refresh":

        if len(parts) != 3:
            return

        chat_id = int(parts[2])
        option = None

    else:

        if len(parts) != 4:
            return

        option = parts[2]

        try:
            chat_id = int(parts[3])
        except ValueError:
            return

        if option not in ("on", "off"):
            return

    user_id = query.from_user.id

    selected = get_selected_chat(user_id)

    if not selected or selected["chat_id"] != chat_id:

        await query.edit_message_text(
            "❌ Select this chat first."
        )
        return

    if not await is_admin(chat_id, user_id, context):

        await query.edit_message_text(
            "❌ You are not an administrator of this chat."
        )
        return

    if not await is_bot_admin(chat_id, context):

        await query.edit_message_text(
            "❌ Bot must be an administrator first."
        )
        return

    if action == "auto":
        column = "auto_filter"

    elif action == "spam":
        column = "antispam"

    elif action == "welcome":
        column = "welcome_enabled"

    elif action == "refresh":

        await show_chat_settings(
            query,
            chat_id
        )
        return

    else:
        return

    value = 1 if option == "on" else 0

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat_id,)
        )

        conn.execute(
            f"""
            UPDATE settings
            SET {column} = ?
            WHERE chat_id = ?
            """,
            (value, chat_id)
        )

    await show_chat_settings(
        query,
        chat_id
    )


# ==========================================
# ERROR HANDLER
# ==========================================

async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE
):

    logger.error(
        "Telegram update error",
        exc_info=context.error
    )


# ==========================================
# UNKNOWN COMMAND HANDLER
# ==========================================

async def unknown_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if update.effective_message:

        await update.effective_message.reply_text(
            "❌ Unknown command.\n\n"
            "Use /help to see available commands."
        )


# ==========================================
# BOT STARTUP
# ==========================================

def main():

    if not TOKEN:

        logger.error(
            "BOT_TOKEN environment variable is missing."
        )

        raise SystemExit(
            "Please set BOT_TOKEN in hosting environment."
        )

    # Create database tables
    setup_db()

    # Build application
    application = (
        Application.builder()
        .token(TOKEN)
        .build()
    )

    # ======================================
    # GROUP -1 : CHAT TRACKING
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ALL,
            track_chat
        ),
        group=-1
    )

    # ======================================
    # GROUP 0 : COMMAND HANDLERS
    # ======================================

    # Basic commands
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

    # Registration
    application.add_handler(
        CommandHandler("register", register_command)
    )

    application.add_handler(
        CommandHandler("registerchannel", register_channel_command)
    )

    # Text filters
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
        CommandHandler("auto", auto_filter_command)
    )

    # Button filters
    application.add_handler(
        CommandHandler("addbutton", add_button_filter)
    )

    application.add_handler(
        CommandHandler("delbutton", delete_button_filter)
    )

    application.add_handler(
        CommandHandler("editbutton", edit_button_filter)
    )

    application.add_handler(
        CommandHandler("listbutton", list_button_filters)
    )

    # Media filters
    application.add_handler(
        CommandHandler("addmedia", add_media_filter)
    )

    application.add_handler(
        CommandHandler("delmedia", delete_media_filter)
    )

    application.add_handler(
        CommandHandler("medialist", list_media_filters)
    )

    # Welcome commands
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
        CommandHandler("resetwelcome", reset_welcome_seen)
    )

    application.add_handler(
        CommandHandler("dellastwelcome", delete_last_welcome)
    )

    # Anti-spam
    application.add_handler(
        CommandHandler("antispam", antispam_command)
    )

    # Start message and buttons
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
        CommandHandler("startbuttons", list_start_buttons)
    )

    application.add_handler(
        CommandHandler("movestartbutton", move_start_button)
    )

    # Clone
    application.add_handler(
        CommandHandler("clone", clone_command)
    )

    # Owner commands
    application.add_handler(
        CommandHandler("stats", stats_command)
    )

    application.add_handler(
        CommandHandler("broadcast", broadcast_command)
    )

    application.add_handler(
        CommandHandler("targetfilter", setup_target_group_filter)
    )

    application.add_handler(
        CommandHandler("targetstatus", target_group_filter_status)
    )

    # ======================================
    # GROUP 0 : DASHBOARD CALLBACKS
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

    application.add_handler(
        CallbackQueryHandler(
            settings_callback,
            pattern=r"^setting:"
        )
    )

    # ======================================
    # GROUP 1 : NEW MEMBER WELCOME
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            new_member_welcome
        ),
        group=1
    )

    # ======================================
    # GROUP 2 : ANTI-SPAM
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            antispam_message
        ),
        group=2
    )

    # ======================================
    # GROUP 3 : ADVANCED AUTO FILTER
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            advanced_auto_filter_message
        ),
        group=3
    )

    # ======================================
    # UNKNOWN COMMAND
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.COMMAND,
            unknown_command
        ),
        group=4
    )

    # ======================================
    # ERROR HANDLER
    # ======================================

    application.add_error_handler(
        error_handler
    )

    logger.info(
        "Teach Guru Filter Bot started successfully."
    )

    # ======================================
    # START POLLING
    # ======================================

    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True
    )


# ==========================================
# RUN BOT
# ==========================================

if __name__ == "__main__":
    main()
# ==========================================
# VERSION 3 - PART 15A/15
# DATABASE INITIALIZATION
# ==========================================

def initialize_all_databases():

    setup_db()

    setup_button_filter_items()

    setup_welcome_custom_tables()

    setup_approval_mode()

    logging.info("All database tables initialized.")
    # ==========================================
# VERSION 3 - PART 15B/15
# MAIN APPLICATION
# ==========================================

def main():

    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN environment variable is missing."
        )

    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO
    )

    initialize_all_databases()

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
        CommandHandler("guide", help_command)
    )

    application.add_handler(
        CommandHandler("registerchat", registerchat_command)
    )

    application.add_handler(
        CommandHandler("stats", owner_stats_command)
    )

    application.add_handler(
        CommandHandler("broadcast", broadcast_command)
    )

    application.add_handler(
        CommandHandler("clone", clone_command)
    )

    # ======================================
    # DASHBOARD CALLBACKS
    # ======================================

    application.add_handler(
        CallbackQueryHandler(
            menu_callback,
            pattern=r"^menu:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            choose_chat_callback,
            pattern=r"^select:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            group_dashboard_callback,
            pattern=r"^group:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            filter_callback,
            pattern=r"^filter:"
        )
    )

    # ======================================
    # FILTER CALLBACKS
    # ======================================

    application.add_handler(
        CallbackQueryHandler(
            text_filter_callback,
            pattern=r"^text:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            button_filter_callback,
            pattern=r"^button:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            button_filter_pick_callback,
            pattern=r"^buttonpick:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            button_row_callback,
            pattern=r"^buttonrow:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            button_filter_callback,
            pattern=r"^buttonstyle:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            media_filter_callback,
            pattern=r"^media:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            media_filter_pick_callback,
            pattern=r"^mediapick:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            media_save_callback,
            pattern=r"^mediasave:"
        )
    )

    # ======================================
    # WELCOME CALLBACKS
    # ======================================

    application.add_handler(
        CallbackQueryHandler(
            welcome_callback,
            pattern=r"^welcome:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            welcome_custom_callback,
            pattern=r"^wcustom:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            welcome_button_callback,
            pattern=r"^wbutton:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            welcome_button_style_callback,
            pattern=r"^wstyle:"
        )
    )

    # ======================================
    # APPROVAL / SETTINGS / STATISTICS
    # ======================================

    application.add_handler(
        CallbackQueryHandler(
            approval_mode_callback,
            pattern=r"^approval:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            group_settings_callback,
            pattern=r"^settings:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            group_statistics_callback,
            pattern=r"^stats:"
        )
    )

    # ======================================
    # HELP & GUIDE
    # ======================================

    application.add_handler(
        CallbackQueryHandler(
            guide_callback,
            pattern=r"^guide:(?!back$)"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            guide_back_callback,
            pattern=r"^guide:back$"
        )
    )

    # ======================================
    # JOIN REQUEST
    # ======================================

    application.add_handler(
        ChatJoinRequestHandler(
            approval_join_request
        )
    )

    # ======================================
    # NEW MEMBER WELCOME
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome_new_member
        )
    )

    # ======================================
    # MESSAGE HANDLERS
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_welcome_custom_input
        ),
        group=1
    )

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            handle_media_filter_input
        ),
        group=2
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_button_filter_input
        ),
        group=3
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_text_filter_input
        ),
        group=4
    )

    # ======================================
    # BOT STARTUP
    # ======================================

    logging.info("Teach Guru Filter Bot is starting...")

    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False
    )

required_functions
if __name__ == "__main__":
    main()
    # ==========================================
# ==========================================
# VERSION 3 - PART 15C/15
# STARTUP VALIDATION
# ==========================================

required_functions = [
    "setup_db",
    "setup_button_filter_items",
    "setup_welcome_custom_tables",
    "setup_approval_mode",
    "start_command",
    "help_command",
    "menu_callback",
    "choose_chat_callback",
    "group_dashboard_callback",
    "filter_callback",
    "approval_mode_callback",
    "group_settings_callback",
    "group_statistics_callback",
    "clone_command",
    "welcome_new_member",
    "approval_join_request",
    "handle_welcome_custom_input",
    "handle_media_filter_input",
    "handle_button_filter_input",
    "handle_text_filter_input",
]


def validate_bot_configuration():
    missing = []

    for function_name in required_functions:
        if function_name not in globals():
            missing.append(function_name)

        elif not callable(globals()[function_name]):
            missing.append(function_name)

    if missing:
        print("\n❌ MISSING FUNCTIONS:")

        for function_name in missing:
            print(" -", function_name)

        return False

    print("\n✅ All required functions found.")
    return True


if not validate_bot_configuration():
    raise RuntimeError(
        "Bot startup stopped: missing functions."
    )

initialize_all_databases()
