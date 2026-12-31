"""Phase 3 over the real WebSocket protocol: groups, edit, delete, pins, mentions, announcements. Fictional people."""
from starlette.testclient import TestClient
from test_ws import open_ws, recv, send


def text_msg(ws, text):
    for _ in range(10):
        m = recv(ws, "msg")
        if m["text"] == text:
            return m
    raise AssertionError("message not seen: " + text)


def test_group_life_over_the_wire(app, signer):
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        b = open_ws(c, signer, "E2"); recv(b, "hello")
        d = open_ws(c, signer, "E3"); recv(d, "hello")
        send(a, t="group_create", name="Launch", members=["E2"], ref="g1")
        cv = recv(a, "opened")["conv"]; gid = cv["id"]
        assert cv["kind"] == "group" and cv["peer"]["name"] == "Launch" and cv["role"] == "admin" and len(cv["members"]) == 2
        assert recv(b, "conv")["conv"]["id"] == gid
        sysm = recv(b, "msg"); assert sysm["sys"] and "created the group" in sysm["text"]
        send(a, t="send", conv=gid, cid="m1", text="@Bhavin please look", mentions=["E2", "E3"])
        recv(a, "ack")
        m = recv(b, "msg"); assert m["mentioned"] is True and m["mentions"] == ["E2"] and m["card"]["name"] == "Asha Rao"
        send(a, t="group_add", conv=gid, emps=["E3"])
        assert recv(d, "conv")["conv"]["id"] == gid
        assert recv(b, "conv")["conv"]["peer"]["count"] == 3
        send(b, t="group_add", conv=gid, emps=["E1"])                     # not an admin
        assert recv(b, "error")["code"] == "denied"
        send(a, t="send", conv=gid, cid="m2", text="welcome Chitra"); recv(a, "ack")
        seq = text_msg(d, "welcome Chitra")["seq"]
        send(d, t="history", conv=gid); h = recv(d, "history")
        assert [x["text"] for x in h["msgs"] if not x.get("sys")] == ["welcome Chitra"] and "E1" in h["people"]      # sees only what was said since joining
        send(a, t="edit", conv=gid, seq=seq, text="welcome Chitra!")
        e = recv(d, "edited"); assert e["text"] == "welcome Chitra!" and e["edited"] > 0
        send(b, t="edit", conv=gid, seq=seq, text="hijack")
        assert recv(b, "error")["code"] == "denied"
        send(a, t="pin", conv=gid, seq=seq, on=True)
        assert recv(b, "pins")["pins"][0]["text"] == "welcome Chitra!"
        send(a, t="delete", conv=gid, seq=seq)
        dl = recv(d, "deleted"); assert dl["seq"] == seq
        send(a, t="history", conv=gid)
        gone = [x for x in recv(a, "history")["msgs"] if x["seq"] == seq][0]
        assert gone["deleted"] and gone["text"] == ""
        send(a, t="group_remove", conv=gid, emp="E3")
        assert recv(d, "convgone")["conv"] == gid
        send(d, t="send", conv=gid, cid="x", text="can I still talk?")
        assert recv(d, "error")["code"] == "no-conv"
        send(b, t="group_leave", conv=gid)
        assert recv(b, "convgone")["conv"] == gid
        for w in (a, b, d): w.__exit__(None, None, None)


def test_announcements_and_department_group_over_the_wire(app, signer, settings):
    # E1 Sales, E2 HR, E3 Ops in the test directory: only E2 (HR) may post
    with TestClient(app) as c:
        a = open_ws(c, signer, "E1"); h = recv(a, "hello")
        b = open_ws(c, signer, "E2"); recv(b, "hello")
        ann = [x for x in h["convs"] if x["id"] == "announce"][0]
        assert ann["can_post"] is False and ann["peer"]["name"] == "Announcements"
        send(a, t="send", conv="announce", cid="a1", text="hi all")
        assert recv(a, "error")["code"] == "read-only"
        send(b, t="send", conv="announce", cid="b1", text="Holiday on Friday"); recv(b, "ack")
        m = recv(a, "msg"); assert m["text"] == "Holiday on Friday" and m["present"] is True
        for w in (a, b): w.__exit__(None, None, None)
