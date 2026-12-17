
import os
import time
import random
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
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

if not TOKEN:
    raise RuntimeError("BOT_TOKEN is missing")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Supabase environment variables are missing")

bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)

BASE_URL = (
    os.environ.get("APP_URL")
    or os.environ.get("RENDER_EXTERNAL_URL")
    or ""
).rstrip("/")

WEBHOOK_PATH = "/telegram-webhook"
SECRET = hashlib.sha256(TOKEN.encode()).hexdigest()

TABLE_URL = SUPABASE_URL + "/rest/v1/approval"

DEAL_CATEGORIES = {
    "fashion": "👕 Fashion & Clothing",
    "electronics": "📱 Electronics",
    "home": "🏠 Home & Kitchen",
    "beauty": "✨ Beauty & Personal Care",
}

USER_MODES = {
    "wordpress": (
        "पूरा SEO-friendly WordPress article लिखो। "
        "Title, meta description, introduction, headings, "
        "article, conclusion और FAQs शामिल करो।"
    ),
    "instagram": (
        "Instagram Reel बनाओ। Hook, scene-by-scene script, "
        "Hindi-English caption, CTA और hashtags शामिल करो।"
    ),
    "youtube": (
        "पूरी YouTube video script लिखो। Title, opening hook, "
        "introduction, main script, conclusion और description शामिल करो।"
    ),
}


def db_headers(prefer=None):
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": "Bearer " + SUPABASE_KEY,
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def save_approval(user_id, chat_id, mode, topic, content):
    payload = {
        "telegram_user_id": user_id,
        "chat_id": chat_id,
        "platform": mode,
        "topic": topic,
        "content": content,
        "status": "pending",
    }

    response = requests.post(
        TABLE_URL,
        headers=db_headers("return=representation"),
        json=payload,
        timeout=30,
    )
    response.raise_for_status()

    rows = response.json()
    if not rows:
        raise RuntimeError("Approval ID not returned")

    return str(rows[0]["id"])


def get_approval(approval_id):
    response = requests.get(
        TABLE_URL,
        headers=db_headers(),
        params={
            "id": "eq." + approval_id,
            "select": "*",
            "limit": "1",
        },
        timeout=20,
    )
    response.raise_for_status()

    rows = response.json()
    return rows[0] if rows else None


def update_approval(approval_id, status):
    response = requests.patch(
        TABLE_URL,
        headers=db_headers("return=minimal"),
        params={"id": "eq." + approval_id},
        json={
            "status": status,
            "updated_at": time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
            ),
        },
        timeout=20,
    )
    response.raise_for_status()


def generate_ai(prompt):
    if not GEMINI_KEY:
        return "Gemini API Key उपलब्ध नहीं है।"

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + GEMINI_MODEL
        + ":generateContent"
    )

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.7,
            "maxOutputTokens": 4096,
        },
    }

    for attempt in range(4):
        try:
            response = requests.post(
                url,
                headers={
                    "x-goog-api-key": GEMINI_KEY,
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=90,
            )

            if response.status_code == 200:
                data = response.json()
                candidates = data.get("candidates", [])

                if not candidates:
                    return "AI ने कोई जवाब नहीं दिया।"

                parts = candidates[0].get(
                    "content", {}
                ).get("parts", [])

                answer = "\n".join(
                    part.get("text", "")
                    for part in parts
                    if part.get("text")
                )
                return answer or "AI का जवाब खाली आया।"

            if response.status_code in (429, 500, 502, 503, 504):
                if attempt < 3:
                    time.sleep(min(30, 2 ** (attempt + 1)))
                    continue

            logger.error(
                "Gemini API error HTTP %s: %s",
                response.status_code,
                response.text[:500],
            )
            return "Gemini API Error. थोड़ी देर बाद कोशिश करें।"

        except requests.RequestException:
            logger.exception("Gemini connection error")
            if attempt < 3:
                time.sleep(2 ** (attempt + 1))
                continue
            return "Gemini से कनेक्शन नहीं हो पाया।"

    return "AI अभी उपलब्ध नहीं है।"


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
        "/status - Bot और Database स्थिति\n"
        "/deals - Product categories\n"
        "/wordpress - AI Article\n"
        "/instagram - AI Reel Script\n"
        "/youtube - AI Video Script\n"
        "/approval - Approval की जानकारी"
    )


@bot.message_handler(commands=["status"])
def status_command(message):
    try:
        response = requests.get(
            TABLE_URL,
            headers=db_headers(),
            params={"select": "id", "limit": "1"},
            timeout=15,
        )
        response.raise_for_status()
        db_status = "Connected ✅"
    except Exception:
        logger.exception("Supabase status check failed")
        db_status = "Not connected ❌"

    bot.reply_to(
        message,
        "🤖 Royal Earning AI\n"
        "Bot: Running ✅\n"
        "Database: " + db_status
    )


@bot.message_handler(commands=["approval"])
def approval_command(message):
    bot.reply_to(
        message,
        "✅ Approval System चालू है।\n\n"
        "AI Content के साथ Approve और Reject बटन आएँगे।\n"
        "Approval Database में सुरक्षित होगा।\n"
        "अभी Content कहीं Publish नहीं होगा।"
    )


@bot.message_handler(commands=["deals"])
def deals_command(message):
    keyboard = InlineKeyboardMarkup(row_width=2)

    for key, title in DEAL_CATEGORIES.items():
        keyboard.add(
            InlineKeyboardButton(
                title, callback_data="deal_" + key
            )
        )

    bot.send_message(
        message.chat.id,
        "🛍️ Royal Earning AI - Product Deals\n\n"
        "अपनी पसंद की category चुनें।\n\n"
        "Flipkart और Myntra approvals pending हैं। "
        "अभी verified live offers उपलब्ध नहीं हैं।",
        reply_markup=keyboard,
    )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith("deal_")
)
def show_category(call):
    category = call.data.replace("deal_", "", 1)
    title = DEAL_CATEGORIES.get(category)

    if not title:
        bot.answer_callback_query(
            call.id, "Category उपलब्ध नहीं है।"
        )
        return

    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        title + "\n\nअभी कोई verified live offer उपलब्ध नहीं है।"
    )


def start_content(message, mode):
    sent = bot.reply_to(
        message,
        "अपना Topic भेजिए।\nउदाहरण: Online earning tips"
    )
    bot.register_next_step_handler(sent, create_content, mode)


def create_content(message, mode):
    if not message.text:
        bot.reply_to(message, "कृपया Text में Topic भेजें।")
        return

    topic = message.text.strip()

    if not topic or topic.startswith("/"):
        bot.reply_to(message, "कृपया सही Topic भेजें।")
        return

    bot.send_chat_action(message.chat.id, "typing")

    prompt = (
        USER_MODES[mode]
        + "\nसरल हिंदी और English में original और उपयोगी content लिखो। "
        + "झूठे तथ्य या कमाई की गारंटी मत देना।\nTopic: "
        + topic
    )

    result = generate_ai(prompt)

    if result.startswith("Gemini API Error") or result.startswith("Gemini से"):
        bot.reply_to(message, result)
        return

    try:
        approval_id = save_approval(
            message.from_user.id,
            message.chat.id,
            mode,
            topic,
            result,
        )
    except Exception:
        logger.exception("Could not save approval")
        bot.reply_to(
            message,
            "⚠️ Content Database में सेव नहीं हो पाया। "
            "कृपया बाद में कोशिश करें।"
        )
        return

    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton(
            "✅ Approve",
            callback_data="approve_" + approval_id,
        ),
        InlineKeyboardButton(
            "❌ Reject",
            callback_data="reject_" + approval_id,
        ),
    )

    chunks = [
        result[i:i + 3900]
        for i in range(0, len(result), 3900)
    ] or ["AI से कोई Content नहीं मिला।"]

    for index, chunk in enumerate(chunks):
        markup = keyboard if index == len(chunks) - 1 else None
        bot.send_message(
            message.chat.id,
            chunk,
            reply_markup=markup,
        )

    bot.send_message(
        message.chat.id,
        "ऊपर दिए गए Content की समीक्षा करें।\n"
        "Approve करने से सिर्फ मंजूरी दर्ज होगी। "
        "अभी कहीं Publish नहीं होगा।"
    )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith(
        ("approve_", "reject_")
    )
)
def handle_content_approval(call):
    action, approval_id = call.data.split("_", 1)

    try:
        item = get_approval(approval_id)
    except Exception:
        logger.exception("Could not read approval")
        bot.answer_callback_query(
            call.id,
            "Database से संपर्क नहीं हो पाया।",
            show_alert=True,
        )
        return

    if not item:
        bot.answer_callback_query(
            call.id, "Approval नहीं मिला।"
        )
        return

    if call.from_user.id != item["telegram_user_id"]:
        bot.answer_callback_query(
            call.id,
            "यह Approval केवल Content बनाने वाला व्यक्ति कर सकता है।",
            show_alert=True,
        )
        return

    if item["status"] != "pending":
        bot.answer_callback_query(
            call.id,
            "इस Content पर पहले ही निर्णय हो चुका है।",
        )
        return

    new_status = "approved" if action == "approve" else "rejected"

    try:
        update_approval(approval_id, new_status)
    except Exception:
        logger.exception("Could not update approval")
        bot.answer_callback_query(
            call.id,
            "Database में फैसला सेव नहीं हुआ।",
            show_alert=True,
        )
        return

    if action == "approve":
        bot.answer_callback_query(call.id, "Content approved!")
        bot.send_message(
            call.message.chat.id,
            "✅ Content Approved!\nअभी Publish नहीं किया गया है।",
        )
    else:
        bot.answer_callback_query(call.id, "Content rejected.")
        bot.send_message(
            call.message.chat.id,
            "❌ Content Reject कर दिया गया है।",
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
        "Commands देखने के लिए /help लिखें।"
    )


@app.get("/")
def home():
    return jsonify({
        "status": "ok",
        "bot": "Royal Earning AI",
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
        secret_token=SECRET,
    )
