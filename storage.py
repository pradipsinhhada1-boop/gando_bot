"""
storage.py
CSV storage layer for users, listings, and ledger.
All filesystem access centralized here.
"""
# storage.py
from decimal import Decimal
from datetime import datetime, timezone
import csv
import os
import asyncio
import uuid

from typing import List, Dict
from pathlib import Path


# postgres-backed replacements for your sqlite helpers
from typing import List, Dict, Any, Optional
import asyncpg

# keep DATA_DIR & DB_PATH for backwards-compatible backups if you want
DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"
os.makedirs(DATA_DIR, exist_ok=True)

# concurrency lock (keeps your original behaviour)
lock = asyncio.Lock()

# connection pool helper (use PG_DSN env var to override)
PG_DSN = os.environ.get("PG_DSN", "postgresql://gando_user:gando_pass@127.0.0.1:5432/gando")
_pg_pool: Optional[asyncpg.Pool] = None

async def get_pg_pool() -> asyncpg.Pool:
    global _pg_pool
    if _pg_pool is None:
        _pg_pool = await asyncpg.create_pool(dsn=PG_DSN, min_size=1, max_size=5)
    return _pg_pool

# ------------------ init_db ------------------
async def init_db():
    """
    Ensure we can connect to Postgres by creating a pool and running a tiny test.
    (This replaces the old sqlite file-create step.)
    """
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        # simple check; no PRAGMA-equivalent required for Postgres
        await conn.execute("SELECT 1")

# ------------------ read_users ------------------
async def read_users() -> List[Dict[str, Any]]:
    """
    Return list of user dicts. Decimal fields converted to Decimal objects.
    Returns the same shape as the old sqlite function.
    """
    async with lock:
        pool = await get_pg_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM users")
            out = []
            for r in rows:
                u = dict(r)
                # numeric normalization: asyncpg often returns Decimal for numeric, but ensure type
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

                # normalize text fields to non-None strings
                u["appid_1"] = u.get("appid_1") or ""
                u["appid_2"] = u.get("appid_2") or ""
                u["username"] = u.get("username") or ""
                u["role"] = u.get("role") or ""
                u["desc"] = u.get("desc") or ""

                # registered_at : convert datetime -> iso string if needed
                reg = u.get("registered_at")
                if reg is None:
                    u["registered_at"] = ""
                elif isinstance(reg, (datetime, )):
                    u["registered_at"] = reg.isoformat()
                else:
                    # already string
                    u["registered_at"] = str(reg)

                out.append(u)
            return out

async def write_users(users: List[Dict[str, Any]]):
    """
    Replace users table contents with provided list.
    (Transactional delete + re-insert. Use for full-table replace.)
    """
    async with lock:
        pool = await get_pg_pool()
        insert_sql = """
            INSERT INTO users (
                user_id, username, role, coins, appid_1, appid_2, total_spent, total_earned, "desc", registered_at
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
        """
        async with pool.acquire() as conn:
            async with conn.transaction():
                # delete all existing rows first
                await conn.execute("DELETE FROM users")
                if not users:
                    return

                batch = []
                for u in users:
                    uid = u.get("user_id", "")
                    # user_id column is bigint: try to convert or use as-is if not numeric
                    try:
                        uid_param = int(uid)
                    except Exception:
                        uid_param = str(uid)

                    coins_val = u.get("coins", Decimal("0"))
                    if not isinstance(coins_val, Decimal):
                        try:
                            coins_val = Decimal(str(coins_val))
                        except Exception:
                            coins_val = Decimal("0")

                    total_spent = u.get("total_spent", Decimal("0"))
                    if not isinstance(total_spent, Decimal):
                        try:
                            total_spent = Decimal(str(total_spent))
                        except Exception:
                            total_spent = Decimal("0")

                    total_earned = u.get("total_earned", Decimal("0"))
                    if not isinstance(total_earned, Decimal):
                        try:
                            total_earned = Decimal(str(total_earned))
                        except Exception:
                            total_earned = Decimal("0")

                    registered = u.get("registered_at") or ""

                    # 🔧 THIS PART IS THE IMPORTANT FIX
                    if isinstance(registered, datetime):
                        reg_param = registered
                    elif isinstance(registered, str) and registered != "":
                        # try to parse ISO string back to datetime
                        try:
                            dt = datetime.fromisoformat(registered)
                            if dt.tzinfo is None:
                                dt = dt.replace(tzinfo=timezone.utc)
                            reg_param = dt
                        except Exception:
                            # if parsing fails, you can either:
                            # - set None (safer), or
                            # - keep string (but asyncpg will error)
                            reg_param = None
                    else:
                        reg_param = None

                    batch.append((
                        uid_param,
                        u.get("username", "") or "",
                        u.get("role", "") or "",
                        coins_val,
                        u.get("appid_1", "") or "",
                        u.get("appid_2", "") or "",
                        total_spent,
                        total_earned,
                        u.get("desc", "") or "",
                        reg_param,
                    ))

                await conn.executemany(insert_sql, batch)

# ------------------ upsert_user ------------------
async def upsert_user(user_id, username=None, role=None, coins=None, desc=None, ensure_appid1=True) -> Dict[str, Any]:
    """
    Create or update a user row by Telegram user_id (Postgres + asyncpg).
    Returns the user dict after write (with Decimal fields normalized).
    """
    async with lock:
        pool = await get_pg_pool()
        # normalize user_id for queries (bigint expected)
        try:
            user_id_param = int(user_id)
        except Exception:
            user_id_param = str(user_id)

        async with pool.acquire() as conn:
            # fetch existing user
            row = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id_param)

            if row is None:
                # gather existing appid_1 values if needed
                existing_appids = []
                if ensure_appid1:
                    recs = await conn.fetch("SELECT appid_1 FROM users WHERE appid_1 IS NOT NULL AND appid_1 <> ''")
                    for r in recs:
                        v = r.get("appid_1")
                        if v:
                            existing_appids.append(v)
                    try:
                        new_appid1 = _next_appid("UAA", existing_appids)
                    except Exception:
                        idx = len(existing_appids) + 1
                        new_appid1 = f"UAA{idx:04d}"
                else:
                    new_appid1 = ""

                # construct new user
                new_user = {
                    "user_id": user_id_param,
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

                # insert
                await conn.execute(
                    """
                    INSERT INTO users (user_id, username, role, coins, appid_1, appid_2, total_spent, total_earned, "desc", registered_at)
                    VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
                    """,
                    new_user["user_id"],
                    new_user["username"],
                    new_user["role"],
                    new_user["coins"],
                    new_user["appid_1"],
                    new_user["appid_2"],
                    new_user["total_spent"],
                    new_user["total_earned"],
                    new_user["desc"],
                    new_user["registered_at"],
                )

                # return formatted dict (like old function)
                out = new_user.copy()
                # ensure types: coins/total_* are Decimal, registered_at is string
                out["registered_at"] = out["registered_at"]
                return out

            # existing user -> update provided fields
            u = dict(row)
            # normalize Decimal fields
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

            # apply updates
            if username is not None:
                u["username"] = username
            if role is not None:
                u["role"] = role
            if coins is not None:
                u["coins"] = Decimal(coins)
            if desc is not None:
                u["desc"] = desc

            # ensure appid_1 if requested and absent
            if ensure_appid1 and not (u.get("appid_1") or "").strip():
                existing_appids = []
                recs = await conn.fetch("SELECT appid_1 FROM users WHERE appid_1 IS NOT NULL AND appid_1 <> ''")
                for r in recs:
                    v = r.get("appid_1")
                    if v:
                        existing_appids.append(v)
                try:
                    u["appid_1"] = _next_appid("UAA", existing_appids)
                except Exception:
                    idx = len(existing_appids) + 1
                    u["appid_1"] = f"UAA{idx:04d}"

            # persist updates
            await conn.execute(
                """
                UPDATE users
                SET username = $1, role = $2, coins = $3, "desc" = $4, appid_1 = $5
                WHERE user_id = $6
                """,
                u.get("username") or "",
                u.get("role") or "",
                u.get("coins") or Decimal("0"),
                u.get("desc") or "",
                u.get("appid_1") or "",
                user_id_param,
            )

            # normalize values to return (registered_at -> iso string)
            reg = u.get("registered_at")
            if isinstance(reg, datetime):
                u["registered_at"] = reg.isoformat()
            else:
                u["registered_at"] = reg or ""

            # ensure types consistent with old behavior
            u["appid_1"] = u.get("appid_1") or ""
            u["appid_2"] = u.get("appid_2") or ""
            u["username"] = u.get("username") or ""
            u["role"] = u.get("role") or ""
            u["desc"] = u.get("desc") or ""
            u["coins"] = Decimal(str(u.get("coins") or "0"))
            u["total_spent"] = Decimal(str(u.get("total_spent") or "0"))
            u["total_earned"] = Decimal(str(u.get("total_earned") or "0"))

            return u

# DB_PATH and lock assumed to exist (Path object and asyncio.Lock)
# from pathlib import Path
# DB_PATH = Path("gando") / "gando.db"

# --- helper: find by appid or telegram id (PostgreSQL versions) ---

async def get_user_by_appid(appid: str):
    if not appid:
        return None

    async with lock:
        pool = await get_pg_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT * FROM users
                WHERE appid_1 = $1 OR appid_2 = $1
                LIMIT 1
                """,
                appid,
            )
            if not row:
                return None

            u = dict(row)

            # numeric conversions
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

            # registered_at: datetime -> iso string, or "" if null
            reg = u.get("registered_at")
            if reg is None:
                u["registered_at"] = ""
            elif isinstance(reg, datetime):
                u["registered_at"] = reg.isoformat()
            else:
                u["registered_at"] = str(reg)

            return u


async def get_user_by_id(user_id):
    if user_id is None:
        return None

    # user_id is bigint in DB, prefer int where possible
    try:
        uid_param = int(user_id)
    except Exception:
        uid_param = str(user_id)

    async with lock:
        pool = await get_pg_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM users WHERE user_id = $1 LIMIT 1",
                uid_param,
            )
            if not row:
                return None

            u = dict(row)

            # numeric conversions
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

            # registered_at: datetime -> iso string, or "" if null
            reg = u.get("registered_at")
            if reg is None:
                u["registered_at"] = ""
            elif isinstance(reg, datetime):
                u["registered_at"] = reg.isoformat()
            else:
                u["registered_at"] = str(reg)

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
    """
    Assign appid_2 for a user based on their Telegram user_id.
    kind="buyer"  -> prefix "BAA"
    kind!="buyer" -> prefix "SAA"
    Returns the existing appid_2 if already present, else generates, stores, and returns a new one.
    PostgreSQL + asyncpg version.
    """
    # Postgres users.user_id is bigint; cast when possible
    try:
        uid_param = int(telegram_id)
    except Exception:
        uid_param = str(telegram_id)

    prefix = "BAA" if kind == "buyer" else "SAA"

    async with lock:
        pool = await get_pg_pool()
        async with pool.acquire() as conn:

            # 1) fetch existing appid_2
            row = await conn.fetchrow(
                "SELECT appid_2 FROM users WHERE user_id = $1 LIMIT 1",
                uid_param,
            )
            if not row:
                return None

            existing_appid2 = row.get("appid_2") or ""
            if existing_appid2:
                return existing_appid2  # nothing to do

            # 2) collect all existing non-empty appid_2 values
            recs = await conn.fetch(
                "SELECT appid_2 FROM users WHERE appid_2 IS NOT NULL AND appid_2 <> ''"
            )
            existing = [r["appid_2"] for r in recs if r["appid_2"]]

            # 3) generate new appid_2
            try:
                new_appid = _next_appid(prefix, existing)
            except Exception:
                # fallback (same pattern as original)
                new_appid = f"{prefix}{len(existing) + 1:04d}"

            # 4) update DB row
            await conn.execute(
                "UPDATE users SET appid_2 = $1 WHERE user_id = $2",
                new_appid,
                uid_param,
            )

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
# -------------------------
# LISTINGS (Postgres / asyncpg)
# -------------------------

async def read_listings():
    """
    Return a list of listing dicts (same keys as CSV-based version).
    price is Decimal. Mirrors previous CSV/SQLite behavior.
    """
    async with lock:
        pool = await get_pg_pool()
        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch("SELECT * FROM listings")
                res = []
                for r in rows:
                    row = dict(r)

                    # price as Decimal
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
                    # seller_id in DB is bigint or NULL: return as string for compatibility
                    sid = row.get("seller_id")
                    row["seller_id"] = str(sid) if sid not in (None, "") else ""
                    row["appid_1"] = row.get("appid_1") or ""
                    row["appid_2"] = row.get("appid_2") or ""
                    row["album"] = row.get("album") or ""

                    # preview + user/channel id columns - normalize to strings or ""
                    row["preview_file_id"] = row.get("preview_file_id") or ""
                    row["from_chat_id_user"] = str(row.get("from_chat_id_user") or row.get("from_chat_id") or "") 
                    row["message_id_user"] = str(row.get("message_id_user") or row.get("message_id") or "")
                    row["from_chat_id_channel"] = str(row.get("from_chat_id_channel") or "")
                    row["message_id_channel"] = str(row.get("message_id_channel") or "")

                    # created_at -> iso string or empty
                    created = row.get("created_at")
                    if created is None:
                        row["created_at"] = ""
                    elif isinstance(created, datetime):
                        row["created_at"] = created.isoformat()
                    else:
                        row["created_at"] = str(created)

                    row["status"] = row.get("status") or "pending"

                    # numeric fields
                    try:
                        row["duration"] = int(row["duration"]) if row.get("duration") not in (None, "", "NULL") else None
                    except Exception:
                        row["duration"] = None
                    try:
                        row["file_size"] = int(row["file_size"]) if row.get("file_size") not in (None, "", "NULL") else None
                    except Exception:
                        row["file_size"] = None

                    res.append(row)
                return res
        except Exception:
            # preserve CSV-like behavior: on DB error return []
            return []


# -------------------------
# WRITE LISTINGS (replace all)
# -------------------------
async def write_listings(listings):
    """
    Replace entire listings table contents with provided list.
    Transactional delete + batch insert.
    """
    async with lock:
        pool = await get_pg_pool()
        insert_sql = """
            INSERT INTO listings (
                listing_id, seller_id, appid_1, appid_2, title, album, price,
                file_id, preview_file_id, file_type, file_text, from_chat_id_user, message_id_user,
                from_chat_id_channel, message_id_channel, created_at, status, album_seq, duration, file_size
            ) VALUES (
                $1,$2,$3,$4,$5,$6,$7,
                $8,$9,$10,$11,$12,$13,
                $14,$15,$16,$17,$18,$19,$20
            )
        """
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("DELETE FROM listings")
                if not listings:
                    return
                batch = []
                for l in listings:
                    # seller_id: convert to int or None
                    try:
                        seller_param = int(l.get("seller_id")) if str(l.get("seller_id") or "").isdigit() else None
                    except Exception:
                        seller_param = None

                    # price -> Decimal
                    price_val = l.get("price", "0")
                    if not isinstance(price_val, Decimal):
                        try:
                            price_val = Decimal(str(price_val))
                        except Exception:
                            price_val = Decimal("0")

                    created_at = l.get("created_at") or ""
                    if isinstance(created_at, datetime):
                        created_param = created_at
                    else:
                        # try to parse or pass string (Postgres will try casting). Safer: None if empty.
                        if created_at:
                            try:
                                # try iso parsing
                                created_param = datetime.fromisoformat(str(created_at))
                            except Exception:
                                created_param = None
                        else:
                            created_param = None

                    duration_val = None
                    try:
                        duration_val = int(l.get("duration")) if l.get("duration") not in (None, "") else None
                    except Exception:
                        duration_val = None
                    file_size_val = None
                    try:
                        file_size_val = int(l.get("file_size")) if l.get("file_size") not in (None, "") else None
                    except Exception:
                        file_size_val = None

                    batch.append((
                        l.get("listing_id") or "",
                        seller_param,
                        l.get("appid_1") or "",
                        l.get("appid_2") or "",
                        l.get("title") or "",
                        l.get("album") or "",
                        price_val,
                        l.get("file_id") or "",
                        l.get("preview_file_id") or "",
                        l.get("file_type") or "",
                        l.get("file_text") or "",
                        int(l.get("from_chat_id_user")) if l.get("from_chat_id_user") not in (None, "") else None,
                        int(l.get("message_id_user")) if l.get("message_id_user") not in (None, "") else None,
                        int(l.get("from_chat_id_channel")) if l.get("from_chat_id_channel") not in (None, "") else None,
                        int(l.get("message_id_channel")) if l.get("message_id_channel") not in (None, "") else None,
                        created_param,
                        l.get("status") or "pending",
                        l.get("album_seq"),
                        duration_val,
                        file_size_val,
                    ))
                # executemany
                await conn.executemany(insert_sql, batch)


# -------------------------
# UPDATE SINGLE LISTING
# -------------------------
async def update_listing_by_id(listing_id, **fields):
    """
    Update a single listing row using SQL. Returns True if row changed.
    Uses RETURNING for reliable feedback.
    """
    if not fields:
        return False

    async with lock:
        pool = await get_pg_pool()
        # build SET clauses and values with type handling
        set_clauses = []
        values = []
        idx = 1
        for k, v in fields.items():
            if k == "price":
                try:
                    val = Decimal(v)
                except Exception:
                    val = Decimal("0")
                values.append(val)
            elif k in ("duration", "file_size"):
                try:
                    values.append(int(v) if v is not None and v != "" else None)
                except Exception:
                    values.append(None)
            elif k in ("from_chat_id_user", "message_id_user", "from_chat_id_channel", "message_id_channel"):
                try:
                    values.append(int(v) if v is not None and v != "" else None)
                except Exception:
                    values.append(None)
            else:
                values.append(v)
            set_clauses.append(f"{k} = ${idx}")
            idx += 1

        # listing_id param
        values.append(listing_id)
        sql = f"UPDATE listings SET {', '.join(set_clauses)} WHERE listing_id = ${idx} RETURNING listing_id"
        async with pool.acquire() as conn:
            row = await conn.fetchrow(sql, *values)
            if row:
                return True
            # fallback: check existence
            check = await conn.fetchrow("SELECT 1 FROM listings WHERE listing_id = $1 LIMIT 1", listing_id)
            return bool(check)


# -------------------------
# ADD LISTING (Postgres)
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
    """
    lid = str(uuid.uuid4())[:8]

    # defaults
    seller_tid = ""
    appid1 = ""
    appid2 = ""
    price_str = price if price is not None else "0"

    # CASE A: seller_id provided as telegram numeric id
    if str(seller_id).isdigit():
        seller_tid = str(seller_id)
        user = await upsert_user(seller_tid, username=None, role="seller", ensure_appid1=True)
        appid1 = user.get("appid_1") or ""
        appid2 = await assign_appid2_for_user(seller_tid, kind="seller") or user.get("appid_2") or ""
        try:
            seller_param = int(seller_tid)
        except Exception:
            seller_param = None
    else:
        sellers_appid = str(seller_id)
        user = await get_user_by_appid(sellers_appid)
        if user:
            seller_tid = user.get("user_id", "") or ""
            appid1 = user.get("appid_1") or ""
            appid2 = user.get("appid_2") or ""
            try:
                seller_param = int(seller_tid) if str(seller_tid).isdigit() else None
            except Exception:
                seller_param = None
        else:
            appid1 = sellers_appid
            appid2 = sellers_appid
            seller_param = None

    # title auto-sequence:
    album_seq = None
    if (title or "").strip().lower() == "listing" and album:
        try:
            album_seq = await next_album_seq(album)
            title = f"{album}_{album_seq}"
        except Exception:
            album_seq = None

    created_at = datetime.now(timezone.utc)

    # prepare params and insert
    async with lock:
        pool = await get_pg_pool()
        cols = [
            "listing_id","seller_id","appid_1","appid_2","title","album","price",
            "file_id","preview_file_id","file_type","file_text","from_chat_id_user",
            "message_id_user","from_chat_id_channel","message_id_channel","created_at",
            "status","album_seq","duration","file_size"
        ]
        placeholders = ",".join(f"${i+1}" for i in range(len(cols)))
        insert_sql = f"INSERT INTO listings ({','.join(cols)}) VALUES ({placeholders})"

        async with pool.acquire() as conn:
            await conn.execute(
                insert_sql,
                lid,
                seller_param,
                appid1 or "",
                appid2 or "",
                title or "",
                album or "",
                Decimal(str(price_str)),
                file_id or "",
                preview_file_id or "",
                file_type or "",
                file_text or "",
                int(from_chat_id_user) if from_chat_id_user not in (None, "") else None,
                int(message_id_user) if message_id_user not in (None, "") else None,
                int(from_chat_id_channel) if from_chat_id_channel not in (None, "") else None,
                int(message_id_channel) if message_id_channel not in (None, "") else None,
                created_at,
                status or "pending",
                album_seq,
                int(duration) if duration not in (None, "") else None,
                int(file_size) if file_size not in (None, "") else None,
            )

    return lid


# -------------------------
# next_album_seq
# -------------------------
async def next_album_seq(album_name: str) -> int:
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT COALESCE(MAX(album_seq), 0) AS m FROM listings WHERE album = $1", album_name)
        max_seq = row["m"] if row else 0
        return int(max_seq or 0) + 1

async def append_ledger(buyer_id, seller_id, listing_id, amount, fee, type_="purchase"):
    """
    Append a ledger row. Resolves numeric telegram ids to appids when available.
    Returns the generated tx_id string.
    PostgreSQL + asyncpg version.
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

        # timestamptz: use aware UTC datetime
        ts = datetime.now(timezone.utc)

        # normalize amount & fee to Decimal
        try:
            amount_val = Decimal(str(amount))
        except Exception:
            amount_val = Decimal("0")

        try:
            fee_val = Decimal(str(fee))
        except Exception:
            fee_val = Decimal("0")

        pool = await get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO ledger (
                    tx_id, buyer_id, seller_id, listing_id, amount, fee, "timestamp", type
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
                """,
                tx_id,
                str(buyer_appid),
                str(seller_appid),
                str(listing_id),
                amount_val,
                fee_val,
                ts,
                type_,
            )

        return tx_id
async def read_ledger():
    """
    Return list of ledger rows as dicts.
    amount and fee are Decimal objects.
    timestamp is returned as ISO string (or "" if NULL), preserving old behavior.
    """
    async with lock:
        rows_out = []
        try:
            pool = await get_pg_pool()
            async with pool.acquire() as conn:
                recs = await conn.fetch(
                    'SELECT * FROM ledger ORDER BY "timestamp" DESC'
                )
                for r in recs:
                    d = dict(r)

                    # ensure Decimal for amount/fee
                    try:
                        d["amount"] = Decimal(d.get("amount") or "0")
                    except Exception:
                        d["amount"] = Decimal("0")

                    try:
                        d["fee"] = Decimal(d.get("fee") or "0")
                    except Exception:
                        d["fee"] = Decimal("0")

                    # timestamp -> iso string (or empty if missing)
                    ts = d.get("timestamp")
                    if ts is None:
                        d["timestamp"] = ""
                    elif isinstance(ts, datetime):
                        d["timestamp"] = ts.isoformat()
                    else:
                        d["timestamp"] = str(ts)

                    rows_out.append(d)
        except Exception:
            # Preserve old behavior: on DB error, return empty list
            return []
        return rows_out

