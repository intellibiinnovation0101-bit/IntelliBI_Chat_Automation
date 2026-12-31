"""Load test with FICTIONAL people: starts the real chat service on this computer with N fake employees, connects all of them at once and has
pairs chat for a while. Reports delivery time (send -> the other person receives it), losses and the service's memory. Touches nothing real.
    python load_test.py --people 200 --seconds 30 --rate 0.5
"""
import argparse, asyncio, base64, json, os, random, socket, statistics, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(os.path.dirname(HERE), "chat_app")


def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


async def main(a):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import websockets
    tmp = tempfile.mkdtemp(prefix="chatload-")
    key = Ed25519PrivateKey.generate()
    os.makedirs(os.path.join(tmp, "credentials"))
    open(os.path.join(tmp, "credentials", "identity_public.pem"), "wb").write(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    people = [{"emp_id": f"L{i:04d}", "name": f"Load Person {i}", "dept": "Test", "desig": "Tester", "branch": "X", "status": "Active"} for i in range(a.people)]
    json.dump({"people": people}, open(os.path.join(tmp, "people.json"), "w"))
    port = free()
    json.dump({"host": "127.0.0.1", "port": port, "tls_cert": "", "tls_key": "", "db_path": os.path.join(tmp, "chat.db"), "directory_file": os.path.join(tmp, "people.json"),
               "allowed_origins": [], "send_per_minute": 100000, "idle_seconds": 600}, open(os.path.join(tmp, "config.yaml"), "w"))
    srv = subprocess.Popen([sys.executable, "-c", f"import sys;sys.path.insert(0,r'{APP}');from chat.server import main;main()"], env=dict(os.environ, CHAT_HOME=tmp))
    for _ in range(100):
        try: socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError: await asyncio.sleep(0.1)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")

    def ticket(emp):
        t = int(time.time())
        body = json.dumps({"iss": "intellibi-identity", "aud": "chat", "typ": "chat-ticket", "sub": emp, "name": emp, "sid": "S" + emp, "iat": t, "exp": t + 90}, separators=(",", ":"), sort_keys=True).encode()
        return "ibi1." + b64(body) + "." + b64(key.sign(body))

    lat, sent, got, errors = [], [0], [0], [0]
    stop_at = [0.0]

    async def client(i):
        me, peer = people[i]["emp_id"], people[i ^ 1]["emp_id"] if (i ^ 1) < a.people else people[0]["emp_id"]
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws", max_size=None, ping_interval=None) as ws:
                await ws.send(json.dumps({"t": "auth", "ticket": ticket(me)}))
                json.loads(await ws.recv())
                await ready.wait()
                async def rd():
                    async for raw in ws:
                        f = json.loads(raw)
                        if f["t"] == "msg" and not f.get("mine"):
                            got[0] += 1; lat.append((time.time() - float(f["text"].split("|")[1])) * 1000)
                        elif f["t"] == "error":
                            errors[0] += 1
                r = asyncio.create_task(rd())
                n = 0
                while time.time() < stop_at[0]:
                    await asyncio.sleep(random.expovariate(a.rate))
                    if time.time() >= stop_at[0]:
                        break
                    n += 1
                    await ws.send(json.dumps({"t": "send", "to": peer, "cid": f"{me}-{n}", "text": f"m{n}|{time.time()}"})); sent[0] += 1
                await asyncio.sleep(2); r.cancel()
        except Exception as e:
            errors[0] += 1; print("client error", i, type(e).__name__, e)

    ready = asyncio.Event()
    t0 = time.time()
    tasks = [asyncio.create_task(client(i)) for i in range(a.people)]
    await asyncio.sleep(max(3, a.people / 100))
    print(f"{a.people} people connected in {time.time() - t0:.1f}s")
    stop_at[0] = time.time() + a.seconds
    ready.set()
    await asyncio.gather(*tasks)
    import urllib.request
    h = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/health"))
    try:
        rss = int(open(f"/proc/{srv.pid}/status").read().split("VmRSS:")[1].split()[0]) // 1024
    except Exception:
        rss = -1
    srv.terminate(); srv.wait(10)
    lat.sort()
    pct = lambda p: lat[min(len(lat) - 1, int(len(lat) * p))] if lat else float("nan")
    print(f"sent {sent[0]}  received {got[0]}  lost {sent[0] - got[0]}  errors {errors[0]}")
    print(f"delivery ms: median {statistics.median(lat) if lat else 0:.1f}  p95 {pct(.95):.1f}  p99 {pct(.99):.1f}  max {lat[-1] if lat else 0:.1f}")
    print(f"service memory {rss} MB  messages stored {h['messages']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--people", type=int, default=200); ap.add_argument("--seconds", type=int, default=30); ap.add_argument("--rate", type=float, default=0.5, help="messages per person per second")
    asyncio.run(main(ap.parse_args()))
