"""
handlers.py
All aiogram handlers. Register these handlers by calling register_handlers(dp, bot).
"""
import time, asyncio, html
from storage import get_appid_for_telegram_id, get_user_by_appid
from aiogram.filters import Command
from decimal import Decimal, InvalidOperation
from collections import defaultdict
from storage import (
    upsert_user,
    get_user_by_id,
    get_user_by_appid,
    get_appid_for_telegram_id,
    add_listing,
    read_listings,
    read_users,
    write_listings,
    write_users,
)
from payments import transfer_coins, has_purchased, record_purchase
from utils import seller_list_keyboard, seller_list_caption, listings_page_keyboard, listings_page_caption, paginate_list, deliver_listing_to_user
from utils import format_listing_line
from export_import_data import cmd_export, cmd_import
from aiogram import Bot,types, F
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.fsm.context import FSMContext
from states import EditListingStates
from browse_with_preview import cb_action_browse_sellers_preview, cb_seller_view_preview, cb_action_browse_albums_preview, cb_album_view_preview
async def cb_nop(query: types.CallbackQuery):
    # Simply acknowledge the click so Telegram UI doesn't show "loading..."
    await query.answer()

# your storage helpers
from storage import add_listing, get_user_by_id
# handlers.py (near top)
from handlers_multilist import register_handlers_multilist
from users_handlers import register_handlers_users
from browse_album import cmd_browse_albums, cb_action_browse_albums, cb_albumpage, cb_view_album
# optional storage channel (bot copies content here). Set as env var to channel id (int), e.g. "-1001234567890"
#STORAGE_CHANNEL_ID = os.environ.get("STORAGE_CHANNEL_ID")
from config import STORAGE_CHANNEL_ID

# Helper: extract file info from a Telegram Message object (msg is aiogram.types.Message)
def extract_file_info_from_message(msg: types.Message):
    """
    Returns (file_type, file_id, file_text, from_chat_id, message_id, title_hint)
    file_type: text/document/photo/video/animation/audio/voice/video_note
    file_id: relevant Telegram file_id (or "" for text)
    file_text: for text items
    from_chat_id/message_id: numeric chat+message ids where the file lives (strings)
    title_hint: small hint used as listing title if none provided
    """
    file_type = ""
    file_id = ""
    file_text = ""
    title_hint = ""
    # text / caption-only
    if msg.text or (msg.caption and not any([msg.document, msg.photo, msg.video, msg.audio, msg.voice, msg.animation, msg.video_note])):
        file_type = "text"
        file_text = msg.text or msg.caption or ""
        title_hint = (file_text[:40] + "...") if file_text else ""
    elif msg.document:
        file_type = "document"; file_id = msg.document.file_id; title_hint = (msg.document.file_name or "")[:40]
    elif msg.photo:
        file_type = "photo"; file_id = msg.photo[-1].file_id; title_hint = (msg.caption or "")[:40]
    elif msg.video:
        file_type = "video"; file_id = msg.video.file_id; title_hint = (msg.caption or "")[:40]
    elif msg.animation:
        file_type = "animation"; file_id = msg.animation.file_id; title_hint = (msg.caption or "")[:40]
    elif msg.video_note:
        file_type = "video_note"; file_id = msg.video_note.file_id; title_hint = ""
    elif msg.audio:
        file_type = "audio"; file_id = msg.audio.file_id; title_hint = (msg.caption or "")[:40]
    elif msg.voice:
        file_type = "voice"; file_id = msg.voice.file_id; title_hint = (msg.caption or "")[:40]
    else:
        # unknown
        file_type = ""
    from_chat_id = str(msg.chat.id) if msg.chat and msg.message_id else ""
    message_id = str(msg.message_id) if msg.message_id else ""
    return file_type, file_id, file_text, from_chat_id, message_id, title_hint

# ========== Common handler logic ==========
ABOUT_TEXT = """
<b>About FileMarketPlaceBot</b>

This bot allows you to:
• Buy & sell digital files anonymously  
• Create listings, browse items, request content  
• Earn coins and withdraw them  
• Transfer coins instantly to anyone

Your privacy is fully protected — no KYC and no tracking.
Enjoy free, anonymous trading!
"""
async def _try_edit_listing_message(bot, chat_id_raw, msg_id_raw, new_caption, target):
    """
    Attempt to edit a message (caption or text) and return (ok: bool, reason: str).
    - bot: message.bot (aiogram Bot)
    - chat_id_raw, msg_id_raw: strings or ints (may be empty)
    - new_caption: final caption/text to set
    - target: the listing dict (for checking file_type / keyboard)
    """
    if not chat_id_raw or not msg_id_raw:
        return False, "missing ids"

    try:
        chat_id = int(chat_id_raw)
        msg_id = int(msg_id_raw)
    except Exception as e:
        return False, f"invalid ids: {e!s}"

    file_type = (target.get("file_type") or "").lower()
    try:
        if file_type in ("photo", "image", "video", "document", "animation", "audio"):
            # edit caption for media
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=msg_id,
                caption=new_caption,
                parse_mode="HTML",
                reply_markup=listing_keyboard(target),
            )
        else:
            # edit plain text message
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=msg_id,
                text=new_caption,
                parse_mode="HTML",
                reply_markup=listing_keyboard(target),
            )
        return True, "edited"
    except Exception as exc:
        # return exception as reason (stringified) for debugging/report
        return False, f"edit failed: {exc!s}"


async def process_new_title(message: types.Message, state: FSMContext):
    data = await state.get_data()
    lid = data.get("edit_listing_id")
    if not lid:
        await message.reply("No listing in progress. Please try again.")
        await state.clear()
        return

    listings = await read_listings()
    target = next((x for x in listings if x["listing_id"] == lid), None)
    if not target:
        await message.reply("Listing not found or already removed.")
        await state.clear()
        return

    if str(message.from_user.id) != str(target.get("seller_id")):
        await message.reply("You are not allowed to edit this listing.")
        await state.clear()
        return

    new_title = (message.text or "").strip()
    target["title"] = new_title

    # persist change immediately
    await write_listings(listings)

    # Compose the new caption/text for the listing
    new_caption = format_listing_line(target)

    # Try editing available posted messages: prefer channel message, then user-stored message,
    # and fall back to legacy fields for compatibility.
    candidates = [
        ("storage_channel", target.get("from_chat_id_channel"), target.get("message_id_channel")),
        ("user_message", target.get("from_chat_id_user"), target.get("message_id_user")),
        # legacy fallbacks
        ("legacy_from_chat", target.get("from_chat_id"), target.get("message_id")),
    ]

    successes = []
    failures = []

    for label, chat_raw, msg_raw in candidates:
        # skip if both ids are empty
        if not chat_raw and not msg_raw:
            continue
        ok, reason = await _try_edit_listing_message(message.bot, chat_raw, msg_raw, new_caption, target)
        if ok:
            successes.append(label)
        else:
            failures.append(f"{label}: {reason}")

    # Build reply to user
    if successes:
        success_msg = " and ".join(successes)
        reply_text = f"✅ Title updated and edited in: {success_msg}."
        if failures:
            reply_text += "\nNote: some targets could not be edited: " + "; ".join(failures)
    else:
        reply_text = "✅ Title updated. (Could not edit any posted message — maybe they were deleted or the bot lacks permission.)"
        if failures:
            reply_text += "\nDetails: " + "; ".join(failures)

    await message.reply(reply_text)
    await state.clear()


async def process_new_album(message: types.Message, state: FSMContext):
    data = await state.get_data()
    lid = data.get("edit_listing_id")
    if not lid:
        await message.reply("No listing in progress. Please try again.")
        await state.clear()
        return

    listings = await read_listings()
    target = next((x for x in listings if x["listing_id"] == lid), None)
    if not target:
        await message.reply("Listing not found or already removed.")
        await state.clear()
        return

    if str(message.from_user.id) != str(target.get("seller_id")):
        await message.reply("You are not allowed to edit this listing.")
        await state.clear()
        return

    new_album = (message.text or "").strip()
    target["album"] = new_album

    # persist change immediately
    await write_listings(listings)

    # Compose the new caption/text for the listing
    new_caption = format_listing_line(target)

    # same candidate order as title: channel first, then user, then legacy
    candidates = [
        ("storage_channel", target.get("from_chat_id_channel"), target.get("message_id_channel")),
        ("user_message", target.get("from_chat_id_user"), target.get("message_id_user")),
        ("legacy_from_chat", target.get("from_chat_id"), target.get("message_id")),
    ]

    successes = []
    failures = []

    for label, chat_raw, msg_raw in candidates:
        if not chat_raw and not msg_raw:
            continue
        ok, reason = await _try_edit_listing_message(message.bot, chat_raw, msg_raw, new_caption, target)
        if ok:
            successes.append(label)
        else:
            failures.append(f"{label}: {reason}")

    # Build reply to user
    if successes:
        success_msg = " and ".join(successes)
        reply_text = f"✅ Album updated and edited in: {success_msg}."
        if failures:
            reply_text += "\nNote: some targets could not be edited: " + "; ".join(failures)
    else:
        reply_text = "✅ Album updated. (Could not edit any posted message — maybe they were deleted or the bot lacks permission.)"
        if failures:
            reply_text += "\nDetails: " + "; ".join(failures)

    await message.reply(reply_text)
    await state.clear()


async def cb_about(callback: types.CallbackQuery):
    await callback.answer()
    await callback.message.reply(ABOUT_TEXT, parse_mode="HTML")

def listing_keyboard(listing):
    return types.InlineKeyboardMarkup(inline_keyboard=[
        [
            types.InlineKeyboardButton(text="✏️ Edit Title", callback_data=f"edit_title:{listing['listing_id']}"),
            types.InlineKeyboardButton(text="🗂️ Edit Album", callback_data=f"edit_album:{listing['listing_id']}"),
        ],
        [
            types.InlineKeyboardButton(text="🗑️ Delete", callback_data=f"del:{listing['listing_id']}")
        ],
    ])
async def show_my_listings(user_id: int, message_target):
    """Shared logic for /mylistings and callback button"""
    u = await get_user_by_id(user_id)
    if not u:
        await message_target.reply("You are not registered. Send /start")
        return

    if u.get("role") != "seller":
        await message_target.reply("You are not a seller. Use /setrole seller to switch.")
        return

    listings = await read_listings()
    mine = [l for l in listings if l["seller_id"] == str(user_id)]
    if not mine:
        await message_target.reply("You have no listings.")
        return

    for l in mine:
        text = format_listing_line(l)  # your existing formatter

        kb = listing_keyboard(l)

        # Try to re-send original media/message if we have a file_id and file_type
        file_id = l.get("file_id") or ""
        file_type = (l.get("file_type") or "").lower()

        try:
            if file_id and file_type in ("photo", "image"):
                await message_target.bot.send_photo(
                    chat_id=message_target.from_user.id,
                    photo=file_id,
                    caption=text,
                    reply_markup=kb,
                    parse_mode="HTML"
                )
            elif file_id and file_type == "video":
                await message_target.bot.send_video(
                    chat_id=message_target.from_user.id,
                    video=file_id,
                    caption=text,
                    reply_markup=kb,
                    parse_mode="HTML"
                )
            elif file_id and file_type in ("document", "pdf"):
                await message_target.bot.send_document(
                    chat_id=message_target.from_user.id,
                    document=file_id,
                    caption=text,
                    reply_markup=kb,
                    parse_mode="HTML"
                )
            else:
                # fallback to plain text (for listings with no media or text-only)
                await message_target.reply(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            # If sending the original media fails for any reason, fallback to text
            await message_target.reply(text, reply_markup=kb, parse_mode="HTML")

async def cb_edit_title(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    lid = callback.data.split(":", 1)[1]
    listings = await read_listings()
    target = next((x for x in listings if x["listing_id"] == lid), None)
    if not target:
        await callback.message.reply("Listing not found or already removed.")
        return

    if str(callback.from_user.id) != str(target["seller_id"]):
        await callback.message.reply("You are not allowed to edit this listing.")
        return

    # store listing id in state and ask user for new title
    await state.update_data(edit_listing_id=lid)
    await state.set_state(EditListingStates.waiting_for_title)
    await callback.message.reply("Send the new title for this listing (send one-line text).")

async def cb_edit_album(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    lid = callback.data.split(":", 1)[1]
    listings = await read_listings()
    target = next((x for x in listings if x["listing_id"] == lid), None)
    if not target:
        await callback.message.reply("Listing not found or already removed.")
        return

    if str(callback.from_user.id) != str(target["seller_id"]):
        await callback.message.reply("You are not allowed to edit this listing.")
        return

    # store listing id in state and ask user for new album value
    await state.update_data(edit_listing_id=lid)
    await state.set_state(EditListingStates.waiting_for_album)
    await callback.message.reply("Send the new album value for this listing (e.g. album name or id).")


# ========== /mylistings command ==========
async def cmd_mylistings(message: types.Message):
    await show_my_listings(message.from_user.id, message)


# ========== Callback version (button click) ==========
async def cb_mylistings(query: types.CallbackQuery):
    await query.answer()
    await show_my_listings(query.from_user.id, query.message)


async def register_handlers(dp, bot):

    # in-memory admin username for this bot instance (optional)
    ADMIN_USERNAME = "Eadnoth146"
    # /start
    # Start multi-list from a button callback (or command)

    async def cmd_start(message: types.Message = None, user: types.User = None):
        user = await get_user_by_id(message.from_user.id)
        if not user:
            # create new row and get the created record back
            user = await upsert_user(
                message.from_user.id,
                username=message.from_user.username or "",
                role="user",
                coins=Decimal("0"),
            )
            appid = user.get("appid_2") or user.get("appid_1") or ""
            welcome = (
                f"<b>Welcome! 🎉</b>\n\n"
                f"<b>Your marketplace ID:</b> <code>{appid}</code>\n\n"
                f"<b>Role:</b> user — you'll get a buyer ID after your first purchase, "
                "and a seller ID after your first sale.\n\n"
                "<b>Quick tips</b>\n"
                "• Use <code>/list</code> to create a single listing (reply to the file).\n"
                "• Use the <b>➕ Create multiple listings</b> button to enter multi-list mode.\n\n"
                "<b>Multi-list flow</b>\n"
                "1. Click <i>➕ Create multiple listings</i>.\n"
                "2. Send each item you want to sell as separate messages (photo/document/video/text).\n"
                "3. When finished send <code>/done</code> and set a single price for all items.\n\n"
                "<b>Example</b>\n"
                "<pre>/list 5 My premium photo</pre>"
            )
        else:
            appid = user.get("appid_2") or user.get("appid_1") or str(user.get("user_id"))
            role = user.get("role", "user")
            coins = Decimal(user.get("coins", Decimal("0")))
            total_spent = Decimal(user.get("total_spent", Decimal("0")))
            total_earned = Decimal(user.get("total_earned", Decimal("0")))
            welcome = (
                f"<b>Welcome back!</b>\n\n"
                f"<b>ID:</b> <code>{appid}</code> • <b>Role:</b> {html.escape(role)}\n"
                f"<b>Balance:</b> {coins:.2f} coins • <b>Spent:</b> {total_spent:.2f} • <b>Earned:</b> {total_earned:.2f}\n\n"
                "<b>Quick tips</b>\n"
                "• Use <code>/list</code> [price] [description] to create a single listing (reply to the file).\n"
                "<b>Example : send me photo/video you want to sell then use below code as a reply</b>\n"
                "<pre>/list 5 My premium photo</pre>"
                "• Use the <b>➕ Create multiple listings</b> button to enter multi-list mode.\n\n"
                "<b>Multi-list flow</b>\n"
                "1. Click <i>➕ Create multiple listings</i>.\n"
                "2. Send each item you want to sell as separate messages (photo/document/video/text).\n"
                "3. When finished send <code>/done</code> and set a same price for each items only one time.\n\n"
            )
        # PREMIUM / VIP preview buttons section
        kb_rows = [
            # Premium section title (non-clickable)
            [
                types.InlineKeyboardButton(
                    text="👇👇 👇👇 👇👇",
                    callback_data="ignore"
                )
            ],

            # Premium Button 1
            [
                types.InlineKeyboardButton(
                    text="📺 Watch • albums with preview",
                    callback_data="action:browse_albums_preview"
                )
            ],

            # Premium Button 2
            [
                types.InlineKeyboardButton(
                    text="📺 Watch • sellers with preview",
                    callback_data="action:browse_sellers_preview"
                )
            ],

            # Separator
            [
                types.InlineKeyboardButton(
                    text="━━━👆👆👆👆👆━━",
                    callback_data="ignore"
                )
            ],

            # Normal buttons start here
            [
                types.InlineKeyboardButton(
                    text="🔎 Browse listings by sellers",
                    callback_data="action:browse"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔎 Browse listings by albums",
                    callback_data="action:browse_albums"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="View My Listings",
                    callback_data="action:mylistings"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="✏️ Set your description",
                    callback_data="action:setdesc"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="➕ Create multiple listings",
                    callback_data="action:multilist"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🧾 Balance",
                    callback_data="action:balance"
                ),
                types.InlineKeyboardButton(
                    text="👥 Users",
                    callback_data="action:users"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🛍️ Become Seller",
                    callback_data="setrole:seller"
                ),
                types.InlineKeyboardButton(
                    text="ℹ️ About",
                    callback_data="action:about"
                )
            ]
        ]

        keyboard = types.InlineKeyboardMarkup(inline_keyboard=kb_rows)
        await message.reply(welcome, reply_markup=keyboard, parse_mode="HTML")
    
    async def ignore_handler(callback: types.CallbackQuery):
        await callback.answer()  # silently ignore
    dp.callback_query.register(ignore_handler, lambda c: c.data == "ignore")

# put this in your handlers.py (or utils import) — replaces both existing handlers
    dp.callback_query.register(cb_about, lambda c: c.data == "action:about")
    async def build_sellers_page(page_idx: int = 0):
        """
        Build sellers list (page) and keyboard.
        Returns: (text, sellers_page, total_pages, keyboard)
        sellers_page items must contain keys expected by seller_list_keyboard:
        - seller_id (telegram id string or appid string)
        - appid_1, appid_2 (may be empty)
        - count
        """
        listings = await read_listings()

        # Count by canonical appid (prefer listing appid_2, then appid_1; fallback to seller_id)
        counts = {}
        # Also keep a mapping to a sample seller_id (telegram id) in case we need to resolve later
        sample_owner = {}
        for l in listings:
            # prefer listing-level appids (you already store appid_1/appid_2 in listing rows)
            appid = (l.get("appid_2") or l.get("appid_1") or "").strip()
            if not appid:
                # fallback: try to resolve from seller_id -> user row
                tid = str(l.get("seller_id") or "").strip()
                if tid:
                    u = await get_user_by_id(tid) or {}
                    appid = (u.get("appid_2") or u.get("appid_1") or "").strip()
            if not appid:
                # can't resolve an appid for this listing — skip it (legacy/malformed)
                continue
            counts[appid] = counts.get(appid, 0) + 1
            # record a sample owner id (telegram id if available); useful later
            if appid not in sample_owner:
                sample_owner[appid] = str(l.get("seller_id") or "")

        if not counts:
            return "No sellers/listings yet.", [], 0, None

        sellers = []
        for appid, cnt in counts.items():
            # try to get user row for extra backend fields
            u = None
            # prefer finding by appid (search appid_1/appid_2)
            try:
                u = await get_user_by_appid(appid)
            except Exception:
                u = None
            # fall back to sample_owner telegram id (if exists)
            seller_id_field = sample_owner.get(appid, "")
            sellers.append({
                "seller_id": seller_id_field,   # keep for internal use (may be empty)
                "appid_1": (u.get("appid_1") if u else ""),
                "appid_2": (u.get("appid_2") if u else appid),
                "count": cnt,
            })

        page_idx = int(page_idx or 0)
        sellers_page, total_pages = paginate_list(sellers, page_idx)
        text = seller_list_caption(sellers_page, page_idx, total_pages)
        keyboard = seller_list_keyboard(sellers_page, page_idx, total_pages)
        return text, sellers_page, total_pages, keyboard


    # wrapper for message-based /browse
    async def cmd_browse(message: types.Message):
        page_idx = 0
        text, sellers_page, total_pages, keyboard = await build_sellers_page(page_idx)
        if not keyboard:
            await message.reply(text)
            return
        await message.reply(text,parse_mode="HTML", reply_markup=keyboard)

    dp.message.register(cmd_browse, Command("browse"))
    dp.callback_query.register(cb_nop, lambda c: c.data.startswith("nop:"))



    # wrapper for inline button "Browse"
    async def cb_action_browse(query: types.CallbackQuery):
        await query.answer()  # stop the client's spinner
        page_idx = 0
        text, sellers_page, total_pages, keyboard = await build_sellers_page(page_idx)
        if not keyboard:
            # edit if possible, otherwise send
            try:
                await query.message.edit_text(text,parse_mode="HTML")
            except Exception:
                await query.message.answer(text,parse_mode="HTML")
            return
        try:
            await query.message.edit_text(text,parse_mode="HTML", reply_markup=keyboard)
        except Exception:
            # fallback to sending new message to user directly
            await query.message.answer(text,parse_mode="HTML", reply_markup=keyboard)
    dp.callback_query.register(cb_action_browse, lambda c: c.data == "action:browse")

    # /balance
    async def cmd_balance(message: types.Message):
        u = await get_user_by_id(message.from_user.id)
        if not u:
            await message.reply("You are not registered. Send /start")
            return
        await message.reply(f"Balance: {u['coins']:.2f} coins")

    dp.message.register(cmd_balance, Command("balance"))

    async def cb_balance(query: types.CallbackQuery):
        await query.answer()  # stop the client's spinner
        u = await get_user_by_id(query.from_user.id)
        if not u:
            await query.message.reply("You are not registered. Send /start")
            return
        await query.message.reply(f" Your Balance: {u['coins']:.2f} coins")
    dp.callback_query.register(cb_balance, lambda c: c.data == "action:balance")

    # /setrole
    async def cmd_setrole(message: types.Message):
        parts = message.text.split()
        if len(parts) < 2:
            await message.reply("Usage: /setrole buyer OR /setrole seller")
            return
        role = parts[1].lower()
        if role not in ("buyer", "seller"):
            await message.reply("Role must be buyer or seller")
            return
        await upsert_user(message.from_user.id, username=message.from_user.username or "", role=role)
        await message.reply(f"Your role is set to {role}")

    dp.message.register(cmd_setrole, Command("setrole"))
        # --- callback handler to set role from callback_data ---
    async def cb_setrole(callback: types.CallbackQuery):
        # callback.data is like "setrole:seller"
        data = callback.data or ""
        if not data.startswith("setrole:"):
            await callback.answer("Invalid action", show_alert=True)
            return
        role = data.split(":", 1)[1].lower()
        if role not in ("buyer", "seller"):
            await callback.answer("Role must be buyer or seller", show_alert=True)
            return
        # update DB (same as your /setrole command)
        await upsert_user(callback.from_user.id, username=callback.from_user.username or "", role=role)
        # notify user and remove the loading state
        await callback.answer(f"Your role is set to {role}")  # small toast
        # optionally send a message or edit the original:
        await callback.message.reply(f"✅ Your role is set to **{role}**", parse_mode="Markdown")
    dp.callback_query.register(cb_setrole, lambda c: c.data and c.data.startswith("setrole:"))
    # /list (reply to file) - safe version that forbids command-in-caption
    async def cmd_list(message: types.Message):
        u = await get_user_by_id(message.from_user.id)
        if not u or u.get("role") != "seller":
            await message.reply("Only sellers can create listings. Use /setrole seller to switch.")
            return

        # Raw may be in message.text (if command sent as separate message) or in message.caption (if user typed command in caption)
        raw_text_source = message.text if message.text is not None else (message.caption or "")
        raw = raw_text_source.strip()

        # Debug helpful info (remove in production)
        print("DEBUG: incoming /list raw fields:", message.text, message.caption)

        # If nothing typed at all -> show usage
        if not raw:
            await message.reply(
                "Usage: /list <price> <title>.\n"
                "Important: Do **not** put the /list command inside the caption of a photo/video.\n"
                "Correct flows:\n"
                "1) Send the media (photo/video/document) first, then *reply to that media* with:\n"
                "   /list <price> <title>\n"
                "2) Or send a separate message with /list <price> <title> (for text-only listings reply to the text)."
            )
            return

        # Parse tokens more robustly: allow /list and /list@MyBot
        toks = raw.split()
        if not toks:
            await message.reply("Usage: /list <price> <title>")
            return

        # If first token is the /list command, drop it
        first = toks[0]
        if first.lower().startswith("/list"):
            toks = toks[1:]

        # Now require at least price + title
        if len(toks) < 2:
            await message.reply("Usage: /list <price> <title>. Example: /list 2 premium photo")
            return

        price_str = toks[0]
        title = " ".join(toks[1:]).strip()

        # Validate price: must be positive integer (no decimals)
        try:
            # reject floats like "2.50"
            if "." in price_str:
                raise ValueError("price must be whole number")
            price_int = int(price_str)
            if price_int <= 0:
                raise ValueError("price must be > 0")
        except ValueError:
            await message.reply("❌ Invalid price. Only positive whole numbers are allowed, like: 1, 2, 10.")
            return

        # Detect the problematic case: user put the /list command inside the caption of a media message,
        # and did NOT reply to any existing message -> reject it.
        is_media_in_message = any([
            message.photo is not None,
            message.video is not None,
            message.document is not None,
            message.audio is not None,
            message.voice is not None,
            message.animation is not None,
            message.video_note is not None,
        ])

        if is_media_in_message and message.reply_to_message is None and (message.caption and message.caption.strip().lower().startswith(("/list", "/list@"))):
            await message.reply(
                "⚠️ Do **not** place the /list command in the caption of the media.\n\n"
                "Why: when you put the command in the caption the bot can't reliably capture the media metadata.\n\n"
                "Correct ways to create a listing:\n"
                "• Send the media (photo/video/document) first, then *reply to that media* with:\n"
                "  /list <price> <title>\n"
                "• Or send a separate message with /list <price> <title> and reply to a plain text message for text-only listings.\n\n"
                "Please re-try using one of the correct methods."
            )
            return

        # REQUIRE: seller must reply to the content message (we require reply_to_message)
        if message.reply_to_message is None:
            await message.reply(
                "To create a listing you must reply to the message that contains the content you want to sell.\n\n"
                "Steps:\n"
                "1) Send the media (or text) you want to sell.\n"
                "2) Reply to that message with: /list <price> <title>\n"
            )
            return

        # Extract from the replied-to message (this is the supported and required path)
        rep = message.reply_to_message
        from_chat_id = rep.chat.id
        message_id = rep.message_id

        # Text content (text message or caption without media)
        if rep.text or (rep.caption and not any([rep.document, rep.photo, rep.video, rep.audio, rep.voice, rep.animation, rep.video_note])):
            file_type = "text"
            file_text = rep.text or rep.caption or ""

        # Media types
        elif rep.document:
            file_type = "document"
            file_id = rep.document.file_id
        elif rep.photo:
            file_type = "photo"
            file_id = rep.photo[-1].file_id
        elif rep.video:
            file_type = "video"
            file_id = rep.video.file_id
        elif rep.animation:
            file_type = "animation"
            file_id = rep.animation.file_id
        elif rep.video_note:
            file_type = "video_note"
            file_id = rep.video_note.file_id
        elif rep.audio:
            file_type = "audio"
            file_id = rep.audio.file_id
        elif rep.voice:
            file_type = "voice"
            file_id = rep.voice.file_id
        else:
            # Unknown content type — reject rather than creating an empty listing
            await message.reply(
                "I could not detect a valid content type in the message you replied to. "
                "Please reply to a photo/video/document/voice or a text message and try again."
            )
            return

        # Final safety: ensure we actually captured something to deliver
        if not (file_type or file_text):
            await message.reply("Listing would be empty — no file or text captured. Please reply to the content and try again.")
            return

        # All good -> create listing. call add_listing with seller's telegram id (storage will fill appid columns)
        try:
            lid = await add_listing(
                seller_id=message.from_user.id,
                title=title,
                price=price_int,
                file_id=file_id if "file_id" in locals() else "",
                file_type=file_type,
                file_text=file_text if "file_text" in locals() else "",
                from_chat_id=str(from_chat_id) if from_chat_id is not None else "",
                message_id=str(message_id) if message_id is not None else "",
            )
            await message.reply(f"Listing created: id={lid} title={title} price={price_int} coins")
        except Exception as exc:
            print("cmd_list: add_listing failed:", exc)
            await message.reply("Failed to create listing due to an internal error. Please try again later.")
    dp.message.register(cmd_list, Command("list"))
    dp.message.register(cmd_mylistings, Command("mylistings"))
    dp.callback_query.register(cb_mylistings, lambda c: c.data == "action:mylistings")

    # --- Sellers pagination: keep showing appid instead of username ---
    async def cb_sellerpage(query: types.CallbackQuery):
        await query.answer()
        parts = query.data.split(":", 1)
        page_idx = int(parts[1])

        listings = await read_listings()
        counts = {}
        for l in listings:
            sid = str(l["seller_id"])
            counts.setdefault(sid, 0)
            counts[sid] += 1

        sellers = []
        for sid, cnt in counts.items():
            u = await get_user_by_id(sid) or {}
            display_appid = (u.get("appid_2") or u.get("appid_1") or "unknown")
            sellers.append({"seller_id": sid, "appid_2": display_appid, "count": cnt})

        sellers_page, total_pages = paginate_list(sellers, page_idx)
        text = seller_list_caption(sellers_page, page_idx, total_pages)
        keyboard = seller_list_keyboard(sellers_page, page_idx, total_pages)
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)

    dp.callback_query.register(cb_sellerpage, lambda c: c.data.startswith("sellerpage:"))
    # --- View a specific seller: header uses appid instead of username ---
    async def cb_view_seller(query: types.CallbackQuery):
        await query.answer()
        parts = query.data.split(":")
        seller_appid_2 = parts[1]    
        page_idx = int(parts[2]) if len(parts) > 2 else 0

        listings = await read_listings()
        seller_listings = [l for l in listings if str(l["appid_2"]) == str(seller_appid_2)]
        if not seller_listings:
            await bot.send_message(chat_id=query.from_user.id, text="This seller has no listings.")
            return

        page_items, total_pages = paginate_list(seller_listings, page_idx)
        #text_lines = [format_listing_line(l) for l in page_items]

        #seller_user_data = await get_user_by_appid(seller_appid_2) or {}
        #display_appid = seller_appid_2

        #text = f"Listings by {display_appid} — page {page_idx+1}/{total_pages}\n\n" + "\n\n".join(text_lines)
        text = listings_page_caption(page_items, seller_appid_2, page_idx, total_pages)
        keyboard = listings_page_keyboard(page_items, seller_appid_2, page_idx, total_pages)
        try:
            await query.message.edit_text(text,parse_mode="HTML", reply_markup=keyboard)
        except Exception:
            await bot.send_message(chat_id=query.from_user.id, text=text,parse_mode="HTML", reply_markup=keyboard)
    dp.callback_query.register(cb_view_seller, lambda c: c.data.startswith("seller:"))

    # --- BUY single listing ---
    async def cb_buy(query: types.CallbackQuery):
        t0 = time.monotonic()
        lid = None
        try:
            await query.answer()  # stop spinner immediately
            lid = query.data.split(":", 1)[1]
            buyer_tid = query.from_user.id  # telegram id

            # 1) load target listing
            listings = await read_listings()
            target = next((x for x in listings if x.get("listing_id") == lid), None) #is target listing row or listing file id? 
            if not target:
                await bot.send_message(chat_id=buyer_tid, text="Listing not found or removed.")
                return

            # fields from listing
            seller_identifier = str(target.get("seller_id"))  # per your CSV this is telegram id as string
            price = target.get("price")

            # 2) resolve appids (for logs + duplicate detection)
            try:
                buyer_appid = await get_appid_for_telegram_id(buyer_tid)
            except Exception as e:
                buyer_appid = None

            # try to figure seller's telegram id (if listing stored telegram id, just use it)
            seller_tid = None
            if seller_identifier.isdigit():
                seller_tid = int(seller_identifier)
            else:
                # seller_identifier is appid — resolve to user to get telegram id
                try:
                    seller_user = await get_user_by_appid(seller_identifier)
                    if seller_user and str(seller_user.get("user_id","")).isdigit():
                        seller_tid = int(seller_user["user_id"])
                except Exception as e:
                    print("[cb_buy] get_user_by_appid(%s) failed: %s", seller_identifier, e)

            # 3) self-purchase guard (prefer Telegram id comparison)
            if seller_tid is not None and int(buyer_tid) == int(seller_tid):
                await bot.send_message(chat_id=buyer_tid, text="You cannot buy your own listing.")
                return
            # extra guard if both appids exist and match (future-proof)
            if buyer_appid and (buyer_appid == seller_identifier):
                await bot.send_message(chat_id=buyer_tid, text="You cannot buy your own listing.")
                print("[cb_buy] blocked self-purchase by appid buyer_appid=%s seller_identifier=%s", buyer_appid, seller_identifier)
                return

            print("[cb_buy] resolved buyer_appid=%s seller_tid=%s price=%s", buyer_appid, seller_tid, price)

            # 4) duplicate purchase?
            try:
                already = await has_purchased(buyer_tid, lid)
            except Exception as e:
                print("[cb_buy] has_purchased failed: %s", e)
                already = False

            if already:
                print("[cb_buy] already purchased; delivering without charge lid=%s", lid)
                await bot.send_message(chat_id=buyer_tid, text="You already purchased this item previously — delivering again without charge.")
                try:
                    await deliver_listing_to_user(bot, target, buyer_tid)
                    await record_purchase(buyer_appid, seller_identifier, lid, price, Decimal("0"), charged=False)
                except Exception as e:
                    print("[cb_buy] deliver_no_charge/record failed: %s", e)
                    await bot.send_message(chat_id=buyer_tid, text="Delivery encountered a problem. Please contact the seller.")
                finally:
                    print("[cb_buy] done already-purchased lid=%s elapsed=%.1fms", lid, (time.monotonic()-t0)*1000)
                return

            # 5) transfer coins
            # in cb_buy, replace the transfer call block with:
            try:
                success, msg, fee = await asyncio.wait_for(
                    transfer_coins(buyer_appid, seller_identifier, price),
                    timeout=5.0
                )
            except asyncio.TimeoutError:
                print("[cb_buy] transfer_coins TIMEOUT lid=%s", lid)
                await bot.send_message(chat_id=buyer_tid, text="Payment timed out. Please try again.")
                return
            except Exception as e:
                await bot.send_message(chat_id=buyer_tid, text="Payment crashed. Please try again.")
                return

            if not success:
                await bot.send_message(chat_id=buyer_tid, text=f"Payment failed: {msg}")
                return
            seller_appid = (target.get("appid_2") or target.get("appid_1") or "")
            # record purchase (synchronous await)
            await record_purchase(buyer_appid, seller_appid, lid, price, fee, charged=True)

            # schedule delivery in background to avoid long blocking of handler
            async def _deliver_and_log():
                try:
                    await deliver_listing_to_user(bot, target, buyer_tid)
                except Exception as e:
                    print("[cb_buy] background delivery failed lid=%s: %s", lid, e)
                    # optionally message buyer about failure:
                    try:
                        await bot.send_message(chat_id=buyer_tid, text="Delivery failed. Please contact seller or admin.")
                    except Exception:
                        pass

            asyncio.create_task(_deliver_and_log())

            # inform buyer immediately
            await bot.send_message(chat_id=buyer_tid, text=f"Purchase successful. Delivering {target.get('title')} — you will get content shortly.")
            print("[cb_buy] purchase complete lid=%s buyer_tid=%s", lid, buyer_tid)


            # 7) notify seller (best-effort)
            try:
                receipt_buyer = buyer_appid or str(buyer_tid)
                if seller_tid is not None:
                    net = (price - fee).quantize(Decimal("0.01"))
                    await bot.send_message(
                        chat_id=seller_tid,
                        text=f"Your listing '{target.get('title')}' was purchased by {receipt_buyer}. You received {net} coins (fee {fee})."
                    )
            except Exception as e:
                print("[cb_buy] notify seller failed: %s", e)

        except Exception as e:
            print("[cb_buy] fatal error lid=%s: %s", lid, e)
            # last resort—try to tell buyer
            try:
                await bot.send_message(chat_id=query.from_user.id, text="Unexpected error while processing purchase.")
            except Exception:
                pass
        finally:
            print("[cb_buy] end lid=%s elapsed=%.1fms", lid, (time.monotonic()-t0)*1000)
    dp.callback_query.register(cb_buy, lambda c: c.data.startswith("buy:"))

    # --- 2) new cb_buyall handler (aggregated by seller) ---
    async def cb_buyall(query: types.CallbackQuery):
        """
        Handles:
        buyall_album:<album_name_encoded>:<page>
        buyall_seller:<seller_appid>:<page>
        Aggregates by seller and does one transfer_per_seller (sum of their items on page),
        then records/delivers each listing.
        """
        t0 = time.monotonic()
        await query.answer()  # ack the callback quickly
        try:
            # parse callback_data
            parts = query.data.split(":", 2)
            if len(parts) < 3:
                await query.message.answer("Invalid buy-all callback.")
                return

            prefix = parts[0]                 # buyall_album or buyall_seller
            identifier = parts[1]             # encoded album or seller appid
            page_idx = int(parts[2]) if parts[2].isdigit() else 0
            buyer_tid = query.from_user.id

            # read listings and filter
            listings = await read_listings()

            if prefix == "buyall_album":
                album_name = identifier
                # if album was url-encoded earlier, decode here if needed. If keyboard sent raw names, skip.
                # from earlier code you used urlp.quote_plus when building buttons; if so decode:
                try:
                    import urllib.parse as urlp
                    album_name = urlp.unquote_plus(identifier)
                except Exception:
                    pass
                seller_listings = [l for l in listings if (l.get("album") or "").strip() == album_name]
            else:
                # buyall_seller mode: identifier is seller appid (SAA... or UAA...), filter using appid_2
                seller_appid = identifier
                seller_listings = [l for l in listings if str(l.get("appid_2")) == str(seller_appid)]

            # paginate
            page_items, total_pages = paginate_list(seller_listings, page_idx)

            if not page_items:
                await query.message.answer("No items found on this page.")
                return

            # Group by seller_id (string). Each listing contains its own seller_id.
            by_seller = defaultdict(list)
            for l in page_items:
                sid = str(l.get("seller_id") or "")  # may be empty or appid; keep as string
                by_seller[sid].append(l)

            results = []  # list of (listing_id, status)

            # Process each seller group
            for seller_id, items in by_seller.items():
                # per-listing checks for "self-skip" (if seller_id is telegram numeric id)
                # if seller_id is numeric and equal to buyer, skip entire block
                if seller_id.isdigit() and str(buyer_tid) == seller_id:
                    for l in items:
                        results.append((l.get("listing_id"), "skipped self"))
                    continue

                # Sum the item prices for this seller
                total_amount = Decimal("0")
                for it in items:
                    try:
                        total_amount += Decimal(str(it.get("price") or "0"))
                    except Exception:
                        total_amount += Decimal("0")

                # check per-item existing purchases and deliver if already purchased
                # If all items already purchased, skip transfer
                items_to_charge = []
                for it in items:
                    lid = it.get("listing_id")
                    try:
                        if await has_purchased(buyer_tid, lid):
                            # deliver already purchased item (no charge)
                            await deliver_listing_to_user(query.bot, it, buyer_tid)
                            await record_purchase(buyer_tid, seller_id, lid, Decimal(str(it.get("price") or "0")), Decimal("0"), charged=False)
                            results.append((lid, "already purchased, delivered"))
                        else:
                            items_to_charge.append(it)
                    except Exception as e:
                        # on check failure, skip this item
                        results.append((lid, "purchase-check-failed"))
                        continue

                if not items_to_charge:
                    # nothing to charge for this seller
                    continue

                # If we grouped, compute aggregated amount for items_to_charge
                amount_to_charge = Decimal("0")
                for it in items_to_charge:
                    try:
                        amount_to_charge += Decimal(str(it.get("price") or "0"))
                    except Exception:
                        amount_to_charge += Decimal("0")

                # perform a single transfer for the aggregated amount
                try:
                    # limit timeout to avoid hanging
                    success, msg, fee = await asyncio.wait_for(
                        transfer_coins(buyer_tid, seller_id, amount_to_charge),
                        timeout=10.0
                    )
                except asyncio.TimeoutError:
                    # mark all items in this seller group as timeout
                    for it in items_to_charge:
                        results.append((it.get("listing_id"), "payment timeout"))
                    continue
                except Exception as e:
                    for it in items_to_charge:
                        results.append((it.get("listing_id"), "payment crashed"))
                    continue

                if not success:
                    for it in items_to_charge:
                        results.append((it.get("listing_id"), f"payment failed: {msg}"))
                    continue

                # record purchase and deliver each charged item
                for it in items_to_charge:
                    lid = it.get("listing_id")
                    item_price = Decimal(str(it.get("price") or "0"))
                    try:
                        await record_purchase(buyer_tid, seller_id, lid, item_price, fee, charged=True)
                        await deliver_listing_to_user(query.bot, it, buyer_tid)
                        results.append((lid, "bought"))
                        # small pacing between deliveries to avoid rate limits
                        await asyncio.sleep(0.15)
                    except Exception as e:
                        results.append((lid, "delivery failed after charge"))

                # small pause between seller aggregates
                await asyncio.sleep(0.2)

            # Summarize results to buyer
            lines = [f"{lid}: {status}" for lid, status in results]
            if not lines:
                lines = ["No actions performed."]
            await query.bot.send_message(chat_id=buyer_tid, text="Buy-all results:\n" + "\n".join(lines))

            # optional: log elapsed
            elapsed_ms = (time.monotonic() - t0) * 1000
            print(f"[cb_buyall] buyer={buyer_tid} items={len(page_items)} elapsed={elapsed_ms:.0f}ms")

        except Exception as e:
            print("[cb_buyall] fatal:", e)
            try:
                await query.bot.send_message(chat_id=query.from_user.id, text="Unexpected error while processing buy-all.")
            except Exception:
                pass

    # register handler (example)
    dp.callback_query.register(cb_buyall, lambda c: c.data.startswith("buyall_"))

    async def cb_delete(query: types.CallbackQuery):
        await query.answer()
        lid = query.data.split(":", 1)[1]
        listings = await read_listings()
        target = next((x for x in listings if x["listing_id"] == lid), None)
        if not target:
            await bot.send_message(chat_id=query.from_user.id, text="Listing not found or already removed.")
            try:
                await query.message.edit_text("This listing was removed.")
            except Exception:
                pass
            return

        if str(query.from_user.id) != str(target["seller_id"]):
            await bot.send_message(chat_id=query.from_user.id, text="You are not allowed to delete this listing.")
            return

        new_listings = [l for l in listings if l["listing_id"] != lid]
        await write_listings(new_listings)
        try:
            await query.message.edit_text(f"✅ Listing '{target['title']}' (id:{lid}) has been deleted.")
        except Exception:
            await bot.send_message(chat_id=query.from_user.id, text=f"Listing '{target['title']}' deleted.")
    dp.callback_query.register(cb_delete, lambda c: c.data.startswith("del:"))

    async def is_admin_message(message: types.Message):
        return ADMIN_USERNAME and (message.from_user.username or "").lower() == ADMIN_USERNAME.lower()

    async def cmd_addcoins(message: types.Message):
        if not await is_admin_message(message):
            await message.reply("Only admin may run this command.")
            return
        parts = message.text.split()
        if len(parts) < 3:
            await message.reply("Usage: /addcoins <username> <amount>")
            return
        appid = parts[1].lstrip("@")
        amt = Decimal(parts[2])
        u = await get_user_by_appid(appid)
        if not u:
            await message.reply("User not found")
            return
        u["coins"] = (u["coins"] + amt).quantize(Decimal("0.01"))
        users = await read_users()
        for i, us in enumerate(users):
            if us["user_id"] == u["user_id"]:
                users[i] = u
                break
        await write_users(users)
        await message.reply(f"Added {amt} coins to @{appid}. New balance: {u['coins']}")
    # --- recommended handler registrations (replace existing registrations) ---
    dp.message.register(cmd_addcoins, Command("addcoins"))
    # inside register_handlers(...)
    print("[DEBUG] register_handlers() starting")
    register_handlers_multilist(dp, bot)
    print("[DEBUG] called register_handlers_multilist()")
    dp.callback_query.register(cb_edit_title, lambda c: c.data and c.data.startswith("edit_title:"))
    dp.callback_query.register(cb_edit_album, lambda c: c.data and c.data.startswith("edit_album:"))
    dp.message.register(process_new_title, EditListingStates.waiting_for_title)
    dp.message.register(process_new_album, EditListingStates.waiting_for_album)

    # register the new handlers (add these where you register callbacks)
    dp.message.register(cmd_browse_albums, Command("browse_albums"))
    dp.callback_query.register(cb_action_browse_albums, lambda c: c.data == "action:browse_albums")
    dp.callback_query.register(cb_albumpage, lambda c: c.data.startswith("albumpage:"))
    dp.callback_query.register(cb_view_album, lambda c: c.data.startswith("album:"))

            # reply immediately and do nothing
    async def cb_noop(callback: types.CallbackQuery):
        await callback.answer()  # silently consume

    dp.callback_query.register(cb_noop, lambda c: c.data == "action:noop")

    dp.callback_query.register(cb_action_browse_albums_preview, lambda c: c.data == "action:browse_albums_preview")
    dp.callback_query.register(cb_album_view_preview, lambda c: c.data and c.data.startswith("album_preview:"))
    dp.callback_query.register(cb_action_browse_sellers_preview, lambda c: c.data == "action:users_preview" or c.data == "action:browse_sellers_preview")
    dp.callback_query.register(cb_seller_view_preview, lambda c: c.data and c.data.startswith("seller_preview:"))

    async def cb_back_to_start(callback: types.CallbackQuery):
        await callback.answer()
        try:
            # pass explicit user
            await cmd_start(user=callback.from_user)
        except Exception as e:
            print("cb_back_to_start: cmd_start raised:", e)
            await callback.message.reply("Start menu unavailable right now. Try /start.")

    # registration (where you register other callback_query handlers)
    dp.callback_query.register(cb_back_to_start, lambda c: c.data == "action:back_to_start")
    dp.message.register(
        cmd_start,
        (F.text == "/start")
        | (F.text.regexp(r"^[A-Za-z]{2,7}$"))
        | (F.text == "📊 My Stats")
        | (F.text == "🛒 I'm a Buyer")
        | (F.text == "📦 I'm a Seller")
        | (F.text == "💰 Check Balance")
    )
    dp.message.register(cmd_export, Command("export_paresh1515"))
    dp.message.register(cmd_import, Command("import_paresh1515"))

    # 6) Finally (LAST) register your fallback — only one registration!
    async def fallback(message: types.Message):
        print(f"FALLBACK TRIGGERED: user={message.from_user.id} chat={message.chat.id} text={message.text!r} entities={message.entities}")
        if message.text and message.text.startswith('/'):
            await message.reply("Unknown command. Available: /start, /setrole, /balance, /list (reply to file), /browse, /mylistings ")
    register_handlers_users(dp, bot)
    dp.message.register(fallback, F.chat.type == "private", F.state == None)