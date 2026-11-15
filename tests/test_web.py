"""kb web: pages, security (token, Host, CSRF), files, adding, the server, and the add-on's bridge."""

import base64
import hashlib
import http.client
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest
from click.testing import CliRunner

from kb import authoring, connector
from kb.cli import main
from kb.config import StoreContext
from kb.connector import Client, Route
from kb.web import create_app
from kb.web.bridge import CHUNK

from test_browser import named, web  # noqa: F401  (fixtures)


@pytest.fixture
def ctx(root):
    return StoreContext("test", "the test", root, "-C")


@pytest.fixture
def items(kb, tmp_path):
    note = authoring.add_note(kb, "The TPC noise rose after the HV trip; see the elog.", {"subject": ["detector/tpc"]})
    page_dir = tmp_path / "site"
    page_dir.mkdir()
    (page_dir / "index.html").write_text('<html><body><img src="logo.png"><script>alert(1)</script>Hi</body></html>')
    (page_dir / "logo.png").write_bytes(b"\x89PNG fake")
    (tmp_path / "secret.txt").write_text("not for the web")
    page = authoring.add(kb, "document", [str(page_dir / "index.html")],
                         {"title": "A page", "summary": "A web page with a logo.", "creators": ["A"],
                          "doctype": "other", "date": "2026-01-01", "subject": ["detector/pds"]},
                         mode="local", guess=False)
    topic = authoring.new(kb, "topic", {"title": "TPC noise", "summary": "What is known of TPC noise.",
                                        "subject": ["detector/tpc"], "derived_from": [note.id]},
                       f"Noise rose [{note.id}].")
    return {"note": note, "page": page, "topic": topic}


@pytest.fixture
def client(ctx):
    return create_app(ctx).test_client()


def test_pages(client, items):
    note, page, topic = items["note"], items["page"], items["topic"]
    home = client.get("/").get_data(as_text=True)
    assert 'name="kb-web"' in home and note.id in home and "detector" in home
    assert "TPC noise" in client.get("/search?q=noise").get_data(as_text=True)
    assert "by meaning" in client.get("/search?q=noise&mode=semantic").get_data(as_text=True)   # the choice
    assert "no embedding" in client.get("/search?q=noise&mode=semantic").get_data(as_text=True)  # and why not
    b = client.get("/browse?subject=detector").get_data(as_text=True)
    assert "detector/tpc" in b and "detector/pds" in b and note.id in b and page.id in b
    assert topic.id not in client.get("/browse?kind=document").get_data(as_text=True)
    t = client.get(f"/item/{topic.id}").get_data(as_text=True)
    assert f'href="/item/{note.id}"' in t                          # IDs in its text are links
    assert client.get(f"/item/{note.id}/json").get_json()["id"] == note.id
    assert client.get(f"/item/{note.id}/similar").status_code == 200
    assert client.get("/item/obs-0000000000").status_code == 404
    for p in ("/artifacts", "/add", "/jobs"):
        assert client.get(p).status_code == 200, p


def test_files_are_served_sandboxed_and_only_beside_a_page(client, items):
    page = items["page"]
    r = client.get(f"/item/{page.id}/files/original/index.html")
    assert r.status_code == 200 and b"Hi" in r.data
    assert r.headers["Content-Security-Policy"].startswith("sandbox")     # its script never runs as kb web
    assert client.get(f"/item/{page.id}/files/original/logo.png").data == b"\x89PNG fake"
    assert client.get(f"/item/{page.id}/files/original/../secret.txt").status_code == 404
    assert client.get(f"/item/{page.id}/files/original/%2e%2e/secret.txt").status_code == 404
    note = items["note"]
    r = client.get(f"/item/{note.id}/files/note/?download=1")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]


def test_token_host_and_csrf(ctx, items):
    c = create_app(ctx, token="s3cret", allowed_hosts={"localhost", "127.0.0.1"}).test_client()
    assert c.get("/", headers={"Host": "localhost"}).status_code == 403
    assert c.get("/?token=nope", headers={"Host": "localhost"}).status_code == 403
    r = c.get("/browse?token=s3cret&kind=topic", headers={"Host": "localhost"})
    assert r.status_code == 302 and r.headers["Location"] == "/browse?kind=topic"     # the token leaves the URL
    assert "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Strict" in r.headers["Set-Cookie"]
    assert c.get("/", headers={"Host": "localhost"}).status_code == 200                 # the cookie now
    assert c.get("/", headers={"Host": "attacker.example"}).status_code == 400          # DNS rebinding
    assert c.post("/add", data={"url": "https://x.org/"}, headers={"Host": "localhost"}).status_code == 400
    other = create_app(ctx, token="s3cret").test_client()
    assert other.get("/", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_add_from_the_web(ctx, client, web):  # noqa: F811
    html = client.get("/add").get_data(as_text=True)
    csrf = html.split('name="csrf" value="')[1].split('"')[0]
    r = client.post("/add", data={"csrf": csrf, "url": f"{web}/note.html", "mode": "plain"})
    assert r.status_code == 302 and r.headers["Location"] == "/jobs"
    end = time.time() + 60
    while time.time() < end:
        jobs = connector.all_jobs(ctx.location)
        if jobs and jobs[-1].state()["state"] != "running":
            break
        time.sleep(0.2)
    assert jobs[-1].state()["state"] == "done", jobs[-1].state()
    assert "A note" in client.get("/jobs").get_data(as_text=True)
    r = client.post("/add", data={"csrf": csrf, "url": f"{web}/note.html"})
    assert r.status_code == 400 and "already" in r.get_data(as_text=True)


def test_the_addon_reads_kb_web_without_a_port(named, kb, tmp_path):  # noqa: F811
    big = tmp_path / "big.bin"
    big.write_bytes(bytes(range(256)) * (CHUNK * 3 // 256 + 7))
    rec = authoring.add(kb, "dataset", [str(big)], {"title": "Big", "summary": "Bytes.", "x": {}}, mode="local",
                        guess=False)
    c = Client(Route("local"), {})
    try:
        r = c.call("web", context=named, path="/")
        assert r["status"] == 200 and b'name="kb-web"' in base64.b64decode(r["body"])
        got, offset = b"", 0
        while True:
            r = c.call("web", context=named, path=f"/item/{rec.id}/files/original/big.bin", offset=offset)
            part = base64.b64decode(r["body"])
            assert len(part) <= CHUNK
            got += part
            offset += len(part)
            if not r["more"]:
                break
        assert r["size"] == big.stat().st_size and hashlib.sha256(got).digest() == hashlib.sha256(big.read_bytes()).digest()
        # posting needs no token, and its CSRF field comes with the form like any other
        r = c.call("web", context=named, path="/add", method="POST", form={"url": "file:///etc/passwd"})
        assert r["status"] == 400
    finally:
        c.close()


def _serving(ctx, **kw) -> str:
    from kb.web.serve import serve
    got = threading.Event()
    where = {}

    def ready(url):
        where["url"] = url
        got.set()
    threading.Thread(target=serve, args=(ctx,), kwargs=kw | {"ready": ready}, daemon=True).start()
    assert got.wait(10)
    return where["url"]


def test_tcp_server_wants_its_token(ctx, items):
    url = _serving(ctx, host="127.0.0.1", port=0)
    base, token = url.split("?token=")
    base = base.replace("localhost", "127.0.0.1")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base)
    assert e.value.code == 403
    req = urllib.request.Request(base, headers={"Authorization": f"Bearer {token}"})
    assert b"kb-web" in urllib.request.urlopen(req).read()


def test_unix_socket_server(ctx, items, tmp_path):
    path = tmp_path / "run" / "web.sock"
    _serving(ctx, socket_path=path)
    assert oct(path.stat().st_mode & 0o777) == "0o600"

    class Conn(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.connect(str(path))
    conn = Conn("localhost")
    conn.request("GET", "/browse")
    r = conn.getresponse()
    assert r.status == 200 and b"kb-web" in r.read()        # no token: only its owner can connect


def test_cli():
    r = CliRunner().invoke(main, ["web", "--help"])
    assert r.exit_code == 0 and "--socket" in r.output
