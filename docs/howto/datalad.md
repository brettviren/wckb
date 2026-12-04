# DataLad datasets

[DataLad](https://www.datalad.org/) datasets (git + git-annex) are a natural
home for raw and derived files. kb leaves the files there and refers to
them, so knowledge items stay small and the bytes are fetched only when
someone needs them. See [decision 0003](../decisions/0003-datalad-sources.md)
for the design.

## Install

DataLad comes with kb. git-annex must be on PATH too (`apt install
git-annex`):

```
kb source types                             # datalad: implemented (and what is missing, if anything)
```

Without git-annex, kb still reads content already present in a local clone,
but cannot clone or fetch.

## Describe a dataset: source items

Each dataset a store uses is described by a **source item** (`src-…`): the
dataset's ID, the URLs it can be cloned from and local trees that hold it.

```
kb source add ~/data/tpc-calib                        # a dataset you have; its git remotes are recorded
kb source add ~/data/tpc-calib https://github.com/org/tpc-calib.git   # your clone and where it is shared
kb source add https://github.com/org/tpc-calib.git    # cloned (see below) to learn its ID
kb source list                                        # sources here, and whether each is cloned on this machine
kb source show src-…                                  # URLs, paths, the clone here, items that use it
```

`kb source add` works for any kind of source: it guesses the type from
what you give it (a DataLad dataset directory; a URL whose repository has a
git-annex branch), or takes `--type datalad`. A directory counts as a
dataset when it has `.datalad/config`, or other signs of DataLad or
git-annex control (git-annex initialized, annex settings in
`.gitattributes`, `[DATALAD]` commits, subdatasets in `.gitmodules`). A
dataset created without a dataset ID is identified by its first commit,
which every clone shares; kb accepts it with a warning (often `datalad
create` stopped early, for example because a git ignore rule matched
`.gitattributes`). A git repository with no sign of DataLad or git-annex is
a `git` source (identified by its first commit, cloned with plain git, no
DataLad needed; assets can bind to it with `--source git`, versions from
tags). A plain directory is a `filesystem` source, but only with
`--type filesystem` ([assets](assets.md)). `--just-guess` only says what
it would use, or why it can't tell, and adds nothing:

```
kb source add --just-guess https://github.com/org/tpc-calib.git
```

Given a clone and a URL together, kb clones nothing, and checks that the URL
shares the clone's history (`--no-check` skips that). Adding the same
dataset again (another URL, another path) extends the existing item.

## Add files from a dataset

A file that is committed in a dataset is added *by reference*:

```
kb add ~/data/tpc-calib/runs/1243/gains.csv --kind dataset --title "Gains, run 1243" --summary "..."
kb show dat-…        # original: DataLad dataset tpc-calib: runs/1243/gains.csv (clone at ...)
```

kb records the source item, the path and the git-annex key. If the store
has no source item for the dataset yet, `kb add` makes one. Files not yet
saved in the dataset are placed as usual (database, content store); run
`datalad save` first to keep them in the dataset. `--place datalad` insists
on the dataset.

`kb rendition path ID#original` gives a local file, fetching the content
(`datalad get`) when needed.

## Start a new dataset

kb describes datasets; it doesn't make them. To start one that doesn't
exist yet, make it with DataLad, then describe it:

```
datalad create /data/0/bviren/datalad/wire-cell
kb source add /data/0/bviren/datalad/wire-cell --title "Wire-Cell documents" \
   --summary "Papers, notes and slides about Wire-Cell, kept in a DataLad dataset."
```

Plain `datalad create` puts every file in the annex, which suits documents.
(`-c text2git` keeps text files in git instead; avoid it when you will
import files, below.) The new dataset has no remote, so the source item has
only this machine's path. Other stores can't clone it until it is published
somewhere, as below.

### Publish it on GitHub

`datalad create-sibling-github` makes the GitHub repository for you, but it
needs a GitHub token. You can do without one: make the repository yourself,
add it as a remote and push over SSH.

1. **Make an empty repository.** Use one of these:
   - On the web: <https://github.com/new>, named `wire-cell`. Leave it empty:
     no README, license or `.gitignore`. Those would start a history that
     isn't the dataset's.
   - With `gh` (it uses its own login, `gh auth login` in the browser, not
     a token you make):

     ```
     gh repo create USER/wire-cell --private
     ```

2. **Add it as a remote**, by its SSH URL, so pushing uses your SSH key:

   ```
   cd /data/0/bviren/datalad/wire-cell
   git remote add origin git@github.com:USER/wire-cell.git
   ```

   `gh` can do steps 1 and 2 in one, from the dataset:
   `gh repo create USER/wire-cell --private --source . --remote origin`.
   (It adds the HTTPS or SSH URL, whichever `gh config get git_protocol`
   says.) A repository that already exists can be added by its URL from
   `gh repo view USER/wire-cell --json sshUrl -q .sshUrl`.

3. **Push with DataLad**, not `git push`, so that the `git-annex` branch
   goes too. That branch says where each file's content is:

   ```
   datalad push --to origin
   ```

   With plain git, push both branches: `git push -u origin main git-annex`
   (your branch may be `master`).

4. **Tell kb.** Run `kb source add` again: it records the dataset's git
   remotes in the source item it already has. Or give a URL yourself, such as
   the HTTPS one, which anyone can clone from when the repository is public.
   kb checks with `git ls-remote` that the URL holds the dataset, so push
   first. For a private repository, record the SSH URL; an HTTPS URL would
   need a login.

   ```
   kb source add /data/0/bviren/datalad/wire-cell
   kb source add /data/0/bviren/datalad/wire-cell https://github.com/USER/wire-cell.git
   kb source show src-…     # url: ...
   ```

**GitHub holds no annexed content.** It has the file names, the history
and the `git-annex` branch, but the files' bytes stay here. A clone made
from GitHub can `datalad get` a file only from a remote that has it and
that the clone can reach. To share the bytes too, keep them in an `rsync`
special remote on a computer you reach by SSH (it needs only rsync and
SSH, not git-annex), and make pushes to GitHub depend on it:

```
git annex initremote store type=rsync rsyncurl=other:datalad/wire-cell-annex \
    encryption=none autoenable=true
datalad siblings configure -s origin --publish-depends store
datalad push --to origin           # content to store first, then git to GitHub
```

A special remote's settings travel in the `git-annex` branch, and
`autoenable=true` turns it on in every new clone. So `datalad clone
https://github.com/USER/wire-cell.git` followed by `datalad get` fetches
from `store`, for anyone whose SSH login works on `other`.

## Fill a dataset with files from another computer

Say a directory of documents is on another computer that you reach by SSH
(`scp other:wire-cell-docs/* .` works). There are two ways to get them into
the dataset: copy the files in, or leave them there and let git-annex fetch
them over SSH when someone needs them. Either way, each document then
becomes an item with `kb add`.

### Copy the files into the dataset

```
cd /data/0/bviren/datalad/wire-cell
mkdir -p docs
scp -r 'other:wire-cell-docs/*' docs/
datalad save -m "Add Wire-Cell documents copied from other" docs
```

The dataset now holds the files. Then add one item per document. kb reads
what it can from each PDF (title, authors, date, DOI, an arXiv ID) and says
what is still missing:

```
for f in docs/*.pdf; do
  kb add "$f" --set doctype=paper
done
kb add docs/2024-ws-talk.pdf --set doctype=presentation --title "..." --creators "A. Person" --date 2024-05-02
```

Each item refers to the file in the dataset (`kb show ID`: "DataLad
dataset wire-cell: docs/..."). For a single file, `kb add FILE --target
/data/0/bviren/datalad/wire-cell/docs/` copies it in and runs `datalad
save` for you.

### Leave the files there: the other computer as a remote

git-annex has no `scp` remote, but it moves files over SSH by itself: any
git-annex repository reachable by SSH is a remote. (Its `rsync` special
remote also works over SSH, but holds files under git-annex's own names, as
a backup copy; it can't take in an existing directory.)

If DataLad (or just git-annex) is installed on the other computer, make the
directory a dataset there, in place. The files don't move:

```
ssh other
cd wire-cell-docs
datalad create --force .          # or: git init && git annex init && git annex add . && git commit -m Documents
datalad save -m "Wire-Cell documents"
exit
```

Then, here, clone it into your dataset as a subdataset, by its SSH URL:

```
cd /data/0/bviren/datalad/wire-cell
datalad clone -d . other:wire-cell-docs docs-other
```

The clone has the file names and no content. kb needs a file's content
when it is added (to hash it and read its text), so get it, add, and drop
it again if you like; the other computer keeps its copy:

```
datalad get docs-other/paper.pdf
kb add docs-other/paper.pdf --set doctype=paper
datalad drop docs-other/paper.pdf
kb rendition path ID#original     # later: fetched over SSH again
```

The subdataset is a source of its own (`kb source list`), whose URL is
`other:wire-cell-docs`, so only people who can log in there can get its
files. To bring new documents: `datalad save` on the other computer, then
`datalad update --how merge docs-other` here.

If nothing can be installed on the other computer, mount it with `sshfs`
and import from the mount, with a `directory` special remote:

```
sshfs other:wire-cell-docs /mnt/other-docs
cd /data/0/bviren/datalad/wire-cell
git annex initremote other-docs type=directory directory=/mnt/other-docs importtree=yes encryption=none
git annex import --no-content main:docs-other --from other-docs     # your branch: master or main
git merge --allow-unrelated-histories other-docs/main -m "Import Wire-Cell documents from other"
```

`git annex get` then copies from the mount when it is mounted, and only
then. git-annex doesn't trust an import remote to keep a file (someone may
change it there), so it won't drop the only other copy without `--force`.
Re-run the `import` and `merge` to bring changes. Unless the mount must be
avoided, prefer the subdataset.

## Sharing: knowledge sets carry their sources

A knowledge set, bundle, push or pull always includes the source items its
items need, whatever its depth. The receiver gets the dataset's URLs and
clones it only when content is first needed.

If the receiver already has a clone of the same dataset (even described by
its own, different source item), kb finds it by dataset ID and uses it; a
transfer plan notes "the same datalad source as src-… here".

## Where clones go

kb looks for a local clone, in order:

1. an explicit mapping, `datasets.<dataset-id>.path`, in your
   `config.toml`, the store's settings or `.kb/local.toml`;
2. kb's registry of clones (`datasets.toml` beside your `config.toml`), which
   kb keeps up to date and every store of yours shares;
3. a path the source item lists for this host;
4. the source directory.

A dataset you have elsewhere: `kb source link src-… ~/data/tpc-calib`.

New clones go to the **source directory**, `sources.datalad.dir`, by default
`~/.cache/wckb/datalad/`:

```toml
# ~/.config/kb/config.toml
[sources.datalad]
dir = "~/data/datalad"       # where new clones go
new = "ask"                  # or "clone" (the default): ask where each new dataset goes
```

With `new = "ask"`, kb asks at the terminal, and stops with instructions
when nobody can be asked (an LLM, a script):

```
kb source clone src-… [--to DIR]
```

URL downloads follow the same pattern: `sources.url.dir`, by default
`~/.cache/wckb/url/`.

## Indico sites

An Indico site becomes a DataLad dataset filled by
[git-annex-remote-indico](https://github.com/brettviren/git-annex-remote-indico)
(kb's `indico` extra). The how-to [indico](indico.md) has the whole story,
including how to make talks' files searchable. In short, give
`kb source add` the URL of a category or event:

```
kb source add https://indico.bnl.gov/category/201/ -o since=2025-01-01
kb source add https://indico.bnl.gov/event/27078/            # into the same dataset
datalad get ~/.cache/wckb/indico/indico.bnl.gov/indico.bnl.gov/event/27078
```

- A URL is an Indico URL when a label of its host name is `indico`;
  otherwise say `--type indico`.
- kb makes the site's dataset once, in `sources.indico.dir/HOST` (by default
  `~/.cache/wckb/indico/indico.bnl.gov`), or at `--target DIR`. Each add
  ingests what the URL names under `datalad run`, so `datalad rerun`
  refreshes it.
- The source item (type `indico`, identity the dataset ID) records the site
  as `service`. Later URLs of the site go into the dataset that item has here.
- `-o KEY=VALUE` passes options to `git indico ingest`: `since`, `until`,
  `max-size`, `type`, `materials`, `events` (`kb source types` lists them).
- Tokens are git-annex-remote-indico's (git config `indico.<url>.tokencommand`),
  not kb's.

## Sharing among the users of one computer

Several people on one computer can share a dataset, so that each file is
stored once. One user owns the **shared dataset** (a person, or an account
such as `datalad`). Everyone else works in a **shared clone** of it, whose
annex is the owner's. Both need a Unix group they are all in.

As the owner, make the source shared:

```
kb source add --shared --target /srv/datalad/indico/bnl https://indico.bnl.gov/category/201/ -o since=2025-01-01
kb source add --shared --target /srv/datalad/tpc-calib https://github.com/org/tpc-calib.git
```

`--shared` with a URL makes the source as its owner would. The dataset gets
`core.sharedRepository=group`, the group's permissions and setgid
directories. `--group` names the group; by default it is the group of the
target's directory. Without `--target`, shared sources go in
`sources.<type>.shared_dir`.

As a user, make your shared clone:

```
kb source add --shared /srv/datalad/indico/bnl
```

`--shared` with a local dataset makes a DataLad clone with `--reckless
ephemeral`, in your source directory or at `--target`. The clone has
`core.sharedRepository` set. If the dataset belongs to another user, kb
adds it to git's `safe.directory`. `datalad get` in your clone stores the
file once, in the owner's dataset. Adding another URL of an Indico site
whose dataset you have as a shared clone ingests it into the owner's
dataset, then merges it into your clone.

`kb source share` does the same to a directory you already have, by its
role:

```
kb source share /srv/datalad/indico/bnl              # the owner's: (re)share it, repair permissions
kb source share ~/indico/bnl                         # a shared clone made by hand: set it up
kb source share --unshare /srv/datalad/indico/bnl    # the owner's: the group may read, no longer add
kb source share --unshare ~/indico/bnl               # a shared clone: give it an annex of its own
kb source share --type filesystem /eos/group/talks   # a plain directory tree (only with --type)
```

Things to know:

- **Don't drop in a shared clone.** `datalad drop` there removes the file
  for everyone. Drop in the owner's dataset.
- **What you get, the group can read.** git-annex-remote-indico refuses the
  files of protected events in a shared dataset or clone, unless
  `indico.<url>.shareprotected` is true.
- **The owner's dataset doesn't know what clones got** until
  `git annex fsck --fast` runs in it.

## Versioned material: assets from a dataset

An [asset](assets.md) can bind to a dataset. Its versions are the dataset's
git tags, paths matching a pattern, or the current tree:

```
kb asset bind as-… calib --source datalad --set source=src-… --set path=talks/noise --versioning native
kb asset scan as-… --register        # each tag is a version
kb asset resolve as-…@v1 --to /tmp/v1
```

Listing uses git only; hashes come free when the dataset uses `SHA256E`
annex keys (DataLad's default is `MD5E`, in which case content is fetched
and hashed once).

## Troubleshooting

`kb doctor` knows:

- `datalad-support`: sources in use but DataLad not installed;
- `gitattributes`: your git ignore rules ignore `.gitattributes`, which
  DataLad needs;
- `clones`: datasets used here but not cloned on this machine
  (`kb doctor clones --fix`).
