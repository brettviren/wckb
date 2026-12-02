# How-tos

Read these in order if you are new; later on, go straight to the task you need. Every guide in this directory is listed here with a one-line description.

| guide | for |
|---|---|
| [install](install.md) | install `kb` with uv, with its optional extras, a modern git-annex and the Indico and DocDB remotes |
| [getting-started](getting-started.md) | install `kb`, create stores, configure your machine |
| [contexts](contexts.md) | which store a command uses (store contexts), config files, logs |
| [health](health.md) | `kb status` and `kb doctor`: what needs attention, and fixing common problems |
| [working-with-claude](working-with-claude.md) | what Claude does by routine, the hooks, capturing, consulting |
| [simple-notes](simple-notes.md) | jot a brief text note with one command: `kb add --note "..."` |
| [observations](observations.md) | record facts, hearsay, configurations; attribution, validity, status |
| [documents](documents.md) | add papers, slides, Indico and arXiv material; extract text |
| [artifacts](artifacts.md) | technotes, demos and notebooks you make: inputs, staleness, HTML demos, co-authors, LLM summaries |
| [research](research.md) | research a question with Claude and keep sources, findings and the answer in kb (`kb-research`) |
| [ocr](ocr.md) | images and scanned pages: text by OCR (tesseract or another engine), so search finds it |
| [datasets](datasets.md) | add data, data packages, ROOT/HDF5 files, conditions snapshots |
| [assets](assets.md) | files and file sets with versions from several sources (directories, URLs, the store; DataLad, Indico, DocDB planned) |
| [corrections](corrections.md) | supersede, retract, upstream changes, and propagating corrections |
| [topics](topics.md) | write and maintain synthesis pages |
| [views](views.md) | build HTML/PDF views with make, snakemake, quarto or pandoc; publish; build the world |
| [search](search.md) | ls, search, context, show, log, semantic search, Datasette |
| [llm](llm.md) | ask the store questions and plan changes with an LLM (`kb llm ask`, `kb llm do`); models, keys, guardrails |
| [stores-and-promotion](stores-and-promotion.md) | scopes and edges; reading across stores; knowledge sets; push, pull, obtain; twins; snapshots |
| [review](review.md) | reviewing incoming knowledge: bundles, the inbox, rendering, human and LLM review |
| [datalad](datalad.md) | DataLad datasets: source items, adding files by reference, clones, assets from tags |
| [indico](indico.md) | Indico sites (indico.bnl.gov ...): tokens, taking categories and events, downloading talks' files to add and search them |
| [docdb](docdb.md) | DocDB sites (docs.dunescience.org): signing in, taking topics and documents as items, versions, text of files |
| [storage](storage.md) | where content lives, content stores, network filesystems, snapshots and backups |
| [web](web.md) | `kb web`: search, browse and read a store in a web browser, add pages; over TCP, a Unix socket or the add-on |
| [browser](browser.md) | add web pages from Firefox (the wckb-connector add-on); the store here or on another computer by SSH |
| [git-and-forges](git-and-forges.md) | exchange repositories, git hooks, pull requests on GitHub/Gitea/Forgejo, tokens |
| [policy](policy.md) | named, versioned instructions, skills and hooks; enactment; autonomy |
| [ci](ci.md) | CI for exchange repositories; nightly builds and snapshots |
| [schema-changes](schema-changes.md) | changing the schema: revisions and migrations (maintainers) |

Terms are defined in the [glossary](../glossary.md).
