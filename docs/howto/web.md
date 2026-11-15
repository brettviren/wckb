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
| An item (`/item/ID`) | title, summary, facts, its text (a note's, a topic's: item IDs in it are links), its content files, *Similar knowledge*, its JSON, and its *associations* (below) |
| A source (`/item/SRC`) | also its files as a tree, and what its repository says: for a DataLad dataset its ID, branch, version, siblings, subdatasets, tags and history, and how to clone it and get content |
| A source's files (`/item/SRC/tree/PATH`) | a directory: each file's size, whether it is annexed and its content here (DataLad), the items that use it; a file: its annex key, where its content is (`git annex whereis`), its changes, the items that use it |
| Getting content (`get`) | a file of a DataLad dataset whose content is not here has a *get* button: in a listing it runs `datalad get` and the listing shows it coming; opening the file (or *Get it and open it*) runs it and opens the file when it has come |
| A file (`/item/ID/files/NAME/FILE`) | a rendition's content (`?download=1` to save it). A web page finds what it loads beside it; content kept only on the web is a redirect there |
| Similar (`/item/ID/similar`, `/similar?url=...`) | items like it: by meaning, else by words ([search](search.md)) |
| Artifacts, Add, Jobs | technotes and demos; add a web page (spider, mirror, a source); the adds and how they went |

## Associations

Every item's page ends with what it is linked to, both ways, grouped by how
each reads from its side:

- **from this item**: its typed links (supports, part-of ...), what it
  corrects or withdraws, its evidence, what it was built from, its source,
  and its people (recorded by, created by, asserted by, with);
- **to this item**: the same seen from the other end (supported by, has
  part, corrected by, used to build, source of ...), and for a person, what
  they recorded, created and asserted.

People are matched to person items by ID, name or a handle; a name with no
person item is shown as it is. A long group shows its first 25 and a link
to all of them.

## Source trees and mirrors

A source's files are served from one place, `/item/SRC/raw/PATH` (a
directory: its `index.html`), so a page in them finds what it loads by
relative links. A site copied as the web is laid out (`HOST/PATH`, as
`kb add --spider --mirror` and the browser add-on make it) often refers to
its own root (`/_static/style.css`) or to itself by full address; kb web
points those links into the tree as it serves each page and style sheet,
so styles, scripts and images load. The files themselves stay as they were
received. An item whose file is in a source's tree opens there, among its
neighbours.

Pages served from the store run sandboxed, in an origin of their own, so
the browser does not give them kb web's token. Their links are therefore
*capability URLs*, `/cap/SIG/item/SRC/raw/...`: the signature grants
reading that one tree, and nothing else. Like the token, they last as long
as kb web's token (a new one each run, unless `--token` gives it).

## Getting content of DataLad datasets

A file of a DataLad dataset whose content is not on this machine is listed
as *not here*, with a **get** button: it runs `datalad get` on that file in
the background, and the listing refreshes itself until the content has come
(*here*). Following the file's link instead shows that its content is not
here, with **Get it and open it**: the page then waits for the get and opens
the file when it has come. A get that failed says why, and can be tried
again. Gets are jobs, like adds: *Jobs* lists them. They write only to the
dataset's clone, never to the store.

## Light and dark

The ◐ ☀ ☾ switch in the header picks the colour theme: automatic (the
browser's preference), light or dark. Your choice is kept in a cookie;
`kb web --theme dark` sets the default for those who have not chosen. The
add-on's viewer keeps its own choice.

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
its scripts, and without what it loads; PDFs and images are shown as they
are. For mirrored sites with their styles, use `kb web` itself.

## Safety

- On TCP: a token, a check of the Host header (`--allow-host` for other
  names), and a check on every form (CSRF). `--no-token` is allowed on
  127.0.0.1 only, and then anyone on this computer can read the store.
- What is served from the store (pages added from the web, HTML artifacts)
  runs sandboxed: it cannot act as kb web. It reaches only its own tree of
  files, by capability URLs, and only to read.
- kb web never writes the store itself. It writes only through jobs: `kb add`,
  and `datalad get` into a dataset's clone; each is started by a form
  (with its CSRF check), never by following a link.

## Extending it

Pages are Flask blueprints (`kb.web.BLUEPRINTS`), templates extend
`base.html`, and `kb.web.nav()` adds a page to the navigation bar; see
`src/kb/web/__init__.py` and [decision 0007](../decisions/0007-web-ui.md).
