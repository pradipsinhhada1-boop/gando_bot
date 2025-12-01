import os
from pathlib import Path

import psycopg2

# Use env var if provided, else default DSN
PG_DSN = os.environ.get(
    "PG_DSN",
    "postgresql://gando_user:gando_pass@127.0.0.1:5432/gando",
)

# Base directory where CSV files live.
# This assumes: project_root/gando/users.csv etc.
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "gando"

CSV = {
    "users":    DATA_DIR / "users.csv",
    "listings": DATA_DIR / "listings.csv",
    "ledger":   DATA_DIR / "ledger.csv",
    "requests": DATA_DIR / "requests.csv",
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


def import_table(name: str, cur) -> None:
    path = CSV[name]
    if not path.exists():
        raise FileNotFoundError(f"CSV file for '{name}' not found: {path}")

    print(f"Importing {name} from {path}")
    with path.open("r", encoding="utf-8") as f:
        cur.copy_expert(COPY[name], f)


if __name__ == "__main__":
    print(f"Connecting to PostgreSQL via DSN: {PG_DSN}")
    with psycopg2.connect(PG_DSN) as conn:
        with conn.cursor() as cur:
            for t in ("users", "listings", "ledger", "requests"):
                import_table(t, cur)
            conn.commit()
    print("Import completed.")
