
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
        "Deals देखने के लिए /deals लिखें।\n"
        "मदद के लिए /help लिखें।"
    )


@bot.message_handler(commands=["help"])
def help_command(message):
    bot.reply_to(
        message,
        "Royal Earning AI Assistant 🤖\n\n"
        "/start - Bot शुरू करें\n"
        "/help - मदद\n"
        "/deals - Product Deals Categories"
    )


@bot.message_handler(commands=["deals"])
def deals_command(message):
    keyboard = InlineKeyboardMarkup(row_width=2)

    for key, title in DEAL_CATEGORIES.items():
        keyboard.add(
            InlineKeyboardButton(
                title,
                callback_data=f"deal_{key}"
            )
        )

    bot.send_message(
        message.chat.id,
        "🛍️ Royal Earning AI - Product Deals\n\n"
        "अपनी पसंद की category चुनें।\n\n"
        "ℹ️ Flipkart और Myntra affiliate approvals "
        "अभी pending हैं। इसलिए फिलहाल कोई live offer "
        "या खरीदने वाला link उपलब्ध नहीं है। "
        "Approval मिलने पर verified offers और affiliate "
        "links जोड़े जाएँगे।",
        reply_markup=keyboard
    )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith("deal_")
)
def show_category(call):
    category = call.data.replace("deal_", "", 1)
    title = DEAL_CATEGORIES.get(category)

    if not title:
        bot.answer_callback_query(
            call.id,
            "यह category उपलब्ध नहीं है।"
        )
        return

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        f"{title}\n\n"
        "अभी इस category में कोई verified live offer "
        "उपलब्ध नहीं है। Affiliate approval और offer "
        "verification के बाद यहाँ असली product, कीमत "
        "और affiliate link दिखेगा।\n\n"
        "नई deals देखने के लिए /deals लिखें।"
    )


@bot.message_handler(func=lambda message: True)
def reply(message):
    bot.reply_to(
        message,
        "आपका संदेश मिल गया! 🤖\n"
        "Product categories देखने के लिए /deals लिखें।"
    )


@app.get("/")
def home():
    return jsonify({
        "status": "ok",
        "bot": "Royal Earning AI"
    })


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
