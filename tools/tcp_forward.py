"""A plain TCP relay (what Windows 'netsh interface portproxy' is): bytes in, bytes out, no knowledge of HTTP. Used to prove the chat
protocol works through such a forward.   python tcp_forward.py LISTEN_PORT TARGET_PORT"""
import asyncio, sys

async def pipe(r, w):
    try:
        while (d := await r.read(65536)):
            w.write(d); await w.drain()
    except Exception:
        pass
    finally:
        w.close()

async def handle(cr, cw, tp):
    sr, sw = await asyncio.open_connection("127.0.0.1", tp)
    await asyncio.gather(pipe(cr, sw), pipe(sr, cw))

async def main(lp, tp):
    s = await asyncio.start_server(lambda r, w: handle(r, w, tp), "127.0.0.1", lp)
    async with s: await s.serve_forever()

asyncio.run(main(int(sys.argv[1]), int(sys.argv[2])))
