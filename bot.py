# bot.py
import os
import sqlite3
import time
from datetime import datetime, timedelta
import telebot
from telebot import types

# -----------------------------
# CONFIG - կարգավորիր այստեղ
# -----------------------------
TOKEN = "7518383186:AAE3x3R4rQqEVYIOQh-i8Vzj5RfzKPHRwuQ"   # <-- եթե ուզում ես, փոխի այս տողը
ADMIN_IDS = [7671574931]  # <-- Փոխիր այս թվը քո Telegram ID-ով (կամ ավելացրու ադմիններ)
USDT_ADDRESS = "TJu2Dsrv4FA1cV4yUWTzbyFUqxX5hoHkec"
DASH_ADDRESS = "XkVBe3LuCe5vHDiAAc3jC494RykWSsueXn"
SUPPORT_USERNAME = "CryiptoEarnOficiall_support"  # without @

MIN_DEPOSIT = 10.0
DURATION_DAYS = 40
# referral tiers: (min_incl, max_incl, percent)
REFERRAL_TIERS = [
    (1, 5, 3),
    (10, 50, 8),
    (100, 500, 17),
    (1000, 1500, 26),
]

# -----------------------------
# Boilerplate
# -----------------------------
bot = telebot.TeleBot(TOKEN)

DB_PATH = os.path.join(os.path.dirname(__file__), "data.db")

def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    db = get_db()
    cur = db.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        telegram_id TEXT PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        referrer TEXT,
        created_at INTEGER
    );
    CREATE TABLE IF NOT EXISTS deposits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_id TEXT,
        amount REAL,
        currency TEXT,
        recipient TEXT,
        tx_info TEXT,
        start_at INTEGER,
        duration_days INTEGER,
        returned_amount REAL,
        status TEXT DEFAULT 'pending'  /* pending, confirmed */
    );
    CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_id TEXT,
        deposit_id INTEGER,
        requested_at INTEGER,
        approved INTEGER DEFAULT 0,
        approved_at INTEGER
    );
    """)
    db.commit()
    db.close()

init_db()

# In-memory state to manage simple flows (MVP)
pending_actions = {}  # telegram_id -> {"action": "deposit_amount"/"deposit_tx", ...}

# -----------------------------
# Helpers
# -----------------------------
def now_ts():
    return int(time.time())

def human_date(ts):
    return datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

def calculate_return(amount):
    # Project rule: return 3x in 40 days (as asked)
    return round(amount * 3.0, 2)

def referral_percent_by_count(n):
    for lo, hi, pct in REFERRAL_TIERS:
        if lo <= n <= hi:
            return pct
    return 0

def count_active_referrals(referrer_id):
    """Count number of referred users who made >=1 confirmed deposit."""
    db = get_db()
    cur = db.cursor()
    cur.execute("""
      SELECT COUNT(DISTINCT u.telegram_id) as cnt
      FROM users u
      JOIN deposits d ON d.telegram_id = u.telegram_id
      WHERE u.referrer = ? AND d.status = 'confirmed'
    """, (str(referrer_id),))
    row = cur.fetchone()
    db.close()
    return row["cnt"] if row else 0

# -----------------------------
# Command handlers
# -----------------------------
@bot.message_handler(commands=['start'])
def cmd_start(m):
    db = get_db()
    cur = db.cursor()

    args = m.text.strip().split()
    ref = None
    # If user started with /start <ref>
    if len(args) >= 2:
        ref = args[1]

    # register user if not exists
    cur.execute("INSERT OR IGNORE INTO users (telegram_id, username, first_name, referrer, created_at) VALUES (?, ?, ?, ?, ?)",
                (str(m.from_user.id), m.from_user.username or "", m.from_user.first_name or "", ref or "", now_ts()))
    db.commit()
    db.close()

    kb = types.ReplyKeyboardMarkup(row_width=2, resize_keyboard=True)
    kb.add("🏦 Wallet", "👥 Friends", "🏠 Home", "☰ More")
    txt = (
        "👋 Welcome to *CryiptoEarn | APP 💰*\n\n"
        f"Min deposit: *${MIN_DEPOSIT}* — Duration: *{DURATION_DAYS} days*\n"
        "Use the buttons below or commands:\n"
        "/deposit /withdraw /balance /referral\n\n"
        f"For support contact: @{SUPPORT_USERNAME}"
    )
    bot.send_message(m.chat.id, txt, parse_mode="Markdown", reply_markup=kb)

@bot.message_handler(func=lambda msg: msg.text == "🏠 Home")
def menu_home(m):
    bot.send_message(m.chat.id, "🏠 Home — use /deposit to invest, /balance to see your investment.")

@bot.message_handler(func=lambda msg: msg.text == "🏦 Wallet")
def menu_wallet(m):
    txt = f"Wallet addresses:\n\nUSDT (TRC-20): `{USDT_ADDRESS}`\nDash: `{DASH_ADDRESS}`\n\nMinimum deposit: ${MIN_DEPOSIT}\nSend EXACT amount and then notify via /paid"
    bot.send_message(m.chat.id, txt, parse_mode="Markdown")

@bot.message_handler(func=lambda msg: msg.text == "👥 Friends")
def menu_friends(m):
    user_id = str(m.from_user.id)
    cnt = count_active_referrals(user_id)
    pct = referral_percent_by_count(cnt)
    bot.send_message(m.chat.id, f"👥 You have *{cnt}* active referred friends.\nReferral bonus tier: *{pct}%*", parse_mode="Markdown")

@bot.message_handler(func=lambda msg: msg.text == "☰ More")
def menu_more(m):
    txt = "More:\n/earnmore — social bonuses\n/support — contact support"
    bot.send_message(m.chat.id, txt)

@bot.message_handler(commands=['deposit'])
def cmd_deposit(m):
    user = m.from_user
    pending_actions[str(user.id)] = {"action": "awaiting_amount"}
    bot.send_message(m.chat.id, "Enter the amount in USD you want to deposit (minimum ${}):".format(MIN_DEPOSIT))

@bot.message_handler(commands=['paid'])
def cmd_paid(m):
    """User reports they paid; we ask for TX details or screenshot text"""
    pending_actions[str(m.from_user.id)] = {"action": "awaiting_tx"}
    bot.send_message(m.chat.id, "Send the transaction ID or screenshot text here (we keep this as evidence).")

@bot.message_handler(commands=['balance'])
def cmd_balance(m):
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT amount, returned_amount, start_at, duration_days, status FROM deposits WHERE telegram_id=? ORDER BY id DESC LIMIT 1", (str(m.from_user.id),))
    r = cur.fetchone()
    db.close()
    if not r:
        bot.send_message(m.chat.id, "You have no deposits yet. Use /deposit to invest.")
        return
    amount = r["amount"]
    returned = r["returned_amount"]
    start_at = r["start_at"]
    duration = r["duration_days"]
    status = r["status"]
    days_passed = (now_ts() - start_at) // 86400
    days_left = max(0, duration - days_passed)
    bot.send_message(m.chat.id,
        f"💰 Investment: ${amount}\nTotal return: ${returned}\nStatus: {status}\nDays remaining: {days_left}/{duration}"
    )

@bot.message_handler(commands=['withdraw'])
def cmd_withdraw(m):
    # allow request only if last deposit ended
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT id, start_at, duration_days, withdrawn, returned_amount FROM deposits WHERE telegram_id=? AND status='confirmed' ORDER BY id DESC LIMIT 1", (str(m.from_user.id),))
    r = cur.fetchone()
    if not r:
        bot.send_message(m.chat.id, "No confirmed deposit found. Withdrawals require a completed deposit.")
        db.close()
        return
    deposit_id = r["id"]
    start_at = r["start_at"]
    duration = r["duration_days"]
    days_passed = (now_ts() - start_at) // 86400
    if days_passed < duration:
        bot.send_message(m.chat.id, f"Withdrawals are locked until the period ends. Days left: {duration - days_passed}")
        db.close()
        return
    # create withdrawal request
    cur.execute("INSERT INTO withdrawals (telegram_id, deposit_id, requested_at, approved) VALUES (?, ?, ?, 0)", (str(m.from_user.id), deposit_id, now_ts()))
    db.commit()
    db.close()
    bot.send_message(m.chat.id, f"✅ Withdraw request created. Support will confirm and process the payment. Contact @{SUPPORT_USERNAME}")

# Admin commands (simple)
def is_admin(user_id):
    return int(user_id) in ADMIN_IDS

@bot.message_handler(commands=['admin_pending_deposits'])
def admin_pending_deposits(m):
    if not is_admin(m.from_user.id):
        bot.reply_to(m, "Unauthorized")
        return
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT id, telegram_id, amount, currency, recipient, tx_info, start_at FROM deposits WHERE status='pending' ORDER BY id DESC")
    rows = cur.fetchall()
    db.close()
    if not rows:
        bot.send_message(m.chat.id, "No pending deposits.")
        return
    txt = "Pending deposits:\n"
    for r in rows:
        txt += f"ID:{r['id']} user:{r['telegram_id']} ${r['amount']} {r['currency']} recipient:{r['recipient']} tx:{r['tx_info'] or '-'} start:{human_date(r['start_at'])}\n"
    bot.send_message(m.chat.id, txt)

@bot.message_handler(commands=['admin_confirm_deposit'])
def admin_confirm_deposit(m):
    if not is_admin(m.from_user.id):
        bot.reply_to(m, "Unauthorized")
        return
    parts = m.text.split()
    if len(parts) < 2:
        bot.reply_to(m, "Usage: /admin_confirm_deposit <deposit_id>")
        return
    try:
        did = int(parts[1])
    except:
        bot.reply_to(m, "Invalid id")
        return
    db = get_db()
    cur = db.cursor()
    cur.execute("UPDATE deposits SET status='confirmed' WHERE id=?", (did,))
    db.commit()
    # notify user
    cur.execute("SELECT telegram_id FROM deposits WHERE id=?", (did,))
    r = cur.fetchone()
    db.close()
    if r:
        try:
            bot.send_message(int(r["telegram_id"]), f"✅ Your deposit (ID {did}) has been confirmed by admin. Your earnings countdown started.")
        except Exception as e:
            print("notify user failed:", e)
    bot.reply_to(m, f"Deposit {did} marked confirmed.")

@bot.message_handler(commands=['admin_pending_withdrawals'])
def admin_pending_withdrawals(m):
    if not is_admin(m.from_user.id):
        bot.reply_to(m, "Unauthorized")
        return
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT id, telegram_id, deposit_id, requested_at FROM withdrawals WHERE approved=0 ORDER BY requested_at DESC")
    rows = cur.fetchall()
    db.close()
    if not rows:
        bot.send_message(m.chat.id, "No pending withdrawals.")
        return
    txt = "Pending withdrawals:\n"
    for r in rows:
        txt += f"ID:{r['id']} user:{r['telegram_id']} deposit_id:{r['deposit_id']} at:{human_date(r['requested_at'])}\n"
    bot.send_message(m.chat.id, txt)

@bot.message_handler(commands=['admin_approve_withdraw'])
def admin_approve_withdraw(m):
    if not is_admin(m.from_user.id):
        bot.reply_to(m, "Unauthorized")
        return
    parts = m.text.split()
    if len(parts) < 2:
        bot.reply_to(m, "Usage: /admin_approve_withdraw <withdraw_id>")
        return
    try:
        wid = int(parts[1])
    except:
        bot.reply_to(m, "Invalid id")
        return
    db = get_db()
    cur = db.cursor()
    now = now_ts()
    cur.execute("UPDATE withdrawals SET approved=1, approved_at=? WHERE id=?", (now, wid))
    db.commit()
    # Notify user
    cur.execute("SELECT telegram_id, deposit_id FROM withdrawals WHERE id=?", (wid,))
    row = cur.fetchone()
    db.close()
    if row:
        try:
            bot.send_message(int(row["telegram_id"]), f"✅ Your withdraw request (ID {wid}) has been approved by admin. Please wait while support processes the transfer.")
        except Exception as e:
            print("notify withdraw user failed:", e)
    bot.reply_to(m, f"Withdraw {wid} approved.")

# -----------------------------
# Message handler for flows
# -----------------------------
@bot.message_handler(func=lambda m: True)
def catch_all(m):
    user_id = str(m.from_user.id)
    text = (m.text or "").strip()

    state = pending_actions.get(user_id)
    if state:
        action = state.get("action")
        if action == "awaiting_amount":
            # validate numeric
            try:
                amt = float(text)
            except:
                bot.send_message(m.chat.id, "Please enter a numeric amount (e.g. 100). Try /deposit again.")
                pending_actions.pop(user_id, None)
                return
            if amt < MIN_DEPOSIT:
                bot.send_message(m.chat.id, f"Minimum deposit is ${MIN_DEPOSIT}. Try again with a larger amount.")
                pending_actions.pop(user_id, None)
                return
            # save temp deposit info and ask currency
            pending_actions[user_id] = {"action": "awaiting_currency", "amount": amt}
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("USDT (TRC-20)", callback_data="pay_usdt"))
            markup.add(types.InlineKeyboardButton("Dash", callback_data="pay_dash"))
            bot.send_message(m.chat.id, f"Amount: ${amt:.2f}\nChoose payment currency:", reply_markup=markup)
            return

        if action == "awaiting_tx":
            # Save tx info into latest pending deposit (if any)
            tx_text = text
            # find latest pending deposit for this user
            db = get_db()
            cur = db.cursor()
            cur.execute("SELECT id FROM deposits WHERE telegram_id=? AND status='pending' ORDER BY id DESC LIMIT 1", (user_id,))
            r = cur.fetchone()
            if not r:
                bot.send_message(m.chat.id, "No pending deposit record found. If you just paid, first use /deposit and follow instructions.")
                pending_actions.pop(user_id, None)
                db.close()
                return
            deposit_id = r["id"]
            cur.execute("UPDATE deposits SET tx_info=? WHERE id=?", (tx_text, deposit_id))
            db.commit()
            db.close()
            bot.send_message(m.chat.id, "Thanks — payment info saved and marked pending. Support will confirm after review.")
            pending_actions.pop(user_id, None)
            return

    # fallback for unknown messages
    if text.lower() in ("hi","hello","hey"):
        bot.send_message(m.chat.id, "Hi! Use /start to open the app menu.")
        return

    bot.send_message(m.chat.id, "Unknown command. Use /start or buttons to navigate.")

# -----------------------------
# Callback query handler for inline buttons
# -----------------------------
@bot.callback_query_handler(func=lambda call: True)
def callback_query(call):
    user_id = str(call.from_user.id)
    data = call.data
    if data == "pay_usdt" or data == "pay_dash":
        info = pending_actions.get(user_id)
        if not info or info.get("action") != "awaiting_currency":
            bot.answer_callback_query(call.id, "No pending deposit found. Start with /deposit")
            return
        amt = info.get("amount")
        currency = "USDT" if data == "pay_usdt" else "DASH"
        recipient = USDT_ADDRESS if currency == "USDT" else DASH_ADDRESS
        returned = calculate_return(amt)
        start_at = now_ts()
        db = get_db()
        cur = db.cursor()
        # create deposit record (pending) 
        cur.execute("INSERT INTO deposits (telegram_id, amount, currency, recipient, start_at, duration_days, returned_amount, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')",
                    (user_id, amt, currency, recipient, start_at, DURATION_DAYS, returned))
        db.commit()
        deposit_id = cur.lastrowid
        db.close()
        pending_actions.pop(user_id, None)
        # reply with instructions
        text = (f"Deposit record created (ID {deposit_id}).\n\n"
                f"Send EXACTLY ${amt:.2f} worth to the address below using {currency}:\n\n"
                f"`{recipient}`\n\n"
                f"After sending, send /paid and paste the TX id or a screenshot text so support can verify.\n\n"
                f"Total return after {DURATION_DAYS} days: ${returned:.2f}")
        bot.send_message(call.message.chat.id, text, parse_mode="Markdown")
        bot.answer_callback_query(call.id, "Deposit created — follow instructions.")
        # Optionally notify admin
        for aid in ADMIN_IDS:
            try:
                bot.send_message(aid, f"New pending deposit: ID {deposit_id} user {user_id} ${amt} {currency}")
            except:
                pass
        return

# -----------------------------
# Start polling
# -----------------------------
if __name__ == '__main__':
    print("Bot starting...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)
