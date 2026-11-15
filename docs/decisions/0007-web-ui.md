# 0007. kb web: a web UI, reached by TCP, a Unix socket, or no port at all

- **Status:** accepted 2026-11-15. Builds on [0006](0006-browser-connector.md)
  (the browser connector).
- **Settles:** how kb shows a store in a web browser, and how the
  wckb-connector add-on reaches it without a TCP port. Raises W1–W4 in
  [questions](../questions.md).

## The need

People want to search a store, browse it, read items with their links,
open their files (papers, saved pages, HTML artifacts) and submit new URLs
from a web browser, on the computer that holds the store or from another
one. More will come (editing, reviews, rendering topics), so the start
should be easy to extend.

## Decisions

1. **Flask, server-rendered, no JavaScript needed.** `kb web` is a Flask
   app (the optional extra `wckb[web]`) with Jinja templates and one
   stylesheet. Pages are plain HTML forms and links, so they work in any
   browser and in the add-on's viewer (4).

2. **One store, read-only; adds are jobs.** The app serves the store of
   its store context, opened read-only per request. Adding a URL starts the
   same job as the add-on (`kb add` in a process of its own,
   `connector.start_add`), so the app never writes the store, and a
   long spider survives the request.

3. **Extension by blueprints.** Pages are Flask blueprints listed in
   `kb.web.BLUEPRINTS`; a blueprint adds itself to the navigation bar with
   `kb.web.nav()`, and templates extend `base.html`. Links are absolute
   paths made by `url_for`. Data comes from the logic modules (`query`,
   `search`, `render.item_view`, `artifacts`), as for the CLI.

4. **Three ways in:**

   | way | who can connect | protection |
   |---|---|---|
   | TCP (`kb web`, default `127.0.0.1:7700`) | anyone who can reach the port: other users of the computer, web pages through the browser | a token (new each run, or a secret spec) given once in the URL and kept in an HttpOnly, SameSite=Strict cookie (or `Authorization: Bearer`); the Host header checked against the names expected (DNS rebinding); a CSRF field on every form |
   | Unix socket (`kb web --socket`) | its owner (mode 0600) | file permissions; forward it with `ssh -L` to read it from elsewhere |
   | no port (the add-on) | only the wckb-connector add-on | Firefox starts the native host for it alone; the host calls the app in-process (`kb.web.bridge`, op `web`), along any route (local, SSH ...) |

   A browser cannot open a Unix socket, so "no TCP port" for the add-on is
   the third way: the add-on's viewer page (`web.html`) asks kb for each
   page through native messaging and shows it. Bodies come in parts of
   600 KB (Firefox takes 1 MB per message), files by HTTP ranges.

5. **What is served cannot act as kb web.** A file (a web page added from
   the internet, an HTML artifact) is served with
   `Content-Security-Policy: sandbox` (its own, unique origin) and
   `nosniff`; only the files in a web page's own directory are served
   beside it. In the add-on's viewer, a web page is shown in a sandboxed
   frame with no scripts at all.

6. **Capability URLs for trees of files** (added 2026-11-15). A sandboxed
   page's origin is opaque, so the browser sends no token cookie with what
   it loads. Files in a tree (a source's, `/item/SRC/raw/`; a rendition's
   directory, `/item/ID/files/NAME/`) are linked as `/cap/SIG/...`, SIG an
   HMAC of the tree's prefix with a key derived from the token: reading
   that tree only. The token cookie is SameSite=Lax (not Strict), so a link
   from such a page back to kb web keeps working; forms keep their CSRF
   field. Mirrors' links to their own site (`/x`, `https://HOST/x`) are
   pointed into the tree as HTML and CSS are served (`kb.trees.localize`),
   the files untouched.

7. **Associations both ways** (added 2026-11-15). An item's page lists its
   links out and in, from the `refs` query table (typed links and
   references, labelled from the item's side: `graph.label`) and from
   people fields matched to person items (`graph.associations`).

8. **Themes.** Light and dark colour tokens; automatic by
   `prefers-color-scheme` unless the reader picks one (a cookie, the
   header's switch), or `kb web --theme` sets the default.

9. **Getting content** (added 2026-11-15). A dataset's file whose content
   is not here can be got from kb web: a POST (CSRF-checked, never a plain
   link) starts `datalad get` as a job (`kb.jobs`, like adds; DataLad's CLI
   by `datalad.cli.main`, as `python -m datalad` is not it), and a page
   waits for it (it refreshes itself) and then opens the file. The store is
   not written; the dataset's clone is.

10. **Show similar knowledge** is kb web's `/similar?url=`; the add-on opens
   it in the viewer, or at kb web's address if one is set in its settings.

## Not done

Rendering Markdown (topics and notes are shown as text, with item IDs as
links), editing, reviews, several stores or neighbors (`--reach`), a JSON
API, users and roles: questions W1–W4.
