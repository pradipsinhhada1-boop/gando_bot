"""
storage.py
CSV storage layer for users, listings, and ledger.
All filesystem access centralized here.
"""
# storage.py
from decimal import Decimal
from datetime import datetime
import csv
import os
import asyncio
import uuid
from datetime import datetime
import aiosqlite

from typing import List, Dict
from pathlib import Path

# storage.py
import aiosqlite
from pathlib import Path
import asyncio

DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"
os.makedirs(DATA_DIR, exist_ok=True)

async def init_db():
    # Just ensure DB file exists and PRAGMA settings are applied.
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("PRAGMA foreign_keys = ON;")
        await conn.commit()
lock = asyncio.Lock()

# --- USERS using aiosqlite ---

async def read_users() -> List[Dict]:
    """
    Return list of user dicts. Decimal fields converted to Decimal objects.
    """
    async with lock:
        rows = []
        if not DB_PATH.exists():
            return rows
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute("SELECT * FROM users") as cur:
                async for r in cur:
                    # r is a mapping-like Row
                    u = dict(r)
                    try:
                        u["coins"] = Decimal(u.get("coins") or "0")
                    except Exception:
                        u["coins"] = Decimal("0")
                    try:
                        u["total_spent"] = Decimal(u.get("total_spent") or "0")
                    except Exception:
                        u["total_spent"] = Decimal("0")
                    try:
                        u["total_earned"] = Decimal(u.get("total_earned") or "0")
                    except Exception:
                        u["total_earned"] = Decimal("0")

                    u["appid_1"] = u.get("appid_1") or ""
                    u["appid_2"] = u.get("appid_2") or ""
                    u["username"] = u.get("username") or ""
                    u["role"] = u.get("role") or ""
                    u["desc"] = u.get("desc") or ""
                    u["registered_at"] = u.get("registered_at") or ""
                    rows.append(u)
        return rows

async def write_users(users: List[Dict]):
    """
    Replace users table contents with provided list.
    (Provided for compatibility — prefer upsert_user for single-row updates.)
    """
    async with lock:
        # simple strategy: transactional replace
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            await conn.execute("BEGIN")
            # Delete and re-insert (keeps things simple and consistent with CSV semantics)
            await conn.execute("DELETE FROM users")
            insert_sql = """
                INSERT INTO users (
                    user_id, username, role, coins, appid_1, appid_2, total_spent, total_earned, desc, registered_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
            """
            params = []
            for u in users:
                params.append((
                    str(u.get("user_id", "")),
                    u.get("username", "") or "",
                    u.get("role", "") or "",
                    str(u.get("coins", Decimal("0"))),
                    u.get("appid_1", "") or "",
                    u.get("appid_2", "") or "",
                    str(u.get("total_spent", Decimal("0"))),
                    str(u.get("total_earned", Decimal("0"))),
                    u.get("desc", "") or "",
                    u.get("registered_at", "") or "",
                ))
            if params:
                await conn.executemany(insert_sql, params)
            await conn.commit()

async def upsert_user(user_id, username=None, role=None, coins=None, desc=None, ensure_appid1=True):
    """
    Create or update a user row by Telegram user_id (async SQLite).
    Returns the user dict after write.
    """
    user_id_str = str(user_id)
    async with lock:
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            conn.row_factory = aiosqlite.Row
            # check existing
            async with conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id_str,)) as cur:
                row = await cur.fetchone()

            if row is None:
                # need existing appid_1 values (for next appid)
                existing_appids = []
                if ensure_appid1:
                    async with conn.execute("SELECT appid_1 FROM users WHERE appid_1 IS NOT NULL AND appid_1 != ''") as cur2:
                        async for r in cur2:
                            v = r[0]
                            if v:
                                existing_appids.append(v)

                    # use your existing _next_appid helper if available:
                    try:
                        new_appid1 = _next_appid("UAA", existing_appids)
                    except Exception:
                        # fallback simple generator: UAA + zero-padded count+1
                        idx = len(existing_appids) + 1
                        new_appid1 = f"UAA{idx:04d}"
                else:
                    new_appid1 = ""

                new_user = {
                    "user_id": user_id_str,
                    "username": username or "",
                    "role": role or "user",
                    "coins": Decimal(coins) if coins is not None else Decimal("0"),
                    "appid_1": new_appid1,
                    "appid_2": "", 
                    "total_spent": Decimal("0"),
                    "total_earned": Decimal("0"),
                    "desc": desc or "",
                    "registered_at": datetime.utcnow().isoformat(),
                }

                await conn.execute("""
                    INSERT INTO users (user_id, username, role, coins, appid_1, appid_2, total_spent, total_earned, desc, registered_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    new_user["user_id"],
                    new_user["username"],
                    new_user["role"],
                    str(new_user["coins"]),
                    new_user["appid_1"],
                    new_user["appid_2"],
                    str(new_user["total_spent"]),
                    str(new_user["total_earned"]),
                    new_user["desc"],
                    new_user["registered_at"],
                ))
                await conn.commit()
                # return Python-friendly types
                return new_user

            # existing user -> update fields provided
            u = dict(row)
            # normalize numerics
            try:
                u["coins"] = Decimal(u.get("coins") or "0")
            except Exception:
                u["coins"] = Decimal("0")
            try:
                u["total_spent"] = Decimal(u.get("total_spent") or "0")
            except Exception:
                u["total_spent"] = Decimal("0")
            try:
                u["total_earned"] = Decimal(u.get("total_earned") or "0")
            except Exception:
                u["total_earned"] = Decimal("0")

            if username is not None:
                u["username"] = username
            if role is not None:
                u["role"] = role
            if coins is not None:
                u["coins"] = Decimal(coins)
            if desc is not None:
                u["desc"] = desc

            # ensure appid_1 if requested
            if ensure_appid1 and not (u.get("appid_1") or "").strip():
                existing_appids = []
                async with conn.execute("SELECT appid_1 FROM users WHERE appid_1 IS NOT NULL AND appid_1 != ''") as cur2:
                    async for r in cur2:
                        v = r[0]
                        if v:
                            existing_appids.append(v)
                try:
                    u["appid_1"] = _next_appid("UAA", existing_appids)
                except Exception:
                    idx = len(existing_appids) + 1
                    u["appid_1"] = f"UAA{idx:04d}"

            # persist updates (only changed columns)
            await conn.execute("""
                UPDATE users SET username = ?, role = ?, coins = ?, desc = ?, appid_1 = ?
                WHERE user_id = ?
            """, (
                u.get("username") or "",
                u.get("role") or "",
                str(u.get("coins") or Decimal("0")),
                u.get("desc") or "",
                u.get("appid_1") or "",
                user_id_str
            ))
            await conn.commit()

            # normalize types for return
            u["coins"] = Decimal(str(u.get("coins") or "0"))
            u["total_spent"] = Decimal(str(u.get("total_spent") or "0"))
            u["total_earned"] = Decimal(str(u.get("total_earned") or "0"))
            u["appid_1"] = u.get("appid_1") or ""
            u["appid_2"] = u.get("appid_2") or ""
            u["username"] = u.get("username") or ""
            u["role"] = u.get("role") or ""
            u["desc"] = u.get("desc") or ""
            u["registered_at"] = u.get("registered_at") or ""

            return u

# DB_PATH and lock assumed to exist (Path object and asyncio.Lock)
# from pathlib import Path
# DB_PATH = Path("gando") / "gando.db"

# --- helper: find by appid or telegram id (SQL versions) ---
async def get_user_by_appid(appid: str):
    if not appid:
        return None
    async with lock:
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            conn.row_factory = aiosqlite.Row
            # search either appid_1 or appid_2
            async with conn.execute(
                "SELECT * FROM users WHERE appid_1 = ? OR appid_2 = ? LIMIT 1",
                (appid, appid)
            ) as cur:
                row = await cur.fetchone()
                if not row:
                    return None
                u = dict(row)
                # convert numeric fields
                try:
                    u["coins"] = Decimal(u.get("coins") or "0")
                except Exception:
                    u["coins"] = Decimal("0")
                try:
                    u["total_spent"] = Decimal(u.get("total_spent") or "0")
                except Exception:
                    u["total_spent"] = Decimal("0")
                try:
                    u["total_earned"] = Decimal(u.get("total_earned") or "0")
                except Exception:
                    u["total_earned"] = Decimal("0")
                # normalize strings
                u["appid_1"] = u.get("appid_1") or ""
                u["appid_2"] = u.get("appid_2") or ""
                u["username"] = u.get("username") or ""
                u["role"] = u.get("role") or ""
                u["desc"] = u.get("desc") or ""
                u["registered_at"] = u.get("registered_at") or ""
                return u


async def get_user_by_id(user_id):
    if user_id is None:
        return None
    uid = str(user_id)
    async with lock:
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute("SELECT * FROM users WHERE user_id = ? LIMIT 1", (uid,)) as cur:
                row = await cur.fetchone()
                if not row:
                    return None
                u = dict(row)
                try:
                    u["coins"] = Decimal(u.get("coins") or "0")
                except Exception:
                    u["coins"] = Decimal("0")
                try:
                    u["total_spent"] = Decimal(u.get("total_spent") or "0")
                except Exception:
                    u["total_spent"] = Decimal("0")
                try:
                    u["total_earned"] = Decimal(u.get("total_earned") or "0")
                except Exception:
                    u["total_earned"] = Decimal("0")
                u["appid_1"] = u.get("appid_1") or ""
                u["appid_2"] = u.get("appid_2") or ""
                u["username"] = u.get("username") or ""
                u["role"] = u.get("role") or ""
                u["desc"] = u.get("desc") or ""
                u["registered_at"] = u.get("registered_at") or ""
                return u


async def get_user_record(identifier):
    """
    Accepts either Telegram numeric id (digits) or an appid.
    Returns the user dict or None.
    """
    if identifier is None:
        return None
    sid = str(identifier)
    if sid.isdigit():
        return await get_user_by_id(sid)
    return await get_user_by_appid(sid)


# --- assign appid_2 for a user (kind='buyer' or 'seller') ---
# Replaced to perform single-row update instead of read/write all users.
async def assign_appid2_for_user(telegram_id, kind="buyer"):
    uid = str(telegram_id)
    prefix = "BAA" if kind == "buyer" else "SAA"
    async with lock:
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            conn.row_factory = aiosqlite.Row
            # 1) fetch the user
            async with conn.execute("SELECT appid_2 FROM users WHERE user_id = ? LIMIT 1", (uid,)) as cur:
                row = await cur.fetchone()
            if not row:
                return None
            existing_appid2 = row["appid_2"] or ""
            if existing_appid2:
                return existing_appid2

            # 2) collect existing appid_2 values (only non-empty)
            existing = []
            async with conn.execute("SELECT appid_2 FROM users WHERE appid_2 IS NOT NULL AND appid_2 != ''") as cur2:
                async for r in cur2:
                    v = r[0]
                    if v:
                        existing.append(v)

            # 3) generate new appid using your helper
            new_appid = _next_appid(prefix, existing)

            # 4) update the single user row
            await conn.execute("UPDATE users SET appid_2 = ? WHERE user_id = ?", (new_appid, uid))
            await conn.commit()
            return new_appid


# --- convenience: get appid for a telegram id (prefer appid_2) ---
async def get_appid_for_telegram_id(telegram_id):
    u = await get_user_by_id(telegram_id)
    if not u:
        return ""
    return u.get("appid_2") or u.get("appid_1") or ""
# --- generate simple incremental appid (keeps numeric tail) ---
# storage.py
# ----------------- Appid helpers & Listings (replace existing section) -----------------
def _next_appid1(users, prefix="UAA", width=4):
    """
    Find the highest existing UAA#### among users and return next one.
    If none exist, returns UAA0001.
    Kept for compatibility if other code used this helper.
    """
    max_n = 0
    for u in users:
        a1 = (u.get("appid_1") or "").strip()
        if a1.startswith(prefix):
            tail = a1[len(prefix):]
            if tail.isdigit():
                max_n = max(max_n, int(tail))
    return f"{prefix}{(max_n + 1):0{width}d}"


def _next_appid(prefix, existing_appids):
    """
    Generic next-appid generator.
    prefix: e.g. 'UAA' or 'BAA' or 'SAA'
    existing_appids: iterable of strings
    Produces prefix + 4-digit zero-padded integer (e.g. UAA0001)
    """
    maxn = 0
    for a in existing_appids:
        if isinstance(a, str) and a.startswith(prefix):
            tail = a[len(prefix):]
            if tail.isdigit():
                n = int(tail)
                if n > maxn:
                    maxn = n
    return f"{prefix}{(maxn+1):04d}"


# --- assign appid_2 for a user (kind='buyer' or 'seller') ---
async def assign_appid2_for_user(telegram_id, kind="buyer"):
    users = await read_users()
    # find user
    for u in users:
        if u["user_id"] == str(telegram_id):
            if u.get("appid_2"):
                return u["appid_2"]
            # collect existing appid_2 values
            prefix = "BAA" if kind == "buyer" else "SAA"
            existing = [x.get("appid_2") or "" for x in users]
            new_appid = _next_appid(prefix, existing)
            u["appid_2"] = new_appid
            await write_users(users)
            return new_appid
    return None

# expects:
# DB_PATH (Path or str), lock (asyncio.Lock),
# helper functions: upsert_user, get_user_by_appid, assign_appid2_for_user, next_album_seq
# and table `listings` exists (see migration script)

# -------------------------
# READ LISTINGS (all)
# -------------------------
async def read_listings():
    """
    Return a list of listing dicts (same keys as CSV-based version).
    price is Decimal.
    """
    async with lock:
        res = []
        try:
            async with aiosqlite.connect(str(DB_PATH)) as conn:
                conn.row_factory = aiosqlite.Row
                async with conn.execute("SELECT * FROM listings") as cur:
                    async for r in cur:
                        row = dict(r)

                        # normalize types (match previous CSV behavior)
                        try:
                            row["price"] = Decimal(row.get("price") or "0")
                        except Exception:
                            row["price"] = Decimal("0")

                        # text defaults
                        row["file_type"] = row.get("file_type") or ""
                        row["file_text"] = row.get("file_text") or ""
                        row["title"] = row.get("title") or ""
                        row["file_id"] = row.get("file_id") or ""
                        row["listing_id"] = row.get("listing_id") or ""
                        row["seller_id"] = row.get("seller_id") or ""
                        row["appid_1"] = row.get("appid_1") or ""
                        row["appid_2"] = row.get("appid_2") or ""
                        row["album"] = row.get("album") or ""
                        # preview + user/channel id columns
                        row["preview_file_id"] = row.get("preview_file_id") or ""
                        row["from_chat_id_user"] = row.get("from_chat_id_user") or row.get("from_chat_id") or ""
                        row["message_id_user"] = row.get("message_id_user") or row.get("message_id") or ""
                        row["from_chat_id_channel"] = row.get("from_chat_id_channel") or ""
                        row["message_id_channel"] = row.get("message_id_channel") or ""
                        row["created_at"] = row.get("created_at") or ""
                        row["status"] = row.get("status") or "pending"

                        # new numeric fields: duration (seconds) and file_size (bytes)
                        try:
                            row["duration"] = int(row["duration"]) if row.get("duration") not in (None, "", "NULL") else None
                        except Exception:
                            row["duration"] = None
                        try:
                            row["file_size"] = int(row["file_size"]) if row.get("file_size") not in (None, "", "NULL") else None
                        except Exception:
                            row["file_size"] = None

                        res.append(row)
        except Exception:
            # If DB not present or any DB error, return empty list (preserve CSV-like behavior)
            return []
        return res


# -------------------------
# WRITE LISTINGS (replace all) - kept for compatibility
# -------------------------
async def write_listings(listings):
    """
    Replace entire listings table contents with provided list.
    Note: prefer update_listing_by_id/add_listing for per-row operations.
    """
    async with lock:
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            # transactional replacement
            await conn.execute("BEGIN")
            await conn.execute("DELETE FROM listings")
            insert_sql = """
                INSERT INTO listings (
                    listing_id, seller_id, appid_1, appid_2, title, album, price,
                    file_id, preview_file_id, file_type, file_text, from_chat_id_user, message_id_user,
                    from_chat_id_channel, message_id_channel, created_at, status, album_seq, duration, file_size
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """
            params = []
            for l in listings:
                params.append((
                    l.get("listing_id", "") or "",
                    l.get("seller_id", "") or "",
                    l.get("appid_1", "") or "",
                    l.get("appid_2", "") or "",
                    l.get("title", "") or "",
                    l.get("album", "") or "",
                    str(l.get("price") or "0"),
                    l.get("file_id", "") or "",
                    l.get("preview_file_id", "") or "",
                    l.get("file_type", "") or "",
                    l.get("file_text", "") or "",
                    l.get("from_chat_id_user", "") or "",
                    l.get("message_id_user", "") or "",
                    l.get("from_chat_id_channel", "") or "",
                    l.get("message_id_channel", "") or "",
                    l.get("created_at", "") or "",
                    l.get("status", "") or "pending",
                    l.get("album_seq", None),
                    int(l.get("duration")) if l.get("duration") not in (None, "") else None,
                    int(l.get("file_size")) if l.get("file_size") not in (None, "") else None,
                ))
            if params:
                await conn.executemany(insert_sql, params)
            await conn.commit()


# -------------------------
# UPDATE SINGLE LISTING
# -------------------------
async def update_listing_by_id(listing_id, **fields):
    """
    Update a single listing row using SQL. Returns True if row changed.
    Special-case: if 'price' in fields, convert to string.
    """
    if not fields:
        return False
    async with lock:
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            cols = []
            vals = []
            for k, v in fields.items():
                if k == "price":
                    # keep price stored as string in DB
                    try:
                        vals.append(str(Decimal(v)))
                    except Exception:
                        vals.append(str("0"))
                elif k in ("duration", "file_size"):
                    # store as integer or NULL
                    try:
                        vals.append(int(v) if v is not None and v != "" else None)
                    except Exception:
                        vals.append(None)
                else:
                    vals.append(v)
                cols.append(f"{k} = ?")
            vals.append(listing_id)
            sql = f"UPDATE listings SET {', '.join(cols)} WHERE listing_id = ?"
            cur = await conn.execute(sql, vals)
            await conn.commit()
            try:
                updated = cur.rowcount and cur.rowcount > 0
            except Exception:
                updated = False
            if not updated:
                async with conn.execute("SELECT 1 FROM listings WHERE listing_id = ? LIMIT 1", (listing_id,)) as q:
                    row = await q.fetchone()
                    updated = bool(row)
            return updated


# -------------------------
# ADD LISTING (SQL) - ensures appids and supports album auto-title
# -------------------------
async def add_listing(
    seller_id,
    title,
    album,
    price,
    file_id="",
    preview_file_id="",
    file_type="",
    file_text="",
    from_chat_id_user="",
    message_id_user="",
    from_chat_id_channel="",
    message_id_channel="",
    status="pending",
    duration=None,
    file_size=None,
):
    """
    Insert a new listing row and return generated listing_id.
    Ensures appid_1/appid_2 for numeric seller_id using upsert_user/assign_appid2_for_user.
    If seller_id looks like an appid and there's no user, stores appid values directly in listing.
    If title == 'listing' (case-insensitive) and album provided, auto-assign title {album}_{seq}.
    """
    lid = str(uuid.uuid4())[:8]

    # defaults
    seller_tid = ""
    appid1 = ""
    appid2 = ""
    # ensure price stored consistently as string
    price_str = str(price) if price is not None else "0"

    # CASE A: seller_id provided as telegram numeric id
    if str(seller_id).isdigit():
        seller_tid = str(seller_id)

        # ensure user exists and has appid_1
        # upsert_user will create if missing and returns user dict
        user = await upsert_user(seller_tid, username=None, role="seller", ensure_appid1=True)
        appid1 = user.get("appid_1") or ""
        # ensure appid_2 exists for sellers
        appid2 = await assign_appid2_for_user(seller_tid, kind="seller") or user.get("appid_2") or ""

    else:
        # CASE B: seller_id looks like an appid (UAA..., SAA..., BAA...)
        sellers_appid = str(seller_id)
        user = await get_user_by_appid(sellers_appid)
        if user:
            seller_tid = user.get("user_id", "") or ""
            appid1 = user.get("appid_1") or ""
            appid2 = user.get("appid_2") or ""
        else:
            # unknown appid: store appids into listing but leave seller_tid blank
            appid1 = sellers_appid
            appid2 = sellers_appid
            seller_tid = ""

    # title auto-sequence: if title is the default placeholder "listing" and album provided
    album_seq = None
    if (title or "").strip().lower() == "listing" and album:
        try:
            # next_album_seq should exist (SQL helper returning next integer)
            album_seq = await next_album_seq(album)
            title = f"{album}_{album_seq}"
        except Exception:
            # safe fallback: keep the provided title
            album_seq = None

    created_at = datetime.utcnow().isoformat()

    async with lock:
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            await conn.execute("""
                INSERT INTO listings (
                    listing_id, seller_id, appid_1, appid_2, title, album, price,
                    file_id, preview_file_id, file_type, file_text, from_chat_id_user, message_id_user,
                    from_chat_id_channel, message_id_channel, created_at, status, album_seq, duration, file_size
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                lid,
                str(seller_tid) or "",
                appid1 or "",
                appid2 or "",
                title or "",
                album or "",
                price_str,
                file_id or "",
                preview_file_id or "",
                file_type or "",
                file_text or "",
                str(from_chat_id_user) if from_chat_id_user is not None else "",
                str(message_id_user) if message_id_user is not None else "",
                str(from_chat_id_channel) if from_chat_id_channel is not None else "",
                str(message_id_channel) if message_id_channel is not None else "",
                created_at,
                status or "pending",
                album_seq,
                int(duration) if duration not in (None, "") else None,
                int(file_size) if file_size not in (None, "") else None,
            ))
            await conn.commit()

    return lid
async def next_album_seq(album_name: str) -> int:
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        async with conn.execute("SELECT COALESCE(MAX(album_seq), 0) FROM listings WHERE album = ?", (album_name,)) as cur:
            row = await cur.fetchone()
            max_seq = row[0] if row else 0
            return int(max_seq or 0) + 1

async def append_ledger(buyer_id, seller_id, listing_id, amount, fee, type_="purchase"):
    """
    Append a ledger row. Resolves numeric telegram ids to appids when available.
    Returns the generated tx_id string.
    """
    async with lock:
        tx_id = str(uuid.uuid4())[:12]
        # resolve buyer_appid and seller_appid (may call async helper)
        buyer_appid = buyer_id
        seller_appid = seller_id
        if str(buyer_appid).isdigit():
            buyer_appid = await get_appid_for_telegram_id(buyer_appid) or str(buyer_appid)
        if str(seller_appid).isdigit():
            seller_appid = await get_appid_for_telegram_id(seller_appid) or str(seller_appid)

        ts = datetime.utcnow().isoformat()
        async with aiosqlite.connect(str(DB_PATH)) as conn:
            await conn.execute(
                "INSERT INTO ledger (tx_id, buyer_id, seller_id, listing_id, amount, fee, timestamp, type) VALUES (?,?,?,?,?,?,?,?)",
                (
                    tx_id,
                    str(buyer_appid),
                    str(seller_appid),
                    str(listing_id),
                    str(amount),
                    str(fee),
                    ts,
                    type_,
                ),
            )
            await conn.commit()
        return tx_id


async def read_ledger():
    """
    Return list of ledger rows as dicts. amount and fee are Decimal objects.
    """
    async with lock:
        rows = []
        try:
            async with aiosqlite.connect(str(DB_PATH)) as conn:
                conn.row_factory = aiosqlite.Row
                async with conn.execute("SELECT * FROM ledger ORDER BY timestamp DESC") as cur:
                    async for r in cur:
                        d = dict(r)
                        try:
                            d["amount"] = Decimal(d.get("amount") or "0")
                        except Exception:
                            d["amount"] = Decimal("0")
                        try:
                            d["fee"] = Decimal(d.get("fee") or "0")
                        except Exception:
                            d["fee"] = Decimal("0")
                        rows.append(d)
        except Exception:
            # If DB missing or error, return empty list to preserve old behavior
            return []
        return rows
