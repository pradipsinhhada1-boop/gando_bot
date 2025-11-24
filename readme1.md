# Telegram Marketplace — README (developer / machine-friendly)

Short, focused README describing the project structure, data model (CSV schemas), core flows, important functions to modify, common pitfalls (observed from your logs), and actionable notes for planned changes (appid columns, anonymized IDs, ledger cleaning). Keep this file next to the code so you and I (the assistant) can quickly understand the app and request targeted changes.

---

# 1 — Quick overview

This is a small Telegram marketplace bot built with **aiogram v3** and CSV-backed persistence.
Primary responsibilities:

* Sellers create listings (reply to media/text with `/list <price> <title>`).
* Buyers browse sellers → open listings → buy (coins transferred).
* CSV files store users, listings, ledger (append-only for purchases).
* Delivery attempts to `send_*` files with `protect_content=True` where possible, or `copy_message` when we recorded original message.

Core modules (one file each):

* `main.py` — entrypoint: create Bot & Dispatcher, call `register_handlers`.
* `handlers.py` — aiogram handlers (commands + callbacks).
* `storage.py` — CSV read/write helpers for users, listings, ledger.
* `utils.py` — UI helpers (keyboard + label), delivery helper.
* `payments.py` — money logic: `transfer_coins`, `has_purchased`, `record_purchase`.
* `migrate_ledger.py` — (optional) one-time ledger cleanup/migration script.

---

# 2 — Files & responsibilities (at-a-glance)

* **`main.py`**

  * Calls `ensure_csv_files()` on startup.
  * Builds `Bot` and `Dispatcher`.
  * Calls `await register_handlers(dp, bot)` to wire bot logic.
  * Reads `BOT_TOKEN` from env (recommended) or uses local fallback for dev.

* **`handlers.py`**

  * Registers commands: `/start`, `/browse`, `/list`, `/mylistings`, `/balance`, `/setrole`, admin commands and many callback handlers (`buy:`, `buyall:`, `seller:`, `del:`).
  * Important functions to change UI/flow:

    * `cmd_list()` — accept listings (safe version rejects command-in-caption media).
    * `cb_buy()` / `cb_buyall()` — perform `transfer_coins`, `record_purchase`, `deliver_listing_to_user`.
  * Delivery uses `utils.deliver_listing_to_user(bot, target, buyer_id)`.

* **`storage.py`**

  * Centralized CSV I/O with `asyncio.Lock`.
  * Public functions:

    * Users: `read_users()`, `write_users()`, `upsert_user()`, `get_user_by_id()`, `get_user_by_username()`
    * Listings: `read_listings()`, `write_listings()`, `add_listing()`
    * Ledger: `append_ledger()`, `read_ledger()`
  * Canonical CSV headers (current):

    * `users.csv` → `user_id,username,role,coins,registered_at`
    * `listings.csv` → `listing_id,seller_id,title,price,file_id,file_type,file_text,from_chat_id,message_id,created_at`
    * `ledger.csv` → `tx_id,buyer_id,seller_id,listing_id,amount,fee,timestamp,type`

* **`payments.py`**

  * `transfer_coins(buyer_id, seller_id, amount)` — checks balance, applies fee (COMMISSION_RATE = 1%), writes user balances.
  * `has_purchased(buyer_id, listing_id)` — reads ledger and detects previous purchases or `deliver_no_charge`.
  * `record_purchase(...)` — calls `append_ledger(...)` via `storage`.

* **`utils.py`**

  * UI (keyboard builders) and `deliver_listing_to_user`:

    * Delivery priority: send text with `protect_content`, send file by `file_id` with `protect_content`, `copy_message(from_chat_id, message_id)`, fallback seller contact message.
    * Keyboard builders ensure callback length limit via `safe_cb`.

---

# 3 — CSV schemas (exact headers) & current sample rows

**users.csv (header)**
`user_id,username,role,coins,registered_at`

Sample rows:

```
6539107741,citizen_for_change,seller,53.46,2025-11-02T19:03:34.349592
1231839229,eadnoth146,buyer,46.00,2025-11-02T19:08:48.287001
```

**listings.csv (header)**
`listing_id,seller_id,title,price,file_id,file_type,file_text,from_chat_id,message_id,created_at`

Examples (selected fields):

```
7694d245,6539107741,short video,2,BAAC...q,video,,6539107741,681,2025-11-04T16:05:54.748099
e6d3dd0b,6539107741,demo text,1,,text,demo : text also can be sold,6539107741,663,2025-11-04T16:06:14.119241
af8c3b5b,6539107741,complex text,1,,text,"text, also can be sold and listed successfully' with / , comma ?",6539107741,940,2025-11-04T21:43:41.326850
```

**ledger.csv (header)**
`tx_id,buyer_id,seller_id,listing_id,amount,fee,timestamp,type`

Partial copy (problems are highlighted later):

```
8586174e-9c2,1231839229,6539107741,,1,0.01,2025-11-02T19:25:14.183303,purchase
... many lines ...
b1825b36-46e,1231839229,6539107741,,2.0E+63199,2,0.02,2025-11-04T12:04:19.338780
...
8dcf93f0-079,1231839229,6539107741,20e63198,2,0.02,2025-11-04T12:22:59.670870,purchase
...
```

---

# 4 — Key runtime flows

### Create listing (`/list`)

* Seller replies to the message (media or text) they want to sell with:

  * `/list <price> <title>`
* `cmd_list()`:

  * Validates that the command is NOT in a media caption (rejects that case).
  * Requires reply-to message (we do not auto-grab the *last* media).
  * Records `file_type`, `file_id`, `file_text`, optional `from_chat_id`, `message_id` for copy fallback.
  * Validates `price` is a positive integer (current policy).

### Browse & buy

* Buyer browses sellers → picks listing → presses `Buy`.
* `cb_buy()`:

  * Prevents buying own listing.
  * If `has_purchased(buyer, listing) == True` → deliver without charging and write `deliver_no_charge`.
  * Otherwise: calls `transfer_coins(buyer, seller, amount)` → on success calls `record_purchase(...)` then `deliver_listing_to_user(...)`.

### Delivery

* `deliver_listing_to_user(bot, target, buyer_id)` priority:

  1. If `file_type == "text"` and `file_text` present → `bot.send_message(..., protect_content=True)`.
  2. If `file_id` present → appropriate `send_*` with `protect_content=True`.
  3. If `from_chat_id` and `message_id` recorded → `bot.copy_message()` to preserve media + caption.
  4. Fallback: send seller contact / error message.

`protect_content=True` is used to discourage forwarding/saving in clients that support it.

---

# 5 — Known issues & quick fixes / diagnostics

These are the actual problems observed in your logs and CSVs — include them as they matter for future changes.

### A. Ledger rows with missing `listing_id`

Symptom: several ledger rows have an empty `listing_id` (`,` in that column). This causes `has_purchased()` to be unable to match listing purchases. Example:

```
8586174e-9c2,1231839229,6539107741,,1,0.01,2025-11-02...,purchase
```

Probable causes:

* Old code that appended ledger entries without listing_id.
* Manual edits or prior schema mismatch.

Fixes:

* **Short term:** Add a migration `migrate_ledger.py` that:

  * Reads `ledger.csv`, fills missing `listing_id` from context (if possible), or marks `listing_id` as `UNKNOWN` and keeps row.
  * Coerce `amount`/`fee` to Decimal safely and drop rows that are invalid.
* **Long term:** enforce `append_ledger(..., listing_id=...)` always called by callers who have listing context (current code does this already).

### B. Corrupted numeric values / scientific notation

Symptom: `2.0E+63199` appears as `amount` in ledger — clearly corrupted (likely pasting/spreadsheet export or accidental format).
Fix:

* Migration script should detect non-numeric `amount` values and:

  * Try `Decimal()` conversion; if fails mark row as `CORRUPT` or drop after manual review.
  * Keep a copy of original file before migration.

### C. `deliver_listing_to_user` returned fallback ("Unable to deliver") for media posted with caption containing `/list`

Symptom: user put `/list` inside media caption (command-in-caption). You intentionally rejected that flow — correct approach is to require reply-to. The fix you implemented: reject and warn. Keep this.

### D. `AttributeError: 'NoneType' object has no attribute 'split'` in `/list`

Cause: `message.text` can be `None` when command was sent as a caption-only or via other forms. Use `raw = (message.text or message.caption or "")` and guard.

### E. InlineKeyboard validation errors (pydantic)

Symptom: `Input should be a valid dictionary or instance of InlineKeyboardButton` — occurred when `InlineKeyboardMarkup` was built incorrectly (list entries were not `InlineKeyboardButton` instances but tuples).
Fix:

* Use `InlineKeyboardButton(text=..., callback_data=...)` objects; pass `inline_keyboard=rows` where `rows` is a list-of-lists of **InlineKeyboardButton** objects (already done in `utils.py`). If you still hit this error, print the `rows` before returning to find bad element.

### F. TypeError `append_ledger() got multiple values for argument 'type_'`

Cause: previous version of `append_ledger` accepted positional params differently; you likely called `append_ledger(..., type_=type_)` while also accidentally passing a positional `type_`. Keep append signature consistent and call using keyword `type_=` only (and ensure append_ledger receives `listing_id` param at correct position).

---

# 6 — Suggested schema changes for anonymized app ids (your requested change)

You requested:

* Every user initially gets a generic `UAA0000...` app id (appid_1).
* After first BUY, assign a Buyer app id `BAA0000...` (appid_2).
* After first SELL, assign a Seller app id `SAA0000...` (appid_2).
* Use `appid_2` for listings and ledger; fallback to `appid_1`.

**Minimal storage changes (storage.py):**

* Change `users.csv` header to include `appid_1, appid_2` (or `app_id_1, app_id_2`) in addition to existing columns. Example:

  ```
  user_id,username,role,coins,appid_1,appid_2,registered_at
  ```
* Update `read_users()` and `write_users()` to preserve these fields.
* On user creation `upsert_user()`:

  * Generate `appid_1` (e.g. `UAA0000` pattern) and set `appid_2` blank.
* Implement helper functions:

  * `ensure_appid2_for_buyer(user_id)` — when user first buys, generate `BAAxxxx` and set `appid_2`.
  * `ensure_appid2_for_seller(user_id)` — when user first sells, generate `SAAxxxx` and set `appid_2`.
* Update `add_listing()` to store `seller_appid = seller['appid_2'] or seller['appid_1']` into `listings` if you want to display/record anonymized id.

**Where to change in code:**

* `storage.py` — extend CSV schema & read/write functions.
* `handlers.py` — in `cb_buy` and `cmd_list`, after successful buy or successful listing creation call the `ensure_appid2_*` helpers.
* `payments.py` — ledger entries should store `buyer_appid` / `seller_appid` if you prefer; otherwise keep using internal `user_id` but display appid in UI.

---

# 7 — Suggested migration & safety steps (before changing code)

1. **Back up** `data/*.csv` (copy files).
2. Add `migrate_ledger.py` that:

   * Loads `ledger.csv`, prints rows with missing `listing_id` or invalid `amount`.
   * Optionally tries to infer `listing_id` via nearby rows or timestamps (if you want), otherwise mark for manual review.
3. Add tests to verify:

   * `has_purchased()` correctly matches `listing_id`.
   * `record_purchase()` always appends rows with valid Decimal `amount` and `fee`.
4. When changing `users.csv` header, write a small migration that reads old file and writes new header, and sets `appid_1` for all users.

---

# 8 — How to run (dev)

1. Create virtualenv, install aiogram.
2. Ensure `data/` folder exists (or `ensure_csv_files()` will create files).
3. Export BOT_TOKEN (recommended):

```bash
# linux/mac
export BOT_TOKEN="123:ABC..."
python main.py
```

4. Interact with the bot via Telegram.

---

# 9 — Useful code pointers — where to edit for common tasks

* Change fee / commission: `payments.py` → `COMMISSION_RATE`.
* Change price validation (allow floats or non-integers): `handlers.py` → `cmd_list()` price parsing and validation.
* Add new file types to delivery: `utils.py` → `deliver_listing_to_user`.
* Make listings include appid instead of `seller_id` in public UI: change `handlers.py` when building keyboard / text to use `seller['appid_2'] or seller['appid_1']` (after implementing appid fields in storage).
* Fix ledger anomalies: create `migrate_ledger.py` or manually edit `ledger.csv` then run code.

---

# 10 — Short checklist you can paste before asking me to change something

When you ask me to help modify the app, please provide:

* The small README (this file) next to the code (so I know structure).
* Which module(s) you want to change (e.g., `storage.py` + `handlers.py`).
* Example CSV rows to simulate real data (you already did this — good).
* Whether change is breaking (schema change) — I will provide migration steps.

---

# 11 — Final notes & next steps (recommended improvements)

* Add unit tests around `transfer_coins`, `record_purchase`, `has_purchased`. These reduce regression risk.
* Add `migrate_ledger.py` now to clean corrupted rows (we can write it together).
* Add logging (file-based) with levels (INFO, WARN, ERROR) instead of `print`.
* Consider switching to a lightweight DB (SQLite) when CSV logic gets complicated (better atomicity + types).

modification
Ledger stores app IDs (not Telegram IDs): buyer_id=BAA…, seller_id=SAA…. Handlers must pass app-IDs to record_purchase. Telegram IDs are used only for messaging (deliveries/notifications).