# users_handlers.py
import csv
import os
from decimal import Decimal
from datetime import datetime
from zoneinfo import ZoneInfo
from states import SendCoins
from aiogram import types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram import Bot
from states import UserFlows, SendCoins
# reuse your storage helpers
from storage import read_users, upsert_user, get_user_by_appid, get_user_by_id

# imports (put these near the top of the file)
from aiogram.fsm.context import FSMContext
from decimal import Decimal
from html import escape
from datetime import datetime
import traceback
import asyncpg
from pathlib import Path
import asyncio
lock = asyncio.Lock()
from config import STORAGE_CHANNEL_ID
ARCHIVE_CHANNEL_ID = STORAGE_CHANNEL_ID
#REQUESTS_CSV = os.environ.get("REQUESTS_CSV", "gando/requests.csv")
USERS_PER_PAGE = int(os.environ.get("USERS_PER_PAGE", "8"))
TIMEZONE = ZoneInfo("Asia/Kolkata")  # use IST as requested
from html import escape

USERS_PER_PAGE = 8   # keep or set to your preferred page size
MAX_DESC = 30        # truncate description shown in lists

# near top of users_handlers.py
import asyncio

async def _bg_wrapper(coro):
    try:
        await coro
    except Exception as e:
        print("[BG_TASK] Error in background task:", e)
# callback handler — user clicked "💸 Send to {appid}"
async def cb_send_coins_start(query: types.CallbackQuery, state: FSMContext):
    await query.answer()
    parts = query.data.split(":", 1)
    if len(parts) < 2:
        await query.message.reply("Malformed request.")
        return
    to_appid = parts[1]
    # resolve to_user_id (if you have get_user_by_appid)
    to_user = None
    try:
        to_user = await get_user_by_appid(to_appid)  # if implemented in your storage
    except Exception:
        to_user = None

    to_user_id = None
    if to_user:
        to_user_id = int(to_user.get("user_id"))

    # save in FSM data
    await state.update_data(send_to_appid=str(to_appid), send_to_user_id=str(to_user_id) if to_user_id else "")
    await state.set_state(SendCoins.awaiting_amount)
    await query.message.reply(
        f"How many coins would you like to send to <b>{escape(to_appid)}</b>?\n"
        "Send a positive number (ex: 1 or 10.5). Send /cancel to abort.",
        parse_mode="HTML",
    )

# message handler receiving the amount
async def handle_send_amount(message: types.Message, state: FSMContext):
    data = await state.get_data()
    to_appid = data.get("send_to_appid")
    to_user_id = data.get("send_to_user_id")
    from_user_id = message.from_user.id

    text = (message.text or "").strip()
    try:
        amount = Decimal(text)
        if amount <= 0:
            raise ValueError("non-positive")
    except Exception:
        await message.reply("Invalid amount. Please send a positive number like `1` or `10.5`.", parse_mode="HTML")
        return
    try:
        # load sender and recipient
        src = await get_user_by_id(from_user_id)
        if not src:
            await message.reply("You are not registered. Send /start first.")
            await state.clear()
            return
        src_balance = Decimal(src.get("coins", "0"))
        if src_balance < amount:
            await message.reply("❌ Insufficient balance.")
            await state.clear()
            return

        # subtract from sender
        new_src_balance = src_balance - amount
        await upsert_user(from_user_id, username=src.get("username",""), coins=str(new_src_balance))

        # add to recipient (try resolving user by appid)
        if to_user_id:
            tgt = await get_user_by_id(int(to_user_id))
            tgt_balance = Decimal(tgt.get("coins", "0")) if tgt else Decimal(0)
            new_tgt_balance = tgt_balance + amount
            # upsert_user typically expects (id, username, role, coins, ...)
            await upsert_user(int(to_user_id), username=tgt.get("username","") if tgt else "", coins=str(new_tgt_balance))
        else:
            # recipient not resolvable to telegram id — skip crediting but log
            print("Warning: recipient not resolved to user_id, amount deducted from sender only.")
        await message.reply(f"✅ Sent {amount:.2f} coins to <b>{escape(to_appid)}</b>.", parse_mode="HTML")
    except Exception as exc:
        await message.reply("Failed to complete transfer. See logs.")
        print("fallback transfer failed:", exc)
        traceback.print_exc()
    await state.clear()

# helper: append request row


# assumes you already have:
#   lock = asyncio.Lock()
#   async def get_pg_pool(): ...
_pg_pool = None

async def get_pg_pool():
    global _pg_pool
    if _pg_pool is None:
        _pg_pool = await asyncpg.create_pool(
            dsn=os.environ.get("PG_DSN", "postgresql://gando_user:gando_pass@127.0.0.1:5432/gando"),
            min_size=1,
            max_size=5,
        )
    return _pg_pool
async def append_request_row(
    from_user_id: str,
    from_appid: str,
    to_user_id: str,
    archived_msg_id: str,
    ist_time: Any,   # accept datetime or str (we'll normalize)
):
    """
    Insert a single request row into the requests table (Postgres).
    ist_time should be a datetime or an ISO string; we convert to a tz-aware datetime or None.
    """
    # normalize id fields to integers or None
    def _to_int_or_none(x: Optional[str]) -> Optional[int]:
        try:
            if x is None:
                return None
            s = str(x).strip()
            return int(s) if s != "" else None
        except Exception:
            return None

    from_uid = _to_int_or_none(from_user_id)
    to_uid = _to_int_or_none(to_user_id)
    archived_msg_id_int = _to_int_or_none(archived_msg_id)

    # normalize ist_time -> datetime or None
    ist_dt: Optional[datetime]
    if isinstance(ist_time, datetime):
        ist_dt = ist_time if ist_time.tzinfo is not None else ist_time.replace(tzinfo=TIMEZONE)
    elif isinstance(ist_time, str) and ist_time.strip():
        try:
            dt = datetime.fromisoformat(ist_time.strip())
        except Exception:
            ist_dt = None
        else:
            ist_dt = dt if dt.tzinfo is not None else dt.replace(tzinfo=TIMEZONE)
    else:
        ist_dt = None

    async with lock:
        pool = await get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO requests
                    (from_user_id, from_appid, to_user_id, archived_message_id, ist_time)
                VALUES ($1, $2, $3, $4, $5)
                """,
                from_uid,                     # bigint or NULL
                str(from_appid or ""),        # text
                to_uid,                       # bigint or NULL
                archived_msg_id_int,          # bigint or NULL
                ist_dt,                       # datetime (tz-aware) or None -> asyncpg handles timestamptz
            )

# helper: defensive msg_id extractor (copied_msg may be Message or MessageId or int)
def extract_msg_id_from_copy(copied_msg):
    if copied_msg is None:
        return None
    # message object:
    mid = getattr(copied_msg, "message_id", None)
    if mid:
        try:
            return int(mid)
        except Exception:
            pass
    # some aiogram versions return simple int-like object or MessageId
    try:
        return int(copied_msg)
    except Exception:
        pass
    # try 'id' attribute fallback
    return getattr(copied_msg, "id", None)

# paginate helper
def paginate_list(items, page_idx, page_size):
    total = (len(items) + page_size - 1) // page_size
    start = page_idx * page_size
    end = start + page_size
    return items[start:end], total

# /users command handler
async def cmd_users(message: types.Message, state: FSMContext):
    users = await read_users()
    if not users:
        await message.reply("No users found.")
        return
    # ---- SORT USERS ----
    # Make sure missing fields default to 0
    users = sorted(
        users,
        key=lambda u: (
            -(u.get("total_earned") or 0),
            -(u.get("total_spent") or 0),
            -(u.get("coins") or 0)
        )
    )
    page_idx = 0
    page_size = USERS_PER_PAGE
    page_items, total_pages = paginate_list(users, page_idx, page_size)
    text_lines = [format_user_line_html(u) for u in page_items]
    text = f"Users — page {page_idx+1}/{total_pages}\n\n" + "\n\n".join(text_lines)
    keyboard = users_keyboard(page_items, page_idx, total_pages, caller_appid="")
    await message.reply(text, reply_markup=keyboard)


# --- helpers --------------------------------------------------------------

def _truncate(s: str, n: int) -> str:
    if s is None:
        return ""
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"

def format_user_line_html(u: dict) -> str:
    """
    Single-user block (HTML). Escapes content safely.
    """
    appid = escape((u.get("appid_2") or u.get("appid_1") or ""))
    coins = Decimal(u.get("coins", "0"))
    spent = Decimal(u.get("total_spent", "0"))
    earned = Decimal(u.get("total_earned", "0"))
    desc = u.get("desc", "") or ""
    desc_small = escape(_truncate(desc, MAX_DESC))
    about = f"<i>About:</i> {desc_small}" if desc_small else "<i>No description</i>"
    # use bold for id, code for numeric-like values, small italics for about
    return (
        f"<b>{appid}</b>\n"
        f"💰 <b>Balance</b>: <code>{coins:.2f}</code>  •  "
        f"💸 <b>Spent</b>: <code>{spent:.2f}</code>  •  "
        f"🏆 <b>Earned</b>: <code>{earned:.2f}</code>\n"
        f"{about}"
    )

def users_table_html(users_page: list, page_idx: int, total_pages: int) -> str:
    """
    Preformatted table using <pre> for monospace alignment.
    Columns: AppID | Balance | Spent | Earned | Desc
    """
    rows = []
    header = f"{'ID':<14} {'Balance':>8} {'Spent':>8} {'Earned':>8}  Desc"
    rows.append(header)
    rows.append("-" * len(header))
    for u in users_page:
        appid = (u.get("appid_2") or u.get("appid_1") or "")
        coins = Decimal(u.get("coins", "0"))
        spent = Decimal(u.get("total_spent", "0"))
        earned = Decimal(u.get("total_earned", "0"))
        desc = _truncate(u.get("desc", "") or "", 22)  # keep table narrow
        # escape each cell and pad/truncate for alignment
        row = f"{escape(appid):<14} {coins:8.2f} {spent:8.2f} {earned:8.2f}  {escape(desc)}"
        rows.append(row)
    caption = f"<b>Users — page {page_idx+1}/{total_pages}</b>\n\n<pre>{escape(chr(10).join(rows))}</pre>"
    # Note: we escape the whole pre to avoid accidental tags; pre will display escaped HTML entities.
    return caption

# --- keyboard builder -----------------------------------------------------

def users_keyboard(users_page: list, page_idx: int, total_pages: int, caller_appid: str, view_mode: str = "list"):
    """
    Build keyboard for users page.
    Each user row now has two inline buttons:
      [📨 Request {appid}] [💸 Send coins to {appid}]
    """
    kb = []
    for u in users_page:
        display = (u.get("appid_2") or u.get("appid_1") or "")
        # two-button row: Request + Send coins
        kb.append([
            types.InlineKeyboardButton(
                text=f"📨 Msg {escape(display)}",
                callback_data=f"request:{display}"
            ),
            types.InlineKeyboardButton(
                text=f"Send 💸 {escape(display)}",
                callback_data=f"send:{display}"
            ),
        ])

    # pagination row
    nav = []
    if page_idx > 0:
        nav.append(types.InlineKeyboardButton(
            text="⬅ Prev",
            callback_data=f"users_page:{page_idx-1}:{view_mode}"
        ))
    nav.append(types.InlineKeyboardButton(
        text=f"Page {page_idx+1}/{total_pages}",
        callback_data=f"nop:users:{page_idx}:{view_mode}"
    ))
    if page_idx < total_pages - 1:
        nav.append(types.InlineKeyboardButton(
            text="Next ➡",
            callback_data=f"users_page:{page_idx+1}:{view_mode}"
        ))
    kb.append(nav)

    # controls row: toggle view and set your description
    toggle_label = "View as table" if view_mode == "list" else "View as list"
    kb.append([
        types.InlineKeyboardButton(
            text=toggle_label,
            callback_data=f"users_page:{page_idx}:{'table' if view_mode=='list' else 'list'}"
        ),
        types.InlineKeyboardButton(text="✏️ Set your description", callback_data="action:setdesc"),
    ])
    return types.InlineKeyboardMarkup(inline_keyboard=kb)
# --- handlers -------------------------------------------------------------

async def cb_users_start(query: types.CallbackQuery, state: FSMContext):
    """
    Entry point for users list from button — default to 'list' view.
    """
    await query.answer()
    users = await read_users()
    if not users:
        await query.message.reply("No users found.")
        return
    page_idx = 0
    page_items, total_pages = paginate_list(users, page_idx, USERS_PER_PAGE)
    text_lines = [format_user_line_html(u) for u in page_items]
    text = f"<b>Users — page {page_idx+1}/{total_pages}</b>\n\n" + "\n\n".join(text_lines)
    keyboard = users_keyboard(page_items, page_idx, total_pages, caller_appid="", view_mode="list")
    try:
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        # fallback if edit fails
        await query.message.answer(text, parse_mode="HTML", reply_markup=keyboard)

async def cb_users_page(query: types.CallbackQuery):
    """
    Handles pagination and view-mode toggles.
    callback_data expected: users_page:{page_idx}:{view_mode}
    """
    await query.answer()
    parts = query.data.split(":")
    # support "users_page:{page_idx}" (backwards-compatible) or includes view mode
    try:
        page_idx = int(parts[1]) if len(parts) > 1 else 0
    except Exception:
        page_idx = 0
    view_mode = parts[2] if len(parts) > 2 else "list"

    users = await read_users()
    if not users:
        await query.message.edit_text("No users found.")
        return

    page_items, total_pages = paginate_list(users, page_idx, USERS_PER_PAGE)

    if view_mode == "table":
        text = users_table_html(page_items, page_idx, total_pages)
    else:
        text_lines = [format_user_line_html(u) for u in page_items]
        text = f"<b>Users — page {page_idx+1}/{total_pages}</b>\n\n" + "\n\n".join(text_lines)

    keyboard = users_keyboard(page_items, page_idx, total_pages, caller_appid="", view_mode=view_mode)
    try:
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        await query.message.answer(text, parse_mode="HTML", reply_markup=keyboard)

# cb_request_start: called from inline button callback_data like "request:<appid>" or "request:<telegram_id>"
async def cb_request_start(query: types.CallbackQuery, state: FSMContext):
    await query.answer()
    parts = query.data.split(":", 1)
    if len(parts) < 2:
        await query.message.reply("Malformed request.")
        return
    to_appid = parts[1]

    # Try to resolve appid -> user row if you have helper
    to_user_id = None
    try:
        if "get_user_by_appid" in globals():
            to_user = await get_user_by_appid(to_appid)
            if to_user:
                to_user_id = int(to_user.get("user_id"))
    except Exception:
        to_user_id = None

    if not to_user_id:
        await query.message.reply("Could not resolve target user. Aborting.")
        return
    from_user_id = query.from_user.id
    # get the caller's appid if you can (prefer appid_2 then appid_1)
    caller_appid = ""
    try:
        if "get_user_by_id" in globals():
            caller = await get_user_by_id(from_user_id)
            if caller:
                caller_appid = caller.get("appid_2") or caller.get("appid_1") or ""
    except Exception:
        caller_appid = ""

    # store both target and caller appid / ids in FSM
    await state.update_data(
        request_to_user=str(to_user_id),
        request_from_user_id=str(from_user_id),
        request_from_appid=str(caller_appid),
    )
    await state.set_state(UserFlows.awaiting_request_message)  # your FSM state for awaiting the message
    await query.message.reply(f"Send the message you want to forward to user `{to_appid}`. Send /cancel to abort.")

# handler: called when FSM state is awaiting_request_message
async def handle_request_message(message: types.Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    to_user_id = data.get("request_to_user")
    from_user_id = data.get("request_from_user_id") or str(message.from_user.id)
    from_appid = data.get("request_from_appid") or ""

    if not to_user_id:
        await message.reply("No target user set in session. Aborting.")
        await state.clear()
        return

    # 1) Archive: copy to archive channel
    archived_copy = None
    try:
        archived_copy = await bot.copy_message(
            chat_id=int(ARCHIVE_CHANNEL_ID),
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )
    except Exception as exc:
        # archive may fail (permissions or invalid id). continue anyway.
        print("Warning: archive copy failed:", exc)
        archived_copy = None

    archived_msg_id = extract_msg_id_from_copy(archived_copy) or message.message_id

    # 2) Deliver to recipient with a short intro note
    delivered = False
    try:
        # If the request is plain text we can send single combined message
        if message.text and not (message.photo or message.video or message.document or message.audio or message.voice or message.animation):
            intro = f"You have received a request from {from_appid or from_user_id}:\n\n{message.text}"
            await bot.send_message(chat_id=int(to_user_id), text=intro)
            delivered = True
        else:
            # For media/captioned messages: first send a short note, then copy the archived media (or original)
            note_text = f"You have received a request from {from_appid or from_user_id}."
            await bot.send_message(chat_id=int(to_user_id), text=note_text)
            # prefer to send the archived copy (keeps archive), else copy original
            if archived_msg_id and archived_copy is not None:
                await bot.copy_message(chat_id=int(to_user_id), from_chat_id=int(ARCHIVE_CHANNEL_ID), message_id=int(archived_msg_id))
            else:
                # fallback: copy original message (may succeed)
                await bot.copy_message(chat_id=int(to_user_id), from_chat_id=message.chat.id, message_id=message.message_id)
            delivered = True
    except Exception as exc:
        err_text = str(exc)

        if "bot was blocked" in err_text.lower() or "forbidden" in err_text.lower():
            # specific handling
            await message.reply(f"Deliver failed: bot has blocked the bot (user id: {to_user_id})")
        else:
            await message.reply(f"Deliver to target failed: {err_text}")
        delivered = False

    # 3) Append to requests.csv with IST time (use tz-aware datetime, not ISO string)
    ist_now = datetime.now(TIMEZONE)   # tz-aware datetime object

    # schedule background write with the datetime object, not iso string
    asyncio.create_task(_bg_wrapper(append_request_row(
        from_user_id=str(from_user_id),
        from_appid=str(from_appid or ""),
        to_user_id=str(to_user_id),
        archived_msg_id=str(archived_msg_id or ""),
        ist_time=ist_now,   # pass datetime (not string)
    )))

    # 4) reply to sender and clear state
    if delivered:
        await message.reply("Your request was sent and archived.")
    else:
        await message.reply("Could not deliver the message to the user, but your request was archived.")
    await state.clear()

# callback: start description set
async def cb_set_desc(query: types.CallbackQuery, state: FSMContext):
    await query.answer()
    await state.set_state(UserFlows.set_description)
    await query.message.reply("Send your new description (max 30 characters). Send /cancel to abort.")

# handler: set description text
async def handle_set_description(message: types.Message, state: FSMContext):
    txt = (message.text or "").strip()
    if not txt:
        await message.reply("Please send plain text (max 30 chars).")
        return
    if len(txt) > 30:
        await message.reply("Description too long (max 30 characters). Please shorten it.")
        return
    # call upsert_user - preserve other fields
    await upsert_user(message.from_user.id, username=message.from_user.username or "", desc=txt)
    await message.reply("Description updated.")
    await state.clear()

# Register everything into dispatcher (use same register style as your project)
def register_handlers_users(dp, bot):
    # /users
    dp.message.register(cmd_users, Command("users"))
    dp.callback_query.register(cb_users_start, lambda c: c.data == "action:users")
    # pagination callback expects pattern users_page:#
    dp.callback_query.register(cb_users_page, lambda c: c.data and c.data.startswith("users_page:"))
    # request callback pattern: request:<appid_or_id>
    dp.callback_query.register(cb_request_start, lambda c: c.data and c.data.startswith("request:"))
    # set description action callback
    dp.callback_query.register(cb_set_desc, lambda c: c.data == "action:setdesc")
    # FSM handlers
    dp.message.register(handle_set_description, UserFlows.set_description)
    dp.message.register(handle_request_message, UserFlows.awaiting_request_message)
    # callback when clicking Send coins
    dp.callback_query.register(cb_send_coins_start, lambda c: c.data and c.data.startswith("send:"))

    # message handler while FSM awaits amount
    dp.message.register(handle_send_amount, SendCoins.awaiting_amount)

    # cancel always available
    async def cancel(message: types.Message, state: FSMContext):
        await state.clear()
        await message.reply("Cancelled.")
    dp.message.register(cancel, Command("cancel"))
