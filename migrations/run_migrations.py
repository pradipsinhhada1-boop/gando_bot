# migrations/run_migrations.py
import os
import sys
import asyncio
import importlib.util
from pathlib import Path
from datetime import datetime

import asyncpg

# Directories
MIGRATIONS_DIR = Path(__file__).parent
VERSIONS_DIR = MIGRATIONS_DIR / "versions"

# Postgres DSN (reuse same pattern as rest of project)
PG_DSN = os.environ.get(
    "PG_DSN",
    "postgresql://gando_user:gando_pass@127.0.0.1:5432/gando",
)


async def ensure_schema_migrations(conn: asyncpg.Connection):
    """
    Ensure the schema_migrations table exists in Postgres.
    """
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ
        );
        """
    )


def find_migration_files():
    """
    Return sorted list of *.sql and *.py files in the versions directory.
    """
    if not VERSIONS_DIR.exists():
        return []
    files = sorted(
        p
        for p in VERSIONS_DIR.iterdir()
        if p.is_file() and p.suffix in {".sql", ".py"}
    )
    return files


async def applied_versions(conn: asyncpg.Connection):
    """
    Return a set of version strings already applied (from schema_migrations).
    """
    rows = await conn.fetch("SELECT version FROM schema_migrations")
    return {r["version"] for r in rows}


async def apply_sql_migration(conn: asyncpg.Connection, path: Path):
    """
    Apply a .sql migration file using asyncpg. The SQL file may contain
    multiple statements separated by semicolons.
    """
    sql = path.read_text(encoding="utf-8").strip()
    if not sql:
        return

    # asyncpg supports multiple statements in one execute call as long as
    # they are separated by semicolons.
    await conn.execute(sql)


async def apply_py_migration(conn: asyncpg.Connection, path: Path):
    """
    Loads the Python migration module and calls upgrade(conn).

    The module should define: upgrade(conn)
    - upgrade can be async or sync.
    - conn is an asyncpg.Connection instance.
    """
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    if not hasattr(mod, "upgrade"):
        raise RuntimeError(
            f"Python migration {path.name} must define upgrade(conn) function"
        )

    res = mod.upgrade(conn)
    if asyncio.iscoroutine(res):
        await res


async def run_migrations():
    if not VERSIONS_DIR.exists():
        print("[MIGRATE] No migrations folder found:", VERSIONS_DIR)
        return

    print(f"[MIGRATE] Using Postgres DSN: {PG_DSN}")

    conn = await asyncpg.connect(PG_DSN)
    try:
        await ensure_schema_migrations(conn)
        done = await applied_versions(conn)
        files = find_migration_files()

        to_apply = []
        for p in files:
            # use filename (including suffix) as version key to match old behavior
            ver = p.name
            if ver in done:
                continue
            to_apply.append((ver, p))

        if not to_apply:
            print("[MIGRATE] No new migrations to apply.")
            return

        print(f"[MIGRATE] {len(to_apply)} new migration(s) to apply.")

        # run each migration inside its own transaction
        for ver, p in to_apply:
            print(f"[MIGRATE] Applying {ver} ...")
            try:
                async with conn.transaction():
                    if p.suffix == ".sql":
                        await apply_sql_migration(conn, p)
                    elif p.suffix == ".py":
                        await apply_py_migration(conn, p)
                    else:
                        raise RuntimeError("Unsupported migration type: " + str(p))

                    now = datetime.utcnow()
                    await conn.execute(
                        """
                        INSERT INTO schema_migrations (version, applied_at)
                        VALUES ($1, $2)
                        """,
                        ver,
                        now,
                    )
                print(f"[MIGRATE] Applied {ver}")
            except Exception as e:
                print(f"[MIGRATE] Error applying {ver}: {e}")
                # Let error bubble so you notice & fix migration
                raise

    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(run_migrations())
