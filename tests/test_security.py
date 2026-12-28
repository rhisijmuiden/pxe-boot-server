"""Access control, sessions and the things unauthenticated clients can influence."""
import subprocess
from pathlib import Path
import asyncio
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import answers, auth, config, db, dnsmasq, isos, mailer, system, uploads
from app.main import app, as_int

PW = "correct-horse-1"


@pytest.fixture(autouse=True)
def clean():
    db.set_setting("onboarding", False)
    auth.LOGIN_LIMIT._hits.clear()
    auth.RESET_LIMIT._hits.clear()
    db.run("DELETE FROM users")
    auth.create_user("root", PW, role="admin", email="root@example.org")
    auth.create_user("oper", PW, role="operator")


def csrf(c, path="/login"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(path).text).group(1)


def login(user, pw=PW):
    c = TestClient(app)
    r = c.post("/login", data={"csrf": csrf(c), "username": user, "password": pw}, follow_redirects=False)
    c.ok = r.headers["location"] == "/"
    return c


# Everything a booting client or a signed-out visitor may reach.
PUBLIC = ("/ipxe/", "/answers/{aid}/{mac}/{name}", "/api/callback/", "/setup", "/login", "/logout", "/forgot", "/reset/",
          "/lang", "/healthz")


def _routes():
    for r in app.routes:
        for m in getattr(r, "methods", None) or ():
            if m != "HEAD":
                yield m, r.path


def _fill(path):
    return re.sub(r"\{(\w+)\}", lambda m: "x" if m.group(1) in ("node", "entry_id") else "1", path)


def test_every_other_route_needs_a_login():
    c = TestClient(app)
    checked = 0
    for method, path in _routes():
        if path.startswith(PUBLIC):
            continue
        r = c.request(method, _fill(path), params={"path": "x", "offset": 0, "node": "x"}, follow_redirects=False)
        assert r.status_code == 401 if path.startswith("/api/") else r.headers.get("location", "").startswith("/login"), \
            (method, path, r.status_code)
        checked += 1
    assert checked > 50


def test_operator_is_kept_out_of_admin_pages():
    c = login("oper")
    tok = csrf(c, "/library")
    for path in ("/network", "/users", "/mail"):
        assert c.get(path).status_code == 403
    for path in ("/network", "/users/save", "/mail", "/settings", "/settings/smb-password", "/proxmox/settings",
                 "/network/vlan", "/network/vlan/delete"):
        assert c.post(path, data={"csrf": tok}, follow_redirects=False).status_code == 403, path
    for path in ("/api/update/run", "/api/update/check", "/api/mail/test"):
        assert c.post(path, json={}, headers={"x-csrf-token": tok}).status_code == 403, path


def test_writes_need_the_csrf_token():
    c = login("root")
    assert c.post("/settings", data={"server_name": "x"}).status_code == 403
    assert c.post("/settings", data={"csrf": "é", "server_name": "x"}).status_code == 403
    assert c.post("/api/folders", json={"path": "x"}).status_code == 403


def test_bad_json_is_a_client_error():
    c = login("root")
    h = {"x-csrf-token": csrf(c, "/library")}
    assert c.post("/api/folders", content="{", headers=h).status_code == 400
    assert c.post("/api/folders", json=[1], headers=h).status_code == 400
    assert c.get("/bootlog?page=abc").status_code == 200


def test_new_password_ends_other_sessions():
    a, b = login("root"), login("root")
    tok = csrf(a, "/settings")
    a.post("/account", data={"csrf": tok, "current_password": PW, "new_password": "another-one-2",
                             "new_password2": "another-one-2", "email": "root@example.org"})
    assert a.get("/library", follow_redirects=False).status_code == 200
    assert b.get("/library", follow_redirects=False).status_code == 303


def test_cookie_of_a_deleted_user_does_not_open_a_new_account():
    c = login("oper")
    uid = db.q1("SELECT id FROM users WHERE username='oper'")["id"]
    db.run("DELETE FROM users WHERE id=?", uid)
    assert auth.create_user("boss", "some-other-pw", role="admin") == uid
    assert c.get("/library", follow_redirects=False).status_code == 303


def test_login_is_rate_limited():
    c = TestClient(app)
    tok = csrf(c)
    for _ in range(auth.LOGIN_LIMIT.limit):
        c.post("/login", data={"csrf": tok, "username": "root", "password": "wrong"})
    c.post("/login", data={"csrf": tok, "username": "root", "password": PW})
    assert c.get("/library", follow_redirects=False).status_code == 303


def test_rate_limit_window_passes(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    lim = auth.RateLimit(2, 60)
    assert lim.allow("a") and lim.allow("a") and not lim.allow("a") and lim.allow("b")
    now[0] += 61
    assert lim.allow("a")
    assert list(lim._hits) == ["a"]  # old entries do not pile up


def test_reset_link_ignores_a_forged_host(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send_in_background", lambda *a: sent.append(a))
    monkeypatch.setattr(system, "interfaces", lambda: [{"name": "eth0", "addrs": ["10.0.0.5/24", "10.0.9.5/24"]}])
    c = TestClient(app)
    tok = csrf(c)
    for host, want in (("evil.example", "10.0.0.5"), ("6.6.6.6", "10.0.0.5"), ("10.0.9.5", "10.0.9.5")):
        c.post("/forgot", data={"csrf": tok, "email": "root"}, headers={"host": host}, follow_redirects=False)
        assert f"http://{want}/reset/" in sent[-1][2], host
        assert host == want or host not in sent[-1][2] + sent[-1][3]


def test_client_names_are_escaped_in_mail(monkeypatch):
    sent = []
    db.set_setting("smtp", {"host": "mx", "from_addr": "a@b.c", "notify_to": "x@y.z"})
    monkeypatch.setattr(mailer, "send_in_background", lambda *a: sent.append(a))
    try:
        mailer.notify("install", "done: <img src=//evil>", "PC <a href=//evil>x</a>\nIP: 1")
    finally:
        db.set_setting("smtp", {})
    html = sent[0][3]
    assert "<img" not in html and "<a href" not in html and "&lt;img" in html and "<br>IP: 1" in html


def test_security_headers_and_script_nonce():
    c = login("root")
    r = c.get("/library")
    nonce = re.search(r"'nonce-([^']+)'", r.headers["content-security-policy"]).group(1)
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    scripts = re.findall(r"<script[^>]*>", r.text)
    assert scripts and all(f'nonce="{nonce}"' in s for s in scripts)
    assert nonce not in c.get("/library").text


def test_dhcp_fields_cannot_add_config_lines():
    ok = {"dhcp_mode": "full", "dhcp_range_start": "10.0.0.10", "dhcp_range_end": "10.0.0.20",
          "dhcp_gateway": "", "dhcp_dns": "1.1.1.1, 9.9.9.9", "dhcp_lease": "12h"}
    assert dnsmasq.validate_full_range(ok) is None
    for key, bad in (("dhcp_gateway", "10.0.0.1\ntftp-root=/"), ("dhcp_dns", "1.1.1.1\ntftp-root=/"),
                     ("dhcp_lease", "12h\ntftp-root=/"), ("dhcp_lease", "12h\n"), ("dhcp_range_end", "10.0.0.5")):
        assert dnsmasq.validate_full_range(ok | {key: bad}) == "err_range", (key, bad)


def test_slow_request_does_not_hold_up_booting_clients(monkeypatch):
    """Handlers that block must run in worker threads, not on the event loop."""
    import httpx
    monkeypatch.setattr(auth, "authenticate", lambda *a: time.sleep(1.5))

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://10.0.0.5") as c:
            tok = re.search(r'name="csrf" value="([^"]+)"', (await c.get("/login")).text).group(1)
            slow = asyncio.create_task(c.post("/login", data={"csrf": tok, "username": "a", "password": "b"}))
            await asyncio.sleep(0.2)
            t = time.perf_counter()
            assert (await c.get("/ipxe/menu.ipxe")).status_code == 200
            took = time.perf_counter() - t
            await slow
            return took
    assert asyncio.run(go()) < 1


def test_as_int():
    assert [as_int(v) for v in ("5", "", None, "x", [1], "9" * 40)] == [5, 0, 0, 0, 0, 0]
    assert as_int("", 587) == 587


# ---------------------------------------------------------------- leftovers

def test_deleting_an_iso_removes_built_proxmox_isos(iso_row, monkeypatch):
    monkeypatch.setattr(answers, "_build_in_background", lambda aids: None)
    row = iso_row({"proxmox/x": "", "boot/linux26": "k", "boot/initrd.img": "i"})
    aid = answers.save(None, "p", row["id"], dict(answers.DEFAULT_DATA))
    config.DERIVED_DIR.mkdir(parents=True, exist_ok=True)
    built = config.DERIVED_DIR / f"answer-{aid}.iso"
    neighbour = config.DERIVED_DIR / f"answer-{aid}9.iso"
    built.write_text("x")
    neighbour.write_text("x")
    isos.delete(row["id"])
    assert not built.exists() and neighbour.exists()
    answers.resume_builds()  # no such profile
    assert not neighbour.exists()


def test_interrupted_proxmox_build_is_resumed(iso_row, monkeypatch):
    started = []
    monkeypatch.setattr(answers, "_build_in_background", started.append)
    row = iso_row({"proxmox/y": "", "boot/linux26": "k", "boot/initrd.img": "i"})
    aid = answers.save(None, "p", row["id"], dict(answers.DEFAULT_DATA))
    started.clear()
    answers.resume_builds()
    assert aid in started[0]
    isos.delete(row["id"])


# ---------------------------------------------------------------- uploads

async def _chunks(*parts, drop=False):
    for p in parts:
        yield p
    if drop:
        raise ConnectionError("client went away")


def test_upload_resumes_after_a_dropped_connection(monkeypatch):
    monkeypatch.setattr(uploads, "WRITE_SIZE", 8)
    data = bytes(range(50))
    up = uploads.create("resume-me.iso", len(data), "", None)
    with pytest.raises(ConnectionError):
        asyncio.run(uploads.write_chunk(up["id"], 0, _chunks(data[:5], data[5:20], data[20:23], drop=True)))
    assert uploads.create("resume-me.iso", len(data), "", None)["received"] == 23
    assert asyncio.run(uploads.write_chunk(up["id"], 23, _chunks(data[23:]))) == 50
    assert uploads.part_path(up["id"]).read_bytes() == data
    uploads.cancel(up["id"])


def test_upload_larger_than_announced_is_refused(monkeypatch):
    monkeypatch.setattr(uploads, "WRITE_SIZE", 4)
    up = uploads.create("too-big.iso", 10, "", None)
    asyncio.run(uploads.write_chunk(up["id"], 0, _chunks(b"abc")))
    with pytest.raises(OverflowError):
        asyncio.run(uploads.write_chunk(up["id"], 3, _chunks(b"defgh", b"ijklm")))
    assert uploads.part_path(up["id"]).read_bytes() == b"abc"
    uploads.cancel(up["id"])


def test_stalled_upload_cannot_write_after_a_newer_request_took_over(monkeypatch):
    data = bytes(range(60))
    up = uploads.create("stalled.iso", len(data), "", None)

    async def scenario():
        stalled = asyncio.Event()

        async def dead_connection():
            yield data[:20]
            await stalled.wait()
            raise ConnectionError("timeout")

        old = asyncio.create_task(uploads.write_chunk(up["id"], 0, dead_connection()))
        await asyncio.sleep(0.05)  # the old request now holds 20 bytes in memory
        resume_at = uploads.part_path(up["id"]).stat().st_size
        assert await uploads.write_chunk(up["id"], resume_at, _chunks(data[resume_at:40])) == 40
        stalled.set()
        with pytest.raises((ConnectionError, ValueError)):
            await old
        # A request that is still busy when the upload completes cannot touch the finished file.
        stalled.clear()
        late = asyncio.create_task(uploads.write_chunk(up["id"], 40, _chunks(data[40:])))
        assert await late == 60
        hanging = asyncio.create_task(uploads.write_chunk(up["id"], 60, dead_connection()))
        with pytest.raises(OverflowError):
            await hanging

    asyncio.run(scenario())
    assert uploads.part_path(up["id"]).read_bytes() == data
    uploads.cancel(up["id"])
    assert not uploads._writers


def test_installer_posts_are_limited():
    c = TestClient(app)
    assert c.post("/answers/99999/-/x", content=b"[" * (1024 * 1024 + 1)).status_code == 413
    assert c.post("/answers/99999/-/x", content=b"[" * 100000).status_code == 404


def test_username_wins_over_somebody_elses_email():
    auth.create_user("later", PW, role="admin")
    db.run("UPDATE users SET email='later' WHERE username='oper'")
    assert auth.authenticate("later", PW)["username"] == "later"
    assert auth.authenticate("ROOT@example.org", PW)["username"] == "root"
    assert auth.find_user("") is None


def test_login_does_equal_work_for_unknown_names(monkeypatch):
    calls = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda *a: calls.append(1) or real(*a))
    for name in ("root", "nobody-here"):
        calls.clear()
        assert auth.authenticate(name, "wrong") is None
        assert len(calls) == 1


def test_rate_limit_counts_an_ipv6_network_once():
    limit = auth.RateLimit(1, 60)
    assert limit.allow("2001:db8::1") and not limit.allow("2001:db8::2:3")
    assert limit.allow("2001:db8:0:1::1") and limit.allow("10.0.0.1") and limit.allow("10.0.0.2")


def test_file_in_a_text_field_is_ignored():
    c = TestClient(app)
    r = c.post("/login", data={"csrf": csrf(c)}, files={"username": ("x", b"x")}, follow_redirects=False)
    assert r.status_code == 303


def run_apply_dnsmasq(tmp_path, staged):
    """Run the real root helper against a private data dir, with dnsmasq and systemctl stubbed."""
    source = (Path(__file__).parents[1] / "bin" / "pxe-helper").read_text()
    stubs, data, out = tmp_path / "bin", tmp_path / "data", tmp_path / "out.conf"
    for folder in (stubs, data):
        folder.mkdir(exist_ok=True)
    for name in ("dnsmasq", "systemctl"):
        (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        (stubs / name).chmod(0o755)
    for old, new in ((r"^export LC_ALL=C PATH=", f"export LC_ALL=C PATH={stubs}:"),
                     (r"^DATA_DIR=.*", f"DATA_DIR={data}"), (r"^DNSMASQ_CONF=.*", f"DNSMASQ_CONF={out}"),
                     (r"^ETC_DIR=.*", f"ETC_DIR={tmp_path}/etc")):
        source, count = re.subn(old, new, source, flags=re.M)
        assert count == 1, old
    helper = tmp_path / "helper"
    helper.write_text(source)
    target = data / "dnsmasq.conf"
    target.unlink(missing_ok=True)
    if isinstance(staged, Path):
        target.symlink_to(staged)
    else:
        target.write_text(staged)
    out.unlink(missing_ok=True)
    done = subprocess.run(["bash", str(helper), "apply-dnsmasq"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    return done.returncode == 0 and out.exists()


GOOD_DNSMASQ = "# comment\nport=0\nbind-dynamic\n\nenable-tftp\ntftp-root=/srv/pxe/tftp\ndhcp-range=10.0.0.1,proxy\n"


def test_root_helper_accepts_only_generated_dnsmasq_options(tmp_path):
    assert run_apply_dnsmasq(tmp_path, GOOD_DNSMASQ)
    for line in ("tftp-root=/", "tftp-root=/srv/pxe/tftp/..", "dhcp-script=/tmp/x", "conf-file=/etc/shadow",
                 "dhcp-option-force=1", " tftp-root=/", "user=root", "log-facility=/etc/cron.d/x"):
        assert not run_apply_dnsmasq(tmp_path, GOOD_DNSMASQ + line + "\n"), line
    assert not run_apply_dnsmasq(tmp_path, Path("/etc/passwd"))


def test_nginx_does_not_redirect_the_start_of_an_upload():
    """For "location /x/ { proxy_pass }" nginx redirects /x to /x/, which turns a POST into a GET."""
    conf = (Path(__file__).parents[1] / "deploy" / "nginx-pxe-boot-server.conf").read_text()
    blocks = re.findall(r"location ([^{]+?) \{([^}]*)\}", conf)
    assert len(blocks) >= 4
    assert not [where for where, body in blocks if "proxy_pass" in body and re.fullmatch(r"/.+/", where)]
