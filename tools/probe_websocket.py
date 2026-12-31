"""Proves a WebSocket survives the path to the chat service (the port forward, TLS, the certificate) and stays open while idle.
Needs the chat service started with  probe_enabled: true  in config.yaml (a harmless echo socket at /ws/probe).
    python probe_websocket.py wss://chat.intellibi.internal/ws/probe --seconds 120 --every 25
Prints one line per exchange and a verdict. Sends no message text of anyone; touches no data."""
import argparse, asyncio, json, ssl, sys, time


async def run(a):
    import websockets
    ctx = None
    if a.url.startswith("wss://"):
        ctx = ssl.create_default_context(cafile=a.ca) if a.ca else ssl.create_default_context()
    t0 = time.time()
    async with websockets.connect(a.url, ssl=ctx, ping_interval=None, open_timeout=15) as ws:
        hello = json.loads(await ws.recv())
        print(f"{time.time() - t0:6.1f}s  connected, server says ok={hello.get('ok')}")
        n = 0
        while time.time() - t0 < a.seconds:
            await asyncio.sleep(a.every)
            n += 1
            s = time.time()
            await ws.send("hello %d" % n)
            r = json.loads(await asyncio.wait_for(ws.recv(), 10))
            print(f"{time.time() - t0:6.1f}s  echo {n} ok ({(time.time() - s) * 1000:.0f} ms)  type={r.get('t')}")
    print(f"PASS: the connection stayed open for {time.time() - t0:.0f} s with {n} exchanges")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("url"); ap.add_argument("--seconds", type=int, default=120); ap.add_argument("--every", type=int, default=25)
    ap.add_argument("--ca", default="", help="the IntelliBI root certificate file, if this PC does not trust it already")
    try:
        asyncio.run(run(ap.parse_args()))
    except Exception as e:
        print("FAIL:", type(e).__name__, e); sys.exit(1)
