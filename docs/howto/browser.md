# The browser: add pages from Firefox

The Firefox add-on **wckb-connector** adds the page you are on to a store,
and its toolbar button shows whether the page is in the store already. It
talks to kb by Firefox's native messaging: Firefox starts kb's *native
host*, which answers on this computer or relays to kb on another one over
SSH. Why it is built this way: [decision 0006](../decisions/0006-browser-connector.md).

## What it does

| | |
|---|---|
| toolbar button | blue `+`: not in the store; green ✓: in it (hover: *Show similar knowledge*, and the item); pale ✓: within a web document in it; amber: being added; grey, struck through: kb not reachable (hover for why) |
| clicking it | on a page not in the store: adds it, as the add-on's settings say: just the page, or with `--spider`, `--mirror`, or both. On a page in the store: opens a tab of *similar knowledge* (below) |
| right-click on a page (or the button) | *This page: add*, *... with the pages it links to (spider)*, *... with the files it loads (mirror)*, *... spider and mirror*, *Show similar knowledge* |
| right-click on the button | also *Open kb*: the store's [web pages](web.md) (search, browse, items, adding) |
| right-click on a link | the same, for the linked page |

An add runs `kb add URL` (with `--via wckb-connector`) in the background,
and a notification says when it is done, with the item's ID, or why it
failed. Spidering a manual of a hundred pages takes minutes; you can browse
on.

A page is in the store when an item has its address, or names the same
thing: an arXiv abstract page (`arxiv.org/abs/ID`) is found by the paper's
arXiv ID, though kb keeps the PDF; a `doi.org` address by its DOI.

## Similar knowledge

On a page that is in the store, the button opens a tab listing the store's
items most like it (kb web's similar page, as `kb item similar ID`), each
with its title, a link to it on the web when it has an address, type,
date, creators, ID and summary, best first. Like *Open kb*, it is shown by
the add-on itself, which asks kb for kb web's pages through its native host:
kb web need not run, and no port is opened. To use a running `kb web`
instead, set *kb web's address* in the settings. They are found *by meaning*: the item's own vectors
(of its title and summary, and of each chunk of its text) are the query,
compared with those of every other item. This needs embeddings:

```
kb config set embed '{"url": "http://127.0.0.1:8080", "model": "nomic-embed-text-v1.5"}'   # an OpenAI-compatible service
kb store embed                      # vectors of what is in the store; again after adding a lot
```

The page's own item is embedded when you ask, if it has not been. Without
an embedding service (and no vectors of the store's texts), the list is
*by words* (the item's title and summary searched as text), and the tab
says so; it also says when only some of the store's texts have vectors.
See [search](search.md).

## Settings (in the add-on)

Firefox: Add-ons and themes, wckb-connector, Options (or right-click the
button, *kb settings…*).

- **Store context**: the store pages go to, by its context name (as
  `KB_CONTEXT`). The browser has no working directory, so the name must be
  one kb finds without one: `context.NAME.location` in
  `~/.config/kb/config.toml` on the computer kb runs on, or a store in
  `~/.local/share/kb/contexts/NAME`:

  ```toml
  [context.home]
  location = "~/kb"
  ```

- **Source** (optional): where copies are kept (`kb add --target`): a
  source item (`src-…`; the list offers the store's sources) or a directory.
  Pages go under `HOST/PATH` in it, and a source takes them in (`datalad
  save`, `git commit`). A mirror needs one.
- **Clicking the toolbar button**: add the page; with spider; with mirror;
  with both.
- **Type of a page** (`other`) and **of a web document** (`manual`): the
  doctype kb records. The page's own author (its `author` meta tag) is the
  creator; when it names none, the site's name or host is. Both are
  defaults (`kb add --default`): what kb finds in the page wins.
- **At most this many pages when spidering** (200).
- **Show whether each page is in the store**: kb is asked about the address
  of each web page you visit. Turn it off to ask only when adding.

*Test the connection* says which kb answered, where the store is, and where
the source is.

## Install: the store on this computer

```
kb browser install
```

This writes the native host (a script running this kb, and Firefox's
manifest for it), and puts the add-on in your default Firefox profile
(`--profile NAME` for another; `kb browser status` lists them). Restart
Firefox; it asks whether to enable wckb-connector. Then set the store
context in its settings.

To install the add-on from Firefox instead, set up kb's side only and give
Firefox the add-on file:

```
kb browser install --no-addon
kb browser pack --open             # Firefox asks whether to install it
kb browser pack -o ~/Downloads/    # or: Add-ons and themes, the gear, Install Add-on From File
```

### Signing

Firefox (release and beta) installs only add-ons Mozilla has signed. Until
wckb ships a signed add-on:

- **Try it** in any Firefox, until it restarts: `about:debugging`, This
  Firefox, Load Temporary Add-on, and choose the `manifest.json` that
  `kb browser status` shows (the add-on's files).
- **Keep it** in Firefox Developer Edition, Nightly or ESR: set
  `xpinstall.signatures.required` to false in `about:config`, then install
  as above.
- **Sign it** (maintainers, once per version) with Mozilla's
  [web-ext](https://extensionworkshop.com/documentation/develop/web-ext-command-reference/#web-ext-sign)
  and an addons.mozilla.org API key, as an unlisted add-on, then install
  the signed file:

  ```
  WEB_EXT_API_KEY=... WEB_EXT_API_SECRET=... npx web-ext sign --channel unlisted \
      --source-dir "$(kb browser status --json --no-test | jq -r .addon.files)" --artifacts-dir /tmp/wckb-signed
  kb browser install --xpi /tmp/wckb-signed/*.xpi
  ```

## Install: the store on another computer

kb must be installed on both computers (here it runs the native host,
there it does the work). Choose a route.

**SSH login** (simplest): the native host runs `ssh HOST kb browser serve
--stdio` when the add-on first asks something, and keeps it open.

```
kb browser install --route ssh://me@lab.example.org
kb browser install --route ssh://me@lab.example.org --remote-kb '~/.local/bin/kb'   # kb not on ssh's PATH there
```

The login must not ask anything: Firefox has no terminal. Use a key with
an agent (`ssh me@lab.example.org true` must work without typing). To make
each new connection quick, share one: `--ssh-option -oControlMaster=auto
--ssh-option -oControlPath=~/.ssh/cm-%C --ssh-option -oControlPersist=10m`.

**SSH port forwarding**: run the server there, forward its socket here.

```
lab$  kb browser serve                       # a Unix socket only you may use: $XDG_RUNTIME_DIR/kb/browser.sock
here$ ssh -N -L /run/user/1000/kb-lab.sock:/run/user/1000/kb/browser.sock me@lab.example.org
here$ kb browser install --route unix:/run/user/1000/kb-lab.sock
```

Or by TCP, which needs a token (other users of either computer can reach a
forwarded port):

```
lab$  kb browser serve --listen 127.0.0.1:7766    # makes ~/.config/kb/browser-token the first time
here$ scp me@lab.example.org:.config/kb/browser-token ~/.config/kb/browser-token-lab && chmod 600 ~/.config/kb/browser-token-lab
here$ ssh -N -L 7766:127.0.0.1:7766 me@lab.example.org
here$ kb browser install --route tcp://127.0.0.1:7766 --token file:~/.config/kb/browser-token-lab
```

Keep the server and the forward running as you like (a systemd user unit,
`autossh`). Store contexts, sources and paths are those of the remote
computer: its `context.NAME.location`, its source clones.

## Checking

```
kb browser status                                   # host, manifest, route (tried), the add-on in each profile
kb browser status --context home --url https://example.org/guide/   # and what the store holds for a URL
```

Errors the add-on shows (hover over a struck-through button):

| it says | do |
|---|---|
| kb's side is not set up here | `kb browser install` (or `--no-addon`) |
| no store context | set one in the add-on's settings |
| no store for the context NAME | add `context.NAME.location` to `~/.config/kb/config.toml` (on the computer kb runs on) |
| lost the connection to kb at ssh://...: Permission denied | make the SSH login work without typing |
| cannot reach kb at unix:... | start `kb browser serve` there, and the `ssh -L` forward |

kb's side logs to `~/.cache/kb/logs/` (on the computer it runs on); what
each add did is in `~/.cache/wckb/browser/jobs/` there (`ID.err`).
Firefox's own messages about the add-on are in its Browser Console
(Ctrl+Shift+J).

## Removing

```
kb browser uninstall                 # the native host, its manifest, and the add-on kb put in the profile
```

Supported: Firefox on Linux, the BSDs and macOS. Not yet: Windows,
Chromium browsers, Firefox from Flatpak (it can't start programs outside
its sandbox), and pages behind a login (kb fetches the page itself); see
[questions](../questions.md) F5–F8.
