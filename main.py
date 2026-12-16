import os
import sqlite3
import json
import random
import string
import threading
import time
from pathlib import Path
import requests
from flask import Flask, jsonify, request, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "chests.db"

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "8103392209"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://luka-chest-bot.onrender.com").rstrip("/")

app = Flask(__name__, static_folder="static", static_url_path="")


# ---------- База данных ----------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        # Пользователи
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                is_blocked INTEGER NOT NULL DEFAULT 0,
                has_opened INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Индивидуальные сундуки для каждого пользователя
        conn.execute("""
            CREATE TABLE IF NOT EXISTS user_chests (
                telegram_id INTEGER,
                chest_number INTEGER,
                prize TEXT NOT NULL,
                is_opened INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (telegram_id, chest_number)
            )
        """)
        # Одноразовые коды доступа
        conn.execute("""
            CREATE TABLE IF NOT EXISTS access_codes (
                code TEXT PRIMARY KEY,
                is_used INTEGER NOT NULL DEFAULT 0,
                used_by INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Пользователи, которым открыт доступ
        conn.execute("""
            CREATE TABLE IF NOT EXISTS allowed_users (
                telegram_id INTEGER PRIMARY KEY,
                allowed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()


def generate_chests_for_user(telegram_id):
    """Создаёт 25 сундуков с призами по распределению."""
    prizes = (
        ["скидка 5 рублей"] * 4 +
        ["скидка 3 рубля"] * 5 +
        ["скидка 2 рубля"] * 11 +
        ["бесплатная банка"] * 2 +
        ["бесплатный картридж"] * 2 +
        ["бесплатная банка и картридж"] * 1
    )
    random.shuffle(prizes)
    with get_db() as conn:
        existing = conn.execute(
            "SELECT COUNT(*) as cnt FROM user_chests WHERE telegram_id = ?",
            (telegram_id,)
        ).fetchone()["cnt"]
        if existing == 0:
            for i, prize in enumerate(prizes, start=1):
                conn.execute(
                    "INSERT INTO user_chests (telegram_id, chest_number, prize) VALUES (?, ?, ?)",
                    (telegram_id, i, prize)
                )
            conn.commit()


def generate_access_codes(amount):
    """Генерирует amount одноразовых 6-значных кодов."""
    codes = []
    with get_db() as conn:
        for _ in range(amount):
            code = ''.join(random.choices(string.digits, k=6))
            try:
                conn.execute("INSERT INTO access_codes (code) VALUES (?)", (code,))
                codes.append(code)
            except sqlite3.IntegrityError:
                pass
        conn.commit()
    return codes


# ---------- Telegram API ----------
def telegram_request(method, payload=None):
    if not BOT_TOKEN:
        return None
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
            json=payload or {},
            timeout=15
        )
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        print(f"Telegram error: {e}")
        return None


def set_webhook():
    if not BOT_TOKEN:
        print("BOT_TOKEN не задан")
        return
    url = f"{WEBAPP_URL}/telegram/webhook"
    telegram_request("setWebhook", {"url": url, "allowed_updates": ["message"]})


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    telegram_request("sendMessage", payload)


def extract_user_from_init_data(init_data):
    """Возвращает (telegram_id, username, first_name) или (None, ...)."""
    try:
        from urllib.parse import parse_qs
        parsed = parse_qs(init_data)
        user_json = parsed.get("user", ["{}"])[0]
        user = json.loads(user_json)
        return (
            user.get("id"),
            user.get("username", "нет_юзернейма"),
            user.get("first_name", "Пользователь")
        )
    except Exception:
        return None, "нет_юзернейма", "Пользователь"


# ---------- Эндпоинты ----------
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.post("/api/verify_code")
def verify_code():
    """Проверяет одноразовый код и открывает доступ пользователю."""
    data = request.get_json(silent=True) or {}
    code = (data.get("code") or "").strip()
print(f"DEBUG verify_code: received code={code!r}, telegram_id={telegram_id}")
    init_data = data.get("initData", "")
    telegram_id, _, _ = extract_user_from_init_data(init_data)

    if not telegram_id:
        return jsonify({"error": "Ошибка авторизации"}), 401
    if not code:
        return jsonify({"error": "Введите код"}), 400

    with get_db() as conn:
        row = conn.execute("SELECT is_used FROM access_codes WHERE code = ?", (code,)).fetchone()
        if not row:
with get_db() as conn:
    all_codes = [r["code"] for r in conn.execute("SELECT code FROM access_codes").fetchall()]
print(f"DEBUG verify_code: codes in DB={all_codes}")
            return jsonify({"error": "Неверный код"}), 404
        if row["is_used"]:
            return jsonify({"error": "Этот код уже использован"}), 400

        conn.execute(
            "UPDATE access_codes SET is_used = 1, used_by = ? WHERE code = ?",
            (telegram_id, code)
        )
        conn.execute(
            "INSERT OR IGNORE INTO allowed_users (telegram_id) VALUES (?)",
            (telegram_id,)
        )
        conn.commit()

    return jsonify({"success": True})


@app.get("/api/chests")
def get_chests():
    """Возвращает сундуки для текущего пользователя (по initData)."""
    init_data = request.args.get("initData", "")
    telegram_id, _, _ = extract_user_from_init_data(init_data)

    if not telegram_id:
        return jsonify({"error": "Не удалось определить пользователя"}), 401

    # Проверка блокировки и доступа
    with get_db() as conn:
        user = conn.execute(
            "SELECT is_blocked, has_opened FROM users WHERE telegram_id = ?",
            (telegram_id,)
        ).fetchone()
        if user and user["is_blocked"]:
            return jsonify({"error": "Вы заблокированы"}), 403

        allowed = conn.execute(
            "SELECT 1 FROM allowed_users WHERE telegram_id = ?",
            (telegram_id,)
        ).fetchone()
        if not allowed:
            return jsonify({"error": "Введите код доступа"}), 403

    generate_chests_for_user(telegram_id)

    with get_db() as conn:
        rows = conn.execute(
            "SELECT chest_number, prize, is_opened FROM user_chests WHERE telegram_id = ? ORDER BY chest_number",
            (telegram_id,)
        ).fetchall()

    chests = []
    for row in rows:
        chests.append({
            "number": row["chest_number"],
            "is_opened": bool(row["is_opened"]),
            "prize": row["prize"] if row["is_opened"] else None
        })
    return jsonify(chests)


@app.post("/api/open_chest")
def open_chest():
    """Открывает выбранный сундук, если пользователь ещё не открывал."""
    data = request.get_json(silent=True) or {}
    init_data = data.get("initData", "")
    chest_number = data.get("chest_number")

    telegram_id, username, first_name = extract_user_from_init_data(init_data)

    if not telegram_id or not chest_number:
        return jsonify({"error": "Неверные данные"}), 400

    with get_db() as conn:
        user = conn.execute(
            "SELECT is_blocked, has_opened FROM users WHERE telegram_id = ?",
            (telegram_id,)
        ).fetchone()
        if user and user["is_blocked"]:
            return jsonify({"error": "Вы заблокированы"}), 403

        allowed = conn.execute(
            "SELECT 1 FROM allowed_users WHERE telegram_id = ?",
            (telegram_id,)
        ).fetchone()
        if not allowed:
            return jsonify({"error": "Введите код доступа"}), 403

        already = conn.execute(
            "SELECT chest_number FROM user_chests WHERE telegram_id = ? AND is_opened = 1",
            (telegram_id,)
        ).fetchone()
        if already:
            return jsonify({"error": "Вы уже открыли сундук"}), 400

        conn.execute(
            "UPDATE user_chests SET is_opened = 1 WHERE telegram_id = ? AND chest_number = ?",
            (telegram_id, chest_number)
        )
        conn.execute(
            "INSERT INTO users (telegram_id, username, first_name, has_opened) VALUES (?, ?, ?, 1) "
            "ON CONFLICT(telegram_id) DO UPDATE SET has_opened = 1, username = excluded.username, first_name = excluded.first_name",
            (telegram_id, username, first_name)
        )
        conn.commit()

        row = conn.execute(
            "SELECT prize FROM user_chests WHERE telegram_id = ? AND chest_number = ?",
            (telegram_id, chest_number)
        ).fetchone()
        prize = row["prize"] if row else "неизвестный приз"

    if ADMIN_ID:
        send_message(
            ADMIN_ID,
            f"🎁 {first_name} (@{username}, ID: {telegram_id}) открыл сундук №{chest_number} и выиграл: {prize}"
        )

    return jsonify({"prize": prize})


# ---------- Webhook и админ-команды ----------
@app.post("/telegram/webhook")
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    message = update.get("message") or {}
    text = message.get("text", "")
    chat = message.get("chat") or {}
    user = message.get("from") or {}

    if not chat.get("id"):
        return jsonify({"ok": True})

    chat_id = chat["id"]
    telegram_id = user.get("id")

    # /start
    if text == "/start":
        send_message(
            chat_id,
            f"Привет, {user.get('first_name', '')}!\n\n"
            "Открой игру и выбери один из 25 сундуков.\n"
            "Если у тебя ещё нет доступа — введи одноразовый код в приложении.",
            reply_markup={
                "keyboard": [[{"text": "🎁 Открыть сундуки", "web_app": {"url": WEBAPP_URL}}]],
                "resize_keyboard": True
            }
        )
        return jsonify({"ok": True})

    # Только для админа
    if telegram_id != ADMIN_ID:
        return jsonify({"ok": True})

    if text.startswith("/gencodes"):
        parts = text.split()
        amount = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 5
        codes = generate_access_codes(amount)
        if codes:
            send_message(chat_id, "Сгенерированы коды доступа:\n" + "\n".join(codes))
        else:
            send_message(chat_id, "Не удалось сгенерировать коды (возможно, совпадение). Попробуй ещё раз.")

    elif text.startswith("/allow"):
        parts = text.split()
        if len(parts) == 2:
            try:
                target = int(parts[1])
                with get_db() as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO allowed_users (telegram_id) VALUES (?)",
                        (target,)
                    )
                    conn.commit()
                send_message(chat_id, f"Пользователь {target} получил доступ.")
            except ValueError:
                send_message(chat_id, "Неверный ID.")
        else:
            send_message(chat_id, "Использование: /allow <telegram_id>")

    elif text.startswith("/block"):
        parts = text.split()
        if len(parts) == 2:
            try:
                target = int(parts[1])
                with get_db() as conn:
                    conn.execute(
                        "INSERT INTO users (telegram_id, is_blocked) VALUES (?, 1) "
                        "ON CONFLICT(telegram_id) DO UPDATE SET is_blocked = 1",
                        (target,)
                    )
                    conn.commit()
                send_message(chat_id, f"Пользователь {target} заблокирован.")
            except ValueError:
                send_message(chat_id, "Неверный ID.")
        else:
            send_message(chat_id, "Использование: /block <telegram_id>")

    elif text.startswith("/unblock"):
        parts = text.split()
        if len(parts) == 2:
            try:
                target = int(parts[1])
                with get_db() as conn:
                    conn.execute("UPDATE users SET is_blocked = 0 WHERE telegram_id = ?", (target,))
                    conn.commit()
                send_message(chat_id, f"Пользователь {target} разблокирован.")
            except ValueError:
                send_message(chat_id, "Неверный ID.")
        else:
            send_message(chat_id, "Использование: /unblock <telegram_id>")

    elif text == "/stats":
        with get_db() as conn:
            rows = conn.execute(
                "SELECT telegram_id, chest_number, prize FROM user_chests WHERE is_opened = 1 ORDER BY telegram_id"
            ).fetchall()
        if not rows:
            send_message(chat_id, "Пока никто не открыл сундук.")
        else:
            lines = ["📊 Открытые сундуки:"]
            for r in rows:
                lines.append(f"ID {r['telegram_id']} → сундук {r['chest_number']}: {r['prize']}")
            send_message(chat_id, "\n".join(lines))

    return jsonify({"ok": True})


# ---------- Самопинг против сна на Render ----------
def self_ping_loop():
    """Каждые 10 минут дергает /health, чтобы Render не усыплял сервис."""
    if not WEBAPP_URL:
        return
    time.sleep(30)
    while True:
        try:
            requests.get(f"{WEBAPP_URL}/health", timeout=10)
        except Exception:
            pass
        time.sleep(600)  # 10 минут


init_db()
set_webhook()

# Запускаем самопинг в фоне (только в продакшене, когда есть WEBAPP_URL)
if os.getenv("PORT"):
    threading.Thread(target=self_ping_loop, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)))