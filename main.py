
import os
import sqlite3
import time
from collections import defaultdict, deque

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = 2117701445
DB = "filters.db"

spam_tracker = defaultdict(deque)


def setup_db():
    with sqlite3.connect(DB) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS filters (
                chat_id INTEGER,
                keyword TEXT,
                reply TEXT,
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
                antispam INTEGER DEFAULT 0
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


async def is_admin(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if not user or not chat:
        return False

    if user.id == OWNER_ID or chat.type == "private":
        return True

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False


def get_settings(chat_id):
    with sqlite3.connect(DB) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
            (chat_id,)
        )
        return conn.execute(
            "SELECT welcome, antispam FROM settings WHERE chat_id=?",
            (chat_id,)
        ).fetchone()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🤖 Teach Guru Filter Bot is online!\n\n"
        "Use /help to see commands."
    )


async def help_command(update, context):
    await update.effective_message.reply_text(
        "📚 Teach Guru Filter Bot Commands\n\n"
        "/add keyword reply - Add text filter\n"
        "/del keyword - Delete filter\n"
        "/filters - Show filters\n"
        "/addmedia type reply - Add media reply\n"
        "/welcome message - Set welcome message\n"
        "/antispam on/off - Anti-spam control\n"
        "/panel - Admin control panel\n"
        "/stats - Bot statistics (Owner only)\n"
        "/help - Help"
    )


async def add_filter(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    if len(context.args) < 2:
        return await update.effective_message.reply_text(
            "Usage: /add hello Hello! Welcome."
        )

    keyword = context.args[0].lower()
    reply = " ".join(context.args[1:])

    with sqlite3.connect(DB) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO filters VALUES (?, ?, ?)",
            (update.effective_chat.id, keyword, reply)
        )

    await update.effective_message.reply_text(f"✅ Filter added: {keyword}")


async def delete_filter(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    if not context.args:
        return await update.effective_message.reply_text("Usage: /del keyword")

    keyword = context.args[0].lower()

    with sqlite3.connect(DB) as conn:
        cursor = conn.execute(
            "DELETE FROM filters WHERE chat_id=? AND keyword=?",
            (update.effective_chat.id, keyword)
        )
        conn.execute(
            "DELETE FROM button_filters WHERE chat_id=? AND keyword=?",
            (update.effective_chat.id, keyword)
        )

    await update.effective_message.reply_text(
        "✅ Deleted." if cursor.rowcount else "❌ Filter not found."
    )


async def list_filters(update, context):
    with sqlite3.connect(DB) as conn:
        rows = conn.execute(
            "SELECT keyword FROM filters WHERE chat_id=? ORDER BY keyword",
            (update.effective_chat.id,)
        ).fetchall()

    if not rows:
        return await update.effective_message.reply_text("No filters added yet.")

    await update.effective_message.reply_text(
        "📋 Filters:\n" + "\n".join(row[0] for row in rows)
    )


async def add_button(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    raw = update.effective_message.text.partition(" ")[2]
    parts = [x.strip() for x in raw.split("|")]

    if len(parts) != 4 or not parts[0] or not parts[1] or not parts[2] or not parts[3].startswith(("https://", "http://")):
        return await update.effective_message.reply_text(
            "Format:\n/addbutton keyword | reply | button text | https://example.com"
        )

    keyword, reply, button_text, button_url = parts

    with sqlite3.connect(DB) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO button_filters VALUES (?, ?, ?, ?, ?)",
            (update.effective_chat.id, keyword.lower(), reply, button_text, button_url)
        )

    await update.effective_message.reply_text("✅ Button filter added.")


async def add_media(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    if len(context.args) < 2:
        return await update.effective_message.reply_text(
            "Usage: /addmedia photo Welcome photo users!"
        )

    media_type = context.args[0].lower()
    if media_type not in ("photo", "video", "apk", "pdf", "document"):
        return await update.effective_message.reply_text(
            "Types: photo, video, apk, pdf, document"
        )

    reply = " ".join(context.args[1:])

    with sqlite3.connect(DB) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO media_filters VALUES (?, ?, ?)",
            (update.effective_chat.id, media_type, reply)
        )

    await update.effective_message.reply_text(f"✅ {media_type} reply saved.")


async def auto_media(update, context):
    message = update.effective_message
    if not message:
        return

    media_type = None

    if message.photo:
        media_type = "photo"
    elif message.video:
        media_type = "video"
    elif message.document:
        filename = (message.document.file_name or "").lower()
        if filename.endswith(".apk"):
            media_type = "apk"
        elif filename.endswith(".pdf"):
            media_type = "pdf"
        else:
            media_type = "document"

    if not media_type:
        return

    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT reply FROM media_filters WHERE chat_id=? AND media_type=?",
            (update.effective_chat.id, media_type)
        ).fetchone()

    if row:
        await message.reply_text(row[0])


async def auto_filter(update, context):
    message = update.effective_message
    if not message or not message.text:
        return

    chat_id = update.effective_chat.id
    text = message.text.lower()

    with sqlite3.connect(DB) as conn:
        buttons = conn.execute(
            "SELECT keyword, reply, button_text, button_url "
            "FROM button_filters WHERE chat_id=?",
            (chat_id,)
        ).fetchall()

        rows = conn.execute(
            "SELECT keyword, reply FROM filters WHERE chat_id=?",
            (chat_id,)
        ).fetchall()

    for keyword, reply, button_text, button_url in buttons:
        if keyword in text:
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton(button_text, url=button_url)
            ]])
            await message.reply_text(reply, reply_markup=keyboard)
            return

    for keyword, reply in rows:
        if keyword in text:
            await message.reply_text(reply)
            return


async def welcome_new_member(update, context):
    result = update.chat_member
    if not result:
        return

    old = result.old_chat_member
    new = result.new_chat_member

    if old.status in ("left", "kicked") and new.status in ("member", "restricted"):
        with sqlite3.connect(DB) as conn:
            row = conn.execute(
                "SELECT welcome FROM settings WHERE chat_id=?",
                (update.effective_chat.id,)
            ).fetchone()

        if row and row[0]:
            await context.bot.send_message(
                update.effective_chat.id,
                row[0].replace("{name}", new.user.first_name)
            )


async def set_welcome(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    message = update.effective_message.text.partition(" ")[2].strip()
    if not message:
        return await update.effective_message.reply_text(
            "Usage: /welcome Welcome {name}!"
        )

    with sqlite3.connect(DB) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
            (update.effective_chat.id,)
        )
        conn.execute(
            "UPDATE settings SET welcome=? WHERE chat_id=?",
            (message, update.effective_chat.id)
        )

    await update.effective_message.reply_text("✅ Welcome message saved.")


async def antispam(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    if not context.args or context.args[0].lower() not in ("on", "off"):
        return await update.effective_message.reply_text("Usage: /antispam on/off")

    enabled = 1 if context.args[0].lower() == "on" else 0

    with sqlite3.connect(DB) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
            (update.effective_chat.id,)
        )
        conn.execute(
            "UPDATE settings SET antispam=? WHERE chat_id=?",
            (enabled, update.effective_chat.id)
        )

    await update.effective_message.reply_text(
        "🛡 Anti-spam enabled." if enabled else "Anti-spam disabled."
    )


async def anti_spam_check(update, context):
    message = update.effective_message
    if not message or not update.effective_user:
        return

    _, enabled = get_settings(update.effective_chat.id)
    if not enabled:
        return

    if await is_admin(update, context):
        return

    now = time.monotonic()
    queue = spam_tracker[(update.effective_chat.id, update.effective_user.id)]
    queue.append(now)

    while queue and now - queue[0] > 10:
        queue.popleft()

    if len(queue) > 5:
        try:
            await message.delete()
        except Exception:
            pass


async def panel(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 View Filters", callback_data="panel_filters")],
        [InlineKeyboardButton("📊 Bot Statistics", callback_data="panel_stats")],
        [InlineKeyboardButton("🛡 Anti-spam ON", callback_data="panel_spam_on"),
         InlineKeyboardButton("Anti-spam OFF", callback_data="panel_spam_off")],
    ])

    await update.effective_message.reply_text(
        "⚙️ Teach Guru Admin Panel",
        reply_markup=keyboard
    )


async def panel_callback(update, context):
    query = update.callback_query
    await query.answer()

    if not await is_admin(update, context):
        return await query.edit_message_text("❌ Admin only.")

    chat_id = update.effective_chat.id

    if query.data == "panel_filters":
        with sqlite3.connect(DB) as conn:
            rows = conn.execute(
                "SELECT keyword FROM filters WHERE chat_id=?",
                (chat_id,)
            ).fetchall()
        result = "\n".join(r[0] for r in rows) or "No filters."
        await query.edit_message_text("📋 Filters:\n" + result)

    elif query.data in ("panel_spam_on", "panel_spam_off"):
        enabled = 1 if query.data.endswith("_on") else 0
        with sqlite3.connect(DB) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO settings (chat_id) VALUES (?)",
                (chat_id,)
            )
            conn.execute(
                "UPDATE settings SET antispam=? WHERE chat_id=?",
                (enabled, chat_id)
            )
        await query.edit_message_text(
            "🛡 Anti-spam enabled." if enabled else "Anti-spam disabled."
        )

    elif query.data == "panel_stats":
        with sqlite3.connect(DB) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM filters WHERE chat_id=?",
                (chat_id,)
            ).fetchone()[0]
        await query.edit_message_text(f"📊 Filters in this chat: {count}")


async def stats(update, context):
    if not update.effective_user or update.effective_user.id != OWNER_ID:
        return await update.effective_message.reply_text("❌ Owner only.")

    with sqlite3.connect(DB) as conn:
        total_filters = conn.execute("SELECT COUNT(*) FROM filters").fetchone()[0]
        total_chats = conn.execute("SELECT COUNT(DISTINCT chat_id) FROM filters").fetchone()[0]
        media_count = conn.execute("SELECT COUNT(*) FROM media_filters").fetchone()[0]

    await update.effective_message.reply_text(
        "📊 Teach Guru Bot Statistics\n\n"
        f"Text filters: {total_filters}\n"
        f"Groups with filters: {total_chats}\n"
        f"Media replies: {media_count}"
    )


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN missing. Set BOT_TOKEN in hosting environment.")

    setup_db()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("add", add_filter))
    app.add_handler(CommandHandler("del", delete_filter))
    app.add_handler(CommandHandler("filters", list_filters))
    app.add_handler(CommandHandler("addbutton", add_button))
    app.add_handler(CommandHandler("addmedia", add_media))
    app.add_handler(CommandHandler("welcome", set_welcome))
    app.add_handler(CommandHandler("antispam", antispam))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("stats", stats))

    app.add_handler(CallbackQueryHandler(panel_callback))
    app.add_handler(ChatMemberHandler(welcome_new_member, ChatMemberHandler.CHAT_MEMBER))

    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        anti_spam_check
    ), group=0)
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        auto_filter
    ), group=1)
    app.add_handler(MessageHandler(
        filters.PHOTO | filters.VIDEO | filters.Document.ALL,
        auto_media
    ), group=1)

    print("Teach Guru Filter Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
