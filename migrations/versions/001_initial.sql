-- migrations/versions/001_initial.sql
-- Initial schema: users, listings, ledger, requests
PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT,
    role TEXT,
    coins TEXT,
    appid_1 TEXT,
    appid_2 TEXT,
    total_spent TEXT,
    total_earned TEXT,
    desc TEXT,
    registered_at TEXT
);

CREATE TABLE IF NOT EXISTS listings (
    listing_id TEXT PRIMARY KEY,
    seller_id TEXT,
    appid_1 TEXT,
    appid_2 TEXT,
    title TEXT,
    album TEXT,
    price TEXT,
    file_id TEXT,
    file_type TEXT,
    file_text TEXT,
    from_chat_id_user TEXT,
    message_id_user TEXT,
    from_chat_id_channel TEXT,
    message_id_channel TEXT,
    created_at TEXT,
    status TEXT,
    album_seq INTEGER,
    last_error TEXT,
    retries INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ledger (
    tx_id TEXT PRIMARY KEY,
    buyer_id TEXT,
    seller_id TEXT,
    listing_id TEXT,
    amount TEXT,
    fee TEXT,
    timestamp TEXT,
    type TEXT
);

CREATE TABLE IF NOT EXISTS requests (
    from_user_id TEXT,
    from_appid TEXT,
    to_user_id TEXT,
    archived_message_id TEXT,
    ist_time TEXT
);

COMMIT;
