
import os
import sqlite3
import time
import logging

from collections import defaultdict, deque

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from telegram.constants import ChatType, ChatMemberStatus

from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)

# ==============================
# BOT CONFIGURATION
# ==============================

TOKEN = os.getenv("BOT_TOKEN")

# নিজের Telegram User ID বসাবে
OWNER_ID = 123456789

DB_NAME = "filters.db"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

logger = logging.getLogger(__name__)

spam_tracker = defaultdict(deque)


# ==============================
# DATABASE CONNECTION
# ==============================

def db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


# ==============================
# DATABASE TABLES
# ==============================

def setup_db():

    conn = db()
    cur = conn.cursor()

    # Text Filters
    cur.execute("""
        CREATE TABLE IF NOT EXISTS filters (
            chat_id INTEGER,
            keyword TEXT,
            reply TEXT,
            PRIMARY KEY (chat_id, keyword)
        )
    """)

    # Button Filters
    cur.execute("""
        CREATE TABLE IF NOT EXISTS button_filters (
            chat_id INTEGER,
            keyword TEXT,
            reply TEXT,
            button_text TEXT,
            button_url TEXT,
            PRIMARY KEY (chat_id, keyword)
        )
    """)

    # Media Filters
    cur.execute("""
        CREATE TABLE IF NOT EXISTS media_filters (
            chat_id INTEGER,
            media_type TEXT,
            reply TEXT,
            PRIMARY KEY (chat_id, media_type)
        )
    """)

    # Group Settings
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            chat_id INTEGER PRIMARY KEY,
            welcome TEXT DEFAULT '',
            antispam INTEGER DEFAULT 0,
            auto_filter INTEGER DEFAULT 1
        )
    """)

    # Bot Configuration
    cur.execute("""
        CREATE TABLE IF NOT EXISTS bot_config (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # Start Buttons
    cur.execute("""
        CREATE TABLE IF NOT EXISTS start_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            button_text TEXT,
            button_url TEXT,
            position INTEGER DEFAULT 0
        )
    """)

    # Known Groups
    cur.execute("""
        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY,
            chat_type TEXT,
            title TEXT
        )
    """)

    # Selected Group for Each User
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_group_selection (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER
        )
    """)

    conn.commit()
    conn.close()


# ==============================
# DEFAULT GROUP SETTINGS
# ==============================

def get_settings(chat_id):

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM settings WHERE chat_id=?",
        (chat_id,)
    )

    result = cur.fetchone()

    if not result:
        cur.execute("""
            INSERT OR IGNORE INTO settings
            (chat_id, welcome, antispam, auto_filter)
            VALUES (?, '', 0, 1)
        """, (chat_id,))

        conn.commit()

        cur.execute(
            "SELECT * FROM settings WHERE chat_id=?",
            (chat_id,)
        )

        result = cur.fetchone()

    conn.close()

    return result
# ==============================
# OWNER CHECK
# ==============================

def is_owner(update: Update):

    user = update.effective_user

    if not user:
        return False

    return user.id == OWNER_ID


# ==============================
# GROUP TRACKING
# ==============================

async def track_chat(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat

    if not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    title = chat.title or "Unknown Group"

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR REPLACE INTO chats
        (chat_id, chat_type, title)
        VALUES (?, ?, ?)
    """, (
        chat.id,
        chat.type,
        title
    ))

    conn.commit()
    conn.close()


# ==============================
# CHECK USER ADMIN
# ==============================

async def is_admin(
    chat_id: int,
    user_id: int,
    context: ContextTypes.DEFAULT_TYPE
):

    try:

        member = await context.bot.get_chat_member(
            chat_id,
            user_id
        )

        return member.status in (
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER
        )

    except Exception as e:

        logger.warning(
            "Admin check failed: %s",
            e
        )

        return False


# ==============================
# CHECK BOT ADMIN
# ==============================

async def is_bot_admin(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE
):

    try:

        bot_id = context.bot.id

        member = await context.bot.get_chat_member(
            chat_id,
            bot_id
        )

        return member.status in (
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER
        )

    except Exception as e:

        logger.warning(
            "Bot admin check failed: %s",
            e
        )

        return False


# ==============================
# GET USER MANAGED GROUPS
# ==============================

async def get_user_groups(
    user_id: int,
    context: ContextTypes.DEFAULT_TYPE
):

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT chat_id, title
        FROM chats
        ORDER BY title COLLATE NOCASE
    """)

    groups = cur.fetchall()
    conn.close()

    allowed_groups = []

    for group in groups:

        chat_id = group["chat_id"]
        title = group["title"]

        # Bot must be admin
        bot_admin = await is_bot_admin(
            chat_id,
            context
        )

        if not bot_admin:
            continue

        # User must also be admin
        user_admin = await is_admin(
            chat_id,
            user_id,
            context
        )

        if not user_admin:
            continue

        allowed_groups.append({
            "chat_id": chat_id,
            "title": title
        })

    return allowed_groups


# ==============================
# SAVE SELECTED GROUP
# ==============================

def save_selected_group(
    user_id: int,
    chat_id: int
):

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR REPLACE INTO user_group_selection
        (user_id, chat_id)
        VALUES (?, ?)
    """, (
        user_id,
        chat_id
    ))

    conn.commit()
    conn.close()


# ==============================
# GET SELECTED GROUP
# ==============================

def get_selected_group(user_id: int):

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT chat_id
        FROM user_group_selection
        WHERE user_id=?
    """, (user_id,))

    result = cur.fetchone()

    conn.close()

    if result:
        return result["chat_id"]

    return None


# ==============================
# CLEAR SELECTED GROUP
# ==============================

def clear_selected_group(user_id: int):

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        DELETE FROM user_group_selection
        WHERE user_id=?
    """, (user_id,))

    conn.commit()
    conn.close()


# ==============================
# GET MANAGED GROUP
# ==============================

async def get_managed_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat
    user = update.effective_user

    if not chat or not user:
        return None

    # Group command: use current group
    if chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):

        if is_owner(update):
            return chat.id

        if await is_admin(
            chat.id,
            user.id,
            context
        ):
            return chat.id

        return None

    # Private command: use selected group
    if chat.type == ChatType.PRIVATE:

        selected_id = get_selected_group(
            user.id
        )

        if not selected_id:
            return None

        # Verify permissions again
        if not await is_bot_admin(
            selected_id,
            context
        ):
            return None

        if not await is_admin(
            selected_id,
            user.id,
            context
        ):
            return None

        return selected_id

    return None


# ==============================
# REGISTER GROUP COMMAND
# ==============================

async def register_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat
    user = update.effective_user

    if not chat or chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):

        await update.effective_message.reply_text(
            "এই Command গ্রুপের ভিতরে ব্যবহার করো।"
        )

        return

    if not user or not await is_admin(
        chat.id,
        user.id,
        context
    ):

        await update.effective_message.reply_text(
            "শুধু Group Admin এই Command ব্যবহার করতে পারবে।"
        )

        return

    if not await is_bot_admin(
        chat.id,
        context
    ):

        await update.effective_message.reply_text(
            "প্রথমে বটকে Group Admin করো।"
        )

        return

    await track_chat(update, context)

    await update.effective_message.reply_text(
        "✅ এই Group সফলভাবে Register হয়েছে।\n\n"
        "এখন Private Chat-এ /start দিয়ে Group Select করো।"
    )
# ==============================
# GROUP SELECTION KEYBOARD
# ==============================

def group_selection_keyboard(groups):

    keyboard = []

    for group in groups:

        chat_id = group["chat_id"]
        title = group["title"]

        keyboard.append([
            InlineKeyboardButton(
                f"🔵 {title}",
                callback_data=f"select_group:{chat_id}"
            )
        ])

    return InlineKeyboardMarkup(keyboard)


# ==============================
# MAIN DASHBOARD KEYBOARD
# ==============================

def dashboard_keyboard():

    keyboard = [

        [
            InlineKeyboardButton(
                "📝 Text Filters",
                callback_data="dashboard:text"
            ),
            InlineKeyboardButton(
                "🔘 Button Filters",
                callback_data="dashboard:button"
            )
        ],

        [
            InlineKeyboardButton(
                "🎤 Mic Filters",
                callback_data="dashboard:mic"
            ),
            InlineKeyboardButton(
                "📁 Media Filters",
                callback_data="dashboard:media"
            )
        ],

        [
            InlineKeyboardButton(
                "➕ Add Filter",
                callback_data="dashboard:add"
            ),
            InlineKeyboardButton(
                "🗑 Delete Filter",
                callback_data="dashboard:delete"
            )
        ],

        [
            InlineKeyboardButton(
                "⚙️ Auto Filter",
                callback_data="dashboard:auto"
            ),
            InlineKeyboardButton(
                "🛡 Anti-Spam",
                callback_data="dashboard:antispam"
            )
        ],

        [
            InlineKeyboardButton(
                "👋 Welcome Settings",
                callback_data="dashboard:welcome"
            )
        ],

        [
            InlineKeyboardButton(
                "📊 Group Stats",
                callback_data="dashboard:stats"
            )
        ],

        [
            InlineKeyboardButton(
                "🔄 Switch Group",
                callback_data="dashboard:switch"
            )
        ]

    ]

    return InlineKeyboardMarkup(keyboard)


# ==============================
# SHOW GROUP LIST
# ==============================

async def show_group_list(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    user = update.effective_user

    groups = await get_user_groups(
        user.id,
        context
    )

    if not groups:

        await update.effective_message.reply_text(
            "❌ কোনো Manageable Group পাওয়া যায়নি।\n\n"
            "যে Group-এ তুমি Admin এবং Bot-ও Admin, "
            "সেই Group-এ /registergroup ব্যবহার করো।"
        )

        return

    text = (
        "👋 Welcome to Teach Guru Filter Bot!\n\n"
        "তোমার Manageable Group Select করো:\n\n"
        "👇 নিচের Button-এ Click করো।"
    )

    await update.effective_message.reply_text(
        text,
        reply_markup=group_selection_keyboard(groups)
    )


# ==============================
# SHOW DASHBOARD
# ==============================

async def show_dashboard(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    chat_id=None
):

    user = update.effective_user

    if not user:
        return

    if chat_id is None:
        chat_id = get_selected_group(user.id)

    if not chat_id:

        await update.effective_message.reply_text(
            "❌ আগে একটি Group Select করো।"
        )

        return

    # Verify permissions
    if not await is_bot_admin(
        chat_id,
        context
    ):

        await update.effective_message.reply_text(
            "❌ Bot আর এই Group-এর Admin নেই।"
        )

        return

    if not await is_admin(
        chat_id,
        user.id,
        context
    ):

        await update.effective_message.reply_text(
            "❌ তুমি এই Group-এর Admin নও।"
        )

        return

    try:

        group = await context.bot.get_chat(chat_id)
        group_name = group.title or "Unknown Group"

    except Exception:

        group_name = "Unknown Group"

    settings = get_settings(chat_id)

    auto_status = (
        "🟢 ON" if settings["auto_filter"] else "🔴 OFF"
    )

    spam_status = (
        "🟢 ON" if settings["antispam"] else "🔴 OFF"
    )

    text = (
        "⚙️ TEACH GURU FILTER BOT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"📌 Selected Group: {group_name}\n"
        f"🆔 Group ID: {chat_id}\n\n"
        f"🔍 Auto Filter: {auto_status}\n"
        f"🛡 Anti-Spam: {spam_status}\n\n"
        "নিচের Menu থেকে Feature Select করো।"
    )

    await context.bot.send_message(
        chat_id=user.id,
        text=text,
        reply_markup=dashboard_keyboard()
    )


# ==============================
# START COMMAND
# ==============================

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat

    if not chat:
        return

    # Private Chat
    if chat.type == ChatType.PRIVATE:

        await show_group_list(
            update,
            context
        )

        return

    # Group Chat
    await track_chat(
        update,
        context
    )

    await update.effective_message.reply_text(
        "👋 Teach Guru Filter Bot Active!\n\n"
        "Private Chat-এ /start দিয়ে "
        "Group Management Dashboard ব্যবহার করো।"
    )


# ==============================
# GROUP SELECTION CALLBACK
# ==============================

async def select_group_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    query = update.callback_query

    await query.answer()

    user = query.from_user

    try:

        chat_id = int(
            query.data.split(":", 1)[1]
        )

    except (ValueError, IndexError):

        await query.edit_message_text(
            "❌ Invalid Group Selection."
        )

        return

    # Verify bot permission
    if not await is_bot_admin(
        chat_id,
        context
    ):

        await query.edit_message_text(
            "❌ Bot এই Group-এর Admin নেই।"
        )

        return

    # Verify user permission
    if not await is_admin(
        chat_id,
        user.id,
        context
    ):

        await query.edit_message_text(
            "❌ তুমি এই Group-এর Admin নও।"
        )

        return

    # Save selection
    save_selected_group(
        user.id,
        chat_id
    )

    await query.edit_message_text(
        "✅ Group Successfully Selected!\n\n"
        "তোমার Dashboard তৈরি হচ্ছে..."
    )

    await show_dashboard(
        update,
        context,
        chat_id
    )


# ==============================
# DASHBOARD CALLBACK ROUTER
# ==============================

async def dashboard_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    query = update.callback_query

    await query.answer()

    user = query.from_user

    chat_id = get_selected_group(
        user.id
    )

    if not chat_id:

        await query.message.reply_text(
            "❌ আগে Group Select করো।"
        )

        return

    # Permission check
    if not await is_bot_admin(
        chat_id,
        context
    ):

        await query.message.reply_text(
            "❌ Bot আর Group Admin নেই।"
        )

        return

    if not await is_admin(
        chat_id,
        user.id,
        context
    ):

        await query.message.reply_text(
            "❌ তোমার Admin Permission নেই।"
        )

        return

    action = query.data.split(":", 1)[1]

    # Add Filter
    if action == "add":

        await query.message.reply_text(
            "➕ ADD FILTER\n\n"
            "Text Filter:\n"
            "/add keyword | reply\n\n"
            "Button Filter:\n"
            "/addbutton keyword | reply | button text | URL\n\n"
            "Media Filter:\n"
            "/addmedia photo | reply\n\n"
            "Mic Filter-এর জন্য পরের Dashboard Feature ব্যবহার করো।"
        )

    # Delete Filter
    elif action == "delete":

        await query.message.reply_text(
            "🗑 Filter Delete করতে ব্যবহার করো:\n\n"
            "/del keyword"
        )

    # Switch Group
    elif action == "switch":

        groups = await get_user_groups(
            user.id,
            context
        )

        if not groups:

            await query.message.reply_text(
                "❌ কোনো Group পাওয়া যায়নি।"
            )

            return

        await query.message.reply_text(
            "🔄 অন্য Group Select করো:",
            reply_markup=group_selection_keyboard(groups)
        )

    # Filter Menus
    elif action in (
        "text",
        "button",
        "mic",
        "media"
    ):

        await query.message.reply_text(
            f"📂 {action.upper()} FILTERS\n\n"
            "Filter List দেখতে /filters ব্যবহার করো।"
        )

    # Auto Filter
    elif action == "auto":

        settings = get_settings(chat_id)

        status = (
            "OFF" if settings["auto_filter"] else "ON"
        )

        await query.message.reply_text(
            f"বর্তমান Auto Filter: {settings['auto_filter']}\n\n"
            f"পরিবর্তন করতে ব্যবহার করো:\n/auto {status.lower()}"
        )

    # Anti Spam
    elif action == "antispam":

        settings = get_settings(chat_id)

        status = (
            "OFF" if settings["antispam"] else "ON"
        )

        await query.message.reply_text(
            f"বর্তমান Anti-Spam: {settings['antispam']}\n\n"
            f"পরিবর্তন করতে ব্যবহার করো:\n/antispam {status.lower()}"
        )

    # Welcome
    elif action == "welcome":

        await query.message.reply_text(
            "👋 Welcome Message সেট করতে:\n\n"
            "/welcome তোমার Welcome Message"
        )

    # Stats
    elif action == "stats":

        conn = db()
        cur = conn.cursor()

        cur.execute(
            "SELECT COUNT(*) FROM filters WHERE chat_id=?",
            (chat_id,)
        )
        text_count = cur.fetchone()[0]

        cur.execute(
            "SELECT COUNT(*) FROM button_filters WHERE chat_id=?",
            (chat_id,)
        )
        button_count = cur.fetchone()[0]

        cur.execute(
            "SELECT COUNT(*) FROM media_filters WHERE chat_id=?",
            (chat_id,)
        )
        media_count = cur.fetchone()[0]

        conn.close()

        await query.message.reply_text(
            "📊 GROUP STATISTICS\n\n"
            f"📝 Text Filters: {text_count}\n"
            f"🔘 Button Filters: {button_count}\n"
            f"📁 Media Filters: {media_count}\n"
            f"📦 Total Filters: {text_count + button_count + media_count}"
        )
# ==============================
# CHECK GROUP PERMISSION
# ==============================

async def require_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await get_managed_group(
        update,
        context
    )

    if not chat_id:

        await update.effective_message.reply_text(
            "❌ Group Select করো অথবা Admin Permission Check করো.\n\n"
            "Private Chat-এ /start দিয়ে Group Select করো।"
        )

        return None

    return chat_id


# ==============================
# ADD TEXT FILTER
# ==============================

async def add_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message

    if not context.args:

        await message.reply_text(
            "❌ সঠিক Format:\n\n"
            "/add keyword | reply\n\n"
            "Example:\n"
            "/add hello | Hello! Welcome to our group."
        )

        return

    raw_text = message.text.split(None, 1)[1]

    if "|" not in raw_text:

        await message.reply_text(
            "❌ Keyword এবং Reply-এর মাঝে | ব্যবহার করো।"
        )

        return

    keyword, reply = raw_text.split("|", 1)

    keyword = keyword.strip().lower()
    reply = reply.strip()

    if not keyword or not reply:

        await message.reply_text(
            "❌ Keyword এবং Reply দুটোই দিতে হবে।"
        )

        return

    conn = db()
    cur = conn.cursor()

    try:

        cur.execute("""
            INSERT OR REPLACE INTO filters
            (chat_id, keyword, reply)
            VALUES (?, ?, ?)
        """, (
            chat_id,
            keyword,
            reply
        ))

        conn.commit()

        await message.reply_text(
            "✅ TEXT FILTER ADDED!\n\n"
            f"🔑 Keyword: {keyword}\n"
            f"💬 Reply: {reply}"
        )

    except Exception as e:

        logger.error("Add filter error: %s", e)

        await message.reply_text(
            "❌ Filter Add করা যায়নি।"
        )

    finally:

        conn.close()


# ==============================
# DELETE TEXT FILTER
# ==============================

async def delete_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n/del keyword"
        )

        return

    keyword = " ".join(
        context.args
    ).strip().lower()

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        DELETE FROM filters
        WHERE chat_id=? AND keyword=?
    """, (
        chat_id,
        keyword
    ))

    deleted = cur.rowcount

    conn.commit()
    conn.close()

    if deleted:

        await update.effective_message.reply_text(
            f"🗑 Filter Deleted!\n\n🔑 Keyword: {keyword}"
        )

    else:

        await update.effective_message.reply_text(
            "❌ এই Keyword-এর কোনো Text Filter পাওয়া যায়নি।"
        )


# ==============================
# LIST ALL FILTERS
# ==============================

async def list_filters(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT keyword, reply
        FROM filters
        WHERE chat_id=?
        ORDER BY keyword COLLATE NOCASE
    """, (chat_id,))

    text_filters = cur.fetchall()

    cur.execute("""
        SELECT keyword, reply, button_text, button_url
        FROM button_filters
        WHERE chat_id=?
        ORDER BY keyword COLLATE NOCASE
    """, (chat_id,))

    button_filters = cur.fetchall()

    cur.execute("""
        SELECT media_type, reply
        FROM media_filters
        WHERE chat_id=?
        ORDER BY media_type COLLATE NOCASE
    """, (chat_id,))

    media_filters = cur.fetchall()

    conn.close()

    if not text_filters and not button_filters and not media_filters:

        await update.effective_message.reply_text(
            "📂 এই Group-এ এখনো কোনো Filter নেই।"
        )

        return

    lines = [
        "📂 GROUP FILTER LIST",
        "━━━━━━━━━━━━━━━━━━"
    ]

    if text_filters:

        lines.append("\n📝 TEXT FILTERS")

        for item in text_filters:

            lines.append(
                f"• {item['keyword']}"
            )

    if button_filters:

        lines.append("\n🔘 BUTTON FILTERS")

        for item in button_filters:

            lines.append(
                f"• {item['keyword']}"
            )

    if media_filters:

        lines.append("\n📁 MEDIA FILTERS")

        for item in media_filters:

            lines.append(
                f"• {item['media_type']}"
            )

    result = "\n".join(lines)

    # Telegram message length protection
    if len(result) > 4000:

        result = result[:3900] + "\n\n...More filters exist."

    await update.effective_message.reply_text(
        result
    )


# ==============================
# EDIT TEXT FILTER
# ==============================

async def edit_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/edit old_keyword | new_reply"
        )

        return

    raw_text = update.effective_message.text.split(
        None, 1
    )[1]

    if "|" not in raw_text:

        await update.effective_message.reply_text(
            "❌ Keyword এবং নতুন Reply-এর মাঝে | দাও।"
        )

        return

    keyword, new_reply = raw_text.split("|", 1)

    keyword = keyword.strip().lower()
    new_reply = new_reply.strip()

    if not keyword or not new_reply:

        await update.effective_message.reply_text(
            "❌ সঠিক Keyword এবং Reply দাও।"
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        UPDATE filters
        SET reply=?
        WHERE chat_id=? AND keyword=?
    """, (
        new_reply,
        chat_id,
        keyword
    ))

    updated = cur.rowcount

    conn.commit()
    conn.close()

    if updated:

        await update.effective_message.reply_text(
            "✅ TEXT FILTER UPDATED!\n\n"
            f"🔑 Keyword: {keyword}\n"
            f"💬 New Reply: {new_reply}"
        )

    else:

        await update.effective_message.reply_text(
            "❌ এই Keyword-এর Filter পাওয়া যায়নি।"
        )
# ==============================
# ADD BUTTON FILTER
# ==============================

async def add_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message

    if not context.args:

        await message.reply_text(
            "❌ Format:\n\n"
            "/addbutton keyword | reply | button text | URL\n\n"
            "Example:\n"
            "/addbutton mic | HERE IS YOUR MIC 👇 | 🔵 CLICK HERE | https://t.me/example"
        )

        return

    raw = message.text.split(None, 1)[1]

    parts = [
        item.strip()
        for item in raw.split("|")
    ]

    if len(parts) != 4:

        await message.reply_text(
            "❌ চারটি অংশ দিতে হবে:\n"
            "Keyword | Reply | Button Text | URL"
        )

        return

    keyword, reply, button_text, button_url = parts

    if not all(parts):

        await message.reply_text(
            "❌ কোনো অংশ খালি রাখা যাবে না।"
        )

        return

    if not (
        button_url.startswith("https://")
        or button_url.startswith("http://")
    ):

        await message.reply_text(
            "❌ Button URL অবশ্যই http:// অথবা https:// দিয়ে শুরু হবে।"
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR REPLACE INTO button_filters
        (chat_id, keyword, reply, button_text, button_url)
        VALUES (?, ?, ?, ?, ?)
    """, (
        chat_id,
        keyword.lower(),
        reply,
        button_text,
        button_url
    ))

    conn.commit()
    conn.close()

    await message.reply_text(
        "✅ BUTTON FILTER ADDED!\n\n"
        f"🔑 Keyword: {keyword}\n"
        f"💬 Reply: {reply}\n"
        f"🔘 Button: {button_text}\n"
        f"🔗 URL: {button_url}"
    )


# ==============================
# EDIT BUTTON FILTER
# ==============================

async def edit_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/editbutton keyword | new reply | button text | URL"
        )

        return

    raw = update.effective_message.text.split(
        None, 1
    )[1]

    parts = [
        item.strip()
        for item in raw.split("|")
    ]

    if len(parts) != 4 or not all(parts):

        await update.effective_message.reply_text(
            "❌ Format:\n"
            "keyword | reply | button text | URL"
        )

        return

    keyword, reply, button_text, button_url = parts

    if not button_url.startswith(
        ("https://", "http://")
    ):

        await update.effective_message.reply_text(
            "❌ Invalid URL."
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        UPDATE button_filters
        SET reply=?, button_text=?, button_url=?
        WHERE chat_id=? AND keyword=?
    """, (
        reply,
        button_text,
        button_url,
        chat_id,
        keyword.lower()
    ))

    updated = cur.rowcount

    conn.commit()
    conn.close()

    if updated:

        await update.effective_message.reply_text(
            "✅ Button Filter Updated!"
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button Filter পাওয়া যায়নি।"
        )


# ==============================
# ADD MIC FILTER
# ==============================

async def add_mic_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/addmic keyword | reply | button text | URL\n\n"
            "Example:\n"
            "/addmic mic | HERE IS YOUR MIC 👇 | 🔵 CLICK HERE | https://t.me/example"
        )

        return

    raw = update.effective_message.text.split(
        None, 1
    )[1]

    parts = [
        item.strip()
        for item in raw.split("|")
    ]

    if len(parts) != 4 or not all(parts):

        await update.effective_message.reply_text(
            "❌ চারটি অংশ দিতে হবে:\n"
            "Keyword | Reply | Button Text | URL"
        )

        return

    keyword, reply, button_text, button_url = parts

    if not button_url.startswith(
        ("https://", "http://")
    ):

        await update.effective_message.reply_text(
            "❌ Invalid URL."
        )

        return

    conn = db()
    cur = conn.cursor()

    # Mic filter uses the button_filters table
    cur.execute("""
        INSERT OR REPLACE INTO button_filters
        (chat_id, keyword, reply, button_text, button_url)
        VALUES (?, ?, ?, ?, ?)
    """, (
        chat_id,
        keyword.lower(),
        reply,
        button_text,
        button_url
    ))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        "✅ MIC FILTER ADDED!\n\n"
        f"🎤 Keyword: {keyword}\n"
        f"💬 Reply: {reply}\n"
        f"🔘 Button: {button_text}"
    )


# ==============================
# DELETE BUTTON / MIC FILTER
# ==============================

async def delete_button_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n/delbutton keyword"
        )

        return

    keyword = " ".join(
        context.args
    ).strip().lower()

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        DELETE FROM button_filters
        WHERE chat_id=? AND keyword=?
    """, (
        chat_id,
        keyword
    ))

    deleted = cur.rowcount

    conn.commit()
    conn.close()

    if deleted:

        await update.effective_message.reply_text(
            f"🗑 Button/Mic Filter Deleted: {keyword}"
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button/Mic Filter পাওয়া যায়নি।"
        )


# ==============================
# SHOW BUTTON FILTERS
# ==============================

async def list_button_filters(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT keyword, button_text, button_url
        FROM button_filters
        WHERE chat_id=?
        ORDER BY keyword COLLATE NOCASE
    """, (chat_id,))

    rows = cur.fetchall()

    conn.close()

    if not rows:

        await update.effective_message.reply_text(
            "❌ কোনো Button/Mic Filter নেই।"
        )

        return

    text = "🔘 BUTTON & MIC FILTERS\n\n"

    for row in rows:

        text += (
            f"🔑 {row['keyword']}\n"
            f"🔘 {row['button_text']}\n"
            f"🔗 {row['button_url']}\n\n"
        )

    await update.effective_message.reply_text(
        text[:4000]
    )
# ==============================
# ADD MEDIA FILTER
# ==============================

async def add_media(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/addmedia photo | Reply Message\n"
            "/addmedia video | Reply Message\n"
            "/addmedia document | Reply Message\n"
            "/addmedia apk | Reply Message\n"
            "/addmedia pdf | Reply Message"
        )

        return

    raw = update.effective_message.text.split(
        None, 1
    )[1]

    if "|" not in raw:

        await update.effective_message.reply_text(
            "❌ Media Type এবং Reply-এর মাঝে | দাও।"
        )

        return

    media_type, reply = raw.split("|", 1)

    media_type = media_type.strip().lower()
    reply = reply.strip()

    allowed_types = [
        "photo",
        "video",
        "document",
        "apk",
        "pdf"
    ]

    if media_type not in allowed_types:

        await update.effective_message.reply_text(
            "❌ Supported Types:\n"
            "photo, video, document, apk, pdf"
        )

        return

    if not reply:

        await update.effective_message.reply_text(
            "❌ Reply Message খালি রাখা যাবে না।"
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR REPLACE INTO media_filters
        (chat_id, media_type, reply)
        VALUES (?, ?, ?)
    """, (
        chat_id,
        media_type,
        reply
    ))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        "✅ MEDIA FILTER ADDED!\n\n"
        f"📁 Type: {media_type}\n"
        f"💬 Reply: {reply}"
    )


# ==============================
# DELETE MEDIA FILTER
# ==============================

async def delete_media(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n/delmedia photo"
        )

        return

    media_type = " ".join(
        context.args
    ).strip().lower()

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        DELETE FROM media_filters
        WHERE chat_id=? AND media_type=?
    """, (
        chat_id,
        media_type
    ))

    deleted = cur.rowcount

    conn.commit()
    conn.close()

    if deleted:

        await update.effective_message.reply_text(
            f"🗑 Media Filter Deleted: {media_type}"
        )

    else:

        await update.effective_message.reply_text(
            "❌ Media Filter পাওয়া যায়নি।"
        )


# ==============================
# LIST MEDIA FILTERS
# ==============================

async def list_media(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT media_type, reply
        FROM media_filters
        WHERE chat_id=?
        ORDER BY media_type
    """, (chat_id,))

    rows = cur.fetchall()

    conn.close()

    if not rows:

        await update.effective_message.reply_text(
            "📁 কোনো Media Filter নেই।"
        )

        return

    text = "📁 MEDIA FILTER LIST\n\n"

    for row in rows:

        text += (
            f"📌 {row['media_type']}\n"
            f"💬 {row['reply']}\n\n"
        )

    await update.effective_message.reply_text(
        text[:4000]
    )


# ==============================
# AUTO FILTER ON / OFF
# ==============================

async def auto_control(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n/auto on\n/auto off"
        )

        return

    status = context.args[0].lower()

    if status not in ("on", "off"):

        await update.effective_message.reply_text(
            "❌ শুধু on অথবা off ব্যবহার করো।"
        )

        return

    value = 1 if status == "on" else 0

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR IGNORE INTO settings (chat_id)
        VALUES (?)
    """, (chat_id,))

    cur.execute("""
        UPDATE settings
        SET auto_filter=?
        WHERE chat_id=?
    """, (
        value,
        chat_id
    ))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        f"✅ Auto Filter Successfully {status.upper()}!"
    )


# ==============================
# ANTI SPAM ON / OFF
# ==============================

async def antispam(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n"
            "/antispam on\n"
            "/antispam off"
        )

        return

    status = context.args[0].lower()

    if status not in ("on", "off"):

        await update.effective_message.reply_text(
            "❌ শুধু on অথবা off ব্যবহার করো।"
        )

        return

    value = 1 if status == "on" else 0

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR IGNORE INTO settings (chat_id)
        VALUES (?)
    """, (chat_id,))

    cur.execute("""
        UPDATE settings
        SET antispam=?
        WHERE chat_id=?
    """, (
        value,
        chat_id
    ))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        f"🛡 Anti-Spam Successfully {status.upper()}!"
    )


# ==============================
# ANTI SPAM CHECK
# ==============================

async def anti_spam_check(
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

    # Ignore bot messages
    if user.is_bot:
        return

    # Do not punish admins
    if await is_admin(
        chat.id,
        user.id,
        context
    ):
        return

    settings = get_settings(chat.id)

    if not settings["antispam"]:
        return

    now = time.time()

    key = (chat.id, user.id)

    queue = spam_tracker[key]

    # Keep timestamps from last 5 seconds
    while queue and now - queue[0] > 5:
        queue.popleft()

    queue.append(now)

    # More than 5 messages in 5 seconds
    if len(queue) > 5:

        try:

            await message.delete()

        except Exception as e:

            logger.warning(
                "Spam delete failed: %s",
                e
            )

        queue.clear()

        try:

            await context.bot.send_message(
                chat_id=chat.id,
                text=(
                    f"⚠️ {user.mention_html()} "
                    "Please don't spam."
                ),
                parse_mode="HTML"
            )

        except Exception as e:

            logger.warning(
                "Spam warning failed: %s",
                e
            )


# ==============================
# SHOW GROUP SETTINGS
# ==============================

async def group_settings(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    settings = get_settings(chat_id)

    auto_status = (
        "🟢 ON" if settings["auto_filter"] else "🔴 OFF"
    )

    spam_status = (
        "🟢 ON" if settings["antispam"] else "🔴 OFF"
    )

    await update.effective_message.reply_text(
        "⚙️ GROUP SETTINGS\n\n"
        f"🔍 Auto Filter: {auto_status}\n"
        f"🛡 Anti-Spam: {spam_status}\n\n"
        "Commands:\n"
        "/auto on | /auto off\n"
        "/antispam on | /antispam off"
    )
# ==============================
# AUTO TEXT & BUTTON FILTER
# ==============================

async def auto_filter(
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

    if not message.text:
        return

    if message.text.startswith("/"):
        return

    settings = get_settings(chat.id)

    if not settings["auto_filter"]:
        return

    text = message.text.lower()

    conn = db()
    cur = conn.cursor()

    # Button filters first
    cur.execute("""
        SELECT keyword, reply, button_text, button_url
        FROM button_filters
        WHERE chat_id=?
    """, (chat.id,))

    button_rows = cur.fetchall()

    # Text filters
    cur.execute("""
        SELECT keyword, reply
        FROM filters
        WHERE chat_id=?
    """, (chat.id,))

    text_rows = cur.fetchall()

    conn.close()

    # Button filter match
    for row in button_rows:

        keyword = row["keyword"].lower()

        if keyword in text:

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
                reply_markup=keyboard,
                reply_to_message_id=message.message_id
            )

            return

    # Normal text filter match
    for row in text_rows:

        keyword = row["keyword"].lower()

        if keyword in text:

            await message.reply_text(
                row["reply"],
                reply_to_message_id=message.message_id
            )

            return


# ==============================
# DETECT MEDIA TYPE
# ==============================

def detect_media_type(message):

    if message.photo:
        return "photo"

    if message.video:
        return "video"

    if message.document:

        mime = (
            message.document.mime_type or ""
        ).lower()

        file_name = (
            message.document.file_name or ""
        ).lower()

        if (
            file_name.endswith(".apk")
            or mime == "application/vnd.android.package-archive"
        ):
            return "apk"

        if (
            file_name.endswith(".pdf")
            or mime == "application/pdf"
        ):
            return "pdf"

        return "document"

    return None


# ==============================
# AUTO MEDIA FILTER
# ==============================

async def auto_media(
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

    settings = get_settings(chat.id)

    if not settings["auto_filter"]:
        return

    media_type = detect_media_type(message)

    if not media_type:
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT reply
        FROM media_filters
        WHERE chat_id=? AND media_type=?
    """, (
        chat.id,
        media_type
    ))

    result = cur.fetchone()

    conn.close()

    if result:

        await message.reply_text(
            result["reply"],
            reply_to_message_id=message.message_id
        )


# ==============================
# SET WELCOME MESSAGE
# ==============================

async def set_welcome(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    message = update.effective_message

    if not context.args:

        await message.reply_text(
            "❌ Format:\n\n"
            "/welcome Welcome {name}!\n\n"
            "Available Variables:\n"
            "{name} - Member Name\n"
            "{username} - Username\n"
            "{id} - User ID\n"
            "{group} - Group Name"
        )

        return

    welcome_text = message.text.split(
        None,
        1
    )[1].strip()

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR IGNORE INTO settings (chat_id)
        VALUES (?)
    """, (chat_id,))

    cur.execute("""
        UPDATE settings
        SET welcome=?
        WHERE chat_id=?
    """, (
        welcome_text,
        chat_id
    ))

    conn.commit()
    conn.close()

    await message.reply_text(
        "✅ WELCOME MESSAGE SAVED!\n\n"
        f"{welcome_text}"
    )


# ==============================
# DISABLE WELCOME MESSAGE
# ==============================

async def disable_welcome(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        UPDATE settings
        SET welcome=''
        WHERE chat_id=?
    """, (chat_id,))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        "🔴 Welcome Message Disabled."
    )


# ==============================
# NEW MEMBER WELCOME
# ==============================

async def welcome_member(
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

    settings = get_settings(chat.id)

    welcome_text = settings["welcome"]

    if not welcome_text:
        return

    for member in new_members:

        if member.is_bot:
            continue

        username = (
            f"@{member.username}"
            if member.username
            else "No Username"
        )

        final_text = welcome_text

        final_text = final_text.replace(
            "{name}",
            member.full_name
        )

        final_text = final_text.replace(
            "{username}",
            username
        )

        final_text = final_text.replace(
            "{id}",
            str(member.id)
        )

        final_text = final_text.replace(
            "{group}",
            chat.title or "Group"
        )

        await message.reply_text(
            final_text
        )


# ==============================
# WELCOME SETTINGS VIEW
# ==============================

async def welcome_settings(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    settings = get_settings(chat_id)

    current = (
        settings["welcome"]
        if settings["welcome"]
        else "Welcome Message Disabled"
    )

    await update.effective_message.reply_text(
        "👋 WELCOME SETTINGS\n\n"
        f"Current Message:\n{current}\n\n"
        "Set:\n"
        "/welcome Hello {name}!\n\n"
        "Disable:\n"
        "/welcomedel"
    )
# ==============================
# USER PROFILE
# ==============================

async def profile(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    user = update.effective_user

    if not user:
        return

    selected_group = get_selected_group(
        user.id
    )

    if selected_group:

        try:
            group = await context.bot.get_chat(
                selected_group
            )
            group_name = group.title
        except Exception:
            group_name = "Unavailable"

    else:
        group_name = "Not Selected"

    username = (
        f"@{user.username}"
        if user.username
        else "Not Set"
    )

    text = (
        "👤 MY PROFILE\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"📝 Name: {user.full_name}\n"
        f"🆔 User ID: {user.id}\n"
        f"🔗 Username: {username}\n"
        f"🤖 Bot Owner: {'Yes' if is_owner(update) else 'No'}\n\n"
        f"📌 Selected Group: {group_name}"
    )

    await update.effective_message.reply_text(
        text
    )


# ==============================
# HELP COMMAND
# ==============================

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    text = (
        "📚 TEACH GURU FILTER BOT HELP\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        "🏠 BASIC COMMANDS\n"
        "/start - Start Bot\n"
        "/help - Help Menu\n"
        "/guide - Usage Guide\n"
        "/profile - My Profile\n"
        "/panel - Open Dashboard\n\n"

        "📝 TEXT FILTERS\n"
        "/add keyword | reply\n"
        "/del keyword\n"
        "/edit keyword | new reply\n"
        "/filters\n\n"

        "🔘 BUTTON FILTERS\n"
        "/addbutton keyword | reply | button | URL\n"
        "/editbutton keyword | reply | button | URL\n"
        "/delbutton keyword\n"
        "/buttonfilters\n\n"

        "🎤 MIC FILTERS\n"
        "/addmic keyword | reply | button | URL\n\n"

        "📁 MEDIA FILTERS\n"
        "/addmedia photo | reply\n"
        "/delmedia photo\n"
        "/medialist\n\n"

        "⚙️ GROUP SETTINGS\n"
        "/auto on\n"
        "/auto off\n"
        "/antispam on\n"
        "/antispam off\n"
        "/settings\n\n"

        "👋 WELCOME\n"
        "/welcome message\n"
        "/welcomedel\n"
        "/welcomesettings\n\n"

        "📊 OTHER\n"
        "/stats - Group Statistics\n"
        "/registergroup - Register Group"
    )

    await update.effective_message.reply_text(
        text
    )


# ==============================
# GUIDE COMMAND
# ==============================

async def guide(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    text = (
        "📖 HOW TO USE TEACH GURU FILTER BOT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        "STEP 1️⃣\n"
        "Add the bot to your Telegram Group.\n\n"

        "STEP 2️⃣\n"
        "Make the bot an Administrator.\n\n"

        "STEP 3️⃣\n"
        "Use /registergroup in that Group.\n\n"

        "STEP 4️⃣\n"
        "Open the bot's Private Chat and use /start.\n\n"

        "STEP 5️⃣\n"
        "Select your Group.\n\n"

        "STEP 6️⃣\n"
        "Open Dashboard and manage your filters.\n\n"

        "EXAMPLE:\n"
        "/add hello | Hello! Welcome.\n\n"

        "IMPORTANT:\n"
        "Disable Telegram privacy mode in BotFather "
        "if you want the bot to read ordinary group messages."
    )

    await update.effective_message.reply_text(
        text
    )


# ==============================
# OPEN DASHBOARD
# ==============================

async def panel(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat = update.effective_chat

    if not chat:
        return

    if chat.type == ChatType.PRIVATE:

        await show_dashboard(
            update,
            context
        )

        return

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    await update.effective_message.reply_text(
        "⚙️ GROUP ADMIN PANEL\n\n"
        "Manage your filters from the bot's Private Chat.\n\n"
        "Open bot and send /start."
    )


# ==============================
# GROUP STATISTICS
# ==============================

async def stats(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(
        update,
        context
    )

    if not chat_id:
        return

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT COUNT(*) FROM filters WHERE chat_id=?",
        (chat_id,)
    )
    text_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM button_filters WHERE chat_id=?",
        (chat_id,)
    )
    button_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM media_filters WHERE chat_id=?",
        (chat_id,)
    )
    media_count = cur.fetchone()[0]

    conn.close()

    total = (
        text_count +
        button_count +
        media_count
    )

    await update.effective_message.reply_text(
        "📊 GROUP STATISTICS\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"📝 Text Filters: {text_count}\n"
        f"🔘 Button/Mic Filters: {button_count}\n"
        f"📁 Media Filters: {media_count}\n\n"
        f"📦 Total Filters: {total}"
    )


# ==============================
# OWNER BOT STATISTICS
# ==============================

async def botstats(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ এই Command শুধু Bot Owner ব্যবহার করতে পারবে।"
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT COUNT(*) FROM chats"
    )
    group_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM filters"
    )
    text_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM button_filters"
    )
    button_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM media_filters"
    )
    media_count = cur.fetchone()[0]

    cur.execute(
        "SELECT COUNT(*) FROM settings WHERE antispam=1"
    )
    spam_groups = cur.fetchone()[0]

    conn.close()

    await update.effective_message.reply_text(
        "👑 BOT OWNER STATISTICS\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 Registered Groups: {group_count}\n"
        f"📝 Text Filters: {text_count}\n"
        f"🔘 Button Filters: {button_count}\n"
        f"📁 Media Filters: {media_count}\n"
        f"🛡 Anti-Spam Active Groups: {spam_groups}\n\n"
        "🤖 Teach Guru Filter Bot"
    )
# ==============================
# CLONE GROUP DATA
# ==============================

async def clone_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    user = update.effective_user

    if not user:
        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/clone SOURCE_GROUP_ID TARGET_GROUP_ID"
        )

        return

    if len(context.args) != 2:

        await update.effective_message.reply_text(
            "❌ দুটি Group ID দিতে হবে।"
        )

        return

    try:

        source_id = int(context.args[0])
        target_id = int(context.args[1])

    except ValueError:

        await update.effective_message.reply_text(
            "❌ Invalid Group ID."
        )

        return

    # Verify source and target permissions
    for chat_id in (source_id, target_id):

        if not await is_bot_admin(
            chat_id,
            context
        ):

            await update.effective_message.reply_text(
                f"❌ Bot Group {chat_id}-এ Admin নয়।"
            )

            return

        if not await is_admin(
            chat_id,
            user.id,
            context
        ):

            await update.effective_message.reply_text(
                f"❌ তুমি Group {chat_id}-এ Admin নও।"
            )

            return

    if source_id == target_id:

        await update.effective_message.reply_text(
            "❌ Source এবং Target Group একই হতে পারে না।"
        )

        return

    conn = db()
    cur = conn.cursor()

    try:

        # Clone text filters
        cur.execute("""
            SELECT keyword, reply
            FROM filters
            WHERE chat_id=?
        """, (source_id,))

        text_filters = cur.fetchall()

        for row in text_filters:

            cur.execute("""
                INSERT OR REPLACE INTO filters
                (chat_id, keyword, reply)
                VALUES (?, ?, ?)
            """, (
                target_id,
                row["keyword"],
                row["reply"]
            ))

        # Clone button filters
        cur.execute("""
            SELECT keyword, reply, button_text, button_url
            FROM button_filters
            WHERE chat_id=?
        """, (source_id,))

        button_filters = cur.fetchall()

        for row in button_filters:

            cur.execute("""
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
        cur.execute("""
            SELECT media_type, reply
            FROM media_filters
            WHERE chat_id=?
        """, (source_id,))

        media_filters = cur.fetchall()

        for row in media_filters:

            cur.execute("""
                INSERT OR REPLACE INTO media_filters
                (chat_id, media_type, reply)
                VALUES (?, ?, ?)
            """, (
                target_id,
                row["media_type"],
                row["reply"]
            ))

        # Clone settings
        cur.execute("""
            SELECT welcome, antispam, auto_filter
            FROM settings
            WHERE chat_id=?
        """, (source_id,))

        settings = cur.fetchone()

        if settings:

            cur.execute("""
                INSERT OR REPLACE INTO settings
                (chat_id, welcome, antispam, auto_filter)
                VALUES (?, ?, ?, ?)
            """, (
                target_id,
                settings["welcome"],
                settings["antispam"],
                settings["auto_filter"]
            ))

        conn.commit()

    except Exception as e:

        conn.rollback()

        logger.error(
            "Clone error: %s",
            e
        )

        await update.effective_message.reply_text(
            "❌ Clone করা যায়নি।"
        )

        return

    finally:

        conn.close()

    await update.effective_message.reply_text(
        "✅ GROUP CLONED SUCCESSFULLY!\n\n"
        f"📥 Source: {source_id}\n"
        f"📤 Target: {target_id}\n\n"
        f"📝 Text Filters: {len(text_filters)}\n"
        f"🔘 Button Filters: {len(button_filters)}\n"
        f"📁 Media Filters: {len(media_filters)}"
    )


# ==============================
# OWNER BROADCAST
# ==============================

async def broadcast(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ শুধু Bot Owner Broadcast করতে পারবে।"
        )

        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/broadcast Your Message"
        )

        return

    broadcast_text = update.effective_message.text.split(
        None,
        1
    )[1]

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT chat_id
        FROM chats
    """)

    groups = cur.fetchall()

    conn.close()

    success = 0
    failed = 0

    status_message = await update.effective_message.reply_text(
        "📢 Broadcast Started..."
    )

    for group in groups:

        chat_id = group["chat_id"]

        try:

            await context.bot.send_message(
                chat_id=chat_id,
                text=broadcast_text
            )

            success += 1

        except Exception as e:

            failed += 1

            logger.warning(
                "Broadcast failed for %s: %s",
                chat_id,
                e
            )

    await status_message.edit_text(
        "📢 BROADCAST COMPLETED\n\n"
        f"✅ Successful: {success}\n"
        f"❌ Failed: {failed}\n"
        f"📦 Total Groups: {len(groups)}"
    )


# ==============================
# SET START MESSAGE
# ==============================

async def set_start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ শুধু Owner Start Message পরিবর্তন করতে পারবে।"
        )

        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/setstart Welcome {name}!\n\n"
            "Variable: {name}, {username}, {id}"
        )

        return

    start_message = update.effective_message.text.split(
        None,
        1
    )[1].strip()

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        INSERT OR REPLACE INTO bot_config
        (key, value)
        VALUES ('start_message', ?)
    """, (start_message,))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        "✅ Custom Start Message Saved!"
    )


# ==============================
# ADD START BUTTON
# ==============================

async def add_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ শুধু Owner Start Button Add করতে পারবে।"
        )

        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n\n"
            "/addstartbutton Button Text | URL"
        )

        return

    raw = update.effective_message.text.split(
        None,
        1
    )[1]

    if "|" not in raw:

        await update.effective_message.reply_text(
            "❌ Button Text এবং URL-এর মাঝে | দাও।"
        )

        return

    button_text, button_url = [
        x.strip() for x in raw.split("|", 1)
    ]

    if not button_text or not button_url:

        await update.effective_message.reply_text(
            "❌ Button Text ও URL দিতে হবে।"
        )

        return

    if not button_url.startswith(
        ("https://", "http://")
    ):

        await update.effective_message.reply_text(
            "❌ Invalid URL."
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT COALESCE(MAX(position), 0) + 1
        FROM start_buttons
    """)

    position = cur.fetchone()[0]

    cur.execute("""
        INSERT INTO start_buttons
        (button_text, button_url, position)
        VALUES (?, ?, ?)
    """, (
        button_text,
        button_url,
        position
    ))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        "✅ Start Button Added!"
    )


# ==============================
# DELETE START BUTTON
# ==============================

async def delete_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ শুধু Owner এই Command ব্যবহার করতে পারবে।"
        )

        return

    if not context.args:

        await update.effective_message.reply_text(
            "❌ Format:\n/delstartbutton BUTTON_ID"
        )

        return

    try:

        button_id = int(context.args[0])

    except ValueError:

        await update.effective_message.reply_text(
            "❌ Invalid Button ID."
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        DELETE FROM start_buttons
        WHERE id=?
    """, (button_id,))

    deleted = cur.rowcount

    conn.commit()
    conn.close()

    if deleted:

        await update.effective_message.reply_text(
            "🗑 Start Button Deleted!"
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button ID পাওয়া যায়নি।"
        )


# ==============================
# LIST START BUTTONS
# ==============================

async def list_start_buttons(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT id, button_text, button_url
        FROM start_buttons
        ORDER BY position, id
    """)

    rows = cur.fetchall()

    conn.close()

    if not rows:

        await update.effective_message.reply_text(
            "❌ কোনো Start Button নেই।"
        )

        return

    text = "🔘 START BUTTON LIST\n\n"

    for row in rows:

        text += (
            f"🆔 ID: {row['id']}\n"
            f"🔘 {row['button_text']}\n"
            f"🔗 {row['button_url']}\n\n"
        )

    await update.effective_message.reply_text(
        text[:4000]
    )
# ==========================================
# PART 10/10 - MAIN BOT SETUP
# ==========================================


# ==========================================
# WELCOME DELETE COMMAND
# ==========================================

async def welcome_delete(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    chat_id = await require_group(update, context)

    if not chat_id:
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        UPDATE settings
        SET welcome=''
        WHERE chat_id=?
    """, (chat_id,))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        "✅ Welcome Message Disabled."
    )


# ==========================================
# REGISTER GROUP COMMAND
# ==========================================

async def register_group_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    await register_group(update, context)


# ==========================================
# MOVE START BUTTON
# ==========================================

async def move_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_owner(update):

        await update.effective_message.reply_text(
            "❌ Owner Only Command."
        )

        return

    if len(context.args) != 2:

        await update.effective_message.reply_text(
            "Format:\n/movestartbutton BUTTON_ID POSITION"
        )

        return

    try:

        button_id = int(context.args[0])
        position = int(context.args[1])

        if position < 1:
            raise ValueError

    except ValueError:

        await update.effective_message.reply_text(
            "❌ Invalid ID or Position."
        )

        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        UPDATE start_buttons
        SET position=?
        WHERE id=?
    """, (position, button_id))

    changed = cur.rowcount

    conn.commit()
    conn.close()

    if changed:

        await update.effective_message.reply_text(
            "✅ Button Position Updated."
        )

    else:

        await update.effective_message.reply_text(
            "❌ Button ID Not Found."
        )


# ==========================================
# START MESSAGE + START BUTTONS
# ==========================================

async def get_custom_start_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    user = update.effective_user

    conn = db()
    cur = conn.cursor()

    cur.execute("""
        SELECT value
        FROM bot_config
        WHERE key='start_message'
    """)

    result = cur.fetchone()

    cur.execute("""
        SELECT button_text, button_url
        FROM start_buttons
        ORDER BY position, id
    """)

    buttons = cur.fetchall()

    conn.close()

    if result:

        message_text = result["value"]

    else:

        message_text = (
            "👋 Welcome {name}!\n\n"
            "Select a Group to Manage Your Filters."
        )

    message_text = message_text.replace(
        "{name}",
        user.first_name or "User"
    )

    message_text = message_text.replace(
        "{username}",
        f"@{user.username}" if user.username else "Not Set"
    )

    message_text = message_text.replace(
        "{id}",
        str(user.id)
    )

    keyboard = []

    for button in buttons:

        keyboard.append([
            InlineKeyboardButton(
                button["button_text"],
                url=button["button_url"]
            )
        ])

    return message_text, keyboard


# ==========================================
# REPLACE OLD START FUNCTION
# ==========================================

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if update.effective_chat.type == ChatType.PRIVATE:

        user = update.effective_user

        message_text, keyboard = await get_custom_start_message(
            update,
            context
        )

        groups = await get_user_groups(
            user.id,
            context
        )

        if groups:

            for group in groups:

                keyboard.append([
                    InlineKeyboardButton(
                        f"📁 {group['title']}",
                        callback_data=f"select_group:{group['chat_id']}"
                    )
                ])

        else:

            message_text += (
                "\n\n❌ কোনো Manageable Group পাওয়া যায়নি।"
                "\n\n1. Bot-কে Group Admin করো।"
                "\n2. Group-এ /registergroup পাঠাও।"
                "\n3. আবার /start দাও।"
            )

        await update.effective_message.reply_text(
            message_text,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

        return

    await track_chat(update, context)

    await update.effective_message.reply_text(
        "✅ Teach Guru Filter Bot Active!\n\n"
        "Private Chat-এ /start দিয়ে Group Manage করো।"
    )


# ==========================================
# ERROR HANDLER
# ==========================================

async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE
):

    logger.error(
        "Exception while handling update:",
        exc_info=context.error
    )


# ==========================================
# MAIN FUNCTION
# ==========================================

def main():

    if not TOKEN:

        raise ValueError(
            "BOT_TOKEN পাওয়া যায়নি। Environment Variable সেট করো।"
        )

    setup_db()

    app = (
        Application.builder()
        .token(TOKEN)
        .build()
    )

    # --------------------------------------
    # BASIC COMMANDS
    # --------------------------------------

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

    app.add_handler(
        CommandHandler("panel", panel)
    )

    app.add_handler(
        CommandHandler("registergroup", register_group_command)
    )

    # --------------------------------------
    # FILTER COMMANDS
    # --------------------------------------

    app.add_handler(
        CommandHandler("add", add_filter)
    )

    app.add_handler(
        CommandHandler("del", delete_filter)
    )

    app.add_handler(
        CommandHandler("edit", edit_filter)
    )

    app.add_handler(
        CommandHandler("filters", list_filters)
    )

    # --------------------------------------
    # BUTTON COMMANDS
    # --------------------------------------

    app.add_handler(
        CommandHandler("addbutton", add_button)
    )

    app.add_handler(
        CommandHandler("editbutton", edit_button)
    )

    app.add_handler(
        CommandHandler("delbutton", delete_button_filter)
    )

    app.add_handler(
        CommandHandler("buttonfilters", list_button_filters)
    )

    # --------------------------------------
    # MIC COMMAND
    # --------------------------------------

    app.add_handler(
        CommandHandler("addmic", add_mic_filter)
    )

    # --------------------------------------
    # MEDIA COMMANDS
    # --------------------------------------

    app.add_handler(
        CommandHandler("addmedia", add_media)
    )

    app.add_handler(
        CommandHandler("delmedia", delete_media)
    )

    app.add_handler(
        CommandHandler("medialist", list_media)
    )

    # --------------------------------------
    # GROUP SETTINGS
    # --------------------------------------

    app.add_handler(
        CommandHandler("auto", auto_control)
    )

    app.add_handler(
        CommandHandler("antispam", antispam)
    )

    app.add_handler(
        CommandHandler("settings", group_settings)
    )

    # --------------------------------------
    # WELCOME COMMANDS
    # --------------------------------------

    app.add_handler(
        CommandHandler("welcome", set_welcome)
    )

    app.add_handler(
        CommandHandler("welcomedel", welcome_delete)
    )

    app.add_handler(
        CommandHandler("welcomesettings", welcome_settings)
    )

    # --------------------------------------
    # STATS COMMANDS
    # --------------------------------------

    app.add_handler(
        CommandHandler("stats", stats)
    )

    app.add_handler(
        CommandHandler("botstats", botstats)
    )

    # --------------------------------------
    # CLONE + BROADCAST
    # --------------------------------------

    app.add_handler(
        CommandHandler("clone", clone_group)
    )

    app.add_handler(
        CommandHandler("broadcast", broadcast)
    )

    # --------------------------------------
    # START MESSAGE COMMANDS
    # --------------------------------------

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

    # --------------------------------------
    # CALLBACK HANDLERS
    # --------------------------------------

    app.add_handler(
        CallbackQueryHandler(
            select_group_callback,
            pattern=r"^select_group:-?\d+$"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            dashboard_callback,
            pattern=r"^dashboard:"
        )
    )

    # --------------------------------------
    # MESSAGE HANDLERS
    # --------------------------------------

    # Track groups
    app.add_handler(
        MessageHandler(
            filters.ALL,
            track_chat
        ),
        group=-1
    )

    # Anti-spam
    app.add_handler(
        MessageHandler(
            filters.ALL,
            anti_spam_check
        ),
        group=0
    )

    # Welcome new members
    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome_member
        ),
        group=1
    )

    # Auto media filters
    app.add_handler(
        MessageHandler(
            filters.PHOTO |
            filters.VIDEO |
            filters.Document.ALL,
            auto_media
        ),
        group=2
    )

    # Auto text filters
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            auto_filter
        ),
        group=3
    )

    # Error handler
    app.add_error_handler(error_handler)

    logger.info(
        "Teach Guru Filter Bot Started Successfully"
    )

    print(
        "Teach Guru Filter Bot is Running..."
    )

    app.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


# ==========================================
# RUN BOT
# ==========================================

if __name__ == "__main__":

    main()
