import os
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from urllib.parse import quote

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    ChatJoinRequestHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ===================== CONFIG =====================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
OWNER_ID = 2117701445
DB_NAME = "filters.db"
START_IMAGE = "welcome.jpg"
BUTTON_BUILDER_URL = "https://saikatjana761-cmyk.github.io/teach-guru-filter-bot/button_builder.html"
# ==================================================


def db():
    return sqlite3.connect(DB_NAME)


def setup_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS filters(
                chat_id INTEGER,
                keyword TEXT,
                reply TEXT,
                PRIMARY KEY(chat_id, keyword)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS button_filters(
                chat_id INTEGER,
                keyword TEXT,
                reply TEXT,
                PRIMARY KEY(chat_id, keyword)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS media_filters(
                chat_id INTEGER,
                keyword TEXT,
                file_id TEXT,
                media_type TEXT,
                caption TEXT,
                PRIMARY KEY(chat_id, keyword)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings(
                chat_id INTEGER PRIMARY KEY,
                welcome TEXT DEFAULT '',
                antispam INTEGER DEFAULT 0,
                auto_filter INTEGER DEFAULT 1
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats(
                chat_id INTEGER PRIMARY KEY,
                title TEXT,
                chat_type TEXT,
                is_admin INTEGER DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS banned_words(
                chat_id INTEGER,
                word TEXT,
                PRIMARY KEY(chat_id, word)
            )
        """)

        columns = [
            row[1]
            for row in conn.execute("PRAGMA table_info(settings)").fetchall()
        ]
        extra_cols = [
            ("auto_filter", "INTEGER DEFAULT 1"),
            ("goodbye", "INTEGER DEFAULT 0"),
            ("antiflood", "INTEGER DEFAULT 0"),
            ("captcha", "INTEGER DEFAULT 0"),
            ("blocks", "INTEGER DEFAULT 0"),
            ("media_lock", "INTEGER DEFAULT 0"),
            ("porn_lock", "INTEGER DEFAULT 0"),
            ("warns", "INTEGER DEFAULT 0"),
            ("night_mode", "INTEGER DEFAULT 0"),
            ("link_lock", "INTEGER DEFAULT 0"),
            ("guardian", "INTEGER DEFAULT 0"),
            ("approval", "INTEGER DEFAULT 0"),
            ("approval_welcome", "TEXT DEFAULT 'group'"),
            ("del_msgs", "INTEGER DEFAULT 0"),
            ("welcome_on", "INTEGER DEFAULT 1"),
            ("welcome_mode", "TEXT DEFAULT 'always'"),
            ("welcome_del_last", "INTEGER DEFAULT 0"),
            ("welcome_media", "TEXT DEFAULT ''"),
            ("welcome_media_type", "TEXT DEFAULT 'photo'"),
            ("welcome_buttons", "TEXT DEFAULT ''"),
            ("welcome_media_below", "INTEGER DEFAULT 0"),
            ("masked_on", "INTEGER DEFAULT 0"),
            ("masked_del", "INTEGER DEFAULT 0"),
        ]
        for col_name, col_type in extra_cols:
            if col_name not in columns:
                conn.execute(
                    f"ALTER TABLE settings ADD COLUMN {col_name} {col_type}"
                )


def get_settings(chat_id: int):
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (chat_id,))
        row = conn.execute(
            "SELECT welcome, antispam, auto_filter FROM settings WHERE chat_id=?",
            (chat_id,),
        ).fetchone()
    return row if row else ("", 0, 1)


def track_chat(update: Update):
    chat = update.effective_chat
    if not chat:
        return
    title = chat.title or chat.full_name or str(chat.id)
    with db() as conn:
        conn.execute(
            "INSERT INTO chats(chat_id, title, chat_type) VALUES(?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, chat_type=excluded.chat_type",
            (chat.id, title, chat.type),
        )


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return False
    if user.id == OWNER_ID:
        return True
    if chat.type == "private":
        return True
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False


def format_welcome_text(template: str, user, chat, rules: str = "") -> str:
    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(ist)
    first = user.first_name or "Member"
    last = user.last_name or ""
    full = f"{first} {last}".strip()
    username = f"@{user.username}" if user.username else "No Username"
    lang = user.language_code or "en"
    mention = f'<a href="tg://user?id={user.id}">{full}</a>'
    group_name = chat.title if chat and chat.title else "Group"

    replacements = {
        "{ID}": str(user.id),
        "{NAME}": first,
        "{SURNAME}": last,
        "{NAMESURNAME}": full,
        "{LANG}": lang,
        "{DATE}": now.strftime("%d.%m.%y"),
        "{TIME}": now.strftime("%I:%M:%S %p").lstrip("0"),
        "{WEEKDAY}": now.strftime("%A"),
        "{MENTION}": mention,
        "{USERNAME}": username,
        "{GROUPNAME}": group_name,
        "{RULES}": rules or "Follow the group rules.",
        "{name}": first,
    }
    text = template
    for k, v in replacements.items():
        text = text.replace(k, v)
    return text


def parse_custom_buttons(raw_text: str):
    if not raw_text or not raw_text.strip():
        return None

    keyboard = []
    for line in raw_text.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        row = []
        parts = [p.strip() for p in line.split("&&")]
        for part in parts:
            if " - " not in part:
                continue

            style_kwargs = {}
            if " | color:" in part:
                part, color_val = part.rsplit(" | color:", 1)
                color_val = color_val.strip().lower()
                if color_val in ("primary", "success", "danger"):
                    style_kwargs = {"api_kwargs": {"style": color_val}}

            title, target = part.split(" - ", 1)
            title = title.strip()
            target = target.strip()
            if not title or not target:
                continue

            if target.startswith(("popup:", "alert:")):
                alert_text = target.split(":", 1)[1].strip()
                row.append(InlineKeyboardButton(title, callback_data=f"sppop_{alert_text[:45]}", **style_kwargs))
            elif target.startswith("copy:"):
                copy_text = target.split(":", 1)[1].strip()
                row.append(InlineKeyboardButton(title, copy_text={"text": copy_text}, **style_kwargs))
            elif target.startswith("share:"):
                share_text = target.split(":", 1)[1].strip()
                row.append(InlineKeyboardButton(title, url=f"https://t.me/share/url?url={quote(share_text)}", **style_kwargs))
            elif target.lower() == "rules":
                row.append(InlineKeyboardButton(title, callback_data="sprules_show", **style_kwargs))
            elif target.startswith("cmd:"):
                cmd_text = target.split(":", 1)[1].strip()
                row.append(InlineKeyboardButton(title, callback_data=f"spcmd_{cmd_text[:40]}", **style_kwargs))
            elif target.lower() == "del":
                row.append(InlineKeyboardButton(title, callback_data="spdel_msg", **style_kwargs))
            else:
                if not target.startswith(("http://", "https://", "tg://")):
                    target = f"https://{target}"
                row.append(InlineKeyboardButton(title, url=target, **style_kwargs))
        if row:
            keyboard.append(row)

    return InlineKeyboardMarkup(keyboard) if keyboard else None


def default_welcome_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 BOT", url="https://t.me/Loveguru0334y_bot", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton("🚩 CHANNEL", url="https://t.me/sellguru0334y", api_kwargs={"style": "success"})],
        [InlineKeyboardButton("🔧 SUPPORT TEAM", url="https://t.me/teachguru0334y", api_kwargs={"style": "primary"})],
        [InlineKeyboardButton("📰 TERM & CONDITION", url="https://t.me/teachguru0334y", api_kwargs={"style": "danger"})],
    ])
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track_chat(update)
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🤖 BOT", url="https://t.me/Loveguru0334y_bot", api_kwargs={"style": "primary"}),
            InlineKeyboardButton("🚩 CHANNEL", url="https://t.me/sellguru0334y", api_kwargs={"style": "success"}),
        ],
        [
            InlineKeyboardButton("🔧 SUPPORT TEAM", url="https://t.me/teachguru0334y", api_kwargs={"style": "primary"}),
            InlineKeyboardButton("📰 TERM & CONDITION", url="https://t.me/teachguru0334y", api_kwargs={"style": "danger"}),
        ],
    ])

    caption = (
        "✨ <b>Welcome to Teach Guru Filter Bot!</b>\n\n"
        "Manage your groups & channels easily with auto-filters, "
        "custom welcome cards, anti-spam, approval mode, and more."
    )

    if os.path.exists(START_IMAGE):
        with open(START_IMAGE, "rb") as photo:
            await context.bot.send_photo(
                chat_id=update.effective_chat.id,
                photo=photo,
                caption=caption,
                reply_markup=keyboard,
                parse_mode="HTML",
            )
    else:
        await update.effective_message.reply_text(
            caption, reply_markup=keyboard, parse_mode="HTML"
        )

    if update.effective_chat.type == "private":
        await send_manage_groups(update, context, page=0)


async def send_manage_groups(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page=0, edit=False
):
    user = update.effective_user
    if not user:
        return

    with db() as conn:
        rows = conn.execute(
            "SELECT chat_id, title, chat_type FROM chats "
            "WHERE chat_type IN ('group', 'supergroup', 'channel') "
            "ORDER BY title COLLATE NOCASE"
        ).fetchall()

    admin_chats = []
    for chat_id, title, chat_type in rows:
        try:
            if user.id == OWNER_ID:
                admin_chats.append((chat_id, title or str(chat_id), chat_type))
            else:
                member = await context.bot.get_chat_member(chat_id, user.id)
                if member.status in ("administrator", "creator"):
                    admin_chats.append((chat_id, title or str(chat_id), chat_type))
        except Exception:
            continue

    per_page = 6
    total_pages = max(1, (len(admin_chats) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    start_idx = page * per_page
    page_items = admin_chats[start_idx : start_idx + per_page]

    text = (
        "<b>Manage group Settings</b>\n"
        "👉 Select the group whose settings you want to change.\n\n"
        "If a group in which <b>you are an administrator</b> doesn't appear here:\n"
        "• Send /reload in the group and try again\n"
        '• Send /settings in the group and then press "Open in pvt"'
    )

    keyboard = []
    for chat_id, title, _ in page_items:
        keyboard.append([
            InlineKeyboardButton(
                title,
                callback_data=f"mg_{chat_id}",
                api_kwargs={"style": "success"},
            )
        ])

    if not page_items:
        text += "\n\n<i>No admin groups or channels found yet.</i>"

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"mgpage_{page - 1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"mgpage_{page + 1}"))
    if nav:
        keyboard.append(nav)

    markup = InlineKeyboardMarkup(keyboard)
    if edit and update.callback_query:
        await update.callback_query.edit_message_text(
            text, reply_markup=markup, parse_mode="HTML"
        )
    else:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=text,
            reply_markup=markup,
            parse_mode="HTML",
        )


async def reload_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track_chat(update)
    if update.effective_chat.type in ("group", "supergroup", "channel"):
        await update.effective_message.reply_text(
            "✅ Group reloaded! Now check /start in private."
        )


async def settings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type == "private":
        return await send_manage_groups(update, context, page=0)
    track_chat(update)
    bot_username = (await context.bot.get_me()).username
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "Open in pvt",
            url=f"https://t.me/{bot_username}?start=settings",
            api_kwargs={"style": "primary"},
        )
    ]])
    await update.effective_message.reply_text(
        "⚙️ Click below to manage this group's settings in private:",
        reply_markup=keyboard,
    )


async def welcome_new_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat or not update.effective_message.new_chat_members:
        return
    track_chat(update)
    chat_id = chat.id

    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (chat_id,))
        row = conn.execute(
            "SELECT welcome, welcome_on, welcome_media, welcome_media_type, welcome_buttons "
            "FROM settings WHERE chat_id=?",
            (chat_id,),
        ).fetchone()

    custom_text, w_on, media_id, media_type, custom_btns_raw = (
        row if row else ("", 1, "", "photo", "")
    )
    if not w_on:
        return

    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(ist)
    date_str = now.strftime("%d.%m.%y")
    day_str = now.strftime("%A")
    time_str = now.strftime("%I:%M:%S %p").lstrip("0")
    keyboard = parse_custom_buttons(custom_btns_raw) or default_welcome_buttons()

    for user in update.effective_message.new_chat_members:
        if user.is_bot:
            continue
        if custom_text:
            caption = format_welcome_text(custom_text, user, chat)
            parse_mode = "HTML"
        else:
            name = user.full_name
            username = f"@{user.username}" if user.username else "No Username"
            parse_mode = "Markdown"
            caption = (
                "𝐍𝐞𝐰 𝐌ᴇᴍʙᴇʀ 𝐉ᴏɪɴᴇᴅ\n\n"
                "𝐖ᴇʟᴄᴏᴍᴇ : \n\n"
                f"𝐍ᴀᴍᴇ : {name}\n\n"
                f"𝐔𝐬ᴇʀ : {username}\n\n"
                f"𝐈'ᴅ 𝐋ɪɴᴋ : `{user.id}`\n\n"
                f"𝐉ᴏɪɴᴇᴅ 𝐃ᴀᴛᴇ : {date_str}\n\n"
                f"𝐉ᴏɪɴᴇᴅ 𝐃ᴀʏ : {day_str}\n\n"
                f"𝐉ᴏɪɴᴇᴅ 𝐓ɪᴍᴇ : {time_str}"
            )

        try:
            if media_id:
                if media_type == "video":
                    await context.bot.send_video(chat_id, video=media_id, caption=caption, reply_markup=keyboard, parse_mode=parse_mode)
                elif media_type == "animation":
                    await context.bot.send_animation(chat_id, animation=media_id, caption=caption, reply_markup=keyboard, parse_mode=parse_mode)
                elif media_type == "sticker":
                    await context.bot.send_sticker(chat_id, sticker=media_id)
                    await context.bot.send_message(chat_id, text=caption, reply_markup=keyboard, parse_mode=parse_mode)
                else:
                    await context.bot.send_photo(chat_id, photo=media_id, caption=caption, reply_markup=keyboard, parse_mode=parse_mode)
            elif os.path.exists(START_IMAGE):
                with open(START_IMAGE, "rb") as photo:
                    await context.bot.send_photo(chat_id=chat_id, photo=photo, caption=caption, reply_markup=keyboard, parse_mode=parse_mode)
            else:
                await context.bot.send_message(chat_id=chat_id, text=caption, reply_markup=keyboard, parse_mode=parse_mode)
        except Exception as e:
            logger.error("Welcome error: %s", e)


async def handle_join_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    req = update.chat_join_request
    if not req:
        return
    chat_id = req.chat.id
    user = req.from_user

    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (chat_id,))
        row = conn.execute(
            "SELECT approval, approval_welcome FROM settings WHERE chat_id=?",
            (chat_id,),
        ).fetchone()
    ap_on, ap_wel = row if row else (0, "group")
    if not ap_on:
        return

    try:
        await req.approve()
    except Exception:
        return

    if ap_wel == "private":
        try:
            ist = timezone(timedelta(hours=5, minutes=30))
            now = datetime.now(ist)
            text = (
                f"✅ <b>Welcome to {req.chat.title}!</b>\n\n"
                f"👤 Name: {user.full_name}\n"
                f"📅 Date: {now.strftime('%d.%m.%y')} | ⏰ {now.strftime('%I:%M:%S %p').lstrip('0')}"
            )
            await context.bot.send_message(user.id, text, parse_mode="HTML")
        except Exception:
            pass


async def track_bot_membership(update: Update, context: ContextTypes.DEFAULT_TYPE):
    my_cm = update.my_chat_member
    if not my_cm:
        return
    chat = my_cm.chat
    is_adm = 1 if my_cm.new_chat_member.status in ("administrator", "creator") else 0
    title = chat.title or str(chat.id)
    with db() as conn:
        conn.execute(
            "INSERT INTO chats(chat_id, title, chat_type, is_admin) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, chat_type=excluded.chat_type, is_admin=excluded.is_admin",
            (chat.id, title, chat.type, is_adm),
        )
async def add_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    if len(context.args) < 2:
        return await update.effective_message.reply_text("Usage: /add <keyword> <reply>")
    keyword = context.args[0].lower()
    reply = " ".join(context.args[1:])
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO filters VALUES(?, ?, ?)", (update.effective_chat.id, keyword, reply))
    await update.effective_message.reply_text(f"✅ Filter added: <b>{keyword}</b>", parse_mode="HTML")


async def del_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    if not context.args:
        return await update.effective_message.reply_text("Usage: /del <keyword>")
    keyword = context.args[0].lower()
    with db() as conn:
        conn.execute("DELETE FROM filters WHERE chat_id=? AND keyword=?", (update.effective_chat.id, keyword))
    await update.effective_message.reply_text(f"🗑 Filter deleted: <b>{keyword}</b>", parse_mode="HTML")


async def list_filters(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as conn:
        rows = conn.execute("SELECT keyword FROM filters WHERE chat_id=?", (update.effective_chat.id,)).fetchall()
    if not rows:
        return await update.effective_message.reply_text("No filters set in this group.")
    await update.effective_message.reply_text(
        "📋 <b>Filters:</b>\n" + "\n".join(f"• {k}" for (k,) in rows),
        parse_mode="HTML",
    )


async def auto_filter_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text or update.effective_chat.type == "private":
        return
    _, _, auto_on = get_settings(update.effective_chat.id)
    if not auto_on:
        return
    text = msg.text.lower()
    with db() as conn:
        rows = conn.execute("SELECT keyword, reply FROM filters WHERE chat_id=?", (update.effective_chat.id,)).fetchall()
    for kw, reply in rows:
        if kw in text:
            await msg.reply_text(reply)
            return


async def check_banned_words(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text or update.effective_chat.type == "private":
        return
    if await is_admin(update, context):
        return
    text = msg.text.lower()
    with db() as conn:
        rows = conn.execute("SELECT word FROM banned_words WHERE chat_id=?", (update.effective_chat.id,)).fetchall()
    for (word,) in rows:
        if word in text:
            try:
                await msg.delete()
            except Exception:
                pass
            return


async def check_masked_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or update.effective_chat.type not in ("group", "supergroup"):
        return
    if not msg.sender_chat or msg.sender_chat.id == update.effective_chat.id or msg.is_automatic_forward:
        return
    with db() as conn:
        row = conn.execute("SELECT masked_on, masked_del FROM settings WHERE chat_id=?", (update.effective_chat.id,)).fetchone()
    m_on, m_del = row if row else (0, 0)
    if not m_on:
        return
    if m_del:
        try:
            await msg.delete()
        except Exception:
            pass
    try:
        await context.bot.ban_chat_sender_chat(update.effective_chat.id, msg.sender_chat.id)
    except Exception:
        pass


async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return
    if not context.args and not update.effective_message.reply_to_message:
        return await update.effective_message.reply_text("Usage: /broadcast <message> (or reply)")
    with db() as conn:
        rows = conn.execute("SELECT chat_id FROM chats WHERE is_admin=1 AND chat_type IN ('group', 'supergroup', 'channel')").fetchall()
    sent = 0
    reply_msg = update.effective_message.reply_to_message
    text = " ".join(context.args) if context.args else ""
    for (cid,) in rows:
        try:
            if reply_msg:
                await reply_msg.copy(chat_id=cid)
            else:
                await context.bot.send_message(chat_id=cid, text=text)
            sent += 1
        except Exception:
            continue
    await update.effective_message.reply_text(f"✅ Broadcast sent to <b>{sent}</b> admin group(s)/channel(s).", parse_mode="HTML")
async def show_group_settings_menu(query, target_chat_id):
    with db() as conn:
        row = conn.execute("SELECT title FROM chats WHERE chat_id=?", (target_chat_id,)).fetchone()
    title = row[0] if row else str(target_chat_id)

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📜 Regulation", callback_data=f"cfg_{target_chat_id}_regulation"),
            InlineKeyboardButton("📨 Anti-Spam", callback_data=f"cfg_{target_chat_id}_antispam"),
        ],
        [
            InlineKeyboardButton("💬 Welcome", callback_data=f"cfg_{target_chat_id}_welcome"),
            InlineKeyboardButton("🌊 Anti-Flood", callback_data=f"cfg_{target_chat_id}_antiflood"),
        ],
        [
            InlineKeyboardButton("👋 Goodbye", callback_data=f"cfg_{target_chat_id}_goodbye"),
            InlineKeyboardButton("🕉 Alphabets", callback_data=f"cfg_{target_chat_id}_alphabets"),
        ],
        [
            InlineKeyboardButton("🧠 Captcha", callback_data=f"cfg_{target_chat_id}_captcha"),
            InlineKeyboardButton("🔦 Checks", callback_data=f"cfg_{target_chat_id}_checks"),
        ],
        [
            InlineKeyboardButton("🆘 @Admin", callback_data=f"cfg_{target_chat_id}_admin"),
            InlineKeyboardButton("🔒 Blocks", callback_data=f"cfg_{target_chat_id}_blocks"),
        ],
        [
            InlineKeyboardButton("📸 Media", callback_data=f"cfg_{target_chat_id}_media_lock"),
            InlineKeyboardButton("🔞 Porn", callback_data=f"cfg_{target_chat_id}_porn_lock"),
        ],
        [
            InlineKeyboardButton("❗ Warns", callback_data=f"cfg_{target_chat_id}_warns"),
            InlineKeyboardButton("🌗 Night", callback_data=f"cfg_{target_chat_id}_night_mode"),
        ],
        [
            InlineKeyboardButton("🔔 Tag", callback_data=f"cfg_{target_chat_id}_tag"),
            InlineKeyboardButton("🔗 Link", callback_data=f"cfg_{target_chat_id}_link_lock"),
        ],
        [InlineKeyboardButton("🕵️ Guardian Bot 🆕", callback_data=f"cfg_{target_chat_id}_guardian")],
        [InlineKeyboardButton("📬 Approval mode", callback_data=f"cfg_{target_chat_id}_approval")],
        [InlineKeyboardButton("🗑 Deleting Messages", callback_data=f"cfg_{target_chat_id}_del_msgs")],
        [
            InlineKeyboardButton("🇬🇧 Lang", callback_data=f"cfg_{target_chat_id}_lang"),
            InlineKeyboardButton("✅ Close", callback_data="mg_close"),
            InlineKeyboardButton("▶️ Other", callback_data=f"oth_{target_chat_id}_menu"),
        ],
    ])

    await query.edit_message_text(
        f"<b>Group:</b> {title}\n\n<i>Select one of the settings that you want to change.</i>",
        reply_markup=keyboard,
        parse_mode="HTML",
    )


async def show_welcome_menu(query, target_chat_id):
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (target_chat_id,))
        row = conn.execute(
            "SELECT welcome_on, welcome_mode, welcome_del_last FROM settings WHERE chat_id=?",
            (target_chat_id,),
        ).fetchone()

    w_on, w_mode, w_del = row if row else (1, "always", 0)
    status_text = "Active ✅" if w_on else "Inactive ❌"
    mode_text = "send the welcome message at every join" if w_mode == "always" else "send only on the 1st join"
    del_btn_text = "♻️ Delete last message ✅" if w_del else "♻️ Delete last message ❌"

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✖️ Turn off", callback_data=f"wm_{target_chat_id}_off", api_kwargs={"style": "danger"}),
            InlineKeyboardButton("✔️ Turn on", callback_data=f"wm_{target_chat_id}_on", api_kwargs={"style": "success"}),
        ],
        [InlineKeyboardButton("✍️ Customize message", callback_data=f"wm_{target_chat_id}_custom", api_kwargs={"style": "primary"})],
        [
            InlineKeyboardButton("🔔 Always send", callback_data=f"wm_{target_chat_id}_always"),
            InlineKeyboardButton("1️⃣ Send 1st join", callback_data=f"wm_{target_chat_id}_first"),
        ],
        [InlineKeyboardButton(del_btn_text, callback_data=f"wm_{target_chat_id}_dellast")],
        [InlineKeyboardButton("🔙 Back", callback_data=f"mg_{target_chat_id}")],
    ])
    await query.edit_message_text(
        f"💬 <b>Welcome Message</b>\n\n<b>Status:</b> {status_text}\n<b>Mode:</b> {mode_text}",
        reply_markup=keyboard,
        parse_mode="HTML",
    )


async def show_welcome_customize_menu(query, target_chat_id):
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (target_chat_id,))
        try:
            row = conn.execute(
                "SELECT welcome, welcome_media, welcome_buttons, welcome_media_below "
                "FROM settings WHERE chat_id=?",
                (target_chat_id,),
            ).fetchone()
        except Exception:
            setup_db()
            row = conn.execute(
                "SELECT welcome, welcome_media, welcome_buttons, welcome_media_below "
                "FROM settings WHERE chat_id=?",
                (target_chat_id,),
            ).fetchone()

    w_text, w_media, _, w_below = row if row else ("", "", "", 0)
    text_ok = "✅" if w_text else "❌"
    media_ok = "✅" if (w_media or os.path.exists(START_IMAGE)) else "❌"
    btns_ok = "✅"
    below_btn = "🖼 Media below the text ✅" if w_below else "🖼 Media below the text ❌"

    caption = (
        "💬 <b>Welcome Message</b>\n\n"
        f"📄 Text {text_ok}\n"
        f"📸 Media {media_ok}\n"
        f"🔠 Buttons {btns_ok}\n\n"
        "👉 <i>Use the buttons below to choose what you want to set</i>"
    )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📄 Text", callback_data=f"wc_{target_chat_id}_text"),
            InlineKeyboardButton("👀 See", callback_data=f"wc_{target_chat_id}_seetext"),
        ],
        [
            InlineKeyboardButton("📸 Media", callback_data=f"wc_{target_chat_id}_media"),
            InlineKeyboardButton("👀 See", callback_data=f"wc_{target_chat_id}_seemedia"),
        ],
        [
            InlineKeyboardButton("🔠 Buttons", callback_data=f"wc_{target_chat_id}_btns"),
            InlineKeyboardButton("👀 See", callback_data=f"wc_{target_chat_id}_seebtns"),
        ],
        [InlineKeyboardButton(below_btn, callback_data=f"wc_{target_chat_id}_below")],
        [InlineKeyboardButton("👀 Full preview", callback_data=f"wc_{target_chat_id}_preview")],
        [InlineKeyboardButton("🗂 Select a Topic 🆕", callback_data=f"wc_{target_chat_id}_topic")],
        [InlineKeyboardButton("🔙 Back", callback_data=f"cfg_{target_chat_id}_welcome")],
    ])

    await query.edit_message_text(caption, reply_markup=keyboard, parse_mode="HTML")


async def show_approval_menu(query, target_chat_id):
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (target_chat_id,))
        row = conn.execute("SELECT approval, approval_welcome FROM settings WHERE chat_id=?", (target_chat_id,)).fetchone()
    ap_on, ap_wel = row if row else (0, "group")
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔒 Auto-approval ⤵️", callback_data="noop", api_kwargs={"style": "primary"})],
        [
            InlineKeyboardButton("✖️ Turn off", callback_data=f"ap_{target_chat_id}_off"),
            InlineKeyboardButton("✔️ Turn on", callback_data=f"ap_{target_chat_id}_on"),
        ],
        [InlineKeyboardButton("💬 Welcome ⤵️", callback_data="noop", api_kwargs={"style": "primary"})],
        [
            InlineKeyboardButton("👤 Private chat", callback_data=f"ap_{target_chat_id}_pvt"),
            InlineKeyboardButton("👥 Group", callback_data=f"ap_{target_chat_id}_grp"),
        ],
        [InlineKeyboardButton("🔙 Back", callback_data=f"mg_{target_chat_id}")],
    ])
    await query.edit_message_text(
        f"📬 <b>Approval mode</b>\n\n• Auto-approval: <b>{'Active ✅' if ap_on else 'Inactive ❌'}</b>\n• Welcome: <b>{ap_wel.title()}</b>",
        reply_markup=keyboard,
        parse_mode="HTML",
    )


async def show_other_settings_menu(query, target_chat_id):
    with db() as conn:
        row = conn.execute("SELECT title FROM chats WHERE chat_id=?", (target_chat_id,)).fetchone()
    title = row[0] if row else str(target_chat_id)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗂 Topic", callback_data=f"oth_{target_chat_id}_topic")],
        [
            InlineKeyboardButton("➕ Add Banned Word", callback_data=f"oth_{target_chat_id}_banned"),
            InlineKeyboardButton("➖ Remove", callback_data=f"oth_{target_chat_id}_bannedremove"),
        ],
        [InlineKeyboardButton("🕛 Recurring messages", callback_data=f"oth_{target_chat_id}_recurring")],
        [InlineKeyboardButton("👥 Members Management", callback_data=f"oth_{target_chat_id}_members")],
        [InlineKeyboardButton("😶‍🌫️ Masked users", callback_data=f"oth_{target_chat_id}_masked")],
        [InlineKeyboardButton("📢 Discussion group 🆕", callback_data=f"oth_{target_chat_id}_discussion")],
        [InlineKeyboardButton("📱 Personal Commands", callback_data=f"oth_{target_chat_id}_commands")],
        [InlineKeyboardButton("🎭 Magic Stickers&GIFs", callback_data=f"oth_{target_chat_id}_stickers")],
        [InlineKeyboardButton("📏 Message length", callback_data=f"oth_{target_chat_id}_length")],
        [InlineKeyboardButton("📣 Channels management 🆕", callback_data=f"oth_{target_chat_id}_channels")],
        [
            InlineKeyboardButton("📝 Permissions", callback_data=f"oth_{target_chat_id}_perms"),
            InlineKeyboardButton("🔍 Log Channel", callback_data=f"oth_{target_chat_id}_log"),
        ],
        [
            InlineKeyboardButton("◀️ Back", callback_data=f"mg_{target_chat_id}"),
            InlineKeyboardButton("✅ Close", callback_data="mg_close"),
            InlineKeyboardButton("🇬🇧 Lang", callback_data=f"cfg_{target_chat_id}_lang"),
        ],
    ])
    await query.edit_message_text(
        f"<b>Group:</b> {title}\n\n<i>Select one of the settings that you want to change.</i>",
        reply_markup=keyboard,
        parse_mode="HTML",
    )


async def show_masked_users_menu(query, target_chat_id):
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (target_chat_id,))
        row = conn.execute("SELECT masked_on, masked_del FROM settings WHERE chat_id=?", (target_chat_id,)).fetchone()
    m_on, m_del = row if row else (0, 0)
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✖️ Turn off", callback_data=f"msk_{target_chat_id}_off", api_kwargs={"style": "danger"}),
            InlineKeyboardButton("✔️ Turn on", callback_data=f"msk_{target_chat_id}_on", api_kwargs={"style": "success"}),
        ],
        [InlineKeyboardButton("🗑 Delete Messages ✅" if m_del else "🗑 Delete Messages ❌", callback_data=f"msk_{target_chat_id}_del")],
        [
            InlineKeyboardButton("🔙 Back", callback_data=f"oth_{target_chat_id}_menu"),
            InlineKeyboardButton("🔆 Exceptions", callback_data=f"msk_{target_chat_id}_exc"),
        ],
    ])
    await query.edit_message_text(
        f"😶‍🌫️ <b>Masked users</b>\n\n💡 Status: <b>{'Active ✅' if m_on else 'Deactivated'}</b>",
        reply_markup=keyboard,
        parse_mode="HTML",
    )
async def panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    try:
        data = query.data

        if data == "noop":
            return await query.answer()
        if data.startswith("sppop_"):
            return await query.answer(data.split("_", 1)[1], show_alert=True)
        if data == "sprules_show":
            return await query.answer("📜 Please follow all group rules.", show_alert=True)
        if data == "spdel_msg":
            await query.answer("Message deleted")
            try:
                return await query.message.delete()
            except Exception:
                return
        if data.startswith("spcmd_"):
            return await query.answer(f"Command: {data.split('_', 1)[1]}", show_alert=True)

        if data == "mg_close":
            await query.answer("Closed")
            return await query.message.delete()
        if data.startswith("mgpage_"):
            await query.answer()
            return await send_manage_groups(update, context, page=int(data.split("_")[1]), edit=True)
        if data.startswith("mg_"):
            await query.answer()
            return await show_group_settings_menu(query, int(data.split("_")[1]))

        if data.startswith("cfg_") and data.endswith("_welcome"):
            await query.answer()
            return await show_welcome_menu(query, int(data.split("_")[1]))
        if data.startswith("cfg_") and data.endswith("_approval"):
            await query.answer()
            return await show_approval_menu(query, int(data.split("_")[1]))

        if data.startswith("cfg_"):
            parts = data.split("_", 2)
            cid, key = int(parts[1]), parts[2]
            toggles = {
                "antispam": "Anti-Spam", "antiflood": "Anti-Flood", "goodbye": "Goodbye",
                "captcha": "Captcha", "blocks": "Blocks", "media_lock": "Media Lock",
                "porn_lock": "Porn Filter", "warns": "Warns", "night_mode": "Night Mode",
                "link_lock": "Link Lock", "guardian": "Guardian Bot", "del_msgs": "Deleting Messages",
            }
            if key in toggles:
                with db() as conn:
                    conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (cid,))
                    cur = conn.execute(f"SELECT {key} FROM settings WHERE chat_id=?", (cid,)).fetchone()[0] or 0
                    new_val = 0 if cur else 1
                    conn.execute(f"UPDATE settings SET {key}=? WHERE chat_id=?", (new_val, cid))
                return await query.answer(f"{toggles[key]}: {'ON ✅' if new_val else 'OFF ❌'}", show_alert=True)
            return await query.answer("⚙️ Setting selected!", show_alert=True)

        if data.startswith("wm_"):
            parts = data.split("_")
            cid, act = int(parts[1]), parts[2]
            with db() as conn:
                conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (cid,))
                if act == "off":
                    conn.execute("UPDATE settings SET welcome_on=0 WHERE chat_id=?", (cid,))
                elif act == "on":
                    conn.execute("UPDATE settings SET welcome_on=1 WHERE chat_id=?", (cid,))
                elif act == "always":
                    conn.execute("UPDATE settings SET welcome_mode='always' WHERE chat_id=?", (cid,))
                elif act == "first":
                    conn.execute("UPDATE settings SET welcome_mode='first' WHERE chat_id=?", (cid,))
                elif act == "dellast":
                    cur = conn.execute("SELECT welcome_del_last FROM settings WHERE chat_id=?", (cid,)).fetchone()[0] or 0
                    conn.execute("UPDATE settings SET welcome_del_last=? WHERE chat_id=?", (0 if cur else 1, cid))
                elif act == "custom":
                    await query.answer()
                    return await show_welcome_customize_menu(query, cid)
            await query.answer("Updated!")
            return await show_welcome_menu(query, cid)

        if data.startswith("wc_"):
            parts = data.split("_")
            cid, act = int(parts[1]), parts[2]
            with db() as conn:
                conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (cid,))
                row = conn.execute(
                    "SELECT welcome, welcome_media, welcome_media_type, welcome_buttons, welcome_media_below FROM settings WHERE chat_id=?",
                    (cid,),
                ).fetchone()
            w_text, media_id, media_type, w_btns, w_below = row if row else ("", "", "photo", "", 0)
            default_tpl = (
                "𝐍𝐞𝐰 𝐌ᴇᴍʙᴇʀ 𝐉ᴏɪɴᴇᴅ\n\n𝐖ᴇʟᴄᴏᴍᴇ : \n\n𝐍ᴀᴍᴇ : {NAME} {SURNAME}\n\n"
                "𝐔𝐬ᴇʀ : {USERNAME}\n\n𝐈'ᴅ 𝐋ɪɴᴋ : {ID}\n\n𝐉ᴏɪɴᴇᴅ 𝐃ᴀᴛᴇ : {DATE}\n\n"
                "𝐉ᴏɪɴᴇᴅ 𝐃ᴀʏ : {WEEKDAY}\n\n𝐉ᴏɪɴᴇᴅ 𝐓ɪᴍᴇ : {TIME}"
            )

            if act == "below":
                with db() as conn:
                    conn.execute("UPDATE settings SET welcome_media_below=? WHERE chat_id=?", (0 if w_below else 1, cid))
                await query.answer("Updated")
                return await show_welcome_customize_menu(query, cid)
            elif act == "text":
                await query.answer()
                context.user_data["awaiting_welcome_text"] = cid
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("🚫 Remove message", callback_data=f"wc_{cid}_remove")],
                    [InlineKeyboardButton("❌ Cancel", callback_data=f"wc_{cid}_cancel")],
                ])
                prompt_text = (
                    f"<b>{query.from_user.first_name}, send now the message you want to set!</b>\n\n"
                    "You can use <b>HTML</b> and:\n"
                    "• <code>{ID}</code> = user ID\n"
                    "• <code>{NAME}</code> = user name\n"
                    "• <code>{SURNAME}</code> = user surname\n"
                    "• <code>{NAMESURNAME}</code> = name and surname\n"
                    "• <code>{LANG}</code> = user language\n"
                    "• <code>{DATE}</code> = current date\n"
                    "• <code>{TIME}</code> = current time\n"
                    "• <code>{WEEKDAY}</code> = week day\n"
                    "• <code>{MENTION}</code> = link to the user profile\n"
                    "• <code>{USERNAME}</code> = username\n"
                    "• <code>{GROUPNAME}</code> = group name\n"
                    "• <code>{RULES}</code> = group regulation"
                )
                return await query.edit_message_text(prompt_text, reply_markup=kb, parse_mode="HTML")
            elif act == "remove":
                context.user_data.pop("awaiting_welcome_text", None)
                with db() as conn:
                    conn.execute("UPDATE settings SET welcome='' WHERE chat_id=?", (cid,))
                await query.answer("Removed!")
                return await show_welcome_customize_menu(query, cid)
            elif act in ("cancel", "cancelmedia", "cancelbtns"):
                for k in ("awaiting_welcome_text", "awaiting_welcome_media", "awaiting_welcome_buttons"):
                    context.user_data.pop(k, None)
                await query.answer("Cancelled")
                return await show_welcome_customize_menu(query, cid)
            elif act == "seetext":
                await query.answer()
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("❎ Without Formatting", callback_data=f"wc_{cid}_seetextraw", api_kwargs={"style": "success"})],
                    [InlineKeyboardButton("🔙 Back", callback_data=f"wm_{cid}_custom")],
                ])
                return await query.edit_message_text(w_text or default_tpl, reply_markup=kb, parse_mode="HTML")
            elif act == "seetextraw":
                await query.answer()
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ With Formatting", callback_data=f"wc_{cid}_seetext", api_kwargs={"style": "success"})],
                    [InlineKeyboardButton("🔙 Back", callback_data=f"wm_{cid}_custom")],
                ])
                return await query.edit_message_text(w_text or default_tpl, reply_markup=kb)
            elif act == "media":
                await query.answer()
                context.user_data["awaiting_welcome_media"] = cid
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("🚫 Remove message", callback_data=f"wc_{cid}_removemedia")],
                    [InlineKeyboardButton("❌ Cancel", callback_data=f"wc_{cid}_cancelmedia")],
                ])
                return await query.edit_message_text("👉 <b>Send now the media</b> (photo, video, GIF, sticker).", reply_markup=kb, parse_mode="HTML")
            elif act == "removemedia":
                context.user_data.pop("awaiting_welcome_media", None)
                with db() as conn:
                    conn.execute("UPDATE settings SET welcome_media='', welcome_media_type='photo' WHERE chat_id=?", (cid,))
                await query.answer("Media removed!")
                return await show_welcome_customize_menu(query, cid)
            elif act == "seemedia":
                await query.answer()
                back_kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"wm_{cid}_custom")]])
                if media_id:
                    if media_type == "video":
                        return await context.bot.send_video(query.message.chat_id, video=media_id, reply_markup=back_kb)
                    if media_type == "animation":
                        return await context.bot.send_animation(query.message.chat_id, animation=media_id, reply_markup=back_kb)
                    if media_type == "sticker":
                        await context.bot.send_sticker(query.message.chat_id, sticker=media_id)
                        return await context.bot.send_message(query.message.chat_id, "⬆️ Current Sticker", reply_markup=back_kb)
                    return await context.bot.send_photo(query.message.chat_id, photo=media_id, reply_markup=back_kb)
                if os.path.exists(START_IMAGE):
                    with open(START_IMAGE, "rb") as photo:
                        return await context.bot.send_photo(query.message.chat_id, photo=photo, reply_markup=back_kb)
                return await query.answer("No media set.", show_alert=True)
            elif act == "btns":
                await query.answer()
                context.user_data["awaiting_welcome_buttons"] = cid
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("⚡ Create buttons easily", web_app=WebAppInfo(url=BUTTON_BUILDER_URL), api_kwargs={"style": "primary"})],
                    [InlineKeyboardButton("🚫 Remove Keyboard", callback_data=f"wc_{cid}_removebtns")],
                    [InlineKeyboardButton("❌ Cancel", callback_data=f"wc_{cid}_cancelbtns")],
                ])
                return await query.edit_message_text("👉 Send buttons: <code>Title - t.me/link</code>", reply_markup=kb, parse_mode="HTML")
            elif act == "removebtns":
                context.user_data.pop("awaiting_welcome_buttons", None)
                with db() as conn:
                    conn.execute("UPDATE settings SET welcome_buttons='' WHERE chat_id=?", (cid,))
                await query.answer("Buttons removed!")
                return await show_welcome_customize_menu(query, cid)
            elif act == "seebtns":
                await query.answer()
                return await query.edit_message_text("🔠 <b>Current Buttons:</b>", reply_markup=parse_custom_buttons(w_btns) or default_welcome_buttons(), parse_mode="HTML")
            elif act == "preview":
                await query.answer("Sending preview...")
                kb = parse_custom_buttons(w_btns) or default_welcome_buttons()
                cap = w_text or default_tpl
                dest = query.message.chat_id
                if media_id:
                    if media_type == "video":
                        return await context.bot.send_video(dest, video=media_id, caption=cap, reply_markup=kb, parse_mode="HTML")
                    if media_type == "animation":
                        return await context.bot.send_animation(dest, animation=media_id, caption=cap, reply_markup=kb, parse_mode="HTML")
                    if media_type == "sticker":
                        await context.bot.send_sticker(dest, sticker=media_id)
                        return await context.bot.send_message(dest, text=cap, reply_markup=kb, parse_mode="HTML")
                    return await context.bot.send_photo(dest, photo=media_id, caption=cap, reply_markup=kb, parse_mode="HTML")
                if os.path.exists(START_IMAGE):
                    with open(START_IMAGE, "rb") as photo:
                        return await context.bot.send_photo(dest, photo=photo, caption=cap, reply_markup=kb, parse_mode="HTML")
                return await context.bot.send_message(dest, text=cap, reply_markup=kb, parse_mode="HTML")
            elif act == "topic":
                return await query.answer("Default topic: General", show_alert=True)

        if data.startswith("ap_"):
            parts = data.split("_")
            cid, act = int(parts[1]), parts[2]
            with db() as conn:
                conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (cid,))
                if act == "off":
                    conn.execute("UPDATE settings SET approval=0 WHERE chat_id=?", (cid,))
                elif act == "on":
                    conn.execute("UPDATE settings SET approval=1 WHERE chat_id=?", (cid,))
                elif act == "pvt":
                    conn.execute("UPDATE settings SET approval_welcome='private' WHERE chat_id=?", (cid,))
                elif act == "grp":
                    conn.execute("UPDATE settings SET approval_welcome='group' WHERE chat_id=?", (cid,))
            await query.answer("Updated!")
            return await show_approval_menu(query, cid)

        if data.startswith("oth_"):
            parts = data.split("_", 2)
            cid, act = int(parts[1]), parts[2]
            if act == "menu":
                await query.answer()
                return await show_other_settings_menu(query, cid)
            if act == "masked":
                await query.answer()
                return await show_masked_users_menu(query, cid)
            if act == "banned":
                await query.answer()
                context.user_data["awaiting_banned_words"] = cid
                return await query.edit_message_text("Send banned keywords (one per line):", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"oth_{cid}_bannedcancel")]]))
            if act == "bannedremove":
                await query.answer()
                context.user_data["awaiting_remove_banned_words"] = cid
                return await query.edit_message_text("Send banned words to remove (one per line):", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"oth_{cid}_bannedremovecancel")]]))
            if act in ("bannedcancel", "bannedremovecancel"):
                context.user_data.pop("awaiting_banned_words", None)
                context.user_data.pop("awaiting_remove_banned_words", None)
                await query.answer("Cancelled")
                return await show_other_settings_menu(query, cid)
            return await query.answer("⚙️ Setting selected!", show_alert=True)

        if data.startswith("msk_"):
            parts = data.split("_")
            cid, act = int(parts[1]), parts[2]
            with db() as conn:
                conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (cid,))
                if act == "off":
                    conn.execute("UPDATE settings SET masked_on=0 WHERE chat_id=?", (cid,))
                elif act == "on":
                    conn.execute("UPDATE settings SET masked_on=1 WHERE chat_id=?", (cid,))
                elif act == "del":
                    cur = conn.execute("SELECT masked_del FROM settings WHERE chat_id=?", (cid,)).fetchone()[0] or 0
                    conn.execute("UPDATE settings SET masked_del=? WHERE chat_id=?", (0 if cur else 1, cid))
                elif act == "exc":
                    return await query.answer("Linked channel messages are auto-allowed.", show_alert=True)
            await query.answer("Updated!")
            return await show_masked_users_menu(query, cid)

    except Exception as e:
        logger.error("Callback error (%s): %s", query.data, e)
        await query.answer(f"⚠️ Error: {e}", show_alert=True)


async def handle_private_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private" or not update.effective_message:
        return

    ban_cid = context.user_data.get("awaiting_banned_words")
    if ban_cid:
        words = [w.strip().lower() for w in (update.effective_message.text or "").splitlines() if w.strip()]
        if words:
            with db() as conn:
                for w in words:
                    conn.execute("INSERT OR IGNORE INTO banned_words VALUES(?, ?)", (ban_cid, w))
            context.user_data.pop("awaiting_banned_words", None)
            return await update.effective_message.reply_text(f"✅ {len(words)} banned keyword(s) added!")

    rm_cid = context.user_data.get("awaiting_remove_banned_words")
    if rm_cid:
        words = [w.strip().lower() for w in (update.effective_message.text or "").splitlines() if w.strip()]
        if words:
            removed = 0
            with db() as conn:
                for w in words:
                    removed += conn.execute("DELETE FROM banned_words WHERE chat_id=? AND word=?", (rm_cid, w)).rowcount
            context.user_data.pop("awaiting_remove_banned_words", None)
            return await update.effective_message.reply_text(f"✅ {removed} banned keyword(s) removed!")

    btn_cid = context.user_data.get("awaiting_welcome_buttons")
    if btn_cid:
        raw = update.effective_message.text or ""
        if parse_custom_buttons(raw):
            with db() as conn:
                conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (btn_cid,))
                conn.execute("UPDATE settings SET welcome_buttons=? WHERE chat_id=?", (raw, btn_cid))
            context.user_data.pop("awaiting_welcome_buttons", None)
            return await update.effective_message.reply_text("✅ Welcome buttons saved!")
        return await update.effective_message.reply_text("❌ Invalid format! Example: `Title - t.me/link`", parse_mode="Markdown")

    txt_cid = context.user_data.get("awaiting_welcome_text")
    if txt_cid:
        new_text = update.effective_message.text_html or update.effective_message.text
        with db() as conn:
            conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (txt_cid,))
            conn.execute("UPDATE settings SET welcome=? WHERE chat_id=?", (new_text, txt_cid))
        context.user_data.pop("awaiting_welcome_text", None)
        return await update.effective_message.reply_text("✅ Welcome message saved!")


async def handle_welcome_media_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cid = context.user_data.get("awaiting_welcome_media")
    if not cid or update.effective_chat.type != "private":
        return
    msg = update.effective_message
    file_id, media_type = None, "photo"
    if msg.photo:
        file_id, media_type = msg.photo[-1].file_id, "photo"
    elif msg.video:
        file_id, media_type = msg.video.file_id, "video"
    elif msg.animation:
        file_id, media_type = msg.animation.file_id, "animation"
    elif msg.sticker:
        file_id, media_type = msg.sticker.file_id, "sticker"
    if not file_id:
        return

    with db() as conn:
                conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (cid,))
        conn.execute("UPDATE settings SET welcome_media=?, welcome_media_type=? WHERE chat_id=?", (file_id, media_type, cid))
        if msg.caption:
            conn.execute("UPDATE settings SET welcome=? WHERE chat_id=?", (msg.caption_html or msg.caption, cid))
    context.user_data.pop("awaiting_welcome_media", None)
    await msg.reply_text(f"✅ Welcome {media_type} saved!")


async def handle_webapp_data(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = update.effective_message.web_app_data.data
    cid = context.user_data.get("awaiting_welcome_buttons")
    if not cid or not data:
        return
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (cid,))
        conn.execute("UPDATE settings SET welcome_buttons=? WHERE chat_id=?", (data, cid))
    context.user_data.pop("awaiting_welcome_buttons", None)
    await update.effective_message.reply_text("✅ Buttons saved from visual editor!")


def main():
    setup_db()
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("reload", reload_group))
    app.add_handler(CommandHandler("settings", settings_cmd))
    app.add_handler(CommandHandler("add", add_filter))
    app.add_handler(CommandHandler("del", del_filter))
    app.add_handler(CommandHandler("filters", list_filters))
    app.add_handler(CommandHandler("broadcast", broadcast))

    app.add_handler(CallbackQueryHandler(panel_callback))
    app.add_handler(ChatJoinRequestHandler(handle_join_request))
    app.add_handler(ChatMemberHandler(track_bot_membership, ChatMemberHandler.MY_CHAT_MEMBER))

    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_new_member))
    app.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA, handle_webapp_data))
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & (filters.PHOTO | filters.VIDEO | filters.ANIMATION | filters.Sticker.ALL),
            handle_welcome_media_input,
        ),
        group=-2,
    )
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            handle_private_text_input,
        ),
        group=-2,
    )
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & filters.SenderChat.CHANNEL,
            check_masked_users,
        ),
        group=-1,
    )
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, check_banned_words), group=0)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, auto_filter_handler), group=1)

    print("🤖 Teach Guru Filter Bot is running...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
