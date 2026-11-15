# 0006. The browser connector: native messaging, relayed along a route

- **Status:** accepted 2026-11-15.
- **Settles:** how a Firefox add-on (wckb-connector) reaches kb, on this
  computer or on another one, and how it is installed. Raises questions
  F5–F8.

## The need

From the browser, a person wants to add the page they are on to a store
(`kb add URL`, optionally `--spider` and/or `--mirror`, into a source),
with one click or from a menu, and to see from the toolbar button whether
the page is in the store already. The store may be on the computer that
runs the browser, or on another one reached by SSH (a login, or a
forwarded port).

## Options considered

| mechanism | for | against |
|---|---|---|
| **native messaging** (Firefox starts a program named in a manifest; JSON on its stdin/stdout) | no daemon, no open port, no token: Firefox lets only the add-on named in the manifest start the host; works with any kb install | a manifest per browser; Flatpak Firefox can't start programs outside its sandbox; a Snap one needs the desktop portal |
| a local HTTP server (`kb serve`) the add-on calls with `fetch` | works from sandboxed browsers; one server for several browsers | a daemon to keep running; any web page can reach `localhost` too, so it needs a token, `Origin` checks and care against DNS rebinding; the token lives in the add-on |
| a WebSocket daemon | events pushed to the add-on | as above, and more code |

Native messaging wins: it asks nothing of the person beyond `kb browser
install`, opens nothing to other programs, and the host can be a relay.

## Decisions

1. **Native messaging, to `kb browser host`.** The add-on
   (ID `wckb-connector@wckb`) connects to the native host
   `wckb_connector`. Its manifest (`~/.mozilla/native-messaging-hosts/`;
   on macOS `~/Library/Application Support/Mozilla/NativeMessagingHosts/`)
   names a script kb writes, which runs this Python's kb, so it works
   whatever `PATH` the desktop gives Firefox.

2. **The host answers here or relays along a *route*.** The route is in
   `browser.toml` beside the user's `config.toml`:

   | route | the host | the remote side |
   |---|---|---|
   | `local` | answers in-process | — |
   | `ssh://[USER@]HOST[:PORT]` | runs `ssh -T -o BatchMode=yes HOST 'kb browser serve --stdio'` once and relays | nothing to run; the login must not ask anything (keys, an agent; ControlMaster helps) |
   | `unix:PATH` | connects to a socket (an `ssh -L` forward) | `kb browser serve` on a Unix socket, mode 0600 |
   | `tcp://HOST:PORT` | connects, sends a token first | `kb browser serve --listen 127.0.0.1:PORT`, with a token (other local users can reach a TCP port) |

   The add-on never knows which: it always speaks to the native host. SSH
   failures come back as one-line errors ("Permission denied (publickey)").

3. **One protocol, JSON objects.** Requests `{"id", "op", ...}` (`hello`,
   `contexts`, `info`, `lookup`, `add`, `jobs`, `similar`), replies
   `{"id", "ok", "result"|"error"}`, and events (`{"event": "job"}`) when
   an add ends. Native framing (a 32-bit length) between Firefox and the
   host, JSON lines between the host and a remote kb, so the remote side
   doesn't depend on the local byte order.

4. **Requests name the store; kb keeps no state about it.** Every request
   carries the store context and the source. The add-on stores them as a
   list of *profiles* (a name, a context, a source) of which it uses the
   first; switching between several later is a change to the add-on only.

5. **Contexts by name, never from a directory.** The browser has no
   working directory, so a context is resolved as from `/`:
   `context.NAME.location` in the user's config, else
   `$XDG_DATA_HOME/kb/contexts/NAME`. `git-directory` and
   `current-directory` are refused. The host drops `KB_ROOT`,
   `KB_CONTEXT` and `KB_COAUTHOR` from its environment.

6. **Adds are jobs.** An add runs `kb add ... --via wckb-connector` as a
   detached process, its output and exit status in files under
   `~/.cache/wckb/browser/jobs/`. A spider of 200 pages outlives the
   add-on's background page (Firefox stops idle ones) and the host. The
   session that started a job sends an event when it ends; the add-on also
   polls (`jobs`) on an alarm, and a lookup of a URL being added says
   `adding`.

7. **Lookups are SQL on the query tables.** A URL is `added` when a
   current item has it as an `identifiers.url` or as a rendition's `url`
   location (fragment dropped, trailing slash either way), or an
   identifier the URL names (`metadata.url_identifiers`: an arXiv abstract
   page's paper, whose PDF is what kb keeps; a DOI), and `covered`
   when it is within the scope of a web document read page by page. The
   store is opened read-only for each request.

8. **What goes where in a source.** With a source (an `src-…` item, or a
   directory), copies are laid out as the web is: `HOST/PATH`, a spider's
   pages under the directory of its scope. A *mirror* alone is a mirror
   of one page (`--spider --max-pages 1 --mirror`): the page as served
   and the files it loads. A mirror needs a source.

9. **What the browser knows is a default, not a fact.** Documents need a
   doctype and creators. The add-on sends a doctype (its settings: `other`
   for a page, `manual` for a web document) and, as creators, the page's
   author or site name (else the host); kb takes them as
   `kb add --default`, so what kb finds in the page itself wins.

10. **Installing.** `kb browser install` writes the route, the host and its
    manifest, and puts the add-on (`kb browser pack`, or a given `--xpi`)
    in a Firefox profile's `extensions/`, where Firefox finds it at its
    next start and asks to enable it. From the browser: open the `.xpi`
    (`kb browser pack --open`), with `kb browser install --no-addon` for
    kb's side. Firefox release and beta install only add-ons signed by
    Mozilla; until wckb signs its releases (`web-ext sign --channel
    unlisted`, once per version), an unsigned add-on is tried with
    about:debugging (for a session) or kept in Developer Edition, Nightly
    or ESR with `xpinstall.signatures.required` false.

11. **On a page in the store, the button shows similar knowledge**
    (added 2026-11-15, from first use): a tab (`similar.html`, an add-on
    page) listing the store's items nearest in meaning (`similar`, as
    `kb item similar`), by the item's own vectors, else by words. The tab
    asks kb through the background page, like the settings page.

## Not done

Windows (the manifest goes in the registry), Chromium browsers (another
manifest directory and `allowed_origins`), sandboxed Firefox (Flatpak),
pages behind a login (the browser has them; kb fetches again and fails),
and switching between profiles in the add-on: questions F5–F8.
