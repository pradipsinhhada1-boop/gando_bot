import asyncio
from aiohttp_socks import ProxyConnector
import aiohttp

async def probe(proxy):
    try:
        c = ProxyConnector.from_url(proxy)
        async with aiohttp.ClientSession(connector=c) as s:
            async with s.get("https://api.ipify.org?format=json", timeout=6) as r:
                print(proxy, "ok ->", await r.text())
    except Exception as e:
        print(proxy, "failed:", e)

asyncio.run(probe("socks5://127.0.0.1:9150"))
