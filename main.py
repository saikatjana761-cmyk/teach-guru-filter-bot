import os
import sqlite3
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# --- CONFIGURATION ---
BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
# Tomar Telegram User ID ekhane dao (full access er jonno)
OWNER_IDS = {123456789}  # @userinfobot theke tomar numeric ID nie bosao

DB_PATH = "filters.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    # Bot admins table (runtime-e notun admin add korar jonno)
    c.execute("""CREATE TABLE IF NOT EXISTS bot_admins (user_id INTEGER PRIMARY KEY)""")
    # Connected groups table
    c.execute("""CREATE TABLE IF NOT EXISTS groups (
        chat_id INTEGER PRIMARY KEY,
        title TEXT,
        welcome_enabled INTEGER DEFAULT 1
    )""")
    # Filters table
    c.execute("""CREATE TABLE IF NOT EXISTS filters (
        chat_id INTEGER,
        keyword TEXT,
        reply_text TEXT,
        PRIMARY KEY (chat_id, keyword)
    )""")
    conn.commit()
    conn.close()

def is_owner(user_id: int) -> bool:
    return user_id in OWNER_IDS

def has_full_access(user_id: int) -> bool:
    if is_owner(user_id):
        return True
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT 1 FROM bot_admins WHERE user_id = ?", (user_id,))
    row = c.fetchone()
    conn.close()
    return row is not None

# --- /start COMMAND ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    buttons = [
        [InlineKeyboardButton("➕ Add to Group", url=f"https://t.me/{context.bot.username}?startgroup=true")]
    ]
    if has_full_access(user.id):
        buttons.append([InlineKeyboardButton("⚙️ Teach Guru Admin Panel", callback_data="admin_panel")])

    await update.message.reply_text(
        f"Hi {user.first_name}! Ami Teach Guru Group Help Bot.\n"
        f"Full control nite nicher panel use koro.",
        reply_markup=InlineKeyboardMarkup(buttons)
    )

# --- /panel (FULL ACCESS MENU) ---
async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not has_full_access(user_id):
        await update.message.reply_text("❌ Tomar ei panel access korar permission nei.")
        return

    keyboard = [
        [
            InlineKeyboardButton("📊 Stats", callback_data="stats"),
            InlineKeyboardButton("👥 Groups", callback_data="groups_list")
        ],
        [
            InlineKeyboardButton("📢 Broadcast", callback_data="broadcast_info"),
            InlineKeyboardButton("🔑 Manage Admins", callback_data="manage_admins")
        ],
        [
            InlineKeyboardButton("👋 Welcome Settings", callback_data="welcome_cfg"),
            InlineKeyboardButton("🚫 Banned Words", callback_data="banned_cfg")
        ]
    ]
    text = "🛠 **Teach Guru Bot — Full Admin Panel**\nNicher option theke control koro:"
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")

# --- /addadmin & /deladmin (OWNER ONLY) ---
async def add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("❌ Sudhu Bot Owner admin add korte parbe.")
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Use: `/addadmin <user_id>`", parse_mode="Markdown")
        return
    new_admin_id = int(context.args[0])
    conn = sqlite3.connect(DB_PATH)
    conn.execute("INSERT OR IGNORE INTO bot_admins (user_id) VALUES (?)", (new_admin_id,))
    conn.commit()
    conn.close()
    await update.message.reply_text(f"✅ `{new_admin_id}` ke Teach Guru Bot-er full access dewa hoyeche.", parse_mode="Markdown")

async def del_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Use: `/deladmin <user_id>`", parse_mode="Markdown")
        return
    rem_id = int(context.args[0])
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM bot_admins WHERE user_id = ?", (rem_id,))
    conn.commit()
    conn.close()
    await update.message.reply_text(f"🗑 `{rem_id}` er full access remove kora hoyeche.", parse_mode="Markdown")

# --- /broadcast (FULL ACCESS ONLY) ---
async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not has_full_access(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Use: `/broadcast <message>`", parse_mode="Markdown")
        return
    msg = " ".join(context.args)
    conn = sqlite3.connect(DB_PATH)
    chats = conn.execute("SELECT chat_id FROM groups").fetchall()
    conn.close()

    sent = 0
    for (chat_id,) in chats:
        try:
            await context.bot.send_message(chat_id=chat_id, text=msg)
            sent += 1
        except Exception:
            pass
    await update.message.reply_text(f"📢 Broadcast done! Sent to {sent} groups/channels.")

# --- /stats ---
async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not has_full_access(update.effective_user.id):
        return
    conn = sqlite3.connect(DB_PATH)
    g_count = conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
    f_count = conn.execute("SELECT COUNT(*) FROM filters").fetchone()[0]
    a_count = conn.execute("SELECT COUNT(*) FROM bot_admins").fetchone()[0]
    conn.close()

    text = (
        f"📊 **Teach Guru Bot Stats**\n"
        f"• Connected Groups: `{g_count}`\n"
        f"• Saved Filters: `{f_count}`\n"
        f"• Extra Bot Admins: `{a_count}`"
    )
    if update.callback_query:
        await update.callback_query.edit_message_text(
            text, parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="admin_panel")]])
        )
    else:
        await update.message.reply_text(text, parse_mode="Markdown")

# --- CALLBACK HANDLER ---
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not has_full_access(query.from_user.id):
        await query.message.reply_text("❌ Access denied.")
        return

    if query.data == "admin_panel":
        await panel(update, context)
    elif query.data == "stats":
        await stats(update, context)
    elif query.data == "manage_admins":
        await query.edit_message_text(
            "🔑 **Admin Management**\n"
            "• Add: `/addadmin <user_id>`\n"
            "• Remove: `/deladmin <user_id>`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="admin_panel")]])
        )
    elif query.data == "broadcast_info":
        await query.edit_message_text(
            "📢 **Broadcast**\nType `/broadcast <tomar message>` sob group-e pathanor jonno.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="admin_panel")]])
        )
    else:
        await query.edit_message_text(
            f"⚙️ `{query.data}` section ready — tomar existing DB function ekhane connect koro.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="admin_panel")]])
        )

# --- AUTO-TRACK GROUPS ---
async def track_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup", "channel"):
        conn = sqlite3.connect(DB_PATH)
        conn.execute(
            "INSERT OR REPLACE INTO groups (chat_id, title) VALUES (?, ?)",
            (chat.id, chat.title or "Unnamed")
        )
        conn.commit()
        conn.close()

def main():
    init_db()
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("broadcast", broadcast))
    app.add_handler(CommandHandler("addadmin", add_admin))
    app.add_handler(CommandHandler("deladmin", del_admin))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, track_group), group=1)

    print("Teach Guru Group Help Bot running...")
    app.run_polling()

if __name__ == "__main__":
    main()
