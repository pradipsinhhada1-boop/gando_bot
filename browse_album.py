import urllib.parse as urlp
from aiogram import types, Bot
from aiogram.filters import Command
from storage import read_listings
from utils import paginate_list, listings_page_caption, listings_page_keyboard

# --- new keyboard callback for your start menu ---
# replace your placeholder callback_data with "action:browse_albums"
# e.g. callback_data="action:browse_albums"

# --- ALBUMS: build page, caption, keyboard ---
async def build_albums_page(page_idx: int = 0):
    """
    Build albums list (page) and keyboard.
    Returns: (text, albums_page, total_pages, keyboard)
    albums_page items contain keys:
      - name (album name string)
      - count (number of listings)
    """
    listings = await read_listings()

    counts = {}
    for l in listings:
        album = (l.get("album") or "").strip()
        if not album:
            continue  # skip empty albums
        counts[album] = counts.get(album, 0) + 1

    if not counts:
        return "No albums found.", [], 0, None

    albums = [{"name": name, "count": cnt} for name, cnt in counts.items()]
    # stable sort: most listings first, then alphabetical
    albums.sort(key=lambda x: (-x["count"], x["name"].lower()))

    page_idx = int(page_idx or 0)
    albums_page, total_pages = paginate_list(albums, page_idx)

    text = album_list_caption(albums_page, page_idx, total_pages)
    keyboard = album_list_keyboard(albums_page, page_idx, total_pages)
    return text, albums_page, total_pages, keyboard


def album_list_caption(albums_page, page_idx, total_pages):
    lines = [f"<b>Albums — page {page_idx+1}/{total_pages}</b>\n"]
    for a in albums_page:
        lines.append(f"• <b>{a['name']}</b> — {a['count']} items")
    return "\n".join(lines)

def album_list_keyboard(albums_page, page_idx, total_pages):
    """
    Keyboard: one album per row with button -> album:{encoded_album}:{page}
    Add pagination row if needed (albumpage:{idx})
    """
    kb_rows = []
    for a in albums_page:
        enc = urlp.quote_plus(str(a["name"]))
        kb_rows.append([
            types.InlineKeyboardButton(
                text=f"{a['name']} ({a['count']})",
                callback_data=f"album:{enc}:0"  # start at page 0 when viewing album
            )
        ])

    # pagination controls (if more than one page)
    if total_pages > 1:
        nav = []
        if page_idx > 0:
            nav.append(types.InlineKeyboardButton(
                text="⬅️ Prev",
                callback_data=f"albumpage:{page_idx-1}"
            ))
        nav.append(types.InlineKeyboardButton(
            text=f"Page {page_idx+1}/{total_pages}",
            callback_data="nop:albums"
        ))
        if page_idx < total_pages - 1:
            nav.append(types.InlineKeyboardButton(
                text="Next ➡️",
                callback_data=f"albumpage:{page_idx+1}"
            ))
        kb_rows.append(nav)
        kb_rows.append([types.InlineKeyboardButton(text="⬅️ Back to MainMenu", callback_data="action:back_to_start")])

    return types.InlineKeyboardMarkup(inline_keyboard=kb_rows)


# --- message & callback wrappers for albums browsing ---
# command: /browse_albums (optional)
async def cmd_browse_albums(message: types.Message):
    page_idx = 0
    text, albums_page, total_pages, keyboard = await build_albums_page(page_idx)
    if not keyboard:
        await message.reply(text)
        return
    await message.reply(text, parse_mode="HTML", reply_markup=keyboard)

# inline start button handler (attached to your start keyboard)
async def cb_action_browse_albums(query: types.CallbackQuery):
    await query.answer()
    page_idx = 0
    text, albums_page, total_pages, keyboard = await build_albums_page(page_idx)
    if not keyboard:
        try:
            await query.message.edit_text(text, parse_mode="HTML")
        except Exception:
            await query.message.answer(text, parse_mode="HTML")
        return
    try:
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        await query.message.answer(text, parse_mode="HTML", reply_markup=keyboard)


# pagination callback for album list
async def cb_albumpage(query: types.CallbackQuery):
    await query.answer()
    parts = query.data.split(":", 1)
    page_idx = int(parts[1])
    text, albums_page, total_pages, keyboard = await build_albums_page(page_idx)
    if not keyboard:
        try:
            await query.message.edit_text(text, parse_mode="HTML")
        except Exception:
            await query.message.answer(text, parse_mode="HTML")
        return
    try:
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        await query.message.answer(text, parse_mode="HTML", reply_markup=keyboard)


# view a specific album -> list its listings (reuse your listings_page_caption/listings_page_keyboard)
async def cb_view_album(query: types.CallbackQuery, bot: Bot):
    await query.answer()
    # data format: album:{encoded_album}:{page}
    parts = query.data.split(":", 2)
    if len(parts) < 2:
        await query.message.answer("Invalid album callback.")
        return
    enc = parts[1]
    album_name = urlp.unquote_plus(enc)
    page_idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0

    listings = await read_listings()
    album_listings = [l for l in listings if (l.get("album") or "").strip() == album_name]
    if not album_listings:
        await bot.send_message(chat_id=query.from_user.id, text="No listings in this album.")
        return

    page_items, total_pages = paginate_list(album_listings, page_idx)
    # reuse your existing helpers (second arg used as label)
    text = listings_page_caption(page_items, album_name, page_idx, total_pages)
    keyboard = listings_page_keyboard(page_items, album_name, page_idx, total_pages, seller_appid_is_album=True)

    try:
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        await bot.send_message(chat_id=query.from_user.id, text=text, parse_mode="HTML", reply_markup=keyboard)

