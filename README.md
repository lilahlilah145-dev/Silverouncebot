# AFG SILVER BOT — Release Candidate (settlement removed)

This is a **testable release candidate**, not a guarantee of defect-free or production-safe trading software.

## Features
- Pashto / Persian / English language selection
- Rules acceptance and registration
- Admin approval / rejection
- Admin-entered reference price
- Group order format: `5خ40` = buy 5 oz at $40; `5ف40` = sell 5 oz at $40
- Counterparty confirmation by replying `ب`, `B`, `OK`, `اوکي`, or exact ounces
- Unmatched order expiry after 60 seconds
- Position creation, admin close, realized P/L
- USD 5/oz margin reservation per side
- USD 0.05/oz opening and closing commission per side
- Admin balance credit/debit, user balance view, audit log
- SQLite persistence
- **No settlement feature**

## Admin commands
`/setprice 32.50`
`/pending`
`/approve USER_ID`
`/reject USER_ID`
`/credit USER_ID AMOUNT`
`/debit USER_ID AMOUNT`
`/balance USER_ID`
`/users`
`/orders`
`/positions`
`/close POSITION_ID` (uses latest admin-entered price)
`/close POSITION_ID PRICE`
`/margincheck`
`/ban USER_ID`
`/unban USER_ID`

## Install
Python 3.10+:
```bash
pip install -r requirements.txt
```

Set environment variables:
- `BOT_TOKEN` — BotFather token
- `ADMIN_ID` — numeric Telegram user ID
- `DB_PATH` — persistent database file path (recommended `/data/afg_silver.sqlite3` on persistent hosting)

Run:
```bash
python main.py
```

## Telegram group
1. Add bot to the trading group.
2. Give it permission to delete expired order messages.
3. Disable BotFather privacy mode if it must read ordinary group messages.
4. Every trader must privately start the bot, accept rules, register and receive admin approval.
5. The bot needs access to group messages and replies.

## Critical limitations
- The bot does not receive or verify real deposits. `/credit` is an admin-entered ledger adjustment only.
- Margin is an accounting reservation, not money held by the bot.
- The reference price is manually entered; there is no live market feed.
- `/margincheck` is an admin-triggered check, not an automatic real-time margin-call/liquidation engine.
- Positions are closed by admin command; no automatic liquidation.
- There is no settlement module, as requested.
- This has not been tested against your actual Telegram bot, hosting provider, real users, or payment process.

Do not put real funds at risk until the business rules, balances, race conditions, backups, hosting persistence, permissions and end-to-end flows have been tested with test accounts.
