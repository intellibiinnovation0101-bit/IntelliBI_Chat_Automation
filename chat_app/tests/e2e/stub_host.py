"""A stand-in for a portal (HRIntel) for the browser test: the same three things HRIntel serves for chat, and a page with a header.
Whoever the cookie `who` names is 'signed in'. Tickets are signed with the test key exactly as Identity signs them."""
import base64, json, sys, time
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from cryptography.hazmat.primitives import serialization
import uvicorn

port, ws_url, keyfile, widget, page = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
key = serialization.load_pem_private_key(open(keyfile, "rb").read(), password=None)
app = FastAPI()
NAMES = json.loads(sys.argv[6]) if len(sys.argv) > 6 else {}
b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")


def who(r: Request):
    return r.cookies.get("who", "")


@app.get("/")
def index():
    return HTMLResponse(open(page, encoding="utf-8").read())


@app.get("/as/{emp}")
def as_(emp: str):
    r = Response(status_code=302, headers={"Location": "/"})
    r.set_cookie("who", emp)
    return r


@app.get("/ibi/chat.js")
def js():
    return Response(open(widget, "rb").read(), media_type="application/javascript", headers={"Cache-Control": "no-store"})


@app.get("/api/chat/config")
def cfg(r: Request):
    if not who(r):
        return JSONResponse({"error": "sign in"}, 401)
    return {"enabled": True, "ws": ws_url}


@app.post("/api/chat/ticket")
async def ticket(r: Request):
    if r.headers.get("x-hrintel") != "1":
        return JSONResponse({"error": "no"}, 403)
    if not who(r):
        return JSONResponse({"error": "sign in"}, 401)
    t = int(time.time())
    body = json.dumps({"iss": "intellibi-identity", "aud": "chat", "typ": "chat-ticket", "sub": who(r), "name": NAMES.get(who(r), who(r)), "sid": "S-" + who(r), "iat": t, "exp": t + 90}, separators=(",", ":"), sort_keys=True).encode()
    return {"ok": True, "ticket": "ibi1." + b64(body) + "." + b64(key.sign(body))}


uvicorn.run(app, host="127.0.0.1", port=port, log_level="error")
