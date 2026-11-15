"""The browser connector (kb browser): the protocol, lookups, adds as jobs, routes, install."""

import io
import json
import struct
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from kb import authoring, browser, connector
from kb.cli import main
from kb.connector import Client, Route, parse_route
from kb.errors import KBError
from kb.items import Store

INDEX = b"""<html><head><title>Guide</title><meta name="author" content="The Team"></head><body>
<h1>The guide</h1><p>The guide to everything, in a few pages.</p><a href="a.html">A</a></body></html>"""
A = b"""<html><head><title>A</title><link rel="stylesheet" href="s.css"></head><body><h1>Page A</h1>
<p>All about A, at some length.</p><a href="index.html">up</a></body></html>"""
PAGES = {"/guide/": (INDEX, "text/html"), "/guide/index.html": (INDEX, "text/html"),
         "/guide/a.html": (A, "text/html"), "/guide/s.css": (b"h1{color:red}", "text/css"),
         "/note.html": (b"<html><head><title>A note</title></head><body><p>A short note on the web.</p></body></html>",
                        "text/html")}


@pytest.fixture
def web():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body, mtype = PAGES.get(self.path, (None, None))
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", mtype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def named(root, tmp_path):
    """The test store as the store context 'lab' (context.lab.location in the user's config)."""
    from kb.config import user_config_path
    f = user_config_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'[context.lab]\nlocation = "{root}"\n')
    return "lab"


def wait_job(client: Client, job_id: str, limit: float = 60) -> dict:
    end = time.time() + limit
    while time.time() < end:
        j = client.call("jobs", ids=[job_id])["jobs"][0]
        if j["state"] != "running":
            return j
        time.sleep(0.2)
    raise AssertionError(f"job {job_id} still running")


# -- the pieces ----------------------------------------------------------------------------

def test_routes():
    assert str(parse_route("local")) == "local"
    assert parse_route("ssh://me@lab.example.org:2222") == Route("ssh", "me@lab.example.org", 2222)
    assert parse_route("tcp://127.0.0.1:7766") == Route("tcp", "127.0.0.1", 7766)
    assert parse_route("unix:~/kb.sock").where.endswith("/kb.sock")
    for bad in ("tcp://localhost", "http://x", "unix:", "lab"):
        with pytest.raises(KBError):
            parse_route(bad)


def test_native_framing():
    buf = io.BytesIO()
    connector.write_native(buf, {"id": 1, "op": "hello", "x": "ü"})
    raw = buf.getvalue()
    assert struct.unpack("=I", raw[:4])[0] == len(raw) - 4
    buf.seek(0)
    assert connector.read_native(buf) == {"id": 1, "op": "hello", "x": "ü"}
    assert connector.read_native(buf) is None


def test_target_in_a_source_is_laid_out_as_the_web(tmp_path):
    assert connector.target_for(tmp_path, "https://h.org/docs/guide/x.html", whole=True) == f"{tmp_path}/h.org/docs/guide/"
    assert connector.target_for(tmp_path, "https://h.org/docs/x.pdf", whole=False) == f"{tmp_path}/h.org/docs/"
    assert connector.target_for(tmp_path, "http://h.org:8080/d/", whole=False) == f"{tmp_path}/h.org_8080/d/index.html"


def test_contexts_are_named_never_made_from_a_directory(named, root):
    assert connector.context_store("lab").location == root
    assert [c["name"] for c in connector.contexts()] == ["lab"]
    for name in ("git-directory", "current-directory", "", None):
        with pytest.raises(KBError):
            connector.context_store(name)
    with pytest.raises(KBError, match="context.nope.location"):
        connector.context_store("nope")


def test_lookup_finds_urls_and_web_documents(kb):
    rec = authoring.add(kb, "document", ["https://h.org/papers/x.pdf"], {"title": "X", "summary": "About x.", "creators": ["A. Person"],
                                                                 "doctype": "paper", "date": "2026-01-02"}, fetch=False)
    assert connector.lookup(kb, "https://h.org/papers/x.pdf#page=2")["items"][0]["id"] == rec.id
    assert connector.lookup(kb, "https://h.org/papers/y.pdf")["state"] == "none"
    authoring.retract(kb, rec.id, "the wrong paper", {})
    assert connector.lookup(kb, "https://h.org/papers/x.pdf")["state"] == "none"      # only what is current


# -- requests, adds and jobs (the store here) ------------------------------------------------------

def test_add_a_page_then_it_is_added(named, kb, web):
    c = Client(Route("local"), {})
    try:
        assert c.call("hello")["protocol"] == connector.PROTOCOL
        url = f"{web}/note.html"
        assert c.call("lookup", context=named, urls=[url])["results"][url]["state"] == "none"
        job = c.call("add", context=named, url=url)["job"]
        assert job["state"] in ("running", "done")
        done = wait_job(c, job["id"])
        assert done["state"] == "done", done.get("error")
        hit = c.call("lookup", context=named, urls=[url])["results"][url]
        assert hit["state"] == "added" and hit["items"][0]["id"] == done["item"]
        with pytest.raises(KBError, match="already"):
            c.call("add", context=named, url=url)
        item = Store.open(kb.root).get(done["item"])
        assert item.data["created"].get("via") == connector.VIA
    finally:
        c.close()


def test_spider_and_mirror_into_a_source(named, kb, web, tmp_path):
    src = tmp_path / "web"
    src.mkdir()
    c = Client(Route("local"), {})
    try:
        with pytest.raises(KBError, match="needs a source"):
            c.call("add", context=named, url=f"{web}/guide/", mirror=True)
        job = c.call("add", context=named, url=f"{web}/guide/", spider=True, mirror=True, source=str(src),
                     creators=["The Team"], doctype="manual")["job"]
        done = wait_job(c, job["id"])
        assert done["state"] == "done", done.get("error")
        laid = src / f"127.0.0.1_{web.rsplit(':', 1)[1]}" / "guide"
        assert {p.name for p in laid.iterdir()} >= {"index.html", "a.html", "s.css"}
        r = c.call("lookup", context=named, urls=[f"{web}/guide/a.html", f"{web}/guide/other.html"])["results"]
        assert r[f"{web}/guide/a.html"]["state"] == "added"
        assert r[f"{web}/guide/other.html"]["state"] == "covered"
        assert r[f"{web}/guide/other.html"]["within"][0]["id"] == done["item"]
    finally:
        c.close()


def test_a_failed_add_says_why(named, web):
    c = Client(Route("local"), {})
    try:
        job = c.call("add", context=named, url=f"{web}/gone.html")["job"]
        done = wait_job(c, job["id"])
        assert done["state"] == "failed" and "404" in done["error"]
        with pytest.raises(KBError, match="http"):
            c.call("add", context=named, url="file:///etc/passwd")
    finally:
        c.close()


def test_the_session_tells_when_an_add_ends(named, web):
    got = []
    s = connector.Session(got.append, poll=0.1)
    s.handle({"id": 1, "op": "add", "context": named, "url": f"{web}/note.html"})
    assert got[0]["ok"], got
    end = time.time() + 60
    while time.time() < end and not any(m.get("event") == "job" for m in got):
        time.sleep(0.1)
    s.close()
    ev = [m for m in got if m.get("event") == "job"]
    assert ev and ev[0]["job"]["state"] == "done"


def test_native_host_answers_firefox(named):
    def frame(obj):
        b = json.dumps(obj).encode()
        return struct.pack("=I", len(b)) + b
    out = io.BytesIO()
    connector.host(io.BytesIO(frame({"id": 1, "op": "hello"}) + frame({"id": 2, "op": "lookup", "context": "nope"})
                              + frame({"id": 3, "op": "frobnicate"})), out)
    out.seek(0)
    replies = {m["id"]: m for m in iter(lambda: connector.read_native(out), None)}
    assert replies[1]["ok"] and replies[1]["result"]["route"] == "local"
    assert not replies[2]["ok"] and "nope" in replies[2]["error"]
    assert not replies[3]["ok"] and "frobnicate" in replies[3]["error"]


# -- routes to a kb elsewhere -------------------------------------------------------------------

def _fake_ssh(tmp_path, body: str) -> Path:
    """An ssh that runs the remote command here (the last argument), or fails as told."""
    f = tmp_path / "ssh"
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return f


def test_ssh_route_relays(named, tmp_path):
    ssh = _fake_ssh(tmp_path, 'for a; do last=$a; done\nexec sh -c "$last"\n')
    c = Client(parse_route("ssh://me@lab"), {"route": "ssh://me@lab", "ssh": str(ssh),
                                               "remote_kb": f"{sys.executable} -m kb"})
    try:
        h = c.call("hello")
        assert h["via"] == "ssh://me@lab" and h["route"] == "stdio"
        assert c.call("lookup", context=named, urls=["https://x.org/"])["results"]["https://x.org/"]["state"] == "none"
    finally:
        c.close()


def test_ssh_route_failure_is_explained(tmp_path):
    ssh = _fake_ssh(tmp_path, 'echo "me@lab: Permission denied (publickey)." >&2\nexit 255\n')
    c = Client(parse_route("ssh://me@lab"), {"route": "ssh://me@lab", "ssh": str(ssh)})
    try:
        with pytest.raises(KBError, match="Permission denied"):
            c.call("hello")
    finally:
        c.close()


def _serving(**kw) -> str:
    ready = threading.Event()
    where = {}

    def up(addr):
        where["at"] = addr
        ready.set()
    threading.Thread(target=connector.serve, kwargs=kw | {"ready": up}, daemon=True).start()
    assert ready.wait(10)
    return where["at"]


def test_unix_socket_route(named, tmp_path):
    sock = tmp_path / "run" / "kb.sock"
    _serving(socket_path=sock)
    assert oct(sock.stat().st_mode & 0o777) == "0o600"
    c = Client(parse_route(f"unix:{sock}"), {})
    try:
        assert c.call("hello")["via"] == f"unix:{sock}"
        assert c.call("info", context=named)["store"] == "test"
    finally:
        c.close()
    with pytest.raises(KBError, match="already"):
        connector.serve(socket_path=sock)


def test_tcp_route_wants_the_token(named, monkeypatch):
    monkeypatch.setenv("KB_TEST_TOKEN", "s3cret")
    monkeypatch.setenv("KB_WRONG_TOKEN", "guess")
    at = _serving(listen="127.0.0.1:0", token="env:KB_TEST_TOKEN")
    route = parse_route(f"tcp://{at}")
    c = Client(route, {"token": "env:KB_TEST_TOKEN"})
    try:
        assert c.call("hello")["kb"]
    finally:
        c.close()
    c = Client(route, {"token": "env:KB_WRONG_TOKEN"})
    with pytest.raises(KBError, match="refused the token"):
        c.call("hello")
    c.close()


def test_unreachable_socket_says_so(tmp_path):
    c = Client(parse_route(f"unix:{tmp_path}/none.sock"), {})
    with pytest.raises(KBError, match="cannot reach kb"):
        c.call("hello")


# -- the add-on and installing it --------------------------------------------------------------------

@pytest.fixture
def firefox(tmp_path, monkeypatch):
    """A home with one Firefox profile."""
    home = tmp_path / "home"
    prof = home / ".mozilla" / "firefox" / "abc.default"
    prof.mkdir(parents=True)
    (prof.parent / "profiles.ini").write_text("[Profile0]\nName=default\nIsRelative=1\nPath=abc.default\n"
                                             "Default=1\n\n[General]\nVersion=2\n")
    monkeypatch.setenv("HOME", str(home))
    return prof


def test_the_addon_packs(tmp_path):
    xpi = browser.pack(tmp_path / "out" / "")
    with zipfile.ZipFile(xpi) as z:
        names = set(z.namelist())
        m = json.loads(z.read("manifest.json"))
    assert {"manifest.json", "background.js", "options.html", "options.js", "web.html", "web.js",
            "icons/kb-added.svg"} <= names
    assert m["browser_specific_settings"]["gecko"]["id"] == connector.ADDON_ID
    assert "nativeMessaging" in m["permissions"]
    assert browser.xpi_info(xpi) == {"id": connector.ADDON_ID, "version": m["version"], "signed": False}
    js = (browser.ADDON_DIR / "background.js").read_text()
    assert f'"{connector.HOST_NAME}"' in js            # the add-on asks for the host kb installs
    assert all(f'"{m}"' in js for m in connector.MODES)


def test_install_status_uninstall(firefox, named):
    got = browser.install(profile=None)
    manifest = Path.home() / ".mozilla" / "native-messaging-hosts" / f"{connector.HOST_NAME}.json"
    m = json.loads(manifest.read_text())
    assert m["allowed_extensions"] == [connector.ADDON_ID] and Path(m["path"]).exists()
    assert sys.executable in Path(m["path"]).read_text()
    assert (firefox / "extensions" / f"{connector.ADDON_ID}.xpi").exists()
    assert got["addon"]["signed"] is False
    v = browser.status()
    assert v["host"]["python_exists"] and v["manifests"][0]["ok"] and v["profiles"][0]["addon"]
    assert connector.read_settings()["route"] == "local"

    browser.install(route="ssh://me@lab", remote_kb="~/bin/kb", addon=False)
    assert connector.read_settings() == {"route": "ssh://me@lab", "remote_kb": "~/bin/kb"}
    browser.install(route="local", addon=False)
    assert connector.read_settings() == {"route": "local"}            # what ssh needed is gone
    with pytest.raises(KBError, match="token"):
        browser.install(route="tcp://127.0.0.1:7766", addon=False)

    gone = browser.uninstall(browser.pick_profile(None))
    assert manifest in gone and not manifest.exists()
    assert not (firefox / "extensions" / f"{connector.ADDON_ID}.xpi").exists()


def test_cli(firefox, named, tmp_path):
    r = CliRunner().invoke(main, ["browser"])
    assert "install" in r.output and "serve" in r.output         # a family alone shows its help
    r = CliRunner().invoke(main, ["browser", "install", "--no-addon"])
    assert r.exit_code == 0, r.output
    assert "route works" in r.output
    r = CliRunner().invoke(main, ["browser", "status", "--context", named, "--url", "https://x.org/", "--json"])
    assert r.exit_code == 0, r.output
    v = json.loads(r.stdout)
    assert v["test"]["info"]["store"] == "test" and v["test"]["lookup"]["state"] == "none"
    r = CliRunner().invoke(main, ["browser", "pack", "-o", str(tmp_path / "x.xpi")])
    assert r.exit_code == 0 and (tmp_path / "x.xpi").exists()


def test_add_defaults_never_override_what_the_page_says(root, web):
    args = ["-C", str(root), "add", "--json", "--default", "doctype=other", "--default", 'creators=["the site"]']
    r = CliRunner().invoke(main, args + [f"{web}/guide/index.html"])
    assert r.exit_code == 0, r.output
    item = json.loads(r.stdout)
    assert item["creators"] == ["The Team"] and item["doctype"] == "other"     # its author meta tag wins
    r = CliRunner().invoke(main, args + ["--title", "Mine", f"{web}/note.html"])
    item = json.loads(r.stdout)
    assert item["creators"] == ["the site"] and item["title"] == "Mine"


# -- what the store holds for a page, and what is like it --------------------------------------------

def test_an_arxiv_abstract_page_is_found_by_its_paper(kb):
    """kb add of an arXiv abstract page keeps the PDF and the arXiv ID, not the page's own URL."""
    from kb.metadata import url_identifiers
    assert url_identifiers("https://arxiv.org/abs/2601.01234v2") == {"arxiv": "2601.01234"}
    assert url_identifiers("https://doi.org/10.1103/PhysRevD.1.2") == {"doi": "10.1103/PhysRevD.1.2"}
    rec = authoring.add(kb, "document", ["https://arxiv.org/pdf/2601.01234v2"],
                        {"title": "P", "summary": "A paper.", "creators": ["A. Person"], "doctype": "preprint",
                         "date": "2026-01-02", "identifiers": {"arxiv": "2601.01234"}}, fetch=False, guess=False)
    for url in ("https://arxiv.org/abs/2601.01234", "https://arxiv.org/abs/2601.01234v1",
                "https://arxiv.org/pdf/2601.01234"):
        assert connector.lookup(kb, url)["items"][0]["id"] == rec.id, url
    assert connector.lookup(kb, "https://arxiv.org/abs/2601.99999")["state"] == "none"


class BagOfWords:
    """Vectors from word counts: deterministic, meaning-ish, no model."""
    identity = "bag"
    vocab = ["noise", "gain", "drift", "photon", "tpc", "coherent", "detector", "wire"]

    def __call__(self, texts):
        return [[t.lower().count(w) + 0.01 for w in self.vocab] for t in texts]


def _note(kb, title, summary, url):
    return authoring.add(kb, "document", [url], {"title": title, "summary": summary, "creators": ["A"],
                                                 "doctype": "note", "date": "2026-01-01"}, fetch=False, guess=False)


def test_similar_by_meaning_then_by_words(kb):
    from kb import embed, search
    a = _note(kb, "Coherent noise in the TPC", "Coherent noise on the TPC wires.", "https://h.org/a")
    b = _note(kb, "TPC wire noise again", "More coherent noise on TPC wires.", "https://h.org/b")
    c = _note(kb, "Photon detector gain drift", "The photon detector gain drifts.", "https://h.org/c")
    e = BagOfWords()
    embed.embed(kb, e)
    d = _note(kb, "Noise seen on wires", "Coherent TPC noise seen on wires.", "https://h.org/d")   # no vectors yet
    got = search.similar(kb, [d.id], embedder=e)
    assert got["method"] == "meaning" and got["model"] == "bag"
    ids = [r["id"] for r in got["rows"]]
    assert d.id not in ids and ids.index(a.id) < ids.index(c.id) and ids.index(b.id) < ids.index(c.id)
    assert embed.similar(kb, [d.id], embedder=e)["embedded"] == 0          # its texts were embedded the first time
    # no service configured: the cached vectors of this store's texts are used as they are
    assert search.similar(kb, [a.id])["method"] == "meaning"


def test_similar_without_embeddings_is_by_words(kb):
    from kb import search
    a = _note(kb, "Coherent noise in the TPC", "Coherent noise on the TPC wires.", "https://h.org/a")
    b = _note(kb, "TPC wire noise again", "More coherent noise on TPC wires.", "https://h.org/b")
    got = search.similar(kb, [a.id])
    assert got["method"] == "words" and "kb store embed" in got["note"]
    assert [r["id"] for r in got["rows"]] == [b.id]


def test_similar_from_the_browser(named, kb):
    """The add-on's Show similar knowledge is kb web's /similar?url=, asked through the native host."""
    a = _note(kb, "Coherent noise in the TPC", "Coherent noise on the TPC wires.", "https://arxiv.org/pdf/2601.01234")
    authoring.add(kb, "document", ["https://h.org/b"], {"title": "TPC wire noise", "summary": "Coherent noise on TPC wires.",
                  "creators": ["B"], "doctype": "note", "date": "2026-01-01", "identifiers": {"doi": "10.1234/x"}},
                  fetch=False, guess=False)
    c = Client(Route("local"), {})
    try:
        r = c.call("web", context=named, path="/similar", query={"url": "https://arxiv.org/pdf/2601.01234"})
        assert r["status"] == 302 and r["headers"]["Location"].endswith(f"/item/{a.id}/similar")
        r = c.call("web", context=named, path=f"/item/{a.id}/similar")
        import base64
        html = base64.b64decode(r["body"]).decode()
        assert r["status"] == 200 and "TPC wire noise" in html and "https://doi.org/10.1234/x" in html
        assert "by words" in html
        r = c.call("web", context=named, path="/similar?url=https://h.org/none")
        assert r["status"] == 404
    finally:
        c.close()
    out = CliRunner().invoke(main, ["-C", str(kb.root), "item", "similar", a.id])
    assert out.exit_code == 0 and "TPC wire noise" in out.stdout and "by words" in out.stderr
