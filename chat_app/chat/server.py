"""The chat service: one WebSocket endpoint (/ws) plus /health. Sign-in is a short-lived ticket from IntelliBI Identity sent as the FIRST frame
(never in the address, so it cannot land in a log). Message text is never logged."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from urllib.parse import unquote

from .errors import ChatError

from . import APP_VERSION
from .auth import load_public_keys, verify_ticket
from .config import Settings, load_settings
from .directory import make_directory
from .files import Scanner
from .hub import Conn, Hub
from .service import ChatService, now
from .store import Store

log = logging.getLogger("chat")
MAX_FRAME = 16 * 1024
AVATAR_FRAME = 120 * 1024                  # only a profile-picture frame may be larger than MAX_FRAME


def cert_days_left(path: str):
    """Days until the TLS certificate expires, or None when there is no readable certificate."""
    try:
        import datetime as dt
        from cryptography import x509
        c = x509.load_pem_x509_certificate(open(path, "rb").read())
        exp = getattr(c, "not_valid_after_utc", None) or c.not_valid_after.replace(tzinfo=dt.timezone.utc)
        return int((exp - dt.datetime.now(dt.timezone.utc)).total_seconds() // 86400)
    except Exception:
        return None


def create_app(settings: Optional[Settings] = None, *, directory=None, public_keys=None) -> FastAPI:
    st = settings or load_settings()
    store = Store(st.path(st.db_path) if st.db_path != ":memory:" else ":memory:")
    svc = ChatService(store, notice_required=st.notice_required, max_text=st.max_text, history_page=st.history_page, retention_years=st.retention_years, audit_keep_days=st.audit_keep_days,
                      group_max=st.group_max, pin_max=st.pin_max, edit_minutes=st.edit_minutes, delete_hours=st.delete_hours, department_groups=st.department_groups,
                      announcer_departments=st.announcer_departments, announcer_designations=st.announcer_designations,
                      files_dir=st.path(st.files_dir) if st.db_path != ":memory:" else None, scanner=Scanner(st.scan_command, st.scan_ok_codes, st.scan_threat_codes, st.scan_timeout),
                      file_max_mb=st.file_max_mb, attachments_enabled=st.attachments_enabled, export_designations=st.export_authority_designations,
                      export_second_approvers=st.export_second_approvers, export_valid_days=st.export_valid_days, export_reason_min=st.export_reason_min, away_stale_minutes=st.away_stale_minutes)
    hub = Hub(svc, send_per_minute=st.send_per_minute, typing_gap=st.typing_gap_seconds, settle=st.popup_settle_seconds, avatar_max=st.avatar_max_bytes)
    keys = public_keys if public_keys is not None else []
    if not keys:
        try:
            with open(st.path(st.identity_public_key), "r", encoding="utf-8") as f:
                keys = load_public_keys(f.read())
        except OSError:
            keys = []
    state: Dict[str, Any] = {"directory": directory or make_directory(st), "rev_last": 0, "synced": 0, "sync_error": "", "keys": keys, "started": time.time()}

    async def sync_directory() -> None:
        try:
            people = await state["directory"].people()
            r = svc.sync_people(people)
            state["synced"], state["sync_error"] = now(), ""
            for emp in list(hub.by_emp):                 # anyone no longer eligible is signed out of chat at once
                if not svc.eligible(emp):
                    hub.kick(emp, why="not-eligible")
            if r["dropped"]:
                svc.audit("chat", "directory-dropped", "", str(r["dropped"]))
        except FileNotFoundError:                       # not connected to Identity yet (no client secret / public key): say so once, plainly
            state["sync_error"] = "not-connected"
            if not state.get("told"):
                state["told"] = True
                log.warning("Not connected to IntelliBI Identity yet (credentials/chat_client.secret is missing), so nobody can sign in to chat. "
                            "This is expected until tools/setup_chat_credentials.py has been run. To try chat now, use 'Try Chat Demo (fictional people).bat'.")
        except Exception as e:                          # Identity down: keep running with the last known directory
            state["sync_error"] = type(e).__name__
            log.warning("directory sync failed: %s", type(e).__name__)

    async def poll_revocations() -> None:
        try:
            r = await state["directory"].revoked_since(state["rev_last"])
            for it in r.get("items", []):
                n = hub.kick(str(it.get("emp_id") or ""), str(it.get("sid") or ""), why="signed-out") if it.get("emp_id") else 0
                if n:
                    svc.audit("chat", "signed-out", str(it.get("emp_id")), f"{n} connection(s)")
            state["rev_last"] = int(r.get("last", state["rev_last"]))
        except FileNotFoundError:
            pass                                        # already explained by the directory sync
        except Exception as e:
            log.warning("revocation poll failed: %s", type(e).__name__)

    async def poll_away(fetch: bool = True) -> None:
        """HR's "on leave, no punch-in" list (through Identity), and the end of any out-of-office day. Never blocks or breaks chat."""
        try:
            if fetch and st.away_enabled and hasattr(state["directory"], "away"):
                try:
                    r = await state["directory"].away()
                    if r.get("ok"):
                        svc.sync_away(list(r.get("people") or []), int(r.get("as_of") or 0))
                except FileNotFoundError:
                    pass
                except Exception as e:                       # an older Identity does not know the request yet: nothing automatic, manual still works
                    if not state.get("away_told"):
                        state["away_told"] = True
                        log.info("automatic out of office is not available yet (%s)", type(e).__name__)
            hub.push_ooo(svc.ooo_changes())
        except Exception as e:
            log.warning("out-of-office update failed: %s", type(e).__name__)

    async def background() -> None:
        last_sync = last_rev = last_purge = last_away = 0.0
        while True:
            t = time.time()
            if t - last_sync >= st.directory_sync_minutes * 60:
                last_sync = t
                await sync_directory()
            if t - last_rev >= st.revocation_poll_seconds:
                last_rev = t
                await poll_revocations()
            if t - last_away >= min(60, st.away_poll_seconds):      # once a minute: HR's list (at its own pace) and any out-of-office day that has ended
                fetch = t - state.get("away_fetched", 0) >= st.away_poll_seconds
                last_away = t
                if fetch:
                    state["away_fetched"] = t
                await poll_away(fetch)
            if t - last_purge >= 86400:
                last_purge = t
                try:
                    r = svc.purge()
                    if r["messages"] or r["files"] or r["audit"]:
                        svc.audit("chat", "retention-purge", "", f"{r['messages']} messages, {r['files']} files, {r['audit']} audit rows")
                except Exception as e:
                    log.warning("purge failed: %s", type(e).__name__)
            for cs in list(hub.by_emp.values()):          # connections that went silent, or never renewed their ticket
                for c in list(cs):
                    if t - c.last_frame > st.idle_seconds or t - c.ticket_at > st.renew_minutes * 60:
                        c.put({"t": "bye", "why": "idle" if t - c.last_frame > st.idle_seconds else "renew"})
                        c.put({"t": "__close__"})
            await asyncio.sleep(5)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await sync_directory()
        task = asyncio.create_task(background())
        try:
            yield
        finally:
            task.cancel()
            store.close()

    app = FastAPI(title="IntelliBI Chat", version=APP_VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.svc, app.state.hub, app.state.st, app.state.sync = svc, hub, st, sync_directory
    app.state.chat_state = state
    app.state.poll_away = poll_away

    @app.get("/health")
    async def health():
        return {"ok": True, "version": APP_VERSION, "online": hub.count(), "people": svc.s.one("SELECT COUNT(*) n FROM person WHERE eligible=1")["n"],
                "directory_age": (now() - state["synced"]) if state["synced"] else None, "directory_error": state["sync_error"],
                "keys": len(state["keys"]), "uptime": int(time.time() - state["started"]), **hub.stats}

    @app.get("/healthz")
    async def healthz():
        """Nothing secret. Used by the start-up watchdog and the installer: app name, version, certificate days left, connection to Identity."""
        days = cert_days_left(st.path(st.tls_cert)) if st.tls_cert else None
        return {"app": "IntelliBI Chat", "version": APP_VERSION, "online": hub.count(), "certificate_days_left": days,
                "certificate_warning": bool(days is not None and days < 30), "identity_connected": not state["sync_error"] and bool(state["synced"]),
                "directory_error": state["sync_error"], "probe": bool(st.probe_enabled), "attachments": bool(st.attachments_enabled), "scanner": svc.scanner.available}

    @app.websocket("/ws/probe")
    async def probe(ws: WebSocket):
        """Proves a WebSocket survives the port forward. Off unless config says probe_enabled. Echoes only what it is sent; touches nothing else."""
        if not st.probe_enabled:
            await ws.close(code=4403)
            return
        await ws.accept()
        try:
            await ws.send_text(json.dumps({"t": "probe", "ok": True, "time": now()}))
            for _ in range(20):
                m = await asyncio.wait_for(ws.receive_text(), 30)
                await ws.send_text(json.dumps({"t": "echo", "n": len(m[:200]), "time": now()}))
        except Exception:
            pass
        finally:
            try:
                await ws.close()
            except Exception:
                pass

    def origin_ok(ws) -> bool:
        o = ws.headers.get("origin", "")
        return (not st.allowed_origins) or o in st.allowed_origins

    def cors(request: Request) -> Dict[str, str]:
        o = request.headers.get("origin", "")
        if o and (not st.allowed_origins or o in st.allowed_origins):
            return {"Access-Control-Allow-Origin": o, "Vary": "Origin", "Access-Control-Allow-Headers": "x-chat-token,x-file-name,x-conv,content-type",
                    "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Max-Age": "600"}
        return {}

    def jerr(request: Request, code: str, text: str, status: int = 400):
        return JSONResponse({"ok": False, "code": code, "text": text}, status_code=status, headers=cors(request))

    @app.options("/files")
    async def files_preflight(request: Request):
        return Response(status_code=204, headers=cors(request))

    @app.post("/files")
    async def upload(request: Request):
        """A file from a person's browser. Allowed only with a one-time token the person's open chat window asked for over its signed-in socket."""
        if not origin_ok(request):
            return jerr(request, "origin", "Not allowed.", 403)
        emp = hub.take_token(request.headers.get("x-chat-token", ""), "up")
        if not emp or not svc.eligible(emp):
            return jerr(request, "auth", "Please try again.", 401)
        if not hub.upload_ok(emp, st.files_per_minute):
            return jerr(request, "slow-down", "You are sending files too fast. Wait a moment.", 429)
        limit = svc.file_max
        if int(request.headers.get("content-length") or 0) > limit:
            return jerr(request, "file-big", f"Files can be at most {limit // 1048576} MB.", 413)
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > limit:
                return jerr(request, "file-big", f"Files can be at most {limit // 1048576} MB.", 413)
        try:
            meta = await asyncio.to_thread(svc.save_upload, emp, request.headers.get("x-conv", ""), unquote(request.headers.get("x-file-name", "")), bytes(buf))
        except ChatError as e:
            return jerr(request, e.code, e.text, 503 if e.code == "file-held" else 400)
        return JSONResponse({"ok": True, "file": meta}, headers=cors(request))

    @app.get("/files/{fid}")
    async def download(fid: str, t: str = ""):
        emp = hub.take_token(t, "get", fid)
        got = svc.file_for_download(emp, fid) if emp else None
        if not got:
            return JSONResponse({"ok": False}, status_code=404)
        row, path = got
        svc.audit(emp, "file.download", row["conv"], fid[:8])
        return FileResponse(path, media_type="application/octet-stream", filename=row["name"], headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @app.get("/exports/{rid}")
    async def export_download(rid: str, t: str = ""):
        emp = hub.take_token(t, "export", rid)
        blob = hub.export_blobs.pop(t, None)
        if not emp or not blob or blob[2] != emp:
            return JSONResponse({"ok": False}, status_code=404)
        svc.audit(emp, "export.download", rid, f"{len(blob[0])} bytes")
        return Response(blob[0], media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{blob[1]}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.websocket("/ws")
    async def chat_ws(ws: WebSocket):
        if not origin_ok(ws):
            await ws.close(code=4403)
            return
        await ws.accept()
        conn: Optional[Conn] = None
        writer: Optional[asyncio.Task] = None
        try:
            try:
                first = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
            except Exception:
                await ws.close(code=4400)
                return
            claims = verify_ticket(state["keys"], first.get("ticket", "") if first.get("t") == "auth" else "", max_age=st.ticket_max_age)
            if not claims or not svc.eligible(claims["sub"]):
                await ws.send_text(json.dumps({"t": "bye", "why": "auth"}))
                await ws.close(code=4401)
                return
            conn = Conn(ws, claims["sub"], str(claims.get("sid") or ""), str(claims.get("name") or ""))
            hub.add(conn)
            svc.audit(conn.emp, "connect", "", "")  # who and when only
            conn.put(hub.hello(conn))

            async def write() -> None:
                while True:
                    m = await conn.queue.get()
                    if m is None or '"__close__"' in m[:20]:
                        await ws.close(code=4000)
                        return
                    await ws.send_text(m)

            writer = asyncio.create_task(write())
            while True:
                raw = await ws.receive_text()
                if len(raw) > (AVATAR_FRAME if raw[:24].replace(" ", "").startswith('{"t":"avatar"') else MAX_FRAME):
                    conn.put({"t": "error", "code": "too-big", "text": "That is too large."})
                    continue
                try:
                    f = json.loads(raw)
                    assert isinstance(f, dict)
                except Exception:
                    continue
                if f.get("t") == "renew":
                    cl = verify_ticket(state["keys"], str(f.get("ticket") or ""), max_age=st.ticket_max_age)
                    if cl and cl["sub"] == conn.emp and svc.eligible(conn.emp):
                        conn.ticket_at, conn.sid = time.time(), str(cl.get("sid") or conn.sid)
                        conn.last_frame = time.time()
                        conn.put({"t": "renewed"})
                    else:
                        conn.put({"t": "bye", "why": "auth"})
                        conn.put({"t": "__close__"})
                    continue
                if not svc.eligible(conn.emp):
                    conn.put({"t": "bye", "why": "not-eligible"})
                    conn.put({"t": "__close__"})
                    continue
                try:
                    hub.handle(conn, f)
                except Exception as e:                   # one bad request never takes the connection or the service down
                    log.warning("handler error: %s", type(e).__name__)
                    conn.put({"t": "error", "code": "server", "text": "Something went wrong. Try again."})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if writer:
                writer.cancel()
            if conn:
                hub.remove(conn)

    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    st = load_settings()
    kw: Dict[str, Any] = {}
    cert, key = st.path(st.tls_cert), st.path(st.tls_key)
    if st.tls_cert and os.path.exists(cert) and os.path.exists(key):
        kw.update(ssl_certfile=cert, ssl_keyfile=key)
    uvicorn.run(create_app(st), host=st.host, port=st.port, log_level="warning", ws_ping_interval=None, ws_max_size=AVATAR_FRAME * 2, **kw)


if __name__ == "__main__":
    main()
