
import os
import hashlib
import hmac
import logging

import telebot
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
        "Royal Earning AI Assistant तैयार है!\n"
        "/start - Start Bot\n"
        "/help - Help\n"
        "/deals - Affiliate Deals"
    )


@bot.message_handler(commands=["deals"])
def deals_command(message):
    bot.reply_to(
        message,
        "🛍️ Royal Earning AI - Deals Section\n\n"
        "Flipkart और Myntra Affiliate Deals की सुविधा तैयार की जा रही है।\n\n"
        "अभी लाइव ऑफर और Affiliate लिंक कनेक्ट नहीं हैं।\n"
        "अगला कदम: Affiliate अकाउंट सेटअप करना।"
    )


@bot.message_handler(func=lambda message: True)
def reply(message):
    bot.reply_to(
        message,
        "आपका संदेश मिल गया! AI Assistant तैयार हो रहा है।"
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
