"""DocDB sources (git-annex-remote-docdb): the site's dataset, its documents as items, versions as supersessions."""

import html
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from kb import datasets, docdb, edit, query, sources
from kb.items import Store

needs_docdb = pytest.mark.skipif(shutil.which("git-docdb") is None or datasets.available() is not None,
                                 reason="needs git-annex-remote-docdb and DataLad")

TOPICS = {1: ("Far Detector", None), 2: ("TPC", 1), 3: ("Computing", None)}


def pdf(text: str) -> bytes:
    fitz = pytest.importorskip("pymupdf")
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text)
    return doc.tobytes()


class FakeDocDB(BaseHTTPRequestHandler):
    """A public DocDB (/cgi-bin/public/): ShowDocument and Search in XML, ListTopics, RetrieveFile.
    ``docs``: {docid: {version: dict(title, modified, topics, files, abstract, groups, doctype)}}."""
    docs: dict = {}

    def log_message(self, *args):
        pass

    def _send(self, body: bytes, kind="text/xml"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _revision(self, base, d, v, full):
        r = self.docs[d][v]
        out = [f'<docrevision docid="{d}" version="{v}" modified="{r["modified"]}"><title>{html.escape(r["title"])}'
               f'</title><author id="7"><firstname>Jane</firstname><lastname>Doe</lastname>'
               f"<fullname>Jane Doe</fullname></author>"]
        if full:
            out.append(f'<doctype id="2"><name>{r.get("doctype", "Talks")}</name></doctype>')
            out += [f'<viewgroup id="{i}"><name>{g}</name></viewgroup>' for i, g in enumerate(r.get("groups", ["dune"]))]
            for t in r["topics"]:
                name, parent = TOPICS[t]
                out.append(f'<topic id="{t}"' + (f' parentid="{parent}"' if parent else "") + f"><name>{name}</name></topic>")
            out.append(f"<abstract>{html.escape(r.get('abstract', ''))}</abstract><keyword>noise</keyword>")
            out += [f'<file id="{i}" main="{"yes" if i == 0 else "no"}" href="x"><name>{html.escape(n)}</name></file>'
                    for i, n in enumerate(r["files"])]
            out.append("<otherversions>" + "".join(f'<docrevision docid="{d}" version="{n}" modified="{w["modified"]}"/>'
                                                   for n, w in sorted(self.docs[d].items())) + "</otherversions>")
        return "".join(out) + "</docrevision>"

    def _xml(self, base, found, full):
        body = "".join(f'<document id="{d}">{self._revision(base, d, v, full)}</document>' for d, v in found)
        return (f'<?xml version="1.0"?><docdb version="8.8.9" project="DUNE" shortproject="DUNE">{body}'
                f"</docdb>").encode()

    def do_GET(self):
        parts = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        script = parts.path.rsplit("/", 1)[-1]
        base = f"http://127.0.0.1:{self.server.server_address[1]}/cgi-bin/public"
        if script == "ShowDocument":
            d = int(q["docid"])
            v = int(q.get("version") or max(self.docs.get(d, {0: 0})))
            return self._send(self._xml(base, [(d, v)] if v in self.docs.get(d, {}) else [], True))
        if script == "Search":
            t = int(q["topics"])
            wanted = {t} | {k for k, (_, p) in TOPICS.items() if p == t}
            found = [(d, max(vs)) for d, vs in sorted(self.docs.items()) if set(vs[max(vs)]["topics"]) & wanted]
            return self._send(self._xml(base, found, False))
        if script == "ListTopics":
            items = "".join(f'<li><a href="{base}/ListBy?topicid={k}">{n}</a></li>' for k, (n, p) in TOPICS.items()
                            if p is None)
            return self._send(f"<html><title>Topics</title><body><ul>{items}</ul></body></html>".encode(), "text/html")
        if script == "RetrieveFile":
            files = self.docs[int(q["docid"])][int(q["version"])]["files"]
            return self._send(files[q["filename"]], "application/octet-stream")
        self.send_response(404)
        self.end_headers()


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))       # git-annex-remote-docdb's sessions
    docs = {
        100: {1: {"title": "TPC noise", "modified": "2026-09-01 10:00:00", "topics": [2],
                  "abstract": "Coherent noise in the TPC was traced to a grounding fault. Fixed in October.",
                  "files": {"noise.pdf": b"%PDF placeholder", "notes.txt": b"the cryostat pump vibrates\n"}}},
        200: {1: {"title": "Far detector overview", "modified": "2026-08-01 10:00:00", "topics": [1],
                  "files": {"overview.txt": b"overview\n"}, "groups": ["Public"], "doctype": "Technical Notes"}},
        300: {1: {"title": "Computing model", "modified": "2026-07-01 10:00:00", "topics": [3], "files": {}}},
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (FakeDocDB,), {"docs": docs}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/cgi-bin/public"
    yield base, docs
    server.shutdown()


def test_docdb_urls_are_guessed():
    url = "https://docs.dunescience.org/cgi-bin/sso/ListBy?topicid=30"
    assert sources.guess([url]).type == "docdb"
    assert docdb.site(url) == "https://docs.dunescience.org/cgi-bin/sso"
    assert sources.guess(["https://example.org/x/ListBy?topicid=3"]).type is None      # no cgi-bin
    assert docdb.ingest_args(["U"], {"subtopics": "no", "type": "pdf,pptx", "text": "yes", "limit": "5"}) == [
        "git", "docdb", "ingest", "--no-subtopics", "--type", "pdf", "--type", "pptx", "--limit", "5", "U"]
    assert docdb.doctype("Talks") == "presentation" and docdb.doctype("Technical Notes") == "technote"
    assert docdb.doctype("Figures") == "other"


@needs_docdb
def test_docdb_source_documents_and_versions(kb, site, tmp_path):
    base, docs = site
    rec = sources.add(kb, [f"{base}/ListBy?topicid=1"], "docdb", target=tmp_path / "site")
    assert rec.data["source_type"] == "docdb" and rec.data["service"] == base
    assert rec.data["selections"] == [{"url": f"{base}/ListBy?topicid=1"}]
    kb = Store.open(kb.root)
    items = {r.data["identifiers"]["docdb"]: r for r in kb.items.values() if r.kind == "document"}
    assert set(items) == {"DUNE-doc-100", "DUNE-doc-200"}            # topic 1, and topic 2 below it
    noise = items["DUNE-doc-100"]
    meta = noise.data["docdb"]
    assert (meta["docid"], meta["version"], meta["site"]) == (100, 1, base)
    assert meta["topics"] == [{"id": 2, "name": "TPC", "path": ["Far Detector", "TPC"]}]
    assert noise.data["doctype"] == "presentation" and noise.data["creators"] == ["Jane Doe"]
    assert noise.data["date"] == "2026-09-01" and noise.data["access"] == "collaboration"
    assert noise.data["summary"].startswith("Coherent noise in the TPC")
    assert items["DUNE-doc-200"].data["access"] == "public"
    names = {r["name"]: r for r in noise.data["renditions"]}
    assert names["docdb"]["role"] == "metadata"
    loc = names["noise"]["locations"][0]
    assert loc["type"] == "datalad" and loc["source"] == rec.id and loc["path"].endswith("doc/100/v1/noise.pdf")
    assert loc["key"].startswith(("URL-", "VURL-"))                 # registered, not downloaded
    # the metadata is searched: topic path, abstract
    assert noise.id in [h["id"] for h in query.fts(kb, "grounding fault")]
    assert noise.id in [h["id"] for h in query.fts(kb, "Far Detector")]

    # nothing changed on the site: nothing new here
    assert sources.update(kb, [rec.id])[0][1].startswith("documents: 0 new, 0 newer versions, 2 unchanged")
    # a new version: a new item supersedes the old one, keeping what a person gave it
    edit.set_fields(kb, noise.id, add=["tags=promote"])
    docs[100][2] = {**docs[100][1], "title": "TPC noise, fixed", "modified": "2026-10-15 09:00:00",
                    "files": {"noise.pdf": b"%PDF v2"}}
    done = sources.update(kb, [rec.id])[0][1]
    assert "1 newer versions" in done
    kb = Store.open(kb.root)
    newer = next(r for r in kb.items.values() if r.kind == "document" and r.data["docdb"]["version"] == 2)
    assert newer.data["supersedes"] == [noise.id] and not kb.is_current(noise.id)
    assert newer.data["tags"] == ["promote"] and newer.data["title"] == "TPC noise, fixed"
    assert newer.data["dates"] == {"modified": "2026-10-15", "created": "2026-09-01"}


@needs_docdb
def test_docdb_text_of_files(kb, site, tmp_path):
    base, docs = site
    docs[100][1]["files"] = {"noise.pdf": pdf("the preamp saturates above 3 kV"),
                             "notes.txt": b"the cryostat pump vibrates\n"}
    sources.add(kb, [f"{base}/ShowDocument?docid=100"], "docdb", target=tmp_path / "site",
                options={"text": "yes"})
    kb = Store.open(kb.root)
    item = next(r for r in kb.items.values() if r.kind == "document")
    assert any(r["name"] == "noise-text" and r["role"] == "derived" for r in item.data["renditions"])
    assert item.id in [h["id"] for h in query.fts(kb, "preamp saturates")]      # text of the PDF
    assert item.id in [h["id"] for h in query.fts(kb, "cryostat pump")]         # a text file, as it is


@needs_docdb
def test_docdb_text_later(kb, site, tmp_path):
    """Documents taken without text=yes get their text when the selection is added again with it."""
    base, docs = site
    docs[100][1]["files"] = {"noise.pdf": pdf("the preamp saturates above 3 kV"),
                             "notes.txt": b"the cryostat pump vibrates\n"}
    url = f"{base}/ShowDocument?docid=100"
    rec = sources.add(kb, [url], "docdb", target=tmp_path / "site")
    kb = Store.open(kb.root)
    assert not query.fts(kb, "preamp saturates")
    sources.add(kb, [url], "docdb", target=tmp_path / "site", options={"text": "yes"})
    kb = Store.open(kb.root)
    item = next(r for r in kb.items.values() if r.kind == "document")
    assert kb.is_current(item.id) and not item.data.get("supersedes")       # the same item, not a new one
    assert item.id in [h["id"] for h in query.fts(kb, "preamp saturates")]
    assert item.id in [h["id"] for h in query.fts(kb, "cryostat pump")]
    assert Store.open(kb.root).get(rec.id).data["selections"] == [{"url": url, "options": {"text": "yes"}}]
    assert not docdb.needs_text(kb, item)
