# kb web: the store in a web browser

`kb web` serves a store as web pages: search it, browse it by kind,
subject and tag, read an item with its links and open its files, see
items similar to one, list artifacts, and add web pages. It needs the
optional extra `web` (Flask):

```
uv tool install --editable '.[web]'      # or: uv tool install 'wckb[web]', pip install flask
```

## Running it

```
kb web                    # the store of the store context, on http://localhost:7700/
kb --context home web     # another store
kb web --port 0 --open    # any free port, opened in your browser
```

It prints the address to open, which carries a **token** once:

```
kb web for the store home (/home/ann/kb): http://localhost:7700/?token=Kx3...
```

Your browser keeps the token (a cookie) and drops it from the address, so
bookmarks work until kb web is restarted, when a new token is made. To keep
one token, give it as a secret spec: `kb web --token file:~/.config/kb/web-token`
(a file of mode 0600, see `kb secret test`).

kb web serves the store read-only. Adding a page starts `kb add` in the
background, as the browser add-on does; *Jobs* shows how it went.

## Pages

| page | what |
|---|---|
| Home (`/`) | a search box, what was added lately, kinds and subjects, a box to add a URL |
| Search (`/search?q=...`) | by words, by meaning (needs embeddings: [search](search.md)), or both |
| Browse (`/browse`) | items newest first, narrowed by kind, subject (step down the tree) and tag |
| An item (`/item/ID`) | title, summary, facts, its text (a note's, a topic's: item IDs in it are links), its links both ways, its content files, *Similar knowledge*, its JSON |
| A file (`/item/ID/files/NAME/FILE`) | a rendition's content (`?download=1` to save it). A web page finds what it loads beside it; content kept only on the web is a redirect there |
| Similar (`/item/ID/similar`, `/similar?url=...`) | items like it: by meaning, else by words ([search](search.md)) |
| Artifacts, Add, Jobs | technotes and demos; add a web page (spider, mirror, a source); the adds and how they went |

## From another computer

Over TCP, kb web listens on this computer only. To read a store on another
computer, run it there on a **Unix socket**, which only you can connect to
(no token needed), and forward it:

```
lab$  kb web --socket                     # $XDG_RUNTIME_DIR/kb/web.sock
here$ ssh -N -L 7700:/run/user/1000/kb/web.sock lab
here$ firefox http://localhost:7700/
```

Or let it listen on the network (`--host 0.0.0.0`, a token always wanted;
the traffic is not encrypted, so put it behind a proxy with TLS, and give
the proxy's name with `--allow-host NAME`).

## From the browser add-on, with no port

The wckb-connector add-on ([browser](browser.md)) shows kb web's pages
without kb web running and without any port: its *Open kb* (right-click the
toolbar button) and *Show similar knowledge* open a page of the add-on that
asks kb for each page through its native host, over whatever route it uses
(this computer, SSH ...). Only the add-on can reach kb that way. To use a
running kb web instead, set *kb web's address* in the add-on's settings.

In that viewer, a web page kept in the store is shown in a frame without
its scripts; PDFs and images are shown as they are.

## Safety

- On TCP: a token, a check of the Host header (`--allow-host` for other
  names), and a check on every form (CSRF). `--no-token` is allowed on
  127.0.0.1 only, and then anyone on this computer can read the store.
- What is served from the store (pages added from the web, HTML artifacts)
  runs sandboxed: it cannot act as kb web.
- kb web never writes the store itself.

## Extending it

Pages are Flask blueprints (`kb.web.BLUEPRINTS`), templates extend
`base.html`, and `kb.web.nav()` adds a page to the navigation bar; see
`src/kb/web/__init__.py` and [decision 0007](../decisions/0007-web-ui.md).
