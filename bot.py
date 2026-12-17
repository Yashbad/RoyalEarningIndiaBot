
import os
import hashlib
import hmac
import logging
import requests
import telebot

from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from flask import Flask, request, jsonify, abort

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.environ.get("BOT_TOKEN")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL = os.environ.get(
    "GEMINI_MODEL", "gemini-3.5-flash-lite"
)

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

USER_MODES = {
    "wordpress": (
        "एक पूरा SEO-friendly हिंदी और English WordPress article लिखो। "
        "इसमें SEO title, meta description, introduction, headings, "
        "पूरा article, conclusion और FAQs शामिल करो।"
    ),
    "instagram": (
        "एक शानदार Instagram Reel तैयार करो। "
        "इसमें शुरुआत का hook, scene-by-scene video script, "
        "Hindi-English caption, CTA और relevant hashtags शामिल करो।"
    ),
    "youtube": (
        "एक पूरी YouTube video script लिखो। "
        "इसमें आकर्षक title, opening hook, introduction, "
        "मुख्य script, conclusion और video description शामिल करो।"
    ),
}


def generate_ai(prompt):
    if not GEMINI_KEY:
        return "Gemini API Key उपलब्ध नहीं है। Admin से संपर्क करें।"

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + GEMINI_MODEL
        + ":generateContent"
    )

    try:
        response = requests.post(
            url,
            headers={
                "x-goog-api-key": GEMINI_KEY,
                "Content-Type": "application/json"
            },
            json={
                "contents": [
                    {
                        "parts": [{"text": prompt}]
                    }
                ],
                "generationConfig": {
                    "temperature": 0.7,
                    "maxOutputTokens": 4096
                }
            },
            timeout=90
        )

        if response.status_code != 200:
            try:
                error_data = response.json()
                error_message = error_data.get(
                    "error", {}
                ).get("message", "Unknown API error")
            except ValueError:
                error_message = "Unknown API error"

            logger.error(
                "Gemini HTTP %s: %s",
                response.status_code,
                error_message[:1000]
            )

            return (
                "Gemini AI Error (HTTP "
                + str(response.status_code)
                + "). कृपया Admin से संपर्क करें।"
            )

        data = response.json()
        candidates = data.get("candidates", [])

        if not candidates:
            return "AI ने अभी कोई जवाब नहीं दिया। दोबारा कोशिश करें।"

        parts = candidates[0].get("content", {}).get("parts", [])
        answer = "\n".join(
            part.get("text", "")
            for part in parts
            if part.get("text")
        )

        return answer or "AI का जवाब खाली आया। दोबारा कोशिश करें।"

    except requests.Timeout:
        logger.error("Gemini request timed out")
        return "AI को जवाब देने में समय लग रहा है। दोबारा कोशिश करें।"

    except Exception:
        logger.exception("Gemini generation failed")
        return "तकनीकी समस्या आई है। कृपया बाद में कोशिश करें।"


@bot.message_handler(commands=["start"])
def start(message):
    bot.reply_to(
        message,
        "नमस्ते! Royal Earning AI चालू है! 🤖\n\n"
        "AI Content के लिए /wordpress, /instagram या /youtube लिखें।\n"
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
        "/wordpress - AI Article\n"
        "/instagram - AI Reel Script\n"
        "/youtube - AI Video Script"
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
        "Flipkart और Myntra affiliate approvals pending हैं। "
        "अभी verified live offers या खरीदने वाले links उपलब्ध नहीं हैं।",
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
            "Category उपलब्ध नहीं है।"
        )
        return

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        f"{title}\n\n"
        "अभी कोई verified live offer उपलब्ध नहीं है। "
        "Affiliate approval के बाद असली products और links जोड़े जाएँगे।"
    )


def start_content(message, mode):
    sent = bot.reply_to(
        message,
        "अपना Topic भेजिए।\n"
        "उदाहरण: Online earning tips"
    )

    bot.register_next_step_handler(
        sent,
        create_content,
        mode
    )


def create_content(message, mode):
    if not message.text:
        bot.reply_to(message, "कृपया Text में Topic भेजें।")
        return

    topic = message.text.strip()

    if not topic or topic.startswith("/"):
        bot.reply_to(message, "कृपया एक सही Topic भेजें।")
        return

    bot.send_chat_action(message.chat.id, "typing")

    prompt = (
        USER_MODES[mode]
        + "\nभाषा सरल हिंदी और English रखो। "
        + "Original, उपयोगी और स्पष्ट content लिखो। "
        + "झूठे तथ्य और कमाई की गारंटी मत देना।\n"
        + "Topic: "
        + topic
    )

    result = generate_ai(prompt)

    for i in range(0, len(result), 4000):
        bot.send_message(
            message.chat.id,
            result[i:i + 4000]
        )


@bot.message_handler(commands=["wordpress"])
def wordpress_command(message):
    start_content(message, "wordpress")


@bot.message_handler(commands=["instagram"])
def instagram_command(message):
    start_content(message, "instagram")


@bot.message_handler(commands=["youtube"])
def youtube_command(message):
    start_content(message, "youtube")


@bot.message_handler(func=lambda message: True)
def reply(message):
    bot.reply_to(
        message,
        "आपका संदेश मिल गया! 🤖\n"
        "Commands देखने के लिए /help लिखें।"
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
        logger.exception("Telegram update failed")
        return jsonify({"ok": False}), 500


if BASE_URL.startswith("https://"):
    bot.set_webhook(
        url=BASE_URL + WEBHOOK_PATH,
        secret_token=SECRET
    )
