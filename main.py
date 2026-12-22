
import os
import sqlite3
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("BOT_TOKEN")
DB = "filters.db"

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

async def is_admin(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if chat.type == "private":
        return True

    member = await context.bot.get_chat_member(
        chat.id, user.id
    )
    return member.status in ("administrator", "creator")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 Teach Guru Filter Bot is online!\n\n"
        "Add filters in your group using /add keyword reply"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "/add keyword reply - Add filter\n"
        "/del keyword - Delete filter\n"
        "/filters - Show filters\n"
        "/help - Help"
    )

async def add_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("❌ Admin only command.")
        return

    if len(context.args) < 2:
        await update.message.reply_text(
            "Usage: /add hello Hello! Welcome."
        )
        return

    keyword = context.args[0].lower()
    reply = " ".join(context.args[1:])

    with sqlite3.connect(DB) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO filters VALUES (?, ?, ?)",
            (update.effective_chat.id, keyword, reply)
        )

    await update.message.reply_text(
        f"✅ Filter added: {keyword}"
    )

async def delete_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("❌ Admin only command.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /del keyword")
        return

    keyword = context.args[0].lower()

    with sqlite3.connect(DB) as conn:
        cursor = conn.execute(
            "DELETE FROM filters WHERE chat_id=? AND keyword=?",
            (update.effective_chat.id, keyword)
        )

    await update.message.reply_text(
        "✅ Deleted." if cursor.rowcount else "❌ Filter not found."
    )

async def list_filters(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with sqlite3.connect(DB) as conn:
        rows = conn.execute(
            "SELECT keyword FROM filters WHERE chat_id=? ORDER BY keyword",
            (update.effective_chat.id,)
        ).fetchall()

    if not rows:
        await update.message.reply_text("No filters added yet.")
        return

    await update.message.reply_text(
        "📋 Filters:\n" + "\n".join(row[0] for row in rows)
    )

async def auto_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if not message or not message.text:
        return

    text = message.text.lower()

    with sqlite3.connect(DB) as conn:
        rows = conn.execute(
            "SELECT keyword, reply FROM filters WHERE chat_id=?",
            (update.effective_chat.id,)
        ).fetchall()

    for keyword, reply in rows:
        if keyword in text:
            await message.reply_text(reply)
            break

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN missing. Set token first.")

    setup_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("add", add_filter))
    app.add_handler(CommandHandler("del", delete_filter))
    app.add_handler(CommandHandler("filters", list_filters))
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        auto_filter
    ))

    print("Teach Guru Filter Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()

