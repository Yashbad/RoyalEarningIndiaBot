
import os
import hashlib
import hmac
import logging

import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from flask import Flask, request, jsonify, abort

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("BOT_TOKEN is missing")

bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)

BASE_URL = (
    os.environ.get("APP_URL")
    or os.environ.get("RENDER_EXTERNAL_URL")
    or ""
).rstrip("/")

WEBHOOK_PATH = "/telegram-webhook"
SECRET = hashlib.sha256(TOKEN.encode()).hexdigest()

DEAL_CATEGORIES = {
    "fashion": "👕 Fashion & Clothing",
    "electronics": "📱 Electronics",
    "home": "🏠 Home & Kitchen",
    "beauty": "✨ Beauty & Personal Care",
}


@bot.message_handler(commands=["start"])
def start(message):
    bot.reply_to(
        message,
        "नमस्ते! Royal Earning AI चालू है! 🤖\n"
        "मदद के लिए /help लिखें।"
    )


@bot.message_handler(commands=["help"])
def help_command(message):
    bot.reply_to(
        message,
        "🤖 Royal Earning AI Commands\n\n"
        "/start - Bot शुरू करें\n"
        "/help - मदद\n"
        "/deals - Product categories\n"
        "/wordpress - Website article ideas\n"
        "/instagram - Reel ideas और captions\n"
        "/youtube - Video ideas और scripts"
    )


@bot.message_handler(commands=["deals"])
def deals_command(message):
    keyboard = InlineKeyboardMarkup(row_width=2)
    for key, title in DEAL_CATEGORIES.items():
        keyboard.add(
            InlineKeyboardButton(title, callback_data=f"deal_{key}")
        )

    bot.send_message(
        message.chat.id,
        "🛍️ Royal Earning AI - Product Deals\n\n"
        "अपनी पसंद की category चुनें।\n\n"
        "ℹ️ Flipkart और Myntra affiliate approvals अभी pending हैं। "
        "इसलिए फिलहाल कोई verified live offer या खरीदने वाला link "
        "उपलब्ध नहीं है।",
        reply_markup=keyboard
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("deal_"))
def show_category(call):
    category = call.data.replace("deal_", "", 1)
    title = DEAL_CATEGORIES.get(category)

    if not title:
        bot.answer_callback_query(call.id, "Category उपलब्ध नहीं है।")
        return

    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        f"{title}\n\n"
        "अभी कोई verified live offer उपलब्ध नहीं है। "
        "Approval के बाद असली product, कीमत और affiliate link जोड़े जाएँगे।"
    )


@bot.message_handler(commands=["wordpress"])
def wordpress_command(message):
    bot.reply_to(
        message,
        "📝 WordPress Content Assistant\n\n"
        "आपकी वेबसाइट के लिए content ideas:\n"
        "1. Trending topics पर helpful articles\n"
        "2. SEO-friendly titles\n"
        "3. Article outlines और FAQs\n\n"
        "Topic भेजें, मैं article draft बनाने में मदद करूँगा।"
    )


@bot.message_handler(commands=["instagram"])
def instagram_command(message):
    bot.reply_to(
        message,
        "📸 Instagram Content Assistant\n\n"
        "आपके Personal Lifestyle niche के लिए:\n"
        "1. Cinematic Reel ideas\n"
        "2. Hindi + English captions\n"
        "3. Hashtag suggestions\n"
        "4. Reel hooks\n\n"
        "अपना topic भेजें।"
    )


@bot.message_handler(commands=["youtube"])
def youtube_command(message):
    bot.reply_to(
        message,
        "▶️ YouTube Content Assistant\n\n"
        "1. Video ideas\n"
        "2. Hindi + English scripts\n"
        "3. Video titles\n"
        "4. Description ideas\n\n"
        "अपना topic भेजें।"
    )


@bot.message_handler(func=lambda message: True)
def reply(message):
    bot.reply_to(
        message,
        "आपका संदेश मिल गया! 🤖\n"
        "Commands देखने के लिए /help लिखें।"
    )


@app.get("/")
def home():
    return jsonify({"status": "ok", "bot": "Royal Earning AI"})


@app.post(WEBHOOK_PATH)
def webhook():
    supplied = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token", ""
    )

    if not hmac.compare_digest(supplied, SECRET):
        abort(403)

    data = request.get_json(silent=True)
    if data is None:
        abort(400)

    try:
        update = telebot.types.Update.de_json(data)
        bot.process_new_updates([update])
        return jsonify({"ok": True})
    except Exception:
        logger.exception("Telegram update processing failed")
        return jsonify({"ok": False}), 500


if BASE_URL.startswith("https://"):
    bot.set_webhook(
        url=BASE_URL + WEBHOOK_PATH,
        secret_token=SECRET
    )
