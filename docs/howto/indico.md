# Indico sites

An [Indico](https://getindico.io) site (indico.bnl.gov, indico.fnal.gov,
indico.cern.ch ...) can be a source: kb keeps a DataLad dataset of the
site, made and filled by
[git-annex-remote-indico](https://github.com/brettviren/git-annex-remote-indico),
with the categories and events you ask for, their timetables and their
files (slides, papers, notes).

Unlike a [DocDB](docdb.md) source, an Indico source doesn't make items by
itself. The dataset holds the site's material; you choose which talks
belong in the knowledge base and `kb add` them, which also makes their
text searchable (see [Text of the files](#text-of-the-files)).

## Install and tokens

git-annex-remote-indico comes with kb's `indico` extra (see
[install](install.md)), or on its own:

```
uv tool install git+https://github.com/brettviren/git-annex-remote-indico
```

Public events need nothing more. For protected ones, make an API token on
the site (`https://SITE/user/tokens/`, scopes `read:legacy_api` and
`read:everything`), keep it in `pass`, and tell git-annex-remote-indico
where it is:

```
pass insert gov/bnl/indico/api/token
git config --global indico.https://indico.bnl.gov.tokencommand pass
git config --global indico.https://indico.bnl.gov.tokenid gov/bnl/indico/api/token
git config --global indico.https://indico.fnal.gov.useragent curl/8.5.0      # past FNAL's Cloudflare
git indico check https://indico.bnl.gov                  # does it answer, and who am I
```

The token stays in `pass`; kb never sees it. Its how-to
[tokens](https://github.com/brettviren/git-annex-remote-indico/blob/main/docs/howtos/tokens.md)
says what to do about a 403.

## Take categories and events

```
kb source add https://indico.bnl.gov/event/27078/                          # one event
kb source add https://indico.bnl.gov/category/201/ -o since=2025-01-01    # a category's events from then on
```

A URL is taken for an Indico URL when a label of its host name is `indico`;
otherwise say `--type indico`. The first add makes the site's dataset (in
`sources.indico.dir/HOST`, by default `~/.cache/wckb/indico/indico.bnl.gov`,
or at `--target DIR`). Later adds of the same site ingest into it, each
under `datalad run`.

Options (`-o KEY=VALUE`; `kb source types` lists them):

| option | |
|---|---|
| `since`, `until` | for a category: only events in these days |
| `events` | `no`: for a category, only its listing, not its events |
| `materials` | `none`: no files, only the events' records |
| `type` | only files of these kinds: `pdf,pptx` |
| `max-size` | no file bigger than this: `200M` |

The files are *registered*, not downloaded: the dataset knows each one's
size, checksum and URL, and gets it from the site when asked.

## Where things are

Inside the dataset, the site's tree follows the paths of the site's own
URLs:

```
~/.cache/wckb/indico/indico.bnl.gov/      the dataset
  indico.bnl.gov/index.html               the categories and events here: open it in a browser
  indico.bnl.gov/event/27078/event.json   the event, its timetable, speakers and files, as Indico gives them
  indico.bnl.gov/event/27078/index.html
  indico.bnl.gov/event/27078/contributions/103544/attachments/60072/103186/slides.pdf
```

So a file's path is its URL on the site: the file above is
`https://indico.bnl.gov/event/27078/contributions/103544/attachments/60072/103186/slides.pdf`.

## Text of the files

Two steps: download the files, then add each one you want searchable as a
document.

**1. Download.** `datalad get` downloads through the site's special remote
(with your token) and checks each file against its checksum:

```
ds=~/.cache/wckb/indico/indico.bnl.gov                           # the dataset (kb source list shows where)
datalad get -d $ds $ds/indico.bnl.gov/event/27078                        # every file of the event
datalad get -d $ds $ds/indico.bnl.gov/event/27078/contributions/103544   # one contribution's
```

**2. Add.** `kb add` a downloaded file and it becomes a `document` item
whose file stays in the dataset (location `datalad`, not copied into the
store). kb extracts its text (PDF, slides, Word ...; `kb rendition
transforms` says what this machine can read) so that `kb search` finds it.
Indico's record of the talk (`index.html` or `event.json`) gives its title,
speakers and date:

```
kb add $ds/indico.bnl.gov/event/27078/contributions/103544/attachments/60072/103186/slides.pdf \
   --title "TPC noise update" --creators "A. Person" --date 2026-10-28 \
   --set doctype=presentation --summary "Coherent noise traced to a grounding fault; fixed in October." \
   --identifier indico=event/27078/contribution/103544 \
   --url https://indico.bnl.gov/event/27078/contributions/103544/attachments/60072/103186/slides.pdf
kb search "grounding fault"
```

What to know:

- A file not yet downloaded can't be added: kb says
  `the annexed file's content is not here; datalad get ... first`.
- `--identifier indico=event/N/contribution/M` makes a second add of the same
  talk refuse, naming the item that has it.
- To add many talks, ask Claude (skill kb-ingest): it reads `event.json` for
  each contribution's title, speakers and date, and writes the summaries.
- `datalad drop` frees the space a file takes in the dataset. The
  extracted text stays in the store; `kb open ID` gets the file again.

## Keep them current

kb doesn't follow an Indico site by itself (`kb source update` is for
DocDB sources). Add the URL again:

```
kb source add https://indico.bnl.gov/category/201/ -o since=2025-01-01
```

This asks the site again. New events and files are registered. A file
uploaded again keeps its path, and a commit records its new content.
`git log` in the dataset shows what changed and when it was seen. When a
talk you added was replaced, add the new file as a new version of its
item:

```
datalad get -d $ds $ds/indico.bnl.gov/event/27078/contributions/103544
kb add $ds/indico.bnl.gov/event/27078/contributions/103544/attachments/60072/103186/slides.pdf \
   --supersedes doc-... --title ... --creators ... --date ... --set doctype=presentation --summary ... \
   --identifier indico=event/27078/contribution/103544
```

`kb add --supersedes` takes nothing from the old item, so give its fields
again (`kb show doc-... --format llm` has them); the identifier may be the
same as the old item's.

## Shared among the users of a computer

`kb source add --shared` makes one dataset of the site for everyone in a
group, so each file is downloaded and stored once (see
[datalad](datalad.md#sharing-among-the-users-of-one-computer)). There,
git-annex-remote-indico refuses the files of protected events unless
`indico.<url>.shareprotected` is true.
