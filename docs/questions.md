# Open questions

A living list of what still needs deciding. Each entry says what `kb` does
*today* (the default we live with until decided) and what is open. When a
question is settled, record the decision and move it to "Decided" at the
end, rather than deleting it.

Status:

- **open**: not discussed yet;
- **exploring**: being tried or discussed;
- **leaning**: a preferred answer, still to be confirmed;
- **decided**.

## S. The knowledge store (see decisions/0001, accepted)

**S8. Store contexts: details.** *(leaning)*
- Today: stores of contexts without a location go in
  `$XDG_DATA_HOME/kb/contexts/NAME` (the request said
  `$XDG_DATA_HOME/contexts/NAME`; `kb/` was added to keep kb's data in one
  place). Outside a git working tree, with no name given, a store found
  above names the context (else a home store such as `~/kb` would need
  `--context` everywhere). With `-C`, and no name given, the directory
  names the context.
- Open: should `[context.NAME]` hold settings other than `location`, laid
  over the store's when that context is used? Should `kb init` from a
  `git-directory` context default to `--scope project`? The user cache is
  still `~/.cache/wckb` (snapshots, clones) while logs go to
  `~/.cache/kb/logs`: should both be `~/.cache/kb`? `KB_CONFIG` is gone
  (use `-c`, or `XDG_CONFIG_HOME`).

**S11. Next for the content dataset and search.** *(open)*
- Bulk adds make one `datalad save` per file; should `kb add` of many files
  (and `kb doctor unextracted` over many items) save once?
- Should large content already recorded as `local` move into the content
  dataset (a doctor remedy, like `local-only` does for content stores)?
- OCR engines: the built-in `tesseract` and configured commands. Is an HTTP
  engine worth adding (an OpenAI-compatible vision endpoint, as llama.cpp
  and ollama serve), or is a command wrapping it enough? Scanned PDF pages
  are read only by the PyMuPDF transform (not by `pdftotext`).
- Captions for images that have no text (a vision model), as a separate
  transform?

**S2. Who writes a group store?** *(open)*
- A maintainer, a CI job applying accepted bundles, or a small service? How
  is the read-only snapshot published (EOS, web)?

**S3. Signed bundles?** *(open)*
- minisign or ssh signatures, so an inbox can verify the sender.

**S5. `datalad run` vs our provenance.** *(open; DataLad sources are done, see decisions/0003)*
- Can it replace view manifests and transform provenance, or should it
  complement them?

**S6. Growth.** *(open)*
- Blobs and events are never deleted (by design). At what size does a store
  need compaction: archiving old events, moving large blobs to a content
  store or the content dataset? `kb check --deep` cost grows with blob
  volume.

**S7. Snapshot publishing.** *(open)*
- Who publishes a group store's read-only snapshot (`kb store snapshot`), where
  (EOS, a web server), and how often (on every accepted bundle, nightly)?

## V. Files, versions and sources (see decisions/0002)

**V1. Does Indico version attachments?** *(open; to verify)*
- Believed: Indico keeps earlier files of an attachment internally when one
  is replaced, but neither the UI nor the HTTP API exposes them.
- To check against our Indico instance and its source. If the history is
  reachable, an `indico` source could offer `native` versions; if not, it
  is `none`, and `keep = auto` is what preserves history.
- Also: is a "material" a folder (a file set) or one attachment (a file)?
- Seen (2026-10-31, indico.bnl.gov and indico.fnal.gov): the export API
  gives each file attachment's `size`, `checksum` (MD5, which matched the
  downloaded bytes) and `modified_dt`, and a re-upload keeps the
  attachment's ID and download URL. No history is exposed. So history must
  be kept by whoever watches: git-annex-remote-indico (DS2) records each
  re-ingest as a new key at the same path, i.e. a commit.

**V2. DocDB access.** *(answered 2026-12-02; follow-ups in DS7)*
- DocDB documents have versions, each with its own file set
  (`ShowDocument?docid=N&version=V`).
- Answered: DocDB's `ShowDocument` and `Search` answer in XML with
  `outformat=xml` (DocDB's `XMLOutput.pm`): a version's full record, and a
  search's documents each with its latest version and that version's
  date. Only the tree of topics is HTML (`ListTopics`). Files have no
  checksum or size there. Authentication is whatever the site puts in
  front: at docs.dunescience.org `cgi-bin/sso` is mod_auth_mellon with
  Fermilab's identity provider (SAML; a chooser, then a services username
  and password), behind Cloudflare. git-annex-remote-docdb does that walk,
  with the password from git config (`docdb.passwordcommand`, pass style),
  not `kb.secrets`.
- Versioning: kb items follow DocDB versions by supersession (DS7); as an
  asset source it would be `native`, with labels the version numbers
  (not built).

**V3. What is "latest"?** *(exploring)*
- Today: the last version *registered*. With labels from several sources
  (DocDB 7, a directory `2026-10-28`, Indico observed later), registration
  order may not be the real order.
- Options: an explicit order field; dates per version (`date`); per-asset
  ordering rules.

**V4. More generous matching.** *(open)*
- Today: content only (exact paths or content multiset).
- Some sources can list names and sizes cheaply, but content only by
  download (Indico, DocDB, large remote files). Should a scan accept
  "probably the same" (names and sizes match) as a provisional sighting,
  confirmed by hash later?

**V5. Partial file sets.** *(open)*
- A source may hold only some files of a version (Indico has the PDF; the
  directory also has the PPTX source).
- Should resolution assemble a version from several sources file by file
  (every file verified against the manifest)? That is natural with
  manifests, but the procedure gets more complex.

**V6. Hashing cost.** *(exploring)*
- Today: a per-user cache keyed by (path, size, mtime) means each file is
  hashed once.
- Large trees on EOS still mean a first full read. DataLad's annex keys
  carry hashes for free when the dataset uses `SHA256E` keys (DataLad's
  default is `MD5E`: then kb fetches and hashes once); for plain trees, should kb trust size and mtime for
  "known" status between full checks?

**V7. Label collisions across sources.** *(open)*
- Two versioned sources may both call different content `v2`. Today the
  first registered wins; the other is reported as a conflict.
- Should bindings namespace their labels (`docdb:7`), with explicit
  aliases?

**V8. Citing one file of a set.** *(leaning)*
- Today: a rendition location names an asset, a version and a path within
  the set. Should observations and topics be able to cite an asset version
  directly as evidence (`as-…@v2`), rather than going through a document
  item?

**V9. DataLad mapping.** *(partly decided: decisions/0003)*
- Done: tags are native versions; files and annex keys are listed from git
  without fetching; many assets may bind to one dataset (each binding
  names a path).
- Open: commits or branch heads as versions too? Subdatasets (a binding
  path crossing into a subdataset is not followed yet)? Should kb offer
  to make datasets use `SHA256E` keys so hashes are free?

**V10. Kept content.** *(open)*
- `keep = auto` copies versions from unversioned sources into the store (or
  its content store). Over time that is a store of old slides. Is there a
  retention rule (keep only versions some item cites)? Blobs are never
  deleted today (S6).

**V11. Version granularity.** *(open)*
- A version is the whole file set. DocDB and Indico change individual
  files. Is a per-file history inside a set (file-level versions) worth
  having, or is set-level enough, with manifests showing what changed?

## A. Group setup and infrastructure

**A1. Where do the content store (cas) and the publish store live?** *(open)*
- Today: content stores (`cas`) are paths in the store settings or `.kb/local.toml`; snapshots and publications are anywhere. Without a content store, large content goes to the store's content dataset, which can have siblings on EOS or a RIA store.
- Options: EOS, a group NFS area, or S3 via rclone.
- Affects CI (it must mount them) and laptops.

**A2. Does CI get an SSO service account?** *(open)*
- Indico and the elog sit behind SSO. Without an account, `kb rendition verify` and
  nightly world builds that fetch URLs only work on members' machines.

**A3. Person registry, or free-text names?** *(open)*
- Today: `created.by` and `asserted_by.who` accept a `per-…` ref or any
  string, and nothing checks them.
- A registry gives stable attribution across stores but needs upkeep.
- Could person items be pushed up from home stores, so each person
  maintains their own?

**A4. Who approves topic revisions?** *(open)*
- Today: any merge reviewer.
- Alternative: topics name an owner whose approval is needed, enforced by
  CODEOWNERS rather than `kb`.

## B. Federation

**B3. Should the same ID be kept across stores?** *(leaning: yes)*
- Today: copies keep their ID, and `origin` records the sender, the path of
  stores and the set. `origin` is excluded from the digest.
- Arrival along several paths is reconciled (B15).

**B4. What should happen upstream when a pushed item is superseded at the source?** *(open)*
- Today: the correction becomes a top candidate ("corrects X, which was
  pushed"). Pushing it supersedes X in the parent too, provided X is there.
- Open: should this be automatic under `auto` autonomy? Should the parent
  be told when the source *retracts* without pushing?

**B5. Pulling down.** *(exploring)*
- Today: `kb pull` exists, and an up edge pulls `all` by default, so
  `kb pull --from home` in a project copies all of home that is new or
  changed. That follows "downward flow is accepted", but it may be heavy for
  project stores. Should `kb init --scope project --up` set `pull = none`
  (read live with `--reach` instead), or `select`?

**B7. Access relabeling on push.** *(exploring)*
- Today: an item more restricted than the target is refused, unless
  `--access` (a human decision) or a neighbor's `relabel` setting allows it.
- Should relabeling need a second confirmation, or a recorded reason?
  Should `private` ever be relabeled by an agent, even with `ask` approval?

**B8. Which neighbors get searched by default?** *(open)*
- Today: only the local store, unless `--reach` or `--in` is given. The
  `kb-routine` instructions tell Claude to widen the reach when the local
  store is thin.
- Should each store set a default reach? How should results from different
  stores be weighted?

**B9. How are neighbors discovered?** *(open)*
- Today: declared explicitly, with user-wide neighbors in `config.toml`.
- Should `kb` offer group stores from a registry (a well-known group store
  listing its member and child stores)?

**B10. Garbage and divergence.** *(open)*
- Pushed copies in a parent can be curated, superseded or retracted there.
  Should the source learn about that, for example a `kb edge news`
  that reads what happened upstream to records it pushed?

**B11. Did we read "a down edge accepts all" the right way?** *(open)*
- There are two readings:
  - (a) knowledge flowing *downward* (broad to narrow) is accepted
    wholesale, so a down edge pushes `all` and an up edge pulls `all`;
  - (b) the broader store *accepts* all that a narrower one sends, so the
    selection happens only at the sender.
- Implemented: (a) for the push/pull forms, plus `accept = direct` on
  up/down edges, which also gives (b): what a narrower store pushes lands
  without review unless the edge says `land = inbox|pr`.
- To confirm with the group.

**B12. Peer defaults.** *(open)*
- Today: `select` both ways, with pulled items landing in the inbox for review.
  A deliberately conservative placeholder.

**B13. Believability beyond `prefer`.** *(open)*
- An up store can be "more or less believable". Today that's expressed as
  `pull` (all, select, none), `accept` (direct, review) and `prefer` (ours,
  theirs).
- Should an edge also *downgrade* what arrives, e.g. land items from a less
  trusted store as `unverified` whatever their status? That would be a
  mutable-field rewrite on arrival.

**B14. Conflicts.** *(exploring)*
- Today: any conflicting item refuses the whole transfer (atomic), with the
  reasons reported.
- Wanted: a resolution workflow. Options include `--skip-conflicts`, a
  quarantine area (`.kb/conflicts/`), or `kb conflicts` showing both sides
  side by side, and recording the resolution as an item.

**B15. Reconciling mutable fields without clocks.** *(exploring)*
- Today: lists are united. Single values take the incoming value only from
  the same sender as before, or when the edge prefers theirs; otherwise
  ours is kept and the difference noted.
- There is no notion of "newer". A per-item revision counter bumped by
  `kb item set` would give a partial order, but concurrent edits remain genuine
  conflicts.

**B16. Knowledge-set proliferation.** *(open)*
- Every push or pull makes a set (`subject kb/transfer`, `purpose
  transfer`), stored in the sender, or in the receiver for pulls. They're
  hidden from candidates but listed by `kb ls`.
- Should `kb ls` hide them by default, or should transfer sets live in a
  separate area?

**B17. Deep transfers across stores.** *(open)*
- A deep expansion stops at records the sender doesn't have, which are then
  reported as dangling at the receiver. Should one transfer be able to pull
  missing pieces from third stores (a multi-source deep transfer), or is
  `kb pull` afterwards enough?

**B18. Scale of "all".** *(open)*
- `all` compares every current item of both stores. That's fine for
  thousands of items. A digest index in the ledger would make it
  incremental.

**B19. Twins.** *(exploring)*
- Today: twins are copies of one store (same id). `kb sync` moves new and
  changed items both ways, and the later change wins per item.
- Open: is per-item last-writer-wins enough, or do we need field-level
  merges with real clocks (B15)? And how do twins on machines that can't
  see each other meet: through a snapshot plus bundles, or an exchange
  repository?

## C. Policy

**C1. Who writes policy, and how is it reviewed?** *(open)*
- Today: anyone can draft. Releasing needs a human, or `policy` autonomy
  set to `auto`. Released versions are frozen, and group policies change
  through reviewed bundles (inbox or pull request) into the group store.
- Open: a policy owner role? Required reviewers for policies in a group
  store?

**C2. How should policies be evaluated?** *(open)*
- We have no way to tell whether a policy change made Claude behave better.
- Ideas:
  - a small set of scripted scenarios (prompts plus a fixture store) run
    against two policy versions, comparing the items filed, the
    candidates proposed and the tokens used;
  - `claude plugin eval` may fit.

**C3. Settings-type policies.** *(open)*
- Reserved in the schema. Should autonomy presets ("cautious", "trusting")
  be named, versioned policies that a store selects, instead of hand-edited
  `[autonomy]`?

**C4. Policy precedence and conflicts.** *(exploring)*
- Today: the nearest source wins per name: here, then reachable stores,
  then builtin.
- Open: should a group be able to *require* a policy in member stores
  ("must use group-review@≥2")? How should conflicting instructions from
  two up-neighbors be handled?

**C5. Enacting into `~/.claude`.** *(open)*
- Today: `--target user` writes the user-wide CLAUDE.md, skills and hooks.
  That affects every Claude session.
- Should the home store enact there by default? How should it combine with
  project-level enactment (both blocks get loaded, so duplication costs
  context)?

**C6. Distribution as a Claude Code plugin.** *(open)*
- Today: kb writes files directly.
- A plugin marketplace would give updates through Claude Code itself, but
  splits versioning between two systems.

**C7. Policy text quality and size.** *(exploring)*
- Today the enacted block is about 120 lines with the defaults. How much
  can be moved into skills, which cost nothing until used, without losing
  the "as a matter of course" behavior?

**C8. Should git hooks be policy elements?** *(open)*
- Agent hooks are policy (named, versioned, enacted). Git hooks now guard
  exchange repositories and are installed by `kb exchange hooks` or
  `kb exchange init`. They are not versioned with policy. Unify?

## D. LLM behavior and autonomy

**D1. How should routine consult-and-file be triggered?** *(exploring)*
- Today there are three layers:
  - `kb-routine` instructions;
  - the recall hook (keyword search on every prompt; prints at most five
    lines, only when at least two keywords match);
  - the session hook.
- Open: is keyword recall precise enough, or should it use embeddings
  (slower; needs the model running)? Should a Stop hook nudge capture at
  the end of a task, or would that nag?

**D2. Capture granularity and noise.** *(open)*
- With `capture = auto`, how much is too much? Ideas:
  - a per-session cap;
  - a `session` tag plus a periodic digest;
  - letting lint flag low-value items (short summary, no subject, never
    consulted).

**D3. When should Claude start a promotion review itself?** *(open)*
- Today: `review = auto` lets it start one "at a natural milestone", a
  phrase the instructions leave to the model's judgment.
- Should `kb` track signals ("12 new items since the last review", "a
  pushed item was corrected") and surface them in the session hook,
  instead of relying on judgment?

**D4. Is agent detection by environment enough?** *(leaning: yes, as a guardrail)*
- `CLAUDECODE`, `AI_AGENT` and `KB_AGENT` are trusted. A model could unset
  them, so this is not security. Is the `--approved` audit trail sufficient
  for the group?

**D5. Graduated autonomy.** *(open)*
- Should autonomy be per kind or per subject ("auto-push observations and
  configs, ask for topics"), or tied to record status ("auto-push
  verified")?

**D6. kb calling an LLM (`kb llm`): what may it see and do?** *(exploring)*
- Today: `kb llm ask` answers by presearch plus read-only tools;
  `kb llm do` only proposes a script, checked step by step, with steps that
  withdraw, overwrite, decide or send knowledge commented out. Every item
  is visible to the model unless `llm.access` is set.
- Open: should `llm.access` default to something below `private` when the
  model is a cloud API (and to everything for a local server)? Should
  `kb llm do` ever run steps itself, under `capture` autonomy, for the
  append-only ones? Should proposals be kept (as a journal, or an item) so
  a later session sees what was planned? Is the table of commands to refuse
  or review (`proposals.REFUSED`, `REVIEW`) right, or should it live in
  policy, per store?

## E. Items and schema

**E1. Should hearsay become a status?** *(open)*
- Today `unverified` covers both "nobody checked" and "I heard it".

**E2. Topics across scopes.** *(open)*
- A home-level topic synthesizing several projects cites records that live
  in project stores. Since B6, references needn't resolve locally. Is a
  shallow transfer plus `kb pull` on demand the right pattern, or should
  such topics travel deep?

**E3. Making `kb` recognize that an item is used.** *(open)*
- Recording which records a session consulted, for ranking candidates and
  finding dead weight. This has privacy and effort costs.

## F. Tooling

**F1. An MCP server.** *(open)*
- Read-only `ls`, `search` and `context` (federated) and `candidates`. It
  would spare start-up cost and give structured results.

**F2. Should semantic recall run in the recall hook?** *(open)*
- See D1. It needs a running embedding service and must answer within the
  hook's timeout.

**F3. What should `kb doctor` learn next?** *(open; grows with user testing)*
- Problems seen in testing go here first, then become remedies in
  `doctor.py` ([howto/health](howto/health.md)).
- Already noticed: `kb item set ID status=verified` is accepted without
  evidence; only `kb check` (and so `kb doctor`) objects afterwards.
  Should `set` refuse it, as `new` does? Should doctor offer to set such
  items back to `unverified`?
- Should the SessionStart hook report the quick doctor findings, so an LLM
  can offer `kb doctor --fix` at the start of a session?
- Should a broken diagnosis (an exception in a remedy) be reported more
  loudly than as a finding?

**F4. Which metadata should `kb add` find next?** *(exploring)*
- Today (`kb.metadata`): arXiv (URL, identifier, or the stamp on a PDF's
  first page), a PDF's document information, a DOI on its first page, page
  shape for presentations, and an image's EXIF. A DOI is recorded but not
  looked up.
- Open: look DOIs up (doi.org content negotiation, Crossref)? INSPIRE-HEP
  for HEP papers (collaboration, report numbers)? Indico attachments added
  by URL (the event's title and date, through git-annex-remote-indico's
  `event.json`)? A title from a PDF's first page (largest font) when its
  document information has none? Should PyMuPDF become a dependency rather
  than the `pdf` extra? (It is in the development group, so tests use it.)

**F5. Several stores and sources from the browser.** *(open; decisions/0006)*
- The add-on keeps a list of *add-on profiles* (name, store context,
  source) and uses the first. Requests name the context and source, so kb
  needs no change to switch. How should switching look: a menu of profiles
  on the button, a profile per Firefox container, rules by site? Should
  each profile have its own route (a store here, another on a lab machine)?
  Use will tell.

**F6. Pages behind a login.** *(open)*
- The browser has the page (Indico, an SSO-protected wiki); kb fetches the
  URL again and gets the login page or a 401/403. The add-on could send the
  page's HTML (and what it loads?) to kb as `kb add --url URL FILE` does.
  How large may a message be (Firefox takes 4 GB from the add-on, but the
  SSH route carries it), and is the DOM as rendered the right original?

**F7. Distributing the add-on.** *(open)*
- Firefox release installs only Mozilla-signed add-ons. Sign each version
  as unlisted (`web-ext sign`) and ship the signed `.xpi` in kb's package,
  so `kb browser install` puts a signed one in place? List it on
  addons.mozilla.org (reviews, updates through Firefox)? Then the add-on's
  version and kb's protocol version must be checked against each other
  (`hello` says `protocol`).

**F8. Other browsers and platforms.** *(open)*
- Chromium browsers: the same native host with another manifest directory
  and `allowed_origins`; the add-on with small changes (MV3 service
  worker, `chrome.*`). Windows: the manifest's path goes in the registry.
  Firefox from Flatpak can't start programs outside its sandbox: a local
  HTTP server (decisions/0006, rejected for now) would be the way.

## W. The web UI (see decisions/0007)

**W1. What should kb web show next?** *(open)*
- Topics and notes rendered as Markdown (a Markdown library as a
  dependency of the extra), with their citations as links. Bundles in the
  inbox, with their reviews (rendering.md). Staleness and `kb lint`
  findings. A page of the item graph.

**W1b. Mirrors in the add-on's viewer.** *(open)*
- The viewer shows a web page in a frame with no scripts and nothing it
  loads (its address is the add-on's, not kb's). A service-worker-like
  proxy (Firefox's `webRequest` with `filterResponseData` on a fake host)
  could serve whole trees through the native host. Worth it, or is
  `kb web` over a socket enough?

**W2. Should kb web write?** *(open)*
- Today only through jobs (`kb add`). Editing tags and summaries, linking,
  recording a review, accepting a bundle: each would need the autonomy
  rules (who is the user? the person at the browser, never an agent) and
  an event naming kb web as the tool.

**W3. Several stores and neighbors.** *(open)*
- kb web serves one store. Search with `--reach`, a store switcher, and
  pages of neighbors' items (read-only) would follow the add-on's profiles
  (F5).

**W4. Serving a group.** *(open)*
- On a network address kb web has one token for everyone. A group's
  read-only snapshot served to its members would want accounts (or a
  proxy's single sign-on), and access levels per item (`access`).

## G. Git, forges and secrets

**G2. API tokens vs git credentials.** *(open)*
- Pull requests use an API token, while `git push` uses SSH keys or a
  credential helper. Should `kb` offer to configure a git credential helper
  from the same secret spec, for HTTPS remotes?

**G3. Gogs.** *(open)*
- No pull-request API. Is anyone on Gogs? If so, `land = pr` would push the
  branch and print the web URL for opening the pull request by hand.

**G4. More secret sources.** *(open)*
- Command specs cover most stores: `pass`, `gopass`, `secret-tool` and
  `op read` all print the secret. Native resolvers (keyring, Vault) plug into
  `secrets.RESOLVERS` when needed.

**G5. Secrets in CI.** *(open)*
- CI gets tokens from its own secret variables (the `env:` spec). Document a
  minimal-scope bot token per store.

**G6. Merge locally or through the API?** *(open)*
- `kb forge pr merge` merges on the forge. For stores without a forge, a
  accepting from the inbox (B20) is the equivalent.

## R. Rendering and review (see rendering.md)

**R1. Web front end.** *(open)*
- Flask (simple, ubiquitous) or FastAPI plus htmx? Static HTML export first
  (reviewable by email) or a server first?

**R2. Authentication for web review.** *(open)*
- A reverse proxy with the lab's SSO in front of a small kb server. Who
  hosts it?

**R3. Thumbnails and figures.** *(open)*
- Slide thumbnails as derived renditions (`pdftoppm`). How many pages, and
  what resolution? Kept in the store (small) or the content store?

**R4. What does each kind need in a render?** *(open; needs the group's input)*
- [rendering.md](rendering.md) proposes a table per kind. Which of it
  matters for real review decisions?

**R5. Structured LLM reviews.** *(open)*
- Beyond prose: per-item verdicts and suspected duplicates as JSON, for a
  web review page to display and sort.

**R6. TUI.** *(open)*
- Textual-based tree and item panes. Worth it alongside a web view?

## DS. Data sources (see decisions/0001 §13)

**DS0. Two source interfaces.** *(exploring)*
- Rendition locations (`kb.locations`: db, cas, url, local, asset, datalad,
  source) resolve one file by hash.
- Asset sources (`kb.assets`: kb, fs, url, datalad; planned indico, docdb; DocDB documents are
  items through the `docdb` source type, DS7)
  enumerate versions of files and file sets.
- DataLad is both (decisions/0003): a `datalad` location for one committed
  file (by annex key), an asset source for versioned material. Should
  other new sources be asset sources only, reached through the `asset`
  location?

**DS1. DataLad as a source.** *(decided: decisions/0003; follow-ups open)*
- Decided: source items, clones by dataset ID, source directories,
  `datalad` locations and asset source. DataLad is a dependency since
  2026-11-01 (it was an optional extra).
- Open:
  - `datalad run` vs our provenance (S5);
  - EOS through rclone or WebDAV special remotes;
  - adding a file whose annex content is not present locally (today kb
    needs the content to hash it);
  - dropping content (`datalad drop`) that no item here needs.

**DS2. Indico.** *(decided 2026-11-01: through DataLad; follow-ups open)*
- A native `indico` source (Indico's API with a token), or URLs through
  DataLad? Either way the token comes from `kb.secrets`.
- Built (2026-10-31): `git-annex-remote-indico` (~/dev/git-annex-remote-indico),
  a separate package. It is a read-only git-annex special remote for one
  Indico site, plus `git indico ingest URL`, which walks a category or event
  into a dataset:
  - `event.json`, `category.json` and `index.html` are kept in git;
  - attached files are annexed as MD5E keys made from Indico's checksums.
  With it, Indico material reaches kb as a `datalad` source with no
  `indico` source type in kb. Its token comes from git config
  (`indico.<url>.tokencommand`, pass style), not `kb.secrets`.
- Built (2026-11-01): kb's source type `indico`. `kb source add URL`
  recognizes Indico URLs (a host label `indico`, or `--type indico`), makes
  the site's dataset and ingests the URL under `datalad run`. `--shared`
  makes shared datasets and shared clones; `kb source share` shares or
  unshares (DS6).
- Open: should `PlannedSource("indico")` (a native asset source) be dropped,
  now that the dataset route exists? Its versions would come from the
  dataset's history (DataLad tags or commits, V9).
  `git indico ingest` prints "staged; commit with git commit, or datalad
  save" even under `datalad run`, which commits; should it know?

**DS7. DocDB.** *(built 2026-12-02; follow-ups open)*
- Built: `git-annex-remote-docdb` (~/dev/git-annex-remote-docdb), like the
  Indico one: `git docdb ingest URL` (a document, topic and those below
  it, event, author, type, search) into `HOST/doc/N/document.json` and
  `HOST/doc/N/vV/FILE`; files registered as (V)URL keys, or downloaded;
  `selections.json` and `git docdb update`. Sign-in ways: none, basic,
  `fnal-services` (a SAML form walk; other providers are entries in
  `auth.SSO`), and `cookies` from a browser for what a program can't do
  (a captcha, Cloudflare's check, a second factor), which are detected
  and reported.
- Built: kb's source type `docdb`. Unlike `indico`, it makes items: each
  document a selection finds is a `document` with a `docdb` field, a
  metadata rendition (indexed) and its files as `datalad` originals;
  `-o text=yes` gets them and extracts their text (adding a selection
  again with it extracts the text of documents taken before without it). A
  newer version, or an edit of a version (its date changes), supersedes
  the item, keeping tags, subjects, related items and status.
- Answered: git-annex-remote-docdb is published and is the extra `docdb`,
  like `indico`.
- Open: should `indico` make items the same way (events and
  contributions as documents)? Today a talk's file is a document only by
  `datalad get` and `kb add PATH` with its metadata given by hand or by an
  LLM from `event.json` (how-to indico), and a re-uploaded file is a
  `kb add --supersedes` by hand. Should DocDB topics map to subjects (a
  `docdb/...` subject per topic path), or stay in `docdb.topics`? Should
  the browser connector hand the remote a browser's cookies (the
  `cookies` way) instead of a cookies.txt file?
  A document whose latest version is not readable by the user is listed by
  DocDB's search at the last version they may read; is that enough?

**DS6. Sharing sources on one computer.** *(exploring)*
- Answered: one dataset for several users is a shared dataset with users'
  shared (ephemeral) clones (`kb source add --shared`), not a clone of the
  shared one per user.
- Today: for DataLad and Indico datasets, the owner's shared dataset and
  users' ephemeral shared clones (`kb.sharing`). `git` and `filesystem`
  sources are shared only as owners, by permissions (`kb source share`).
  `kb source add --shared` with a git URL is refused.
- Open: sharing arbitrary URL downloads (`sources.url.dir`) and future web
  services (DocDB). Do they want a group cache directory, with hardlinks
  (which `fs.protected_hardlinks` blocks for read-only files of other
  users)? Is one shared directory per source type (`sources.<type>.shared_dir`)
  the right default place? Should `--unshare` of the owner's dataset also
  take the group's read permission away?

**DS3. Credentials for sources.** *(leaning)*
- Reuse `kb.secrets` specs per source, as forges do (for example
  `[sources.indico] token = {command = "pass show", id = "..."}` in the
  user config).

**DS5. Source items for every source.** *(mostly done)*
- Done: DataLad datasets, git repositories, named filesystem trees
  (`--type filesystem`) and Indico sites (`indico`, a dataset) are source
  items. A file in a git or filesystem source has the location `source`
  (`{source, path}`). DocDB next, the same way?
- Open: should a `source` location in a git source pin the commit
  (`{source, path, commit}`)? Today the recorded sha256 says whether the
  file still has the same bytes.
- Should a filesystem source be guessable in some cases (a directory with a
  marker file), or always need `--type filesystem`?

**DS4. Third-party sources.** *(open)*
- Register `Source` classes through Python entry points
  (groups `kb.locations` and `kb.asset_sources`), so groups can add their own without changing kb.

## AR. Artifacts (see decisions/0004)

**AR4b. What of an LLM step is needed to replay it?** *(open, set aside 2026-11-01)*
- Kept today, per the design: the prompt (a `prompt` document), the model
  (co-author), the files it changed and the items it read. Is that enough
  to redo a step under supervision? What of the conversation before the
  prompt, tool results, and the model's settings?

**AR6. The gallery.** *(open)*
- A built-in view publishing an index of artifacts (title, summary,
  thumbnail, inputs, links). Different people will want different forms
  (per store, per subject, per person; a web page, a slide, a list). Which
  first, and where is it published for the group?

**AR7b. Plain-git workspaces.** *(open)*
- A workspace is a DataLad dataset. For a topic that holds nothing large,
  plain git (kb already has `git` sources) would do, with no annex at all.
  `kb artifact run` would then record a run without `datalad run`. Worth it,
  or is "annex only above 1MB, unlocked" enough?

**AR8. Finding the notes in a work area; inputs that are files.** *(open)*
- `kb artifact scan PATH...`: find candidate notes (`*.md`, `*.org`,
  `*.tex`, `*.qmd`, `index.html`, a `note.toml`) and propose adopting them in
  bulk. Not built; `adopt` is per directory.
- A note regenerated from `results/fit.csv` in a work area has no kb item to
  go stale. Either pin file digests as inputs (a new kind of input) or
  capture the data as items. Today: the second.

**AR9. Claude artifacts as a source.** *(open)*
- Ingest through a Claude session works from the `Artifact` tool's `read`
  (decisions/0005 §5). A command that fetches by itself
  (`kb artifact fetch URL`), or a `git-annex-remote-claude`, needs a way to
  read claude.ai that doesn't need a browser login. Test whether a link
  shared with others serves its page to `curl`. Until then, it takes an LLM
  session. Also open: noticing that the published version changed since it
  was ingested.

## Decided

**AR7. Topical notes: in place, indexed, annex out of the way.** *(decided 2026-11-09; decisions/0005)*
- Centralize the index (artifact items), not the files. Only the note's
  directory is a workspace; clones are ignored and noted, builds ignored.
- Workspaces annex only files above `workspace.largefiles` (1MB), unlocked,
  SHA256E; `kb artifact adopt` converts an existing directory.
- A `note.toml` sidecar describes a note of any source format; no format is
  the default; `.qmd` is recognized as Markdown.
- Claude artifacts are ingested with their URL kept.

**AR1–AR5. Artifacts.** *(decided 2026-11-01; decisions/0004)*
- AR1: an artifact is a document (doctypes `technote`, `demo`, `notebook`).
- AR2: three provenance levels, `cited`, `recorded`, `rebuildable`.
- AR3: the artifact workspace, inputs by what kb served. People will bounce
  between workspaces, so kb keeps no current-workspace state: entries are
  located by working directory, time and session, and harvest asks.
- AR4: every write records its co-authors (`--coauthor`, `KB_COAUTHOR`, set
  by the session hook), as `Co-Authored-By` does in git. Prompts can be
  documents (doctype `prompt`). LLM summaries are `summary` renditions for
  any document, indexed, going stale with what they summarize. Replay of LLM
  steps: AR4b, open.
- AR5: a multi-file HTML artifact lives in a source; its rendition points
  at the entry page there.

**S12. Lessons from a research session run through kb.** *(decided and built 2026-11-01)*
- Back links: every reference is shown from both ends (`kb item links`,
  `kb show`), and items have typed links (`links`: supports, contradicts,
  refines, alternative-to, compares-with, uses, part-of, cites, same-as):
  a knowledge graph. Open: more relations, or relations a store defines
  (C3-like settings)?
- Fetch failures are recorded with their HTTP status on the URL location;
  doctor reports them rather than retrying. Open: a retry policy by status
  (429 and 5xx after a while; 401/403 only when asked).
- Web pages are reduced to their main content before extraction
  (`kb.readability`, standard library only).
- Web pages also get a self-contained copy, the rendition `page`, made by
  monolith when it is installed (2026-11-10): what the page loads inlined
  as data URLs, cut off from the network, fonts left out unless
  `page.fonts` is true. The original stays as served,
  so `kb rendition verify` still works. Open: pages built by JavaScript
  (monolith does not run it; single-file-cli with headless Chromium
  would), pages behind a login (monolith takes a cookie file), WARC for
  an archival record, and `--url` for each of several files. Open: sharing
  what pages load (a font, a script library) instead of inlining it in
  each, e.g. a page kept as a skeleton plus blobs by sha256 and rebuilt
  when opened; git-annex deduplicates only whole files.
- Web documents of many pages (2026-11-10): `kb add URL --spider` reads the
  pages within a scope, a document per page `part-of` one for the whole;
  `--target` lays out the copies as the site is, linked to each other.
  References may name a section (`ID@anchor`). `--mirror` keeps the pages
  as served and each file they load as files, as `wget -r -p`, saved at
  once; the files are listed on the whole, not items. A new version
  (`--supersedes`) supersedes each page by URL. Open: pages unchanged by
  hash could be kept instead of superseded; converting links as `wget -k`
  does (absolute in-scope links, `dir/` links) for sites that need it;
  loaded files out of scope (CDNs) kept too (`wget -H`); an asset for the whole so its
  versions are tracked, sections of PDFs (pages) by the same syntax, and
  pages built by JavaScript (sitemaps would list them).
- Dates are qualified (`dates`: created, published, modified, accessed,
  captured) and correctable; `date` means published and is given only
  when known.
- `kb new KIND --help` lists the kind's fields with options and allowed
  values; enumerated values are listed where they are given (`--help`,
  `kb item link --help`, `kb ls --subjects|--tags`, `kb source types`).

**S1. Where does a project's database live?** *(decided 2026-11-01)*
- In its store context's location: for a git working tree with no store in
  or above it, `$XDG_DATA_HOME/kb/contexts/NAME`, outside the tree. A store
  inside a working tree (`./kb/`, or the tree's top) is still found.
- `kb init` adds only kb's own files (`kb.sqlite*`, `.kb/`, `content/`) to a
  `.gitignore` there (made if missing), and nothing else; never `*`.
- No JSONL export by default: items leave a store only through knowledge
  sets (`kb push`, bundles), explicitly.

**S9. A store's content dataset.** *(decided and built 2026-11-01)*
- Large content with no other home goes to the store's content dataset: an
  ordinary DataLad dataset described by an ordinary `datalad` source item,
  which the setting `content.dataset` names. kb makes it on first need at
  `content/` beside `kb.sqlite`; `kb store content PATH` puts it elsewhere.
  Everything in it is annexed, by sha256.
- Placement for large content: content store (if configured), content
  dataset (when git-annex is here), local. Extracted text too large for the
  database goes there too.
- Reproducible things stay out of git histories: small extracted text in
  the database (it travels with its item), the index rebuilt, vectors a
  cache. Rejected: a dataset of derived text alone; a dataset inside
  `.kb/`. Follow-ups: S11.

**S10. Search: next steps.** *(decided and built 2026-11-01)*
- sqlite-vec finds nearest vectors when SQLite can load it (a `vec0` table
  per model in the vector cache), else Python compares them all.
- `kb store reindex --fetch` fetches text that is not here to index it.
- OCR: optional and pluggable (`kb.ocr`): `tesseract`, or any command in
  `[ocr.engines.NAME]` (a local model behind llama.cpp or ollama); used for
  images and PDF pages without text.
- PDF text is kept page by page (form feeds); index rows and hits have the
  page. Follow-ups: S11.

**B2. A project store in the project's repository?** *(obsolete 2026-11-01)*
- Stores are not git repositories (S0), are kept out of working trees by
  default (S1), and items leave only as knowledge sets. A public code
  repository never holds a store.

**S4. DataLad dataset granularity.** *(decided 2026-10-31, decisions/0003)*
- Zero or more DataLad datasets per store, each described by a source
  item (remote URL, local tree, or both). Knowledge sets carry the source
  items their items need; receivers clone on demand into a configured
  directory or ask where, and reuse a clone they already have (matched by
  dataset ID).

**S0. git + JSON, or a database, for knowledge items?** *(decided 2026-10-31)*
- A SQLite store per store, with bundles for transfer and review and git
  only as transport (exchange repositories). See decisions/0001 §13.

**B20. Reviewing pulled knowledge.** *(resolved 2026-10-31)*
- Pulled items with `accept = review` go into the inbox: `kb inbox show`,
  `kb inbox review`, `kb inbox accept` or `kb inbox reject`. No branches.

**G1, G7.** *(obsolete 2026-10-31)*
- Both were about stores as git repositories (pre-commit on the index, a
  globally ignored `.gitattributes`). Stores are no longer git
  repositories. Git hooks now guard exchange repositories.

**B1. Home store per person or per account?** *(decided 2026-10-31)*
- Scope labels (`home`, `project`, ...) are descriptive and only pick
  defaults at `kb init`. Relationships are the edges.
- Either keep one store per account, synced as `twin`s (`kb sync`)
  (`kb sync`), or keep a separate store per account, linked as `peer`s with
  copy transfers. Both are supported. What a `peer` edge should do by
  default is B12.

**B6. Cross-store references.** *(decided 2026-10-31)*
- Items can always reference other items, store-independently, by
  global ID.
- Obtaining a referenced item is a separate step, as with a content-addressed
  store: `kb pull` fetches from reachable stores, and transfers are
  shallow or deep through knowledge sets.
- `kb check` reports unresolved references as `dangling` warnings.
- Follow-ups: B14, B15 and B17.
