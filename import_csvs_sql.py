import psycopg2

DB = dict(
    host="127.0.0.1",
    dbname="gando",
    user="gando_user",
    password="gando_pass",
    port=5432,
)

CSV = {
    "users":    r"C:\Users\pradi\Desktop\pyworkspace\gando\users.csv",
    "listings": r"C:\Users\pradi\Desktop\pyworkspace\gando\listings.csv",
    "ledger":   r"C:\Users\pradi\Desktop\pyworkspace\gando\ledger.csv",
    "requests": r"C:\Users\pradi\Desktop\pyworkspace\gando\requests.csv",
}

COPY = {
    "users": """
        COPY users (
            user_id, username, role, coins,
            appid_1, appid_2,
            total_spent, total_earned,
            "desc", registered_at
        )
        FROM STDIN WITH CSV HEADER
    """,
    "listings": """
        COPY listings (
            listing_id, seller_id, appid_1, appid_2,
            title, album, price,
            file_id, file_type, file_text,
            from_chat_id_user, message_id_user,
            from_chat_id_channel, message_id_channel,
            created_at, status, album_seq,
            last_error, retries,
            preview_file_id, duration, file_size,
            from_chat_id_channel_preview, message_id_channel_preview,
            preview_upload_file_id
        )
        FROM STDIN WITH CSV HEADER
    """,
    "ledger": """
        COPY ledger (
            tx_id, buyer_id, seller_id, listing_id,
            amount, fee, "timestamp", type
        )
        FROM STDIN WITH CSV HEADER
    """,
    "requests": """
        COPY requests (
            from_user_id, from_appid, to_user_id,
            archived_message_id, ist_time
        )
        FROM STDIN WITH CSV HEADER
    """,
}

def import_table(name, cur):
    path = CSV[name]
    print(f"Importing {name} from {path}")
    with open(path, "r", encoding="utf-8") as f:
        cur.copy_expert(COPY[name], f)

if __name__ == "__main__":
    with psycopg2.connect(**DB) as conn:
        with conn.cursor() as cur:
            for t in ("users", "listings", "ledger", "requests"):
                import_table(t, cur)
            conn.commit()
    print("Import completed.")
