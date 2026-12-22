import os
import sqlite3
import time
from collections import defaultdict, deque

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ChatMemberHandler,
    ContextTypes, filters
)

TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = 2117701445
DB = "filters.db"

spam_tracker = defaultdict(deque)


def db():
    return sqlite3.connect(DB)


def setup_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS filters(
                chat_id INTEGER, keyword TEXT, reply TEXT,
                PRIMARY KEY(chat_id, keyword))
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS media_filters(
                chat_id INTEGER, media_type TEXT, reply TEXT,
                PRIMARY KEY(chat_id, media_type))
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings(
                chat_id INTEGER PRIMARY KEY,
                welcome TEXT DEFAULT '',
                antispam INTEGER DEFAULT 0,
                auto_filter INTEGER DEFAULT 1)
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS button_filters(
                chat_id INTEGER, keyword TEXT, reply TEXT,
                button_text TEXT, button_url TEXT,
                PRIMARY KEY(chat_id, keyword))
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_config(
                key TEXT PRIMARY KEY, value TEXT)
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS start_buttons(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                button_text TEXT, button_url TEXT,
                position INTEGER)
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats(
                chat_id INTEGER PRIMARY KEY,
                chat_type TEXT, title TEXT)
        """)

        columns = [
            x[1] for x in conn.execute(
                "PRAGMA table_info(settings)"
            ).fetchall()
        ]
        if "auto_filter" not in columns:
            conn.execute(
                "ALTER TABLE settings ADD COLUMN auto_filter INTEGER DEFAULT 1"
            )


def track_chat(update):
    chat = update.effective_chat
    if not chat:
        return

    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO chats VALUES (?, ?, ?)",
            (chat.id, chat.type, chat.title or chat.first_name or "")
        )


def get_settings(chat_id):
    with db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings(chat_id) VALUES(?)",
            (chat_id,)
        )
        return conn.execute(
            "SELECT welcome, antispam, auto_filter FROM settings WHERE chat_id=?",
            (chat_id,)
        ).fetchone()


def get_config(key, default=""):
    with db() as conn:
        row = conn.execute(
            "SELECT value FROM bot_config WHERE key=?", (key,)
        ).fetchone()
    return row[0] if row else default


def set_config(key, value):
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO bot_config VALUES (?, ?)",
            (key, value)
        )


def is_owner(update):
    return bool(update.effective_user and update.effective_user.id == OWNER_ID)


async def is_admin(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if not user or not chat:
        return False
    if user.id == OWNER_ID:
        return True
    if chat.type == "private":
        return False

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False


async def start(update, context):
    track_chat(update)

    message = get_config(
        "start_message",
        "🤖 Welcome to Teach Guru Filter Bot!\n\nUse /help or /guide to see commands."
    )

    with db() as conn:
        rows = conn.execute(
            "SELECT button_text, button_url FROM start_buttons ORDER BY position, id"
        ).fetchall()

    keyboard = [
        [InlineKeyboardButton(text, url=url)]
        for text, url in rows
    ]

    await update.effective_message.reply_text(
        message,
        reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None
    )


async def help_command(update, context):
    await update.effective_message.reply_text(
        "📚 Teach Guru Filter Bot\n\n"
        "/start - Start bot\n"
        "/help - Help\n"
        "/guide - All command guide\n"
        "/add keyword reply - Add text filter\n"
        "/del keyword - Delete filter\n"
        "/filters - Show filters\n"
        "/addbutton keyword | reply | button text | URL\n"
        "/addmedia type reply - Add media reply\n"
        "/auto on/off - Auto filter control\n"
        "/welcome message - Set welcome\n"
        "/antispam on/off - Anti-spam\n"
        "/panel - Admin panel\n"
        "/stats - Owner statistics\n\n"
        "Owner commands:\n"
        "/setstart message\n"
        "/addstartbutton Button | URL\n"
        "/delstartbutton ID\n"
        "/startbuttons\n"
        "/movestartbutton from | to\n"
        "/clone target_chat_id\n"
        "/broadcast message"
    )


async def guide(update, context):
    await update.effective_message.reply_text(
        "📖 COMPLETE COMMAND GUIDE\n\n"
        "1. TEXT FILTER\n"
        "/add CapCut CapCut download link is available!\n"
        "/del CapCut\n"
        "/filters\n\n"
        "2. BUTTON FILTER\n"
        "/addbutton CapCut | Download CapCut | Download Now | https://example.com\n\n"
        "3. MEDIA FILTER\n"
        "/addmedia photo Thanks for sharing photo!\n"
        "/addmedia video Thanks for video!\n"
        "/addmedia apk APK detected!\n"
        "/addmedia pdf PDF detected!\n"
        "/addmedia document Document detected!\n\n"
        "4. AUTO FILTER\n"
        "/auto on\n"
        "/auto off\n\n"
        "5. WELCOME\n"
        "/welcome Welcome {name}! ❤️\n\n"
        "6. ANTI-SPAM\n"
        "/antispam on\n"
        "/antispam off\n\n"
        "7. ADMIN PANEL\n"
        "/panel\n\n"
        "8. OWNER COMMANDS\n"
        "/setstart Welcome to Teach Guru!\n"
        "/addstartbutton Join Channel | https://t.me/example\n"
        "/startbuttons\n"
        "/delstartbutton ID\n"
        "/movestartbutton 3 | 1\n"
        "/clone -100123456789\n"
        "/broadcast Hello everyone!\n"
        "/stats\n\n"
        "⚠️ Admin commands work only for group admins. "
        "Owner commands work only for bot owner."
    )


async def add_filter(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    if len(context.args) < 2:
        return await update.effective_message.reply_text(
            "Usage: /add keyword reply"
        )

    keyword = context.args[0].lower()
    reply = " ".join(context.args[1:])

    with db() as conn:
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
    chat_id = update.effective_chat.id

    with db() as conn:
        a = conn.execute(
            "DELETE FROM filters WHERE chat_id=? AND keyword=?",
            (chat_id, keyword)
        )
        b = conn.execute(
            "DELETE FROM button_filters WHERE chat_id=? AND keyword=?",
            (chat_id, keyword)
        )

    await update.effective_message.reply_text(
        "✅ Filter deleted." if a.rowcount or b.rowcount
        else "❌ Filter not found."
    )


async def list_filters(update, context):
    chat_id = update.effective_chat.id

    with db() as conn:
        text_rows = conn.execute(
            "SELECT keyword FROM filters WHERE chat_id=? ORDER BY keyword",
            (chat_id,)
        ).fetchall()
        button_rows = conn.execute(
            "SELECT keyword FROM button_filters WHERE chat_id=? ORDER BY keyword",
            (chat_id,)
        ).fetchall()
        media_rows = conn.execute(
            "SELECT media_type FROM media_filters WHERE chat_id=? ORDER BY media_type",
            (chat_id,)
        ).fetchall()

    result = "📋 SAVED FILTERS\n\n"
    result += "📝 Text:\n" + ("\n".join(x[0] for x in text_rows) or "None")
    result += "\n\n🔘 Button:\n" + ("\n".join(x[0] for x in button_rows) or "None")
    result += "\n\n📁 Media:\n" + ("\n".join(x[0] for x in media_rows) or "None")

    await update.effective_message.reply_text(result)


async def add_button(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    raw = update.effective_message.text.partition(" ")[2]
    parts = [x.strip() for x in raw.split("|")]

    if len(parts) != 4 or not all(parts) or not parts[3].startswith(("https://", "http://")):
        return await update.effective_message.reply_text(
            "Format:\n/addbutton keyword | reply | button text | https://example.com"
        )

    keyword, reply, button_text, button_url = parts

    with db() as conn:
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
            "Usage: /addmedia photo Welcome!"
        )

    media_type = context.args[0].lower()
    if media_type not in ("photo", "video", "apk", "pdf", "document"):
        return await update.effective_message.reply_text(
            "Types: photo, video, apk, pdf, document"
        )

    reply = " ".join(context.args[1:])

    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO media_filters VALUES (?, ?, ?)",
            (update.effective_chat.id, media_type, reply)
        )

    await update.effective_message.reply_text(f"✅ {media_type} reply saved.")


async def auto_media(update, context):
    message = update.effective_message
    if not message:
        return

    _, _, enabled = get_settings(update.effective_chat.id)
    if not enabled:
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

    with db() as conn:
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
    _, _, enabled = get_settings(chat_id)
    if not enabled:
        return

    text = message.text.lower()

    with db() as conn:
        buttons = conn.execute(
            "SELECT keyword, reply, button_text, button_url FROM button_filters WHERE chat_id=?",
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


async def auto_control(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    if not context.args or context.args[0].lower() not in ("on", "off"):
        return await update.effective_message.reply_text("Usage: /auto on/off")

    enabled = int(context.args[0].lower() == "on")
    chat_id = update.effective_chat.id

    get_settings(chat_id)
    with db() as conn:
        conn.execute(
            "UPDATE settings SET auto_filter=? WHERE chat_id=?",
            (enabled, chat_id)
        )

    await update.effective_message.reply_text(
        "✅ Auto filters enabled." if enabled else "⛔ Auto filters disabled."
    )
async def set_start(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    message = update.effective_message.text.partition(" ")[2].strip()
    if not message:
        return await update.effective_message.reply_text("Usage: /setstart Welcome!")

    set_config("start_message", message)
    await update.effective_message.reply_text("✅ Start message updated.")


async def add_start_button(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    parts = [
        x.strip() for x in
        update.effective_message.text.partition(" ")[2].split("|")
    ]

    if len(parts) != 2 or not all(parts) or not parts[1].startswith(("https://", "http://")):
        return await update.effective_message.reply_text(
            "Usage: /addstartbutton Join Channel | https://t.me/example"
        )

    with db() as conn:
        pos = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM start_buttons"
        ).fetchone()[0]
        cursor = conn.execute(
            "INSERT INTO start_buttons(button_text, button_url, position) VALUES (?, ?, ?)",
            (parts[0], parts[1], pos)
        )

    await update.effective_message.reply_text(
        f"✅ Start button added. ID: {cursor.lastrowid}"
    )


async def delete_start_button(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    if not context.args or not context.args[0].isdigit():
        return await update.effective_message.reply_text("Usage: /delstartbutton ID")

    with db() as conn:
        cursor = conn.execute(
            "DELETE FROM start_buttons WHERE id=?",
            (int(context.args[0]),)
        )

    await update.effective_message.reply_text(
        "✅ Start button deleted." if cursor.rowcount else "❌ Button ID not found."
    )


async def list_start_buttons(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    with db() as conn:
        rows = conn.execute(
            "SELECT id, button_text, button_url, position FROM start_buttons ORDER BY position, id"
        ).fetchall()

    if not rows:
        return await update.effective_message.reply_text("No start buttons.")

    result = "🔘 START BUTTONS\n\n"
    for row in rows:
        result += f"ID: {row[0]} | Position: {row[3]}\n{row[1]}\n{row[2]}\n\n"

    await update.effective_message.reply_text(result)


async def move_start_button(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    parts = [
        x.strip() for x in
        update.effective_message.text.partition(" ")[2].split("|")
    ]

    if len(parts) != 2 or not all(x.isdigit() for x in parts):
        return await update.effective_message.reply_text(
            "Usage: /movestartbutton 3 | 1"
        )

    source, destination = map(int, parts)

    with db() as conn:
        rows = conn.execute(
            "SELECT id FROM start_buttons ORDER BY position, id"
        ).fetchall()

        if not (1 <= source <= len(rows) and 1 <= destination <= len(rows)):
            return await update.effective_message.reply_text("❌ Invalid position.")

        ids = [x[0] for x in rows]
        item = ids.pop(source - 1)
        ids.insert(destination - 1, item)

        for position, button_id in enumerate(ids, 1):
            conn.execute(
                "UPDATE start_buttons SET position=? WHERE id=?",
                (position, button_id)
            )

    await update.effective_message.reply_text("✅ Button position updated.")


async def set_welcome(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    message = update.effective_message.text.partition(" ")[2].strip()
    if not message:
        return await update.effective_message.reply_text(
            "Usage: /welcome Welcome {name}!"
        )

    with db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO settings(chat_id) VALUES(?)",
            (update.effective_chat.id,)
        )
        conn.execute(
            "UPDATE settings SET welcome=? WHERE chat_id=?",
            (message, update.effective_chat.id)
        )

    await update.effective_message.reply_text("✅ Welcome message saved.")


async def welcome_new_member(update, context):
    result = update.chat_member
    if not result:
        return

    old = result.old_chat_member
    new = result.new_chat_member

    if old.status in ("left", "kicked") and new.status in ("member", "restricted", "administrator"):
        row = get_settings(update.effective_chat.id)

        if row and row[0]:
            await context.bot.send_message(
                update.effective_chat.id,
                row[0].replace("{name}", new.user.first_name)
            )


async def antispam(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text("❌ Admin only.")

    if not context.args or context.args[0].lower() not in ("on", "off"):
        return await update.effective_message.reply_text("Usage: /antispam on/off")

    enabled = int(context.args[0].lower() == "on")
    get_settings(update.effective_chat.id)

    with db() as conn:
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

    _, enabled, _ = get_settings(update.effective_chat.id)
    if not enabled or await is_admin(update, context):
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
        [InlineKeyboardButton("📊 Statistics", callback_data="panel_stats")],
        [InlineKeyboardButton("🔄 Toggle Auto Filter", callback_data="panel_auto")],
        [InlineKeyboardButton("🛡 Toggle Anti-Spam", callback_data="panel_spam")]
    ])

    await update.effective_message.reply_text(
        "⚙️ ADMIN CONTROL PANEL",
        reply_markup=keyboard
    )


async def panel_callback(update, context):
    query = update.callback_query

    if not await is_admin(update, context):
        return await query.answer("❌ Admin only.", show_alert=True)

    await query.answer()
    chat_id = update.effective_chat.id

    if query.data == "panel_filters":
        with db() as conn:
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

        await query.message.reply_text(
            f"📋 FILTERS\n\nText: {text_count}\nButton: {button_count}\nMedia: {media_count}"
        )

    elif query.data == "panel_stats":
        with db() as conn:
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

        await query.message.reply_text(
            f"📊 GROUP STATISTICS\n\nText filters: {text_count}\nButton filters: {button_count}\nMedia filters: {media_count}"
        )

    elif query.data == "panel_auto":
        _, _, current = get_settings(chat_id)
        new_value = 0 if current else 1

        with db() as conn:
            conn.execute(
                "UPDATE settings SET auto_filter=? WHERE chat_id=?",
                (new_value, chat_id)
            )

        await query.message.reply_text(
            "✅ Auto filter ON" if new_value else "⛔ Auto filter OFF"
        )

    elif query.data == "panel_spam":
        _, current, _ = get_settings(chat_id)
        new_value = 0 if current else 1

        with db() as conn:
            conn.execute(
                "UPDATE settings SET antispam=? WHERE chat_id=?",
                (new_value, chat_id)
            )

        await query.message.reply_text(
            "🛡 Anti-spam ON" if new_value else "⛔ Anti-spam OFF"
        )


async def stats(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    with db() as conn:
        chats = conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
        text_filters = conn.execute("SELECT COUNT(*) FROM filters").fetchone()[0]
        button_filters = conn.execute("SELECT COUNT(*) FROM button_filters").fetchone()[0]
        media_filters = conn.execute("SELECT COUNT(*) FROM media_filters").fetchone()[0]

    await update.effective_message.reply_text(
        f"📊 BOT STATISTICS\n\nChats: {chats}\nText filters: {text_filters}\nButton filters: {button_filters}\nMedia filters: {media_filters}"
    )


async def clone(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    if not context.args:
        return await update.effective_message.reply_text(
            "Usage: /clone target_chat_id"
        )

    try:
        target_id = int(context.args[0])
    except ValueError:
        return await update.effective_message.reply_text("❌ Invalid chat ID.")

    source_id = update.effective_chat.id

    if source_id == target_id:
        return await update.effective_message.reply_text("❌ Same chat ID.")

    with db() as conn:
        for table in ("filters", "button_filters", "media_filters"):
            rows = conn.execute(
                f"SELECT * FROM {table} WHERE chat_id=?",
                (source_id,)
            ).fetchall()

            for row in rows:
                values = (target_id, *row[1:])
                placeholders = ",".join("?" for _ in values)
                conn.execute(
                    f"INSERT OR REPLACE INTO {table} VALUES ({placeholders})",
                    values
                )

        settings = conn.execute(
            "SELECT welcome, antispam, auto_filter FROM settings WHERE chat_id=?",
            (source_id,)
        ).fetchone()

        if settings:
            conn.execute(
                "INSERT OR REPLACE INTO settings VALUES (?, ?, ?, ?)",
                (target_id, *settings)
            )

    await update.effective_message.reply_text("✅ Filters and settings cloned.")


async def broadcast(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text("❌ Owner only.")

    message = update.effective_message.text.partition(" ")[2].strip()
    if not message:
        return await update.effective_message.reply_text(
            "Usage: /broadcast Your message"
        )

    with db() as conn:
        rows = conn.execute("SELECT chat_id FROM chats").fetchall()

    sent = 0
    failed = 0

    for row in rows:
        try:
            await context.bot.send_message(row[0], message)
            sent += 1
        except Exception:
            failed += 1

    await update.effective_message.reply_text(
        f"📢 Broadcast complete\nSent: {sent}\nFailed: {failed}"
    )


async def track_updates(update, context):
    track_chat(update)


async def error_handler(update, context):
    print("Bot error:", context.error)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is missing.")

    setup_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("guide", guide))
    app.add_handler(CommandHandler("add", add_filter))
    app.add_handler(CommandHandler("del", delete_filter))
    app.add_handler(CommandHandler("filters", list_filters))
    app.add_handler(CommandHandler("addbutton", add_button))
    app.add_handler(CommandHandler("addmedia", add_media))
    app.add_handler(CommandHandler("auto", auto_control))
    app.add_handler(CommandHandler("setstart", set_start))
    app.add_handler(CommandHandler("addstartbutton", add_start_button))
    app.add_handler(CommandHandler("delstartbutton", delete_start_button))
    app.add_handler(CommandHandler("startbuttons", list_start_buttons))
    app.add_handler(CommandHandler("movestartbutton", move_start_button))
    app.add_handler(CommandHandler("welcome", set_welcome))
    app.add_handler(CommandHandler("antispam", antispam))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("clone", clone))
    app.add_handler(CommandHandler("broadcast", broadcast))

    app.add_handler(CallbackQueryHandler(panel_callback))

    app.add_handler(
        ChatMemberHandler(welcome_new_member, ChatMemberHandler.CHAT_MEMBER)
    )

    app.add_handler(
        MessageHandler(filters.ALL & ~filters.COMMAND, anti_spam_check),
        group=0
    )
    app.add_handler(
        MessageHandler(filters.ALL & ~filters.COMMAND, auto_media),
        group=1
    )
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, auto_filter),
        group=1
    )
    app.add_handler(
        MessageHandler(filters.ALL, track_updates),
        group=-1
    )

    app.add_error_handler(error_handler)

    print("Teach Guru Filter Bot is running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
