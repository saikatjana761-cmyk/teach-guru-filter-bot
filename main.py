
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
)

from telegram.constants import ChatType
from telegram.error import TelegramError

from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ==========================================
# VERSION 1 - PART 1/15
# CONFIGURATION
# ==========================================

TOKEN = os.getenv("BOT_TOKEN", "").strip()

OWNER_ID = 2117701445

DB_NAME = os.getenv("DB_NAME", "filters.db")

BOT_NAME = "Teach Guru Filter Bot"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("TeachGuruFilterBot")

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
# DATABASE TABLE CREATION
# ==========================================

def setup_db():

    with db() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS filters (
                chat_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                reply TEXT NOT NULL,
                PRIMARY KEY (chat_id, keyword)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS button_filters (
                chat_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                reply TEXT NOT NULL,
                button_text TEXT NOT NULL,
                button_url TEXT NOT NULL,
                PRIMARY KEY (chat_id, keyword)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS media_filters (
                chat_id INTEGER NOT NULL,
                media_type TEXT NOT NULL,
                reply TEXT NOT NULL,
                PRIMARY KEY (chat_id, media_type)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                chat_id INTEGER PRIMARY KEY,
                welcome TEXT NOT NULL DEFAULT '',
                antispam INTEGER NOT NULL DEFAULT 0,
                auto_filter INTEGER NOT NULL DEFAULT 1,
                welcome_enabled INTEGER NOT NULL DEFAULT 1,
                welcome_mode TEXT NOT NULL DEFAULT 'always',
                last_welcome_message_id INTEGER
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS start_buttons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                button_text TEXT NOT NULL,
                button_url TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 1
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                chat_type TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT ''
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS user_group_selection (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS welcome_seen (
                chat_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            )
        """)

        # Database migration

        columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(settings)"
            ).fetchall()
        }

        migrations = {
            "welcome_enabled":
                "INTEGER NOT NULL DEFAULT 1",

            "welcome_mode":
                "TEXT NOT NULL DEFAULT 'always'",

            "last_welcome_message_id":
                "INTEGER",
        }

        for column, definition in migrations.items():

            if column not in columns:

                conn.execute(
                    f"ALTER TABLE settings ADD COLUMN "
                    f"{column} {definition}"
                )


# ==========================================
# GET GROUP SETTINGS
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

        row = conn.execute(
            """
            SELECT *
            FROM settings
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()

    return row
# ==========================================
# VERSION 1 - PART 2/15
# ADMIN PERMISSION & GROUP MANAGEMENT
# ==========================================

def is_owner(update):

    user = update.effective_user

    return bool(
        user and user.id == OWNER_ID
    )


# ==========================================
# CHECK USER IS GROUP ADMIN
# ==========================================

async def is_admin(chat_id, user_id, context):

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
# CHECK BOT IS GROUP ADMIN
# ==========================================

async def is_bot_admin(chat_id, context):

    try:

        bot_info = await context.bot.get_me()

        member = await context.bot.get_chat_member(
            chat_id=chat_id,
            user_id=bot_info.id
        )

        return member.status in (
            "administrator",
            "creator"
        )

    except TelegramError:

        return False


# ==========================================
# SAVE GROUP INFORMATION
# ==========================================

def track_chat_record(chat):

    if not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    with db() as conn:

        conn.execute(
            """
            INSERT INTO chats (
                chat_id,
                chat_type,
                title
            )
            VALUES (?, ?, ?)

            ON CONFLICT(chat_id)
            DO UPDATE SET
                chat_type = excluded.chat_type,
                title = excluded.title
            """,
            (
                chat.id,
                chat.type,
                chat.title or "Unknown Group"
            )
        )

        conn.execute(
            """
            INSERT OR IGNORE INTO settings (chat_id)
            VALUES (?)
            """,
            (chat.id,)
        )


# ==========================================
# TRACK GROUP FROM UPDATE
# ==========================================

async def track_chat(update, context):

    chat = update.effective_chat

    if chat:

        track_chat_record(chat)


# ==========================================
# GET USER'S AVAILABLE GROUPS
# ==========================================

async def get_user_groups(user_id, context):

    with db() as conn:

        rows = conn.execute(
            """
            SELECT chat_id, title
            FROM chats
            ORDER BY title COLLATE NOCASE
            """
        ).fetchall()

    groups = []

    for row in rows:

        chat_id = row["chat_id"]

        user_admin = await is_admin(
            chat_id,
            user_id,
            context
        )

        if not user_admin:
            continue

        bot_admin = await is_bot_admin(
            chat_id,
            context
        )

        if not bot_admin:
            continue

        groups.append({
            "chat_id": chat_id,
            "title": row["title"]
        })

    return groups


# ==========================================
# SAVE SELECTED GROUP
# ==========================================

def save_selected_group(user_id, chat_id):

    with db() as conn:

        conn.execute(
            """
            INSERT INTO user_group_selection (
                user_id,
                chat_id
            )
            VALUES (?, ?)

            ON CONFLICT(user_id)
            DO UPDATE SET
                chat_id = excluded.chat_id
            """,
            (
                user_id,
                chat_id
            )
        )


# ==========================================
# GET SELECTED GROUP
# ==========================================

def get_selected_group(user_id):

    with db() as conn:

        row = conn.execute(
            """
            SELECT chat_id
            FROM user_group_selection
            WHERE user_id = ?
            """,
            (user_id,)
        ).fetchone()

    if row:
        return row["chat_id"]

    return None


# ==========================================
# GET GROUP FOR COMMAND
# ==========================================

async def get_managed_group(update, context):

    chat = update.effective_chat
    user = update.effective_user

    if not user:
        return None

    # Command used inside a group

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):

        chat_id = chat.id

        track_chat_record(chat)

    # Command used in private chat

    else:

        chat_id = get_selected_group(
            user.id
        )

        if not chat_id:

            if update.effective_message:

                await update.effective_message.reply_text(
                    "Please select a group first.\n\n"
                    "Open /panel and select your group."
                )

            return None

    # Check user permission

    if not await is_admin(
        chat_id,
        user.id,
        context
    ):

        if update.effective_message:

            await update.effective_message.reply_text(
                "You are not an admin of this group."
            )

        return None

    # Check bot permission

    if not await is_bot_admin(
        chat_id,
        context
    ):

        if update.effective_message:

            await update.effective_message.reply_text(
                "The bot must be an administrator "
                "in the selected group."
            )

        return None

    return chat_id


# ==========================================
# REGISTER GROUP COMMAND
# ==========================================

async def register_group(update, context):

    chat = update.effective_chat
    user = update.effective_user

    if not chat or chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):

        await update.effective_message.reply_text(
            "Use this command inside your group."
        )

        return

    if not user:

        return

    if not await is_admin(
        chat.id,
        user.id,
        context
    ):

        await update.effective_message.reply_text(
            "Only group admins can register this group."
        )

        return

    if not await is_bot_admin(
        chat.id,
        context
    ):

        await update.effective_message.reply_text(
            "Please make the bot an administrator first."
        )

        return

    track_chat_record(chat)

    await update.effective_message.reply_text(
        "Group registered successfully!\n\n"
        f"Group: {chat.title}\n"
        "Now open the bot in private chat and use /panel."
    )
    # ==========================================
# VERSION 1 - PART 3/15
# DASHBOARD & GROUP SELECTION
# ==========================================

# ==========================================
# MAIN DASHBOARD KEYBOARD
# ==========================================

def main_dashboard_keyboard():

    keyboard = [

        [
            InlineKeyboardButton(
                "📂 Select Group",
                callback_data="dashboard:groups"
            )
        ],

        [
            InlineKeyboardButton(
                "⚙️ Settings",
                callback_data="dashboard:settings"
            ),
            InlineKeyboardButton(
                "👋 Welcome",
                callback_data="dashboard:welcome"
            )
        ],

        [
            InlineKeyboardButton(
                "📋 Help & Guide",
                callback_data="dashboard:help"
            )
        ]

    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# GROUP LIST KEYBOARD
# ==========================================

def group_list_keyboard(groups):

    keyboard = []

    for group in groups:

        chat_id = group["chat_id"]
        title = group["title"]

        keyboard.append([
            InlineKeyboardButton(
                f"👥 {title[:35]}",
                callback_data=f"select_group:{chat_id}"
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            "🔄 Refresh Groups",
            callback_data="refresh_groups"
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            "⬅️ Back",
            callback_data="dashboard:home"
        )
    ])

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# GROUP DASHBOARD KEYBOARD
# ==========================================

def group_dashboard_keyboard():

    keyboard = [

        [
            InlineKeyboardButton(
                "➕ Add Filter",
                callback_data="dashboard:addfilter"
            ),
            InlineKeyboardButton(
                "📋 Filters",
                callback_data="dashboard:filters"
            )
        ],

        [
            InlineKeyboardButton(
                "🔘 Button Filters",
                callback_data="dashboard:buttons"
            ),
            InlineKeyboardButton(
                "🎵 Mic Filters",
                callback_data="dashboard:mic"
            )
        ],

        [
            InlineKeyboardButton(
                "🖼 Media Filters",
                callback_data="dashboard:media"
            )
        ],

        [
            InlineKeyboardButton(
                "👋 Welcome Settings",
                callback_data="dashboard:welcome"
            ),
            InlineKeyboardButton(
                "⚙️ Group Settings",
                callback_data="dashboard:settings"
            )
        ],

        [
            InlineKeyboardButton(
                "🔄 Change Group",
                callback_data="dashboard:groups"
            )
        ],

        [
            InlineKeyboardButton(
                "🏠 Main Menu",
                callback_data="dashboard:home"
            )
        ]

    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# SHOW MAIN DASHBOARD
# ==========================================

async def show_dashboard(update, context):

    user = update.effective_user

    if not user:
        return

    selected = get_selected_group(user.id)

    text = (
        "🤖 TEACH GURU FILTER BOT\n\n"
        "Welcome to your control panel.\n\n"
        "Select a group to manage filters "
        "and settings."
    )

    if selected:

        if (
            await is_admin(selected, user.id, context)
            and await is_bot_admin(selected, context)
        ):

            with db() as conn:

                row = conn.execute(
                    """
                    SELECT title
                    FROM chats
                    WHERE chat_id = ?
                    """,
                    (selected,)
                ).fetchone()

            if row:

                text += (
                    "\n\n📌 Selected Group: "
                    f"{row['title']}"
                )

                keyboard = group_dashboard_keyboard()

            else:

                keyboard = main_dashboard_keyboard()

        else:

            keyboard = main_dashboard_keyboard()

    else:

        keyboard = main_dashboard_keyboard()

    await update.effective_message.reply_text(
        text,
        reply_markup=keyboard
    )


# ==========================================
# SHOW GROUP LIST
# ==========================================

async def show_group_list(update, context):

    user = update.effective_user

    if not user:
        return

    groups = await get_user_groups(
        user.id,
        context
    )

    if not groups:

        text = (
            "❌ No available groups found.\n\n"
            "Make sure:\n"
            "1. You are a group admin.\n"
            "2. The bot is a group admin.\n"
            "3. You used /registergroup inside the group."
        )

        await update.effective_message.reply_text(
            text,
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🔄 Refresh",
                        callback_data="refresh_groups"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "⬅️ Back",
                        callback_data="dashboard:home"
                    )
                ]
            ])
        )

        return

    await update.effective_message.reply_text(
        "📂 SELECT YOUR GROUP\n\n"
        "Choose a group to manage:",
        reply_markup=group_list_keyboard(groups)
    )


# ==========================================
# SHOW GROUP LIST FROM CALLBACK
# ==========================================

async def show_group_list_from_callback(
    query,
    context
):

    user = query.from_user

    groups = await get_user_groups(
        user.id,
        context
    )

    if not groups:

        await query.edit_message_text(
            "❌ No available groups found.\n\n"
            "Use /registergroup inside your group "
            "after making the bot an administrator.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🔄 Refresh",
                        callback_data="refresh_groups"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "⬅️ Back",
                        callback_data="dashboard:home"
                    )
                ]
            ])
        )

        return

    await query.edit_message_text(
        "📂 SELECT YOUR GROUP\n\n"
        "Choose a group to manage:",
        reply_markup=group_list_keyboard(groups)
    )


# ==========================================
# SELECT GROUP CALLBACK
# ==========================================

async def select_group_callback(
    update,
    context
):

    query = update.callback_query

    user = query.from_user

    try:

        chat_id = int(
            query.data.split(":", 1)[1]
        )

    except (ValueError, IndexError):

        await query.answer(
            "Invalid group selection.",
            show_alert=True
        )

        return

    if not await is_admin(
        chat_id,
        user.id,
        context
    ):

        await query.answer(
            "You are not an admin of this group.",
            show_alert=True
        )

        return

    if not await is_bot_admin(
        chat_id,
        context
    ):

        await query.answer(
            "Bot is not an admin in this group.",
            show_alert=True
        )

        return

    save_selected_group(
        user.id,
        chat_id
    )

    with db() as conn:

        row = conn.execute(
            """
            SELECT title
            FROM chats
            WHERE chat_id = ?
            """,
            (chat_id,)
        ).fetchone()

    title = (
        row["title"]
        if row else "Selected Group"
    )

    await query.answer(
        "Group selected successfully!"
    )

    await query.edit_message_text(
        f"✅ Group selected: {title}\n\n"
        "Opening group dashboard...",
        reply_markup=group_dashboard_keyboard()
    )


# ==========================================
# REFRESH GROUPS CALLBACK
# ==========================================

async def refresh_groups_callback(
    update,
    context
):

    query = update.callback_query

    await query.answer(
        "Refreshing group list..."
    )

    await show_group_list_from_callback(
        query,
        context
    )


# ==========================================
# DASHBOARD CALLBACK
# ==========================================

async def dashboard_callback(
    update,
    context
):

    query = update.callback_query

    user = query.from_user

    action = query.data.split(":", 1)[1]

    await query.answer()

    if action == "home":

        await query.edit_message_text(
            "🤖 TEACH GURU FILTER BOT\n\n"
            "Main Dashboard",
            reply_markup=main_dashboard_keyboard()
        )

        return

    if action == "groups":

        await show_group_list_from_callback(
            query,
            context
        )

        return

    if action == "welcome":

        chat_id = get_selected_group(user.id)

        if not chat_id:

            await query.edit_message_text(
                "Please select a group first.",
                reply_markup=main_dashboard_keyboard()
            )

            return

        if not await is_admin(
            chat_id,
            user.id,
            context
        ):

            await query.edit_message_text(
                "You are not an admin of this group."
            )

            return

        if not await is_bot_admin(
            chat_id,
            context
        ):

            await query.edit_message_text(
                "Bot is not an admin in this group."
            )

            return

        await show_welcome_menu(
            query,
            context,
            chat_id
        )

        return

    if action == "settings":

        await query.edit_message_text(
            "⚙️ GROUP SETTINGS\n\n"
            "Settings options will be available "
            "in the settings section.",
            reply_markup=group_dashboard_keyboard()
        )

        return

    if action == "help":

        await query.edit_message_text(
            "📋 HELP & GUIDE\n\n"
            "Use /help to see all commands.\n"
            "Use /guide for setup instructions.",
            reply_markup=main_dashboard_keyboard()
        )

        return

    await query.edit_message_text(
        "This option will be available soon.",
        reply_markup=group_dashboard_keyboard()
    )
    # ==========================================
# VERSION 1 - PART 4/15
# TEXT FILTER COMMANDS
# ==========================================


# ==========================================
# ADD TEXT FILTER
# ==========================================

async def add_filter(update, context):

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n/add keyword reply message\n\n"
            "Example:\n"
            "/add hello Hello! Welcome to our group."
        )

        return

    keyword = context.args[0].strip().lower()

    reply = " ".join(context.args[1:]).strip()

    if not keyword or not reply:

        await update.effective_message.reply_text(
            "Please provide both keyword and reply."
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        conn.execute(
            """
            INSERT INTO filters (
                chat_id,
                keyword,
                reply
            )
            VALUES (?, ?, ?)

            ON CONFLICT(chat_id, keyword)
            DO UPDATE SET
                reply = excluded.reply
            """,
            (
                chat_id,
                keyword,
                reply
            )
        )

    await update.effective_message.reply_text(
        "✅ Text filter saved successfully!\n\n"
        f"Keyword: {keyword}\n"
        f"Reply: {reply}"
    )


# ==========================================
# DELETE TEXT FILTER
# ==========================================

async def delete_filter(update, context):

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n/del keyword\n\n"
            "Example:\n/del hello"
        )

        return

    keyword = " ".join(
        context.args
    ).strip().lower()

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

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
            f"🗑 Filter deleted successfully!\n\n"
            f"Keyword: {keyword}"
        )

    else:

        await update.effective_message.reply_text(
            f"❌ Filter not found: {keyword}"
        )


# ==========================================
# LIST TEXT FILTERS
# ==========================================

async def list_filters(update, context):

    chat_id = await get_managed_group(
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
            ORDER BY keyword COLLATE NOCASE
            """,
            (chat_id,)
        ).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "📋 No text filters found in this group."
        )

        return

    message = "📋 TEXT FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):

        message += (
            f"{number}. {row['keyword']}\n"
            f"   Reply: {row['reply'][:100]}\n\n"
        )

    # Telegram message length protection

    if len(message) > 4000:

        message = message[:3900]
        message += "\n\n...List shortened."

    await update.effective_message.reply_text(
        message
    )
    # ==========================================
# VERSION 1 - PART 5/15
# BUTTON FILTERS & MIC FILTERS
# ==========================================


# ==========================================
# ADD BUTTON FILTER
# ==========================================

async def add_button_filter(update, context):

    raw = " ".join(context.args)

    parts = [
        item.strip()
        for item in raw.split("|", 3)
    ]

    if len(parts) != 4:

        await update.effective_message.reply_text(
            "Usage:\n"
            "/addbutton keyword | reply | button text | url\n\n"
            "Example:\n"
            "/addbutton app | Download here | Download | https://example.com"
        )

        return

    keyword, reply, button_text, button_url = parts

    if not all(parts):

        await update.effective_message.reply_text(
            "All four fields are required."
        )

        return

    if not re.match(
        r"^https?://",
        button_url,
        re.IGNORECASE
    ):

        await update.effective_message.reply_text(
            "❌ URL must start with http:// or https://"
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        conn.execute(
            """
            INSERT INTO button_filters (
                chat_id,
                keyword,
                reply,
                button_text,
                button_url
            )
            VALUES (?, ?, ?, ?, ?)

            ON CONFLICT(chat_id, keyword)
            DO UPDATE SET
                reply = excluded.reply,
                button_text = excluded.button_text,
                button_url = excluded.button_url
            """,
            (
                chat_id,
                keyword.lower(),
                reply,
                button_text,
                button_url
            )
        )

    await update.effective_message.reply_text(
        "✅ Button filter saved!\n\n"
        f"Keyword: {keyword}\n"
        f"Button: {button_text}"
    )


# ==========================================
# DELETE BUTTON FILTER
# ==========================================

async def delete_button_filter(update, context):

    if not context.args:

        await update.effective_message.reply_text(
            "Usage: /delbutton keyword"
        )

        return

    keyword = " ".join(
        context.args
    ).strip().lower()

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        cursor = conn.execute(
            """
            DELETE FROM button_filters
            WHERE chat_id = ?
            AND keyword = ?
            """,
            (chat_id, keyword)
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            f"🗑 Button filter deleted: {keyword}"
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button filter not found."
        )


# ==========================================
# EDIT BUTTON FILTER
# ==========================================

async def edit_button_filter(update, context):

    raw = " ".join(context.args)

    parts = [
        item.strip()
        for item in raw.split("|", 3)
    ]

    if len(parts) != 4:

        await update.effective_message.reply_text(
            "Usage:\n"
            "/editbutton keyword | reply | button text | url"
        )

        return

    keyword, reply, button_text, button_url = parts

    if not all(parts):

        await update.effective_message.reply_text(
            "All fields are required."
        )

        return

    if not re.match(
        r"^https?://",
        button_url,
        re.IGNORECASE
    ):

        await update.effective_message.reply_text(
            "Invalid URL."
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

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
                keyword.lower()
            )
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            "✅ Button filter updated."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button filter not found."
        )


# ==========================================
# ADD MIC FILTER
# ==========================================

async def add_mic_filter(update, context):

    raw = " ".join(context.args)

    parts = [
        item.strip()
        for item in raw.split("|", 3)
    ]

    if len(parts) != 4:

        await update.effective_message.reply_text(
            "Usage:\n"
            "/addmic keyword | reply | button text | url"
        )

        return

    keyword, reply, button_text, button_url = parts

    if not all(parts):

        await update.effective_message.reply_text(
            "All fields are required."
        )

        return

    if not re.match(
        r"^https?://",
        button_url,
        re.IGNORECASE
    ):

        await update.effective_message.reply_text(
            "Invalid URL."
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        conn.execute(
            """
            INSERT INTO button_filters (
                chat_id,
                keyword,
                reply,
                button_text,
                button_url
            )
            VALUES (?, ?, ?, ?, ?)

            ON CONFLICT(chat_id, keyword)
            DO UPDATE SET
                reply = excluded.reply,
                button_text = excluded.button_text,
                button_url = excluded.button_url
            """,
            (
                chat_id,
                "mic:" + keyword.lower(),
                reply,
                button_text,
                button_url
            )
        )

    await update.effective_message.reply_text(
        "✅ Mic filter saved successfully!"
    )


# ==========================================
# DELETE MIC FILTER
# ==========================================

async def delete_mic_filter(update, context):

    if not context.args:

        await update.effective_message.reply_text(
            "Usage: /delmic keyword"
        )

        return

    keyword = "mic:" + " ".join(
        context.args
    ).strip().lower()

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        cursor = conn.execute(
            """
            DELETE FROM button_filters
            WHERE chat_id = ?
            AND keyword = ?
            """,
            (chat_id, keyword)
        )

    if cursor.rowcount:

        await update.effective_message.reply_text(
            "🗑 Mic filter deleted."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Mic filter not found."
        )
        # ==========================================
# VERSION 1 - PART 6/15
# MEDIA FILTER COMMANDS
# ==========================================


# ==========================================
# SUPPORTED MEDIA TYPES
# ==========================================

SUPPORTED_MEDIA_TYPES = [
    "photo",
    "video",
    "apk",
    "pdf",
    "document",
    "audio",
    "voice",
    "animation",
    "sticker"
]


# ==========================================
# ADD MEDIA FILTER
# ==========================================

async def add_media_filter(update, context):

    raw = " ".join(context.args)

    parts = raw.split("|", 1)

    if len(parts) != 2:

        await update.effective_message.reply_text(
            "Usage:\n"
            "/addmedia type | reply message\n\n"
            "Supported types:\n"
            + ", ".join(SUPPORTED_MEDIA_TYPES)
            + "\n\nExample:\n"
            "/addmedia photo | Thanks for sharing a photo!"
        )

        return

    media_type = parts[0].strip().lower()
    reply = parts[1].strip()

    if media_type not in SUPPORTED_MEDIA_TYPES:

        await update.effective_message.reply_text(
            "❌ Unsupported media type.\n\n"
            "Supported types:\n"
            + ", ".join(SUPPORTED_MEDIA_TYPES)
        )

        return

    if not reply:

        await update.effective_message.reply_text(
            "Reply message cannot be empty."
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    with db() as conn:

        conn.execute(
            """
            INSERT INTO media_filters (
                chat_id,
                media_type,
                reply
            )
            VALUES (?, ?, ?)

            ON CONFLICT(chat_id, media_type)
            DO UPDATE SET
                reply = excluded.reply
            """,
            (
                chat_id,
                media_type,
                reply
            )
        )

    await update.effective_message.reply_text(
        "✅ Media filter saved!\n\n"
        f"Type: {media_type}\n"
        f"Reply: {reply}"
    )


# ==========================================
# DELETE MEDIA FILTER
# ==========================================

async def delete_media_filter(update, context):

    if not context.args:

        await update.effective_message.reply_text(
            "Usage: /delmedia media_type"
        )

        return

    media_type = " ".join(
        context.args
    ).strip().lower()

    if media_type not in SUPPORTED_MEDIA_TYPES:

        await update.effective_message.reply_text(
            "❌ Invalid media type."
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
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
            f"🗑 Media filter deleted: {media_type}"
        )

    else:

        await update.effective_message.reply_text(
            "❌ Media filter not found."
        )


# ==========================================
# LIST MEDIA FILTERS
# ==========================================

async def list_media_filters(update, context):

    chat_id = await get_managed_group(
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

    message = "📂 MEDIA FILTER LIST\n\n"

    for number, row in enumerate(rows, start=1):

        message += (
            f"{number}. {row['media_type']}\n"
            f"   Reply: {row['reply'][:100]}\n\n"
        )

    if len(message) > 4000:

        message = message[:3900]
        message += "\n\n...List shortened."

    await update.effective_message.reply_text(
        message
    )
    # ==========================================
# VERSION 1 - PART 7/15
# ADVANCED WELCOME SETTINGS
# ==========================================


# ==========================================
# WELCOME KEYBOARD
# ==========================================

def welcome_keyboard(chat_id):

    keyboard = [

        [
            InlineKeyboardButton(
                "🟢 Turn ON",
                callback_data="welcome:on"
            ),
            InlineKeyboardButton(
                "🔴 Turn OFF",
                callback_data="welcome:off"
            )
        ],

        [
            InlineKeyboardButton(
                "✏️ Customize Message",
                callback_data="welcome:customize"
            )
        ],

        [
            InlineKeyboardButton(
                "♾ Always Send",
                callback_data="welcome:always"
            )
        ],

        [
            InlineKeyboardButton(
                "👤 Send 1st Join Only",
                callback_data="welcome:first"
            )
        ],

        [
            InlineKeyboardButton(
                "🗑 Delete Last Message",
                callback_data="welcome:delete"
            )
        ],

        [
            InlineKeyboardButton(
                "⬅️ Back to Dashboard",
                callback_data="dashboard:home"
            )
        ]

    ]

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# SHOW WELCOME MENU
# ==========================================

async def show_welcome_menu(query, context, chat_id):

    settings = get_settings(chat_id)

    enabled = (
        "ON 🟢"
        if settings["welcome_enabled"]
        else "OFF 🔴"
    )

    mode = settings["welcome_mode"]

    if mode == "always":
        mode_text = "Always Send"

    else:
        mode_text = "Send 1st Join Only"

    message = (
        "👋 WELCOME SETTINGS\n\n"
        f"Status: {enabled}\n"
        f"Mode: {mode_text}\n\n"
        "Choose an option below:"
    )

    await query.edit_message_text(
        message,
        reply_markup=welcome_keyboard(chat_id)
    )


# ==========================================
# SET WELCOME MESSAGE COMMAND
# ==========================================

async def set_welcome(update, context):

    message = update.effective_message

    if not context.args:

        await message.reply_text(
            "Usage:\n"
            "/welcome Your welcome message\n\n"
            "Available variables:\n"
            "{name} = User name\n"
            "{username} = Username\n"
            "{group} = Group name\n\n"
            "Example:\n"
            "/welcome Welcome {name} to {group}!"
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    welcome_text = " ".join(
        context.args
    ).strip()

    with db() as conn:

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

async def delete_welcome(update, context):

    chat_id = await get_managed_group(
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
        "🗑 Welcome message removed."
    )


# ==========================================
# WELCOME SETTINGS COMMAND
# ==========================================

async def welcome_settings(update, context):

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    settings = get_settings(chat_id)

    status = (
        "ON 🟢"
        if settings["welcome_enabled"]
        else "OFF 🔴"
    )

    mode = settings["welcome_mode"]

    await update.effective_message.reply_text(
        "👋 WELCOME SETTINGS\n\n"
        f"Status: {status}\n"
        f"Mode: {mode}\n\n"
        f"Message:\n{settings['welcome'] or 'Not set'}"
    )
    # ==========================================
# VERSION 1 - PART 8/15
# WELCOME CALLBACK & MEMBER SYSTEM
# ==========================================


# ==========================================
# WELCOME CALLBACK
# ==========================================

async def welcome_callback(update, context):

    query = update.callback_query
    user = query.from_user

    action = query.data.split(":", 1)[1]

    chat_id = get_selected_group(user.id)

    if not chat_id:

        await query.answer(
            "Please select a group first.",
            show_alert=True
        )

        return

    if not await is_admin(
        chat_id,
        user.id,
        context
    ):

        await query.answer(
            "You are not a group admin.",
            show_alert=True
        )

        return

    if not await is_bot_admin(
        chat_id,
        context
    ):

        await query.answer(
            "Bot must be an administrator.",
            show_alert=True
        )

        return

    if action == "on":

        with db() as conn:

            conn.execute(
                """
                UPDATE settings
                SET welcome_enabled = 1
                WHERE chat_id = ?
                """,
                (chat_id,)
            )

        await query.answer(
            "Welcome enabled!"
        )

    elif action == "off":

        with db() as conn:

            conn.execute(
                """
                UPDATE settings
                SET welcome_enabled = 0
                WHERE chat_id = ?
                """,
                (chat_id,)
            )

        await query.answer(
            "Welcome disabled!"
        )

    elif action == "always":

        with db() as conn:

            conn.execute(
                """
                UPDATE settings
                SET welcome_mode = 'always'
                WHERE chat_id = ?
                """,
                (chat_id,)
            )

        await query.answer(
            "Always Send mode enabled!"
        )

    elif action == "first":

        with db() as conn:

            conn.execute(
                """
                UPDATE settings
                SET welcome_mode = 'first'
                WHERE chat_id = ?
                """,
                (chat_id,)
            )

        await query.answer(
            "First Join Only mode enabled!"
        )

    elif action == "customize":

        await query.answer()

        await query.message.reply_text(
            "✏️ CUSTOMIZE WELCOME MESSAGE\n\n"
            "Send this command in the bot private chat:\n\n"
            "/welcome Welcome {name} to {group}!\n\n"
            "Variables:\n"
            "{name} - Member name\n"
            "{username} - Username\n"
            "{group} - Group name"
        )

        return

    elif action == "delete":

        settings = get_settings(chat_id)

        last_id = settings["last_welcome_message_id"]

        if not last_id:

            await query.answer(
                "No welcome message found.",
                show_alert=True
            )

            return

        try:

            await context.bot.delete_message(
                chat_id=chat_id,
                message_id=last_id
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

            await query.answer(
                "Last welcome message deleted!"
            )

        except TelegramError:

            await query.answer(
                "Could not delete message. Check bot permissions.",
                show_alert=True
            )

            return

    await show_welcome_menu(
        query,
        context,
        chat_id
    )


# ==========================================
# FIRST JOIN CHECK
# ==========================================

def has_seen_welcome(chat_id, user_id):

    with db() as conn:

        row = conn.execute(
            """
            SELECT 1
            FROM welcome_seen
            WHERE chat_id = ?
            AND user_id = ?
            """,
            (
                chat_id,
                user_id
            )
        ).fetchone()

    return row is not None


# ==========================================
# SAVE FIRST JOIN MEMBER
# ==========================================

def save_welcome_seen(chat_id, user_id):

    with db() as conn:

        conn.execute(
            """
            INSERT OR IGNORE INTO welcome_seen (
                chat_id,
                user_id
            )
            VALUES (?, ?)
            """,
            (
                chat_id,
                user_id
            )
        )


# ==========================================
# NEW MEMBER WELCOME HANDLER
# ==========================================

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

    new_members = message.new_chat_members

    if not new_members:
        return

    track_chat_record(chat)

    settings = get_settings(chat.id)

    if not settings["welcome_enabled"]:
        return

    welcome_text = settings["welcome"]

    if not welcome_text:
        return

    mode = settings["welcome_mode"]

    for member in new_members:

        if member.is_bot:
            continue

        if mode == "first":

            if has_seen_welcome(
                chat.id,
                member.id
            ):
                continue

            save_welcome_seen(
                chat.id,
                member.id
            )

        name = member.full_name or "Member"

        username = (
            f"@{member.username}"
            if member.username
            else "Not available"
        )

        text = welcome_text.replace(
            "{name}",
            name
        )

        text = text.replace(
            "{username}",
            username
        )

        text = text.replace(
            "{group}",
            chat.title or "Our Group"
        )

        try:

            sent = await message.reply_text(
                text
            )

            with db() as conn:

                conn.execute(
                    """
                    UPDATE settings
                    SET last_welcome_message_id = ?
                    WHERE chat_id = ?
                    """,
                    (
                        sent.message_id,
                        chat.id
                    )
                )

        except TelegramError as error:

            logger.warning(
                "Welcome message failed: %s",
                error
            )
            # ==========================================
# VERSION 1 - PART 9/15
# AUTO FILTER MESSAGE SYSTEM
# ==========================================


# ==========================================
# AUTO FILTER SETTINGS COMMAND
# ==========================================

async def auto_filter_command(update, context):

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n"
            "/auto on\n"
            "/auto off"
        )

        return

    option = context.args[0].lower()

    if option not in ("on", "off"):

        await update.effective_message.reply_text(
            "Use /auto on or /auto off"
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    enabled = 1 if option == "on" else 0

    with db() as conn:

        conn.execute(
            """
            UPDATE settings
            SET auto_filter = ?
            WHERE chat_id = ?
            """,
            (
                enabled,
                chat_id
            )
        )

    status = "enabled 🟢" if enabled else "disabled 🔴"

    await update.effective_message.reply_text(
        f"✅ Auto filter {status}."
    )


# ==========================================
# GET MESSAGE FILTER TYPE
# ==========================================

def get_message_media_type(message):

    if message.photo:
        return "photo"

    if message.video:
        return "video"

    if message.animation:
        return "animation"

    if message.sticker:
        return "sticker"

    if message.voice:
        return "voice"

    if message.audio:
        return "audio"

    if message.document:

        file_name = (
            message.document.file_name or ""
        ).lower()

        if file_name.endswith(".apk"):
            return "apk"

        if file_name.endswith(".pdf"):
            return "pdf"

        return "document"

    return None


# ==========================================
# AUTO FILTER MESSAGE HANDLER
# ==========================================

async def auto_filter_message(update, context):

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

    if message.new_chat_members:
        return

    track_chat_record(chat)

    settings = get_settings(chat.id)

    if not settings["auto_filter"]:
        return

    text = (
        message.text
        or message.caption
        or ""
    ).strip().lower()

    # ======================================
    # CHECK TEXT FILTER
    # ======================================

    if text:

        with db() as conn:

            rows = conn.execute(
                """
                SELECT keyword, reply
                FROM filters
                WHERE chat_id = ?
                """,
                (chat.id,)
            ).fetchall()

        for row in rows:

            keyword = row["keyword"].lower()

            if keyword and keyword in text:

                try:

                    await message.reply_text(
                        row["reply"]
                    )

                except TelegramError as error:

                    logger.warning(
                        "Text filter error: %s",
                        error
                    )

                return

        # ==================================
        # CHECK BUTTON FILTER
        # ==================================

        with db() as conn:

            button_rows = conn.execute(
                """
                SELECT keyword, reply,
                       button_text, button_url
                FROM button_filters
                WHERE chat_id = ?
                """,
                (chat.id,)
            ).fetchall()

        for row in button_rows:

            keyword = row["keyword"]

            if keyword.startswith("mic:"):
                continue

            if keyword and keyword.lower() in text:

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

                except TelegramError as error:

                    logger.warning(
                        "Button filter error: %s",
                        error
                    )

                return

    # ======================================
    # CHECK MEDIA FILTER
    # ======================================

    media_type = get_message_media_type(
        message
    )

    if media_type:

        with db() as conn:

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

        if row:

            try:

                await message.reply_text(
                    row["reply"]
                )

            except TelegramError as error:

                logger.warning(
                    "Media filter error: %s",
                    error
                )

            return
            # ==========================================
# VERSION 1 - PART 10/15
# ANTI-SPAM PROTECTION SYSTEM
# ==========================================


# ==========================================
# ANTISPAM SETTINGS COMMAND
# ==========================================

async def antispam_command(update, context):

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n"
            "/antispam on\n"
            "/antispam off"
        )

        return

    option = context.args[0].lower()

    if option not in ("on", "off"):

        await update.effective_message.reply_text(
            "Use /antispam on or /antispam off"
        )

        return

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    enabled = 1 if option == "on" else 0

    with db() as conn:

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

    status = "enabled 🟢" if enabled else "disabled 🔴"

    await update.effective_message.reply_text(
        f"🛡 Anti-Spam {status}."
    )


# ==========================================
# ANTISPAM MESSAGE HANDLER
# ==========================================

async def antispam_message(update, context):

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

    # Ignore group administrators

    if await is_admin(
        chat.id,
        user.id,
        context
    ):
        return

    settings = get_settings(chat.id)

    if not settings["antispam"]:
        return

    # ======================================
    # TRACK USER MESSAGE TIMES
    # ======================================

    now = monotonic()

    key = (chat.id, user.id)

    history = spam_tracker[key]

    history.append(now)

    # Keep only recent 10 seconds

    while history and now - history[0] > 10:

        history.popleft()

    # ======================================
    # SPAM DETECTION
    # ======================================

    if len(history) < 6:
        return

    # ======================================
    # DELETE SPAM MESSAGE
    # ======================================

    try:

        await message.delete()

    except TelegramError as error:

        logger.warning(
            "Spam message deletion failed: %s",
            error
        )

        return

    # Prevent repeated warnings

    history.clear()

    try:

        warning = await context.bot.send_message(
            chat_id=chat.id,
            text=(
                f"⚠️ {user.mention_html()} "
                "Please avoid sending messages too quickly."
            ),
            parse_mode="HTML"
        )

        # Remove warning after 5 seconds

        context.job_queue.run_once(
            delete_spam_warning,
            when=5,
            data={
                "chat_id": chat.id,
                "message_id": warning.message_id
            }
        )

    except TelegramError as error:

        logger.warning(
            "Spam warning failed: %s",
            error
        )


# ==========================================
# DELETE TEMPORARY SPAM WARNING
# ==========================================

async def delete_spam_warning(context):

    data = context.job.data

    try:

        await context.bot.delete_message(
            chat_id=data["chat_id"],
            message_id=data["message_id"]
        )

    except TelegramError:

        pass
        # ==========================================
# VERSION 1 - PART 11/15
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

    if row:
        return row["value"]

    return (
        "👋 Welcome {name}!\n\n"
        "Welcome to Teach Guru Filter Bot.\n"
        "Use the buttons below to continue."
    )


# ==========================================
# SAVE START MESSAGE
# ==========================================

async def set_start_message(update, context):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )

        return

    message = " ".join(
        context.args
    ).strip()

    if not message:

        await update.effective_message.reply_text(
            "Usage:\n/setstart Your welcome message\n\n"
            "Variables:\n"
            "{name} - User name\n"
            "{username} - Username"
        )

        return

    with db() as conn:

        conn.execute(
            """
            INSERT INTO bot_config (key, value)
            VALUES ('start_message', ?)

            ON CONFLICT(key)
            DO UPDATE SET value = excluded.value
            """,
            (message,)
        )

    await update.effective_message.reply_text(
        "✅ Start message updated successfully!"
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

    raw = " ".join(context.args)

    parts = [
        item.strip()
        for item in raw.split("|", 1)
    ]

    if len(parts) != 2:

        await update.effective_message.reply_text(
            "Usage:\n"
            "/addstartbutton Button Name | https://example.com"
        )

        return

    button_text, button_url = parts

    if not button_text or not button_url:

        await update.effective_message.reply_text(
            "Both fields are required."
        )

        return

    if not re.match(
        r"^https?://",
        button_url,
        re.IGNORECASE
    ):

        await update.effective_message.reply_text(
            "❌ Invalid URL."
        )

        return

    with db() as conn:

        position = conn.execute(
            """
            SELECT COALESCE(MAX(position), 0) + 1
            AS next_position
            FROM start_buttons
            """
        ).fetchone()["next_position"]

        conn.execute(
            """
            INSERT INTO start_buttons (
                button_text,
                button_url,
                position
            )
            VALUES (?, ?, ?)
            """,
            (
                button_text,
                button_url,
                position
            )
        )

    await update.effective_message.reply_text(
        "✅ Start button added successfully!"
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

    if not context.args:

        await update.effective_message.reply_text(
            "Usage: /delstartbutton button_id"
        )

        return

    try:

        button_id = int(context.args[0])

    except ValueError:

        await update.effective_message.reply_text(
            "Button ID must be a number."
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
            "🗑 Start button deleted."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button not found."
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
            SELECT id, button_text, button_url, position
            FROM start_buttons
            ORDER BY position, id
            """
        ).fetchall()

    if not rows:

        await update.effective_message.reply_text(
            "No start buttons found."
        )

        return

    text = "🔘 START BUTTON LIST\n\n"

    for row in rows:

        text += (
            f"ID: {row['id']}\n"
            f"Position: {row['position']}\n"
            f"Name: {row['button_text']}\n"
            f"URL: {row['button_url']}\n\n"
        )

    await update.effective_message.reply_text(
        text[:4000]
    )


# ==========================================
# MOVE START BUTTON
# ==========================================

async def move_start_button(update, context):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner only command."
        )

        return

    if len(context.args) != 2:

        await update.effective_message.reply_text(
            "Usage:\n/movestartbutton button_id position"
        )

        return

    try:

        button_id = int(context.args[0])
        position = int(context.args[1])

    except ValueError:

        await update.effective_message.reply_text(
            "Button ID and position must be numbers."
        )

        return

    if position < 1:

        await update.effective_message.reply_text(
            "Position must be 1 or greater."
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
            "✅ Button position updated."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button not found."
        )


# ==========================================
# BUILD START KEYBOARD
# ==========================================

def build_start_keyboard():

    with db() as conn:

        rows = conn.execute(
            """
            SELECT button_text, button_url
            FROM start_buttons
            ORDER BY position, id
            """
        ).fetchall()

    keyboard = []

    for row in rows:

        keyboard.append([
            InlineKeyboardButton(
                row["button_text"],
                url=row["button_url"]
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            "⚙️ Open Dashboard",
            callback_data="dashboard:home"
        )
    ])

    return InlineKeyboardMarkup(keyboard)


# ==========================================
# START COMMAND
# ==========================================

async def start_command(update, context):

    user = update.effective_user

    if not user:
        return

    template = get_start_message()

    username = (
        f"@{user.username}"
        if user.username
        else "Not available"
    )

    message = template.replace(
        "{name}",
        user.full_name or "User"
    )

    message = message.replace(
        "{username}",
        username
    )

    await update.effective_message.reply_text(
        message,
        reply_markup=build_start_keyboard()
    )
    # ==========================================
# VERSION 1 - PART 12/15
# STATISTICS & GROUP SETTINGS
# ==========================================


# ==========================================
# GROUP SETTINGS COMMAND
# ==========================================

async def settings_command(update, context):

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:
        return

    settings = get_settings(chat_id)

    auto_status = (
        "ON 🟢"
        if settings["auto_filter"]
        else "OFF 🔴"
    )

    spam_status = (
        "ON 🟢"
        if settings["antispam"]
        else "OFF 🔴"
    )

    welcome_status = (
        "ON 🟢"
        if settings["welcome_enabled"]
        else "OFF 🔴"
    )

    with db() as conn:

        text_count = conn.execute(
            "SELECT COUNT(*) FROM filters WHERE chat_id = ?",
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

        group = conn.execute(
            "SELECT title FROM chats WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()

    group_name = (
        group["title"]
        if group else "Unknown Group"
    )

    await update.effective_message.reply_text(
        "⚙️ GROUP SETTINGS\n\n"
        f"Group: {group_name}\n\n"
        f"Auto Filter: {auto_status}\n"
        f"Anti-Spam: {spam_status}\n"
        f"Welcome: {welcome_status}\n"
        f"Welcome Mode: {settings['welcome_mode']}\n\n"
        "📊 FILTER SUMMARY\n"
        f"Text Filters: {text_count}\n"
        f"Button/Mic Filters: {button_count}\n"
        f"Media Filters: {media_count}"
    )


# ==========================================
# GET BOT STATISTICS
# ==========================================

def get_bot_statistics():

    with db() as conn:

        groups = conn.execute(
            "SELECT COUNT(*) FROM chats"
        ).fetchone()[0]

        text_filters = conn.execute(
            "SELECT COUNT(*) FROM filters"
        ).fetchone()[0]

        button_filters = conn.execute(
            "SELECT COUNT(*) FROM button_filters"
        ).fetchone()[0]

        media_filters = conn.execute(
            "SELECT COUNT(*) FROM media_filters"
        ).fetchone()[0]

        welcome_groups = conn.execute(
            """
            SELECT COUNT(*)
            FROM settings
            WHERE welcome_enabled = 1
            """
        ).fetchone()[0]

        antispam_groups = conn.execute(
            """
            SELECT COUNT(*)
            FROM settings
            WHERE antispam = 1
            """
        ).fetchone()[0]

        total_start_buttons = conn.execute(
            "SELECT COUNT(*) FROM start_buttons"
        ).fetchone()[0]

    return {
        "groups": groups,
        "text_filters": text_filters,
        "button_filters": button_filters,
        "media_filters": media_filters,
        "welcome_groups": welcome_groups,
        "antispam_groups": antispam_groups,
        "start_buttons": total_start_buttons
    }


# ==========================================
# OWNER STATS COMMAND
# ==========================================

async def stats_command(update, context):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ This command is available only to the bot owner."
        )

        return

    stats = get_bot_statistics()

    total_filters = (
        stats["text_filters"]
        + stats["button_filters"]
        + stats["media_filters"]
    )

    await update.effective_message.reply_text(
        "📊 TEACH GURU BOT STATISTICS\n\n"
        f"👥 Registered Groups: {stats['groups']}\n\n"
        f"📝 Text Filters: {stats['text_filters']}\n"
        f"🔘 Button/Mic Filters: {stats['button_filters']}\n"
        f"🖼 Media Filters: {stats['media_filters']}\n"
        f"📦 Total Filters: {total_filters}\n\n"
        f"👋 Welcome Enabled Groups: {stats['welcome_groups']}\n"
        f"🛡 Anti-Spam Enabled Groups: {stats['antispam_groups']}\n\n"
        f"🔗 Start Buttons: {stats['start_buttons']}"
    )


# ==========================================
# BOT STATS COMMAND
# ==========================================

async def botstats_command(update, context):

    stats = get_bot_statistics()

    total_filters = (
        stats["text_filters"]
        + stats["button_filters"]
        + stats["media_filters"]
    )

    await update.effective_message.reply_text(
        "🤖 TEACH GURU FILTER BOT\n\n"
        "📊 BOT OVERVIEW\n\n"
        f"👥 Groups: {stats['groups']}\n"
        f"📦 Total Filters: {total_filters}\n"
        f"👋 Welcome Enabled: {stats['welcome_groups']}\n"
        f"🛡 Anti-Spam Enabled: {stats['antispam_groups']}"
    )
    # ==========================================
# VERSION 1 - PART 13/15
# CLONE GROUP DATA
# ==========================================

async def clone_group(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user

    if not user:
        return

    # Source group ID required
    if not context.args:

        await update.effective_message.reply_text(
            "❌ Usage:\n"
            "/clone SOURCE_GROUP_ID\n\n"
            "Example:\n"
            "/clone -1001234567890"
        )
        return

    try:
        source_chat_id = int(context.args[0])

    except ValueError:

        await update.effective_message.reply_text(
            "❌ Invalid source group ID."
        )
        return

    # Destination group
    destination_chat_id = await get_managed_group(
        update,
        context
    )

    if not destination_chat_id:
        return

    if source_chat_id == destination_chat_id:

        await update.effective_message.reply_text(
            "❌ Source and destination groups cannot be same."
        )
        return

    # Check source group admin permission
    if not await is_admin(
        source_chat_id,
        user.id,
        context
    ):

        await update.effective_message.reply_text(
            "❌ You must be an admin in the source group too."
        )
        return

    # Check bot admin in source group
    if not await is_bot_admin(
        source_chat_id,
        context
    ):

        await update.effective_message.reply_text(
            "❌ Bot must be admin in the source group."
        )
        return

    # Check bot admin in destination group
    if not await is_bot_admin(
        destination_chat_id,
        context
    ):

        await update.effective_message.reply_text(
            "❌ Bot must be admin in the destination group."
        )
        return

    try:

        with db() as conn:

            # Copy text filters
            conn.execute(
                """
                INSERT OR REPLACE INTO filters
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

            # Copy button and mic filters
            conn.execute(
                """
                INSERT OR REPLACE INTO button_filters
                (chat_id, keyword, reply, button_text, button_url)

                SELECT ?, keyword, reply, button_text, button_url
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
                INSERT OR REPLACE INTO media_filters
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

            # Copy group settings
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
                    INSERT OR REPLACE INTO settings
                    (
                        chat_id,
                        welcome,
                        antispam,
                        auto_filter,
                        welcome_enabled,
                        welcome_mode
                    )

                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        destination_chat_id,
                        source_settings["welcome"],
                        source_settings["antispam"],
                        source_settings["auto_filter"],
                        source_settings["welcome_enabled"],
                        source_settings["welcome_mode"]
                    )
                )

        await update.effective_message.reply_text(
            "✅ GROUP CLONED SUCCESSFULLY!\n\n"
            f"Source ID: `{source_chat_id}`\n"
            f"Destination ID: `{destination_chat_id}`\n\n"
            "Copied:\n"
            "• Text Filters\n"
            "• Button Filters\n"
            "• Mic Filters\n"
            "• Media Filters\n"
            "• Welcome Settings\n"
            "• Auto Filter Settings\n"
            "• Anti-Spam Settings",
            parse_mode="Markdown"
        )

    except Exception as e:

        logger.exception("Clone group error")

        await update.effective_message.reply_text(
            "❌ Clone failed. Please check the group permissions "
            "and try again."
        )
        # ==========================================
# VERSION 1 - PART 14/15
# HELP, GUIDE, BROADCAST & PANEL
# ==========================================


# ==========================================
# HELP COMMAND
# ==========================================

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = (
        "📚 TEACH GURU FILTER BOT - HELP\n\n"

        "👤 GENERAL COMMANDS\n"
        "/start - Start the bot\n"
        "/help - Show help menu\n"
        "/guide - Full usage guide\n"
        "/panel - Open dashboard\n\n"

        "🔎 TEXT FILTERS\n"
        "/add keyword reply - Add filter\n"
        "/del keyword - Delete filter\n"
        "/filters - List filters\n\n"

        "🔘 BUTTON FILTERS\n"
        "/addbutton keyword | reply | button text | url\n"
        "/delbutton keyword\n"
        "/editbutton keyword | reply | button text | url\n\n"

        "🎤 MIC FILTERS\n"
        "/addmic keyword | reply | button text | url\n"
        "/delmic keyword\n\n"

        "📁 MEDIA FILTERS\n"
        "/addmedia type | reply\n"
        "/delmedia type\n"
        "/medialist - List media filters\n\n"

        "⚙️ GROUP SETTINGS\n"
        "/auto on - Enable auto filter\n"
        "/auto off - Disable auto filter\n"
        "/antispam on - Enable anti-spam\n"
        "/antispam off - Disable anti-spam\n"
        "/settings - View group settings\n\n"

        "👋 WELCOME SETTINGS\n"
        "/welcome Your welcome message\n"
        "/welcomedel - Delete welcome message\n"
        "/welcomesettings - Welcome settings\n\n"

        "👑 OWNER COMMANDS\n"
        "/setstart - Set bot start message\n"
        "/addstartbutton Text | URL\n"
        "/delstartbutton ID\n"
        "/startbuttons\n"
        "/movestartbutton ID POSITION\n"
        "/stats - Private bot statistics\n"
        "/botstats - Public statistics\n"
        "/broadcast Message\n\n"

        "🔄 GROUP CLONE\n"
        "/clone SOURCE_GROUP_ID\n"
        "/registergroup - Register current group\n\n"

        "Need help? Use /guide"
    )

    await update.effective_message.reply_text(message)


# ==========================================
# GUIDE COMMAND
# ==========================================

async def guide_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = (
        "📖 TEACH GURU FILTER BOT - GUIDE\n\n"

        "1️⃣ REGISTER YOUR GROUP\n"
        "• Add the bot to your group.\n"
        "• Make the bot an administrator.\n"
        "• Run /registergroup inside the group.\n\n"

        "2️⃣ OPEN DASHBOARD\n"
        "• Open the bot's private chat.\n"
        "• Send /panel.\n"
        "• Select your registered group.\n\n"

        "3️⃣ ADD TEXT FILTER\n"
        "Example:\n"
        "/add hello Hello! Welcome.\n\n"

        "4️⃣ ADD BUTTON FILTER\n"
        "Format:\n"
        "/addbutton keyword | reply | button text | URL\n\n"

        "5️⃣ ADD MEDIA FILTER\n"
        "Example:\n"
        "/addmedia photo | Thanks for sharing!\n\n"

        "6️⃣ SET WELCOME MESSAGE\n"
        "Example:\n"
        "/welcome Welcome {name} to {group}!\n\n"

        "Available variables:\n"
        "{name} - Member name\n"
        "{username} - Telegram username\n"
        "{group} - Group name\n\n"

        "7️⃣ ENABLE AUTO FILTER\n"
        "/auto on\n\n"

        "8️⃣ ENABLE ANTI-SPAM\n"
        "/antispam on\n\n"

        "9️⃣ CLONE GROUP DATA\n"
        "Select destination group, then use:\n"
        "/clone SOURCE_GROUP_ID\n\n"

        "⚠️ IMPORTANT\n"
        "• You must be a group admin.\n"
        "• Bot must be an administrator.\n"
        "• Anonymous admin commands may not work.\n"
        "• Telegram inline buttons do not support custom "
        "background colours."
    )

    await update.effective_message.reply_text(message)


# ==========================================
# BROADCAST COMMAND
# OWNER ONLY
# ==========================================

async def broadcast_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Only bot owner can use broadcast."
        )
        return

    if not context.args:

        await update.effective_message.reply_text(
            "Usage:\n/broadcast Your message"
        )
        return

    broadcast_text = " ".join(context.args)

    with db() as conn:

        groups = conn.execute(
            """
            SELECT chat_id
            FROM chats
            """
        ).fetchall()

    if not groups:

        await update.effective_message.reply_text(
            "❌ No registered groups found."
        )
        return

    success = 0
    failed = 0

    status_message = await update.effective_message.reply_text(
        "📢 Broadcast started..."
    )

    for group in groups:

        chat_id = group["chat_id"]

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
        f"📊 Total Groups: {len(groups)}"
    )


# ==========================================
# PANEL COMMAND
# ==========================================

async def panel_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if update.effective_chat.type != ChatType.PRIVATE:

        await update.effective_message.reply_text(
            "📩 Please open the bot in private chat "
            "to use the dashboard."
        )
        return

    await show_dashboard(
        update,
        context
    )
    # ==========================================
# VERSION 1 - PART 15/15
# HANDLERS, ERROR HANDLER & MAIN
# ==========================================


# ==========================================
# ERROR HANDLER
# ==========================================

async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE
):

    logger.exception(
        "Telegram bot error:",
        exc_info=context.error
    )


# ==========================================
# MAIN FUNCTION
# ==========================================

def main():

    if not TOKEN:

        raise SystemExit(
            "ERROR: BOT_TOKEN environment variable is missing!"
        )

    # Initialize database
    setup_db()

    # Build application
    application = (
        Application.builder()
        .token(TOKEN)
        .build()
    )

    # ======================================
    # GENERAL COMMANDS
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
        CommandHandler("panel", panel_command)
    )

    application.add_handler(
        CommandHandler("registergroup", register_group)
    )

    # ======================================
    # TEXT FILTER COMMANDS
    # ======================================

    application.add_handler(
        CommandHandler("add", add_filter)
    )

    application.add_handler(
        CommandHandler("del", delete_filter)
    )

    application.add_handler(
        CommandHandler("filters", list_filters)
    )

    # ======================================
    # BUTTON FILTER COMMANDS
    # ======================================

    application.add_handler(
        CommandHandler("addbutton", add_button_filter)
    )

    application.add_handler(
        CommandHandler("delbutton", delete_button_filter)
    )

    application.add_handler(
        CommandHandler("editbutton", edit_button_filter)
    )

    # ======================================
    # MIC FILTER COMMANDS
    # ======================================

    application.add_handler(
        CommandHandler("addmic", add_mic_filter)
    )

    application.add_handler(
        CommandHandler("delmic", delete_mic_filter)
    )

    # ======================================
    # MEDIA FILTER COMMANDS
    # ======================================

    application.add_handler(
        CommandHandler("addmedia", add_media_filter)
    )

    application.add_handler(
        CommandHandler("delmedia", delete_media_filter)
    )

    application.add_handler(
        CommandHandler("medialist", list_media_filters)
    )

    # ======================================
    # WELCOME COMMANDS
    # ======================================

    application.add_handler(
        CommandHandler("welcome", set_welcome)
    )

    application.add_handler(
        CommandHandler("welcomedel", delete_welcome)
    )

    application.add_handler(
        CommandHandler("welcomesettings", welcome_settings)
    )

    # ======================================
    # GROUP SETTINGS
    # ======================================

    application.add_handler(
        CommandHandler("auto", auto_filter_command)
    )

    application.add_handler(
        CommandHandler("antispam", antispam_command)
    )

    application.add_handler(
        CommandHandler("settings", settings_command)
    )

    # ======================================
    # START MESSAGE & BUTTONS
    # ======================================

    application.add_handler(
        CommandHandler("setstart", set_start_message)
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

    # ======================================
    # STATISTICS
    # ======================================

    application.add_handler(
        CommandHandler("stats", stats_command)
    )

    application.add_handler(
        CommandHandler("botstats", botstats_command)
    )

    # ======================================
    # CLONE & BROADCAST
    # ======================================

    application.add_handler(
        CommandHandler("clone", clone_group)
    )

    application.add_handler(
        CommandHandler("broadcast", broadcast_command)
    )

    # ======================================
    # CALLBACK HANDLERS
    # ======================================

    application.add_handler(
        CallbackQueryHandler(
            select_group_callback,
            pattern=r"^select_group:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            refresh_groups_callback,
            pattern=r"^refresh_groups$"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            dashboard_callback,
            pattern=r"^dashboard:"
        )
    )

    application.add_handler(
        CallbackQueryHandler(
            welcome_callback,
            pattern=r"^welcome:"
        )
    )

    # ======================================
    # TRACK GROUPS
    # Run before other message handlers
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ALL,
            track_chat
        ),
        group=-1
    )

    # ======================================
    # NEW MEMBER WELCOME
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome_new_member
        ),
        group=0
    )

    # ======================================
    # ANTI-SPAM HANDLER
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            antispam_message
        ),
        group=1
    )

    # ======================================
    # AUTO FILTER HANDLER
    # ======================================

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            auto_filter_message
        ),
        group=2
    )

    # ======================================
    # ERROR HANDLER
    # ======================================

    application.add_error_handler(
        error_handler
    )

    # ======================================
    # START BOT
    # ======================================

    logger.info(
        "%s is starting...",
        BOT_NAME
    )

    application.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == "__main__":
    main()
