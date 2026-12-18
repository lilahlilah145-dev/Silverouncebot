import os
import re
import logging
import sqlite3
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

# AFG SILVER BOT — no settlement module by design.
# Python 3.10+ | python-telegram-bot 21.10

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or 0)
DB_PATH = os.getenv("DB_PATH", "afg_silver.sqlite3")
MARGIN_PER_OZ = Decimal("5")
COMMISSION_PER_OZ = Decimal("0.05")
PRICE_BAND = Decimal("0.50")
ORDER_TTL = 60

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("afg-silver")

RULES = {
"ps": """📜 د AFG SILVER BOT اصول
۱) دا د سپینو زرو د بیې پر بنسټ د ګټې/تاوان حسابداري ده؛ فزیکي سپین زر نه انتقالېږي.
۲) مظنه یوازې اډمین ثبتوي.
۳) د هر اونس د هرې پرانیستې معاملې لپاره ۵ ډالر مارجین لازم دی.
۴) کمېشن د هر اونس لپاره ۰٫۰۵ ډالر د پرانیستلو او ۰٫۰۵ ډالر د تړلو پر وخت دی.
۵) د مارجین کمښت د مارجین کال سبب کېدای شي؛ اډمین کولای شي معامله وتړي.
۶) امر باید د وروستۍ مظنې له قیمت څخه د ۰٫۵۰ ډالرو دننه وي.
۷) د بازار د بیې د بدلون خطر د ګډونوال پر غاړه دی.
۸) د محاسبوي تېروتنې یا تخنیکي ستونزې راپور اډمین ته ورکولای شئ.
۹) د حقیقي پیسو انتقال یا ساتنه د ربات له خوا نه کېږي؛ حساب باید د اډمین له خوا تایید شي.
۱۰) تر ثبت‌نام او اډمین تایید مخکې معامله نه شي کېدای.""",
"fa": """📜 قوانین AFG SILVER BOT
۱) این سیستم حسابداری سود و زیان بر اساس قیمت نقره است؛ نقره فزیکی انتقال نمی‌شود.
۲) قیمت مرجع را فقط ادمین ثبت می‌کند.
۳) مارجین هر اونس برای هر معامله باز ۵ دالر است.
۴) کمیشن هر اونس هنگام بازکردن ۰٫۰۵ و هنگام بستن ۰٫۰۵ دالر است.
۵) کمبود مارجین می‌تواند اخطار مارجین ایجاد کند؛ ادمین می‌تواند معامله را ببندد.
۶) قیمت سفارش باید در محدوده ۰٫۵۰ دالر قیمت مرجع باشد.
۷) خطر تغییر قیمت بر عهده معامله‌گر است.
۸) خطای محاسباتی یا تخنیکی را به ادمین گزارش دهید.
۹) ربات پول واقعی را انتقال یا نگهداری نمی‌کند؛ حساب توسط ادمین تایید می‌شود.
۱۰) معامله پیش از ثبت‌نام و تایید ادمین مجاز نیست.""",
"en": """📜 AFG SILVER BOT Rules
1) This is silver-price-based P/L accounting; no physical silver is transferred.
2) Only the admin sets the reference price.
3) Margin is USD 5 per ounce for each open position.
4) Commission is USD 0.05/oz on opening and USD 0.05/oz on closing.
5) Insufficient margin may trigger a margin call; the admin may close a position.
6) Orders must be within USD 0.50 of the latest reference price.
7) Traders bear market price risk.
8) Report calculation or technical errors to the admin.
9) The bot does not hold or transfer real money; accounts are approved by the admin.
10) Trading requires registration and admin approval."""
}

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def D(v):
    return Decimal(str(v))

@contextmanager
def connect():
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=20000")
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def init_db():
    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT DEFAULT '',
          phone TEXT DEFAULT '', country TEXT DEFAULT '', lang TEXT DEFAULT 'ps',
          rules_ok INTEGER DEFAULT 0, approved INTEGER DEFAULT 0,
          status TEXT DEFAULT 'new', created_at TEXT, approved_at TEXT
        );
        CREATE TABLE IF NOT EXISTS prices(
          id INTEGER PRIMARY KEY AUTOINCREMENT, price TEXT, admin_id INTEGER, created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS ledger(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount TEXT,
          kind TEXT, note TEXT, created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS orders(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, side TEXT,
          ounces TEXT, price TEXT, status TEXT DEFAULT 'pending',
          chat_id INTEGER, message_id INTEGER, created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS positions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER,
          buyer_id INTEGER, seller_id INTEGER, ounces TEXT, open_price TEXT,
          margin_each TEXT, open_commission_each TEXT, status TEXT DEFAULT 'open',
          close_price TEXT, buyer_pnl TEXT, seller_pnl TEXT,
          close_commission_each TEXT, opened_at TEXT, closed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS audit(
          id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER,
          action TEXT, details TEXT, created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);
        CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
        """)
        c.commit()

def audit(uid, action, details=""):
    with connect() as c:
        c.execute("INSERT INTO audit(actor_id,action,details,created_at) VALUES(?,?,?,?)",
                  (uid, action, details, now()))

def user(uid):
    with connect() as c:
        return c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()

def admin(uid):
    return ADMIN_ID != 0 and uid == ADMIN_ID

def latest_price():
    with connect() as c:
        r = c.execute("SELECT price FROM prices ORDER BY id DESC LIMIT 1").fetchone()
        return D(r["price"]) if r else None

def ledger_balance(uid):
    with connect() as c:
        rows = c.execute("SELECT amount FROM ledger WHERE user_id=?", (uid,)).fetchall()
    return sum((D(x["amount"]) for x in rows), D("0"))

def available_balance(uid):
    with connect() as c:
        rows = c.execute("""SELECT margin_each,ounces FROM positions
                            WHERE status='open' AND (buyer_id=? OR seller_id=?)""", (uid, uid)).fetchall()
    locked = sum((D(x["margin_each"]) * D(x["ounces"]) for x in rows), D("0"))
    return ledger_balance(uid) - locked

def add_ledger(uid, amount, kind, note):
    with connect() as c:
        c.execute("INSERT INTO ledger(user_id,amount,kind,note,created_at) VALUES(?,?,?,?,?)",
                  (uid, str(amount), kind, note, now()))

def lang(uid):
    u = user(uid)
    return u["lang"] if u else "ps"

def kb(uid):
    L = lang(uid)
    if L == "fa":
        rows = [["🥈 قیمت نقره", "📜 قوانین"], ["📝 ثبت‌نام", "👤 حساب من"], ["🌐 زبان"]]
        if admin(uid): rows.append(["⚙️ پنل ادمین"])
    elif L == "en":
        rows = [["🥈 Silver price", "📜 Rules"], ["📝 Register", "👤 My account"], ["🌐 Language"]]
        if admin(uid): rows.append(["⚙️ Admin panel"])
    else:
        rows = [["🥈 د سپینو زرو بیه", "📜 د معاملاتو اصول"], ["📝 ثبت‌نام", "👤 زما حساب"], ["🌐 ژبه"]]
        if admin(uid): rows.append(["⚙️ د اډمین پینل"])
    return ReplyKeyboardMarkup([[KeyboardButton(x) for x in row] for row in rows], resize_keyboard=True)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    with connect() as c:
        c.execute("""INSERT OR IGNORE INTO users(user_id,username,full_name,created_at)
                     VALUES(?,?,?,?)""", (u.id, u.username or "", u.full_name or "", now()))
    await update.message.reply_text("🥈 AFG SILVER BOT\nژبه انتخاب کړئ / زبان / Language",
        reply_markup=ReplyKeyboardMarkup([["پښتو", "فارسی", "English"]], resize_keyboard=True))

async def set_lang(update, L):
    with connect() as c:
        c.execute("UPDATE users SET lang=? WHERE user_id=?", (L, update.effective_user.id))
    await update.message.reply_text("ژبه وټاکل شوه.", reply_markup=kb(update.effective_user.id))

async def rules(update, context):
    L = lang(update.effective_user.id)
    agree = {"ps":"✅ منم", "fa":"✅ قبول دارم", "en":"✅ I agree"}[L]
    await update.message.reply_text(RULES[L], reply_markup=ReplyKeyboardMarkup([[agree]], resize_keyboard=True))

async def register(update, context):
    u = user(update.effective_user.id)
    if not u or not u["rules_ok"]:
        await rules(update, context)
        return
    context.user_data["reg_step"] = "name"
    await update.message.reply_text("بشپړ نوم ولیکئ:")

async def profile(update, context):
    uid = update.effective_user.id
    u = user(uid)
    if not u:
        await update.message.reply_text("لومړی /start وکړئ."); return
    bal = ledger_balance(uid)
    avail = available_balance(uid)
    state = "تأیید شوی" if u["approved"] else ("رد شوی" if u["status"]=="rejected" else "د تأیید په تمه")
    await update.message.reply_text(
        f"👤 {u['full_name'] or '—'}\nID: {uid}\nحالت: {state}\n"
        f"حساب: ${bal:.2f}\nبلاک شوی مارجین: ${bal-avail:.2f}\nشته حساب: ${avail:.2f}"
    )

async def price_cmd(update, context):
    p = latest_price()
    await update.message.reply_text(f"🥈 وروستۍ مظنه: ${p}" if p is not None else "مظنه لا نه ده ثبت شوې.")

async def admin_help(update, context):
    if not admin(update.effective_user.id): return
    await update.message.reply_text(
        "⚙️ اډمین کمانډونه:\n"
        "/setprice 32.50\n/pending\n/approve USER_ID\n/reject USER_ID\n"
        "/credit USER_ID AMOUNT\n/debit USER_ID AMOUNT\n/balance USER_ID\n"
        "/users\n/orders\n/positions\n/close POSITION_ID [PRICE]\n"
        "/margincheck\n/ban USER_ID\n/unban USER_ID"
    )

async def setprice(update, context):
    if not admin(update.effective_user.id): return
    try:
        p = D(context.args[0])
        if p <= 0: raise ValueError()
    except Exception:
        await update.message.reply_text("کارونه: /setprice 32.50"); return
    with connect() as c:
        c.execute("INSERT INTO prices(price,admin_id,created_at) VALUES(?,?,?)",
                  (str(p), update.effective_user.id, now()))
    audit(update.effective_user.id, "setprice", str(p))
    await update.message.reply_text(f"✅ مظنه ثبت شوه: ${p}")

async def pending(update, context):
    if not admin(update.effective_user.id): return
    with connect() as c:
        rows = c.execute("SELECT user_id,full_name,phone,country FROM users WHERE status IN ('new','pending')").fetchall()
    await update.message.reply_text("\n".join(
        f"{r['user_id']} | {r['full_name']} | {r['phone']} | {r['country']}\n/approve {r['user_id']}"
        for r in rows) or "نوي ثبت‌نامونه نشته.")

async def approve(update, context):
    if not admin(update.effective_user.id): return
    try: uid = int(context.args[0])
    except Exception:
        await update.message.reply_text("/approve USER_ID"); return
    with connect() as c:
        cur = c.execute("UPDATE users SET approved=1,status='approved',approved_at=? WHERE user_id=? AND rules_ok=1",
                        (now(), uid))
    audit(update.effective_user.id, "approve", str(uid))
    await update.message.reply_text("د اصولو منل شوي کارن حساب تأیید شو." if cur.rowcount else "کارن نشته یا اصول یې نه دي منلي.")
    try: await context.bot.send_message(uid, "✅ ستاسو حساب تأیید شو.")
    except Exception: pass

async def reject(update, context):
    if not admin(update.effective_user.id): return
    try: uid = int(context.args[0])
    except Exception:
        await update.message.reply_text("/reject USER_ID"); return
    with connect() as c:
        c.execute("UPDATE users SET approved=0,status='rejected' WHERE user_id=?", (uid,))
    audit(update.effective_user.id, "reject", str(uid))
    await update.message.reply_text("غوښتنه رد شوه.")

async def adjust(update, context, sign):
    if not admin(update.effective_user.id): return
    try:
        uid, amount = int(context.args[0]), D(context.args[1])
        if amount <= 0: raise ValueError()
    except Exception:
        await update.message.reply_text("کارونه: /credit USER_ID AMOUNT یا /debit USER_ID AMOUNT"); return
    value = amount if sign > 0 else -amount
    if sign < 0 and available_balance(uid) < amount:
        await update.message.reply_text("❌ د کارن شته حساب د دې کسر لپاره کافي نه دی."); return
    add_ledger(uid, value, "admin_credit" if sign > 0 else "admin_debit", "Admin manual adjustment")
    audit(update.effective_user.id, "balance_adjustment", f"{uid}:{value}")
    await update.message.reply_text(f"حساب تعدیل شو. نوی حساب: ${ledger_balance(uid):.2f}")

async def balance_cmd(update, context):
    if not admin(update.effective_user.id): return
    try: uid = int(context.args[0])
    except Exception:
        await update.message.reply_text("/balance USER_ID"); return
    await update.message.reply_text(f"User {uid}: ledger ${ledger_balance(uid):.2f}; available ${available_balance(uid):.2f}")

async def users_cmd(update, context):
    if not admin(update.effective_user.id): return
    with connect() as c:
        rows = c.execute("SELECT status,COUNT(*) n FROM users GROUP BY status").fetchall()
    await update.message.reply_text(" | ".join(f"{r['status']}: {r['n']}" for r in rows) or "No users")

async def orders_cmd(update, context):
    if not admin(update.effective_user.id): return
    with connect() as c:
        rows = c.execute("SELECT id,user_id,side,ounces,price,status FROM orders ORDER BY id DESC LIMIT 25").fetchall()
    await update.message.reply_text("\n".join(
        f"#{r['id']} user={r['user_id']} {r['side']} {r['ounces']}oz @${r['price']} [{r['status']}]"
        for r in rows) or "امر نشته.")

async def positions_cmd(update, context):
    if not admin(update.effective_user.id): return
    with connect() as c:
        rows = c.execute("SELECT * FROM positions WHERE status='open' ORDER BY id").fetchall()
    await update.message.reply_text("\n".join(
        f"#{r['id']} BUY:{r['buyer_id']} SELL:{r['seller_id']} {r['ounces']}oz @${r['open_price']}"
        for r in rows) or "خلاص پوزیشن نشته.")

def create_position(order, counterparty_id):
    ounces, price = D(order["ounces"]), D(order["price"])
    margin = ounces * MARGIN_PER_OZ
    fee = ounces * COMMISSION_PER_OZ
    buyer = order["user_id"] if order["side"] == "BUY" else counterparty_id
    seller = counterparty_id if order["side"] == "BUY" else order["user_id"]
    # Atomic check + create. Both parties need available funds for margin + opening commission.
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        current_order = c.execute(
            "SELECT status FROM orders WHERE id=?", (order["id"],)
        ).fetchone()
        if not current_order or current_order["status"] != "pending":
            raise ValueError("دا امر مخکې اجرا شوی، ختم شوی یا لغوه شوی دی.")
        for uid in (buyer, seller):
            bal = sum((D(x["amount"]) for x in c.execute("SELECT amount FROM ledger WHERE user_id=?", (uid,)).fetchall()), D("0"))
            locked_rows = c.execute("SELECT margin_each,ounces FROM positions WHERE status='open' AND (buyer_id=? OR seller_id=?)", (uid, uid)).fetchall()
            locked = sum((D(x["margin_each"])*D(x["ounces"]) for x in locked_rows), D("0"))
            if bal - locked < margin + fee:
                raise ValueError(f"کارن {uid} کافي شته حساب نه لري؛ اړتیا ${margin+fee}")
        c.execute("""INSERT INTO positions(order_id,buyer_id,seller_id,ounces,open_price,margin_each,
                     open_commission_each,status,opened_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                  (order["id"], buyer, seller, str(ounces), str(price), str(MARGIN_PER_OZ), str(COMMISSION_PER_OZ), "open", now()))
        pid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        for uid in (buyer, seller):
            c.execute("INSERT INTO ledger(user_id,amount,kind,note,created_at) VALUES(?,?,?,?,?)",
                      (uid, str(-fee), "opening_commission", f"Position #{pid}", now()))
        c.execute("UPDATE orders SET status='executed' WHERE id=?", (order["id"],))
        c.commit()
    return pid, buyer, seller, margin, fee

async def close_position(position_id, close_price, actor_id, context, chat_id=None):
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        pos = c.execute("SELECT * FROM positions WHERE id=? AND status='open'", (position_id,)).fetchone()
        if not pos:
            raise ValueError("دا پوزیشن نشته یا مخکې تړل شوې ده.")
        oz, op, cp = D(pos["ounces"]), D(pos["open_price"]), D(close_price)
        buyer_pnl = (cp-op)*oz
        seller_pnl = -buyer_pnl
        fee = oz * COMMISSION_PER_OZ
        buyer, seller = pos["buyer_id"], pos["seller_id"]
        # Closing fee and realized P/L are posted to ledger. Reserved margin is released by status change.
        c.execute("UPDATE positions SET status='closed',close_price=?,buyer_pnl=?,seller_pnl=?,close_commission_each=?,closed_at=? WHERE id=?",
                  (str(cp), str(buyer_pnl), str(seller_pnl), str(fee), now(), position_id))
        for uid, pnl in ((buyer, buyer_pnl), (seller, seller_pnl)):
            c.execute("INSERT INTO ledger(user_id,amount,kind,note,created_at) VALUES(?,?,?,?,?)",
                      (uid, str(pnl-fee), "close_pnl_and_commission", f"Position #{position_id}", now()))
        c.commit()
    return buyer, seller, oz, op, cp, buyer_pnl, seller_pnl, fee

async def close_cmd(update, context):
    if not admin(update.effective_user.id): return
    try:
        pid = int(context.args[0])
        cp = D(context.args[1]) if len(context.args)>1 else latest_price()
        if cp is None or cp <= 0: raise ValueError()
        result = await close_position(pid, cp, update.effective_user.id, context)
    except Exception as e:
        await update.message.reply_text(f"تړل ونه شول: {e}\nکارونه: /close POSITION_ID [PRICE]"); return
    b,s,oz,op,cp,bp,sp,fee = result
    audit(update.effective_user.id, "close_position", f"{pid}@{cp}")
    await update.message.reply_text(
        f"✅ پوزیشن #{pid} وتړل شو\nBUY {b}: P/L ${bp:.2f}\nSELL {s}: P/L ${sp:.2f}\n"
        f"مقدار: {oz} oz | داخل: ${op} | وتړل: ${cp}\nد تړلو کمېشن: ${fee:.2f} د هر لوري لپاره")

async def margincheck(update, context):
    if not admin(update.effective_user.id): return
    with connect() as c:
        rows = c.execute("SELECT * FROM positions WHERE status='open'").fetchall()
    out=[]
    for p in rows:
        for uid in (p["buyer_id"], p["seller_id"]):
            need = D(p["ounces"])*MARGIN_PER_OZ
            avail = available_balance(uid)
            if avail < 0:
                out.append(f"⚠️ USER {uid}: منفي موجودي ${avail:.2f} — MARGIN CALL")
    await update.message.reply_text("\n".join(out) if out else "د موجودو حسابونو له مخې منفي available balance ونه موندل شو.")

async def ban(update, context, value):
    if not admin(update.effective_user.id): return
    try: uid=int(context.args[0])
    except Exception:
        await update.message.reply_text("/ban USER_ID یا /unban USER_ID"); return
    with connect() as c:
        c.execute("UPDATE users SET approved=?,status=? WHERE user_id=?", (0 if value else 1, "banned" if value else "approved", uid))
    audit(update.effective_user.id, "ban" if value else "unban", str(uid))
    await update.message.reply_text("کارن بند شو." if value else "کارن بېرته فعال شو.")

async def expire_order(context):
    d=context.job.data
    with connect() as c:
        r=c.execute("SELECT status FROM orders WHERE id=?", (d["order_id"],)).fetchone()
        if r and r["status"]=="pending":
            c.execute("UPDATE orders SET status='expired' WHERE id=?", (d["order_id"],))
            try: await context.bot.delete_message(d["chat_id"], d["message_id"])
            except Exception: pass

async def group_handler(update, context):
    m=update.effective_message
    uid=update.effective_user.id
    txt=(m.text or "").strip()

    # Reply confirmation must be to original order message.
    if m.reply_to_message:
        with connect() as c:
            order=c.execute("SELECT * FROM orders WHERE message_id=? AND chat_id=? AND status='pending'",
                            (m.reply_to_message.message_id,m.chat_id)).fetchone()
        if order:
            if (datetime.now(timezone.utc)-datetime.fromisoformat(order["created_at"])).total_seconds()>ORDER_TTL:
                with connect() as c: c.execute("UPDATE orders SET status='expired' WHERE id=?", (order["id"],))
                return
            u=user(uid)
            if not u or not u["approved"] or not u["rules_ok"]:
                await m.reply_text("⛔ باید ثبت‌نام او تأیید شوی."); return
            if uid==order["user_id"]:
                await m.reply_text("مقابل لوری باید بل مشتری وي."); return
            if txt.lower() not in ("ب","b","ok","okay","اوکي",order["ounces"]):
                return
            p=latest_price()
            if p is None or abs(D(order["price"])-p)>PRICE_BAND:
                with connect() as c: c.execute("UPDATE orders SET status='price_expired' WHERE id=?", (order["id"],))
                await m.reply_text("⚠️ قیمت د وروستۍ مظنې له ±$0.50 حد څخه بهر شو؛ نوی امر ثبت کړئ."); return
            try:
                pid,buyer,seller,margin,fee=create_position(order,uid)
            except Exception as e:
                await m.reply_text(f"❌ معامله اجرا نه شوه: {e}"); return
            audit(uid,"trade_open",f"position={pid}")
            await m.reply_text(
                f"✅ معامله اجرا شوه | پوزیشن #{pid}\nBUY: {buyer} | SELL: {seller}\n"
                f"{order['ounces']} oz @ ${order['price']}\nمارجین: ${margin} د هر لوري لپاره\n"
                f"د پرانیستلو کمېشن: ${fee} د هر لوري لپاره\n"
                f"د تړلو امر یوازې اډمین د /close {pid} له لارې اجرا کوي.")
            return

    # New trade format: 5خ40 (buy) or 5ف40 (sell)
    match=re.fullmatch(r"(\d+(?:\.\d+)?)\s*([خف])\s*(\d+(?:\.\d+)?)",txt)
    if not match: return
    u=user(uid)
    if not u or not u["approved"] or not u["rules_ok"]:
        await m.reply_text("⛔ معامله یوازې د تأیید شوو مشتریانو لپاره ده."); return
    oz,side,price=D(match.group(1)),("BUY" if match.group(2)=="خ" else "SELL"),D(match.group(3))
    p=latest_price()
    if oz<=0 or price<=0 or p is None:
        await m.reply_text("❌ مقدار/قیمت ناسم دی یا مظنه نه ده ثبت شوې."); return
    if abs(price-p)>PRICE_BAND:
        await m.reply_text(f"❌ امر ونه منل شو؛ وروستۍ مظنه ${p} ده او د ±${PRICE_BAND} حد لازم دی."); return
    with connect() as c:
        cur=c.execute("INSERT INTO orders(user_id,side,ounces,price,status,chat_id,message_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (uid,side,str(oz),str(price),"pending",m.chat_id,m.message_id,now()))
        oid=cur.lastrowid
    context.job_queue.run_once(expire_order,ORDER_TTL,data={"order_id":oid,"chat_id":m.chat_id,"message_id":m.message_id})
    await m.reply_text(f"⏳ امر #{oid}: {'BUY' if side=='BUY' else 'SELL'} {oz} oz @ ${price}\nبل تأیید شوی مشتری دې همدې امر ته «ب»، «B»، «OK» یا مقدار ولیکي.")

async def text_handler(update, context):
    m=update.effective_message; uid=update.effective_user.id; t=(m.text or "").strip()
    if m.chat.type in ("group","supergroup"):
        await group_handler(update,context); return
    if t in ("پښتو","فارسی","English"):
        await set_lang(update,{"پښتو":"ps","فارسی":"fa","English":"en"}[t]); return
    step=context.user_data.get("reg_step")
    if step=="name":
        context.user_data["name"]=t; context.user_data["reg_step"]="phone"
        await m.reply_text("د ټیلیفون شمېره ولیکئ:"); return
    if step=="phone":
        context.user_data["phone"]=t; context.user_data["reg_step"]="country"
        await m.reply_text("هېواد ولیکئ:"); return
    if step=="country":
        name=context.user_data.pop("name",""); phone=context.user_data.pop("phone","")
        context.user_data.pop("reg_step",None)
        with connect() as c:
            c.execute("UPDATE users SET full_name=?,phone=?,country=?,status='pending' WHERE user_id=? AND rules_ok=1",
                      (name,phone,t,uid))
        await m.reply_text("✅ ثبت‌نام بشپړ شو؛ د اډمین تأیید ته انتظار وکړئ.")
        if ADMIN_ID:
            try: await context.bot.send_message(ADMIN_ID,f"🆕 ثبت‌نام: {name}\n{phone}\n{t}\nID: {uid}\n/approve {uid}")
            except Exception: pass
        return
    if t in ("✅ منم","✅ قبول دارم","✅ I agree"):
        with connect() as c: c.execute("UPDATE users SET rules_ok=1 WHERE user_id=?", (uid,))
        await m.reply_text("✅ اصول ومنل شول؛ اوس ثبت‌نام وکړئ.",reply_markup=kb(uid)); return
    if t in ("📜 د معاملاتو اصول","📜 قوانین","📜 Rules"):
        await rules(update,context); return
    if t in ("📝 ثبت‌نام","📝 Register"):
        await register(update,context); return
    if t in ("🥈 د سپینو زرو بیه","🥈 قیمت نقره","🥈 Silver price"):
        await price_cmd(update,context); return
    if t in ("👤 زما حساب","👤 حساب من","👤 My account"):
        await profile(update,context); return
    if t in ("⚙️ د اډمین پینل","⚙️ پنل ادمین","⚙️ Admin panel"):
        await admin_help(update,context); return
    if t in ("🌐 ژبه","🌐 زبان","🌐 Language"):
        await m.reply_text("ژبه انتخاب کړئ:",reply_markup=ReplyKeyboardMarkup([["پښتو","فارسی","English"]],resize_keyboard=True)); return
    await m.reply_text("له مېنو څخه برخه انتخاب کړئ یا /start ولیکئ.",reply_markup=kb(uid))

async def error_handler(update, context):
    log.exception("Unhandled bot error",exc_info=context.error)
    if ADMIN_ID:
        try: await context.bot.send_message(ADMIN_ID,f"⚠️ Bot error: {context.error!r}")
        except Exception: pass
    if isinstance(update,Update) and update.effective_message:
        try: await update.effective_message.reply_text("⚠️ تخنیکي ستونزه؛ اډمین خبر شو.")
        except Exception: pass

def main():
    if not TOKEN: raise RuntimeError("BOT_TOKEN environment variable is required")
    if not ADMIN_ID: raise RuntimeError("ADMIN_ID environment variable is required")
    init_db()
    app=Application.builder().token(TOKEN).build()
    async def credit_cmd(u,c): await adjust(u,c,1)
    async def debit_cmd(u,c): await adjust(u,c,-1)
    async def ban_cmd(u,c): await ban(u,c,True)
    async def unban_cmd(u,c): await ban(u,c,False)

    commands = [
        ("start", start), ("admin", admin_help), ("setprice", setprice),
        ("pending", pending), ("approve", approve), ("reject", reject),
        ("credit", credit_cmd), ("debit", debit_cmd), ("balance", balance_cmd),
        ("users", users_cmd), ("orders", orders_cmd), ("positions", positions_cmd),
        ("close", close_cmd), ("margincheck", margincheck),
        ("ban", ban_cmd), ("unban", unban_cmd),
    ]
    for name, fn in commands:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,text_handler))
    app.add_error_handler(error_handler)
    log.info("AFG SILVER BOT started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__=="__main__":
    main()
