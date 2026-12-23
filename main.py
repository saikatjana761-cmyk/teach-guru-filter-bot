import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
    ChatMemberUpdated,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    ChatMemberHandler,
    filters,
)

# India Standard Time (IST = UTC+5:30)
IST = timezone(timedelta(hours=5, minutes=30))
# ================= CONFIGURATION =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
OWNER_ID = 2117701445
DB_NAME = "filters.db"
UPDATES_CHANNEL = "https://t.me/sellguru0334y"
SUPPORT_BOT = "https://t.me/Loveguru0334y_bot"
# ================= DATABASE SETUP =================
def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()

    # Filters table
    c.execute("""CREATE TABLE IF NOT EXISTS filters (
                    chat_id INTEGER,
                    keyword TEXT,
                    content TEXT,
                    file_id TEXT,
                    media_type TEXT,
                    PRIMARY KEY (chat_id, keyword)
                )""")

    # Group settings table
    c.execute("""CREATE TABLE IF NOT EXISTS chat_settings (
                    chat_id INTEGER PRIMARY KEY,
                    auto_filter INTEGER DEFAULT 1,
                    antispam INTEGER DEFAULT 0,
                    welcome_enabled INTEGER DEFAULT 1,
                    welcome_text TEXT DEFAULT '👋 Welcome {first} to {chat}! Enjoy your stay.',
                    chat_title TEXT DEFAULT ''
                )""")

    # Registered users for stats/broadcast
    c.execute("""CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    first_name TEXT
                )""")

    conn.commit()
    conn.close()
def ensure_chat(chat_id: int, title: str = ""):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "INSERT OR IGNORE INTO chat_settings (chat_id, chat_title) VALUES (?, ?)",
        (chat_id, title),
    )
    if title:
        c.execute(
            "UPDATE chat_settings SET chat_title = ? WHERE chat_id = ?",
            (title, chat_id),
        )
    conn.commit()
    conn.close()


def register_user(user):
    if not user:
        return
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "REPLACE INTO users (user_id, first_name) VALUES (?, ?)",
        (user.id, user.first_name),
    )
    conn.commit()
    conn.close()
# ================= HELPER FUNCTIONS =================
async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    user = update.effective_user
    if not user:
        return False
    if user.id == OWNER_ID or chat.type == "private":
        return True
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ["creator", "administrator"]
    except Exception:
        return False


def parse_buttons(text: str):
    if not text:
        return "", None

    pattern = r"\[([^\]]+)\]\(buttonurl://([^\s\)]+)\)"
    keyboard = []

    def replace_func(match):
        btn_text = match.group(1).strip()
        raw_url = match.group(2).strip()
        same_line = False
        if raw_url.endswith(":same"):
            same_line = True
            raw_url = raw_url[:-5]

        button = InlineKeyboardButton(btn_text, url=raw_url)
        if same_line and keyboard:
            keyboard[-1].append(button)
        else:
            keyboard.append([button])
        return ""

    clean_text = re.sub(pattern, replace_func, text).strip()
    reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
    return clean_text, reply_markup
def format_placeholders(text: str, user, chat) -> str:
    now = datetime.now(IST)
    full_name = (user.full_name or user.first_name or "User") if user else "User"
    username = f"@{user.username}" if (user and user.username) else "No Username"
    user_id = str(user.id) if user else ""
    id_link = f'<a href="tg://user?id={user.id}">{user.id}</a>' if user else ""

    return (
        text.replace("{first}", user.first_name or "User" if user else "User")
        .replace("{name}", full_name)
        .replace("{mention}", user.mention_html() if user else "User")
        .replace("{username}", username)
        .replace("{id}", user_id)
        .replace("{id_link}", id_link)
        .replace("{chat}", chat.title or "Group")
        .replace("{date}", now.strftime("%d.%m.%y"))
        .replace("{day}", now.strftime("%A"))
        .replace("{time}", now.strftime("%I:%M:%S %p"))
    )


def get_start_image():
    for fname in ["welcome.jpg", "welcome.png"]:
        if os.path.exists(fname):
            return fname
    return None
# ================= BASIC COMMANDS =================
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    register_user(user)
    if chat.type != "private":
        ensure_chat(chat.id, chat.title or "")

    welcome_text = (
        f"👋 **Hello {user.first_name}, welcome to T€ÄÇH̾ ǤǗ𝐑Ǘ Filter Bot!**\n\n"
        "I am an advanced group filter and management bot powered by **T€ÄÇH̾ ǤǗ𝐑Ǘ**.\n\n"
        "**Features:**\n"
        "• Text, photo, video, document & sticker filters\n"
        "• Rose-style inline URL buttons (`:same` row support)\n"
        "• Custom welcome messages with photo & dynamic placeholders\n"
        "• Anti-spam link protection & admin panel\n\n"
        "Use `/help` to see all available commands."
    )

    keyboard = [
        [
            InlineKeyboardButton("📢 Updates Channel", url=UPDATES_CHANNEL),
            InlineKeyboardButton("💬 Support", url=SUPPORT_BOT),
        ],
        [
            InlineKeyboardButton(
                "➕ Add Me To Your Group",
                url=f"https://t.me/{context.bot.username}?startgroup=true",
            )
        ],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    img_path = get_start_image()
    if img_path:
        with open(img_path, "rb") as photo:
            await update.message.reply_photo(
                photo=photo,
                caption=welcome_text,
                parse_mode="Markdown",
                reply_markup=reply_markup,
            )
    else:
        await update.message.reply_text(
            welcome_text, parse_mode="Markdown", reply_markup=reply_markup
        )
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = (
        "**T€ÄÇH̾ ǤǗ𝐑Ǘ Bot — Commands Guide**\n\n"
        "**Filters (Admin):**\n"
        "`/filter keyword reply` — Save a text/button filter\n"
        "`/filter keyword` (reply to media) — Save photo/video/doc/sticker filter\n"
        "`/stop keyword` — Delete a filter\n"
        "`/filters` — List all active filters\n"
        "`/auto on` | `/auto off` — Toggle auto-filter replies\n\n"
        "**Group Management (Admin):**\n"
        "`/welcome text` — Set custom welcome message\n"
        "`/welcome on` | `/welcome off` — Toggle welcome messages\n"
        "`/antispam on` | `/antispam off` — Delete links from non-admins\n"
        "`/panel` — Open interactive group settings panel\n\n"
        "**Owner Commands:**\n"
        "`/stats` — View total users, groups & filters\n"
        "`/broadcast text` — Broadcast message to all saved groups/users\n\n"
        "**Placeholders:** `{first}`, `{name}`, `{username}`, `{id}`, `{id_link}`, `{chat}`, `{date}`, `{day}`, `{time}`\n"
        "**Button Format:** `[Name](buttonurl://https://example.com)`\n"
        "**Same Row Button:** `[Name](buttonurl://https://example.com:same)`"
    )
    await update.message.reply_text(help_text, parse_mode="Markdown")
# ================= FILTER COMMANDS =================
async def add_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("This command is for admins only.")
        return

    chat = update.effective_chat
    ensure_chat(chat.id, chat.title or "")
    args = update.message.text.split(None, 2)

    if len(args) < 2:
        await update.message.reply_text(
            "Usage:\n"
            "1. `/filter keyword reply text`\n"
            "2. Reply to a photo/video/file/sticker with `/filter keyword`",
            parse_mode="Markdown",
        )
        return

    keyword = args[1].lower()
    content = ""
    file_id = None
    media_type = "text"

    if update.message.reply_to_message:
        replied = update.message.reply_to_message
        content = replied.caption or replied.text or ""
        if replied.photo:
            file_id = replied.photo[-1].file_id
            media_type = "photo"
        elif replied.video:
            file_id = replied.video.file_id
            media_type = "video"
        elif replied.document:
            file_id = replied.document.file_id
            media_type = "document"
        elif replied.sticker:
            file_id = replied.sticker.file_id
            media_type = "sticker"
    elif len(args) >= 3:
        content = args[2]
    else:
        await update.message.reply_text(
            "Please provide reply text or reply to a message/media."
        )
        return

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "REPLACE INTO filters (chat_id, keyword, content, file_id, media_type) VALUES (?, ?, ?, ?, ?)",
        (chat.id, keyword, content, file_id, media_type),
    )
    conn.commit()
    conn.close()

    await update.message.reply_text(
        f"✅ Filter `{keyword}` saved successfully.", parse_mode="Markdown"
    )
async def stop_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: `/stop keyword`", parse_mode="Markdown"
        )
        return

    keyword = context.args[0].lower()
    chat_id = update.effective_chat.id

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "DELETE FROM filters WHERE chat_id = ? AND keyword = ?",
        (chat_id, keyword),
    )
    deleted = c.rowcount
    conn.commit()
    conn.close()

    if deleted:
        await update.message.reply_text(
            f"🗑️ Filter `{keyword}` deleted.", parse_mode="Markdown"
        )
    else:
        await update.message.reply_text(
            f"No filter found named `{keyword}`.", parse_mode="Markdown"
        )


async def list_filters(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT keyword FROM filters WHERE chat_id = ?", (chat_id,))
    rows = c.fetchall()
    conn.close()

    if not rows:
        await update.message.reply_text("No filters are set in this chat.")
        return

    filter_list = "\n".join([f"• `{row[0]}`" for row in rows])
    await update.message.reply_text(
        f"**Active filters in this chat:**\n\n{filter_list}",
        parse_mode="Markdown",
    )
# ================= SETTINGS & PANEL =================
async def auto_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    chat = update.effective_chat
    ensure_chat(chat.id, chat.title or "")

    if not context.args or context.args[0].lower() not in ["on", "off"]:
        await update.message.reply_text("Usage: `/auto on` or `/auto off`", parse_mode="Markdown")
        return

    val = 1 if context.args[0].lower() == "on" else 0
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE chat_settings SET auto_filter = ? WHERE chat_id = ?", (val, chat.id))
    conn.commit()
    conn.close()

    status = "enabled" if val else "disabled"
    await update.message.reply_text(f"Auto-filter {status}.")


async def antispam_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    chat = update.effective_chat
    ensure_chat(chat.id, chat.title or "")

    if not context.args or context.args[0].lower() not in ["on", "off"]:
        await update.message.reply_text("Usage: `/antispam on` or `/antispam off`", parse_mode="Markdown")
        return

    val = 1 if context.args[0].lower() == "on" else 0
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE chat_settings SET antispam = ? WHERE chat_id = ?", (val, chat.id))
    conn.commit()
    conn.close()

    status = "enabled" if val else "disabled"
    await update.message.reply_text(f"Anti-spam link blocker {status}.")


async def welcome_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    chat = update.effective_chat
    ensure_chat(chat.id, chat.title or "")

    args = update.message.text.split(None, 1)
    if len(args) < 2:
        await update.message.reply_text(
            "Usage:\n`/welcome on` | `/welcome off`\n`/welcome Welcome {first} to {chat}!`",
            parse_mode="Markdown",
        )
        return

    val = args[1].strip()
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if val.lower() == "on":
        c.execute("UPDATE chat_settings SET welcome_enabled = 1 WHERE chat_id = ?", (chat.id,))
        msg = "Welcome messages enabled."
    elif val.lower() == "off":
        c.execute("UPDATE chat_settings SET welcome_enabled = 0 WHERE chat_id = ?", (chat.id,))
        msg = "Welcome messages disabled."
    else:
        c.execute(
            "UPDATE chat_settings SET welcome_text = ?, welcome_enabled = 1 WHERE chat_id = ?",
            (val, chat.id),
        )
        msg = "Custom welcome message saved and enabled."
    conn.commit()
    conn.close()

    await update.message.reply_text(msg)
async def panel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("Admins only.")
        return

    chat = update.effective_chat
    ensure_chat(chat.id, chat.title or "")
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "SELECT auto_filter, antispam, welcome_enabled FROM chat_settings WHERE chat_id = ?",
        (chat.id,),
    )
    auto_f, antispam, welcome = c.fetchone()
    conn.close()

    keyboard = [
        [
            InlineKeyboardButton(
                f"Auto-Filter: {'✅ ON' if auto_f else '❌ OFF'}",
                callback_data="toggle_auto",
            )
        ],
        [
            InlineKeyboardButton(
                f"Anti-Spam: {'✅ ON' if antispam else '❌ OFF'}",
                callback_data="toggle_antispam",
            )
        ],
        [
            InlineKeyboardButton(
                f"Welcome: {'✅ ON' if welcome else '❌ OFF'}",
                callback_data="toggle_welcome",
            )
        ],
    ]
    await update.message.reply_text(
        f"**Settings Panel — {chat.title or 'This Chat'}**",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
    )


async def panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await is_admin(update, context):
        await query.answer("Admins only!", show_alert=True)
        return

    chat = update.effective_chat
    ensure_chat(chat.id, chat.title or "")
    data = query.data

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "SELECT auto_filter, antispam, welcome_enabled FROM chat_settings WHERE chat_id = ?",
        (chat.id,),
    )
    auto_f, antispam, welcome = c.fetchone()

    if data == "toggle_auto":
        auto_f = 0 if auto_f else 1
        c.execute("UPDATE chat_settings SET auto_filter = ? WHERE chat_id = ?", (auto_f, chat.id))
    elif data == "toggle_antispam":
        antispam = 0 if antispam else 1
        c.execute("UPDATE chat_settings SET antispam = ? WHERE chat_id = ?", (antispam, chat.id))
    elif data == "toggle_welcome":
        welcome = 0 if welcome else 1
        c.execute("UPDATE chat_settings SET welcome_enabled = ? WHERE chat_id = ?", (welcome, chat.id))

    conn.commit()
    conn.close()

    keyboard = [
        [
            InlineKeyboardButton(
                f"Auto-Filter: {'✅ ON' if auto_f else '❌ OFF'}",
                callback_data="toggle_auto",
            )
        ],
        [
            InlineKeyboardButton(
                f"Anti-Spam: {'✅ ON' if antispam else '❌ OFF'}",
                callback_data="toggle_antispam",
            )
        ],
        [
            InlineKeyboardButton(
                f"Welcome: {'✅ ON' if welcome else '❌ OFF'}",
                callback_data="toggle_welcome",
            )
        ],
    ]
    await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(keyboard))
    await query.answer("Setting updated!")
# ================= OWNER COMMANDS =================
async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users")
    users_count = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM chat_settings")
    chats_count = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM filters")
    filters_count = c.fetchone()[0]
    conn.close()

    await update.message.reply_text(
        f"**T€ÄÇH̾ ǤǗ𝐑Ǘ Bot Stats**\n\n"
        f"• Users: `{users_count}`\n"
        f"• Chats: `{chats_count}`\n"
        f"• Total Filters: `{filters_count}`",
        parse_mode="Markdown",
    )


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return

    args = update.message.text.split(None, 1)
    if len(args) < 2 and not update.message.reply_to_message:
        await update.message.reply_text("Usage: `/broadcast message` or reply to a message.", parse_mode="Markdown")
        return

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT chat_id FROM chat_settings")
    chats = [row[0] for row in c.fetchall()]
    conn.close()

    sent = 0
    failed = 0
    replied = update.message.reply_to_message
    text = args[1] if len(args) >= 2 else ""

    for cid in chats:
        try:
            if replied:
                await replied.copy(chat_id=cid)
            else:
                await context.bot.send_message(chat_id=cid, text=text)
            sent += 1
        except Exception:
            failed += 1

    await update.message.reply_text(f"Broadcast finished.\n✅ Sent: {sent}\n❌ Failed: {failed}")
# ================= WELCOME EVENT =================
async def welcome_new_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    ensure_chat(chat.id, chat.title or "")

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "SELECT welcome_enabled, welcome_text FROM chat_settings WHERE chat_id = ?",
        (chat.id,),
    )
    row = c.fetchone()
    conn.close()

    if not row or not row[0]:
        return

    welcome_template = row[1]
    img_path = get_start_image()

    for member in update.message.new_chat_members:
        if member.is_bot:
            continue
        register_user(member)
        formatted = format_placeholders(welcome_template, member, chat)
        clean_text, reply_markup = parse_buttons(formatted)

        if img_path:
            with open(img_path, "rb") as photo:
                await update.message.reply_photo(
                    photo=photo,
                    caption=clean_text,
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                )
        else:
            await update.message.reply_text(
                clean_text,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
# ================= MESSAGE HANDLER =================
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    chat = update.effective_chat
    user = update.effective_user
    text = update.message.text
    register_user(user)
    if chat.type != "private":
        ensure_chat(chat.id, chat.title or "")

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        "SELECT auto_filter, antispam FROM chat_settings WHERE chat_id = ?",
        (chat.id,),
    )
    settings = c.fetchone()
    auto_filter = settings[0] if settings else 1
    antispam = settings[1] if settings else 0

    # Anti-spam link check (ignores admins)
    if antispam and chat.type != "private":
        if not await is_admin(update, context):
            if re.search(r"(https?://\S+|t\.me/\S+|www\.\S+)", text, re.IGNORECASE):
                try:
                    await update.message.delete()
                except Exception:
                    pass
                conn.close()
                return

    if not auto_filter:
        conn.close()
        return

    c.execute(
        "SELECT keyword, content, file_id, media_type FROM filters WHERE chat_id = ?",
        (chat.id,),
    )
    rows = c.fetchall()
    conn.close()

    lower_text = text.lower()
    for keyword, content, file_id, media_type in rows:
        if re.search(rf"\b{re.escape(keyword)}\b", lower_text):
            formatted = format_placeholders(content, user, chat)
            clean_text, reply_markup = parse_buttons(formatted)

            if media_type == "photo":
                await update.message.reply_photo(
                    photo=file_id, caption=clean_text, reply_markup=reply_markup
                )
            elif media_type == "video":
                await update.message.reply_video(
                    video=file_id, caption=clean_text, reply_markup=reply_markup
                )
            elif media_type == "document":
                await update.message.reply_document(
                    document=file_id, caption=clean_text, reply_markup=reply_markup
                )
            elif media_type == "sticker":
                await update.message.reply_sticker(sticker=file_id)
            else:
                await update.message.reply_text(
                    text=clean_text, reply_markup=reply_markup
                )
            break


# ================= MAIN =================
def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    # Basic
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))

    # Filters
    app.add_handler(CommandHandler("filter", add_filter))
    app.add_handler(CommandHandler("stop", stop_filter))
    app.add_handler(CommandHandler("filters", list_filters))

    # Settings & Panel
    app.add_handler(CommandHandler("auto", auto_toggle))
    app.add_handler(CommandHandler("antispam", antispam_toggle))
    app.add_handler(CommandHandler("welcome", welcome_command))
    app.add_handler(CommandHandler("panel", panel_command))
    app.add_handler(CallbackQueryHandler(panel_callback, pattern="^toggle_"))

    # Owner
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))

    # Events & Messages
    app.add_handler(
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_new_member)
    )
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler)
    )

    print("T€ÄÇH̾ ǤǗ𝐑Ǘ Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
