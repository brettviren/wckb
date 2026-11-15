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

6. **Show similar knowledge** is kb web's `/similar?url=`; the add-on opens
   it in the viewer, or at kb web's address if one is set in its settings.

## Not done

Rendering Markdown (topics and notes are shown as text, with item IDs as
links), editing, reviews, several stores or neighbors (`--reach`), a JSON
API, users and roles: questions W1–W4.
