
import os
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
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# =========================================================
# CONFIGURATION
# =========================================================

TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = 2117701445  # নিজের Telegram numeric ID বসাও
DB_NAME = "filters.db"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("TeachGuruFilterBot")

spam_tracker = defaultdict(deque)


# =========================================================
# DATABASE
# =========================================================

def db():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def setup_db():
    conn = db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS filters (
            chat_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            reply TEXT NOT NULL,
            PRIMARY KEY (chat_id, keyword)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS button_filters (
            chat_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            reply TEXT NOT NULL,
            button_text TEXT NOT NULL,
            button_url TEXT NOT NULL,
            PRIMARY KEY (chat_id, keyword)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS media_filters (
            chat_id INTEGER NOT NULL,
            media_type TEXT NOT NULL,
            reply TEXT NOT NULL,
            PRIMARY KEY (chat_id, media_type)
        )
    """)

    cur.execute("""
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

    cur.execute("""
        CREATE TABLE IF NOT EXISTS bot_config (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS start_buttons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            button_text TEXT NOT NULL,
            button_url TEXT NOT NULL,
            position INTEGER DEFAULT 1
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY,
            chat_type TEXT,
            title TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_group_selection (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS welcome_seen (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY (chat_id, user_id)
        )
    """)

    # Migrate older database versions safely.
    existing = {
        row["name"]
        for row in cur.execute("PRAGMA table_info(settings)").fetchall()
    }

    migrations = {
        "welcome_enabled": "INTEGER DEFAULT 1",
        "welcome_mode": "TEXT DEFAULT 'always'",
        "last_welcome_message_id": "INTEGER",
    }

    for column, definition in migrations.items():
        if column not in existing:
            cur.execute(
                f"ALTER TABLE settings ADD COLUMN {column} {definition}"
            )

    conn.commit()
    conn.close()


def get_settings(chat_id):
    conn = db()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
        (chat_id,),
    )
    conn.commit()
    cur.execute("SELECT * FROM settings WHERE chat_id=?", (chat_id,))
    row = cur.fetchone()
    conn.close()
    return row
# =========================================================
# OWNER / ADMIN / GROUP ACCESS
# =========================================================

def is_owner(update: Update):
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


async def is_admin(chat_id, user_id, context):
    try:
        member = await context.bot.get_chat_member(
            chat_id, user_id
        )
        return member.status in ("administrator", "creator")

    except Exception as exc:
        logger.warning(
            "Cannot verify admin %s in %s: %s",
            user_id, chat_id, exc
        )
        return False


async def is_bot_admin(chat_id, context):
    try:
        bot_id = context.bot.id
        member = await context.bot.get_chat_member(
            chat_id, bot_id
        )
        return member.status in ("administrator", "creator")

    except Exception as exc:
        logger.warning(
            "Cannot verify bot admin in %s: %s",
            chat_id, exc
        )
        return False


async def track_chat(update, context):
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
    conn.execute("""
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


async def get_user_groups(user_id, context):
    conn = db()

    rows = conn.execute(
        "SELECT chat_id, title FROM chats ORDER BY title"
    ).fetchall()

    conn.close()

    accessible = []

    for row in rows:
        chat_id = row["chat_id"]

        bot_admin = await is_bot_admin(
            chat_id, context
        )

        user_admin = await is_admin(
            chat_id, user_id, context
        )

        if bot_admin and user_admin:
            accessible.append(row)

    return accessible


async def save_selected_group(user_id, chat_id):
    conn = db()

    conn.execute("""
        INSERT OR REPLACE INTO user_group_selection
        (user_id, chat_id)
        VALUES (?, ?)
    """, (
        user_id,
        chat_id
    ))

    conn.commit()
    conn.close()


async def get_selected_group(user_id):
    conn = db()

    row = conn.execute("""
        SELECT chat_id
        FROM user_group_selection
        WHERE user_id=?
    """, (user_id,)).fetchone()

    conn.close()

    return row["chat_id"] if row else None


async def get_managed_group(update, context):
    chat = update.effective_chat
    user = update.effective_user

    if not user:
        if chat and chat.type in (
            ChatType.GROUP,
            ChatType.SUPERGROUP
        ):
            await update.effective_message.reply_text(
                "Anonymous Admin account থেকে "
                "এই Command যাচাই করা যাচ্ছে না।"
            )

        return None

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        chat_id = chat.id

    else:
        chat_id = await get_selected_group(user.id)

    if not chat_id:
        if update.effective_message:
            await update.effective_message.reply_text(
                "আগে /start দিয়ে একটি Group Select করো।"
            )

        return None

    if not await is_admin(
        chat_id, user.id, context
    ):
        if update.effective_message:
            await update.effective_message.reply_text(
                "❌ এই Group Manage করার "
                "Admin Permission নেই।"
            )

        return None

    if not await is_bot_admin(
        chat_id, context
    ):
        if update.effective_message:
            await update.effective_message.reply_text(
                "❌ Bot-কে ওই Group-এ Admin করতে হবে।"
            )

        return None

    return chat_id


async def require_group(update, context):
    return await get_managed_group(
        update, context
    )


async def register_group(update, context):
    chat = update.effective_chat
    user = update.effective_user

    if not chat or chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        await update.effective_message.reply_text(
            "এই Command Group-এর ভিতরে ব্যবহার করো।"
        )
        return

    if not user or not await is_admin(
        chat.id, user.id, context
    ):
        await update.effective_message.reply_text(
            "শুধু Group Admin এই Group Register করতে পারবে।"
        )
        return

    if not await is_bot_admin(
        chat.id, context
    ):
        await update.effective_message.reply_text(
            "আগে Bot-কে Group Admin করো।"
        )
        return

    await track_chat(update, context)

    await update.effective_message.reply_text(
        "✅ Group Registered!\n\n"
        "এখন Private Chat-এ /start দাও।"
    )
# =========================================================
# KEYBOARDS / DASHBOARD
# =========================================================

def dashboard_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📝 Text Filters",
                callback_data="dashboard:text"
            ),
            InlineKeyboardButton(
                "🔘 Button Filters",
                callback_data="dashboard:button"
            ),
        ],
        [
            InlineKeyboardButton(
                "🎤 Mic Filters",
                callback_data="dashboard:mic"
            ),
            InlineKeyboardButton(
                "📁 Media Filters",
                callback_data="dashboard:media"
            ),
        ],
        [
            InlineKeyboardButton(
                "➕ Add Filter",
                callback_data="dashboard:add"
            ),
            InlineKeyboardButton(
                "🗑 Delete Filter",
                callback_data="dashboard:delete"
            ),
        ],
        [
            InlineKeyboardButton(
                "⚙️ Auto Filter",
                callback_data="dashboard:auto"
            ),
            InlineKeyboardButton(
                "🛡 Anti-Spam",
                callback_data="dashboard:antispam"
            ),
        ],
        [
            InlineKeyboardButton(
                "👋 Welcome Settings",
                callback_data="dashboard:welcome"
            ),
        ],
        [
            InlineKeyboardButton(
                "📊 Group Stats",
                callback_data="dashboard:stats"
            ),
        ],
        [
            InlineKeyboardButton(
                "🔄 Switch Group",
                callback_data="dashboard:switch"
            ),
        ],
    ])


def group_selection_keyboard(groups):
    rows = []

    for group in groups:
        rows.append([
            InlineKeyboardButton(
                f"📁 {group['title']}",
                callback_data=(
                    f"select_group:{group['chat_id']}"
                )
            )
        ])

    return InlineKeyboardMarkup(rows)


# =========================================================
# SHOW GROUP LIST
# =========================================================

async def show_group_list(update, context):
    user = update.effective_user

    groups = await get_user_groups(
        user.id, context
    )

    if not groups:
        await update.effective_message.reply_text(
            "❌ কোনো Manageable Group পাওয়া যায়নি।\n\n"
            "1. Bot-কে Group Admin করো।\n"
            "2. Group-এ /registergroup পাঠাও।\n"
            "3. Private Chat-এ আবার /start দাও।"
        )
        return

    await update.effective_message.reply_text(
        "📂 YOUR MANAGED GROUPS\n\n"
        "যে Group Manage করতে চাও সেটি Select করো:",
        reply_markup=group_selection_keyboard(groups)
    )


# =========================================================
# SHOW DASHBOARD
# =========================================================

async def show_dashboard(update, context, chat_id=None):
    user = update.effective_user

    if not user:
        return

    if chat_id is None:
        chat_id = await get_selected_group(user.id)

    if not chat_id:
        await show_group_list(update, context)
        return

    if not await is_admin(
        chat_id, user.id, context
    ):
        await update.effective_message.reply_text(
            "❌ তুমি এই Group-এর Admin নও।"
        )
        return

    if not await is_bot_admin(
        chat_id, context
    ):
        await update.effective_message.reply_text(
            "❌ Bot-কে এই Group-এ Admin করতে হবে।"
        )
        return

    await save_selected_group(
        user.id, chat_id
    )

    settings = get_settings(chat_id)

    try:
        group = await context.bot.get_chat(chat_id)
        title = group.title or str(chat_id)

    except Exception:
        title = str(chat_id)

    text = (
        "⚙️ TEACH GURU FILTER BOT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"📌 Selected Group: {title}\n"
        f"🆔 Group ID: {chat_id}\n\n"
        f"🔎 Auto Filter: "
        f"{'🟢 ON' if settings['auto_filter'] else '🔴 OFF'}\n"
        f"🛡 Anti-Spam: "
        f"{'🟢 ON' if settings['antispam'] else '🔴 OFF'}\n\n"
        "নিচের Menu থেকে Feature Select করো।"
    )

    await context.bot.send_message(
        chat_id=user.id,
        text=text,
        reply_markup=dashboard_keyboard()
    )


# =========================================================
# START COMMAND
# =========================================================

async def start(update, context):
    chat = update.effective_chat

    if chat.type == ChatType.PRIVATE:

        user = update.effective_user

        conn = db()
        cur = conn.cursor()

        result = cur.execute("""
            SELECT value
            FROM bot_config
            WHERE key='start_message'
        """).fetchone()

        buttons = cur.execute("""
            SELECT button_text, button_url
            FROM start_buttons
            ORDER BY position, id
        """).fetchall()

        conn.close()

        start_text = (
            result["value"] if result else
            "👋 Welcome {name}!\n\n"
            "Select a Group to Manage Your Filters."
        )

        start_text = start_text.replace(
            "{name}",
            user.first_name or "User"
        )

        start_text = start_text.replace(
            "{username}",
            f"@{user.username}"
            if user.username else "Not Set"
        )

        start_text = start_text.replace(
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

        groups = await get_user_groups(
            user.id, context
        )

        for group in groups:
            keyboard.append([
                InlineKeyboardButton(
                    f"📁 {group['title']}",
                    callback_data=(
                        f"select_group:{group['chat_id']}"
                    )
                )
            ])

        if not groups:
            start_text += (
                "\n\n❌ কোনো Group পাওয়া যায়নি।\n"
                "Bot-কে Group Admin করে "
                "Group-এ /registergroup পাঠাও।"
            )

        await update.effective_message.reply_text(
            start_text,
            reply_markup=(
                InlineKeyboardMarkup(keyboard)
                if keyboard else None
            )
        )

        return

    await track_chat(update, context)

    await update.effective_message.reply_text(
        "✅ Teach Guru Filter Bot Active!\n\n"
        "Private Chat-এ /start দিয়ে "
        "Group Manage করো।"
    )


# =========================================================
# GROUP SELECTION CALLBACK
# =========================================================

async def select_group_callback(update, context):
    query = update.callback_query

    await query.answer()

    try:
        chat_id = int(
            query.data.split(":", 1)[1]
        )

    except (ValueError, IndexError):
        await query.answer(
            "Invalid Group.",
            show_alert=True
        )
        return

    user = query.from_user

    if not await is_admin(
        chat_id, user.id, context
    ):
        await query.answer(
            "তুমি এই Group-এর Admin নও।",
            show_alert=True
        )
        return

    if not await is_bot_admin(
        chat_id, context
    ):
        await query.answer(
            "Bot এই Group-এ Admin নয়।",
            show_alert=True
        )
        return

    await save_selected_group(
        user.id, chat_id
    )

    await query.edit_message_text(
        "✅ Group Successfully Selected!"
    )

    await show_dashboard(
        update, context, chat_id
    )


# =========================================================
# DASHBOARD CALLBACK
# =========================================================

async def dashboard_callback(update, context):
    query = update.callback_query

    await query.answer()

    action = query.data.split(":", 1)[1]

    if action == "switch":

        groups = await get_user_groups(
            query.from_user.id, context
        )

        if not groups:
            await query.edit_message_text(
                "কোনো Group পাওয়া যায়নি। "
                "Group-এ /registergroup পাঠাও।"
            )
            return

        await query.edit_message_text(
            "📂 Group Select করো:",
            reply_markup=group_selection_keyboard(groups)
        )

        return

    chat_id = await get_selected_group(
        query.from_user.id
    )

    if not chat_id:
        await query.edit_message_text(
            "আগে /start দিয়ে Group Select করো।"
        )
        return

    if not await is_admin(
        chat_id, query.from_user.id, context
    ):
        await query.edit_message_text(
            "❌ Admin Permission নেই।"
        )
        return

    if action == "welcome":
        await show_welcome_menu(
            update, context
        )
        return

    settings = get_settings(chat_id)

    if action == "add":

        text = (
            "➕ ADD FILTER COMMANDS\n\n"
            "/add keyword | reply\n\n"
            "/addbutton keyword | reply | "
            "button text | URL\n\n"
            "/addmic keyword | reply | "
            "button text | URL\n\n"
            "/addmedia photo | reply"
        )

    elif action == "delete":

        text = (
            "🗑 DELETE FILTER\n\n"
            "/del keyword\n"
            "/delbutton keyword\n"
            "/delmedia photo"
        )

    elif action in (
        "text", "button", "mic", "media"
    ):

        text = (
            "📋 FILTER LIST\n\n"
            "/filters - All Filters\n"
            "/buttonfilters - Button/Mic Filters\n"
            "/medialist - Media Filters"
        )

    elif action == "auto":

        text = (
            "⚙️ AUTO FILTER\n\n"
            f"Status: "
            f"{'🟢 ON' if settings['auto_filter'] else '🔴 OFF'}\n\n"
            "/auto on\n"
            "/auto off"
        )

    elif action == "antispam":

        text = (
            "🛡 ANTI-SPAM\n\n"
            f"Status: "
            f"{'🟢 ON' if settings['antispam'] else '🔴 OFF'}\n\n"
            "/antispam on\n"
            "/antispam off"
        )

    elif action == "stats":

        conn = db()

        text_count = conn.execute(
            "SELECT COUNT(*) FROM filters WHERE chat_id=?",
            (chat_id,)
        ).fetchone()[0]

        button_count = conn.execute(
            "SELECT COUNT(*) FROM button_filters WHERE chat_id=?",
            (chat_id,)
        ).fetchone()[0]

        media_count = conn.execute(
            "SELECT COUNT(*) FROM media_filters WHERE chat_id=?",
            (chat_id,)
        ).fetchone()[0]

        conn.close()

        text = (
            "📊 GROUP STATS\n\n"
            f"📝 Text Filters: {text_count}\n"
            f"🔘 Button/Mic Filters: {button_count}\n"
            f"📁 Media Filters: {media_count}"
        )

    else:
        text = "Unknown Dashboard Option."

    await query.edit_message_text(text)
# =========================================================
# TEXT FILTER SYSTEM
# =========================================================


# ADD TEXT FILTER
async def add_filter(update, context):

    chat_id = await require_group(update, context)

    if not chat_id:
        return

    if not context.args:
        await update.effective_message.reply_text(
            "📝 ADD TEXT FILTER\n\n"
            "Format:\n"
            "/add keyword | reply"
        )
        return

    raw = update.effective_message.text.split(None, 1)[1]

    if "|" not in raw:
        await update.effective_message.reply_text(
            "❌ Keyword এবং Reply-এর মাঝে | দিতে হবে।"
        )
        return

    keyword, reply = [
        item.strip() for item in raw.split("|", 1)
    ]

    if not keyword or not reply:
        await update.effective_message.reply_text(
            "❌ Keyword ও Reply দুটোই দিতে হবে।"
        )
        return

    conn = db()

    conn.execute("""
        INSERT OR REPLACE INTO filters
        (chat_id, keyword, reply)
        VALUES (?, ?, ?)
    """, (
        chat_id,
        keyword.lower(),
        reply
    ))

    conn.commit()
    conn.close()

    await update.effective_message.reply_text(
        "✅ TEXT FILTER ADDED!\n\n"
        f"🔍 Keyword: {keyword}\n"
        f"📝 Reply: {reply}"
    )


# DELETE TEXT FILTER
async def delete_filter(update, context):

    chat_id = await require_group(update, context)

    if not chat_id:
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Format:\n/del keyword"
        )
        return

    keyword = " ".join(context.args).strip().lower()

    conn = db()

    cur = conn.execute("""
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
            f"🗑 Filter Deleted: {keyword}"
        )
    else:
        await update.effective_message.reply_text(
            "❌ এই Keyword-এর Filter পাওয়া যায়নি।"
        )


# EDIT TEXT FILTER REPLY
async def edit_filter(update, context):

    chat_id = await require_group(update, context)

    if not chat_id:
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Format:\n"
            "/edit old_keyword | new_reply"
        )
        return

    raw = update.effective_message.text.split(None, 1)[1]

    if "|" not in raw:
        await update.effective_message.reply_text(
            "❌ Format ভুল।"
        )
        return

    keyword, new_reply = [
        item.strip() for item in raw.split("|", 1)
    ]

    if not keyword or not new_reply:
        await update.effective_message.reply_text(
            "❌ Keyword ও Reply দিতে হবে।"
        )
        return

    conn = db()

    cur = conn.execute("""
        UPDATE filters
        SET reply=?
        WHERE chat_id=? AND keyword=?
    """, (
        new_reply,
        chat_id,
        keyword.lower()
    ))

    changed = cur.rowcount

    conn.commit()
    conn.close()

    if changed:
        await update.effective_message.reply_text(
            "✅ Filter Reply Updated!"
        )
    else:
        await update.effective_message.reply_text(
            "❌ Filter পাওয়া যায়নি। আগে /add দিয়ে তৈরি করো।"
        )


# LIST ALL TEXT FILTERS
async def list_filters(update, context):

    chat_id = await require_group(update, context)

    if not chat_id:
        return

    conn = db()

    rows = conn.execute("""
        SELECT keyword, reply
        FROM filters
        WHERE chat_id=?
        ORDER BY keyword
    """, (chat_id,)).fetchall()

    conn.close()

    if not rows:
        await update.effective_message.reply_text(
            "📭 এই Group-এ কোনো Text Filter নেই।"
        )
        return

    text = "📝 TEXT FILTER LIST\n"
    text += "━━━━━━━━━━━━━━━━━━\n\n"

    for index, row in enumerate(rows, start=1):

        text += (
            f"{index}. 🔍 {row['keyword']}\n"
            f"📝 {row['reply'][:150]}\n\n"
        )

    if len(text) > 4000:
        text = text[:3900] + "\n\n...List shortened."

    await update.effective_message.reply_text(text)
# ==============================
# PART 5/15
# BUTTON FILTER & MIC FILTER
# ==============================

def add_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        update.message.reply_text(
            "Usage:\n"
            "/addbutton keyword | reply | button text | URL"
        )
        return

    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|", 3)]

    if len(parts) != 4 or not all(parts):
        update.message.reply_text(
            "ভুল Format!\n\n"
            "ব্যবহার:\n"
            "/addbutton keyword | reply | button text | URL"
        )
        return

    keyword, reply, button_text, button_url = parts

    if not button_url.startswith(("https://", "http://")):
        update.message.reply_text("ভুল URL! http:// অথবা https:// দিয়ে শুরু করো।")
        return

    chat_id = require_group(update, context)
    if not chat_id:
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO button_filters
            (chat_id, keyword, reply, button_text, button_url)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                keyword.lower(),
                reply,
                button_text,
                button_url,
            ),
        )

    update.message.reply_text(
        f"✅ Button filter saved!\n\n"
        f"Keyword: {keyword}\n"
        f"Button: {button_text}"
    )


def edit_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        update.message.reply_text(
            "Usage:\n"
            "/editbutton keyword | new reply | button text | URL"
        )
        return

    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|", 3)]

    if len(parts) != 4 or not all(parts):
        update.message.reply_text("ভুল Format! চারটি অংশ | দিয়ে আলাদা করো।")
        return

    keyword, reply, button_text, button_url = parts

    if not button_url.startswith(("https://", "http://")):
        update.message.reply_text("ভুল URL! http:// অথবা https:// দিয়ে শুরু করো।")
        return

    chat_id = require_group(update, context)
    if not chat_id:
        return

    with db() as conn:
        cursor = conn.execute(
            """
            UPDATE button_filters
            SET reply = ?, button_text = ?, button_url = ?
            WHERE chat_id = ? AND keyword = ?
            """,
            (reply, button_text, button_url, chat_id, keyword.lower()),
        )

    if cursor.rowcount == 0:
        update.message.reply_text("❌ এই keyword-এর button filter পাওয়া যায়নি।")
    else:
        update.message.reply_text("✅ Button filter updated!")


def delete_button_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.args:
        update.message.reply_text("ব্যবহার: /delbutton keyword")
        return

    keyword = " ".join(context.args).strip().lower()

    chat_id = require_group(update, context)
    if not chat_id:
        return

    with db() as conn:
        cursor = conn.execute(
            "DELETE FROM button_filters WHERE chat_id = ? AND keyword = ?",
            (chat_id, keyword),
        )

    if cursor.rowcount == 0:
        update.message.reply_text("❌ Button filter পাওয়া যায়নি।")
    else:
        update.message.reply_text("✅ Button filter deleted!")


def list_button_filters(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    chat_id = require_group(update, context)
    if not chat_id:
        return

    with db() as conn:
        rows = conn.execute(
            """
            SELECT keyword, button_text, button_url
            FROM button_filters
            WHERE chat_id = ?
            ORDER BY keyword
            """,
            (chat_id,),
        ).fetchall()

    if not rows:
        update.message.reply_text("এই group-এ কোনো button filter নেই।")
        return

    lines = ["📋 BUTTON FILTER LIST\n"]

    for index, row in enumerate(rows, start=1):
        lines.append(
            f"{index}. {row['keyword']}\n"
            f"   Button: {row['button_text']}\n"
            f"   URL: {row['button_url']}"
        )

    update.message.reply_text("\n\n".join(lines))


# MIC FILTER
# Mic filter এবং Button filter একই database table ব্যবহার করবে.

def add_mic_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.args:
        update.message.reply_text(
            "Usage:\n"
            "/addmic keyword | reply | button text | URL"
        )
        return

    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|", 3)]

    if len(parts) != 4 or not all(parts):
        update.message.reply_text(
            "ভুল Format!\n"
            "/addmic keyword | reply | button text | URL"
        )
        return

    keyword, reply, button_text, button_url = parts

    if not button_url.startswith(("https://", "http://")):
        update.message.reply_text("ভুল URL! http:// অথবা https:// ব্যবহার করো।")
        return

    chat_id = require_group(update, context)
    if not chat_id:
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO button_filters
            (chat_id, keyword, reply, button_text, button_url)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                keyword.lower(),
                reply,
                button_text,
                button_url,
            ),
        )

    update.message.reply_text(
        f"🎤 Mic filter saved!\nKeyword: {keyword}"
    )
    # ==============================
# PART 6/15
# MEDIA FILTER SYSTEM
# ==============================

def add_media_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.args:
        update.message.reply_text(
            "Usage:\n"
            "/addmedia type | reply\n\n"
            "Types: photo, video, apk, pdf, document"
        )
        return

    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|", 1)]

    if len(parts) != 2 or not all(parts):
        update.message.reply_text(
            "ভুল Format!\n"
            "/addmedia type | reply"
        )
        return

    media_type, reply = parts
    media_type = media_type.lower()

    allowed_types = ("photo", "video", "apk", "pdf", "document")

    if media_type not in allowed_types:
        update.message.reply_text(
            "❌ Invalid type!\n"
            "Allowed: photo, video, apk, pdf, document"
        )
        return

    chat_id = require_group(update, context)
    if not chat_id:
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO media_filters
            (chat_id, media_type, reply)
            VALUES (?, ?, ?)
            """,
            (chat_id, media_type, reply),
        )

    update.message.reply_text(
        f"✅ Media filter saved!\n"
        f"Type: {media_type}\n"
        f"Reply: {reply}"
    )


def delete_media_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.args:
        update.message.reply_text(
            "ব্যবহার: /delmedia photo"
        )
        return

    media_type = " ".join(context.args).strip().lower()

    chat_id = require_group(update, context)
    if not chat_id:
        return

    with db() as conn:
        cursor = conn.execute(
            """
            DELETE FROM media_filters
            WHERE chat_id = ? AND media_type = ?
            """,
            (chat_id, media_type),
        )

    if cursor.rowcount == 0:
        update.message.reply_text("❌ এই media filter পাওয়া যায়নি।")
    else:
        update.message.reply_text("✅ Media filter deleted!")


def list_media_filters(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    chat_id = require_group(update, context)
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
            (chat_id,),
        ).fetchall()

    if not rows:
        update.message.reply_text(
            "এই group-এ কোনো media filter নেই।"
        )
        return

    lines = ["📂 MEDIA FILTER LIST\n"]

    for index, row in enumerate(rows, start=1):
        lines.append(
            f"{index}. {row['media_type'].upper()}\n"
            f"   Reply: {row['reply']}"
        )

    update.message.reply_text("\n\n".join(lines))


def detect_media_type(message):
    if message.photo:
        return "photo"

    if message.video:
        return "video"

    if message.document:
        filename = (message.document.file_name or "").lower()

        if filename.endswith(".apk"):
            return "apk"

        if filename.endswith(".pdf"):
            return "pdf"

        return "document"

    return None


async def auto_media_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return

    media_type = detect_media_type(message)

    if not media_type:
        return

    settings = get_settings(chat.id)

    if not settings or not settings["auto_filter"]:
        return

    with db() as conn:
        row = conn.execute(
            """
            SELECT reply
            FROM media_filters
            WHERE chat_id = ? AND media_type = ?
            """,
            (chat.id, media_type),
        ).fetchone()

    if row:
        await message.reply_text(row["reply"])
        # ==============================
# PART 7/15
# AUTO TEXT FILTER SYSTEM
# ==============================

async def auto_text_filter(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat or not message.text:
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return

    if message.text.startswith("/"):
        return

    settings = get_settings(chat.id)

    if not settings or not settings["auto_filter"]:
        return

    keyword = message.text.strip().lower()

    with db() as conn:
        button_row = conn.execute(
            """
            SELECT reply, button_text, button_url
            FROM button_filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat.id, keyword),
        ).fetchone()

        text_row = conn.execute(
            """
            SELECT reply
            FROM filters
            WHERE chat_id = ? AND keyword = ?
            """,
            (chat.id, keyword),
        ).fetchone()

    # Button filter আগে check হবে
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
            button_row["reply"],
            reply_markup=keyboard
        )
        return

    # সাধারণ text filter
    if text_row:
        await message.reply_text(text_row["reply"])


# ==============================
# AUTO FILTER ON / OFF
# ==============================

async def auto_filter_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.args:
        update.message.reply_text(
            "ব্যবহার:\n"
            "/auto on\n"
            "/auto off"
        )
        return

    status = context.args[0].lower()

    if status not in ("on", "off"):
        update.message.reply_text(
            "শুধু /auto on অথবা /auto off ব্যবহার করো।"
        )
        return

    chat_id = require_group(update, context)

    if not chat_id:
        return

    enabled = 1 if status == "on" else 0

    with db() as conn:
        conn.execute(
            """
            UPDATE settings
            SET auto_filter = ?
            WHERE chat_id = ?
            """,
            (enabled, chat_id),
        )

    if enabled:
        update.message.reply_text(
            "✅ Auto Filter Enabled!"
        )
    else:
        update.message.reply_text(
            "❌ Auto Filter Disabled!"
        )
        # ==============================
# PART 8/15
# ANTI-SPAM PROTECTION
# ==============================

import time


async def antispam_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return

    if user.is_bot:
        return

    # Command spam check হবে না
    if message.text and message.text.startswith("/"):
        return

    settings = get_settings(chat.id)

    if not settings or not settings["antispam"]:
        return

    # Group admin-দের বাদ দেওয়া
    try:
        member = await context.bot.get_chat_member(
            chat.id,
            user.id
        )

        if member.status in ("administrator", "creator"):
            return

    except Exception as error:
        logger.warning("Admin check failed: %s", error)
        return

    now = monotonic()
    key = (chat.id, user.id)

    # 5 সেকেন্ডের পুরোনো message বাদ
    while spam_tracker[key] and now - spam_tracker[key][0] > 5:
        spam_tracker[key].popleft()

    spam_tracker[key].append(now)

    # 5 সেকেন্ডে 6টি message হলে spam ধরা হবে
    if len(spam_tracker[key]) >= 6:
        spam_tracker[key].clear()

        try:
            await message.delete()
        except Exception as error:
            logger.warning("Spam message delete failed: %s", error)

        try:
            await context.bot.send_message(
                chat_id=chat.id,
                text=f"⚠️ {user.first_name}, please don't spam!"
            )
        except Exception as error:
            logger.warning("Spam warning failed: %s", error)


# ==============================
# ANTI-SPAM ON / OFF COMMAND
# ==============================

async def antispam_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.args:
        update.message.reply_text(
            "ব্যবহার:\n"
            "/antispam on\n"
            "/antispam off"
        )
        return

    status = context.args[0].lower()

    if status not in ("on", "off"):
        update.message.reply_text(
            "শুধু /antispam on অথবা /antispam off ব্যবহার করো।"
        )
        return

    chat_id = require_group(update, context)

    if not chat_id:
        return

    enabled = 1 if status == "on" else 0

    with db() as conn:
        conn.execute(
            """
            UPDATE settings
            SET antispam = ?
            WHERE chat_id = ?
            """,
            (enabled, chat_id),
        )

    if enabled:
        update.message.reply_text(
            "🛡️ Anti-Spam Protection Enabled!"
        )
    else:
        update.message.reply_text(
            "❌ Anti-Spam Protection Disabled!"
        )
        # ==============================
# PART 9/15
# CUSTOM START MESSAGE
# ==============================

async def set_start_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not is_owner(update):
        await update.message.reply_text("❌ Owner only command.")
        return

    message_text = " ".join(context.args).strip()

    if not message_text:
        await update.message.reply_text(
            "Usage:\n/setstart Your welcome message"
        )
        return

    with db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO bot_config (key, value)
            VALUES ('start_message', ?)
            """,
            (message_text,),
        )

    await update.message.reply_text(
        "✅ Start message updated successfully!"
    )


async def add_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not is_owner(update):
        await update.message.reply_text("❌ Owner only command.")
        return

    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|", 1)]

    if len(parts) != 2 or not all(parts):
        await update.message.reply_text(
            "Usage:\n"
            "/addstartbutton Button Name | https://example.com"
        )
        return

    button_text, button_url = parts

    if not button_url.startswith(("https://", "http://")):
        await update.message.reply_text("❌ Invalid URL.")
        return

    with db() as conn:
        position = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM start_buttons"
        ).fetchone()[0]

        conn.execute(
            """
            INSERT INTO start_buttons
            (button_text, button_url, position)
            VALUES (?, ?, ?)
            """,
            (button_text, button_url, position),
        )

    await update.message.reply_text(
        f"✅ Start button added!\n{button_text}"
    )


async def delete_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not is_owner(update):
        await update.message.reply_text("❌ Owner only command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage:\n/delstartbutton BUTTON_ID"
        )
        return

    try:
        button_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ Button ID must be a number.")
        return

    with db() as conn:
        cursor = conn.execute(
            "DELETE FROM start_buttons WHERE id = ?",
            (button_id,),
        )

    if cursor.rowcount:
        await update.message.reply_text("✅ Start button deleted!")
    else:
        await update.message.reply_text("❌ Button not found.")


async def list_start_buttons(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not is_owner(update):
        await update.message.reply_text("❌ Owner only command.")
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
        await update.message.reply_text("No start buttons found.")
        return

    lines = ["📋 START BUTTONS\n"]

    for row in rows:
        lines.append(
            f"ID: {row['id']}\n"
            f"Name: {row['button_text']}\n"
            f"URL: {row['button_url']}\n"
            f"Position: {row['position']}"
        )

    await update.message.reply_text("\n\n".join(lines))


async def move_start_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not is_owner(update):
        await update.message.reply_text("❌ Owner only command.")
        return

    if len(context.args) != 2:
        await update.message.reply_text(
            "Usage:\n/movestartbutton BUTTON_ID NEW_POSITION"
        )
        return

    try:
        button_id = int(context.args[0])
        new_position = int(context.args[1])

        if new_position < 1:
            raise ValueError

    except ValueError:
        await update.message.reply_text(
            "❌ ID এবং position সঠিক সংখ্যা হতে হবে।"
        )
        return

    with db() as conn:
        cursor = conn.execute(
            """
            UPDATE start_buttons
            SET position = ?
            WHERE id = ?
            """,
            (new_position, button_id),
        )

    if cursor.rowcount:
        await update.message.reply_text("✅ Button position updated!")
    else:
        await update.message.reply_text("❌ Button ID not found.")
        # ==============================
# PART 10/15
# ADVANCED WELCOME SETTINGS
# ==============================

def welcome_keyboard(chat_id):
    settings = get_settings(chat_id)

    enabled = settings["welcome_enabled"]
    mode = settings["welcome_mode"]

    keyboard = [
        [
            InlineKeyboardButton(
                "🟢 Welcome ON" if enabled else "🔴 Welcome OFF",
                callback_data="welcome:toggle"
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
                "♻️ Always Send",
                callback_data="welcome:always"
            ),
            InlineKeyboardButton(
                "👤 Send 1st Join",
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
                "⬅️ Back",
                callback_data="dashboard:back"
            )
        ]
    ]

    return InlineKeyboardMarkup(keyboard)


async def show_welcome_menu(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    chat_id=None
):
    query = update.callback_query

    if chat_id is None:
        chat_id = get_selected_group(update.effective_user.id)

    if not chat_id:
        if query:
            await query.answer("আগে একটি Group select করো!", show_alert=True)
        return

    if not await is_admin(chat_id, update.effective_user.id, context):
        if query:
            await query.answer("Admin permission required!", show_alert=True)
        return

    settings = get_settings(chat_id)

    status = "ON 🟢" if settings["welcome_enabled"] else "OFF 🔴"
    mode = settings["welcome_mode"].upper()
    custom_message = settings["welcome"] or "Default welcome message"

    text = (
        "👋 WELCOME SETTINGS\n\n"
        f"Status: {status}\n"
        f"Mode: {mode}\n\n"
        f"Current Message:\n{custom_message}\n\n"
        "Choose an option below:"
    )

    if query:
        await query.edit_message_text(
            text,
            reply_markup=welcome_keyboard(chat_id)
        )
    else:
        await update.effective_message.reply_text(
            text,
            reply_markup=welcome_keyboard(chat_id)
        )


async def welcome_menu_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    user = update.effective_user
    chat_id = get_selected_group(user.id)

    if not chat_id:
        await query.answer("আগে Group select করো!", show_alert=True)
        return

    if not await is_admin(chat_id, user.id, context):
        await query.answer("Admin permission required!", show_alert=True)
        return

    action = query.data.split(":", 1)[1]

    if action == "toggle":
        settings = get_settings(chat_id)
        new_status = 0 if settings["welcome_enabled"] else 1

        with db() as conn:
            conn.execute(
                """
                UPDATE settings
                SET welcome_enabled = ?
                WHERE chat_id = ?
                """,
                (new_status, chat_id)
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

    elif action == "customize":
        context.user_data["waiting_welcome_message"] = True

        await query.message.reply_text(
            "✏️ নতুন Welcome Message পাঠাও।\n\n"
            "নাম দেখাতে {name} ব্যবহার করো।\n\n"
            "Example:\n"
            "Welcome {name} to our group!"
        )
        return

    elif action == "delete":
        settings = get_settings(chat_id)
        last_id = settings["last_welcome_message_id"]

        if last_id:
            try:
                await context.bot.delete_message(
                    chat_id=chat_id,
                    message_id=last_id
                )
            except Exception as error:
                logger.warning("Welcome delete failed: %s", error)

        with db() as conn:
            conn.execute(
                """
                UPDATE settings
                SET last_welcome_message_id = NULL
                WHERE chat_id = ?
                """,
                (chat_id,)
            )

    await show_welcome_menu(update, context, chat_id)


async def save_welcome_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.user_data.get("waiting_welcome_message"):
        return

    user = update.effective_user
    chat_id = get_selected_group(user.id)

    if not chat_id:
        context.user_data["waiting_welcome_message"] = False
        await update.message.reply_text("❌ আগে Group select করো।")
        return

    if not await is_admin(chat_id, user.id, context):
        context.user_data["waiting_welcome_message"] = False
        await update.message.reply_text("❌ Admin permission required.")
        return

    new_message = update.message.text.strip()

    if not new_message:
        await update.message.reply_text("Message খালি রাখা যাবে না।")
        return

    with db() as conn:
        conn.execute(
            """
            UPDATE settings
            SET welcome = ?
            WHERE chat_id = ?
            """,
            (new_message, chat_id)
        )

    context.user_data["waiting_welcome_message"] = False

    await update.message.reply_text(
        "✅ Welcome message updated successfully!"
    )# ==============================
# PART 11/15
# AUTOMATIC WELCOME SYSTEM
# ==============================

async def welcome_new_member(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    chat = update.effective_chat
    message = update.effective_message

    if not chat or not message:
        return

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return

    new_members = message.new_chat_members

    if not new_members:
        return

    settings = get_settings(chat.id)

    if not settings or not settings["welcome_enabled"]:
        return

    for member in new_members:

        # Bot নিজেকে Welcome করবে না
        if member.is_bot:
            continue

        # First Join Mode
        if settings["welcome_mode"] == "first":

            with db() as conn:
                existing = conn.execute(
                    """
                    SELECT 1 FROM welcome_seen
                    WHERE chat_id = ? AND user_id = ?
                    """,
                    (chat.id, member.id)
                ).fetchone()

                if existing:
                    continue

                conn.execute(
                    """
                    INSERT OR IGNORE INTO welcome_seen
                    (chat_id, user_id)
                    VALUES (?, ?)
                    """,
                    (chat.id, member.id)
                )

        custom_message = settings["welcome"]

        if custom_message:
            welcome_text = custom_message.replace(
                "{name}",
                member.first_name
            )
        else:
            welcome_text = (
                f"👋 Welcome {member.first_name}!\n\n"
                "Welcome to our group ❤️"
            )

        try:
            sent = await context.bot.send_message(
                chat_id=chat.id,
                text=welcome_text
            )

            with db() as conn:
                conn.execute(
                    """
                    UPDATE settings
                    SET last_welcome_message_id = ?
                    WHERE chat_id = ?
                    """,
                    (sent.message_id, chat.id)
                )

        except Exception as error:
            logger.warning(
                "Welcome message failed in %s: %s",
                chat.id,
                error
            )
            # ==============================
# PART 12/15
# BOT & GROUP STATISTICS
# ==============================

async def stats_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if is_owner(update):
        with db() as conn:
            total_groups = conn.execute(
                "SELECT COUNT(*) FROM chats"
            ).fetchone()[0]

            total_text = conn.execute(
                "SELECT COUNT(*) FROM filters"
            ).fetchone()[0]

            total_buttons = conn.execute(
                "SELECT COUNT(*) FROM button_filters"
            ).fetchone()[0]

            total_media = conn.execute(
                "SELECT COUNT(*) FROM media_filters"
            ).fetchone()[0]

        text = (
            "📊 TEACH GURU BOT STATISTICS\n\n"
            f"👥 Registered Groups: {total_groups}\n"
            f"📝 Text Filters: {total_text}\n"
            f"🔘 Button Filters: {total_buttons}\n"
            f"📂 Media Filters: {total_media}\n"
        )

        await update.effective_message.reply_text(text)
        return

    chat_id = await require_group(update, context)

    if not chat_id:
        return

    with db() as conn:
        total_text = conn.execute(
            "SELECT COUNT(*) FROM filters WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()[0]

        total_buttons = conn.execute(
            "SELECT COUNT(*) FROM button_filters WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()[0]

        total_media = conn.execute(
            "SELECT COUNT(*) FROM media_filters WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()[0]

    text = (
        "📊 GROUP STATISTICS\n\n"
        f"📝 Text Filters: {total_text}\n"
        f"🔘 Button/Mic Filters: {total_buttons}\n"
        f"📂 Media Filters: {total_media}\n"
    )

    await update.effective_message.reply_text(text)


async def bot_stats_command(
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
            SELECT chat_id, title, chat_type
            FROM chats
            ORDER BY title
            """
        ).fetchall()

    if not groups:
        await update.effective_message.reply_text(
            "এখনও কোনো Group register হয়নি।"
        )
        return

    lines = ["🤖 BOT GROUP LIST\n"]

    for index, group in enumerate(groups, start=1):
        lines.append(
            f"{index}. {group['title'] or 'Unknown Group'}\n"
            f"ID: {group['chat_id']}\n"
            f"Type: {group['chat_type']}"
        )

    await update.effective_message.reply_text(
        "\n\n".join(lines)
    )# ==============================
# PART 13/15
# CLONE GROUP DATA
# ==============================

async def clone_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not context.args or len(context.args) != 2:
        await update.effective_message.reply_text(
            "❌ Usage:\n"
            "/clone SOURCE_GROUP_ID TARGET_GROUP_ID\n\n"
            "Example:\n"
            "/clone -100123456789 -100987654321"
        )
        return

    try:
        source_id = int(context.args[0])
        target_id = int(context.args[1])
    except ValueError:
        await update.effective_message.reply_text(
            "❌ Group ID অবশ্যই number হতে হবে।"
        )
        return

    if source_id == target_id:
        await update.effective_message.reply_text(
            "❌ Source এবং Target Group একই হতে পারবে না।"
        )
        return

    user = update.effective_user

    # দুই Group-এই user এবং Bot admin হতে হবে
    for group_id in (source_id, target_id):
        if not await is_admin(group_id, user.id, context):
            await update.effective_message.reply_text(
                f"❌ Group {group_id}-এ তোমার Admin permission নেই।"
            )
            return

        if not await is_bot_admin(group_id, context):
            await update.effective_message.reply_text(
                f"❌ Group {group_id}-এ Bot Admin নয়।"
            )
            return

    with db() as conn:

        # Text filters
        text_filters = conn.execute(
            """
            SELECT keyword, reply
            FROM filters
            WHERE chat_id = ?
            """,
            (source_id,)
        ).fetchall()

        for row in text_filters:
            conn.execute(
                """
                INSERT OR REPLACE INTO filters
                (chat_id, keyword, reply)
                VALUES (?, ?, ?)
                """,
                (target_id, row["keyword"], row["reply"])
            )

        # Button filters
        button_filters = conn.execute(
            """
            SELECT keyword, reply, button_text, button_url
            FROM button_filters
            WHERE chat_id = ?
            """,
            (source_id,)
        ).fetchall()

        for row in button_filters:
            conn.execute(
                """
                INSERT OR REPLACE INTO button_filters
                (chat_id, keyword, reply, button_text, button_url)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    target_id,
                    row["keyword"],
                    row["reply"],
                    row["button_text"],
                    row["button_url"]
                )
            )

        # Media filters
        media_filters = conn.execute(
            """
            SELECT media_type, reply
            FROM media_filters
            WHERE chat_id = ?
            """,
            (source_id,)
        ).fetchall()

        for row in media_filters:
            conn.execute(
                """
                INSERT OR REPLACE INTO media_filters
                (chat_id, media_type, reply)
                VALUES (?, ?, ?)
                """,
                (target_id, row["media_type"], row["reply"])
            )

        # Group settings
        source_settings = conn.execute(
            """
            SELECT welcome, antispam, auto_filter,
                   welcome_enabled, welcome_mode
            FROM settings
            WHERE chat_id = ?
            """,
            (source_id,)
        ).fetchone()

        if source_settings:
            conn.execute(
                """
                UPDATE settings
                SET welcome = ?,
                    antispam = ?,
                    auto_filter = ?,
                    welcome_enabled = ?,
                    welcome_mode = ?
                WHERE chat_id = ?
                """,
                (
                    source_settings["welcome"],
                    source_settings["antispam"],
                    source_settings["auto_filter"],
                    source_settings["welcome_enabled"],
                    source_settings["welcome_mode"],
                    target_id
                )
            )

    await update.effective_message.reply_text(
        "✅ GROUP CLONE COMPLETED!\n\n"
        f"Source Group: {source_id}\n"
        f"Target Group: {target_id}\n\n"
        f"📝 Text Filters: {len(text_filters)}\n"
        f"🔘 Button/Mic Filters: {len(button_filters)}\n"
        f"📂 Media Filters: {len(media_filters)}\n"
        "⚙️ Group Settings: Copied"
    )# ==============================
# PART 14/15
# OWNER BROADCAST SYSTEM
# ==============================

async def broadcast_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not is_owner(update):
        await update.effective_message.reply_text(
            "❌ এই Command শুধু Bot Owner ব্যবহার করতে পারবে।"
        )
        return

    message = update.effective_message
    replied = message.reply_to_message

    broadcast_text = " ".join(context.args).strip()

    # Reply করা message থাকলে সেটি Broadcast হবে
    if not replied and not broadcast_text:
        await message.reply_text(
            "📢 BROADCAST USAGE\n\n"
            "Text Broadcast:\n"
            "/broadcast Your message\n\n"
            "Media Broadcast:\n"
            "কোনো Photo/Video/Document-এ Reply করে /broadcast লিখো।"
        )
        return

    with db() as conn:
        groups = conn.execute(
            """
            SELECT chat_id
            FROM chats
            WHERE chat_type IN ('group', 'supergroup')
            """
        ).fetchall()

    if not groups:
        await message.reply_text(
            "❌ কোনো Registered Group পাওয়া যায়নি।"
        )
        return

    await message.reply_text(
        f"📢 Broadcast started!\n"
        f"Total Groups: {len(groups)}"
    )

    success = 0
    failed = 0

    for group in groups:
        chat_id = group["chat_id"]

        try:
            if replied:
                await context.bot.copy_message(
                    chat_id=chat_id,
                    from_chat_id=message.chat_id,
                    message_id=replied.message_id
                )
            else:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=broadcast_text
                )

            success += 1

        except Exception as error:
            failed += 1
            logger.warning(
                "Broadcast failed for group %s: %s",
                chat_id,
                error
            )

    await message.reply_text(
        "✅ BROADCAST COMPLETED!\n\n"
        f"👥 Total Groups: {len(groups)}\n"
        f"✅ Successful: {success}\n"
        f"❌ Failed: {failed}"
    )
    # ==============================
# PART 15/15
# FINAL BOT SETUP
# ==============================

from telegram.ext import ChatMemberHandler


# ==============================
# HELP COMMAND
# ==============================

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    text = (
        "🤖 TEACH GURU FILTER BOT\n\n"
        "📝 TEXT FILTERS\n"
        "/add keyword | reply\n"
        "/del keyword\n"
        "/edit old_keyword | new_reply\n"
        "/filters\n\n"
        "🔘 BUTTON FILTERS\n"
        "/addbutton keyword | reply | button | URL\n"
        "/editbutton keyword | reply | button | URL\n"
        "/delbutton keyword\n"
        "/buttonfilters\n"
        "/addmic keyword | reply | button | URL\n\n"
        "📂 MEDIA FILTERS\n"
        "/addmedia type | reply\n"
        "/delmedia type\n"
        "/medialist\n\n"
        "⚙️ GROUP SETTINGS\n"
        "/auto on or /auto off\n"
        "/antispam on or /antispam off\n"
        "/welcome\n"
        "/panel\n"
        "/stats\n"
        "/registergroup\n\n"
        "👑 OWNER COMMANDS\n"
        "/setstart message\n"
        "/addstartbutton name | URL\n"
        "/delstartbutton ID\n"
        "/startbuttons\n"
        "/movestartbutton ID POSITION\n"
        "/botstats\n"
        "/clone SOURCE_ID TARGET_ID\n"
        "/broadcast message"
    )

    await update.effective_message.reply_text(text)


async def guide_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    text = (
        "📖 TEACH GURU FILTER BOT GUIDE\n\n"
        "1. Add Bot to your Group.\n"
        "2. Make Bot an Admin.\n"
        "3. Send /registergroup in the Group.\n"
        "4. Open Bot Private Chat.\n"
        "5. Select your Group.\n"
        "6. Open Panel and manage filters.\n\n"
        "Example:\n"
        "/add hello | Welcome to our group!\n\n"
        "For Button Filter:\n"
        "/addbutton hello | Welcome | Visit | https://google.com\n\n"
        "For Media Filter:\n"
        "/addmedia photo | Photo received!\n\n"
        "Use /help to see all commands."
    )

    await update.effective_message.reply_text(text)


# ==============================
# PANEL COMMAND
# ==============================

async def panel_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if update.effective_chat.type == ChatType.PRIVATE:
        groups = await get_user_groups(
            update.effective_user.id,
            context
        )

        if not groups:
            await update.effective_message.reply_text(
                "❌ কোনো Managed Group পাওয়া যায়নি।\n"
                "প্রথমে Bot-কে Group Admin করো এবং "
                "Group-এ /registergroup পাঠাও।"
            )
            return

        await show_group_list(update, context)
        return

    await show_dashboard(update, context)


# ==============================
# WELCOME COMMAND
# ==============================

async def welcome_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    await show_welcome_menu(update, context)


# ==============================
# CALLBACK HANDLERS
# ==============================

async def group_selection_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    await select_group_callback(update, context)


async def dashboard_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    await dashboard_callback(update, context)


# ==============================
# BOT ERROR HANDLER
# ==============================

async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE
):
    logger.error(
        "Telegram Bot Error",
        exc_info=context.error
    )


# ==============================
# MAIN FUNCTION
# ==============================

def main():

    if not TOKEN:
        raise RuntimeError(
            "BOT_TOKEN environment variable পাওয়া যায়নি!"
        )

    if OWNER_ID == 123456789:
        raise RuntimeError(
            "Part 1-এ OWNER_ID-এর জায়গায় নিজের Telegram ID বসাও!"
        )

    setup_db()

    app = Application.builder().token(TOKEN).build()

    # START / HELP / GUIDE
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("guide", guide_command))

    # GROUP REGISTRATION / PANEL
    app.add_handler(
        CommandHandler("registergroup", register_group)
    )
    app.add_handler(CommandHandler("panel", panel_command))
    app.add_handler(CommandHandler("welcome", welcome_command))

    # TEXT FILTER COMMANDS
    app.add_handler(CommandHandler("add", add_filter))
    app.add_handler(CommandHandler("del", delete_filter))
    app.add_handler(CommandHandler("edit", edit_filter))
    app.add_handler(CommandHandler("filters", list_filters))

    # BUTTON / MIC FILTER COMMANDS
    app.add_handler(CommandHandler("addbutton", add_button))
    app.add_handler(CommandHandler("editbutton", edit_button))
    app.add_handler(
        CommandHandler("delbutton", delete_button_filter)
    )
    app.add_handler(
        CommandHandler("buttonfilters", list_button_filters)
    )
    app.add_handler(CommandHandler("addmic", add_mic_filter))

    # MEDIA FILTER COMMANDS
    app.add_handler(CommandHandler("addmedia", add_media_filter))
    app.add_handler(
        CommandHandler("delmedia", delete_media_filter)
    )
    app.add_handler(
        CommandHandler("medialist", list_media_filters)
    )

    # GROUP SETTINGS
    app.add_handler(
        CommandHandler("auto", auto_filter_command)
    )
    app.add_handler(
        CommandHandler("antispam", antispam_command)
    )

    # START MESSAGE SETTINGS
    app.add_handler(
        CommandHandler("setstart", set_start_message)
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

    # STATISTICS
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(
        CommandHandler("botstats", bot_stats_command)
    )

    # CLONE / BROADCAST
    app.add_handler(CommandHandler("clone", clone_command))
    app.add_handler(
        CommandHandler("broadcast", broadcast_command)
    )

    # INLINE CALLBACKS
    app.add_handler(
        CallbackQueryHandler(
            group_selection_handler,
            pattern=r"^select:"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            dashboard_handler,
            pattern=r"^dashboard:"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            welcome_menu_callback,
            pattern=r"^welcome:"
        )
    )

    # CUSTOM WELCOME MESSAGE INPUT
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            save_welcome_message
        ),
        group=1
    )

    # AUTOMATIC TEXT FILTER
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            auto_text_filter
        ),
        group=2
    )

    # AUTOMATIC MEDIA FILTER
    app.add_handler(
        MessageHandler(
            filters.PHOTO | filters.VIDEO | filters.Document.ALL,
            auto_media_filter
        ),
        group=3
    )

    # NEW MEMBER WELCOME
    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome_new_member
        ),
        group=4
    )

    # ANTI-SPAM
    app.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            antispam_handler
        ),
        group=5
    )

    # GROUP TRACKING
    app.add_handler(
        MessageHandler(
            filters.ALL,
            track_chat
        ),
        group=6
    )

    app.add_error_handler(error_handler)

    print("Teach Guru Filter Bot is running...")

    app.run_polling(
        drop_pending_updates=True
    )


# ==============================
# RUN BOT
# ==============================

if __name__ == "__main__":
    main()
