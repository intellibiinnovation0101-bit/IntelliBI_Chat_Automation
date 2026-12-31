import json, time
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


def open_ws(client, signer, emp, **kw):
    ws = client.websocket_connect("/ws")
    ws = ws.__enter__()
    ws.send_text(json.dumps({"t": "auth", "ticket": signer.ticket(emp, **kw)}))
    return ws


def recv(ws, want, n=10):
    """Next frame of type `want` (other frames are skipped, e.g. presence)."""
    for _ in range(n):
        f = json.loads(ws.receive_text())
        if f["t"] == want:
            return f
    raise AssertionError("no " + want)


def send(ws, **f): ws.send_text(json.dumps(f))


def test_bad_tickets_are_refused(app, signer):
    with TestClient(app) as c:
        for tk in ["", "garbage", signer.ticket("E1", aud="hr"), signer.ticket("E1", typ="identity"), signer.ticket("E1", iat=int(time.time()) - 500, ttl=900),
                   signer.ticket("E1", ttl=-5), signer.ticket("NOBODY")]:
            with c.websocket_connect("/ws") as ws:
                ws.send_text(json.dumps({"t": "auth", "ticket": tk}))
                assert json.loads(ws.receive_text())["t"] == "bye"
        with c.websocket_connect("/ws") as ws:                       # no auth frame, just chatter
            ws.send_text(json.dumps({"t": "send", "to": "E2", "cid": "x", "text": "hi"}))
            assert json.loads(ws.receive_text())["t"] == "bye"
        other = type(signer)()                                       # a ticket signed by someone else's key
        with c.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"t": "auth", "ticket": other.ticket("E1")}))
            assert json.loads(ws.receive_text())["t"] == "bye"


def test_two_people_chat_with_ticks_typing_presence(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1")
        h = recv(a, "hello")
        assert h["me"]["name"] == "Asha Rao" and [x for x in h["convs"] if x["kind"] == "dm"] == [] and h["unread"] == 0
        b = open_ws(c, signer, "E2")
        recv(b, "hello")
        send(a, t="open", **{"with": "E2"}, ref="r1")
        o = recv(a, "opened")
        conv = o["conv"]["id"]
        assert o["conv"]["peer"]["on"] is True
        send(a, t="send", conv=conv, cid="m1", text="Hello Bhavin")
        ack = recv(a, "ack")
        assert ack["cid"] == "m1" and ack["seq"] == 1
        assert recv(a, "receipt")["kind"] == "delivered"
        m = recv(b, "msg")
        assert m["text"] == "Hello Bhavin" and m["from"] == "E1" and m["present"] is True
        send(b, t="typing", conv=conv)
        assert recv(a, "typing")["emp"] == "E2"
        send(b, t="read", conv=conv, seq=1)
        r = recv(a, "receipt")
        assert (r["kind"], r["emp"], r["seq"]) == ("read", "E2", 1)
        s = recv(b, "readsync")
        assert s["unread"] == 0 and s["total"] == 0
        # a duplicate send (client retry) is acknowledged, not stored twice
        send(a, t="send", conv=conv, cid="m1", text="Hello Bhavin")
        assert recv(a, "ack")["dup"] is True
        send(a, t="history", conv=conv)
        assert [x["text"] for x in recv(a, "history")["msgs"]] == ["Hello Bhavin"]
        # presence goes both ways
        b.__exit__(None, None, None)
        p = recv(a, "presence")
        assert p["emp"] == "E2" and p["on"] is False
        a.__exit__(None, None, None)


def test_offline_message_waits_and_counts_unread_then_delivered_on_connect(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        send(a, t="send", to="E2", cid="m1", text="are you there?")
        conv = recv(a, "ack")["conv"]
        send(a, t="send", conv=conv, cid="m2", text="second")
        recv(a, "ack")
        b = open_ws(c, signer, "E2")
        h = recv(b, "hello")
        assert h["unread"] == 2 and h["convs"][0]["unread"] == 2 and h["convs"][0]["last"]["text"] == "second"
        d = recv(a, "receipt")
        assert d["kind"] == "delivered" and d["seq"] == 2
        send(b, t="since", conv=conv, after=1)
        assert [x["text"] for x in recv(b, "since")["msgs"]] == ["second"]
        a.__exit__(None, None, None); b.__exit__(None, None, None)


def test_only_one_browser_is_the_presenter(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        b1 = open_ws(c, signer, "E2"); recv(b1, "hello")
        b2 = open_ws(c, signer, "E2", sid="S-2"); recv(b2, "hello")
        send(b1, t="focus", on=True)
        time.sleep(0.05)
        send(b1, t="ping"); recv(b1, "pong")
        send(a, t="send", to="E2", cid="m1", text="hi")
        m1, m2 = recv(b1, "msg"), recv(b2, "msg")
        assert (m1["present"], m2["present"]) == (True, False)
        send(b2, t="focus", on=True); send(b2, t="ping"); recv(b2, "pong")
        send(b1, t="focus", on=False); send(b1, t="ping"); recv(b1, "pong")
        send(a, t="send", to="E2", cid="m2", text="again")
        assert (recv(b1, "msg")["present"], recv(b2, "msg")["present"]) == (False, True)
        # read in one browser clears the badge in the other
        send(b1, t="read", conv=m1["conv"], seq=2)
        assert recv(b2, "readsync")["total"] == 0
        for w in (a, b1, b2): w.__exit__(None, None, None)


def test_rate_limit_and_validation(settings, signer):
    from chat.auth import load_public_keys
    from chat.server import create_app
    settings.send_per_minute = 3
    with TestClient(create_app(settings, public_keys=load_public_keys(signer.pem))) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        for i in range(3): send(a, t="send", to="E2", cid=f"m{i}", text="x"); recv(a, "ack")
        send(a, t="send", to="E2", cid="m9", text="x")
        assert recv(a, "error")["code"] == "slow-down"
        send(a, t="send", to="E2", cid="e", text="")
        a.__exit__(None, None, None)


def test_revocation_and_directory_removal_close_connections(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        n = app.state.hub.kick("E1", "S-1")
        assert n == 1
        assert recv(a, "bye")["why"] == "revoked"
        with pytest.raises(WebSocketDisconnect): a.receive_text()
        b = open_ws(c, signer, "E2"); recv(b, "hello")
        app.state.svc.revoke("E2")
        send(b, t="ping")
        assert recv(b, "bye")["why"] == "not-eligible"
        with c.websocket_connect("/ws") as d:                     # cannot come back either
            d.send_text(json.dumps({"t": "auth", "ticket": signer.ticket("E2")}))
            assert json.loads(d.receive_text())["t"] == "bye"
        for w in (a, b): w.__exit__(None, None, None)


def test_renew_keeps_the_connection_and_wrong_person_is_refused(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        send(a, t="renew", ticket=signer.ticket("E1")); assert recv(a, "renewed")
        send(a, t="renew", ticket=signer.ticket("E2"))
        assert recv(a, "bye")["why"] == "auth"
        a.__exit__(None, None, None)


def test_probe_and_health(app, settings):
    with TestClient(app) as c:
        assert c.get("/health").json()["people"] == 3
        hz = c.get("/healthz").json()
        assert hz["app"] == "IntelliBI Chat" and hz["probe"] is True and "certificate_days_left" in hz and "secret" not in json.dumps(hz).lower()
        with c.websocket_connect("/ws/probe") as ws:
            assert json.loads(ws.receive_text())["ok"] is True
            ws.send_text("hello"); assert json.loads(ws.receive_text())["t"] == "echo"
    from chat.server import create_app
    settings.probe_enabled = False
    with TestClient(create_app(settings)) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/probe") as ws: ws.receive_text()


def test_origin_check(settings, signer):
    from chat.auth import load_public_keys
    from chat.server import create_app
    settings.allowed_origins = ["https://hr.intellibi.internal"]
    with TestClient(create_app(settings, public_keys=load_public_keys(signer.pem))) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws: ws.receive_text()
        with c.websocket_connect("/ws", headers={"origin": "https://hr.intellibi.internal"}) as ws:
            ws.send_text(json.dumps({"t": "auth", "ticket": signer.ticket("E1")}))
            assert json.loads(ws.receive_text())["t"] == "hello"


def test_dismissal_is_shared_between_portals_and_a_new_message_brings_the_pop_up_back(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        b1 = open_ws(c, signer, "E2"); recv(b1, "hello")
        send(a, t="open", **{"with": "E2"}); conv = recv(a, "opened")["conv"]["id"]
        send(a, t="send", conv=conv, cid="m1", text="one"); recv(b1, "msg")
        b2 = open_ws(c, signer, "E2"); h = recv(b2, "hello")
        assert h["dismissed"] == {} and h["settle"] == 25
        send(b1, t="dismiss", conv=conv)
        assert recv(b1, "dismissed")["seq"] == 1 and recv(b2, "dismissed")["conv"] == conv     # both windows drop it
        b3 = open_ws(c, signer, "E2"); assert recv(b3, "hello")["dismissed"] == {conv: 1}      # a window opened later knows
        send(a, t="send", conv=conv, cid="m2", text="two")
        assert recv(b3, "msg")["seq"] == 2                                                      # seq 2 > dismissed 1: window shows it again
        send(b1, t="dismiss", conv="not-mine")
        assert recv(b1, "error")["code"] == "no-conv"
        for w in (a, b1, b2, b3): w.__exit__(None, None, None)


def test_profile_picture_rules_and_delivery(app, signer):
    import base64
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 200
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        b = open_ws(c, signer, "E2"); recv(b, "hello")
        send(a, t="open", **{"with": "E2"}); conv = recv(a, "opened")["conv"]["id"]
        send(a, t="avatar", data="data:image/png;base64," + base64.b64encode(b"<svg onload=alert(1)>").decode(), ref="x")
        assert recv(a, "error")["code"] == "bad-picture"                                       # judged by content, not by the label
        send(a, t="avatar", data="data:image/svg+xml;base64,AAAA")
        assert recv(a, "error")["code"] == "bad-picture"
        send(a, t="avatar", data="data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 70000).decode())
        assert recv(a, "error")["code"] in ("big-picture", "bad-picture")
        send(a, t="avatar", data=url, ref="ok")
        r = recv(a, "avatar"); assert r["pic"] > 0 and r["ref"] == "ok"
        assert recv(b, "avatar")["emp"] == "E1"                                                # the other person is told it changed
        send(b, t="pics", ids=["E1", "E3"], ref="p")
        got = recv(b, "pics")["items"]
        assert got["E1"]["url"] == url and "E3" not in got
        send(a, t="avatar", clear=True); recv(a, "avatar")
        send(b, t="pics", ids=["E1"]); assert recv(b, "pics")["items"] == {}
        for w in (a, b): w.__exit__(None, None, None)


def test_badge_only_setting_is_kept_per_person(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); assert recv(a, "hello")["prefs"]["badge_only"] is False
        send(a, t="prefs", prefs={"badge_only": True, "preview": "sender"})
        p = recv(a, "prefs")["prefs"]; assert p["badge_only"] is True and p["preview"] == "sender"
        b = open_ws(c, signer, "E2"); assert recv(b, "hello")["prefs"]["badge_only"] is False
        for w in (a, b): w.__exit__(None, None, None)


def test_picture_frames_are_rate_limited(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        for _ in range(60):
            send(a, t="pics", ids=["E2"]); recv(a, "pics")
        send(a, t="pics", ids=["E2"])
        assert recv(a, "error")["code"] == "slow-down"
        a.__exit__(None, None, None)
