# Telegram Marketplace (modular)

Files:
- `main.py`           -> entrypoint; boots bot and wires handlers
- `storage.py`        -> CSV storage layer (users, listings, ledger)
- `utils.py`          -> UI helpers, pagination, delivery helper
- `payments.py`       -> money logic: transfer_coins, has_purchased, record_purchase
- `handlers.py`       -> all aiogram handlers (commands & callbacks). Registered by `main.py`
- `migrate_ledger.py` -> standalone ledger migration script (run once, stop bot first)

# `handlers.py` — Bot command & callback handlers

**Purpose:** Defines all user-facing commands and inline-button callbacks for the Telegram marketplace bot (aiogram v3).
**Entry point:** Call `register_handlers(dp, bot)` from `main.py` after creating the `Dispatcher` and `Bot`.

---

## Dependencies

* **aiogram**: `types`, `filters.Command`
* **decimal**: `Decimal`, `InvalidOperation`
* **storage**: `upsert_user`, `get_user_by_id`, `add_listing`, `read_listings`, `read_users`, `get_user_by_username`, `write_listings`, `write_users`
* **payments**: `transfer_coins`, `has_purchased`, `record_purchase`
* **utils**: `seller_list_keyboard`, `listings_page_keyboard`, `paginate_list`, `deliver_listing_to_user`, `format_listing_line`

**Expected CSV columns**

* `users.csv`: `user_id, username, role, coins, registered_at` (plus any extended fields like `appid_1`, `appid_2`)
* `listings.csv`: `listing_id, seller_id, title, price, file_id, file_type, file_text, from_chat_id, message_id, created_at`

> Prices are enforced as **positive integers** at input time in this module.

---

## Public API

### `register_handlers(dp, bot) -> None`

Registers all command and callback handlers on the given dispatcher.

* **Parameters**

  * `dp` — `aiogram.Dispatcher`
  * `bot` — `aiogram.Bot`
* **Side-effects**

  * Binds all `/commands` and inline callbacks.
  * Maintains in-memory `ADMIN_USERNAME` (scoped inside this function) for admin checks.

---

## Runtime State (scoped inside `register_handlers`)

* `ADMIN_USERNAME: Optional[str] = None` — username (without `@`) authorized for admin commands; set via `/setadmin`.

---

## Commands

### `/start`

Registers (or updates) the user and shows the main inline menu.

* If new user: `upsert_user(..., role="buyer", coins=0)`.
* Shows buttons:

  * “🔎 Browse listings” → `action:browse`
  * “🧾 Balance” → `action:balance` *(callback not included here; `/balance` exists)*
  * “🛍️ Become a seller” → `action:setrole:seller` *(role switching is via `/setrole`)*

### `/browse`

Shows paginated seller list (10 per page) with item counts.

* Aggregates sellers from `read_listings()`.
* Uses `seller_list_keyboard(...)`.

### `/balance`

Displays current coin balance (2 decimals).

* Requires user to be registered (`/start` if missing).

### `/setrole buyer|seller`

Manually sets role to `buyer` or `seller`.

* `upsert_user(..., role=...)`.

### `/list <price> <title>` *(safe version; **forbids command-in-caption**)*

Create a listing by **replying** to the message containing content to sell.

* **Rejects**: putting `/list` inside a **media caption** (ambiguous metadata).
* **Requires**: the seller replies to the content (text or media).
* **Price**: positive **integer** only.
* **Captured fields**:

  * `file_type`: `text|document|photo|video|animation|video_note|audio|voice`
  * `file_id` (for media), `file_text` (for text)
  * `from_chat_id`, `message_id` (for optional `copy_message` delivery)
  * `title`, `price`
* **Failure messages**:

  * Usage hints; “do not use command in caption”; “reply to content”; “unknown content type”; “invalid price”; “empty listing”.

### `/mylistings`

Shows seller’s listings with per-item **Delete** button.

* Uses `format_listing_line(...)`.
* Delete callback: `del:<listing_id>`.

### Fallback

Unknown `/commands` → help text.

### Admin

* `/setadmin <username>` — sets `ADMIN_USERNAME` in memory.
* `/admin_seed` — seeds starter users (admin-only).
* `/users` — shows up to 50 users (admin-only).
* `/addcoins <username> <amount>` — credits coins to a user (admin-only).

---

## Callback Queries

### `action:browse`

Same as `/browse`: shows page 1 of sellers.

### `sellerpage:<page_idx>`

Seller list pagination (recomputes counts each time).

### `seller:<seller_id>:<page_idx>`

Shows one seller’s listings (paginated).

* Renders each line with `format_listing_line`.
* Keyboard built by `listings_page_keyboard(...)`.

### `buy:<listing_id>`

One-click purchase.

* Blocks self-purchase.
* If already purchased → **redeliver without charge** (`record_purchase(..., charged=False)`).
* Else:

  * `transfer_coins(...)`
  * On success: `record_purchase(..., charged=True)` → deliver → notify seller (best-effort).
  * On failure: notifies buyer with the error.

### `buyall:<seller_id>:<page_idx>`

Batch buy **current page** (max 10 items).

* Skips own items.
* Previously purchased → redeliver without charge.
* New purchases → charge + deliver.
* Sends a per-item status summary.

### `del:<listing_id>`

Deletes a listing (seller-only).

* Verifies ownership, updates CSV, confirms via `edit_text` (DM fallback).

---

## UI & Pagination Helpers (from `utils.py`)

* `seller_list_keyboard(sellers_page, page_idx, total_pages) -> InlineKeyboardMarkup`
  Input: list of `{'seller_id','username','count'}`.

* `listings_page_keyboard(listings_page, seller_id, page_idx, total_pages)`
  Adds per-item **Buy** buttons, a **Buy all on this page** button, and page navigation.

* `paginate_list(items, page_idx, page_size=10) -> (page_items, total_pages)`

* `format_listing_line(listing) -> str`
  Compact multi-line with emoji for `file_type`, price, id.

---

## Delivery Helper (from `utils.py`)

* `deliver_listing_to_user(bot, target, buyer_id)`
  Priority:

  1. Text → `send_message(protect_content=True)`
  2. Media by `file_id` → appropriate `send_*` with `protect_content=True`
  3. `(from_chat_id, message_id)` → `copy_message` (best fidelity; protection may vary)
  4. Fallback → seller contact

---

## Business Rules & Guardrails

* **Price** must be a positive **integer**.
* **No command-in-caption** for `/list` to avoid broken metadata.
* **Self-purchase** blocked.
* **Repeat purchase** redelivers without charging (ledger marks `deliver_no_charge` via `record_purchase(..., charged=False)`).

---

## Common Errors Shown to Users

* “Send /start” for unregistered users.
* “Usage: /list …” when syntax is wrong or not replying to content.
* “Do not place the /list command in the caption of the media.”
* “Invalid price. Only positive whole numbers…”
* “I could not detect a valid content type…”
* “Payment failed: …”
* “Listing not found or removed.”

---

## Maintenance Notes

* If masking real Telegram usernames, prefer displaying `appid_2 or appid_1` (from your `users.csv`) wherever a user identity is shown (e.g., seller header, admin lists).
* If you later allow decimal pricing, relax the integer-only check in `/list`.
* Consider adding dedicated callbacks for `action:balance` / `action:setrole:seller` if you want fully-button-driven UX.

# `payments.py` — Money ops & ledger helpers

**Purpose:** Centralizes coin transfers between users and ledger bookkeeping for purchases.
**Used by:** `handlers.py` (during `buy:` / `buyall:` callbacks).
**Design:** Transfer **updates balances only**; the **caller** records the ledger row with listing context.

---

## Dependencies

* `decimal`: `Decimal`, `ROUND_DOWN`
* `datetime`: used inside storage for timestamps
* `storage`:

  * `read_users()` → list of user dicts (with `coins: Decimal`)
  * `write_users(users)` → persist updated balances
  * `append_ledger(buyer_id, seller_id, listing_id, amount, fee, type_)` → add a row
  * `read_ledger()` → list of ledger rows (dicts)

> Expected CSV columns:
>
> * `users.csv`: `user_id, username, role, coins, registered_at, ...`
> * `ledger.csv`: `tx_id, buyer_id, seller_id, listing_id, amount, fee, timestamp, type`

---

## Module Constants

* `COMMISSION_RATE = Decimal("0.01")`
  Global commission applied on **gross amount**, e.g., 1% platform fee.

* `DECIMALS = Decimal("0.01")`
  All balances and fees quantized to 2 decimals with `ROUND_DOWN`.

---

## Public API

### `async def transfer_coins(buyer_id, seller_id, amount) -> tuple[bool, str, Decimal]`

Moves coins from **buyer** to **seller**.
**Does not write** a ledger row—callers should write using `record_purchase` so the row contains the `listing_id`.

* **Parameters**

  * `buyer_id` (`int|str`) — Telegram user id (stringified for storage lookup).
  * `seller_id` (`int|str`) — Telegram user id.
  * `amount` (`Decimal|str|int|float`) — gross price.

* **Validation & Effects**

  * Verifies both users exist (`read_users()`).
  * Ensures buyer has sufficient balance.
  * Computes:

    * `fee = amount * COMMISSION_RATE` (quantized with `ROUND_DOWN`)
    * `seller_gets = amount - fee` (quantized with `ROUND_DOWN`)
  * Updates:

    * `buyer.coins -= amount`
    * `seller.coins += seller_gets`
  * Persists via `write_users(users)`.

* **Returns**

  * `(True, "Transferred {amount} coins (fee {fee})", fee)` on success
  * `(False, "<reason>", Decimal("0"))` on failure (`Buyer not registered` / `Seller not registered` / `Insufficient balance`)

* **Notes**

  * Use **integer or decimal** strings for `amount`. Callers may enforce **integer-only** pricing upstream.
  * Rounding uses `ROUND_DOWN` to avoid over-crediting.

---

### `async def has_purchased(buyer_id, listing_id) -> bool`

Checks if a buyer already purchased a specific listing.

* **Logic**

  * Scans `read_ledger()` for rows where:

    * `buyer_id` matches
    * `listing_id` matches
    * `type` in `("purchase", "deliver_no_charge")`
  * Guards for legacy rows missing `listing_id`.

* **Use cases**

  * Prevent double charging; allow **redelivery without charge**.

---

### `async def record_purchase(buyer_id, seller_id, listing_id, amount, fee, charged=True) -> None`

Appends a ledger row for a purchase or a **no-charge re-delivery**.

* **Parameters**

  * `buyer_id`, `seller_id`, `listing_id` — identifiers
  * `amount` (`Decimal|str|int|float`) — gross price
  * `fee` (`Decimal|str|int|float`) — platform fee used in `transfer_coins`
  * `charged` (`bool`) — `True` for paid purchase; `False` for re-delivery

* **Behavior**

  * `type_ = "purchase"` if `charged` else `"deliver_no_charge"`.
  * Calls:
    `append_ledger(buyer_id, seller_id, listing_id, amount, fee, type_=type_)`

* **Notes**

  * Keep `record_purchase` **idempotent per business key** if you add safeguards later (e.g., do not write duplicates if a retry happens).

---

## Error Handling & Edge Cases

* **User not found**: `transfer_coins` returns `(False, ...)` and **does not** mutate state.
* **Insufficient balance**: Same as above—no state change.
* **Legacy ledger rows**: `has_purchased` tolerates missing `listing_id` by ignoring such rows (prevents false positives).
* **Type conversions**: All amounts are converted to `Decimal` as early as possible.

---

## Invariants

* Balances are always kept at **two decimals** (`DECIMALS`) using `ROUND_DOWN`.
* `transfer_coins` is the **only** place that mutates user balances.
* Ledger rows must be created by **callers** (with `record_purchase`) so they carry `listing_id`.

---

## Typical Call Flow

**First-time purchase:**

1. `success, msg, fee = await transfer_coins(buyer_id, seller_id, price)`
2. If `success`: `await record_purchase(buyer_id, seller_id, listing_id, price, fee, charged=True)`
3. Deliver content.

**Repeat download (no charge):**

1. If `await has_purchased(buyer_id, listing_id)` is `True`:
2. Deliver content.
3. `await record_purchase(buyer_id, seller_id, listing_id, price, Decimal("0"), charged=False)`

---

## Testing Tips

* Seed two users with test balances; verify:

  * Buyer balance decreases by `amount`.
  * Seller balance increases by `amount - fee`.
  * Ledger row reflects `purchase` vs `deliver_no_charge`.
* Test rounding edges: prices like `1.999`, `0.019`, to confirm `ROUND_DOWN`.
* Simulate duplicate `buy:` clicks:

  * First call → charged purchase
  * Second call → **no charge** + redelivery

---

## Extending

* **Variable commission**: make `COMMISSION_RATE` user/listing specific.
* **Refunds**: add `record_refund(...)` and negative balance adjustments with audit trail.
* **Hold/escrow**: split into `authorize` → `capture` flows, and mark ledger `type` accordingly.
* **Anti-duplication**: introduce a **business key** (buyer_id + listing_id) and check before writing to ledger.

# `storage.py` — CSV storage layer

**Purpose:** Single source of truth for reading/writing **users**, **listings**, and **ledger** data on disk.
**Used by:** `handlers.py`, `payments.py`, `utils.py`.
**Concurrency:** All file I/O runs under a single `asyncio.Lock` to avoid concurrent writes.

---

## Files & Locations

* Base dir: `data/`
* `users.csv` — registered users and balances
* `listings.csv` — items for sale
* `ledger.csv` — purchase & redelivery audit trail

On import, `data/` is created (if missing).

---

## CSV Schemas

### `users.csv`

| column          | type    | notes                            |
| --------------- | ------- | -------------------------------- |
| `user_id`       | str     | Telegram user id (stringified)   |
| `username`      | str     | Telegram @handle (may be empty)  |
| `role`          | str     | `"buyer"` / `"seller"` / custom  |
| `coins`         | Decimal | balance; parsed with `Decimal()` |
| `registered_at` | str     | ISO-8601 UTC timestamp           |

### `listings.csv`

| column         | type    | notes                                                        |
| -------------- | ------- | ------------------------------------------------------------ |
| `listing_id`   | str     | 8-char UUID prefix                                           |
| `seller_id`    | str     | Telegram user id                                             |
| `title`        | str     | listing title                                                |
| `price`        | Decimal | price (quantization is done by callers)                      |
| `file_id`      | str     | Telegram file_id if media                                    |
| `file_type`    | str     | `text/document/photo/video/animation/audio/voice/video_note` |
| `file_text`    | str     | text body for text listings                                  |
| `from_chat_id` | str     | original chat id (for `copy_message` fallback)               |
| `message_id`   | str     | original message id (for `copy_message` fallback)            |
| `created_at`   | str     | ISO-8601 UTC timestamp                                       |

### `ledger.csv`

| column       | type    | notes                                 |
| ------------ | ------- | ------------------------------------- |
| `tx_id`      | str     | 12-char UUID prefix                   |
| `buyer_id`   | str     | Telegram user id                      |
| `seller_id`  | str     | Telegram user id                      |
| `listing_id` | str     | listing id                            |
| `amount`     | Decimal | gross price                           |
| `fee`        | Decimal | platform fee                          |
| `timestamp`  | str     | ISO-8601 UTC timestamp                |
| `type`       | str     | `"purchase"` or `"deliver_no_charge"` |

---

## Module Globals

* `DATA_DIR`, `USERS_CSV`, `LISTINGS_CSV`, `LEDGER_CSV` — paths
* `lock` — `asyncio.Lock()` guarding all file operations
* `LISTINGS_HEADER` — canonical header for `listings.csv`

---

## Bootstrapping

### `ensure_csv_files() -> None`

Creates the three CSVs with canonical headers if they don’t exist.

> Call once at startup (e.g., in `main.py`) to guarantee files exist.

---

## Users API

### `async def read_users() -> list[dict]`

Reads users; converts `coins` to `Decimal`.

### `async def write_users(users: list[dict]) -> None`

Overwrites `users.csv`. Expects each dict to contain the five columns listed above. `coins` is stringified.

### `async def upsert_user(user_id, username=None, role=None, coins=None) -> dict|None`

Insert-or-update by `user_id`.

* If user exists, only provided fields are updated.
* If new, fills defaults and sets `registered_at`= now (UTC).
* Returns the stored user dict (re-read from disk).

### `async def get_user_by_id(user_id) -> dict|None`

Linear search by `user_id` (string comparison).

### `async def get_user_by_username(username) -> dict|None`

Case-insensitive match. Accepts `"@name"` or `"name"`.

---

## Listings API

### `async def read_listings() -> list[dict]`

Reads listings; converts:

* `price` → `Decimal`
* Ensures keys exist for: `file_type`, `file_text`, `from_chat_id`, `message_id` (defaults to empty strings)

### `async def write_listings(listings: list[dict]) -> None`

Overwrites `listings.csv` with the canonical header order defined by `LISTINGS_HEADER`.

### `async def add_listing(seller_id, title, price, file_id="", file_type="", file_text="", from_chat_id="", message_id="") -> str`

Appends a new listing and persists:

* `listing_id` — new 8-char UUID prefix
* `price` stored as `Decimal(price)`
* `created_at` — now (UTC, ISO-8601)
* Returns the new `listing_id`

**Caller responsibilities:**

* Validate `price` format and business rules (e.g., integer-only, > 0).
* Ensure either `file_text` (for text listings) **or** a valid `file_id`+`file_type`.

---

## Ledger API

### `async def append_ledger(buyer_id, seller_id, listing_id, amount, fee, type_="purchase") -> str`

Appends a transaction row:

* `tx_id` — new 12-char UUID prefix
* `amount`, `fee` are stringified
* `timestamp` — now (UTC)
* `type_` — `"purchase"` or `"deliver_no_charge"`
* Returns `tx_id`

### `async def read_ledger() -> list[dict]`

Reads ledger; converts `amount` and `fee` to `Decimal` (invalid/missing values become `Decimal("0")`).

---

## Invariants & Guarantees

* **Atomic-ish writes**: Each write rewrites the entire CSV under an `asyncio.Lock` (single-process safety).
* **Type normalisation**: Numeric fields are normalised to `Decimal` on read.
* **Header order**: Writers always emit canonical headers—safe to append new optional columns in the future if readers default them.

---

## Typical Flows

**Create or update a user**

```python
await upsert_user(user_id=123, username="alice", role="buyer", coins="10")
u = await get_user_by_id(123)
```

**Create a listing from a replied media message**

```python
lid = await add_listing(
    seller_id=123,
    title="Premium clip",
    price="2",
    file_id=video.file_id,
    file_type="video",
    from_chat_id=str(message.chat.id),
    message_id=str(message.message_id),
)
```

**List all listings for a seller**

```python
all_listings = await read_listings()
mine = [l for l in all_listings if l["seller_id"] == str(123)]
```

**Append a ledger row**

```python
tx = await append_ledger(buyer_id=111, seller_id=222, listing_id="abcd1234",
                         amount="2", fee="0.02", type_="purchase")
```

---

## Gotchas & Tips

* **Don’t double-write ledger rows in `transfer_coins`.** Only callers with listing context should write a ledger entry using `append_ledger` (via `payments.record_purchase`).
* **Text listings:** set `file_type="text"` and populate `file_text`; leave `file_id` empty.
* **Copy-message fallback:** set both `from_chat_id` and `message_id` when you want `utils.deliver_listing_to_user` to attempt `copy_message`.
* **CSV compatibility:** If you manually edit CSVs, keep columns in the same order and include headers.
* **Performance:** Current approach is fine for small/medium volumes. For large datasets consider migrating to SQLite/Postgres later (this module becomes your adapter boundary).

---

## Extending

* Add new columns by:

  1. Extending the header constants and writers.
  2. Supplying defaults in readers for backward compatibility.
* Add indices/caches in memory if reads become frequent.
* Introduce **soft delete** for listings (`deleted_at` column) to keep history without rewriting business logic.

Below is a **clean, ready-to-paste** README section for **`utils.py`**.
Format is consistent with the previous `handlers.py` and `storage.py` summaries.

---

# `utils.py` — UI helpers & content delivery engine

**Purpose:**
Central module for **formatting listings**, building **inline keyboards**, **pagination**, and **secure delivery** of files/text to buyers.

Used heavily by **`handlers.py`** for browsing, buying, and rendering UI.

---

## Constants

### `PAGE_SIZE = 10`

Default number of results per page for sellers and listings.

### File-type labels & emojis

Used for display in seller/listing views:

* `FILE_TYPE_LABELS` — Friendly labels for multi-line text output
  (e.g., `{"video": "🎬 video"}`)

* `FILE_TYPE_EMOJI` — Compact emoji-only labels for inline buttons
  (e.g., `"video": "🎬"`)

---

## Functions

---

## `format_listing_line(l) -> str`

Formats a listing into a **multi-line string**:

```
📦 title
🎬 video — 💰 2.00 coins
id: 123abcd
```

Used when displaying listings in `/mylistings` and seller browsing.

---

## `safe_cb(data: str) -> str`

Ensures `callback_data` never exceeds Telegram’s **64-character** limit.

* Returns the string unchanged if ≤ 64 characters.
* Otherwise truncates to 60 chars + `"…"`.

Used in all keyboard builders.

---

## `seller_list_keyboard(sellers_page, page_idx, total_pages) -> InlineKeyboardMarkup`

Builds the inline keyboard for listing sellers:

Each row:

```
@username (count)
```

Navigation:

```
⬅ Prev     Next ➡
```

Callback patterns used:

* `"seller:<seller_id>:0"` — open first page of seller listings
* `"sellerpage:<page>"` — navigate seller pages

---

## `listings_page_keyboard(listings_page, seller_id, page_idx, total_pages)`

Keyboard for one page of listings from a given seller.

For each listing:

```
[ Buy 🎬 — 2.00 ]
```

Also includes:

* **“Buy all on this page”** → callback: `buyall:<seller_id>:<page_idx>`
* Page navigation → `sellerlist:<seller_id>:<new_page>`

---

## `paginate_list(items, page_idx, page_size=PAGE_SIZE)`

Splits any list into:

* `page_items`
* `total_pages`

Used by browsing and seller pagination.

---

# Content Delivery Engine

### `async def deliver_listing_to_user(bot, target, buyer_id)`

This is the *core content-delivery pipeline* used after every purchase or re-delivery.

### Delivery Priority

1. **Text listing**

   * If `file_type == "text"` and `file_text` exists →
     **`send_message(protect_content=True)`**

2. **Media delivery via file_id**
   Uses the correct Telegram API:

   * `send_document`
   * `send_photo`
   * `send_video`
   * `send_animation`
   * `send_audio`
   * `send_voice`
   * `send_video_note`

   All with `protect_content=True` to prevent:
   ✅ forwarding
   ✅ saving
   ✅ downloading (on supported clients)

3. **`copy_message` fallback**
   If we stored:

   * `from_chat_id`
   * `message_id`

   and **no usable file_id** exists:

   * Uses `bot.copy_message()` to replicate the original message (best fidelity).

4. **Final fallback: send seller contact**
   If all else fails:

   ```
   "Unable to deliver automatically. Contact seller @username"
   ```

### Why this structure?

* Handles **text**, **document**, **photo**, **video**, **voice**, **audio**, **animation**, **video_note**
* Uses **protect_content=True** where possible
* Ensures **backwards compatibility** with old listings which only stored chat/message IDs
* Guarantees **no empty/blank listings** are delivered

---

## Typical Usage

### Deliver file after purchase

```python
await deliver_listing_to_user(bot, listing_dict, buyer_id)
```

### Deliver previously purchased item

```python
if await has_purchased(...):
    await deliver_listing_to_user(bot, listing, buyer_id)
```

---

## Notes & Gotchas

* For **maximum protection**, always store a valid `file_id`—`copy_message` cannot be protected.
* For text listings, ensure `file_type="text"` and `file_text` contain the actual text body.
* If sellers send `/list` in caption, metadata is lost → must be blocked at handler level (handled in `handlers.py`).
* Always sanitize callback data via `safe_cb()`.

---

## Summary

`utils.py` provides all **UI**, **pagination**, and **secured delivery** functionality for the marketplace:

✅ Seller list / pagination
✅ Listing browsing
✅ Structured callback buttons
✅ Secure, protected content delivery
✅ Full support for all Telegram media types

**This module is the backbone of your bot’s UI and content delivery reliability.**

Below is a clean, **ready-to-paste README section** for **`main.py`** only.

---

# `main.py` — Entrypoint & wiring

**Purpose:**
Bootstraps the bot: initializes storage, creates the `Bot` and `Dispatcher`, registers all handlers, and starts polling.

---

## What it does

1. **Loads configuration**

   * Reads `BOT_TOKEN` from environment.
   * Exits with an error if the token is missing.

2. **Initializes storage**

   * Calls `ensure_csv_files()` to create CSV files with canonical headers if they don’t exist.

3. **Creates runtime objects**

   * `Bot(token=BOT_TOKEN)`
   * `Dispatcher(storage=MemoryStorage())`

4. **Wires handlers**

   * Invokes `await register_handlers(dp, bot)` from `handlers.py`.

5. **Runs the bot loop**

   * `await dp.start_polling(bot)`
   * Gracefully closes the bot session on shutdown.

---

## Key functions

### `async def main()`

* Orchestrates startup:

  * Ensures CSV files.
  * Instantiates `Bot` and `Dispatcher`.
  * Registers handlers.
  * Starts long-polling.

**Called from:**

```python
if __name__ == "__main__":
    asyncio.run(main())
```

---

## Environment variables

### `BOT_TOKEN` (required in production)

* Your Telegram bot token from @BotFather.

**Set it (examples):**

**Linux/macOS:**

```bash
export BOT_TOKEN=123456:ABC...
python main.py
```

**Windows (PowerShell, current session):**

```powershell
$env:BOT_TOKEN="123456:ABC..."
python main.py
```

> The file currently contains a **hardcoded fallback token** for local testing:

```python
BOT_TOKEN = os.environ.get("BOT_TOKEN") or "8493...wd44"
```

**Security recommendation:** remove this fallback in production and require `BOT_TOKEN` via environment only.

---

## Run it

```bash
python main.py
```

If everything is OK, you’ll see:

```
Bot starting. Use /start in chat with the bot.
```

---

## Dependencies

* `aiogram` v3
* Project modules:

  * `storage.ensure_csv_files`
  * `handlers.register_handlers`

---

## Troubleshooting

* **ERROR: Set BOT_TOKEN environment variable before running.**
  You didn’t export `BOT_TOKEN` and the fallback was removed or empty. Set it and run again.

* **Network/timeout errors**
  Usually transient. Check internet connectivity and try again.

* **Import errors**
  Ensure your working directory is the project root so `storage.py` and `handlers.py` are importable, or add the project root to `PYTHONPATH`.

---

## Control flow (at a glance)

```
__main__ → main()
  ├─ ensure_csv_files()          # storage bootstrap
  ├─ Bot(token)
  ├─ Dispatcher(MemoryStorage)
  ├─ register_handlers(dp, bot)  # routes in handlers.py
  └─ dp.start_polling(bot)       # long-poll loop
```
