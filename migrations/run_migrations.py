# migrations/run_migrations.py
import os
import sys
import aiosqlite
import asyncio
from pathlib import Path
from datetime import datetime
import importlib.util

MIGRATIONS_DIR = Path(__file__).parent
VERSIONS_DIR = MIGRATIONS_DIR / "versions"
DB_PATH = Path("gando") / "gando.db"   # adjust if different; should match your storage.DB_PATH

async def ensure_schema_migrations(conn):
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT
        );
    """)
    await conn.commit()

def find_migration_files():
    files = sorted([p for p in VERSIONS_DIR.iterdir() if p.is_file() and (p.suffix == ".sql" or p.suffix == ".py")])
    return files

async def applied_versions(conn):
    out = set()
    async with conn.execute("SELECT version FROM schema_migrations") as cur:
        async for r in cur:
            out.add(r[0])
    return out

async def apply_sql_migration(conn, path: Path):
    sql = path.read_text(encoding="utf-8")
    await conn.executescript(sql)
    await conn.commit()

async def apply_py_migration(conn, path: Path):
    """
    Loads the Python migration module and calls upgrade(conn).
    upgrade can be async or sync. The module should expose 'upgrade(conn)'.
    """
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "upgrade"):
        raise RuntimeError(f"Python migration {path.name} must define upgrade(conn) function")
    res = mod.upgrade(conn)
    if asyncio.iscoroutine(res):
        await res

async def run_migrations():
    if not VERSIONS_DIR.exists():
        print("[MIGRATE] No migrations folder found:", VERSIONS_DIR)
        return

    async with aiosqlite.connect(str(DB_PATH)) as conn:
        await ensure_schema_migrations(conn)
        done = await applied_versions(conn)
        files = find_migration_files()
        to_apply = []
        for p in files:
            # version key: filename without suffix
            ver = p.name
            if ver in done:
                continue
            to_apply.append((ver, p))

        if not to_apply:
            print("[MIGRATE] No new migrations to apply.")
            return

        print(f"[MIGRATE] {len(to_apply)} new migration(s) to apply.")
        for ver, p in to_apply:
            print(f"[MIGRATE] Applying {ver} ...")
            try:
                if p.suffix == ".sql":
                    await apply_sql_migration(conn, p)
                elif p.suffix == ".py":
                    await apply_py_migration(conn, p)
                else:
                    raise RuntimeError("Unsupported migration type: " + str(p))
            except Exception as e:
                print(f"[MIGRATE] Error applying {ver}: {e}")
                raise

            # record applied migration
            now = datetime.utcnow().isoformat()
            await conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?,?)", (ver, now))
            await conn.commit()
            print(f"[MIGRATE] Applied {ver}")

if __name__ == "__main__":
    # run standalone
    asyncio.run(run_migrations())
