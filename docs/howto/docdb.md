# DocDB sites

[DocDB](https://github.com/ericvaandering/DocDB) sites, such as DUNE's
docs.dunescience.org, can be sources: kb keeps a DataLad dataset of the
site (made and filled by
[git-annex-remote-docdb](https://github.com/brettviren/git-annex-remote-docdb))
and makes a `document` item of each DocDB document you ask for, so `kb
search` and `kb context` find them by their title, abstract, keywords and
topics, and, if you ask, by the text of their files.

## Install and sign in

git-annex-remote-docdb comes with kb's `docdb` extra (see [install](install.md)),
or on its own:

```
uv tool install git+https://github.com/brettviren/git-annex-remote-docdb
```

Then put your password where it can find it, and check that it signs in:

```
pass insert fnal/services                 # your Fermilab services password (a line "login: NAME" may follow)
git config --global docdb.https://docs.dunescience.org.passwordcommand pass
git config --global docdb.https://docs.dunescience.org.passwordid fnal/services
git config --global docdb.https://docs.dunescience.org.username jdoe
git config --global docdb.https://docs.dunescience.org.useragent curl/8.5.0     # past Cloudflare, as for FNAL's Indico
git docdb check https://docs.dunescience.org/cgi-bin/sso
```

`git docdb check` says how the site is signed in to (for DUNE's
`cgi-bin/sso`: Fermilab single sign-on with a services account) and keeps
the session for later. If the site asks you to prove you are a person (a
captcha, "Verify you are human") or for a second factor, it says so: sign
in with a browser and give git-annex-remote-docdb its cookies (its how-to
"signing in" says how). The password stays in `pass`; kb never sees it.

## Take documents

Find what to take on the site (or with `git docdb topics
https://docs.dunescience.org/cgi-bin/sso`, the tree of topics), and give kb
the URL of the page:

```
kb source add 'https://docs.dunescience.org/cgi-bin/sso/ListBy?topicid=30'          # a topic, and those below it
kb source add 'https://docs.dunescience.org/cgi-bin/sso/ShowDocument?docid=12345'   # one document
kb source add 'https://docs.dunescience.org/cgi-bin/sso/ListBy?topicid=30' -o since=2025-01-01 -o text=yes
```

The first add makes the site's dataset (in `sources.docdb.dir/HOST`, by
default `~/.cache/wckb/docdb/docs.dunescience.org`, or at `--target DIR`);
later adds of the same site use it. Each URL is a *selection*: a document,
a topic (`-o subtopics=no`: without those below it), an event
(`DisplayMeeting?conferenceid=N`), an event group, an author, a document
type, or a search (`Search?...`). The source item keeps them.

Options (`-o KEY=VALUE`; `kb source types` lists them):

| option | |
|---|---|
| `since`, `until` | only documents changed in these days |
| `subtopics` | `no`: a topic without those below it |
| `versions` | `all`: every version of each document into the dataset, not only the latest |
| `files` | `register` (default; downloaded when needed), `download` (now), `none` |
| `type` | only files of these kinds: `pdf,pptx` |
| `limit` | at most this many documents per URL (the most recently changed): to try a big topic |
| `text` | `yes`: download each document's files and make their text searchable (below) |

Without `text=yes`, kb searches a document's title, abstract, keywords,
topics and the rest of DocDB's information, but not what its files say.

## Text of the files

DocDB's files stay on the site until something downloads them. With
`-o text=yes` kb downloads the files of each document it takes, through
the site's special remote (`datalad get`, signed in as you), and makes
them searchable:

- a PDF, slides (PPTX), a Word file and the like: text is extracted into a
  rendition `NAME-text` (`kb rendition transforms` lists what this machine
  can read; PDFs and slides need kb's `pdf` and `pptx` extras, or poppler);
- a text file (`.txt`, `.md`, `.tex` ...) is searched as it is.

```
kb source add 'https://docs.dunescience.org/cgi-bin/sso/ListBy?topicid=30' -o text=yes -o type=pdf,pptx
kb search "preamp saturation"          # finds the documents whose slides say so
```

`text=yes` is kept with the selection, so `kb source update` does the same
for the documents and new versions it finds later. Some ways to keep the
download small:

- `-o type=pdf,pptx` takes only files of these kinds into the dataset at all;
- `-o limit=N` or `-o since=DAY`, to try a big topic first.

**Documents taken before without it.** Add the same URL again with
`-o text=yes` (and the same other options: they replace what the selection
had). Documents that haven't changed on the site are not taken again; kb
only downloads their files and extracts the text that is missing.

**One document, or one file.** Each of a document's files is an `original`
rendition named after the file (`kb show ID` lists them):

```
kb rendition extract doc-...                    # the first file
kb rendition extract doc-... --from slides      # another file; downloaded first if it isn't here
```

The downloaded files stay in the site's dataset. `datalad drop` there frees
the space; the extracted text stays in the store.

## What an item holds

```
kb ls --kind document
kb show doc-... --format llm
```

- title, authors (`creators`), date (the version's), `doctype` (from
  DocDB's type: Talks are `presentation`, Technical Notes `technote` ...),
  `version`, identifiers `docdb` (`DUNE-doc-12345`) and `url`;
- `access`: `public` if DocDB lets anyone see it, else `collaboration`;
- `docdb`: the site, number, version and its date, the type, the topics
  each with its path (`Far Detector › TPC`), events, authors, keywords,
  the groups that may see it, files, references;
- renditions: `docdb`, the DocDB information as text (searched), and one
  original per file, in the site's dataset, and with `text=yes` the text
  extracted from them. `kb open ID` gets and opens the main file.

## Keep them current

```
kb source update                 # every DocDB source
kb source update src-...
```

Each selection is asked of the site again. Only documents that changed are
fetched: DocDB says each document's latest version and its date. A new
version (or an edit of a version's information) makes a new item that
supersedes the old one (`kb log`, `kb show` show both); tags, subjects,
related items and status you gave the old one carry over. New documents in
a selection become new items.

## The dataset

It is a plain DataLad dataset, to browse and use without kb:
`HOST/index.html` (the topics, the documents), `HOST/doc/N/` (each
document: `document.json`, `index.html`, a directory per version with its
files). `datalad get HOST/doc/12345` gets one document's files (that alone
doesn't make them searchable: see [Text of the files](#text-of-the-files)). Clones of
it work for anyone with git-annex-remote-docdb who can sign in to the site.
`kb source add --shared` makes it one dataset for the users of a computer
(see [datalad](datalad.md)); files of documents that aren't public are
refused there unless `docdb.shareprotected` is set.
