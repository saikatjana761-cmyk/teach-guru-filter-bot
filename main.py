import os
import re
import time
import sqlite3
import logging
from datetime import datetime, time as dt_time
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatPermissions
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
DB_FILE = "filters.db"
spam_tracker = {}

def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS filters ("
        "chat_id INTEGER, keyword TEXT, reply TEXT, PRIMARY KEY (chat_id, keyword))"
    )
    c.execute("""CREATE TABLE IF NOT EXISTS group_settings (
        chat_id INTEGER PRIMARY KEY,
        antilink INTEGER DEFAULT 0,
        antiforward INTEGER DEFAULT 0,
        antispam INTEGER DEFAULT 1,
        captcha INTEGER DEFAULT 0,
        night_mode INTEGER DEFAULT 0,
        welcome_text TEXT DEFAULT 'Welcome {NAME} to the group!'
    )""")
    c.execute(
        "CREATE TABLE IF NOT EXISTS banned_words ("
        "chat_id INTEGER, word TEXT, PRIMARY KEY (chat_id, word))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS warnings ("
        "chat_id INTEGER, user_id INTEGER, count INTEGER DEFAULT 0, "
        "PRIMARY KEY (chat_id, user_id))"
    )
    conn.commit()
    conn.close()
def get_settings(chat_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO group_settings (chat_id) VALUES (?)", (chat_id,))
    c.execute(
        "SELECT antilink, antiforward, antispam, captcha, night_mode, welcome_text "
        "FROM group_settings WHERE chat_id=?", (chat_id,)
    )
    row = c.fetchone()
    conn.commit()
    conn.close()
    return {
        "antilink": row[0], "antiforward": row[1], "antispam": row[2],
        "captcha": row[3], "night_mode": row[4], "welcome_text": row[5]
    }

def toggle_setting(chat_id, key):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO group_settings (chat_id) VALUES (?)", (chat_id,))
    c.execute(f"UPDATE group_settings SET {key} = 1 - {key} WHERE chat_id=?", (chat_id,))
    conn.commit()
    conn.close()

async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if update.effective_chat.type == "private":
        return True
    member = await context.bot.get_chat_member(
        update.effective_chat.id, update.effective_user.id
    )
    return member.status in ["administrator", "creator"]

def format_welcome(text, user):
    now = datetime.now()
    return (
        text
        .replace("{NAME}", user.first_name or "")
        .replace("{SURNAME}", user.last_name or "")
        .replace("{USERNAME}", f"@{user.username}" if user.username else user.first_name)
        .replace("{ID}", str(user.id))
        .replace("{DATE}", now.strftime("%d-%m-%Y"))
        .replace("{WEEKDAY}", now.strftime("%A"))
        .replace("{TIME}", now.strftime("%I:%M %p"))
    )
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "👋 **Teach Guru Group Help Bot**\n\n"
        "Ami tomar group-ke automatic manage ar protect kori!\n"
        "Group-e add kore admin baniye dao, tarpor `/settings` likho."
    )
    await update.message.reply_text(text, parse_mode="Markdown")

def build_settings_keyboard(s):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"Anti-Link: {'✅' if s['antilink'] else '❌'}", callback_data="tog_antilink"),
         InlineKeyboardButton(f"Anti-Forward: {'✅' if s['antiforward'] else '❌'}", callback_data="tog_antiforward")],
        [InlineKeyboardButton(f"Anti-Spam: {'✅' if s['antispam'] else '❌'}", callback_data="tog_antispam"),
         InlineKeyboardButton(f"Captcha: {'✅' if s['captcha'] else '❌'}", callback_data="tog_captcha")],
        [InlineKeyboardButton(f"Night Mode (11PM-6AM): {'✅' if s['night_mode'] else '❌'}", callback_data="tog_night_mode")]
    ])

async def settings_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return await update.message.reply_text("❌ Sudhu admin-ra settings change korte parbe.")
    s = get_settings(update.effective_chat.id)
    await update.message.reply_text(
        "⚙️ **Group Control Panel:**",
        reply_markup=build_settings_keyboard(s),
        parse_mode="Markdown"
    )

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    chat_id = query.message.chat_id
    user_id = query.from_user.id

    if data.startswith("verify_"):
        target_id = int(data.split("_")[1])
        if user_id != target_id:
            return await query.answer("Eta tomar verification button noy!", show_alert=True)
        await context.bot.restrict_chat_member(
            chat_id, target_id,
            permissions=ChatPermissions(
                can_send_messages=True, can_send_media_messages=True, can_send_other_messages=True
            )
        )
        await query.edit_message_text(f"✅ {query.from_user.first_name} verified! Welcome to the group.")
        return

    if data.startswith("tog_"):
        member = await context.bot.get_chat_member(chat_id, user_id)
        if member.status not in ["administrator", "creator"]:
            return await query.answer("Sudhu admin change korte parbe!", show_alert=True)
        toggle_setting(chat_id, data.replace("tog_", ""))
        await query.edit_message_reply_markup(reply_markup=build_settings_keyboard(get_settings(chat_id)))
async def set_welcome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    msg = " ".join(context.args)
    if not msg:
        return await update.message.reply_text("Use: `/setwelcome Welcome {NAME}! Date: {DATE}`", parse_mode="Markdown")
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO group_settings (chat_id) VALUES (?)", (update.effective_chat.id,))
    c.execute("UPDATE group_settings SET welcome_text=? WHERE chat_id=?", (msg, update.effective_chat.id))
    conn.commit()
    conn.close()
    await update.message.reply_text("✅ Welcome message saved!")

async def add_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context) or len(context.args) < 2:
        return await update.message.reply_text("Use: `/filter keyword reply`", parse_mode="Markdown")
    kw = context.args[0].lower()
    reply = " ".join(context.args[1:])
    conn = sqlite3.connect(DB_FILE)
    conn.execute("INSERT OR REPLACE INTO filters (chat_id, keyword, reply) VALUES (?, ?, ?)", (update.effective_chat.id, kw, reply))
    conn.commit()
    conn.close()
    await update.message.reply_text(f"✅ Filter added for: `{kw}`", parse_mode="Markdown")

async def ban_word(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context) or not context.args:
        return await update.message.reply_text("Use: `/banword word`", parse_mode="Markdown")
    word = context.args[0].lower()
    conn = sqlite3.connect(DB_FILE)
    conn.execute("INSERT OR IGNORE INTO banned_words (chat_id, word) VALUES (?, ?)", (update.effective_chat.id, word))
    conn.commit()
    conn.close()
    await update.message.reply_text(f"🚫 Banned word added: `{word}`", parse_mode="Markdown")

async def warn_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context) or not update.message.reply_to_message:
        return await update.message.reply_text("Kono member-er message-e reply diye `/warn` likho.")
    chat_id = update.effective_chat.id
    target = update.message.reply_to_message.from_user
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO warnings (chat_id, user_id, count) VALUES (?, ?, 0)", (chat_id, target.id))
    c.execute("UPDATE warnings SET count = count + 1 WHERE chat_id=? AND user_id=?", (chat_id, target.id))
    c.execute("SELECT count FROM warnings WHERE chat_id=? AND user_id=?", (chat_id, target.id))
    count = c.fetchone()[0]
    conn.commit()
    conn.close()

    if count >= 3:
        await context.bot.restrict_chat_member(chat_id, target.id, permissions=ChatPermissions(can_send_messages=False))
        await update.message.reply_text(f"🔇 {target.first_name} 3/3 warning peye geche! Take mute kora holo.")
    else:
        await update.message.reply_text(f"⚠️ {target.first_name}-ke warn dewa holo ({count}/3).")

async def welcome_and_captcha(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    s = get_settings(chat_id)
    for member in update.message.new_chat_members:
        if member.is_bot:
            continue
        welcome_msg = format_welcome(s["welcome_text"], member)
        if s["captcha"]:
            await context.bot.restrict_chat_member(chat_id, member.id, permissions=ChatPermissions(can_send_messages=False))
            kb = [[InlineKeyboardButton("✅ I am not a bot (Verify)", callback_data=f"verify_{member.id}")]]
            await update.message.reply_text(f"{welcome_msg}\n\nChat korte niche button-e click koro:", reply_markup=InlineKeyboardMarkup(kb))
        else:
            await update.message.reply_text(welcome_msg)
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or update.effective_chat.type == "private":
        return
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    text = (update.message.text or update.message.caption or "").lower()
    s = get_settings(chat_id)

    if not await is_admin(update, context):
        if s["night_mode"]:
            now_t = datetime.now().time()
            if now_t >= dt_time(23, 0) or now_t <= dt_time(6, 0):
                await update.message.delete()
                return

        if s["antispam"]:
            now = time.time()
            key = (chat_id, user_id)
            spam_tracker[key] = [t for t in spam_tracker.get(key, []) if now - t < 10]
            spam_tracker[key].append(now)
            if len(spam_tracker[key]) > 5:
                await update.message.delete()
                await context.bot.restrict_chat_member(chat_id, user_id, permissions=ChatPermissions(can_send_messages=False))
                await update.message.chat.send_message(f"🔇 {update.effective_user.first_name} flood/spam koray muted!")
                return

        if s["antilink"] and re.search(r"(https?://|t\.me/|www\.|@[\w_]+)", text):
            await update.message.delete()
            return

        if s["antiforward"] and update.message.forward_origin:
            await update.message.delete()
            return

        conn = sqlite3.connect(DB_FILE)
        b_words = [r[0] for r in conn.execute("SELECT word FROM banned_words WHERE chat_id=?", (chat_id,)).fetchall()]
        conn.close()
        if any(w in text for w in b_words):
            await update.message.delete()
            return

    conn = sqlite3.connect(DB_FILE)
    rows = conn.execute("SELECT keyword, reply FROM filters WHERE chat_id=?", (chat_id,)).fetchall()
    conn.close()
    for kw, reply in rows:
        if kw in text:
            await update.message.reply_text(reply)
            break

def main():
    init_db()
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN environment variable set kora nei!")
        return
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("settings", settings_panel))
    app.add_handler(CommandHandler("setwelcome", set_welcome))
    app.add_handler(CommandHandler("filter", add_filter))
    app.add_handler(CommandHandler("banword", ban_word))
    app.add_handler(CommandHandler("warn", warn_user))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_and_captcha))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, message_handler))
    print("Teach Guru Group Help Bot running...")
    app.run_polling()

if __name__ == "__main__":
    main()
