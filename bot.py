import os
import time
import hmac
import hashlib
import base64
import logging
import re
import html
import requests
import telebot

from urllib.parse import urlencode
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from flask import Flask, request, jsonify, abort

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.environ.get("BOT_TOKEN")
BOT_OWNER_ID = 9055293659
GEMINI_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

WP_CLIENT_ID = os.environ.get("WORDPRESS_CLIENT_ID", "")
WP_CLIENT_SECRET = os.environ.get("WORDPRESS_CLIENT_SECRET", "")
WP_SITE = "emergencyfoodai.wordpress.com"

if not TOKEN:
    raise RuntimeError("BOT_TOKEN is missing")
if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Supabase environment variables are missing")

bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)
def is_bot_owner(user_id):
    return int(user_id) == BOT_OWNER_ID


def require_bot_owner(message):
    if not is_bot_owner(message.from_user.id):
        bot.reply_to(message, "⛔ यह Bot केवल Owner के लिए है।")
        return False
    return True

BASE_URL = (
    os.environ.get("APP_URL")
    or os.environ.get("RENDER_EXTERNAL_URL")
    or ""
).rstrip("/")

WEBHOOK_PATH = "/telegram-webhook"
WP_CALLBACK = "/wordpress/callback"
SECRET = hashlib.sha256(TOKEN.encode()).hexdigest()

APPROVAL_URL = SUPABASE_URL + "/rest/v1/approval"
PAPER_TRADES_URL = SUPABASE_URL + "/rest/v1/demon_paper_trades"
WP_CONNECTIONS_URL = SUPABASE_URL + "/rest/v1/wordpress_connections"

DEAL_CATEGORIES = {
    "fashion": "👕 Fashion & Clothing",
    "electronics": "📱 Electronics",
    "home": "🏠 Home & Kitchen",
    "beauty": "✨ Beauty & Personal Care",
}

USER_MODES = {
    "wordpress": (
        "Write a complete, original, useful SEO-friendly article in simple Hindi-English. "
        "Return ONLY the article body as clean HTML; do not include a separate title, "
        "meta description, Markdown fences, or introductory commentary. Use <h2>, <h3>, "
        "<p>, <ul>, <ol>, <li>, <strong> and <em>. Start directly with the article. "
        "Include a useful introduction, well-structured sections, conclusion and 4 FAQs. "
        "Do not invent prices, offers, statistics, product specifications or claims."
    ),
    "instagram": (
        "Instagram Reel script बनाओ। Hook, scenes, "
        "Hindi-English caption, CTA और hashtags शामिल करो।"
    ),
    "youtube": (
        "पूरी YouTube video script लिखो। Title, hook, "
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
        APPROVAL_URL,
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
        APPROVAL_URL,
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
        APPROVAL_URL,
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


def save_paper_candidates(rows):
    """Idempotently record passing scan candidates; no assumed entry fill."""
    saved = 0
    for row in rows:
        if row.get("status") != "RESEARCH CANDIDATE":
            continue
        signal_date = time.strftime("%Y-%m-%d", time.strptime(row["data_date"], "%d-%b-%Y"))
        payload = {
            "signal_key": row["symbol"] + ":" + signal_date,
            "symbol": row["symbol"],
            "signal_date": signal_date,
            "score": int(row["score"]),
            "market_regime": row["market"],
            "data_source": "Yahoo Finance",
            "signal_close": row["price"],
            "planned_stop": row["stop_ref"],
            "planned_target": row["target_ref"],
            "status": "PENDING_ENTRY",
            "snapshot": row,
        }
        response = requests.post(
            PAPER_TRADES_URL,
            headers=db_headers("resolution=ignore-duplicates,return=minimal"),
            params={"on_conflict": "signal_key"},
            json=payload,
            timeout=20,
        )
        response.raise_for_status()
        saved += 1
    return saved


def get_paper_summary():
    response = requests.get(
        PAPER_TRADES_URL,
        headers=db_headers(),
        params={
            "select": "symbol,signal_date,score,status,signal_close,planned_stop,planned_target,entry_price,entry_date,exit_price,exit_date,gross_pnl_pct,net_pnl_pct,exit_reason",
            "order": "signal_date.desc",
            "limit": "30",
        },
        timeout=20,
    )
    response.raise_for_status()
    return response.json()


def generate_ai(prompt):
    if not GEMINI_KEY:
        return "Gemini API Key उपलब्ध नहीं है।"

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + GEMINI_MODEL + ":generateContent"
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
                logger.warning(
                    "Gemini temporary error HTTP %s, attempt %s",
                    response.status_code, attempt + 1
                )
                if attempt < 3:
                    try:
                        wait = float(
                            response.headers.get("Retry-After", "0")
                        )
                    except (ValueError, TypeError):
                        wait = 0

                    if wait <= 0:
                        wait = 2 ** (attempt + 1)

                    time.sleep(min(wait, 30))
                    continue

            logger.error(
                "Gemini API error HTTP %s: %s",
                response.status_code,
                response.text[:500],
            )

            if response.status_code == 503:
                return "Gemini अभी व्यस्त है। थोड़ी देर बाद कोशिश करें।"
            if response.status_code == 429:
                return "Gemini की उपयोग सीमा पूरी हुई है। बाद में कोशिश करें।"

            return "Gemini API Error. कृपया बाद में कोशिश करें।"

        except requests.RequestException:
            logger.exception("Gemini connection error")
            if attempt < 3:
                time.sleep(2 ** (attempt + 1))
                continue
            return "Gemini से कनेक्शन नहीं हो पाया।"

    return "Gemini अभी उपलब्ध नहीं है।" 
    
def clean_wordpress_html(content):
    if not content:
        return ""

    content = html.unescape(content)
    content = re.sub(r"```(?:html)?", "", content, flags=re.I)
    content = content.replace("```", "")
    content = re.sub(
        r"^\s*(Title|Meta Description|SEO Title)\s*:.*$",
        "",
        content,
        flags=re.I | re.M
    )

    content = re.sub(r"^\s*#{1,6}\s*(.+)$", r"<h2>\1</h2>", content, flags=re.M)
    content = re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", content)
    content = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", content)

    lines = content.splitlines()
    output = []
    in_list = False

    for line in lines:
        line = line.strip()

        if not line:
            if in_list:
                output.append("</ul>")
                in_list = False
            continue

        if re.match(r"^[-*]\s+", line):
            if not in_list:
                output.append("<ul>")
                in_list = True
            item = re.sub(r"^[-*]\s+", "", line)
            output.append("<li>" + item + "</li>")
            continue

        if in_list:
            output.append("</ul>")
            in_list = False

        if re.match(r"^<h[1-6]>", line, re.I):
            output.append(re.sub(r"<h1>", "<h2>", line, flags=re.I))
        elif re.match(r"^<(p|ul|ol|li|h[1-6]|div|blockquote)", line, re.I):
            output.append(line)
        else:
            output.append("<p>" + line + "</p>")

    if in_list:
        output.append("</ul>")

    return "\n".join(output)


def save_wp_connection(user_id, access_token, blog_id):
    payload = {
        "telegram_user_id": user_id,
        "site_url": "https://" + WP_SITE,
        "access_token": access_token,
        "blog_id": str(blog_id),
    }
    response = requests.post(
        WP_CONNECTIONS_URL,
        headers=db_headers("resolution=merge-duplicates,return=minimal"),
        params={"on_conflict": "telegram_user_id"},
        json=payload,
        timeout=30,
    )
    response.raise_for_status()


def get_wp_connection(user_id):
    response = requests.get(
        WP_CONNECTIONS_URL,
        headers=db_headers(),
        params={
            "telegram_user_id": "eq." + str(user_id),
            "select": "site_url,access_token,blog_id",
            "limit": "1",
        },
        timeout=20,
    )
    response.raise_for_status()
    rows = response.json()
    return rows[0] if rows else None


def extract_wordpress_title(topic, content):
    """Use the article's own heading as the WordPress title when available."""
    text = html.unescape(content or "")
    text = re.sub(r"^\s*```(?:html|markdown)?\s*$", "", text, flags=re.I | re.M)
    patterns = [
        r"^\s*Title\s*:\s*(.+?)\s*$",
        r"^\s*#\s+(.+?)\s*$",
        r"^\s*<h1[^>]*>(.*?)</h1>\s*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.I | re.M)
        if match:
            title = re.sub(r"<[^>]+>", "", match.group(1)).strip().strip("*# ")
            if title:
                body = text[:match.start()] + text[match.end():]
                return title[:250], body.strip()
    return (topic or "WordPress Article")[:250], content


def create_wp_draft(user_id, title, content):
    connection = get_wp_connection(user_id)
    if not connection:
        raise RuntimeError("WORDPRESS_NOT_CONNECTED")

    content = clean_wordpress_html(content)

    response = requests.post(
        "https://public-api.wordpress.com/rest/v1.1/sites/"
        + str(connection["blog_id"]) + "/posts/new",
        headers={
            "Authorization": "Bearer " + connection["access_token"],
        },
        data={
            "title": title[:250],
            "content": content,
            "status": "draft",
        },
        timeout=45,
    )
    response.raise_for_status()
    return response.json()


def make_state(user_id):
    timestamp = str(int(time.time()))
    message = str(user_id) + ":" + timestamp
    signature = hmac.new(
        TOKEN.encode(), message.encode(), hashlib.sha256
    ).hexdigest()
    raw = message + ":" + signature
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def read_state(state):
    try:
        padded = state + "=" * (-len(state) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        user_id, timestamp, signature = raw.split(":", 2)
        message = user_id + ":" + timestamp
        expected = hmac.new(
            TOKEN.encode(), message.encode(), hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(signature, expected):
            return None
        if int(time.time()) - int(timestamp) > 600:
            return None
        return int(user_id)
    except Exception:
        return None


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
        "/wordpress_connect - WordPress जोड़ें\n"
        "/instagram - AI Reel Script\n"
        "/youtube - AI Video Script\n"
        "/approval - Approval की जानकारी\n"
        "/stocks - Stock Market Scanner\n"
        "/scan - NSE Stocks Scan\n"
        "/paper - Paper Trading Ledger"
    )


@bot.message_handler(commands=["status"])
def status_command(message):
    try:
        response = requests.get(
            APPROVAL_URL,
            headers=db_headers(),
            params={"select": "id", "limit": "1"},
            timeout=15,
        )
        response.raise_for_status()
        db_status = "Connected ✅"
    except Exception:
        logger.exception("Database status failed")
        db_status = "Not connected ❌"

    bot.reply_to(
        message,
        "🤖 Royal Earning AI\nBot: Running ✅\nDatabase: " + db_status
    )


@bot.message_handler(commands=["approval"])
def approval_command(message):
    bot.reply_to(
        message,
        "Approval System चालू है।\n"
        "Approve करने पर WordPress Article Draft में सेव होगा।\n"
        "Instagram और YouTube Content अभी Publish नहीं होगा।"
    )


@bot.message_handler(commands=["wordpress_connect"])
def wordpress_connect(message):
    if not require_bot_owner(message):
        return
    if not WP_CLIENT_ID or not WP_CLIENT_SECRET:
        bot.reply_to(message, "WordPress App credentials सेट नहीं हैं।")
        return

    if not BASE_URL.startswith("https://"):
        bot.reply_to(message, "Bot का HTTPS URL उपलब्ध नहीं है।")
        return

    state = make_state(message.from_user.id)
    params = {
        "client_id": WP_CLIENT_ID,
        "redirect_uri": BASE_URL + WP_CALLBACK,
        "response_type": "code",
        "blog": WP_SITE,
        "scope": "global",
        "state": state,
    }
    auth_url = (
        "https://public-api.wordpress.com/oauth2/authorize?"
        + urlencode(params)
    )
    bot.reply_to(
        message,
        "WordPress जोड़ने के लिए नीचे का लिंक खोलें।\n"
        "अपने WordPress account में अनुमति दें:\n\n" + auth_url
    )


@app.get(WP_CALLBACK)
def wordpress_callback():
    code = request.args.get("code")
    state = request.args.get("state")
    user_id = read_state(state or "")

    if not code or not user_id:
        return "Connection failed. Return to Telegram and try again.", 400

    try:
        response = requests.post(
            "https://public-api.wordpress.com/oauth2/token",
            data={
                "client_id": WP_CLIENT_ID,
                "client_secret": WP_CLIENT_SECRET,
                "redirect_uri": BASE_URL + WP_CALLBACK,
                "grant_type": "authorization_code",
                "code": code,
            },
            timeout=30,
        )
        response.raise_for_status()
        access_token = response.json().get("access_token")
        if not access_token:
            raise RuntimeError("WordPress access token missing")

        sites_response = requests.get(
            "https://public-api.wordpress.com/rest/v1.1/me/sites",
            headers={"Authorization": "Bearer " + access_token},
            timeout=30,
        )
        sites_response.raise_for_status()

        sites = sites_response.json().get("sites", [])
        target = None
        for site in sites:
            site_url = (
                site.get("URL") or site.get("url") or ""
            ).lower()
            if WP_SITE in site_url:
                target = site
                break

        if not target:
            raise RuntimeError("WordPress site not found")

        blog_id = target.get("ID") or target.get("id")
        save_wp_connection(user_id, access_token, blog_id)

        bot.send_message(
            user_id,
            "✅ WordPress सफलतापूर्वक Connect हो गया!\n"
            "अब /wordpress से Article बनाएँ और Approve करें।"
        )
        return "WordPress connected successfully. Return to Telegram."

    except Exception:
        logger.exception("WordPress OAuth callback failed")
        try:
            bot.send_message(
                user_id,
                "WordPress connection पूरा नहीं हो पाया। "
                "कृपया /wordpress_connect से दोबारा कोशिश करें।"
            )
        except Exception:
            logger.exception("Could not notify Telegram user")
        return "WordPress connection failed. Return to Telegram.", 500
@bot.message_handler(commands=["deals"])
def deals_command(message):
    keyboard = InlineKeyboardMarkup(row_width=2)
    for key, title in DEAL_CATEGORIES.items():
        keyboard.add(
            InlineKeyboardButton(title, callback_data="deal_" + key)
        )

    bot.send_message(
        message.chat.id,
        "🛍️ Product Deals\nअपनी category चुनें।\n"
        "अभी verified live offers उपलब्ध नहीं हैं।",
        reply_markup=keyboard,
    )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith("deal_")
)
def show_category(call):
    category = call.data.replace("deal_", "", 1)
    title = DEAL_CATEGORIES.get(category)
    bot.answer_callback_query(call.id)
    if title:
        bot.send_message(
            call.message.chat.id,
            title + "\nअभी verified live offers उपलब्ध नहीं हैं।"
        )


def start_content(message, mode):
    sent = bot.reply_to(message, "अपना Topic भेजिए।")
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

    if (
        result.startswith("Gemini API Error")
        or result.startswith("Gemini अभी")
        or result.startswith("Gemini की उपयोग सीमा")
        or result.startswith("Gemini से कनेक्शन")
    ):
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
        bot.reply_to(message, "Content Database में सेव नहीं हो पाया।")
        return

    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton(
            "✅ Approve", callback_data="approve_" + approval_id
        ),
        InlineKeyboardButton(
            "❌ Reject", callback_data="reject_" + approval_id
        ),
    )

    chunks = [
        result[i:i + 3900] for i in range(0, len(result), 3900)
    ] or ["AI से कोई Content नहीं मिला।"]

    for index, chunk in enumerate(chunks):
        markup = keyboard if index == len(chunks) - 1 else None
        bot.send_message(
            message.chat.id,
            chunk,
            reply_markup=markup
        )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith(("approve_", "reject_"))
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
            show_alert=True
        )
        return

    if not item:
        bot.answer_callback_query(call.id, "Approval नहीं मिला।")
        return

    if int(call.from_user.id) != int(item["telegram_user_id"]):
        bot.answer_callback_query(
            call.id,
            "यह Approval केवल Content बनाने वाला व्यक्ति कर सकता है।",
            show_alert=True,
        )
        return

    if item["status"] != "pending":
        bot.answer_callback_query(
            call.id,
            "इस पर पहले ही फैसला हो चुका है।"
        )
        return

    if action == "reject":
        try:
            update_approval(approval_id, "rejected")
        except Exception:
            logger.exception("Could not reject content")
            bot.answer_callback_query(call.id, "Database Error")
            return

        bot.answer_callback_query(call.id, "Content rejected.")
        bot.send_message(
            call.message.chat.id,
            "❌ Content Reject कर दिया गया।"
        )
        return

    if item["platform"] == "wordpress":
        try:
            if not get_wp_connection(call.from_user.id):
                bot.answer_callback_query(
                    call.id,
                    "पहले WordPress Connect करें।",
                    show_alert=True
                )
                bot.send_message(
                    call.message.chat.id,
                    "पहले /wordpress_connect चलाकर WordPress जोड़ें।"
                )
                return

            article_title, article_body = extract_wordpress_title(
                item["topic"],
                item["content"],
            )
            draft = create_wp_draft(
                call.from_user.id,
                article_title,
                article_body,
            )

            update_approval(approval_id, "approved")

            draft_url = draft.get("URL") or draft.get("url") or ""
            bot.answer_callback_query(
                call.id,
                "WordPress Draft बन गया!"
            )
            bot.send_message(
                call.message.chat.id,
                "✅ Article WordPress Draft में सेव हो गया!\n"
                "यह Publish नहीं हुआ है.\n" + draft_url
            )
            return

        except Exception:
            logger.exception("WordPress draft creation failed")
            bot.answer_callback_query(
                call.id,
                "Draft नहीं बन पाया।",
                show_alert=True
            )
            bot.send_message(
                call.message.chat.id,
                "⚠️ WordPress Draft नहीं बन पाया। सेटिंग जाँचें।"
            )
            return

    try:
        update_approval(approval_id, "approved")
    except Exception:
        logger.exception("Could not approve content")
        bot.answer_callback_query(call.id, "Database Error")
        return

    bot.answer_callback_query(call.id, "Content approved!")
    bot.send_message(
        call.message.chat.id,
        "✅ Content Approved!\nअभी Publish नहीं किया गया है।"
    )
@bot.message_handler(commands=["wordpress"])
def wordpress_command(message):
    if not require_bot_owner(message):
        return
    start_content(message, "wordpress")


@bot.message_handler(commands=["instagram"])
def instagram_command(message):
    if not require_bot_owner(message):
        return
    start_content(message, "instagram")


@bot.message_handler(commands=["youtube"])
def youtube_command(message):
    if not require_bot_owner(message):
        return
    start_content(message, "youtube")


@bot.message_handler(commands=["stocks", "scan"])
def demon_stock_scan_command(message):
    if not require_bot_owner(message):
        return
    bot.reply_to(message, "👹 DEMON STOCK AI scan शुरू हो रहा है...")
    try:
        from demon_stock_ai import build_report
        report, market, rows = build_report(include_data=True)
        saved = save_paper_candidates(rows)
        report += "\n\n🧪 Paper ledger: " + str(saved) + " candidate(s) processed; qualifying signals stored once as PENDING_ENTRY."
        report += "\nNo entry is assumed at signal-day close. Next-session entry and exit tracking need a later verified price check."
        for i in range(0, len(report), 3900):
            bot.send_message(message.chat.id, report[i:i + 3900])
    except Exception:
        logger.exception("DEMON STOCK AI scan failed")
        bot.reply_to(message, "Scan पूरा नहीं हो पाया। Market-data availability और Render logs जाँचें।")


@bot.message_handler(commands=["paper"])
def paper_command(message):
    if not require_bot_owner(message):
        return
    try:
        rows = get_paper_summary()
        if not rows:
            bot.reply_to(message, "🧪 Paper ledger खाली है। पहले /stocks चलाएँ।")
            return
        lines = ["🧪 DEMON PAPER LEDGER — latest 30", "PENDING_ENTRY = entry not yet confirmed; no live trades."]
        for row in rows:
            lines.append(
                f"{row['symbol']} | {row['signal_date']} | Score {row['score']} | {row['status']} | Close ₹{float(row['signal_close']):.2f} | Stop ₹{float(row['planned_stop']):.2f} | Target ₹{float(row['planned_target']):.2f}"
            )
            if row.get("entry_price") is not None:
                lines.append(f"Entry ₹{float(row['entry_price']):.2f} on {row.get('entry_date')}")
            if row.get("exit_price") is not None:
                lines.append(f"Exit ₹{float(row['exit_price']):.2f} | Gross {row.get('gross_pnl_pct')}% | Net {row.get('net_pnl_pct')}%")
        output = "\n".join(lines)
        for i in range(0, len(output), 3900):
            bot.send_message(message.chat.id, output[i:i + 3900])
    except Exception:
        logger.exception("Paper ledger read failed")
        bot.reply_to(message, "Paper ledger पढ़ने में समस्या आई।")


@bot.message_handler(func=lambda message: True)
def reply(message):
    bot.reply_to(message, "Commands देखने के लिए /help लिखें।")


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
        secret_token=SECRET,
    )
