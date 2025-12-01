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

# utils/dates.py
from datetime import datetime, date, timezone
from typing import Any

def ensure_datetime(value: Any, assume_utc: bool = True) -> Any:
    """
    If value is a str (ISO format), convert to datetime.
    If it's already datetime/date, return as-is.
    Otherwise return value untouched (caller decides).
    """
    if isinstance(value, (datetime, date)):
        return value
    if isinstance(value, str):
        # fromisoformat handles 'YYYY-MM-DDTHH:MM:SS[.ffffff][+HH:MM]'
        try:
            dt = datetime.fromisoformat(value)
        except Exception:
            # fallback for slightly different formats
            dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f")
        # make timezone-aware if DB column is timestamptz and we want UTC
        if assume_utc and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    return value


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
    Returns the same shape as the old sqlite function:
      - numeric fields: Decimal
      - text fields: non-empty strings
      - registered_at: ISO string or "" when null
    """
    async with lock:
        pool = await get_pg_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM users")
            out: List[Dict[str, Any]] = []
            for r in rows:
                u = dict(r)

                # numeric normalization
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

                # registered_at -> return ISO string (or empty string)
                reg = u.get("registered_at")
                if reg in (None, ""):
                    u["registered_at"] = ""
                elif isinstance(reg, datetime):
                    # make tz-aware (assume UTC) and return isoformat
                    if reg.tzinfo is None:
                        reg = reg.replace(tzinfo=timezone.utc)
                    u["registered_at"] = reg.isoformat()
                elif isinstance(reg, str):
                    # try to parse; if parse fails return empty string
                    try:
                        dt = datetime.fromisoformat(reg)
                    except Exception:
                        u["registered_at"] = ""
                    else:
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        u["registered_at"] = dt.isoformat()
                else:
                    u["registered_at"] = ""

                out.append(u)
            return out


async def write_users(users: List[Dict[str, Any]]):
    """
    Replace users table contents with provided list.
    (Transactional delete + re-insert. Use for full-table replace.)
    - Ensures registered_at is inserted as datetime (or NULL).
    - Numeric fields coerced to Decimal.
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
                    # user_id column is bigint: try to convert or use as-is if not numeric
                    uid = u.get("user_id", "")
                    try:
                        uid_param = int(uid)
                    except Exception:
                        uid_param = str(uid)

                    # coins / totals -> Decimal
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

                    # registered_at may be datetime, ISO string, or empty; convert -> datetime or None
                    registered_raw = u.get("registered_at")
                    if isinstance(registered_raw, datetime):
                        reg_param = registered_raw if registered_raw.tzinfo is not None else registered_raw.replace(tzinfo=timezone.utc)
                    elif isinstance(registered_raw, str) and registered_raw.strip():
                        try:
                            dt = datetime.fromisoformat(registered_raw.strip())
                        except Exception:
                            reg_param = None
                        else:
                            reg_param = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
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
                        reg_param,   # datetime or None
                    ))

                # single executemany for whole batch
                if batch:
                    await conn.executemany(insert_sql, batch)

# ------------------ upsert_user ------------------

async def upsert_user(user_id, username=None, role=None, coins=None, desc=None, ensure_appid1=True) -> Dict[str, Any]:
    """
    Create or update a user row by Telegram user_id (Postgres + asyncpg).
    Returns the user dict after write (with Decimal fields normalized and registered_at as ISO string).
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

                # construct new user (registered_at as datetime, not string)
                now_dt = datetime.utcnow().replace(tzinfo=timezone.utc)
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
                    "registered_at": now_dt,   # datetime object for DB
                }

                # insert (pass datetime object, not iso string)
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

                # return formatted dict (registered_at as iso string to keep old behavior)
                out = new_user.copy()
                out["registered_at"] = out["registered_at"].isoformat() if out["registered_at"] else ""
                # ensure string fields
                out["appid_1"] = out.get("appid_1") or ""
                out["appid_2"] = out.get("appid_2") or ""
                out["username"] = out.get("username") or ""
                out["role"] = out.get("role") or ""
                out["desc"] = out.get("desc") or ""
                out["coins"] = Decimal(str(out.get("coins") or "0"))
                out["total_spent"] = Decimal(str(out.get("total_spent") or "0"))
                out["total_earned"] = Decimal(str(out.get("total_earned") or "0"))
                return out

            # existing user -> work with the fetched row
            u = dict(row)

            # normalize Decimal fields (from DB)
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

            # apply updates to local dict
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

            # Build a minimal UPDATE statement: only update fields that were actually passed or generated
            update_cols = []
            update_params = []
            param_index = 1

            # Candidate columns we may update
            if username is not None:
                update_cols.append(f'username = ${param_index}'); update_params.append(u.get("username") or ""); param_index += 1
            if role is not None:
                update_cols.append(f'role = ${param_index}'); update_params.append(u.get("role") or ""); param_index += 1
            if coins is not None:
                update_cols.append(f'coins = ${param_index}'); update_params.append(u.get("coins") or Decimal("0")); param_index += 1
            if desc is not None:
                update_cols.append(f'"desc" = ${param_index}'); update_params.append(u.get("desc") or ""); param_index += 1
            # If appid_1 was generated here (only when it was absent initially), update it
            # We check that the DB value was empty (row['appid_1'] was falsy) and u['appid_1'] now has a value
            if (not row.get("appid_1")) and u.get("appid_1"):
                update_cols.append(f'appid_1 = ${param_index}'); update_params.append(u.get("appid_1") or ""); param_index += 1

            # If there is something to update, execute a targeted UPDATE
            if update_cols:
                where_index = param_index
                sql = f"""
                    UPDATE users
                    SET {', '.join(update_cols)}
                    WHERE user_id = ${where_index}
                """
                # add user_id as last param
                update_params.append(user_id_param)
                await conn.execute(sql, *update_params)

            # Normalize registered_at for return (DB returns datetime for timestamptz)
            reg = u.get("registered_at")
            if isinstance(reg, datetime):
                # return iso string (old behavior) — keep tz if present, otherwise assume UTC
                if reg.tzinfo is None:
                    reg = reg.replace(tzinfo=timezone.utc)
                u["registered_at"] = reg.isoformat()
            else:
                # If DB returned None or empty, keep empty string
                u["registered_at"] = reg or ""

            # ensure types consistent with old behavior for return value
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

# -------------------------
# LISTINGS (Postgres / asyncpg)
# -------------------------

# -------------------------
# READ LISTINGS
# -------------------------
async def read_listings() -> List[Dict[str, Any]]:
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
                    if created in (None, ""):
                        row["created_at"] = ""
                    elif isinstance(created, datetime):
                        if created.tzinfo is None:
                            created = created.replace(tzinfo=timezone.utc)
                        row["created_at"] = created.isoformat()
                    elif isinstance(created, str):
                        try:
                            dt = datetime.fromisoformat(created)
                        except Exception:
                            row["created_at"] = ""
                        else:
                            if dt.tzinfo is None:
                                dt = dt.replace(tzinfo=timezone.utc)
                            row["created_at"] = dt.isoformat()
                    else:
                        row["created_at"] = ""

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

                    # album_seq normalization
                    try:
                        row["album_seq"] = int(row["album_seq"]) if row.get("album_seq") not in (None, "", "NULL") else None
                    except Exception:
                        row["album_seq"] = None

                    res.append(row)
                return res
        except Exception:
            # preserve CSV-like behavior: on DB error return []
            return []


# -------------------------
# WRITE LISTINGS (delta sync, cheaper)
# -------------------------
async def write_listings(listings: List[Dict[str, Any]]):
    """
    Efficient replacement for full-table rewrite:
      - INSERT new rows
      - UPDATE rows that changed
      - DELETE rows missing from the provided list
    This preserves the 'table equals provided list' semantics while avoiding full rewrite.
    """
    async with lock:
        pool = await get_pg_pool()

        # Helper: normalize incoming record to canonical types for comparison
        def _norm_incoming(l: Dict[str, Any]) -> Dict[str, Any]:
            out: Dict[str, Any] = {}
            out["listing_id"] = str(l.get("listing_id") or str(uuid.uuid4())[:8])
            # seller_id as int or None
            try:
                out["seller_id"] = int(l.get("seller_id")) if str(l.get("seller_id") or "").strip().isdigit() else None
            except Exception:
                out["seller_id"] = None
            out["appid_1"] = l.get("appid_1") or ""
            out["appid_2"] = l.get("appid_2") or ""
            out["title"] = l.get("title") or ""
            out["album"] = l.get("album") or ""
            # price as Decimal
            try:
                out["price"] = Decimal(l.get("price") or "0")
            except Exception:
                out["price"] = Decimal("0")
            out["file_id"] = l.get("file_id") or ""
            out["preview_file_id"] = l.get("preview_file_id") or ""
            out["file_type"] = l.get("file_type") or ""
            out["file_text"] = l.get("file_text") or ""
            # ids -> int or None
            def _int_or_none(v):
                try:
                    return int(v) if v not in (None, "", "NULL") and str(v).strip().lstrip("-").isdigit() else None
                except Exception:
                    return None
            out["from_chat_id_user"] = _int_or_none(l.get("from_chat_id_user") or l.get("from_chat_id"))
            out["message_id_user"] = _int_or_none(l.get("message_id_user") or l.get("message_id"))
            out["from_chat_id_channel"] = _int_or_none(l.get("from_chat_id_channel"))
            out["message_id_channel"] = _int_or_none(l.get("message_id_channel"))
            # created_at -> datetime or None
            created_at_raw = l.get("created_at")
            if isinstance(created_at_raw, datetime):
                out["created_at"] = created_at_raw if created_at_raw.tzinfo is not None else created_at_raw.replace(tzinfo=timezone.utc)
            elif isinstance(created_at_raw, str) and created_at_raw.strip():
                try:
                    dt = datetime.fromisoformat(created_at_raw.strip())
                except Exception:
                    out["created_at"] = None
                else:
                    out["created_at"] = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
            else:
                out["created_at"] = None
            out["status"] = l.get("status") or "pending"
            try:
                out["album_seq"] = int(l.get("album_seq")) if l.get("album_seq") not in (None, "", "NULL") else None
            except Exception:
                out["album_seq"] = None
            try:
                out["duration"] = int(l.get("duration")) if l.get("duration") not in (None, "", "NULL") else None
            except Exception:
                out["duration"] = None
            try:
                out["file_size"] = int(l.get("file_size")) if l.get("file_size") not in (None, "", "NULL") else None
            except Exception:
                out["file_size"] = None
            return out

        # build incoming map keyed by listing_id
        incoming_map: Dict[str, Dict[str, Any]] = {}
        for l in listings or []:
            norm = _norm_incoming(l)
            incoming_map[norm["listing_id"]] = norm

        async with pool.acquire() as conn:
            # fetch all existing rows once and normalize
            rows = await conn.fetch("SELECT * FROM listings")
            existing_map: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                row = dict(r)
                lid = str(row.get("listing_id") or "")
                try:
                    seller_val = int(row.get("seller_id")) if row.get("seller_id") not in (None, "") else None
                except Exception:
                    seller_val = None
                # created_at from DB will be datetime or None
                created_db = row.get("created_at")
                if isinstance(created_db, datetime) and created_db.tzinfo is None:
                    created_db = created_db.replace(tzinfo=timezone.utc)
                try:
                    price_val = Decimal(row.get("price") or "0")
                except Exception:
                    price_val = Decimal("0")
                existing_map[lid] = {
                    "listing_id": lid,
                    "seller_id": seller_val,
                    "appid_1": row.get("appid_1") or "",
                    "appid_2": row.get("appid_2") or "",
                    "title": row.get("title") or "",
                    "album": row.get("album") or "",
                    "price": price_val,
                    "file_id": row.get("file_id") or "",
                    "preview_file_id": row.get("preview_file_id") or "",
                    "file_type": row.get("file_type") or "",
                    "file_text": row.get("file_text") or "",
                    "from_chat_id_user": int(row.get("from_chat_id_user")) if row.get("from_chat_id_user") not in (None, "") else None,
                    "message_id_user": int(row.get("message_id_user")) if row.get("message_id_user") not in (None, "") else None,
                    "from_chat_id_channel": int(row.get("from_chat_id_channel")) if row.get("from_chat_id_channel") not in (None, "") else None,
                    "message_id_channel": int(row.get("message_id_channel")) if row.get("message_id_channel") not in (None, "") else None,
                    "created_at": created_db,
                    "status": row.get("status") or "pending",
                    "album_seq": int(row.get("album_seq")) if row.get("album_seq") not in (None, "", "NULL") else None,
                    "duration": int(row.get("duration")) if row.get("duration") not in (None, "", "NULL") else None,
                    "file_size": int(row.get("file_size")) if row.get("file_size") not in (None, "", "NULL") else None,
                }

            incoming_ids = set(incoming_map.keys())
            existing_ids = set(existing_map.keys())

            to_insert = incoming_ids - existing_ids
            to_update = incoming_ids & existing_ids
            to_delete = existing_ids - incoming_ids

            insert_batch = []
            for lid in to_insert:
                inc = incoming_map[lid]
                insert_batch.append((
                    inc["listing_id"],
                    inc["seller_id"],
                    inc["appid_1"],
                    inc["appid_2"],
                    inc["title"],
                    inc["album"],
                    inc["price"],
                    inc["file_id"],
                    inc["preview_file_id"],
                    inc["file_type"],
                    inc["file_text"],
                    inc["from_chat_id_user"],
                    inc["message_id_user"],
                    inc["from_chat_id_channel"],
                    inc["message_id_channel"],
                    inc["created_at"],
                    inc["status"],
                    inc["album_seq"],
                    inc["duration"],
                    inc["file_size"],
                ))

            # Do bulk insert
            insert_sql = """
                INSERT INTO listings (
                    listing_id, seller_id, appid_1, appid_2, title, album, price,
                    file_id, preview_file_id, file_type, file_text, from_chat_id_user, message_id_user,
                    from_chat_id_channel, message_id_channel, created_at, status, album_seq, duration, file_size
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20)
            """
            if insert_batch:
                await conn.executemany(insert_sql, insert_batch)

            # Update changed rows: compare normalized values, then issue updates only for differing fields
            for lid in to_update:
                inc = incoming_map[lid]
                db = existing_map.get(lid)
                if not db:
                    continue
                # determine changed fields
                changes: Dict[str, Any] = {}
                # compare field-by-field; Decimal and datetime comparisons handled carefully
                cmp_fields = [
                    "seller_id","appid_1","appid_2","title","album","price","file_id","preview_file_id",
                    "file_type","file_text","from_chat_id_user","message_id_user","from_chat_id_channel",
                    "message_id_channel","created_at","status","album_seq","duration","file_size"
                ]
                for k in cmp_fields:
                    a = db.get(k)
                    b = inc.get(k)
                    if isinstance(a, Decimal) and isinstance(b, Decimal):
                        if a != b:
                            changes[k] = b
                    elif isinstance(a, datetime) or isinstance(b, datetime):
                        # normalize to iso for comparison (None handled)
                        a_iso = a.isoformat() if isinstance(a, datetime) else None
                        b_iso = b.isoformat() if isinstance(b, datetime) else None
                        if a_iso != b_iso:
                            changes[k] = b
                    else:
                        # simple equality; convert None/"" differences intentionally
                        if a != b:
                            changes[k] = b

                if changes:
                    # reuse update_listing_by_id which already contains coercion logic
                    await update_listing_by_id(lid, **changes)

            # Delete rows that are not present in incoming list (to preserve "replace all" semantics)
            if to_delete:
                # executemany delete
                delete_args = [(did,) for did in to_delete]
                await conn.executemany("DELETE FROM listings WHERE listing_id = $1", delete_args)


# -------------------------
# UPDATE SINGLE LISTING
# -------------------------
async def update_listing_by_id(listing_id: str, **fields) -> bool:
    """
    Update a single listing row using SQL. Returns True if row changed.
    Uses RETURNING for reliable feedback.
    Accepts same field names as columns. Handles type coercion for price, durations, ids, created_at.
    """
    if not fields:
        return False

    async with lock:
        pool = await get_pg_pool()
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
            elif k in ("duration", "file_size", "album_seq"):
                try:
                    values.append(int(v) if v is not None and v != "" else None)
                except Exception:
                    values.append(None)
            elif k in ("from_chat_id_user", "message_id_user", "from_chat_id_channel", "message_id_channel", "seller_id"):
                try:
                    values.append(int(v) if v is not None and v != "" else None)
                except Exception:
                    values.append(None)
            elif k == "created_at":
                if isinstance(v, datetime):
                    values.append(v if v.tzinfo is not None else v.replace(tzinfo=timezone.utc))
                elif isinstance(v, str) and v.strip():
                    try:
                        dt = datetime.fromisoformat(v.strip())
                    except Exception:
                        values.append(None)
                    else:
                        values.append(dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc))
                else:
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

