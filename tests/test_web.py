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
    assert "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Lax" in r.headers["Set-Cookie"]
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


# -- associations, source trees, mirrors, themes -------------------------------------------------

def test_associations_both_ways_and_people(kb, client):
    from kb import graph
    person = authoring.new(kb, "person", {"title": "Ann Example", "name": "Ann Example", "handles": {"unix": "ann"}},
                           slug="ann")
    a = authoring.add_note(kb, "Grounding fixed the TPC noise.", {"creators": ["Ann Example"]})
    b = authoring.add_note(kb, "The TPC noise was seen in run 1234.", {})
    graph.link(kb, a.id, "supports", b.id)
    pa = client.get(f"/item/{a.id}").get_data(as_text=True)
    out_side, in_side = pa.split("From this item")[1].split("To this item")
    assert "supports" in out_side and b.id in out_side and "created by" in out_side and person.id in out_side
    pb = client.get(f"/item/{b.id}").get_data(as_text=True)
    assert "supported by" in pb.split("To this item")[1] and a.id in pb.split("To this item")[1]
    pp = client.get(f"/item/{person.id}").get_data(as_text=True).split("To this item")[1]
    assert "creator of" in pp and a.id in pp
    full = client.get(f"/item/{person.id}/related/in/creator of").get_data(as_text=True)
    assert a.id in full


@pytest.fixture
def tree_source(kb, tmp_path):
    """A filesystem source holding a site mirrored as the web is laid out (HOST/PATH)."""
    from kb import sources
    root = tmp_path / "web"
    site = root / "docs.example.org" / "guide"
    site.mkdir(parents=True)
    (site / "index.html").write_text('<link rel="stylesheet" href="/guide/_static/s.css">'
                                     '<a href="https://docs.example.org/guide/a.html">A</a> <a href="a.html">a</a>'
                                     '<a href="https://elsewhere.org/">out</a>')
    (site / "a.html").write_text("<p>A</p>")
    (site / "_static").mkdir()
    (site / "_static" / "s.css").write_text("body{background:url(/guide/_static/bg.png)}")
    (root / "notes.txt").write_text("plain")
    rec = sources.add(kb, [str(root)], "filesystem", title="Web copies")
    doc = authoring.add(kb, "document", [str(site / "a.html")], {"title": "A", "summary": "Page A.", "creators": ["T"],
                                                                 "doctype": "manual", "date": "2026-01-01"},
                        guess=False, target=str(site / "a.html"))
    assert doc.rendition("original")["locations"][0]["type"] == "source"
    return rec, doc


def test_a_source_shows_its_file_tree(client, tree_source):
    src, doc = tree_source
    page = client.get(f"/item/{src.id}").get_data(as_text=True)
    assert "docs.example.org/" in page and "notes.txt" in page and "Associations" in page
    t = client.get(f"/item/{src.id}/tree/docs.example.org/guide").get_data(as_text=True)
    assert "a.html" in t and doc.id in t and "a copy of docs.example.org" in t       # used by the item
    assert client.get(f"/item/{src.id}/tree/docs.example.org/guide/a.html").status_code == 200   # a file's page
    assert client.get(f"/item/{src.id}/tree/../..").status_code == 404
    assert client.get(f"/item/{src.id}/raw/notes.txt").data == b"plain"


def test_a_mirror_loads_what_it_loads(ctx, tree_source):
    """Served sandboxed, a mirrored page loads its styles by a capability URL (no token cookie needed), and
    its links to its own site are pointed into the tree."""
    from kb.web.caps import sign
    src, doc = tree_source
    app = create_app(ctx, token="s3cret")
    c = app.test_client()
    tree = f"/item/{src.id}/raw/"
    cap = f"/cap/{sign(app.config['KB_CAP'], tree)}"
    base = f"{cap}{tree}docs.example.org"
    assert c.get(f"{tree}docs.example.org/guide/").status_code == 403         # no token
    r = c.get(f"{base}/guide")
    assert r.status_code == 302 and r.headers["Location"] == "guide/"         # relative: stays a capability
    html = c.get(f"{base}/guide/").get_data(as_text=True)
    assert f'href="{base}/guide/_static/s.css"' in html and f'href="{base}/guide/a.html"' in html
    assert 'href="a.html"' in html and 'href="https://elsewhere.org/"' in html
    css = c.get(f"{base}/guide/_static/s.css")
    assert f"url({base}/guide/_static/bg.png)" in css.get_data(as_text=True) and css.headers["Content-Security-Policy"]
    # a capability reaches its tree only, and only to read
    assert c.get(f"{cap}/item/{doc.id}/json").status_code == 403
    assert c.get(f"/cap/{'0' * 20}{tree}notes.txt").status_code == 403
    assert c.post(f"{base}/guide/", data={}).status_code == 403
    # an item's file in a source's tree is served from the tree, so what it loads is found
    r = c.get(f"/item/{doc.id}/files/original/a.html", headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 302 and r.headers["Location"] == f"{base}/guide/a.html"
    # the pages of kb web link to files by their capability
    page = c.get(f"/item/{src.id}/tree/docs.example.org/guide", headers={"Authorization": "Bearer s3cret"})
    assert f'href="{base}/guide/a.html"' in page.get_data(as_text=True)


@pytest.mark.skipif(__import__("kb.datasets").datasets.available() is not None, reason="DataLad")
def test_a_dataset_shows_datalad_facts(kb, client, tmp_path):
    import datalad.api as dl

    from kb import datasets
    root = tmp_path / "ds"
    dl.create(str(root), result_renderer="disabled")
    (root / "big.dat").write_bytes(b"x" * 2000)
    dl.save(dataset=str(root), message="data", result_renderer="disabled")
    doc = authoring.add(kb, "dataset", [str(root / "big.dat")], {"title": "Big", "summary": "Bytes.", "x": {}},
                        guess=False)
    src = kb.get(doc.rendition("original")["locations"][0]["source"])
    page = client.get(f"/item/{src.id}").get_data(as_text=True)
    assert datasets.dataset_id(root) in page and "big.dat" in page and "datalad get" in page
    f = client.get(f"/item/{src.id}/tree/big.dat").get_data(as_text=True)
    assert "annex key" in f and "here" in f and doc.id in f and "data" in f      # key, whereis, used by, log


def test_themes(client, items):
    assert 'data-theme="auto"' in client.get("/").get_data(as_text=True)
    r = client.get("/theme/dark?next=/browse")
    assert r.status_code == 302 and r.headers["Location"] == "/browse" and "kb-theme=dark" in r.headers["Set-Cookie"]
    assert 'data-theme="dark"' in client.get("/browse").get_data(as_text=True)
    assert client.get("/theme/neon").status_code == 404
    assert client.get("/theme/light?next=//evil.example/").headers["Location"] == "/"


def test_the_viewer_keeps_its_theme(named):  # noqa: F811
    c = Client(Route("local"), {})
    try:
        r = c.call("web", context=named, path="/theme/dark")
        assert "kb-theme=dark" in r["headers"]["Set-Cookie"]
        r = c.call("web", context=named, path="/", cookie="kb-theme=dark")
        assert b'data-theme="dark"' in base64.b64decode(r["body"])
    finally:
        c.close()


@pytest.fixture
def clone_source(kb, tmp_path):
    """A dataset's clone without the content of its annexed file, described as a source."""
    import datalad.api as dl

    from kb import sources
    origin = tmp_path / "origin"
    dl.create(str(origin), result_renderer="disabled")
    (origin / "runs").mkdir()
    (origin / "runs" / "r1.dat").write_bytes(b"run one " * 300)
    dl.save(dataset=str(origin), message="r1", result_renderer="disabled")
    clone = tmp_path / "clone"
    dl.clone(source=str(origin), path=str(clone), result_renderer="disabled")
    assert not (clone / "runs" / "r1.dat").exists()            # annexed, content not here
    return sources.add(kb, [str(clone)], "datalad"), clone


def _wait_present(path, limit=60):
    end = time.time() + limit
    while time.time() < end and not path.exists():
        time.sleep(0.2)
    return path.exists()


@pytest.mark.skipif(__import__("kb.datasets").datasets.available() is not None, reason="DataLad")
def test_get_a_file_and_open_it(client, clone_source):
    src, clone = clone_source
    raw = f"/item/{src.id}/raw/runs/r1.dat"
    r = client.get(raw)                                       # the leaf: not here, with a button to get it
    page = r.get_data(as_text=True)
    assert r.status_code == 404 and "not here" in page and f'action="/item/{src.id}/get"' in page
    csrf = page.split('name="csrf" value="')[1].split('"')[0]
    r = client.post(f"/item/{src.id}/get", data={"csrf": csrf, "path": "runs/r1.dat", "then": "open"})
    assert r.status_code == 302, r.get_data(as_text=True)[-900:]
    assert r.headers["Location"] == f"/item/{src.id}/getting/runs/r1.dat"
    assert _wait_present(clone / "runs" / "r1.dat")
    end = time.time() + 30
    while True:                                              # the waiting page opens the file once it is here
        r = client.get(f"/item/{src.id}/getting/runs/r1.dat")
        if r.status_code == 302 or time.time() > end:
            break
        assert r.status_code == 202 and 'http-equiv="refresh"' in r.get_data(as_text=True)
        time.sleep(0.3)
    assert r.status_code == 302 and "/raw/runs/r1.dat" in r.headers["Location"]
    assert client.get(r.headers["Location"]).data == b"run one " * 300
    jobs = client.get("/jobs").get_data(as_text=True)
    assert "datalad get" in jobs and "runs/r1.dat" in jobs


@pytest.mark.skipif(__import__("kb.datasets").datasets.available() is not None, reason="DataLad")
def test_get_from_a_listing(client, clone_source):
    src, clone = clone_source
    page = client.get(f"/item/{src.id}/tree/runs").get_data(as_text=True)
    assert "not here" in page and 'name="then" value="list"' in page
    csrf = page.split('name="csrf" value="')[1].split('"')[0]
    r = client.post(f"/item/{src.id}/get", data={"csrf": csrf, "path": "runs/r1.dat", "then": "list"})
    assert r.status_code == 302 and r.headers["Location"] == f"/item/{src.id}/tree/runs"
    assert _wait_present(clone / "runs" / "r1.dat")
    end = time.time() + 30
    while "getting" in (page := client.get(f"/item/{src.id}/tree/runs").get_data(as_text=True)) and time.time() < end:
        time.sleep(0.3)
    assert ">here<" in page and "not here" not in page
    # nothing to get: a file in git, a missing path, a path out of the tree
    for bad in ("nope.dat", "../x"):
        assert client.post(f"/item/{src.id}/get", data={"csrf": csrf, "path": bad}).status_code in (400, 404)


@pytest.mark.skipif(__import__("kb.datasets").datasets.available() is not None, reason="DataLad")
def test_a_failed_get_says_why(client, clone_source, tmp_path):
    import shutil
    src, clone = clone_source
    shutil.rmtree(tmp_path / "origin", ignore_errors=True)       # nowhere to get it from
    page = client.get(f"/item/{src.id}/raw/runs/r1.dat").get_data(as_text=True)
    csrf = page.split('name="csrf" value="')[1].split('"')[0]
    client.post(f"/item/{src.id}/get", data={"csrf": csrf, "path": "runs/r1.dat"})
    end = time.time() + 60
    while (r := client.get(f"/item/{src.id}/getting/runs/r1.dat")).status_code == 202 and time.time() < end:
        time.sleep(0.3)
    page = r.get_data(as_text=True)
    assert r.status_code == 404 and "The last datalad get failed" in page and "Get it and open it" in page
    assert "failed" in client.get(f"/item/{src.id}/tree/runs").get_data(as_text=True)
