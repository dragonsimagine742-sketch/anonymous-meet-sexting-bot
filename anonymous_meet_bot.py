"""
Anonymous Meet bot (adult-only, text + media relay)
Python 3.10+
Install: pip install "python-telegram-bot>=21,<23"
Run:    export BOT_TOKEN="YOUR_BOTFATHER_TOKEN"
        python anonymous_meet_bot.py

Features:
- /start with 18+ age confirmation
- /gender and /lookingfor menus
- /search matches users only when preferences are mutually compatible
- /stop and /next
- Anonymous relay of messages/media using copy_message
- /report and /block (basic in-memory safety controls)

IMPORTANT:
- This starter stores profiles, reports, blocks, and matches in RAM. A restart clears them.
- For production, add a database, rate limits, admin review, logging controls, and robust abuse handling.
- Do not market this to minors. Do not allow non-consensual intimate images or threats.
"""

import os
import logging
from collections import deque, defaultdict
from typing import Dict, Set, Tuple

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters,
)

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("anonymous-meet")

# In-memory data. Replace with a database before public launch.
profiles: Dict[int, dict] = {}
waiting = deque()
partner: Dict[int, int] = {}
blocked: Dict[int, Set[int]] = defaultdict(set)
reports = []  # (reporter_id, reported_id, reason)


def main_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("I'm Male", callback_data="gender:male"),
         InlineKeyboardButton("I'm Female", callback_data="gender:female")],
        [InlineKeyboardButton("Meet Male", callback_data="pref:male"),
         InlineKeyboardButton("Meet Female", callback_data="pref:female")],
        [InlineKeyboardButton("Meet Anyone", callback_data="pref:any")],
    ])


def compatible(a: int, b: int) -> bool:
    pa, pb = profiles[a], profiles[b]
    ga, gb = pa.get("gender"), pb.get("gender")
    wa, wb = pa.get("looking_for"), pb.get("looking_for")
    if not ga or not gb or not wa or not wb:
        return False
    a_accepts_b = wa == "any" or wa == gb
    b_accepts_a = wb == "any" or wb == ga
    return a_accepts_b and b_accepts_a


async def remove_from_queue(user_id: int):
    global waiting
    waiting = deque(x for x in waiting if x != user_id)


async def end_chat(user_id: int, context: ContextTypes.DEFAULT_TYPE, notify=True):
    other = partner.pop(user_id, None)
    if other is not None:
        partner.pop(other, None)
        if notify:
            try:
                await context.bot.send_message(other, "Your partner ended the chat. Use /search to meet someone else.")
            except Exception:
                pass
    await remove_from_queue(user_id)


async def try_match(user_id: int, context: ContextTypes.DEFAULT_TYPE):
    if user_id not in profiles:
        return
    if user_id in partner:
        await context.bot.send_message(user_id, "You're already chatting. Use /stop first.")
        return
    await remove_from_queue(user_id)

    # Search the oldest compatible waiting user.
    candidate = None
    for other in list(waiting):
        if other == user_id or other in partner:
            continue
        if other in blocked[user_id] or user_id in blocked[other]:
            continue
        if compatible(user_id, other):
            candidate = other
            break

    if candidate is None:
        waiting.append(user_id)
        await context.bot.send_message(
            user_id,
            "🔎 Searching for a compatible partner…\n"
            "You'll be connected when someone with matching preferences is available.\n"
            "Use /stop to cancel."
        )
        return

    await remove_from_queue(candidate)
    partner[user_id] = candidate
    partner[candidate] = user_id
    for uid in (user_id, candidate):
        try:
            await context.bot.send_message(
                uid,
                "✅ Connected anonymously!\n"
                "Send a text or supported media message to chat.\n"
                "Commands: /next /stop /report /block"
            )
        except Exception:
            pass


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    profiles.setdefault(uid, {"age_ok": False, "gender": None, "looking_for": None})
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("I am 18 or older", callback_data="age:yes")],
        [InlineKeyboardButton("I am under 18", callback_data="age:no")],
    ])
    await update.message.reply_text(
        "Welcome to Anonymous Meet.\n"
        "This bot is for adults (18+) only. You must be 18 or older to use it.\n"
        "Chats are anonymous to other users, but the bot operator may process Telegram user IDs.",
        reply_markup=keyboard,
    )


async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    p = profiles.get(uid)
    if not p or not p.get("age_ok"):
        await update.message.reply_text("Please use /start and confirm you are 18+ first.")
        return
    await update.message.reply_text("Choose your gender and who you'd like to meet:", reply_markup=main_menu())


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    data = q.data or ""
    profiles.setdefault(uid, {"age_ok": False, "gender": None, "looking_for": None})

    if data == "age:no":
        profiles[uid]["age_ok"] = False
        await q.edit_message_text("Sorry, this bot is only for adults aged 18 or older.")
        return
    if data == "age:yes":
        profiles[uid]["age_ok"] = True
        await q.edit_message_text("Age confirmation saved. Now choose your settings with /settings.")
        return

    p = profiles[uid]
    if not p.get("age_ok"):
        await q.edit_message_text("Please confirm you are 18+ with /start first.")
        return
    if data.startswith("gender:"):
        p["gender"] = data.split(":", 1)[1]
    elif data.startswith("pref:"):
        p["looking_for"] = data.split(":", 1)[1]
    else:
        return
    await q.edit_message_text(
        f"Saved. Your gender: {p.get('gender') or 'not set'}; "
        f"looking for: {p.get('looking_for') or 'not set'}.\n"
        "Use /settings to change these, then /search."
    )


async def search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    p = profiles.get(uid)
    if not p or not p.get("age_ok"):
        await update.message.reply_text("Please use /start and confirm you are 18+ first.")
        return
    if not p.get("gender") or not p.get("looking_for"):
        await update.message.reply_text("Set your gender and preference first using /settings.")
        return
    await try_match(uid, context)


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await end_chat(uid, context)
    await update.message.reply_text("Chat stopped. Use /search when you're ready to meet someone else.")


async def next_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await end_chat(uid, context)
    await update.message.reply_text("Finding your next partner…")
    await try_match(uid, context)


async def report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    other = partner.get(uid)
    if other is None:
        await update.message.reply_text("You need to be in a chat to report a partner.")
        return
    reason = " ".join(context.args).strip() or "No reason provided"
    reports.append((uid, other, reason[:500]))
    blocked[uid].add(other)
    await end_chat(uid, context)
    await update.message.reply_text("Report submitted and this user has been blocked from matching with you.")


async def block(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    other = partner.get(uid)
    if other is None:
        await update.message.reply_text("You need to be in a chat to block a partner.")
        return
    blocked[uid].add(other)
    await end_chat(uid, context)
    await update.message.reply_text("User blocked. You won't be matched with them again.")


async def relay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    p = profiles.get(uid, {})
    if not p.get("age_ok"):
        return
    other = partner.get(uid)
    if other is None:
        await update.message.reply_text("You're not connected. Use /search to find a partner.")
        return
    try:
        # copy_message does not show the original sender's profile as a forward.
        await context.bot.copy_message(
            chat_id=other,
            from_chat_id=update.effective_chat.id,
            message_id=update.effective_message.message_id,
        )
    except Exception:
        await update.message.reply_text("That message type couldn't be relayed.")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await end_chat(uid, context)
    profiles.pop(uid, None)
    await update.message.reply_text("Your in-memory profile was removed. Use /start to join again.")


def main():
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("Set the BOT_TOKEN environment variable with your BotFather token.")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("settings", menu))
    app.add_handler(CommandHandler("gender", menu))
    app.add_handler(CommandHandler("lookingfor", menu))
    app.add_handler(CommandHandler("search", search))
    app.add_handler(CommandHandler("next", next_chat))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(CommandHandler("report", report))
    app.add_handler(CommandHandler("block", block))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(MessageHandler(
        filters.ALL & ~filters.COMMAND & ~filters.StatusUpdate.ALL,
        relay,
    ))
    log.info("Bot started.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
