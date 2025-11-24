# main_auto_tor.py
import os
import asyncio
import aiohttp
from aiohttp_socks import ProxyConnector
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

# aiogram session wrapper import (try common path then fallback)
try:
    from aiogram.client.session import AiohttpSession
except Exception:
    from aiogram.client.session.aiohttp import AiohttpSession

# project imports (adjust as needed)
from storage import init_db
from migrations.run_migrations import run_migrations
from handlers import register_handlers
from utils import publish_pending_listings

BOT_TOKEN = os.environ.get("BOT_TOKEN") or "7919817684:AAGm687nNLF28Rg0emHH_u0C4Bg9nakmCHI"
if BOT_TOKEN in (None, "", "REPLACE_ME"):
    raise SystemExit("Missing BOT_TOKEN")

# candidate SOCKS endpoints to try (order matters)
CANDIDATES = [

    "socks5://127.0.0.1:9150",           # Tor Browser (Windows)
    "socks5://127.0.0.1:9050",           # system Tor
    os.environ.get("TOR_SOCKS"),         # explicit override (may be None)
]

async def _probe_proxy(proxy_url: str, timeout: float = 4.0):
    """Return True if we can open a short HTTP request through this proxy."""
    if not proxy_url:
        return False
    try:
        connector = ProxyConnector.from_url(proxy_url)
        async with aiohttp.ClientSession(connector=connector) as sess:
            async with sess.get("https://httpbin.org/ip", timeout=timeout) as resp:
                # treat any HTTP response as success (exit node responded)
                await resp.text()
                return True
    except Exception:
        return False

async def choose_tor_socks():
    """
    Robust Tor detection:
      - Try common local Tor sockets first (9150 then 9050)
      - Then try TOR_SOCKS env var if provided
      - Return the first working socks URL or None
    """
    candidates = [
        "socks5://127.0.0.1:9150",   # Tor Browser default
        "socks5://127.0.0.1:9050",   # system tor
    ]

    # If user provided an override, test it last (so local Tor is preferred)
    env_val = os.environ.get("TOR_SOCKS")
    if env_val:
        # normalize small variants like "127.0.0.1:9150" -> "socks5://127.0.0.1:9150"
        if not env_val.startswith("socks"):
            if "://" not in env_val:
                env_val = "socks5://" + env_val
            else:
                env_val = "socks5://" + env_val.split("://", 1)[1]
        candidates.append(env_val)

    for cand in candidates:
        if not cand:
            continue
        print(f"[DBG] probing {cand} ...")
        ok = await _probe_proxy(cand)
        if ok:
            print(f"[INFO] Selected TOR proxy: {cand}")
            return cand

    print("[FATAL] No working Tor SOCKS proxy found (checked common ports and TOR_SOCKS).")
    return None


async def main():
    await init_db()
    await run_migrations()

    # probe for proxy (reuse your choose_tor_socks helper)
    proxy_url = await choose_tor_socks()

    # ENFORCE: if no proxy found, exit (do NOT fallback)
    if not proxy_url:
        print("[FATAL] No working Tor SOCKS proxy detected. Aborting to avoid IP exposure.")
        # you may choose to raise SystemExit or just return
        raise SystemExit(1)

    print(f"[INFO] Using proxy: {proxy_url} — performing final Tor IP check (will abort on failure)")

    # perform one-time explicit IP check using a short-lived session and fail if it doesn't return a usable IP
    try:
        test_connector = ProxyConnector.from_url(proxy_url)
        test_sess = aiohttp.ClientSession(connector=test_connector)
        try:
            async with test_sess.get("https://api.ipify.org?format=json", timeout=8) as resp:
                text = await resp.text()
                # try to parse simple JSON like {"ip":"x.x.x.x"} or raw ip string
                print("[DBG] Tor-check response:", text.strip())
                # simple heuristic: if response contains digits and dots, assume success
                import re
                if not re.search(r"\d+\.\d+\.\d+\.\d+", text):
                    raise RuntimeError("Tor IP check did not return an IP")
        finally:
            await test_sess.close()
    except Exception as exc:
        print("[FATAL] Tor IP check failed or returned no IP:", exc)
        raise SystemExit(2)

    # if we reach here, proxy is good and test returned an IP — proceed to create aiogram session
    aiogram_session = AiohttpSession(proxy=proxy_url)
    bot = Bot(token=BOT_TOKEN, session=aiogram_session)
    dp = Dispatcher(storage=MemoryStorage())
    await register_handlers(dp, bot)
    asyncio.create_task(publish_pending_listings(bot))

    try:
        await dp.start_polling(bot)
    finally:
        try:
            await aiogram_session.close()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())

