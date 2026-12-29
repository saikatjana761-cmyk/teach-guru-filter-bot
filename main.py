# ============================================================
# TEACH GURU FILTER BOT
# VERSION 25 - OWNER-ONLY /ADMIN PROMOTION COMMAND
# ============================================================
# Compatible with python-telegram-bot 21.x / 22.x
# Keep BOT_TOKEN and OWNER_ID in hosting environment variables.
# Existing SQLite data is preserved through additive migrations.

import os
import re
import json
import html
import sqlite3
import logging
import sys
import subprocess
import threading
import time
import asyncio
from collections import defaultdict, deque
from datetime import datetime
from time import monotonic
from urllib.parse import quote

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatPermissions, Bot
from telegram.constants import ChatType
from telegram.error import TelegramError, RetryAfter, Forbidden
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ChatMemberHandler,
    ChatJoinRequestHandler,
    ContextTypes,
    filters,
)

from cryptography.fernet import Fernet, InvalidToken

try:
    from telegram import CopyTextButton
except ImportError:  # Older PTB versions use the callback fallback below.
    CopyTextButton = None


# ============================================================
# CONFIGURATION
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "2117701445"))
GLOBAL_CONTROLLER_ID = int(os.getenv("GLOBAL_CONTROLLER_ID", "2117701445"))
MASTER_FILTER_GROUP_ID = -1002430366161
DB_NAME = os.getenv("DB_NAME", "teach_guru_v5.db")
CLONE_WORKER = os.getenv("CLONE_WORKER", "0") == "1"
CLONE_MAX_PER_USER = 2
CLONE_MAX_TOTAL = 5
CLONE_KEY_FILE = os.getenv("CLONE_KEY_FILE", os.path.abspath(DB_NAME) + ".clone.key")
clone_processes = {}
clone_process_lock = threading.Lock()
SPAM_MAX_MESSAGES = 6
SPAM_WINDOW_SECONDS = 5
SPAM_MUTE_SECONDS = 60

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("TeachGuruFilterBot")
logger.info("Teach Guru Filter Bot Version 24 configuration loaded.")
spam_tracker = defaultdict(deque)


# ============================================================
# DATABASE HELPERS & SAFE ADDITIVE MIGRATIONS
# ============================================================

def db():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def table_columns(conn, table):
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def add_column(conn, table, column, declaration):
    if column not in table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def setup_db():
    """Create new V7 tables and add missing columns without deleting old data."""
    with db() as conn:
        # Capture pre-migration columns so legacy values are copied only once.
        legacy_settings_cols = table_columns(conn, "settings")
        legacy_text_filter_cols = table_columns(conn, "text_filters")
        legacy_button_filter_cols = table_columns(conn, "button_filters")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS clone_bots (
                bot_id INTEGER PRIMARY KEY,
                owner_id INTEGER NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                token_encrypted TEXT NOT NULL,
                db_path TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                chat_type TEXT NOT NULL DEFAULT '',
                added_by INTEGER DEFAULT 0,
                bot_is_admin INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS user_selection (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                chat_id INTEGER PRIMARY KEY,
                auto_filter INTEGER DEFAULT 1,
                antispam INTEGER DEFAULT 0,
                welcome INTEGER DEFAULT 1,
                approval_mode INTEGER DEFAULT 0,
                media_below INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS text_filters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                reply_text TEXT NOT NULL DEFAULT '',
                UNIQUE(chat_id, keyword)
            );
            CREATE TABLE IF NOT EXISTS button_filters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                reply_text TEXT DEFAULT '',
                button_text TEXT NOT NULL DEFAULT '',
                button_url TEXT NOT NULL DEFAULT '',
                UNIQUE(chat_id, keyword)
            );
            CREATE TABLE IF NOT EXISTS button_filter_aliases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                alias TEXT NOT NULL,
                keyword TEXT NOT NULL,
                UNIQUE(chat_id, alias)
            );
            CREATE TABLE IF NOT EXISTS button_filter_buttons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                text TEXT NOT NULL,
                button_type TEXT NOT NULL DEFAULT 'link',
                button_data TEXT DEFAULT '',
                color TEXT DEFAULT 'transparent',
                row_number INTEGER DEFAULT 0,
                icon_custom_emoji_id TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS media_filters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                keyword TEXT NOT NULL,
                media_type TEXT NOT NULL,
                file_id TEXT NOT NULL,
                caption TEXT DEFAULT '',
                UNIQUE(chat_id, keyword)
            );
            CREATE TABLE IF NOT EXISTS welcome_messages (
                chat_id INTEGER PRIMARY KEY,
                message TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS welcome_media (
                chat_id INTEGER PRIMARY KEY,
                media_type TEXT NOT NULL,
                file_id TEXT NOT NULL,
                caption TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS welcome_buttons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                button_type TEXT DEFAULT 'link',
                button_data TEXT DEFAULT '',
                color TEXT DEFAULT 'transparent',
                row_number INTEGER DEFAULT 0,
                icon_custom_emoji_id TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS chat_rules (
                chat_id INTEGER PRIMARY KEY,
                rules TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS personal_commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                command TEXT NOT NULL,
                reply TEXT NOT NULL,
                UNIQUE(user_id, command)
            );
            CREATE TABLE IF NOT EXISTS start_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                message TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS start_buttons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                url TEXT NOT NULL,
                position INTEGER DEFAULT 0
            );
            """
        )

        # Old V5/V6 installations may have legacy `reply` columns with NOT NULL.
        # Add reply_text but keep the old column and populate both on inserts.
        add_column(conn, "chats", "bot_is_admin", "INTEGER DEFAULT 0")
        add_column(conn, "chats", "bot_is_present", "INTEGER DEFAULT 1")
        add_column(conn, "chats", "added_by", "INTEGER DEFAULT 0")
        add_column(conn, "settings", "auto_filter", "INTEGER DEFAULT 1")
        add_column(conn, "settings", "antispam", "INTEGER DEFAULT 0")
        add_column(conn, "settings", "welcome", "INTEGER DEFAULT 1")
        add_column(conn, "settings", "approval_mode", "INTEGER DEFAULT 0")
        add_column(conn, "settings", "media_below", "INTEGER DEFAULT 0")
        add_column(conn, "text_filters", "reply_text", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "button_filters", "reply_text", "TEXT DEFAULT ''")
        add_column(conn, "button_filters", "button_text", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "button_filters", "button_url", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "media_filters", "caption", "TEXT DEFAULT ''")
        add_column(conn, "welcome_buttons", "button_type", "TEXT DEFAULT 'link'")
        add_column(conn, "welcome_buttons", "button_data", "TEXT DEFAULT ''")
        add_column(conn, "welcome_buttons", "color", "TEXT DEFAULT 'transparent'")
        add_column(conn, "welcome_buttons", "row_number", "INTEGER DEFAULT 0")
        add_column(conn, "welcome_buttons", "icon_custom_emoji_id", "TEXT DEFAULT ''")
        add_column(conn, "button_filter_buttons", "button_type", "TEXT NOT NULL DEFAULT 'link'")
        add_column(conn, "button_filter_buttons", "button_data", "TEXT DEFAULT ''")
        add_column(conn, "button_filter_buttons", "color", "TEXT DEFAULT 'transparent'")
        add_column(conn, "button_filter_buttons", "row_number", "INTEGER DEFAULT 0")
        add_column(conn, "button_filter_buttons", "icon_custom_emoji_id", "TEXT DEFAULT ''")

        # Keep legacy welcome links working with the V7 button renderer.
        conn.execute(
            "UPDATE welcome_buttons SET button_data=url WHERE COALESCE(button_data,'')='' AND COALESCE(url,'')<>''"
        )

        # Migrate legacy columns only when their replacement column was first added.
        if "welcome" not in legacy_settings_cols and "welcome_enabled" in legacy_settings_cols:
            conn.execute("UPDATE settings SET welcome = welcome_enabled")

        if "reply_text" not in legacy_text_filter_cols and "reply" in legacy_text_filter_cols:
            conn.execute("UPDATE text_filters SET reply_text = COALESCE(reply, '')")
        if "reply_text" not in legacy_button_filter_cols and "reply" in legacy_button_filter_cols:
            conn.execute("UPDATE button_filters SET reply_text = COALESCE(reply, '')")

        conn.execute(
            "INSERT OR IGNORE INTO start_config (id, message) VALUES (1, ?)",
            ("Welcome to Teach Guru Filter Bot!\nSelect a group or channel to manage.",),
        )


def get_setting(chat_id, key, default=0):
    allowed = {"auto_filter", "antispam", "welcome", "approval_mode"}
    if key not in allowed:
        return default
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings (chat_id) VALUES (?)", (chat_id,))
        row = conn.execute(f"SELECT {key} FROM settings WHERE chat_id = ?", (chat_id,)).fetchone()
    return row[key] if row else default


def set_setting(chat_id, key, value):
    allowed = {"auto_filter", "antispam", "welcome", "approval_mode"}
    if key not in allowed:
        return False
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings (chat_id) VALUES (?)", (chat_id,))
        conn.execute(f"UPDATE settings SET {key} = ? WHERE chat_id = ?", (int(value), chat_id))
    return True


# ============================================================
# MEMBER BOT CLONING — ENCRYPTED TOKEN + SEPARATE WORKER DATABASES
# ============================================================

def get_clone_fernet():
    key_path = os.path.abspath(CLONE_KEY_FILE)
    os.makedirs(os.path.dirname(key_path) or ".", exist_ok=True)
    if not os.path.exists(key_path):
        key = Fernet.generate_key()
        try:
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(key)
        except FileExistsError:
            pass
    with open(key_path, "rb") as handle:
        key = handle.read().strip()
    return Fernet(key)


def encrypt_clone_token(token):
    return get_clone_fernet().encrypt(token.encode("utf-8")).decode("ascii")


def decrypt_clone_token(encrypted):
    return get_clone_fernet().decrypt(encrypted.encode("ascii")).decode("utf-8")


def clone_record(bot_id):
    with db() as conn:
        return conn.execute("SELECT * FROM clone_bots WHERE bot_id=?", (bot_id,)).fetchone()


def clone_records_for(user_id):
    with db() as conn:
        if user_id in (OWNER_ID, GLOBAL_CONTROLLER_ID):
            return conn.execute("SELECT * FROM clone_bots ORDER BY created_at DESC").fetchall()
        return conn.execute(
            "SELECT * FROM clone_bots WHERE owner_id=? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()


def user_can_manage_clone(user_id, record):
    return bool(record and (user_id in (OWNER_ID, GLOBAL_CONTROLLER_ID) or record["owner_id"] == user_id))


def start_clone_worker(bot_id, token, db_path):
    with clone_process_lock:
        current = clone_processes.get(bot_id)
        if current and current.poll() is None:
            return True
        env = os.environ.copy()
        env["BOT_TOKEN"] = token
        env["DB_NAME"] = os.path.abspath(db_path)
        env["CLONE_WORKER"] = "1"
        env.pop("CLONE_KEY_FILE", None)
        script_path = os.path.abspath(__file__)
        process = subprocess.Popen(
            [sys.executable, script_path],
            cwd=os.path.dirname(script_path),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        clone_processes[bot_id] = process
    return True


def stop_clone_worker(bot_id):
    with clone_process_lock:
        process = clone_processes.pop(bot_id, None)
    if not process or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def recover_clone_workers():
    with db() as conn:
        rows = conn.execute(
            "SELECT bot_id, token_encrypted, db_path FROM clone_bots WHERE active=1"
        ).fetchall()
    for row in rows:
        try:
            token = decrypt_clone_token(row["token_encrypted"])
            start_clone_worker(row["bot_id"], token, row["db_path"])
        except (InvalidToken, OSError, ValueError) as exc:
            logger.error("Could not recover clone worker %s: %s", row["bot_id"], type(exc).__name__)


def clone_worker_monitor():
    while True:
        time.sleep(25)
        with db() as conn:
            rows = conn.execute(
                "SELECT bot_id, token_encrypted, db_path FROM clone_bots WHERE active=1"
            ).fetchall()
        for row in rows:
            process = clone_processes.get(row["bot_id"])
            if process is None or process.poll() is not None:
                try:
                    token = decrypt_clone_token(row["token_encrypted"])
                    start_clone_worker(row["bot_id"], token, row["db_path"])
                except (InvalidToken, OSError, ValueError) as exc:
                    logger.error("Clone worker restart failed for %s: %s", row["bot_id"], type(exc).__name__)


def start_clone_supervisor():
    if CLONE_WORKER:
        return
    recover_clone_workers()
    threading.Thread(target=clone_worker_monitor, daemon=True, name="clone-worker-monitor").start()


def clone_list_keyboard(user_id):
    rows = []
    for record in clone_records_for(user_id):
        label = ("@" + record["username"]) if record["username"] else str(record["bot_id"])
        status = "🟢" if record["active"] else "🔴"
        rows.append([
            InlineKeyboardButton(f"{status} {label}", callback_data=f"clone:info:{record['bot_id']}"),
        ])
    rows.append([InlineKeyboardButton("➕ Create My Bot", callback_data="clone:create")])
    rows.append([InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(rows)


def clone_manage_keyboard(bot_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Restart Bot", callback_data=f"clone:restart:{bot_id}")],
        [InlineKeyboardButton("🗑 Delete Bot", callback_data=f"clone:delete_ask:{bot_id}")],
        [InlineKeyboardButton("🔙 My Bots", callback_data="clone:list")],
    ])


async def clone_callback(update, context):
    query = update.callback_query
    user_id = query.from_user.id
    data = query.data
    await query.answer()

    if CLONE_WORKER:
        await query.edit_message_text("Clone management is available from the main Teach Guru Filter Bot.")
        return

    if data == "clone:create":
        context.user_data["clone_wait_token"] = True
        await query.edit_message_text(
            "🤖 Send your BotFather token in this private chat.\n\n"
            "Never share this token in a group or with anyone else. The bot will verify it and store it encrypted.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="clone:cancel")]]),
        )
        return

    if data == "clone:cancel":
        context.user_data.pop("clone_wait_token", None)
        await query.edit_message_text("❌ Clone creation cancelled.", reply_markup=clone_list_keyboard(user_id))
        return

    if data == "clone:list":
        await query.edit_message_text("🤖 YOUR BOTS\nChoose a bot to manage:", reply_markup=clone_list_keyboard(user_id))
        return

    parts = data.split(":")
    if len(parts) < 3 or not parts[-1].isdigit():
        await query.edit_message_text("Invalid bot selection.")
        return
    bot_id = int(parts[-1])
    record = clone_record(bot_id)
    if not user_can_manage_clone(user_id, record):
        await query.edit_message_text("❌ You cannot manage this bot.")
        return

    action = parts[1]
    if action == "info":
        state = "Active" if record["active"] else "Stopped"
        await query.edit_message_text(
            f"🤖 @{record['username']}\nBot ID: {bot_id}\nOwner ID: {record['owner_id']}\nStatus: {state}",
            reply_markup=clone_manage_keyboard(bot_id),
        )
    elif action == "restart":
        try:
            token = decrypt_clone_token(record["token_encrypted"])
            stop_clone_worker(bot_id)
            start_clone_worker(bot_id, token, record["db_path"])
            with db() as conn:
                conn.execute("UPDATE clone_bots SET active=1 WHERE bot_id=?", (bot_id,))
            await query.edit_message_text("✅ Clone restart requested.", reply_markup=clone_manage_keyboard(bot_id))
        except (InvalidToken, OSError, ValueError) as exc:
            logger.error("Clone restart failed for %s: %s", bot_id, type(exc).__name__)
            await query.edit_message_text("❌ Could not restart this clone. Check the hosting logs.")
    elif action == "delete_ask":
        await query.edit_message_text(
            f"⚠️ Delete @{record['username']}? Its separate filter database will also be deleted.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🗑 Confirm Delete", callback_data=f"clone:delete_confirm:{bot_id}")],
                [InlineKeyboardButton("Cancel", callback_data=f"clone:info:{bot_id}")],
            ]),
        )
    elif action == "delete_confirm":
        stop_clone_worker(bot_id)
        with db() as conn:
            conn.execute("DELETE FROM clone_bots WHERE bot_id=?", (bot_id,))
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(record["db_path"] + suffix)
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("Could not remove clone database file for %s", bot_id)
        await query.edit_message_text("✅ Clone bot and its database deleted.", reply_markup=clone_list_keyboard(user_id))


# ============================================================
# CHAT, USER SELECTION & PERMISSION HELPERS
# ============================================================

def save_chat(chat, added_by=0):
    if not chat:
        return
    with db() as conn:
        conn.execute(
            """INSERT INTO chats (chat_id, title, chat_type, added_by)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(chat_id) DO UPDATE SET
                 title=excluded.title, chat_type=excluded.chat_type""",
            (chat.id, chat.title or str(chat.id), str(chat.type), added_by),
        )


def get_chat_title(chat_id):
    with db() as conn:
        row = conn.execute("SELECT title FROM chats WHERE chat_id=?", (chat_id,)).fetchone()
    return row["title"] if row else str(chat_id)


def set_user_selection(user_id, chat_id):
    with db() as conn:
        conn.execute(
            """INSERT INTO user_selection (user_id, chat_id) VALUES (?, ?)
               ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id""",
            (user_id, chat_id),
        )


def get_user_selection(user_id):
    with db() as conn:
        row = conn.execute("SELECT chat_id FROM user_selection WHERE user_id=?", (user_id,)).fetchone()
    return row["chat_id"] if row else None


def get_managed_chat(update, context):
    user = update.effective_user
    chat = update.effective_chat
    if chat and chat.type in (ChatType.GROUP, ChatType.SUPERGROUP, ChatType.CHANNEL):
        return chat.id
    return get_user_selection(user.id) if user else None


def is_owner(update):
    return bool(update.effective_user and update.effective_user.id in (OWNER_ID, GLOBAL_CONTROLLER_ID))


async def is_admin(context, chat_id, user_id):
    """Verify a human administrator, with a second Telegram API route as fallback."""
    if user_id in (OWNER_ID, GLOBAL_CONTROLLER_ID):
        return True

    admin_statuses = ("administrator", "creator", "owner")
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        status = str(member.status).lower()
        if status in admin_statuses:
            return True
        logger.info(
            "Admin check: user %s is not an admin in chat %s (status=%s)",
            user_id, chat_id, status
        )
        # Fall through to the administrators-list check in case the direct
        # membership response is stale or inconsistent.
    except TelegramError as exc:
        logger.warning(
            "get_chat_member failed during user admin check (chat_id=%s, user_id=%s): %s",
            chat_id, user_id, exc
        )
    except Exception:
        logger.exception(
            "Unexpected user admin-check error (chat_id=%s, user_id=%s)",
            chat_id, user_id
        )

    try:
        administrators = await context.bot.get_chat_administrators(chat_id)
        for administrator in administrators:
            status = str(administrator.status).lower()
            if administrator.user.id == user_id and status in admin_statuses:
                logger.info(
                    "Admin check fallback succeeded (chat_id=%s, user_id=%s, status=%s)",
                    chat_id, user_id, status
                )
                return True
        logger.info(
            "Admin check fallback: user %s not found among admins in chat %s",
            user_id, chat_id
        )
    except TelegramError as exc:
        logger.warning(
            "get_chat_administrators failed during user admin check (chat_id=%s, user_id=%s): %s",
            chat_id, user_id, exc
        )
    except Exception:
        logger.exception(
            "Unexpected admin-list check error (chat_id=%s, user_id=%s)",
            chat_id, user_id
        )
    return False


async def is_actual_chat_admin(context, chat_id, user_id):
    """Check Telegram's real admin status, without owner/controller bypass."""
    admin_statuses = ("administrator", "creator", "owner")
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        if str(member.status).lower() in admin_statuses:
            return True
    except TelegramError as exc:
        logger.info("Direct admin check failed (chat_id=%s, user_id=%s): %s", chat_id, user_id, type(exc).__name__)
    try:
        administrators = await context.bot.get_chat_administrators(chat_id)
        return any(
            administrator.user.id == user_id
            and str(administrator.status).lower() in admin_statuses
            for administrator in administrators
        )
    except TelegramError as exc:
        logger.info("Admin-list check failed (chat_id=%s, user_id=%s): %s", chat_id, user_id, type(exc).__name__)
    return False


async def is_bot_admin(context, chat_id):
    try:
        member = await context.bot.get_chat_member(chat_id, context.bot.id)
        status = str(member.status).lower()
        return status in ("administrator", "creator", "owner")
    except TelegramError as exc:
        logger.warning(
            "Bot admin check failed (chat_id=%s, bot_id=%s): %s",
            chat_id, context.bot.id, exc
        )
        return False
    except Exception:
        logger.exception(
            "Unexpected bot admin-check error (chat_id=%s, bot_id=%s)",
            chat_id, context.bot.id
        )
        return False


async def check_managed_admin(update, context):
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return None

    # When the command is sent inside a group/channel, always verify against
    # that exact chat instead of relying on the user's previously selected chat.
    chat = update.effective_chat
    if chat and chat.type in (ChatType.GROUP, ChatType.SUPERGROUP, ChatType.CHANNEL):
        chat_id = chat.id
    else:
        chat_id = get_user_selection(user.id)

    if not chat_id:
        await message.reply_text("⚠️ আগে /start থেকে একটি Group বা Channel নির্বাচন করো।")
        return None

    if not await is_admin(context, chat_id, user.id):
        logger.warning(
            "Management command denied: user_id=%s chat_id=%s command=%s",
            user.id, chat_id, message.text
        )
        await message.reply_text("❌ এই Group/Channel-এর Admin permission পাওয়া যায়নি।")
        return None

    if not await is_bot_admin(context, chat_id):
        await message.reply_text("⚠️ আগে Bot-কে Group/Channel-এর Administrator করো।")
        return None

    return chat_id


def available_chats():
    with db() as conn:
        return conn.execute(
            "SELECT chat_id, title, chat_type FROM chats WHERE bot_is_admin=1 ORDER BY title COLLATE NOCASE"
        ).fetchall()


async def my_chat_member_update(update, context):
    event = update.my_chat_member
    if not event:
        return
    save_chat(event.chat, event.from_user.id if event.from_user else 0)
    active = event.new_chat_member.status in ("administrator", "creator")
    present = event.new_chat_member.status not in ("left", "kicked")
    with db() as conn:
        conn.execute("UPDATE chats SET bot_is_admin=?, bot_is_present=? WHERE chat_id=?", (int(active), int(present), event.chat.id))
        if present:
            conn.execute("INSERT OR IGNORE INTO settings (chat_id) VALUES (?)", (event.chat.id,))


async def handle_join_request(update, context):
    request = update.chat_join_request
    if not request:
        return
    chat_id = request.chat.id
    if not get_setting(chat_id, "approval_mode", 0):
        return
    try:
        await context.bot.approve_chat_join_request(chat_id=chat_id, user_id=request.from_user.id)
        logger.info("Auto-approved join request: chat_id=%s user_id=%s", chat_id, request.from_user.id)
    except TelegramError as exc:
        logger.warning("Join request approval failed (chat_id=%s): %s", chat_id, type(exc).__name__)


async def track_group_message(update, context):
    chat = update.effective_chat
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP, ChatType.CHANNEL):
        return
    save_chat(chat)
    active = await is_bot_admin(context, chat.id)
    with db() as conn:
        conn.execute("UPDATE chats SET bot_is_admin=?, bot_is_present=1 WHERE chat_id=?", (int(active), chat.id))


# ============================================================
# KEYBOARDS & MAIN MENUS
# ============================================================

def main_keyboard(bot_username="", user_id=None):
    add_url = f"https://t.me/{bot_username}?startgroup=true" if bot_username else "https://t.me/"
    rows = [
        [InlineKeyboardButton("➕ Add me to a Group", url=add_url)],
        [InlineKeyboardButton("👥 Select Group", callback_data="menu:groups"),
         InlineKeyboardButton("📢 Select Channel", callback_data="menu:channels")],
    ]
    if user_id == OWNER_ID:
        rows.append([InlineKeyboardButton("👑 Owner Dashboard", callback_data="owner:dashboard")])
    if not CLONE_WORKER:
        rows.extend([
            [InlineKeyboardButton("🤖 Create My Bot", callback_data="clone:create")],
            [InlineKeyboardButton("⚙️ Manage My Bots", callback_data="clone:list")],
            [InlineKeyboardButton("📋 My Bots", callback_data="clone:list")],
        ])
    rows.append([InlineKeyboardButton("📖 Help & Guide", callback_data="menu:help")])
    return InlineKeyboardMarkup(rows)


def owner_dashboard_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌐 All Groups", callback_data="owner:allgroups"),
         InlineKeyboardButton("🌐 All Channels", callback_data="owner:allchannels")],
        [InlineKeyboardButton("📢 Broadcast", callback_data="owner:broadcast")],
        [InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")],
    ])


def dashboard_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🗂 Filters", callback_data="feature:filters")],
        [InlineKeyboardButton("👋 Welcome Settings", callback_data="feature:welcome")],
        [InlineKeyboardButton("⚙️ Group Settings", callback_data="feature:settings"),
         InlineKeyboardButton("⚙️ Personal Commands", callback_data="feature:personal")],
        [InlineKeyboardButton("🛡 Anti-Spam", callback_data="feature:antispam")],
        [InlineKeyboardButton("📊 Statistics", callback_data="setting:stats")],
        [InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")],
    ])


async def chat_selection_keyboard(kind, user_id, context, owner_all=False):
    rows = []
    chats = available_chats()
    if owner_all and user_id == OWNER_ID:
        with db() as conn:
            chats = conn.execute(
                "SELECT chat_id, title, chat_type FROM chats WHERE bot_is_admin=1 ORDER BY title COLLATE NOCASE"
            ).fetchall()

    for chat in chats:
        # Refresh stale DB state and show only chats where the bot is currently admin.
        if not await is_bot_admin(context, chat["chat_id"]):
            with db() as conn:
                conn.execute("UPDATE chats SET bot_is_admin=0 WHERE chat_id=?", (chat["chat_id"],))
            continue
        ctype = chat["chat_type"]
        if kind == "group" and ctype not in ("group", "supergroup"):
            continue
        if kind == "channel" and ctype != "channel":
            continue
        # Select Group/Channel must verify the owner's real Telegram admin status.
        # All Groups/Channels only require the bot itself to be an administrator.
        if not (owner_all and user_id == OWNER_ID):
            if user_id == OWNER_ID:
                if not await is_actual_chat_admin(context, chat["chat_id"], user_id):
                    continue
            elif not await is_admin(context, chat["chat_id"], user_id):
                continue

        title = (chat["title"] or str(chat["chat_id"]))[:45]
        chat_id = chat["chat_id"]
        buttons = [
            InlineKeyboardButton(f"📌 {title}", callback_data=f"selectchat:{chat_id}")
        ]

        join_url = ""
        try:
            chat_info = await context.bot.get_chat(chat_id)
            username = getattr(chat_info, "username", None)
            if username:
                join_url = f"https://t.me/{username}"
            else:
                join_url = getattr(chat_info, "invite_link", None) or ""
                if not join_url and await is_bot_admin(context, chat_id):
                    join_url = await context.bot.export_chat_invite_link(chat_id)
        except TelegramError as exc:
            logger.info("Could not obtain Join link for chat %s: %s", chat_id, type(exc).__name__)

        if join_url:
            buttons.append(InlineKeyboardButton("🔗 Join", url=join_url))
        rows.append(buttons)

    if not rows:
        rows.append([InlineKeyboardButton("No registered chats found", callback_data="owner:dashboard" if owner_all and user_id == OWNER_ID else "menu:home")])
    rows.append([InlineKeyboardButton("🔙 Owner Dashboard" if owner_all and user_id == OWNER_ID else "🔙 Main Menu",
                                      callback_data="owner:dashboard" if owner_all and user_id == OWNER_ID else "menu:home")])
    return InlineKeyboardMarkup(rows)


def filter_menu_keyboard(kind):
    rows = [
        [InlineKeyboardButton("➕ Add", callback_data=f"action:{kind}:add")],
        [InlineKeyboardButton("🗑 Delete", callback_data=f"action:{kind}:delete")],
    ]
    if kind == "button":
        rows.append([InlineKeyboardButton("➕ Add Keyword to Existing Filter", callback_data="action:button:add_keyword")])
        rows.append([InlineKeyboardButton("🛠 Fix Blank Keyword", callback_data="action:button:fix_blank")])
    rows.append([InlineKeyboardButton("📋 List", callback_data=f"action:{kind}:list")])
    if kind == "button":
        rows.append([InlineKeyboardButton("🛠 Manage Buttons", callback_data="action:button:manage")])
    rows.append([InlineKeyboardButton("🔙 Back to Dashboard", callback_data="menu:dashboard")])
    return InlineKeyboardMarkup(rows)


def welcome_settings_keyboard(chat_id):
    enabled = get_setting(chat_id, "welcome", 1)
    toggle = "🔴 Disable Welcome" if enabled else "🟢 Enable Welcome"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ Set Welcome Message", callback_data="welcome:set")],
        [InlineKeyboardButton("👁 Preview Welcome", callback_data="welcome:preview")],
        [InlineKeyboardButton("🗑 Delete Welcome Buttons", callback_data="welcome:deletebuttons")],
        [InlineKeyboardButton(toggle, callback_data="welcome:toggle")],
        [InlineKeyboardButton("🔄 Reset Welcome", callback_data="welcome:reset")],
        [InlineKeyboardButton("🔙 Back to Dashboard", callback_data="menu:dashboard")],
    ])


def welcome_editor_keyboard(chat_id):
    with db() as conn:
        row = conn.execute("SELECT media_below FROM settings WHERE chat_id=?", (chat_id,)).fetchone()
    media_below = bool(row["media_below"]) if row and "media_below" in row.keys() else False
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 Text", callback_data="wel_edit:text"),
         InlineKeyboardButton("👁 See Text", callback_data="wel_edit:see_text")],
        [InlineKeyboardButton("🖼 Media", callback_data="wel_edit:media"),
         InlineKeyboardButton("👁 See Media", callback_data="wel_edit:see_media")],
        [InlineKeyboardButton("🔘 Buttons", callback_data="wel_edit:buttons"),
         InlineKeyboardButton("👁 Full Preview", callback_data="wel_edit:preview")],
        [InlineKeyboardButton("⬇️ Media Below Text: " + ("ON" if media_below else "OFF"), callback_data="wel_edit:media_order")],
        [InlineKeyboardButton("📚 Select a Topic", callback_data="wel_edit:topic")],
        [InlineKeyboardButton("🔙 Back", callback_data="feature:welcome")],
    ])


def prompt_keyboard(remove_callback="prompt:remove", cancel_callback="prompt:cancel"):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🚫 Remove message", callback_data=remove_callback),
        InlineKeyboardButton("❌ Cancel", callback_data=cancel_callback),
    ]])


async def show_main_menu(update, context):
    bot = await context.bot.get_me()
    start_text = "Welcome to Teach Guru Filter Bot!\nSelect a group or channel to manage."
    with db() as conn:
        row = conn.execute("SELECT message FROM start_config WHERE id=1").fetchone()
        buttons = conn.execute("SELECT text, url FROM start_buttons ORDER BY position, id").fetchall()
    if row:
        start_text = row["message"]
    rows = [[InlineKeyboardButton(b["text"], url=b["url"])] for b in buttons]
    rows.extend(main_keyboard(bot.username, update.effective_user.id if update.effective_user else None).inline_keyboard)
    await update.effective_message.reply_text(start_text, reply_markup=InlineKeyboardMarkup(rows))


async def show_dashboard(query, chat_id):
    await query.edit_message_text(
        f"📊 {get_chat_title(chat_id)}\n\nChoose a feature:",
        reply_markup=dashboard_keyboard(),
    )




def build_filters_preview(chat_id):
    """Read-only preview of all filters saved for the selected group."""
    with db() as conn:
        text_rows = conn.execute(
            "SELECT keyword, reply_text FROM text_filters WHERE chat_id=? ORDER BY keyword COLLATE NOCASE",
            (chat_id,),
        ).fetchall()
        button_rows = conn.execute(
            "SELECT keyword, reply_text, button_text FROM button_filters WHERE chat_id=? ORDER BY keyword COLLATE NOCASE",
            (chat_id,),
        ).fetchall()
        custom_buttons = conn.execute(
            "SELECT keyword, text, button_type FROM button_filter_buttons WHERE chat_id=? ORDER BY keyword COLLATE NOCASE,row_number,id",
            (chat_id,),
        ).fetchall()
        media_rows = conn.execute(
            "SELECT keyword, media_type FROM media_filters WHERE chat_id=? ORDER BY keyword COLLATE NOCASE",
            (chat_id,),
        ).fetchall()

    total = len(text_rows) + len(button_rows) + len(media_rows)
    lines = [
        f"👁 FILTERS PREVIEW — {get_chat_title(chat_id)}",
        "",
        f"📊 Total: {total} filters",
        f"🔎 Text: {len(text_rows)}  |  🔘 Button: {len(button_rows)}  |  🎬 Media: {len(media_rows)}",
        "",
        "🔎 TEXT FILTERS",
    ]
    if text_rows:
        for row in text_rows[:12]:
            reply = (row["reply_text"] or "").replace("\\n", " ").strip()
            if len(reply) > 85:
                reply = reply[:82] + "..."
            lines.append(f"• {row['keyword']} → {reply or '(empty reply)'}")
        if len(text_rows) > 12:
            lines.append(f"…and {len(text_rows) - 12} more")
    else:
        lines.append("• No text filters saved.")

    lines.extend(["", "🔘 BUTTON FILTERS"])
    if button_rows:
        for row in button_rows[:12]:
            reply = (row["reply_text"] or "").replace("\\n", " ").strip()
            if len(reply) > 65:
                reply = reply[:62] + "..."
            lines.append(f"• {row['keyword']} → {reply or '(no reply)'}")
            if row["button_text"]:
                lines.append(f"  ↳ Button: {row['button_text']}")
        if len(button_rows) > 12:
            lines.append(f"…and {len(button_rows) - 12} more")
    else:
        lines.append("• No button filters saved.")

    if custom_buttons:
        lines.extend(["", "🧩 CUSTOM BUTTONS"])
        for row in custom_buttons[:16]:
            lines.append(f"• {row['keyword']} — {row['text']} [{row['button_type']}]")
        if len(custom_buttons) > 16:
            lines.append(f"…and {len(custom_buttons) - 16} more")

    lines.extend(["", "🎬 MEDIA FILTERS"])
    if media_rows:
        for row in media_rows[:12]:
            lines.append(f"• {row['keyword']} — {row['media_type']}")
        if len(media_rows) > 12:
            lines.append(f"…and {len(media_rows) - 12} more")
    else:
        lines.append("• No media filters saved.")

    lines.extend(["", "✅ Preview only. Nothing was changed or deleted."])
    return "\\n".join(lines)[:3900]


def filters_preview_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Refresh Preview", callback_data="feature:preview")],
        [InlineKeyboardButton("🔙 Back to Dashboard", callback_data="menu:dashboard")],
    ])


# ============================================================
# WELCOME PLACEHOLDERS & BUTTON RENDERING
# ============================================================

def render_template(template, user, chat):
    now = datetime.now()
    first = user.first_name or "User"
    last = user.last_name or ""
    mention = f'<a href="tg://user?id={user.id}">{html.escape(first)}</a>'
    replacements = {
        "{ID}": str(user.id),
        "{NAME}": html.escape(first),
        "{SURNAME}": html.escape(last),
        "{NAMESURNAME}": html.escape((first + " " + last).strip()),
        "{LANG}": html.escape(user.language_code or "unknown"),
        "{DATE}": now.strftime("%d-%m-%Y"),
        "{TIME}": now.strftime("%I:%M %p"),
        "{WEEKDAY}": now.strftime("%A"),
        "{MENTION}": mention,
        "{USERNAME}": "@" + html.escape(user.username) if user.username else "Not set",
        "{GROUPNAME}": html.escape(chat.title or "Group"),
        "{RULES}": html.escape(get_group_rules(chat.id)),
        "{mention}": mention,
        "{name}": html.escape(first),
        "{chat}": html.escape(chat.title or "Group"),
    }
    for key, value in replacements.items():
        template = template.replace(key, value)
    return template


def get_group_rules(chat_id):
    with db() as conn:
        row = conn.execute("SELECT rules FROM chat_rules WHERE chat_id=?", (chat_id,)).fetchone()
    return row["rules"] if row else "No rules have been set."


def load_buttons(table, chat_id, keyword=None):
    with db() as conn:
        if table == "welcome_buttons":
            return conn.execute(
                "SELECT * FROM welcome_buttons WHERE chat_id=? ORDER BY row_number, id", (chat_id,)
            ).fetchall()
        return conn.execute(
            "SELECT * FROM button_filter_buttons WHERE chat_id=? AND keyword=? ORDER BY row_number, id",
            (chat_id, keyword),
        ).fetchall()


def make_inline_button(row, prefix):
    label = row["text"]
    kind = (row["button_type"] or "link").lower()
    data = row["button_data"] or ""
    color = (row["color"] or "transparent").lower()
    style = {"blue": "primary", "red": "danger", "green": "success"}.get(color)
    emoji_id = row["icon_custom_emoji_id"] if "icon_custom_emoji_id" in row.keys() else ""
    common = {}
    if style:
        common["style"] = style
    if emoji_id:
        common["icon_custom_emoji_id"] = emoji_id
    if kind == "link":
        return InlineKeyboardButton(label, url=data, **common)
    if kind == "share":
        # Format: message | optional URL. Telegram's share dialog accepts both.
        share_text, share_url = data, ""
        if " | " in data:
            share_text, share_url = [part.strip() for part in data.split(" | ", 1)]
        share_link = "https://t.me/share/url?url=" + quote(share_url) + "&text=" + quote(share_text)
        return InlineKeyboardButton(label, url=share_link, **common)
    if kind == "copy":
        if CopyTextButton:
            try:
                return InlineKeyboardButton(label, copy_text=CopyTextButton(text=data), **common)
            except Exception:
                pass
        return InlineKeyboardButton(label, callback_data=f"{prefix}:copy:{row['id']}", **common)
    return InlineKeyboardButton(label, callback_data=f"{prefix}:{kind}:{row['id']}", **common)


def buttons_markup(rows, prefix):
    grouped = defaultdict(list)
    for row in rows:
        grouped[int(row["row_number"] or 0)].append(make_inline_button(row, prefix))
    keyboard = [grouped[key] for key in sorted(grouped)]
    return InlineKeyboardMarkup(keyboard) if keyboard else None


def insert_custom_button(conn, table, chat_id, label, kind, data, color="transparent", row_number=0, keyword=None, emoji_id=""):
    if table == "welcome_buttons":
        conn.execute(
            """INSERT INTO welcome_buttons
               (chat_id,text,url,button_type,button_data,color,row_number,icon_custom_emoji_id)
               VALUES(?,?, '',?,?,?,?,?)""",
            (chat_id, label, kind, data, color, row_number, emoji_id),
        )
    else:
        conn.execute(
            """INSERT INTO button_filter_buttons
               (chat_id,keyword,text,button_type,button_data,color,row_number,icon_custom_emoji_id)
               VALUES(?,?,?,?,?,?,?,?)""",
            (chat_id, keyword, label, kind, data, color, row_number, emoji_id),
        )


# ============================================================
# WELCOME SEND, PREVIEW & EDITOR
# ============================================================

async def send_welcome_for_user(message, user, context, preview=False):
    chat = message.chat
    if not preview and not get_setting(chat.id, "welcome", 1):
        return
    with db() as conn:
        text_row = conn.execute("SELECT message FROM welcome_messages WHERE chat_id=?", (chat.id,)).fetchone()
        media_row = conn.execute("SELECT * FROM welcome_media WHERE chat_id=?", (chat.id,)).fetchone()
        setting = conn.execute("SELECT * FROM settings WHERE chat_id=?", (chat.id,)).fetchone()
    text_value = text_row["message"] if text_row else "Welcome {MENTION} to {GROUPNAME}!"
    rendered = render_template(text_value, user, chat)
    media_below = bool(setting["media_below"]) if setting and "media_below" in setting.keys() else False
    rows = load_buttons("welcome_buttons", chat.id)
    markup = buttons_markup(rows, "wb")

    async def send_media():
        if not media_row:
            return
        cap = render_template(media_row["caption"] or "", user, chat)
        kind, fid = media_row["media_type"], media_row["file_id"]
        if kind == "photo":
            await message.reply_photo(fid, caption=cap or None, reply_markup=markup)
        elif kind == "video":
            await message.reply_video(fid, caption=cap or None, reply_markup=markup)
        elif kind == "document":
            await message.reply_document(fid, caption=cap or None, reply_markup=markup)
        elif kind == "animation":
            await message.reply_animation(fid, caption=cap or None, reply_markup=markup)
        elif kind == "sticker":
            await message.reply_sticker(fid, reply_markup=markup)
        else:
            await message.reply_text(rendered, parse_mode="HTML", reply_markup=markup)

    if media_row and not media_below:
        await send_media()
        if rendered:
            await message.reply_text(rendered, parse_mode="HTML", reply_markup=None if media_row else markup)
    else:
        if rendered:
            await message.reply_text(rendered, parse_mode="HTML", reply_markup=markup if not media_row else None)
        if media_row:
            await send_media()


async def new_member_welcome(update, context):
    message = update.effective_message
    if not message or not message.new_chat_members:
        return
    save_chat(message.chat)
    for user in message.new_chat_members:
        if user.is_bot:
            continue
        await send_welcome_for_user(message, user, context)


async def welcome_command(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    if not context.args:
        enabled = get_setting(chat_id, "welcome", 1)
        await update.effective_message.reply_text(
            f"👋 Welcome status: {'ON' if enabled else 'OFF'}",
            reply_markup=welcome_settings_keyboard(chat_id),
        )
        return
    value = context.args[0].lower()
    if value in ("on", "off"):
        set_setting(chat_id, "welcome", int(value == "on"))
        await update.effective_message.reply_text(f"✅ Welcome {value.upper()}.")
    else:
        await update.effective_message.reply_text("Use /welcome on or /welcome off")


async def set_welcome_command(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    value = update.effective_message.text.partition(" ")[2].strip()
    if not value:
        context.user_data["v7_state"] = {"kind": "welcome_text", "chat_id": chat_id}
        await update.effective_message.reply_text(
            "✏️ Send the welcome message now. HTML and placeholders are supported:\n"
            "{ID}, {NAME}, {SURNAME}, {NAMESURNAME}, {LANG}, {DATE}, {TIME}, "
            "{WEEKDAY}, {MENTION}, {USERNAME}, {GROUPNAME}, {RULES}",
            reply_markup=prompt_keyboard(),
        )
        return
    with db() as conn:
        conn.execute(
            "INSERT INTO welcome_messages(chat_id,message) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET message=excluded.message",
            (chat_id, value),
        )
    await update.effective_message.reply_text("✅ Welcome message saved.")


async def add_welcome_button(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    raw = update.effective_message.text.partition(" ")[2].strip()
    if not raw:
        context.user_data["v7_state"] = {"kind": "welcome_custom_buttons", "chat_id": chat_id}
        await update.effective_message.reply_text(
            "🔘 Send buttons, one row per line. Use `Button title - https://example.com`; "
            "put two buttons on one row with `&&`. Popup: `Button title - popup: Message`.",
            parse_mode="Markdown",
            reply_markup=prompt_keyboard(),
        )
        return
    await save_custom_button_lines(chat_id, raw)
    await update.effective_message.reply_text("✅ Welcome buttons saved.")


async def save_custom_button_lines(chat_id, raw):
    with db() as conn:
        current = conn.execute("SELECT COALESCE(MAX(row_number),-1) AS n FROM welcome_buttons WHERE chat_id=?", (chat_id,)).fetchone()["n"]
        for offset, line in enumerate(raw.splitlines()):
            for part in line.split("&&"):
                if " - " not in part:
                    continue
                label, target = [x.strip() for x in part.split(" - ", 1)]
                if not label or not target:
                    continue
                if target.lower().startswith("popup:"):
                    insert_custom_button(conn, "welcome_buttons", chat_id, label, "popup", target[6:].strip(), row_number=current + 1 + offset)
                elif target.lower().startswith("alert:"):
                    insert_custom_button(conn, "welcome_buttons", chat_id, label, "alert", target[6:].strip(), row_number=current + 1 + offset)
                elif target.startswith("http://") or target.startswith("https://") or target.startswith("t.me/"):
                    url = target if target.startswith("http") else "https://" + target
                    insert_custom_button(conn, "welcome_buttons", chat_id, label, "link", url, row_number=current + 1 + offset)


async def show_welcome_message(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    with db() as conn:
        row = conn.execute("SELECT message FROM welcome_messages WHERE chat_id=?", (chat_id,)).fetchone()
    await update.effective_message.reply_text(row["message"] if row else "No custom welcome message set.")


async def delete_welcome_buttons(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    with db() as conn:
        conn.execute("DELETE FROM welcome_buttons WHERE chat_id=?", (chat_id,))
    await update.effective_message.reply_text("🗑 Welcome buttons deleted.")


# ============================================================
# BUTTON BUILDER WIZARD (WELCOME + BUTTON FILTERS)
# ============================================================

BUTTON_TYPES = {
    "popup": "Pop-up Window",
    "link": "URL Button",
    "alert": "Alert Button",
    "share": "Share",
    "copy": "Copy",
    "regulation": "Regulation",
    "personal": "Personal Command",
    "delete": "Delete Message",
}


def button_type_keyboard(target):
    rows = []
    for kind, title in BUTTON_TYPES.items():
        rows.append([InlineKeyboardButton(title, callback_data=f"bt_type:{target}:{kind}")])
    rows.append([InlineKeyboardButton("❌ Cancel", callback_data="bt_cancel")])
    return InlineKeyboardMarkup(rows)


def start_button_wizard(context, target, chat_id, keyword=None, reply_text=""):
    context.user_data["v7_button"] = {
        "target": target, "chat_id": chat_id, "keyword": keyword,
        "reply_text": reply_text, "values": {}, "stage": "name",
    }


async def ask_button_field(message, wizard):
    kind = wizard["values"].get("type")
    stage = wizard["stage"]
    if stage == "name":
        prompt = "Send the button name:"
    elif stage == "data":
        prompts = {
            "link": "Send the button URL (https://...):",
            "popup": "Send the popup message:",
            "alert": "Send the alert message:",
            "share": "Send share text, optionally followed by ` | https://example.com` for a shared URL:",
            "copy": "Send the text that the button should copy:",
            "regulation": "Send custom rules, or type USE GROUP RULES:",
            "personal": "Send the personal command (example: /help):",
            "delete": "No extra text needed. Choose a colour:",
        }
        prompt = prompts.get(kind, "Send button data:")
    elif stage == "color":
        await message.reply_text("Choose a background colour:", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("Transparent", callback_data="bt_color:transparent")],
            [InlineKeyboardButton("Blue", callback_data="bt_color:blue"), InlineKeyboardButton("Red", callback_data="bt_color:red")],
            [InlineKeyboardButton("Green", callback_data="bt_color:green")],
            [InlineKeyboardButton("❌ Cancel", callback_data="bt_cancel")],
        ]))
        return
    else:
        prompt = "Send button data:"
    await message.reply_text(prompt, reply_markup=prompt_keyboard("bt_remove", "bt_cancel"))


async def finish_button_wizard(update, context, color):
    wizard = context.user_data.pop("v7_button", None)
    if not wizard:
        return
    values = wizard["values"]
    chat_id = wizard["chat_id"]
    target = wizard["target"]
    with db() as conn:
        if target == "welcome":
            row = conn.execute("SELECT COALESCE(MAX(row_number),-1) n FROM welcome_buttons WHERE chat_id=?", (chat_id,)).fetchone()
            insert_custom_button(conn, "welcome_buttons", chat_id, values["name"], values["type"], values.get("data", ""), color, row["n"] + 1, emoji_id=values.get("emoji_id", ""))
        else:
            keyword = wizard["keyword"]
            aliases = wizard.get("aliases", [keyword])
            cols = table_columns(conn, "button_filters")
            if "reply" in cols:
                conn.execute(
                    """INSERT INTO button_filters(chat_id,keyword,reply,reply_text,button_text,button_url)
                       VALUES(?,?,?,?,?,?) ON CONFLICT(chat_id,keyword) DO UPDATE SET
                       reply=excluded.reply, reply_text=excluded.reply_text,
                       button_text=excluded.button_text, button_url=excluded.button_url""",
                    (chat_id, keyword, wizard.get("reply_text", ""), wizard.get("reply_text", ""),
                     values["name"] if values["type"] == "link" else "",
                     values.get("data", "") if values["type"] == "link" else ""),
                )
            else:
                conn.execute(
                    """INSERT INTO button_filters(chat_id,keyword,reply_text,button_text,button_url)
                       VALUES(?,?,?,?,?) ON CONFLICT(chat_id,keyword) DO UPDATE SET
                       reply_text=excluded.reply_text, button_text=excluded.button_text,
                       button_url=excluded.button_url""",
                    (chat_id, keyword, wizard.get("reply_text", ""),
                     values["name"] if values["type"] == "link" else "",
                     values.get("data", "") if values["type"] == "link" else ""),
                )
            conn.execute("DELETE FROM button_filter_aliases WHERE chat_id=? AND keyword=?", (chat_id, keyword))
            for alias in aliases:
                if alias != keyword:
                    conn.execute("INSERT OR REPLACE INTO button_filter_aliases(chat_id,alias,keyword) VALUES(?,?,?)", (chat_id, alias, keyword))
            row = conn.execute("SELECT COALESCE(MAX(row_number),-1) n FROM button_filter_buttons WHERE chat_id=? AND keyword=?", (chat_id, keyword)).fetchone()
            insert_custom_button(conn, "button_filter_buttons", chat_id, values["name"], values["type"], values.get("data", ""), color, row["n"] + 1, keyword, values.get("emoji_id", ""))
    await update.callback_query.edit_message_text(
        "✅ Button saved. The selected Telegram button style has been applied where the user's Telegram client supports it.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👁 View Filters Preview", callback_data="feature:preview")],
                                           [InlineKeyboardButton("🔙 Back to Dashboard", callback_data="menu:dashboard")]]),
    )


# ============================================================
# FILTER COMMANDS
# ============================================================

async def add_text_filter(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    raw = update.effective_message.text.partition(" ")[2].strip()
    if "|" not in raw:
        await update.effective_message.reply_text("Use: /add keyword | reply message\nExample: /add hello | Hello!")
        return
    keyword, reply = [x.strip() for x in raw.split("|", 1)]
    if not keyword or not reply:
        await update.effective_message.reply_text("❌ Keyword and reply are required.")
        return
    with db() as conn:
        cols = table_columns(conn, "text_filters")
        if "reply" in cols:
            conn.execute("INSERT OR REPLACE INTO text_filters(chat_id,keyword,reply,reply_text) VALUES(?,?,?,?)", (chat_id, keyword.lower(), reply, reply))
        else:
            conn.execute("INSERT OR REPLACE INTO text_filters(chat_id,keyword,reply_text) VALUES(?,?,?)", (chat_id, keyword.lower(), reply))
    await update.effective_message.reply_text(
        f"✅ Text filter added: {keyword}",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👁 View Filters Preview", callback_data="feature:preview")]]),
    )


async def delete_text_filter(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    keyword = update.effective_message.text.partition(" ")[2].strip().lower()
    if not keyword:
        await update.effective_message.reply_text("Use: /del keyword")
        return
    with db() as conn:
        cur = conn.execute("DELETE FROM text_filters WHERE chat_id=? AND keyword=?", (chat_id, keyword))
    await update.effective_message.reply_text("✅ Deleted." if cur.rowcount else "❌ Filter not found.")


async def list_text_filters(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    with db() as conn:
        rows = conn.execute("SELECT keyword FROM text_filters WHERE chat_id=? ORDER BY keyword COLLATE NOCASE", (chat_id,)).fetchall()
    await update.effective_message.reply_text("🔎 TEXT FILTERS\n\n" + ("\n".join(f"{i}. {r['keyword']}" for i, r in enumerate(rows, 1)) if rows else "No text filters."))


async def add_button_filter(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    raw = update.effective_message.text.partition(" ")[2].strip()
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) != 4 or not all(parts):
        await update.effective_message.reply_text("Use: /addbutton keyword | reply | button text | URL")
        return
    keyword, reply, label, url = parts
    if not re.match(r"^https?://", url, re.I):
        await update.effective_message.reply_text("❌ URL must start with http:// or https://")
        return
    with db() as conn:
        cols = table_columns(conn, "button_filters")
        if "reply" in cols:
            conn.execute("INSERT OR REPLACE INTO button_filters(chat_id,keyword,reply,reply_text,button_text,button_url) VALUES(?,?,?,?,?,?)", (chat_id, keyword.lower(), reply, reply, label, url))
        else:
            conn.execute("INSERT OR REPLACE INTO button_filters(chat_id,keyword,reply_text,button_text,button_url) VALUES(?,?,?,?,?)", (chat_id, keyword.lower(), reply, label, url))
        conn.execute("DELETE FROM button_filter_buttons WHERE chat_id=? AND keyword=?", (chat_id, keyword.lower()))
        insert_custom_button(conn, "button_filter_buttons", chat_id, label, "link", url, "transparent", 0, keyword.lower())
    await update.effective_message.reply_text(
        "✅ Button filter added.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👁 View Filters Preview", callback_data="feature:preview")]]),
    )


async def delete_button_filter(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    keyword = update.effective_message.text.partition(" ")[2].strip().lower()
    if not keyword:
        await update.effective_message.reply_text("Use: /delbutton keyword")
        return
    with db() as conn:
        conn.execute("DELETE FROM button_filter_buttons WHERE chat_id=? AND keyword=?", (chat_id, keyword))
        cur = conn.execute("DELETE FROM button_filters WHERE chat_id=? AND keyword=?", (chat_id, keyword))
    with db() as conn:
        conn.execute("DELETE FROM button_filter_aliases WHERE chat_id=? AND (alias=? OR keyword=?)", (chat_id, keyword, keyword))
    await update.effective_message.reply_text("✅ Deleted." if cur.rowcount else "❌ Button filter not found.")


async def list_button_filters(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    with db() as conn:
        rows = conn.execute("SELECT keyword,button_text,button_url FROM button_filters WHERE chat_id=? ORDER BY keyword", (chat_id,)).fetchall()
        extras = conn.execute("SELECT keyword,text,button_type FROM button_filter_buttons WHERE chat_id=? ORDER BY keyword,row_number,id", (chat_id,)).fetchall()
    lines = [f"{r['keyword']} — {r['button_text']} ({r['button_url']})" for r in rows]
    lines += [f"{r['keyword']} — {r['text']} [{r['button_type']}]" for r in extras]
    await update.effective_message.reply_text("🔘 BUTTON FILTERS\n\n" + ("\n".join(lines) if lines else "No button filters."))


async def add_media_filter(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    message = update.effective_message
    source = message.reply_to_message
    keyword = message.text.partition(" ")[2].strip().lower()
    if not source or not keyword:
        await message.reply_text("Reply to a photo/video/document with /addmedia keyword")
        return
    media_type, file_id = None, None
    if source.photo:
        media_type, file_id = "photo", source.photo[-1].file_id
    elif source.video:
        media_type, file_id = "video", source.video.file_id
    elif source.document:
        media_type, file_id = "document", source.document.file_id
    elif source.animation:
        media_type, file_id = "animation", source.animation.file_id
    elif source.audio:
        media_type, file_id = "audio", source.audio.file_id
    elif source.voice:
        media_type, file_id = "voice", source.voice.file_id
    if not file_id:
        await message.reply_text("❌ Unsupported media. Use photo, video, document, animation, audio or voice.")
        return
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO media_filters(chat_id,keyword,media_type,file_id,caption) VALUES(?,?,?,?,?)", (chat_id, keyword, media_type, file_id, source.caption or ""))
    await message.reply_text(
        f"✅ Media filter saved: {keyword}",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👁 View Filters Preview", callback_data="feature:preview")]]),
    )


async def delete_media_filter(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    keyword = update.effective_message.text.partition(" ")[2].strip().lower()
    with db() as conn:
        cur = conn.execute("DELETE FROM media_filters WHERE chat_id=? AND keyword=?", (chat_id, keyword))
    await update.effective_message.reply_text("✅ Deleted." if cur.rowcount else "❌ Media filter not found.")


async def list_media_filters(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    with db() as conn:
        rows = conn.execute("SELECT keyword,media_type FROM media_filters WHERE chat_id=? ORDER BY keyword", (chat_id,)).fetchall()
    text = "🎬 MEDIA FILTERS\n\n" + ("\n".join(f"{r['keyword']} — {r['media_type']}" for r in rows) if rows else "No media filters.")
    await update.effective_message.reply_text(text)


# ============================================================
# AUTO FILTER & GROUP SETTINGS
# ============================================================

async def auto_filter_handler(update, context):
    message, chat = update.effective_message, update.effective_chat
    if not message or not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP) or not message.text:
        return
    if not get_setting(chat.id, "auto_filter", 1):
        return
    # Match complete phrases as well as single-word keywords.
    # Collapse repeated whitespace so "ID   STICK" matches "id stick".
    key = " ".join(message.text.strip().lower().split())
    if key.startswith("/"):
        key = key.split()[0].split("@")[0].lstrip("/").lower()
    if not key:
        return
    # Auto-enabled groups always read filters from the single master group.
    # The ON/OFF setting remains local to the group receiving the message.
    source_chat_id = MASTER_FILTER_GROUP_ID
    with db() as conn:
        alias_row = conn.execute("SELECT keyword FROM button_filter_aliases WHERE chat_id=? AND alias=?", (source_chat_id, key)).fetchone()
        if alias_row:
            key = alias_row["keyword"]
        text_row = conn.execute("SELECT reply_text FROM text_filters WHERE chat_id=? AND keyword=?", (source_chat_id, key)).fetchone()
        btn_row = conn.execute("SELECT * FROM button_filters WHERE chat_id=? AND keyword=?", (source_chat_id, key)).fetchone()
        media_row = conn.execute("SELECT * FROM media_filters WHERE chat_id=? AND keyword=?", (source_chat_id, key)).fetchone()
    if text_row:
        await message.reply_text(text_row["reply_text"])
        return
    if btn_row:
        buttons = load_buttons("button_filter_buttons", source_chat_id, key)
        if not buttons and btn_row["button_text"] and btn_row["button_url"]:
            await message.reply_text(btn_row["reply_text"] or "", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(btn_row["button_text"], url=btn_row["button_url"])]]))
        else:
            await message.reply_text(btn_row["reply_text"] or "", reply_markup=buttons_markup(buttons, "fb"))
        return
    if not media_row:
        return
    kind, fid = media_row["media_type"], media_row["file_id"]
    caption = media_row["caption"] or None
    if kind == "photo":
        await message.reply_photo(fid, caption=caption)
    elif kind == "video":
        await message.reply_video(fid, caption=caption)
    elif kind == "document":
        await message.reply_document(fid, caption=caption)
    elif kind == "animation":
        await message.reply_animation(fid, caption=caption)
    elif kind == "audio":
        await message.reply_audio(fid, caption=caption)
    elif kind == "voice":
        await message.reply_voice(fid)


async def auto_command(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    if not context.args:
        await update.effective_message.reply_text(f"Auto Filter: {'ON' if get_setting(chat_id, 'auto_filter', 1) else 'OFF'}\nUse /auto on or /auto off")
        return
    value = context.args[0].lower()
    if value not in ("on", "off"):
        await update.effective_message.reply_text("Use /auto on or /auto off")
        return
    set_setting(chat_id, "auto_filter", int(value == "on"))
    await update.effective_message.reply_text(f"✅ Auto Filter {value.upper()}.")


async def antispam_command(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    if not context.args:
        await update.effective_message.reply_text(f"Anti-Spam: {'ON' if get_setting(chat_id, 'antispam') else 'OFF'}\nUse /antispam on or /antispam off")
        return
    value = context.args[0].lower()
    if value not in ("on", "off"):
        await update.effective_message.reply_text("Use /antispam on or /antispam off")
        return
    set_setting(chat_id, "antispam", int(value == "on"))
    await update.effective_message.reply_text(f"✅ Anti-Spam {value.upper()}.")


async def antispam_handler(update, context):
    message, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not message or not chat or not user or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if user.is_bot or not get_setting(chat.id, "antispam", 0):
        return
    now = monotonic()
    q = spam_tracker[(chat.id, user.id)]
    while q and now - q[0] > SPAM_WINDOW_SECONDS:
        q.popleft()
    q.append(now)
    if len(q) > SPAM_MAX_MESSAGES:
        try:
            await context.bot.restrict_chat_member(
                chat.id, user.id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=int(datetime.now().timestamp()) + SPAM_MUTE_SECONDS,
            )
            await message.reply_text(f"🛡 {html.escape(user.first_name)} muted for spam.", parse_mode="HTML")
        except (TelegramError, TypeError):
            logger.warning("Could not restrict spammer in %s", chat.id)
        q.clear()


async def group_stats_text(chat_id):
    with db() as conn:
        counts = {}
        for table in ("text_filters", "button_filters", "media_filters", "welcome_buttons"):
            counts[table] = conn.execute(f"SELECT COUNT(*) n FROM {table} WHERE chat_id=?", (chat_id,)).fetchone()["n"]
    return (
        f"📊 Statistics — {get_chat_title(chat_id)}\n\n"
        f"Text Filters: {counts['text_filters']}\n"
        f"Button Filters: {counts['button_filters']}\n"
        f"Media Filters: {counts['media_filters']}\n"
        f"Welcome Buttons: {counts['welcome_buttons']}\n"
        f"Auto Filter: {'ON' if get_setting(chat_id, 'auto_filter', 1) else 'OFF'}\n"
        f"Anti-Spam: {'ON' if get_setting(chat_id, 'antispam', 0) else 'OFF'}"
    )


async def stats_command(update, context):
    if not is_owner(update):
        await update.effective_message.reply_text("❌ Owner only command.")
        return
    with db() as conn:
        chats = conn.execute("SELECT COUNT(*) n FROM chats").fetchone()["n"]
        tf = conn.execute("SELECT COUNT(*) n FROM text_filters").fetchone()["n"]
        bf = conn.execute("SELECT COUNT(*) n FROM button_filters").fetchone()["n"]
        mf = conn.execute("SELECT COUNT(*) n FROM media_filters").fetchone()["n"]
    await update.effective_message.reply_text(f"📊 BOT STATISTICS\n\nChats: {chats}\nText filters: {tf}\nButton filters: {bf}\nMedia filters: {mf}")


# ============================================================
# OWNER COMMANDS: CLONE, BROADCAST & START MENU BUTTONS
# ============================================================

async def clone_command(update, context):
    if not is_owner(update):
        await update.effective_message.reply_text("❌ Owner only command.")
        return
    if len(context.args) != 2:
        await update.effective_message.reply_text("Use: /clone SOURCE_CHAT_ID TARGET_CHAT_ID")
        return
    try:
        source, target = map(int, context.args)
    except ValueError:
        await update.effective_message.reply_text("Chat IDs must be numbers.")
        return
    if source == target:
        await update.effective_message.reply_text("Source and target cannot be the same chat.")
        return
    if not await is_bot_admin(context, target):
        await update.effective_message.reply_text("Bot must be admin in the target chat first.")
        return

    tables = (
        "text_filters", "button_filters", "button_filter_buttons", "media_filters",
        "welcome_messages", "welcome_media", "welcome_buttons", "chat_rules",
    )
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings(chat_id) VALUES(?)", (target,))
        source_settings = conn.execute("SELECT * FROM settings WHERE chat_id=?", (source,)).fetchone()
        if source_settings:
            cols = [c for c in source_settings.keys() if c != "chat_id"]
            conn.execute(
                "UPDATE settings SET " + ",".join(f"{c}=?" for c in cols) + " WHERE chat_id=?",
                [source_settings[c] for c in cols] + [target],
            )
        for table in tables:
            table_cols = table_columns(conn, table)
            if "chat_id" not in table_cols:
                continue
            conn.execute(f"DELETE FROM {table} WHERE chat_id=?", (target,))
            rows = conn.execute(f"SELECT * FROM {table} WHERE chat_id=?", (source,)).fetchall()
            for row in rows:
                cols = [c for c in row.keys() if c != "id"]
                vals = [target if c == "chat_id" else row[c] for c in cols]
                conn.execute(
                    f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                    vals,
                )
    await update.effective_message.reply_text("✅ Chat settings, filters, welcome content and buttons cloned.")


def broadcast_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 Text Broadcast", callback_data="broadcast:text")],
        [InlineKeyboardButton("🖼 Media Broadcast", callback_data="broadcast:media")],
        [InlineKeyboardButton("❌ Cancel", callback_data="broadcast:cancel")],
    ])


def broadcast_after_content_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔘 Add Buttons", callback_data="broadcast:addbuttons")],
        [InlineKeyboardButton("🚀 Send Broadcast", callback_data="broadcast:send")],
        [InlineKeyboardButton("❌ Cancel", callback_data="broadcast:cancel")],
    ])


async def send_broadcast(context, source_chat_id, message_id, buttons=None):
    with db() as conn:
        rows = conn.execute("SELECT DISTINCT chat_id FROM chats WHERE bot_is_present=1 AND chat_type IN ('group','supergroup','channel')").fetchall()
    markup = InlineKeyboardMarkup(buttons) if buttons else None
    sent = failed = 0
    for row in rows:
        try:
            await context.bot.copy_message(
                chat_id=row["chat_id"],
                from_chat_id=source_chat_id,
                message_id=message_id,
                reply_markup=markup,
            )
            sent += 1
        except TelegramError as exc:
            failed += 1
            logger.warning("Broadcast failed for chat %s: %s", row["chat_id"], type(exc).__name__)
        await asyncio.sleep(0.04)
    return sent, failed


async def broadcast_command(update, context):
    if not is_owner(update):
        await update.effective_message.reply_text("❌ Owner only command.")
        return
    context.user_data.pop("broadcast_state", None)
    await update.effective_message.reply_text(
        "📢 BROADCAST CENTER\n\nChoose what you want to send to all chats where the bot is registered.",
        reply_markup=broadcast_menu_keyboard(),
    )


async def broadcast_callback(update, context):
    query = update.callback_query
    if query.from_user.id not in (OWNER_ID, GLOBAL_CONTROLLER_ID):
        await query.answer("Owner only.", show_alert=True)
        return
    await query.answer()
    data = query.data
    if data == "broadcast:cancel":
        context.user_data.pop("broadcast_state", None)
        await query.edit_message_text("❌ Broadcast cancelled.")
        return
    if data == "broadcast:text":
        context.user_data["broadcast_state"] = {"kind": "content"}
        await query.edit_message_text(
            "📝 Send the text message now. You can add inline buttons in the next step.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="broadcast:cancel")]]),
        )
        return
    if data == "broadcast:media":
        context.user_data["broadcast_state"] = {"kind": "content"}
        await query.edit_message_text(
            "🖼 Send the photo, video, document, animation or audio now. Caption will be preserved. You can add inline buttons in the next step.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="broadcast:cancel")]]),
        )
        return
    if data == "broadcast:addbuttons":
        state = context.user_data.get("broadcast_state")
        if not state or not state.get("source_message_id"):
            await query.edit_message_text("❌ Broadcast content not found. Start again with /broadcast.")
            return
        state["kind"] = "buttons"
        await query.edit_message_text(
            "🔘 Send buttons one per line in this format:\nButton Text | https://example.com\n\n"
            "Example:\n📢 Join Channel | https://t.me/example\n🌐 Website | https://example.com\n\n"
            "Maximum 20 buttons. Use valid http/https URLs.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="broadcast:cancel")]]),
        )
        return
    if data == "broadcast:send":
        state = context.user_data.get("broadcast_state")
        if not state or not state.get("source_message_id"):
            await query.edit_message_text("❌ Broadcast content not found. Start again with /broadcast.")
            return
        await query.edit_message_text("⏳ Sending broadcast...")
        sent, failed = await send_broadcast(
            context, state["source_chat_id"], state["source_message_id"], state.get("buttons")
        )
        context.user_data.pop("broadcast_state", None)
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=f"✅ Broadcast finished.\nSent: {sent}\nFailed: {failed}",
        )




async def set_start_command(update, context):
    if not is_owner(update):
        return
    text = update.effective_message.text.partition(" ")[2].strip()
    if not text:
        await update.effective_message.reply_text("Use: /setstart welcome message")
        return
    with db() as conn:
        conn.execute("UPDATE start_config SET message=? WHERE id=1", (text,))
    await update.effective_message.reply_text("✅ Start message updated.")


async def add_start_button(update, context):
    if not is_owner(update):
        return
    raw = update.effective_message.text.partition(" ")[2].strip()
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) != 2 or not all(parts) or not re.match(r"^https?://", parts[1], re.I):
        await update.effective_message.reply_text("Use: /addstartbutton Button Text | https://example.com")
        return
    with db() as conn:
        conn.execute("INSERT INTO start_buttons(text,url,position) VALUES(?,?,COALESCE((SELECT MAX(position)+1 FROM start_buttons),0))", tuple(parts))
    await update.effective_message.reply_text("✅ Start button added.")


async def delete_start_button(update, context):
    if not is_owner(update):
        return
    with db() as conn:
        conn.execute("DELETE FROM start_buttons WHERE id=(SELECT id FROM start_buttons ORDER BY position DESC,id DESC LIMIT 1)")
    await update.effective_message.reply_text("✅ Last start button deleted.")


async def move_start_button(update, context):
    if not is_owner(update):
        return
    if len(context.args) != 2:
        await update.effective_message.reply_text("Use: /movestartbutton BUTTON_ID POSITION")
        return
    try:
        button_id, position = map(int, context.args)
    except ValueError:
        await update.effective_message.reply_text("Button ID and position must be numbers.")
        return
    with db() as conn:
        cur = conn.execute("UPDATE start_buttons SET position=? WHERE id=?", (position, button_id))
    await update.effective_message.reply_text("✅ Button position updated." if cur.rowcount else "Button ID not found.")


async def list_start_buttons(update, context):
    if not is_owner(update):
        return
    with db() as conn:
        rows = conn.execute("SELECT id,text,url FROM start_buttons ORDER BY position,id").fetchall()
    await update.effective_message.reply_text("\n".join(f"{r['id']}. {r['text']} — {r['url']}" for r in rows) or "No start buttons.")


async def set_rules_command(update, context):
    chat_id = await check_managed_admin(update, context)
    if not chat_id:
        return
    rules = update.effective_message.text.partition(" ")[2].strip()
    if not rules:
        await update.effective_message.reply_text("Use: /setrules your group rules")
        return
    with db() as conn:
        conn.execute("INSERT INTO chat_rules(chat_id,rules) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET rules=excluded.rules", (chat_id, rules))
    await update.effective_message.reply_text("✅ Group rules saved. Use {RULES} in welcome messages or Regulation buttons.")


# ============================================================
# PERSONAL COMMANDS
# ============================================================

async def setpersonal_command(update, context):
    user = update.effective_user
    raw = update.effective_message.text.partition(" ")[2]
    if "|" not in raw:
        await update.effective_message.reply_text("Use: /setpersonal command | reply")
        return
    command, reply = [x.strip() for x in raw.split("|", 1)]
    command = command.lstrip("/").lower()
    if not re.fullmatch(r"[a-z0-9_]{2,32}", command) or not reply:
        await update.effective_message.reply_text("Invalid command or empty reply.")
        return
    with db() as conn:
        conn.execute("INSERT INTO personal_commands(user_id,command,reply) VALUES(?,?,?) ON CONFLICT(user_id,command) DO UPDATE SET reply=excluded.reply", (user.id, command, reply))
    await update.effective_message.reply_text(f"✅ Personal command /{command} saved.")


async def delpersonal_command(update, context):
    user = update.effective_user
    command = context.args[0].lstrip("/").lower() if context.args else ""
    with db() as conn:
        cur = conn.execute("DELETE FROM personal_commands WHERE user_id=? AND command=?", (user.id, command))
    await update.effective_message.reply_text("✅ Deleted." if cur.rowcount else "Command not found. Use /listpersonal")


async def listpersonal_command(update, context):
    with db() as conn:
        rows = conn.execute("SELECT command FROM personal_commands WHERE user_id=? ORDER BY command", (update.effective_user.id,)).fetchall()
    await update.effective_message.reply_text("Your personal commands:\n" + ("\n".join("/" + r["command"] for r in rows) if rows else "No personal commands."))


async def personal_dynamic_command(update, context):
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user
    if not chat or not message or not message.text or not message.text.startswith("/"):
        return
    command = message.text.split()[0].lstrip("/").split("@")[0].lower()
    if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP) and get_setting(chat.id, "auto_filter", 1):
        source_chat_id = MASTER_FILTER_GROUP_ID
        with db() as conn:
            alias_row = conn.execute("SELECT keyword FROM button_filter_aliases WHERE chat_id=? AND alias=?", (source_chat_id, command)).fetchone()
            key = alias_row["keyword"] if alias_row else command
            row = conn.execute("SELECT * FROM button_filters WHERE chat_id=? AND keyword=?", (source_chat_id, key)).fetchone()
        if row:
            buttons = load_buttons("button_filter_buttons", source_chat_id, key)
            if not buttons and row["button_text"] and row["button_url"]:
                await message.reply_text(row["reply_text"] or "", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(row["button_text"], url=row["button_url"])] ]))
            else:
                await message.reply_text(row["reply_text"] or "", reply_markup=buttons_markup(buttons, "fb"))
            return
    if chat.type == ChatType.PRIVATE and user:
        with db() as conn:
            row = conn.execute("SELECT reply FROM personal_commands WHERE user_id=? AND command=?", (user.id, command)).fetchone()
        if row:
            await message.reply_text(row["reply"])


# ============================================================
# COMMAND HELP & PANELS
# ============================================================

HELP_TEXT = (
    "📖 TEACH GURU FILTER BOT — GUIDE\n\n"
    "/start — Main menu\n/help or /guide — Commands\n/panel — Dashboard\n\n"
    "TEXT FILTERS\n/add keyword | reply\n/del keyword\n/filters\n\n"
    "BUTTON FILTERS\n/addbutton keyword | reply | button text | URL\n/delbutton keyword\n/listbuttons\n\n"
    "MEDIA FILTERS\nReply to media: /addmedia keyword\n/delmedia keyword\n/listmedia\n\n"
    "SETTINGS\n/auto on|off\n/antispam on|off\n/welcome on|off\n/setwelcome message\n/setrules rules\n\n"
    "PERSONAL COMMANDS\n/setpersonal command | reply\n/delpersonal command\n/listpersonal\n\n"
    "Welcome placeholders: {ID}, {NAME}, {SURNAME}, {NAMESURNAME}, {LANG}, {DATE}, {TIME}, {WEEKDAY}, {MENTION}, {USERNAME}, {GROUPNAME}, {RULES}."
)


async def help_command(update, context):
    await update.effective_message.reply_text(HELP_TEXT)

async def admin_command(update, context):
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat

    # Only the configured bot owner may run this command.
    if not user or user.id != OWNER_ID:
        await message.reply_text("❌ This command is available only to the bot owner.")
        return

    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await message.reply_text("⚠️ Use /admin inside the group where you want to promote the bot owner.")
        return

    try:
        bot_member = await context.bot.get_chat_member(chat.id, context.bot.id)
        if bot_member.status != "administrator" or not getattr(bot_member, "can_promote_members", False):
            await message.reply_text(
                "❌ The bot must be an administrator with 'Add New Admins' permission before it can promote the bot owner."
            )
            return

        target = await context.bot.get_chat_member(chat.id, OWNER_ID)
        if target.status == "creator":
            await message.reply_text("ℹ️ The bot owner is already the group creator.")
            return

        await context.bot.promote_chat_member(
            chat_id=chat.id,
            user_id=OWNER_ID,
            is_anonymous=False,
            can_manage_chat=True,
            can_delete_messages=True,
            can_manage_video_chats=True,
            can_restrict_members=True,
            can_promote_members=True,
            can_change_info=True,
            can_invite_users=True,
            can_pin_messages=True,
            can_manage_topics=True,
        )
        await message.reply_text(
            "✅ Bot owner has been promoted to group administrator with all available group permissions.\n"
            "👤 Anonymous Admin: OFF"
        )
    except TelegramError as exc:
        logger.warning("Owner promotion failed in chat %s: %s", chat.id, type(exc).__name__)
        await message.reply_text(
            "❌ Could not promote the bot owner. Check that the bot has 'Add New Admins' permission "
            "and that Telegram allows this promotion."
        )




async def guide_command(update, context):
    await help_command(update, context)


async def panel_command(update, context):
    user = update.effective_user
    chat_id = get_user_selection(user.id) if user else None
    if chat_id and await is_admin(context, chat_id, user.id) and await is_bot_admin(context, chat_id):
        await update.effective_message.reply_text(f"📊 {get_chat_title(chat_id)} — Dashboard", reply_markup=dashboard_keyboard())
    else:
        await show_main_menu(update, context)


async def start_command(update, context):
    chat = update.effective_chat
    if chat and chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        save_chat(chat)
        await update.effective_message.reply_text("🤖 Teach Guru Filter Bot is active. Use /help for commands.")
        return
    await show_main_menu(update, context)


# ============================================================
# CALLBACKS: MENUS, DASHBOARD, FILTER ACTIONS & SETTINGS
# ============================================================

async def menu_callback(update, context):
    query = update.callback_query
    await query.answer()
    if query.data == "menu:home":
        bot = await context.bot.get_me()
        await query.edit_message_text(
            "🤖 Teach Guru Filter Bot\n\nSelect a group or channel to manage.",
            reply_markup=main_keyboard(bot.username, query.from_user.id),
        )
    elif query.data == "menu:groups":
        keyboard = await chat_selection_keyboard("group", query.from_user.id, context)
        await query.edit_message_text("👥 Select a Group:", reply_markup=keyboard)
    elif query.data == "menu:channels":
        keyboard = await chat_selection_keyboard("channel", query.from_user.id, context)
        await query.edit_message_text("📢 Select a Channel:", reply_markup=keyboard)
    elif query.data == "owner:dashboard":
        if query.from_user.id != OWNER_ID:
            await query.edit_message_text("❌ Owner access only.")
            return
        await query.edit_message_text("👑 OWNER DASHBOARD\nManage all registered groups and channels.", reply_markup=owner_dashboard_keyboard())
    elif query.data in ("owner:allgroups", "owner:allchannels"):
        if query.from_user.id != OWNER_ID:
            await query.edit_message_text("❌ Owner access only.")
            return
        kind = "group" if query.data.endswith("allgroups") else "channel"
        keyboard = await chat_selection_keyboard(kind, query.from_user.id, context, owner_all=True)
        heading = "🌐 ALL REGISTERED GROUPS" if kind == "group" else "🌐 ALL REGISTERED CHANNELS"
        await query.edit_message_text(heading + ":", reply_markup=keyboard)
    elif query.data == "owner:broadcast":
        if query.from_user.id != OWNER_ID:
            await query.edit_message_text("❌ Owner access only.")
            return
        context.user_data.pop("broadcast_state", None)
        await query.edit_message_text(
            "📢 BROADCAST CENTER\\n\\nChoose what you want to send to all chats where the bot is registered.",
            reply_markup=broadcast_menu_keyboard(),
        )
    elif query.data == "menu:help":
        await query.edit_message_text(HELP_TEXT, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Main Menu", callback_data="menu:home")]]))


async def choose_chat_callback(update, context):
    query = update.callback_query
    await query.answer()
    try:
        chat_id = int(query.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("❌ Invalid chat selection.")
        return
    user_id = query.from_user.id
    with db() as conn:
        row = conn.execute("SELECT chat_id FROM chats WHERE chat_id=? AND bot_is_admin=1", (chat_id,)).fetchone()
    if not row:
        await query.edit_message_text("❌ Chat not found or bot is not admin there.")
        return
    human_admin = (
        await is_actual_chat_admin(context, chat_id, user_id)
        if user_id == OWNER_ID
        else await is_admin(context, chat_id, user_id)
    )
    if not human_admin:
        await query.edit_message_text("❌ You are not recognized as an administrator of this chat. Anonymous admin actions cannot be verified by Telegram.")
        return
    if not await is_bot_admin(context, chat_id):
        await query.edit_message_text("⚠️ Bot must be an administrator first.")
        return
    set_user_selection(user_id, chat_id)
    await show_dashboard(query, chat_id)


async def feature_callback(update, context):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    chat_id = get_user_selection(user_id)
    if not chat_id:
        await query.edit_message_text("⚠️ Select a group first.", reply_markup=main_keyboard())
        return
    if not await is_admin(context, chat_id, user_id):
        await query.edit_message_text("❌ Admin access required.")
        return
    if not await is_bot_admin(context, chat_id):
        await query.edit_message_text("⚠️ Bot must be administrator.")
        return
    feature = query.data.split(":", 1)[1]
    if feature == "filters":
        await query.edit_message_text("🗂 FILTERS\n\nChoose a filter section:", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔎 Text Filters", callback_data="feature:text")],
            [InlineKeyboardButton("🔘 Button Filters", callback_data="feature:button")],
            [InlineKeyboardButton("🎬 Media Filters", callback_data="feature:media")],
            [InlineKeyboardButton("👁 Filters Preview", callback_data="feature:preview")],
            [InlineKeyboardButton("🔙 Back to Dashboard", callback_data="menu:dashboard")],
        ]))
    elif feature == "preview":
        await query.edit_message_text(
            build_filters_preview(chat_id),
            reply_markup=filters_preview_keyboard(),
        )
    elif feature in ("text", "button", "media"):
        title = {"text": "🔎 TEXT FILTERS", "button": "🔘 BUTTON FILTERS", "media": "🎬 MEDIA FILTERS"}[feature]
        await query.edit_message_text(title + "\n\nChoose an action:", reply_markup=filter_menu_keyboard(feature))
    elif feature == "welcome":
        await query.edit_message_text("👋 WELCOME SETTINGS\nManage the welcome message, media and buttons.", reply_markup=welcome_settings_keyboard(chat_id))
    elif feature == "settings":
        await query.edit_message_text("⚙️ GROUP SETTINGS", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📊 Statistics", callback_data="setting:stats")],
            [InlineKeyboardButton("🔄 Toggle Auto Filter", callback_data="setting:auto")],
            [InlineKeyboardButton("📝 Set Group Rules", callback_data="setting:rules")],
            [InlineKeyboardButton(("🟢 Disable" if get_setting(chat_id, "approval_mode", 0) else "🔴 Enable") + " Join Request Auto Approval", callback_data="setting:approval")],
            [InlineKeyboardButton("🔙 Back to Dashboard", callback_data="menu:dashboard")],
        ]))
    elif feature == "antispam":
        enabled = get_setting(chat_id, "antispam", 0)
        await query.edit_message_text(f"🛡 Anti-Spam is {'ON' if enabled else 'OFF'}", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🟢 Enable", callback_data="antispam:on"), InlineKeyboardButton("🔴 Disable", callback_data="antispam:off")],
            [InlineKeyboardButton("🔙 Dashboard", callback_data="menu:dashboard")],
        ]))
    elif feature == "personal":
        await query.edit_message_text(
            "⚙️ PERSONAL COMMANDS\nManage commands saved only for your Telegram account. "
            "Test them in this private chat.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ Add Personal Command", callback_data="personal:add")],
                [InlineKeyboardButton("📋 List Personal Commands", callback_data="personal:list")],
                [InlineKeyboardButton("🗑 Delete Personal Command", callback_data="personal:delete")],
                [InlineKeyboardButton("🔙 Back to Dashboard", callback_data="menu:dashboard")],
            ]),
        )


async def personal_callback(update, context):
    query = update.callback_query
    await query.answer()
    action = query.data.split(":", 1)[1]
    user_id = query.from_user.id

    if action == "add":
        context.user_data["v7_state"] = {"kind": "personal_add"}
        await query.edit_message_text(
            "➕ Send the command and reply in this format:\n"
            "command | reply message\nExample: hello | Hello there!",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="prompt:cancel")]]),
        )
    elif action == "delete":
        context.user_data["v7_state"] = {"kind": "personal_delete"}
        await query.edit_message_text(
            "🗑 Send the personal command name to delete (with or without /).",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="prompt:cancel")]]),
        )
    elif action == "list":
        with db() as conn:
            rows = conn.execute(
                "SELECT command, reply FROM personal_commands WHERE user_id=? ORDER BY command",
                (user_id,),
            ).fetchall()
        if rows:
            body = "\n\n".join(f"/{row['command']} → {row['reply']}" for row in rows)
        else:
            body = "No personal commands saved yet."
        await query.edit_message_text(
            "📋 YOUR PERSONAL COMMANDS\n\n" + body,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data="feature:personal")]]),
        )


async def dashboard_callback(update, context):
    query = update.callback_query
    await query.answer()
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("⚠️ Select a group and verify admin access first.", reply_markup=main_keyboard())
        return
    await show_dashboard(query, chat_id)


async def filter_action_callback(update, context):
    query = update.callback_query
    await query.answer()
    _, kind, action = query.data.split(":", 2)
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("Admin access required.")
        return
    if action == "list":
        with db() as conn:
            if kind == "text":
                rows = conn.execute("SELECT keyword FROM text_filters WHERE chat_id=? ORDER BY keyword", (chat_id,)).fetchall()
                body = "\n".join(r["keyword"] for r in rows)
            elif kind == "button":
                rows = conn.execute("SELECT keyword FROM button_filters WHERE chat_id=? ORDER BY keyword", (chat_id,)).fetchall()
                body = "\n".join(r["keyword"] for r in rows)
            else:
                rows = conn.execute("SELECT keyword,media_type FROM media_filters WHERE chat_id=? ORDER BY keyword", (chat_id,)).fetchall()
                body = "\n".join(f"{r['keyword']} ({r['media_type']})" for r in rows)
        await query.edit_message_text((body or "No filters found."), reply_markup=filter_menu_keyboard(kind))
        return
    if action == "fix_blank" and kind == "button":
        with db() as conn:
            rows = conn.execute(
                "SELECT id, keyword, reply_text FROM button_filters WHERE chat_id=? AND TRIM(COALESCE(keyword,''))='' ORDER BY id",
                (chat_id,),
            ).fetchall()
        if not rows:
            await query.edit_message_text("✅ No blank button keywords found.", reply_markup=filter_menu_keyboard("button"))
            return
        kb = [[InlineKeyboardButton(f"🛠 Repair blank filter #{row['id']}", callback_data=f"blankfix:choose:{row['id']}")] for row in rows]
        kb.append([InlineKeyboardButton("🔙 Back", callback_data="feature:button")])
        await query.edit_message_text("A blank keyword is saved in this group. Select the filter to repair its keyword. Its reply and buttons will be preserved.", reply_markup=InlineKeyboardMarkup(kb))
        return
    if action == "add_keyword" and kind == "button":
        with db() as conn:
            rows = conn.execute(
                "SELECT id, keyword FROM button_filters WHERE chat_id=? ORDER BY keyword COLLATE NOCASE",
                (chat_id,),
            ).fetchall()
            alias_map = {}
            for row in rows:
                aliases = conn.execute(
                    "SELECT alias FROM button_filter_aliases WHERE chat_id=? AND keyword=? ORDER BY alias COLLATE NOCASE",
                    (chat_id, row["keyword"]),
                ).fetchall()
                alias_map[row["id"]] = [item["alias"] for item in aliases]
        if not rows:
            await query.edit_message_text("No button filters found. Create a button filter first.", reply_markup=filter_menu_keyboard("button"))
            return
        kb = []
        for row in rows:
            # Keep the picker button limited to the main filter keyword.
            # Existing aliases are shown only after the filter is selected.
            display = (row["keyword"] or "").strip() or "(blank keyword)"
            if len(display) > 55:
                display = display[:52] + "..."
            kb.append([InlineKeyboardButton(f"➕ {display}", callback_data=f"alias:choose:{row['id']}")])
        kb.append([InlineKeyboardButton("🔙 Back", callback_data="feature:button")])
        await query.edit_message_text("Choose the existing filter that should receive new keywords:", reply_markup=InlineKeyboardMarkup(kb))
        return
    if action == "add" and kind == "button":
        context.user_data["v7_state"] = {"kind": "button_filter_keyword", "chat_id": chat_id}
        await query.edit_message_text(
            "Step 1/2 — Send the filter keyword.\nExample: hello",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("❌ Cancel", callback_data="bt_cancel"),
                InlineKeyboardButton("🔙 Back", callback_data="feature:button"),
            ]]),
        )
        return
    if action == "manage" and kind == "button":
        with db() as conn:
            rows = conn.execute("SELECT id,keyword,text,button_type FROM button_filter_buttons WHERE chat_id=? ORDER BY keyword,row_number,id", (chat_id,)).fetchall()
        if not rows:
            await query.edit_message_text("No custom button-filter buttons found.", reply_markup=filter_menu_keyboard("button"))
            return
        kb = [[InlineKeyboardButton(f"🗑 {r['keyword']} — {r['text']} [{r['button_type']} ]", callback_data=f"bt_del:filter:{r['id']}")] for r in rows]
        kb.append([InlineKeyboardButton("🔙 Back", callback_data="feature:button")])
        await query.edit_message_text("🛠 Select a button to delete. To change a button, delete it and add it again.", reply_markup=InlineKeyboardMarkup(kb))
        return

    instructions = {
        "text": {"add": "/add keyword | reply", "delete": "/del keyword"},
        "button": {"delete": "/delbutton keyword"},
        "media": {"add": "Reply to a media message with /addmedia keyword", "delete": "/delmedia keyword"},
    }
    if action == "add" and kind == "text":
        await query.edit_message_text("Send this command in the bot chat:\n/add keyword | reply", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"feature:{kind}")]]))
    elif action == "add" and kind == "media":
        await query.edit_message_text("Reply to a photo, video or document in the group with:\n/addmedia keyword", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"feature:{kind}")]]))
    else:
        await query.edit_message_text("Send in the bot chat:\n" + instructions.get(kind, {}).get(action, "Command unavailable."), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"feature:{kind}")]]))


async def blankfix_callback(update, context):
    query = update.callback_query
    await query.answer()
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("Admin access required.")
        return
    parts = query.data.split(":")
    if len(parts) != 3 or parts[1] != "choose" or not parts[2].isdigit():
        await query.edit_message_text("Invalid filter selection.")
        return
    filter_id = int(parts[2])
    with db() as conn:
        row = conn.execute(
            "SELECT id FROM button_filters WHERE id=? AND chat_id=? AND TRIM(COALESCE(keyword,''))=''",
            (filter_id, chat_id),
        ).fetchone()
    if not row:
        await query.edit_message_text("That blank filter no longer exists.", reply_markup=filter_menu_keyboard("button"))
        return
    context.user_data["v7_state"] = {
        "kind": "button_filter_repair_keyword",
        "chat_id": chat_id,
        "filter_id": filter_id,
    }
    await query.edit_message_text(
        "Send the correct keyword for this filter. Example: ID STICK\n"
        "The existing reply and buttons will be kept.",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("❌ Cancel", callback_data="bt_cancel"),
            InlineKeyboardButton("🔙 Back", callback_data="feature:button"),
        ]]),
    )


async def alias_callback(update, context):
    query = update.callback_query
    await query.answer()
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("Admin access required.")
        return
    parts = query.data.split(":")
    if len(parts) != 3 or parts[1] != "choose" or not parts[2].isdigit():
        await query.edit_message_text("Invalid filter selection.")
        return
    filter_id = int(parts[2])
    with db() as conn:
        row = conn.execute(
            "SELECT keyword FROM button_filters WHERE id=? AND chat_id=?",
            (filter_id, chat_id),
        ).fetchone()
    if not row:
        await query.edit_message_text("That filter no longer exists.", reply_markup=filter_menu_keyboard("button"))
        return
    with db() as conn:
        aliases = conn.execute(
            "SELECT alias FROM button_filter_aliases WHERE chat_id=? AND keyword=? ORDER BY alias COLLATE NOCASE",
            (chat_id, row["keyword"]),
        ).fetchall()
    all_keywords = [row["keyword"]] + [item["alias"] for item in aliases]
    context.user_data["v7_state"] = {
        "kind": "button_filter_aliases",
        "chat_id": chat_id,
        "keyword": row["keyword"],
    }
    await query.edit_message_text(
        f"Send the additional keywords for '{row['keyword']}', separated by commas.\n"
        "Example: mice, system, mike\n\n"
        "The existing reply and buttons will be reused. Nothing will be deleted.\n\n"
        "➕ " + ", ".join(all_keywords),
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("❌ Cancel", callback_data="bt_cancel"),
            InlineKeyboardButton("🔙 Back", callback_data="feature:button"),
        ]]),
    )


async def setting_callback(update, context):
    query = update.callback_query
    await query.answer()
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("Admin access required.")
        return
    if query.data == "setting:stats":
        await query.edit_message_text(await group_stats_text(chat_id), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Dashboard", callback_data="menu:dashboard")]]))
    elif query.data == "setting:auto":
        value = 0 if get_setting(chat_id, "auto_filter", 1) else 1
        set_setting(chat_id, "auto_filter", value)
        await query.edit_message_text(f"✅ Auto Filter is now {'ON' if value else 'OFF'}.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Dashboard", callback_data="menu:dashboard")]]))
    elif query.data == "setting:approval":
        value = 0 if get_setting(chat_id, "approval_mode", 0) else 1
        set_setting(chat_id, "approval_mode", value)
        state = "ON" if value else "OFF"
        await query.edit_message_text(
            f"✅ Join Request Auto Approval is now {state}.\\n\\nWhen ON, new join requests in this group/channel will be approved automatically.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Group Settings", callback_data="feature:settings")]])
        )
    elif query.data == "setting:rules":
        context.user_data["v7_state"] = {"kind": "group_rules", "chat_id": chat_id}
        await query.edit_message_text("Send the group rules now, or /cancel to stop.")


async def antispam_callback(update, context):
    query = update.callback_query
    await query.answer()
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("Admin access required.")
        return
    action = query.data.split(":", 1)[1]
    set_setting(chat_id, "antispam", int(action == "on"))
    await query.edit_message_text(f"✅ Anti-Spam {action.upper()}.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Dashboard", callback_data="menu:dashboard")]]))


# ============================================================
# WELCOME SETTINGS CALLBACKS
# ============================================================

async def send_welcome_preview(query, context, chat_id):
    fake_chat = await context.bot.get_chat(chat_id)
    with db() as conn:
        text_row = conn.execute("SELECT message FROM welcome_messages WHERE chat_id=?", (chat_id,)).fetchone()
        media_row = conn.execute("SELECT * FROM welcome_media WHERE chat_id=?", (chat_id,)).fetchone()
    template = text_row["message"] if text_row else "Welcome {MENTION} to {GROUPNAME}!"
    rendered = render_template(template, query.from_user, fake_chat)
    markup = buttons_markup(load_buttons("welcome_buttons", chat_id), "wb")
    # Preview the media and text in the same sequence as the saved welcome order.
    with db() as conn:
        setting = conn.execute("SELECT media_below FROM settings WHERE chat_id=?", (chat_id,)).fetchone()
    media_after = bool(setting["media_below"]) if setting else False

    async def send_media_preview():
        if not media_row:
            return
        kind, fid = media_row["media_type"], media_row["file_id"]
        cap = render_template(media_row["caption"] or "", query.from_user, fake_chat)
        if kind == "photo":
            await query.message.reply_photo(fid, caption=cap or None, reply_markup=markup)
        elif kind == "video":
            await query.message.reply_video(fid, caption=cap or None, reply_markup=markup)
        elif kind == "document":
            await query.message.reply_document(fid, caption=cap or None, reply_markup=markup)
        elif kind == "animation":
            await query.message.reply_animation(fid, caption=cap or None, reply_markup=markup)
        elif kind == "sticker":
            await query.message.reply_sticker(fid, reply_markup=markup)

    if media_row and not media_after:
        await send_media_preview()
    if rendered:
        await query.message.reply_text(rendered, parse_mode="HTML", reply_markup=markup if not media_row else None)
    if media_row and media_after:
        await send_media_preview()


async def welcome_callback(update, context):
    query = update.callback_query
    await query.answer()
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("Admin access required.")
        return
    action = query.data.split(":", 1)[1]
    if action == "toggle":
        value = 0 if get_setting(chat_id, "welcome", 1) else 1
        set_setting(chat_id, "welcome", value)
        await query.edit_message_text(f"Welcome is now {'ON' if value else 'OFF'}.", reply_markup=welcome_settings_keyboard(chat_id))
    elif action == "set":
        await query.edit_message_text("✏️ Welcome Editor\nChoose Text, Media or Buttons.", reply_markup=welcome_editor_keyboard(chat_id))
    elif action == "preview":
        await send_welcome_preview(query, context, chat_id)
        await query.edit_message_text("👁 Full welcome preview sent above.", reply_markup=welcome_settings_keyboard(chat_id))
    elif action == "deletebuttons":
        with db() as conn:
            conn.execute("DELETE FROM welcome_buttons WHERE chat_id=?", (chat_id,))
        await query.edit_message_text("🗑 Welcome buttons deleted.", reply_markup=welcome_settings_keyboard(chat_id))
    elif action == "reset":
        with db() as conn:
            conn.execute("DELETE FROM welcome_messages WHERE chat_id=?", (chat_id,))
            conn.execute("DELETE FROM welcome_media WHERE chat_id=?", (chat_id,))
            conn.execute("DELETE FROM welcome_buttons WHERE chat_id=?", (chat_id,))
        set_setting(chat_id, "welcome", 1)
        await query.edit_message_text("🔄 Welcome settings reset. Welcome is ON.", reply_markup=welcome_settings_keyboard(chat_id))


async def welcome_editor_callback(update, context):
    query = update.callback_query
    await query.answer()
    chat_id = get_user_selection(query.from_user.id)
    if not chat_id or not await is_admin(context, chat_id, query.from_user.id):
        await query.edit_message_text("Admin access required.")
        return
    action = query.data.split(":", 1)[1]
    if action == "text":
        context.user_data["v7_state"] = {"kind": "welcome_text", "chat_id": chat_id}
        await query.edit_message_text(
            "✏️ Send the welcome message now!\n\n"
            "You can use HTML and:\n"
            "• {ID} = user ID\n• {NAME} = user name\n• {SURNAME} = user surname\n"
            "• {NAMESURNAME} = full name\n• {LANG} = language\n• {DATE} = date\n"
            "• {TIME} = time\n• {WEEKDAY} = weekday\n• {MENTION} = profile link\n"
            "• {USERNAME} = username\n• {GROUPNAME} = group name\n• {RULES} = group rules",
            reply_markup=prompt_keyboard(),
        )
    elif action == "see_text":
        with db() as conn:
            row = conn.execute("SELECT message FROM welcome_messages WHERE chat_id=?", (chat_id,)).fetchone()
        await query.edit_message_text("📝 Saved text:\n\n" + (row["message"] if row else "No welcome text saved."), reply_markup=welcome_editor_keyboard(chat_id))
    elif action == "media":
        context.user_data["v7_state"] = {"kind": "welcome_media", "chat_id": chat_id}
        await query.edit_message_text("👉🏻 Send now the media (photo, video, document, animation or sticker) you want to set.\nYou can also enter a caption.", reply_markup=prompt_keyboard())
    elif action == "see_buttons":
        rows = load_buttons("welcome_buttons", chat_id)
        if rows:
            await query.message.reply_text("🔘 Saved welcome buttons:", reply_markup=buttons_markup(rows, "wb"))
        else:
            await query.message.reply_text("No welcome buttons saved.")
        await query.edit_message_text("Button preview sent above.", reply_markup=welcome_editor_keyboard(chat_id))
    elif action == "see_media":
        with db() as conn:
            row = conn.execute("SELECT * FROM welcome_media WHERE chat_id=?", (chat_id,)).fetchone()
        if not row:
            await query.edit_message_text("No welcome media saved.", reply_markup=welcome_editor_keyboard(chat_id))
        else:
            await send_saved_media(query.message, row)
            await query.edit_message_text("👁 Media preview sent above.", reply_markup=welcome_editor_keyboard(chat_id))
    elif action == "buttons":
        await query.edit_message_text(
            "🔘 Welcome Buttons\n\nChoose how to manage buttons:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⚡ Create buttons easily", callback_data="bt_start:welcome")],
                [InlineKeyboardButton("📝 Custom Start / Dropdown Commands", callback_data="bt_custom:welcome")],
                [InlineKeyboardButton("🛠 Manage / Delete Buttons", callback_data="bt_manage:welcome")],
                [InlineKeyboardButton("🚫 Remove Keyboard", callback_data="bt_remove_keyboard")],
                [InlineKeyboardButton("👁 See Buttons", callback_data="wel_edit:see_buttons")],
                [InlineKeyboardButton("❌ Cancel", callback_data="wel_edit:back")],
            ]),
        )
    elif action == "preview":
        await send_welcome_preview(query, context, chat_id)
        await query.edit_message_text("👁 Full preview sent above.", reply_markup=welcome_editor_keyboard(chat_id))
    elif action == "media_order":
        with db() as conn:
            add_column(conn, "settings", "media_below", "INTEGER DEFAULT 0")
            row = conn.execute("SELECT media_below FROM settings WHERE chat_id=?", (chat_id,)).fetchone()
            value = 0 if row and row["media_below"] else 1
            conn.execute("UPDATE settings SET media_below=? WHERE chat_id=?", (value, chat_id))
        await query.edit_message_text("Media order updated.", reply_markup=welcome_editor_keyboard(chat_id))
    elif action == "topic":
        await query.edit_message_text("📚 Select a topic:", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("👋 Group Welcome", callback_data="wel_topic:group")],
            [InlineKeyboardButton("📢 Rules & Information", callback_data="wel_topic:rules")],
            [InlineKeyboardButton("🔙 Back", callback_data="wel_edit:back")],
        ]))
    elif action == "back":
        await query.edit_message_text("✏️ Welcome Editor", reply_markup=welcome_editor_keyboard(chat_id))


async def send_saved_media(message, row):
    kind, fid, caption = row["media_type"], row["file_id"], row["caption"] or None
    if kind == "photo":
        await message.reply_photo(fid, caption=caption)
    elif kind == "video":
        await message.reply_video(fid, caption=caption)
    elif kind == "document":
        await message.reply_document(fid, caption=caption)
    elif kind == "animation":
        await message.reply_animation(fid, caption=caption)
    elif kind == "sticker":
        await message.reply_sticker(fid)


# ============================================================
# BUTTON BUILDER CALLBACKS & BUTTON ACTIONS
# ============================================================

async def button_builder_callback(update, context):
    query = update.callback_query
    await query.answer()
    data = query.data
    if data not in ("bt_remove", "bt_cancel", "bt_back"):
        wizard = context.user_data.get("v7_button")
        chat_id = wizard.get("chat_id") if wizard else get_user_selection(query.from_user.id)
        if (
            not chat_id
            or not await is_admin(context, chat_id, query.from_user.id)
            or not await is_bot_admin(context, chat_id)
        ):
            context.user_data.pop("v7_button", None)
            context.user_data.pop("v7_state", None)
            await query.edit_message_text("❌ Admin access to the selected group/channel is required.")
            return
    if data == "bt_remove":
        context.user_data.pop("v7_button", None)
        context.user_data.pop("v7_state", None)
        await query.edit_message_text("🚫 Current input cancelled or removed.")
        return
    if data == "bt_cancel":
        context.user_data.pop("v7_button", None)
        context.user_data.pop("v7_state", None)
        await query.edit_message_text("❌ Button creation cancelled.", reply_markup=filter_menu_keyboard("button"))
        return
    if data == "bt_back":
        state = context.user_data.get("v7_state") or {}
        if state.get("kind") == "button_filter_reply":
            state["kind"] = "button_filter_keyword"
            state.pop("keyword", None)
            state.pop("aliases", None)
            await query.edit_message_text(
                "Step 1/2 — Send the filter keyword.\nExample: hello",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("❌ Cancel", callback_data="bt_cancel"),
                    InlineKeyboardButton("🔙 Back", callback_data="feature:button"),
                ]]),
            )
        else:
            await query.edit_message_text("🔙 Back to Button Filters.", reply_markup=filter_menu_keyboard("button"))
        return
    if data.startswith("bt_start:"):
        target = data.split(":", 1)[1]
        chat_id = get_user_selection(query.from_user.id)
        start_button_wizard(context, target, chat_id)
        await query.edit_message_text("Choose the button type:", reply_markup=button_type_keyboard(target))
        return
    if data.startswith("bt_type:"):
        _, target, kind = data.split(":", 2)
        wizard = context.user_data.get("v7_button")
        if not wizard:
            start_button_wizard(context, target, get_user_selection(query.from_user.id))
            wizard = context.user_data["v7_button"]
        wizard["values"]["type"] = kind
        wizard["stage"] = "name"
        await query.edit_message_text("Send the button name:")
        return
    if data.startswith("bt_color:"):
        color = data.split(":", 1)[1]
        await finish_button_wizard(update, context, color)
        return
    if data.startswith("bt_manage:"):
        target = data.split(":", 1)[1]
        chat_id = get_user_selection(query.from_user.id)
        if target == "welcome":
            rows = load_buttons("welcome_buttons", chat_id)
            kb = [[InlineKeyboardButton(f"🗑 {r['text']} [{r['button_type']} ]", callback_data=f"bt_del:welcome:{r['id']}")] for r in rows]
            kb.append([InlineKeyboardButton("🔙 Back", callback_data="wel_edit:buttons")])
            await query.edit_message_text("🛠 Select a welcome button to delete. To change it, delete and recreate it.", reply_markup=InlineKeyboardMarkup(kb))
        return
    if data.startswith("bt_del:"):
        _, target, raw_id = data.split(":", 2)
        try:
            button_id = int(raw_id)
        except ValueError:
            await query.edit_message_text("Invalid button ID.")
            return
        table = "welcome_buttons" if target == "welcome" else "button_filter_buttons"
        chat_id = get_user_selection(query.from_user.id)
        with db() as conn:
            button_row = conn.execute(
                f"SELECT keyword FROM {table} WHERE id=? AND chat_id=?",
                (button_id, chat_id),
            ).fetchone()
            cur = conn.execute(f"DELETE FROM {table} WHERE id=? AND chat_id=?", (button_id, chat_id))
            if target == "filter" and button_row:
                remaining = conn.execute(
                    "SELECT COUNT(*) AS n FROM button_filter_buttons WHERE chat_id=? AND keyword=?",
                    (chat_id, button_row["keyword"]),
                ).fetchone()["n"]
                if remaining == 0:
                    conn.execute(
                        "DELETE FROM button_filters WHERE chat_id=? AND keyword=?",
                        (chat_id, button_row["keyword"]),
                    )
        await query.edit_message_text("✅ Button deleted." if cur.rowcount else "Button not found.")
        return
    if data == "bt_remove_keyboard":
        chat_id = get_user_selection(query.from_user.id)
        with db() as conn:
            conn.execute("DELETE FROM welcome_buttons WHERE chat_id=?", (chat_id,))
        await query.edit_message_text("🚫 Welcome keyboard removed.")
        return
    if data.startswith("bt_custom:"):
        chat_id = get_user_selection(query.from_user.id)
        context.user_data["v7_state"] = {"kind": "welcome_custom_buttons", "chat_id": chat_id}
        await query.edit_message_text("Send button lines. Same row: `Button 1 - URL && Button 2 - URL`; new line = new row. Popup: `Button title - popup: Popup text`.", parse_mode="Markdown", reply_markup=prompt_keyboard())


async def button_action_callback(update, context):
    query = update.callback_query
    parts = query.data.split(":")
    if len(parts) < 3:
        await query.answer()
        return
    prefix, kind, row_id = parts[0], parts[1], parts[2]
    try:
        row_id = int(row_id)
    except ValueError:
        await query.answer()
        return
    table = "welcome_buttons" if prefix == "wb" else "button_filter_buttons"
    with db() as conn:
        row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()
    if not row:
        await query.answer("Button no longer exists.", show_alert=True)
        return
    data = row["button_data"] or ""
    if kind == "popup":
        await query.answer(data[:180], show_alert=False)
    elif kind == "alert":
        await query.answer(data[:180], show_alert=True)
    elif kind == "copy":
        await query.answer("Copy this text: " + data[:150], show_alert=True)
    elif kind == "regulation":
        chat_id = row["chat_id"]
        text_value = get_group_rules(chat_id) if data.strip().upper() == "USE GROUP RULES" else data
        await query.answer()
        await query.message.reply_text(text_value or "No group rules have been set.")
    elif kind == "personal":
        command = data.strip().lstrip("/").split()[0].lower() if data.strip() else ""
        with db() as conn:
            personal = conn.execute(
                "SELECT reply FROM personal_commands WHERE user_id=? AND command=?",
                (query.from_user.id, command),
            ).fetchone()
        if personal:
            await query.answer()
            await query.message.reply_text(personal["reply"])
        else:
            await query.answer("No matching personal command is saved for you.", show_alert=True)
    elif kind == "delete":
        await query.answer()
        try:
            await query.message.delete()
        except TelegramError:
            pass
    else:
        await query.answer()


async def topic_callback(update, context):
    query = update.callback_query
    await query.answer()
    if query.data == "wel_topic:rules":
        await query.edit_message_text("Use the {RULES} placeholder in your welcome text. Set group rules with /setrules your rules.", reply_markup=welcome_editor_keyboard(get_user_selection(query.from_user.id)))
    else:
        await query.edit_message_text("Group welcome topic selected.", reply_markup=welcome_editor_keyboard(get_user_selection(query.from_user.id)))


async def prompt_callback(update, context):
    query = update.callback_query
    await query.answer()
    action = query.data
    state = context.user_data.get("v7_state")
    if action == "prompt:cancel" or action == "bt_remove":
        context.user_data.pop("v7_state", None)
        await query.edit_message_text("❌ Cancelled.")
    elif action == "prompt:remove":
        if state and state.get("kind") == "welcome_text":
            with db() as conn:
                conn.execute("DELETE FROM welcome_messages WHERE chat_id=?", (state["chat_id"],))
        elif state and state.get("kind") == "welcome_media":
            with db() as conn:
                conn.execute("DELETE FROM welcome_media WHERE chat_id=?", (state["chat_id"],))
        context.user_data.pop("v7_state", None)
        await query.edit_message_text("🚫 Saved welcome content removed.")


# ============================================================
# PRIVATE CONVERSATION INPUT HANDLER
# ============================================================

async def conversation_input(update, context):
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat or chat.type != ChatType.PRIVATE:
        return
    if context.user_data.get("clone_wait_token"):
        token = (message.text or "").strip()
        if not token:
            await message.reply_text("Send a valid BotFather token, or press Cancel.")
            return
        try:
            await message.delete()
        except TelegramError:
            pass
        if not re.fullmatch(r"[0-9]{5,15}:[A-Za-z0-9_-]{20,}", token):
            await message.reply_text("❌ Token format is invalid. Send the BotFather token again, or use Cancel.")
            return
        candidate = Bot(token=token)
        try:
            await candidate.initialize()
            bot_info = await candidate.get_me()
        except TelegramError:
            context.user_data.pop("clone_wait_token", None)
            await message.reply_text("❌ Telegram rejected this token. Generate a new token with @BotFather and try again.")
            return
        finally:
            try:
                await candidate.shutdown()
            except Exception:
                pass

        if bot_info.id == context.bot.id:
            context.user_data.pop("clone_wait_token", None)
            await message.reply_text("❌ This is the main Teach Guru Filter Bot token. Use a different bot token.")
            return

        with db() as conn:
            duplicate = conn.execute("SELECT bot_id FROM clone_bots WHERE bot_id=?", (bot_info.id,)).fetchone()
            user_count = conn.execute("SELECT COUNT(*) AS n FROM clone_bots WHERE owner_id=?", (user.id,)).fetchone()["n"]
            total_count = conn.execute("SELECT COUNT(*) AS n FROM clone_bots").fetchone()["n"]
        if duplicate:
            context.user_data.pop("clone_wait_token", None)
            await message.reply_text("⚠️ This bot is already connected to the clone manager.")
            return
        if user_count >= CLONE_MAX_PER_USER or total_count >= CLONE_MAX_TOTAL:
            context.user_data.pop("clone_wait_token", None)
            await message.reply_text(
                f"❌ Clone limit reached. Maximum: {CLONE_MAX_PER_USER} per user and {CLONE_MAX_TOTAL} bots overall."
            )
            return

        clone_db_path = os.path.join(
            os.path.dirname(os.path.abspath(DB_NAME)),
            f"teach_guru_clone_{bot_info.id}.db",
        )
        try:
            encrypted = encrypt_clone_token(token)
            with db() as conn:
                conn.execute(
                    "INSERT INTO clone_bots(bot_id,owner_id,username,token_encrypted,db_path,active) VALUES(?,?,?,?,?,1)",
                    (bot_info.id, user.id, bot_info.username or "", encrypted, clone_db_path),
                )
            start_clone_worker(bot_info.id, token, clone_db_path)
        except Exception as exc:
            with db() as conn:
                conn.execute("DELETE FROM clone_bots WHERE bot_id=?", (bot_info.id,))
            logger.error("Clone creation failed for %s: %s", bot_info.id, type(exc).__name__)
            context.user_data.pop("clone_wait_token", None)
            await message.reply_text("❌ Clone could not be started. Check hosting resources and logs.")
            return

        context.user_data.pop("clone_wait_token", None)
        await message.reply_text(
            f"✅ Your bot @{bot_info.username} has been added.\n"
            "It is starting with the full Teach Guru Filter Bot features and a separate database.\n\n"
            "Use /start in your new bot, then add it to your group as an administrator.",
            reply_markup=clone_list_keyboard(user.id),
        )
        return

    broadcast_state = context.user_data.get("broadcast_state")
    if broadcast_state:
        if broadcast_state.get("kind") == "content":
            if not (message.text or message.photo or message.video or message.document or message.animation or message.audio or message.voice):
                await message.reply_text("Send text or supported media (photo/video/document/animation/audio/voice).")
                return
            broadcast_state["source_chat_id"] = message.chat_id
            broadcast_state["source_message_id"] = message.message_id
            broadcast_state["kind"] = "ready"
            await message.reply_text(
                "✅ Broadcast content received.\n\nYou can add inline buttons or send it now.",
                reply_markup=broadcast_after_content_keyboard(),
            )
            return
        if broadcast_state.get("kind") == "buttons":
            raw = message.text or ""
            rows = []
            for line in raw.splitlines():
                if not line.strip():
                    continue
                parts = [part.strip() for part in line.split("|", 1)]
                if len(parts) != 2 or not parts[0] or not re.match(r"^https?://", parts[1], re.I):
                    await message.reply_text("Invalid line. Use: Button Text | https://example.com")
                    return
                rows.append([InlineKeyboardButton(parts[0][:64], url=parts[1])])
            if not rows or len(rows) > 20:
                await message.reply_text("Send between 1 and 20 valid buttons, one per line.")
                return
            broadcast_state["buttons"] = rows
            broadcast_state["kind"] = "ready"
            await message.reply_text(
                "✅ Broadcast buttons saved. Press Send Broadcast when ready.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🚀 Send Broadcast", callback_data="broadcast:send")],
                    [InlineKeyboardButton("❌ Cancel", callback_data="broadcast:cancel")],
                ]),
            )
            return

    state = context.user_data.get("v7_state")
    if state:
        kind = state.get("kind")
        chat_id = state.get("chat_id")
        if chat_id is not None:
            if not await is_admin(context, chat_id, user.id):
                context.user_data.pop("v7_state", None)
                await message.reply_text("❌ Your admin permission for the selected group/channel is no longer valid.")
                return
            if not await is_bot_admin(context, chat_id):
                context.user_data.pop("v7_state", None)
                await message.reply_text("⚠️ The bot is no longer an administrator in the selected group/channel.")
                return

        if kind == "personal_add":
            if not message.text or "|" not in message.text:
                await message.reply_text("Use: command | reply message")
                return
            command, reply = [part.strip() for part in message.text.split("|", 1)]
            command = command.lstrip("/").split()[0].lower() if command else ""
            reserved = {
                "start", "help", "guide", "panel", "cancel", "add", "del", "filters",
                "addbutton", "delbutton", "listbuttons", "addmedia", "delmedia", "listmedia",
                "auto", "stats", "welcome", "setwelcome", "showwelcome", "addwelcomebutton",
                "delwelcomebuttons", "antispam", "setrules", "setpersonal", "delpersonal",
                "listpersonal", "clone", "broadcast", "setstart", "addstartbutton",
                "delstartbutton", "startbuttons", "movestartbutton",
            }
            if not re.fullmatch(r"[a-z0-9_]{2,32}", command) or not reply or command in reserved:
                await message.reply_text("Invalid command, empty reply, or command name is already used by the bot.")
                return
            with db() as conn:
                conn.execute(
                    "INSERT INTO personal_commands(user_id,command,reply) VALUES(?,?,?) "
                    "ON CONFLICT(user_id,command) DO UPDATE SET reply=excluded.reply",
                    (user.id, command, reply),
                )
            context.user_data.pop("v7_state", None)
            await message.reply_text(
                f"✅ Personal command /{command} saved. Test it by sending /{command} here."
            )
            return

        if kind == "personal_delete":
            command = message.text.strip().lstrip("/").split()[0].lower() if message.text else ""
            if not re.fullmatch(r"[a-z0-9_]{2,32}", command):
                await message.reply_text("Send a valid command name.")
                return
            with db() as conn:
                cur = conn.execute(
                    "DELETE FROM personal_commands WHERE user_id=? AND command=?",
                    (user.id, command),
                )
            context.user_data.pop("v7_state", None)
            await message.reply_text("✅ Personal command deleted." if cur.rowcount else "Command not found.")
            return

        if kind == "welcome_text":
            if not message.text:
                await message.reply_text("Please send the welcome text.")
                return
            with db() as conn:
                conn.execute("INSERT INTO welcome_messages(chat_id,message) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET message=excluded.message", (chat_id, message.text))
            context.user_data.pop("v7_state", None)
            await message.reply_text("✅ Welcome text saved.", reply_markup=welcome_editor_keyboard(chat_id))
            return
        if kind == "welcome_media":
            media_type, file_id = None, None
            if message.photo:
                media_type, file_id = "photo", message.photo[-1].file_id
            elif message.video:
                media_type, file_id = "video", message.video.file_id
            elif message.document:
                media_type, file_id = "document", message.document.file_id
            elif message.animation:
                media_type, file_id = "animation", message.animation.file_id
            elif message.sticker:
                media_type, file_id = "sticker", message.sticker.file_id
            if not file_id:
                await message.reply_text("Send a photo, video, document, animation or sticker.")
                return
            with db() as conn:
                conn.execute("INSERT INTO welcome_media(chat_id,media_type,file_id,caption) VALUES(?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET media_type=excluded.media_type,file_id=excluded.file_id,caption=excluded.caption", (chat_id, media_type, file_id, message.caption or ""))
            context.user_data.pop("v7_state", None)
            await message.reply_text("✅ Welcome media saved.", reply_markup=welcome_editor_keyboard(chat_id))
            return
        if kind == "welcome_custom_buttons":
            if not message.text:
                await message.reply_text("Please send button configuration as text.")
                return
            await save_custom_button_lines(chat_id, message.text)
            context.user_data.pop("v7_state", None)
            await message.reply_text("✅ Welcome buttons saved.", reply_markup=welcome_editor_keyboard(chat_id))
            return
        if kind == "button_filter_repair_keyword":
            canonical = " ".join((message.text or "").strip().lower().lstrip("/").split())
            if not canonical or len(canonical) > 64 or not re.fullmatch(r"[a-z0-9_]+(?: [a-z0-9_]+)*", canonical):
                await message.reply_text("Invalid keyword. Use letters, numbers, underscores and spaces. Example: ID STICK")
                return
            filter_id = state.get("filter_id")
            with db() as conn:
                duplicate = conn.execute(
                    "SELECT id FROM button_filters WHERE chat_id=? AND LOWER(TRIM(keyword))=? AND id<>?",
                    (chat_id, canonical, filter_id),
                ).fetchone()
                if duplicate:
                    await message.reply_text("That keyword is already used by another button filter. Choose a different keyword.")
                    return
                conn.execute(
                    "UPDATE button_filters SET keyword=? WHERE id=? AND chat_id=?",
                    (canonical, filter_id, chat_id),
                )
                conn.execute(
                    "UPDATE button_filter_buttons SET keyword=? WHERE chat_id=? AND TRIM(COALESCE(keyword,''))=''",
                    (canonical, chat_id),
                )
            context.user_data.pop("v7_state", None)
            await message.reply_text(
                f"✅ Blank filter repaired. Keyword: {canonical}\nExisting reply and buttons were preserved. Test it in the group.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👁 View Filters Preview", callback_data="feature:preview")],
                                                   [InlineKeyboardButton("🔙 Button Filters", callback_data="feature:button")]]),
            )
            return

        if kind == "button_filter_aliases":
            raw = message.text or ""
            aliases = [" ".join(part.strip().lower().lstrip("/").split()) for part in raw.split(",") if part.strip()]
            aliases = list(dict.fromkeys(aliases))
            valid = re.compile(r"[a-z0-9_]+(?: [a-z0-9_]+)*")
            if not aliases or any(len(alias) > 64 or not valid.fullmatch(alias) for alias in aliases):
                await message.reply_text("Send valid keywords separated by commas. Use letters, numbers, underscores and spaces only. Example: mice, system, id stick")
                return
            canonical = " ".join(state.get("keyword", "").lower().split())
            added, skipped = [], []
            with db() as conn:
                for alias in aliases:
                    if alias == canonical:
                        skipped.append(alias)
                        continue
                    existing = conn.execute(
                        "SELECT keyword FROM button_filter_aliases WHERE chat_id=? AND alias=?",
                        (chat_id, alias),
                    ).fetchone()
                    canonical_exists = conn.execute(
                        "SELECT keyword FROM button_filters WHERE chat_id=? AND keyword=?",
                        (chat_id, alias),
                    ).fetchone()
                    if existing or canonical_exists:
                        skipped.append(alias)
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO button_filter_aliases(chat_id,alias,keyword) VALUES(?,?,?)",
                        (chat_id, alias, canonical),
                    )
                    added.append(alias)
            context.user_data.pop("v7_state", None)
            result = "✅ Added keywords: " + (", ".join(added) if added else "none")
            if skipped:
                result += "\n⚠️ Already used or duplicate: " + ", ".join(skipped)
            result += f"\n\nAll keywords now use the same reply and buttons as '{canonical}'."
            await message.reply_text(result, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Button Filters", callback_data="feature:button")]]))
            return

        if kind == "button_filter_keyword":
            keyword = message.text.strip() if message.text else ""
            if not keyword:
                await message.reply_text("Keyword cannot be empty. Send the keyword first.")
                return
            state["kind"] = "button_filter_reply"
            aliases = [" ".join(part.strip().lower().lstrip("/").split()) for part in keyword.split(",") if part.strip()]
            aliases = list(dict.fromkeys(aliases))
            valid = re.compile(r"[a-z0-9_]+(?: [a-z0-9_]+)*")
            if not aliases or any(len(alias) > 64 or not valid.fullmatch(alias) for alias in aliases):
                await message.reply_text("Use valid keywords separated by commas, e.g. mic, mike or id stick. Letters, numbers, underscores and spaces only.")
                state["kind"] = "button_filter_keyword"
                return
            state["keyword"] = aliases[0]
            state["aliases"] = aliases
            await message.reply_text(
                "Step 2/2 — Now send the reply message for all keywords: " + ", ".join(aliases),
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("❌ Cancel", callback_data="bt_cancel"),
                    InlineKeyboardButton("🔙 Back", callback_data="bt_back"),
                ]]),
            )
            return
        if kind == "button_filter_reply":
            reply_text = message.text.strip() if message.text else ""
            if not reply_text:
                await message.reply_text("Reply message cannot be empty. Send the reply message.")
                return
            keyword = state.get("keyword", "").strip().lower()
            aliases = state.get("aliases", [keyword])
            context.user_data.pop("v7_state", None)
            start_button_wizard(context, "filter", chat_id, keyword, reply_text)
            context.user_data["v7_button"]["aliases"] = aliases
            await message.reply_text(
                "✅ Keyword and reply message received.\n\nChoose the button type:",
                reply_markup=button_type_keyboard("filter"),
            )
            return
        if kind == "group_rules":
            if not message.text:
                await message.reply_text("Send group rules as text.")
                return
            with db() as conn:
                conn.execute("INSERT INTO chat_rules(chat_id,rules) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET rules=excluded.rules", (chat_id, message.text))
            context.user_data.pop("v7_state", None)
            await message.reply_text("✅ Group rules saved.")
            return

    # Button builder wizard stages.
    wizard = context.user_data.get("v7_button")
    if wizard:
        wizard_chat_id = wizard.get("chat_id")
        if (
            not wizard_chat_id
            or not await is_admin(context, wizard_chat_id, user.id)
            or not await is_bot_admin(context, wizard_chat_id)
        ):
            context.user_data.pop("v7_button", None)
            await message.reply_text("❌ Button setup stopped: admin access to the selected group/channel is required.")
            return
        stage = wizard.get("stage")
        values = wizard["values"]
        if stage == "name":
            if not message.text or not message.text.strip():
                await message.reply_text("Button name cannot be empty.")
                return
            values["name"] = message.text.strip()
            wizard["stage"] = "data"
            kind = values.get("type")
            if kind == "delete":
                wizard["stage"] = "color"
                await ask_button_field(message, wizard)
            else:
                await ask_button_field(message, wizard)
            return
        if stage == "data":
            if not message.text:
                await message.reply_text("Please send the required button text or URL.")
                return
            data = message.text.strip()
            kind = values.get("type")
            if kind == "link" and not re.match(r"^https?://", data, re.I):
                await message.reply_text("URL must start with http:// or https://")
                return
            if kind == "copy" and not 1 <= len(data) <= 256:
                await message.reply_text("Copy text must contain 1–256 characters.")
                return
            values["data"] = data
            wizard["stage"] = "color"
            await ask_button_field(message, wizard)
            return
    # Dynamic personal commands if a matching command is set.
    if message.text and message.text.startswith("/"):
        command = message.text.split()[0].lstrip("/").split("@")[0].lower()
        with db() as conn:
            row = conn.execute("SELECT reply FROM personal_commands WHERE user_id=? AND command=?", (user.id, command)).fetchone()
        if row:
            await message.reply_text(row["reply"])


# ============================================================
# CANCEL COMMAND & REGISTRATION
# ============================================================

async def cancel_command(update, context):
    context.user_data.pop("v7_state", None)
    context.user_data.pop("v7_button", None)
    await update.effective_message.reply_text("❌ Current operation cancelled.")


def register_handlers(application):
    # Basic commands
    for command, callback in (
        ("start", start_command), ("help", help_command), ("guide", guide_command),
        ("panel", panel_command), ("cancel", cancel_command), ("admin", admin_command),
    ):
        application.add_handler(CommandHandler(command, callback))

    # Filters
    for command, callback in (
        ("add", add_text_filter), ("del", delete_text_filter), ("filters", list_text_filters),
        ("addbutton", add_button_filter), ("delbutton", delete_button_filter), ("listbuttons", list_button_filters),
        ("addmedia", add_media_filter), ("delmedia", delete_media_filter), ("listmedia", list_media_filters),
    ):
        application.add_handler(CommandHandler(command, callback))

    # Settings and welcome legacy commands
    for command, callback in (
        ("auto", auto_command), ("stats", stats_command), ("welcome", welcome_command),
        ("setwelcome", set_welcome_command), ("showwelcome", show_welcome_message),
        ("addwelcomebutton", add_welcome_button), ("delwelcomebuttons", delete_welcome_buttons),
        ("antispam", antispam_command), ("setrules", set_rules_command),
    ):
        application.add_handler(CommandHandler(command, callback))

    # Personal commands and owner commands
    for command, callback in (
        ("setpersonal", setpersonal_command), ("delpersonal", delpersonal_command), ("listpersonal", listpersonal_command),
        ("clone", clone_command), ("broadcast", broadcast_command), ("setstart", set_start_command),
        ("addstartbutton", add_start_button), ("delstartbutton", delete_start_button), ("startbuttons", list_start_buttons),
        ("movestartbutton", move_start_button),
    ):
        application.add_handler(CommandHandler(command, callback))

    # Callback routing
    application.add_handler(CallbackQueryHandler(broadcast_callback, pattern=r"^broadcast:"))
    application.add_handler(CallbackQueryHandler(clone_callback, pattern=r"^clone:"))
    application.add_handler(CallbackQueryHandler(choose_chat_callback, pattern=r"^selectchat:"))
    application.add_handler(CallbackQueryHandler(filter_action_callback, pattern=r"^action:"))
    application.add_handler(CallbackQueryHandler(alias_callback, pattern=r"^alias:"))
    application.add_handler(CallbackQueryHandler(blankfix_callback, pattern=r"^blankfix:"))
    application.add_handler(CallbackQueryHandler(setting_callback, pattern=r"^setting:"))
    application.add_handler(CallbackQueryHandler(welcome_callback, pattern=r"^welcome:"))
    application.add_handler(CallbackQueryHandler(welcome_editor_callback, pattern=r"^wel_edit:"))
    application.add_handler(CallbackQueryHandler(topic_callback, pattern=r"^wel_topic:"))
    application.add_handler(CallbackQueryHandler(button_builder_callback, pattern=r"^(bt_|bt:|bt_start:|bt_type:|bt_color:|bt_custom:|bt_remove)"))
    application.add_handler(CallbackQueryHandler(button_action_callback, pattern=r"^(wb|fb):"))
    application.add_handler(CallbackQueryHandler(prompt_callback, pattern=r"^(prompt:|bt_remove$)"))
    application.add_handler(CallbackQueryHandler(antispam_callback, pattern=r"^antispam:"))
    application.add_handler(CallbackQueryHandler(personal_callback, pattern=r"^personal:"))
    application.add_handler(CallbackQueryHandler(dashboard_callback, pattern=r"^menu:dashboard$"))
    application.add_handler(CallbackQueryHandler(feature_callback, pattern=r"^feature:"))
    application.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^(menu:|owner:)"))

    # Chat lifecycle and group message listeners
    application.add_handler(ChatMemberHandler(my_chat_member_update, ChatMemberHandler.MY_CHAT_MEMBER))
    application.add_handler(ChatJoinRequestHandler(handle_join_request))
    application.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, new_member_welcome))
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, antispam_handler), group=1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, auto_filter_handler), group=2)
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, track_group_message), group=3)
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, conversation_input), group=4)
    application.add_handler(MessageHandler(filters.COMMAND, personal_dynamic_command), group=5)


# ============================================================
# MAIN
# ============================================================

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Set BOT_TOKEN in hosting environment.")
    setup_db()
    application = Application.builder().token(BOT_TOKEN).build()
    register_handlers(application)
    if not CLONE_WORKER:
        start_clone_supervisor()
    logger.info("Teach Guru Filter Bot Version 25 is starting...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
