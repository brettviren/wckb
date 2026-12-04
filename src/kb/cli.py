"""The ``kb`` command line.  Parses arguments, calls logic modules, renders.

No data processing lives here: see items, authoring, checks, index, build...
"""

import functools
import json
import shutil
import sys
from pathlib import Path

import click

from . import __version__, ui
from .errors import KBError
from .ids import KINDS


class Ctx:
    def __init__(self, root: Path | None):
        self.root = root
        self._kb = None
        self.context = None     # the store context, once the store is opened

    @property
    def kb(self):
        if self._kb is None:
            from .config import store_context
            from .items import Store
            self.context = store_context(root=self.root)
            root = self.context.location
            try:
                self._kb = Store.open(root)
            except KBError as exc:
                if "network filesystem" not in str(exc):
                    raise
                import logging
                logging.getLogger(__name__).warning("%s: opened read-only instead", exc)
                self._kb = Store.open(root, readonly=True)   # reading is fine; writes will say why not
            if sys.stdin.isatty():           # a person is here: ask where new DataLad clones go (if so configured)
                from . import datasets
                datasets.ASK = _ask_location
        return self._kb


    def readonly_kb(self):
        """The store, opened read-only (SQLite mode=ro): for commands that promise not to write."""
        from .config import store_context
        from .items import Store
        self.context = store_context(root=self.root)
        return Store.open(self.context.location, readonly=True)


pass_ctx = click.make_pass_decorator(Ctx)


def _served(kb, refs, how: str) -> None:
    """Note in the journal (of the artifact workspace here, if any) that kb gave someone these items to read."""
    from .journal import served
    served(kb, list(refs), how)


def handle_errors(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except KBError as exc:
            import logging
            logging.getLogger(__name__).error("kb %s: %s", " ".join(sys.argv[1:2]), exc)
            raise click.ClickException(str(exc)) from None
    return wrapper


class KindHelp(click.Command):
    """--help after a KIND (kb new KIND --help, kb add --kind KIND --help) also lists that kind's fields."""

    def parse_args(self, ctx, args):
        if any(a in ("-h", "--help") for a in args):
            kinds = [a for a in args if a in KINDS]
            if "--kind" in args and args.index("--kind") + 1 < len(args):
                kinds = [args[args.index("--kind") + 1]]
            ctx.meta["help_kind"] = kinds[0] if kinds and kinds[0] in KINDS else None
        return super().parse_args(ctx, args)

    def format_help(self, ctx, formatter):
        super().format_help(ctx, formatter)
        kind = ctx.meta.get("help_kind")
        if kind:
            from .schema import field_guide
            formatter.write("\n" + ui.field_guide(kind, field_guide(kind)) + "\n")
        else:
            formatter.write(f"\nKinds: {', '.join(KINDS)}. Give one before --help to see its fields "
                            f"(kb {ctx.info_name} KIND --help).\n")


def command(group, *args, **kwargs):
    """A subcommand whose KBErrors become clean one-line failures."""
    def deco(fn):
        return group.command(*args, **kwargs)(handle_errors(fn))
    return deco


SECTIONS = [
    ("Everyday", ["init", "status", "add", "new", "show", "open", "ls", "search", "context", "log"]),
    ("Keeping a store sound", ["check", "lint", "doctor", "config"]),
    ("Moving knowledge between stores", ["push", "pull", "sync"]),
    ("Commands by thing (kb THING --help)", ["item", "rendition", "artifact", "asset", "source", "kset", "edge", "bundle",
                                             "inbox", "view", "data", "policy", "store"]),
    ("Integration", ["exchange", "forge", "secret", "browser", "web"]),
    ("Finding the right command", ["cli"]),
    ("With an LLM (optional: wckb[llm])", ["llm"]),
]


class Group(click.Group):
    """Subcommands in the order they are defined (most used first), with whole first sentences."""

    order: list[str] = []

    def list_commands(self, ctx):
        return [n for n in self.order if n in self.commands] + [n for n in self.commands if n not in self.order]

    def rows(self, names, width=0):
        return [(n.ljust(width), self.commands[n].get_short_help_str(200)) for n in names
                if n in self.commands and not self.commands[n].hidden]

    def format_commands(self, ctx, formatter):
        rows = self.rows(self.list_commands(ctx))
        if rows:
            with formatter.section("Commands"):
                formatter.write_dl(rows)


class TopGroup(Group):
    """The top level: verbs used every day first, then one group per thing, in sections."""

    def list_commands(self, ctx):
        listed = [n for _, names in SECTIONS for n in names]
        return listed + sorted(set(self.commands) - set(listed))

    def format_commands(self, ctx, formatter):
        listed = {n for _, names in SECTIONS for n in names}
        width = max(map(len, self.commands))
        for title, names in SECTIONS + [("Other", sorted(set(self.commands) - listed))]:
            rows = self.rows(names, width)
            if rows:
                with formatter.section(title):
                    formatter.write_dl(rows)


# Help fills the terminal's width (click's default stops at 80 columns); subcommands inherit it.
@click.group(cls=TopGroup, context_settings={"help_option_names": ["-h", "--help"],
                                             "max_content_width": shutil.get_terminal_size().columns})
@click.option("-C", "--kb", "root", type=click.Path(file_okay=False, path_type=Path),
              envvar="KB_ROOT", help="Store directory, whatever the store context says.")
@click.option("--context", "context_name", metavar="NAME",
              help="Store context (overrides $KB_CONTEXT and kb_context): a name, current-directory or "
                   "git-directory (the default).")
@click.option("-c", "--config", "config_file", type=click.Path(dir_okay=False, path_type=Path),
              help="A config file to apply after the others (even with --no-init-file).")
@click.option("--no-init-file", is_flag=True,
              help="Skip ~/.config/kb/config.toml and the .kb/config.toml, .kb.toml and kb.toml files here and above.")
@click.option("-l", "--log-level", type=click.Choice(["debug", "info", "warning", "error", "critical"],
                                                     case_sensitive=False),
              help="Log from this level (default: warning).")
@click.option("-L", "--log-sink", metavar="SINK",
              help="Log to this file (appended to), or stdout or stderr (default: ~/.cache/kb/logs/kb-DATE.log).")
@click.option("--debug", is_flag=True, help="Log everything to stdout: -l debug -L stdout.")
@click.option("--coauthor", "coauthors", multiple=True, metavar="NAME",
              help="Who takes part in what this command writes, besides you (repeatable), as git's "
                   "Co-Authored-By: e.g. 'claude-opus-5-5 (Claude Code)'. Default: $KB_COAUTHOR.")
@click.version_option(__version__, prog_name="kb")
@click.pass_context
def main(ctx, root, context_name, config_file, no_init_file, log_level, log_sink, debug, coauthors):
    """kb: knowledge stores shared by people and their LLMs.

    \b
    Find:     kb ls, kb search WORDS, kb context SUBJECT, kb show ID
    Capture:  kb add FILE|URL ..., kb new KIND ...
    Correct:  kb item set ID key=value, kb item supersede ID ...
    Share:    kb push --to NEIGHBOR ..., kb inbox list

    Every command has --help; kb cli search WORDS suggests commands for a
    task.  Words: docs/glossary.md.  How-tos: docs/howto/.

    The store is the store context's (--context): by default that of the
    git working tree here; see docs/howto/contexts.md.
    """
    from . import config, logs
    logs.setup("debug" if debug else (log_level or logs.DEFAULT_LEVEL), "stdout" if debug else log_sink)
    config.INVOCATION = config.Invocation(context=context_name, config=config_file, no_init_file=no_init_file,
                                          coauthors=tuple(coauthors))
    ctx.obj = Ctx(root)


def group(name, help_text, parent=None, hidden=False, order=()):
    """A command family; with no subcommand it shows its help.  ORDER: the subcommands listed first."""
    g = (parent or main).group(name, cls=Group, help=help_text, hidden=hidden, no_args_is_help=True)(lambda: None)
    g.order = list(order)
    return g


item_grp = group("item", "Items: change, correct, withdraw, link, edit, inspect derivation, schemas.",
                 order=["set", "link", "links", "similar", "edit", "supersede", "retract", "content", "checkout", "checkin",
                        "deps", "graph", "stale", "stamp", "schema"])
rendition_grp = group("rendition", "Renditions of an item: add, mirror, extract text, get a file, verify.",
                      order=["path", "add", "extract", "summary", "transforms", "locate", "verify"])
artifact_grp = group("artifact", "Artifacts: technotes, demos and notebooks made here to present knowledge.",
                     order=["list", "start", "adopt", "status", "run", "inputs", "finish", "steps"])
asset_grp = group("asset", "Assets: abstract files and file sets, their versions, and the sources that supply them.")
source_grp = group("source", "Data sources: the kinds kb knows, and the concrete sources (DataLad datasets ...) items use.",
                   order=["list", "show", "add", "update", "share", "clone", "link", "types"])
kset_grp = group("kset", "Knowledge sets: selections of items, the unit of transfer.")
edge_grp = group("edge", "Edges to neighbor stores (up, down, peer, twin), and what moved along them.",
                 order=["list", "add", "remove", "fetch", "candidates", "ledger"])
bundle_grp = group("bundle", "Bundles: a knowledge set and its items in one self-checking file.")
inbox_grp = group("inbox", "Received bundles: review them (people and LLMs), then accept or reject.",
                  order=["list", "receive", "show", "review", "accept", "reject"])
view_grp = group("view", "Views: build derived presentations and publish them.")
data_grp = group("data", "Describe and package data for use outside kb (Frictionless, RO-Crate).")
policy_grp = group("policy", "LLM policy: named, versioned instructions, skills, hooks; selection, enactment, autonomy.")
store_grp = group("store", "The store itself: snapshots, query tables, embeddings, schema migration.",
                  order=["snapshot", "content", "reindex", "embed", "migrate"])
config_grp = group("config", "The store's settings (held in the store).")
exchange_grp = group("exchange", "Exchange repositories: git repositories of bundles, for transport and review.",
                     order=["init", "hooks"])
exchange_hooks_grp = group("hooks", "Install or remove kb's checks in a repository's git hooks (pre-commit, pre-push, post-merge).",
                           exchange_grp)
forge_grp = group("forge", "GitHub / Gitea / Forgejo / Gogs: authentication and pull requests.")
pr_grp = group("pr", "Pull requests on a forge repository.", forge_grp)
secret_grp = group("secret", "Secrets (tokens) from pass-like commands, 0600 files, or the environment.")
browser_grp = group("browser", "The web browser: the wckb-connector add-on, and connecting it to kb here or on "
                               "another computer.", order=["install", "status", "pack", "serve", "uninstall"])
cli_grp = group("cli", "The command line itself: find the commands for a task, show the command tree.",
                order=["search", "tree"])


@main.group("llm", cls=Group, no_args_is_help=True)
@click.option("-m", "--model", help="The llm model (llm models lists them). Default: llm.model, $KB_LLM_MODEL, "
                                     "$LLM_MODEL, else llm's default model.")
@click.option("--provider", type=click.Choice(["openai", "anthropic"]),
              help="The API of a model llm doesn't know, behind --base-url (default: openai, i.e. compatible).")
@click.option("--base-url", metavar="URL", help="The API's base URL (an OpenAI-compatible server, a proxy).")
@click.option("--key-from", metavar="SPEC", help="Where the API key comes from: cmd:pass show NAME, file:PATH, "
                                                 "env:VAR (see kb secret test).")
@click.option("--password-command", metavar="CMD",
              help="A pass-like command that prints the API key (default with --password-name: pass show).")
@click.option("--password-name", metavar="NAME", help="The name the password command is given, e.g. kb/llm/anthropic.")
@click.option("--env", "envs", multiple=True, metavar="NAME=VALUE",
              help="Set an environment variable for llm and its plugins (repeatable), e.g. LLM_USER_PATH=DIR.")
@click.option("-o", "--option", "options", multiple=True, metavar="KEY=VALUE",
              help="A model option (repeatable), e.g. temperature=0.2 (llm models --options lists them).")
@click.option("--access", type=click.Choice(["public", "collaboration", "group", "private"]),
              help="The most restricted access level of items the model may see (default: llm.access, else all).")
@click.option("--tool-calls", type=click.Choice(["yes", "no"]),
              help="Whether the model can call tools, whatever llm's model list says (llm.tool_calls).")
@pass_ctx
def llm_grp(c, model, provider, base_url, key_from, password_command, password_name, envs, options, access,
            tool_calls):
    """Ask the knowledge base questions, and plan changes to it, with an LLM (simonw's llm package).

    The model reads the store through a few read-only functions; it never
    runs kb and never writes. Settings come from the [llm] table of your
    config, then the environment (KB_LLM_*, OPENAI_API_KEY, ANTHROPIC_API_KEY
    ...), then these options, the last winning. kb llm settings shows them.
    """
    from .assistant import parse_assignments
    c.llm_given = {"model": model, "provider": provider, "base_url": base_url, "key_from": key_from,
                   "password_command": password_command, "password_name": password_name, "access": access,
                   "tool_calls": tool_calls,
                   "env": parse_assignments(envs, "--env"), "options": parse_assignments(options, "--option")}


llm_grp.order = ["ask", "do", "settings"]


def _llm_session(c, reach=0, only=()):
    """The read-only store, the settings, the model and a reader of the store (and those it reaches)."""
    from . import assistant
    from .federated import stores
    kb = c.readonly_kb()
    s = assistant.settings(kb.cfg.raw, getattr(c, "llm_given", {}))
    m = assistant.model(s)
    reader = assistant.Reader(stores(kb, reach, list(only)), s.get("access"))
    return kb, s, m, reader


def _words(words) -> str:
    text = " ".join(words)
    return sys.stdin.read().strip() if text == "-" else text


def _tool_note(name, args, output):
    shown = ", ".join(f"{k}={v!r}" for k, v in args.items())
    ui.info(f"[{name}({shown}): {len(output)} characters]")


@command(llm_grp, "ask", no_args_is_help=True)
@click.argument("question", nargs=-1, required=True)
@click.option("--no-search", is_flag=True, help="Don't search the store first; leave it to the model's tools.")
@click.option("--no-tools", is_flag=True, help="Give the model only what the first search found.")
@click.option("--reach", default=0, help="Also read neighbor stores up to this many hops away.")
@click.option("--in", "only", multiple=True, help="Also read this neighbor store (repeatable).")
@click.option("-v", "--verbose", is_flag=True, help="Show each tool call the model makes (on stderr).")
@click.option("--json", "json_out", is_flag=True, help="The answer, the model and the IDs it cited, as JSON.")
@pass_ctx
def llm_ask_cmd(c, question, no_search, no_tools, reach, only, verbose, json_out):
    """Answer a question from the knowledge base (QUESTION, or - to read it from stdin).

    kb searches the store for the question first and gives the model what it
    finds; the model may then read on (search, show, read, links, list) by
    tools, if it can call them. It cites item IDs; IDs it cites that the
    store doesn't have are pointed out. The store is opened read-only, and
    nothing is recorded.
    """
    from . import assistant
    kb, s, m, reader = _llm_session(c, reach, only)
    echo = None if json_out else (lambda t: click.echo(t, nl=False))
    r = assistant.ask(m, reader, _words(question), kb.cfg, use_tools=not no_tools, presearch=not no_search,
                      options=s.options, chain_limit=int(s.get("chain_limit") or assistant.ASK_CALLS),
                      presearch_chars=int(s.get("presearch_chars") or assistant.PRESEARCH_CHARS), echo=echo,
                      on_tool=_tool_note if verbose else None)
    if json_out:
        return ui.emit_json(r)
    if not r["text"].endswith("\n"):
        click.echo("")
    if r["unknown"]:
        ui.info(f"kb: cited but not in the store: {', '.join(r['unknown'])}")


@command(llm_grp, "do", no_args_is_help=True)
@click.argument("action", nargs=-1, required=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path),
              help="Write the script to this file (else stdout).")
@click.option("--no-search", is_flag=True, help="Don't search the store first; leave it to the model's tools.")
@click.option("--reach", default=0, help="Also read neighbor stores up to this many hops away.")
@click.option("--in", "only", multiple=True, help="Also read this neighbor store (repeatable).")
@click.option("-v", "--verbose", is_flag=True, help="Show each tool call the model makes (on stderr).")
@click.option("--json", "json_out", is_flag=True, help="The proposal as JSON: steps, why, review, rejected.")
@pass_ctx
def llm_do_cmd(c, action, output, no_search, reach, only, verbose, json_out):
    """Propose the kb command lines that carry out an action (ACTION, or - for stdin), as a script.

    Nothing is run: the result is a bash script for you to read and run (or
    lines to copy). The model reads the store, finds commands and adds steps;
    kb checks each step as it is added (the command and its options parse,
    every item ID exists, no shell syntax, nothing interactive, no approvals
    or relabelling) and tells the model what is wrong. Steps that withdraw,
    overwrite, decide or send knowledge are written commented out, for you to
    decide on. A script that changes anything first takes a snapshot of the
    store (kb store snapshot) and ends with kb check.
    """
    from . import assistant, proposals
    kb, s, m, reader = _llm_session(c, reach, only)
    p = proposals.do(m, main, reader, _words(action), kb.cfg, options=s.options,
                     chain_limit=int(s.get("chain_limit") or assistant.DO_CALLS), presearch=not no_search,
                     presearch_chars=int(s.get("presearch_chars") or assistant.PRESEARCH_CHARS),
                     on_tool=_tool_note if verbose else None)
    if json_out:
        return ui.emit_json(p.as_dict() | {"model": m.model_id})
    text = proposals.script(p, _words(action) if action != ("-",) else "(from stdin)", m.model_id, kb.cfg.name)
    if output:
        output.write_text(text)
        ui.info(f"wrote {output}: read it, then bash {output}")
    else:
        click.echo(text, nl=False)
    review = sum(1 for x in p.steps if x.review)
    ui.info(f"{len(p.steps)} step(s) proposed, {review} for your review"
            + (f"; {len(p.rejected)} rejected along the way (--json shows them)" if p.rejected else ""))


@command(llm_grp, "settings")
@click.option("--check", is_flag=True, help="Also find the model and get its key (shown masked).")
@pass_ctx
def llm_settings_cmd(c, check):
    """The LLM settings in effect and where each comes from (config, environment, command line)."""
    from . import assistant, secrets
    kb = c.readonly_kb()
    s = assistant.settings(kb.cfg.raw, getattr(c, "llm_given", {}))
    if check:
        m = assistant.model(s)
        s.source.setdefault("model", "llm's default")
        s.values["model"] = m.model_id
    rows = s.describe()
    if check:
        rows.append(("tools", "yes" if m.supports_tools else "no (kb llm do needs them)", m.model_id))
        rows.append(("key found", secrets.mask(m.key) if m.key else "none given (llm finds its own, if any)", ""))
    ui.settings_rows(rows)


hook_grp = group("hook", "Entry points for Claude Code and git hooks (they read the event on stdin).", hidden=True)


# -- options shared by commands that make items -----------------------------

def item_options(fn):
    opts = [
        click.option("--title", help="Short title."),
        click.option("--summary", help="1-3 sentences for the next reader (an LLM); not the title again "
                                       "(at most 400 characters)."),
        click.option("--subject", multiple=True, help="Subject path, e.g. detector/tpc/noise (repeatable)."),
        click.option("--tag", "tags", multiple=True, help="Free label (repeatable)."),
        click.option("--runs", multiple=True, help="Valid for runs: N or FIRST-LAST (repeatable)."),
        click.option("--start", help="Valid from (date)."),
        click.option("--end", help="Valid until (date)."),
        click.option("--status", type=click.Choice(["draft", "unverified", "verified", "disputed"])),
        click.option("--access", type=click.Choice(["public", "collaboration", "group", "private"])),
        click.option("--by", help="Observations and configs: who asserted it (person ID or name; claude for "
                                   "your own inference)."),
        click.option("--how", help="Observations and configs: how it was asserted: 'verbal at collab meeting', "
                                   "'elog 5521', 'read <URL>' ..."),
        click.option("--when", help="Observations and configs: when it was asserted (date)."),
        click.option("--creators", multiple=True, help="Author (repeatable)."),
        click.option("--date", help="The date the thing is known by: when it was published, else made (fixed once "
                                     "written). Qualified dates: --dated."),
        click.option("--dated", multiple=True, metavar="QUALIFIER=DATE",
                     help="A qualified date, correctable later (repeatable). QUALIFIER: created, published, "
                          "modified, accessed (read or downloaded), captured (photo, recording)."),
        click.option("--identifier", "identifiers", multiple=True, help="scheme=value: doi=, arxiv=, indico=, inspire= ..."),
        click.option("--evidence", multiple=True, help="Supporting ref or URL (repeatable)."),
        click.option("--related", multiple=True, help="Related ref (repeatable)."),
        click.option("--link", "links", multiple=True, metavar="RELATION=ID",
                     help="A typed link (repeatable). RELATION: supports, contradicts, refines, alternative-to, "
                          "compares-with, uses, part-of, cites, same-as (kb item link --help says what each means)."),
        click.option("--derived-from", "derived_from", multiple=True, help="Input ref, for topics and views (repeatable)."),
        click.option("--license"),
        click.option("--set", "sets", multiple=True, help="Any field: key=value (JSON values parsed; dotted keys nest)."),
        click.option("--via", help="Tool or session making the item (e.g. claude-code)."),
    ]
    for o in reversed(opts):
        fn = o(fn)
    return fn


def _fields(kw) -> dict:
    from .authoring import fields_from_options
    idents = {}
    for item in kw.pop("identifiers", ()):
        if "=" not in item:
            raise KBError(f"--identifier wants scheme=value, got {item!r}")
        k, v = item.split("=", 1)
        idents[k] = v
    return fields_from_options(identifiers=idents, **kw)


def _text(text, text_file):
    if text is not None and text_file is not None:
        raise KBError("give --text or --text-file, not both")
    if text_file is not None:
        return sys.stdin.read() if str(text_file) == "-" else Path(text_file).read_text()
    return text


def _done(kb, rec, json_out=False):
    if json_out:
        ui.emit_json(rec.data)
    else:
        click.echo(rec.id)
        ui.info(f"stored {rec.kind} {rec.id} in {kb.cfg.name}")


# -- making items -------------------------------------------------------------

@command(main, "init")
@click.argument("path", type=click.Path(file_okay=False, path_type=Path), required=False)
@click.option("--scope", default="other", type=click.Choice(["project", "home", "group", "org", "other"]),
              show_default=True, help="What this store holds knowledge for; sets defaults for access, policy, autonomy.")
@click.option("--name", help="Store name (default: directory name, or the project's for ./kb).")
@click.option("--access", type=click.Choice(["public", "collaboration", "group", "private"]),
              help="Who may see this store (default: private for project/home, group for group).")
@click.option("--target", help="Where policy is enacted: a directory (CLAUDE.md, .claude/) or 'user' (~/.claude).")
@click.option("--up", type=click.Path(file_okay=False, exists=True, path_type=Path),
              help="An existing store to link as this one's 'up' neighbor (e.g. your home store).")
@click.option("--no-enact", is_flag=True, help="Select policy but do not enact it yet.")
@pass_ctx
def init_cmd(c, path, scope, name, access, target, up, no_enact):
    """Make PATH a kb store (one SQLite file, kb.sqlite); by default, the store of the store context.

    Without PATH the store goes where the context says (context.NAME.location),
    else in ~/.local/share/kb/contexts/NAME; its policy is enacted in the
    directory the context is named for (the git working tree, by default).

    \b
      kb init --scope project                         # this git working tree's store
      kb init ~/kb --scope home                       # your personal store
      kb init ./kb --scope project --up ~/kb          # a project store beside the working files
      kb init /data/kb/tpc --scope group              # a group store (one writer; shared by bundles)
    """
    from .scaffold import init
    try:
        if path is None:
            from .config import DEFAULT_LOCATED, resolve_context
            here = resolve_context(root=c.root)
            if here.exists:
                raise KBError(f"the context {here.name} has a store already: {here.location} ({here.located_by}); "
                              f"give PATH, or set context.{here.name}.location, to make another")
            path = here.location
            if here.directory is not None:
                name = name or here.directory.name
                if here.located_by == DEFAULT_LOCATED:
                    target = target or str(here.directory)
        for f in init(path, name, access, scope, target, False, not no_enact, up):
            click.echo(f"created {f}")
    except KBError as exc:
        raise click.ClickException(str(exc)) from None


@command(main, "new", no_args_is_help=True, cls=KindHelp)
@click.argument("kind", type=click.Choice(KINDS))
@item_options
@click.option("--text", help="Content (note.md, or page.md for topics).")
@click.option("--text-file", type=click.Path(dir_okay=False, allow_dash=True), help="Content from a file (- for stdin).")
@click.option("--slug", help="Readable ID suffix (person items only).")
@click.option("--from-json", "from_json", type=click.File(), help="Partial item as JSON (- for stdin); kb fills the rest.")
@click.option("--json", "json_out", is_flag=True, help="Print the item as JSON.")
@pass_ctx
def new_cmd(c, kind, text, text_file, slug, from_json, json_out, via, **kw):
    """Make a new item of KIND.

    \b
      kb new observation --title "Noisy run 1234" --summary "..." \\
         --subject detector/tpc/noise --runs 1234 --by per-ann --how "verbal, collab mtg" \\
         --text "Coherent noise elevated on all planes during run 1234."
      kb new config --title ... --set system=production/sim --set 'parameters={"drift_mm_us":1.6}' --start 2025-01-01
      kb new person --slug ann --set name="Ann Example"
    """
    from . import authoring
    kb = c.kb
    fields = _fields(kw)
    if from_json is not None:
        payload = json.load(from_json)
        payload.setdefault("kind", kind)
        if payload["kind"] != kind:
            raise KBError(f"JSON says kind {payload['kind']}, command says {kind}")
        payload = authoring.deep_merge(payload, fields)
        rec = authoring.from_json(kb, payload, _text(text, text_file), via=via)
    else:
        rec = authoring.new(kb, kind, fields, _text(text, text_file), slug=slug, via=via)
    _done(kb, rec, json_out)


@command(main, "add", no_args_is_help=True, cls=KindHelp)
@click.argument("sources", nargs=-1)
@click.option("--kind", default="document", type=click.Choice(["document", "dataset", "config", "snapshot", "software", "observation"]),
              show_default=True)
@click.option("-n", "--note", "note_text", metavar="TEXT",
              help="Add a brief text note instead of files (- reads it from stdin); title, summary, creator and date "
                   "are filled in.")
@item_options
@click.option("--place", "mode", default="auto", show_default=True,
              type=click.Choice(["auto", "db", "cas", "content", "local", "datalad", "none"]),
              help="Where content goes: auto = left in its DataLad dataset if committed there, else in the store "
                   "if small, else the content store (cas), else the store's content dataset, else local-only.")
@click.option("--cas", "cas_name", help="Content store (cas) to use (default: 'default').")
@click.option("--url", help="Canonical URL of a single local file (e.g. Indico behind SSO).")
@click.option("--no-fetch", is_flag=True, help="Record URLs without downloading (no hash).")
@click.option("--supersedes", "supersedes", help="This is a new version of that item.")
@click.option("--extract/--no-extract", default=True, show_default=True,
              help="Extract text from a PDF, slides and the like (when a transform is available), for search.")
@click.option("--page/--no-page", default=True, show_default=True,
              help="Keep a web page also as one self-contained file, what it loads inlined (rendition 'page'; "
                   "needs monolith).")
@click.option("--force", is_flag=True, help="Add even if an identifier is already in this store.")
@click.option("--target", type=click.Path(),
              help="Copy the file(s) here (a directory: one that exists, or a path ending in /; else the new file's path). In a source (a DataLad dataset, a "
                   "git repository or filesystem tree described here) the source takes it in: datalad save, git commit.")
@click.option("--no-guess", is_flag=True, help="Don't look for metadata in the files or at arXiv.")
@click.option("--default", "defaults", multiple=True, metavar="KEY=VALUE",
              help="A field's value when neither the options nor the metadata found give it (repeatable; values "
                   "as --set), e.g. --default doctype=other --default 'creators=[\"example.org\"]'.")
@click.option("--spider", is_flag=True,
              help="URL is a web document of many pages (a user guide, a manual): read it and the pages it links to "
                   "within its scope, each a document part-of one for the whole; --target lays out their "
                   "self-contained copies as the site is, linked to each other.")
@click.option("--scope", metavar="URL", help="With --spider: the URL under which pages are taken (default: the "
                                              "directory of the URL given).")
@click.option("--exclude", multiple=True, metavar="PATTERN",
              help="With --spider: a shell pattern of paths within the scope not to read (repeatable), "
                   "e.g. 'search.html', '_sources/*'.")
@click.option("--mirror", "mirror_files", is_flag=True,
              help="With --spider and --target: keep the pages as served and each file they load (styles, scripts, "
                   "images, fonts) as files laid out as the site is, as wget -r -p does, saved at once (one "
                   "datalad save); no self-contained copies.")
@click.option("--max-pages", default=200, show_default=True, help="With --spider: read at most this many pages.")
@click.option("--delay", default=0.2, show_default=True, help="With --spider: seconds between requests.")
@click.option("--no-check-certificate", "insecure", is_flag=True,
              help="Don't verify HTTPS certificates when fetching (as wget --no-check-certificate), e.g. for a "
                   "server that leaves its intermediate certificate out of its chain. Content is still hashed.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def add_cmd(c, sources, kind, note_text, mode, cas_name, url, no_fetch, supersedes, extract, page, force, target,
            no_guess, defaults, spider, scope, exclude, mirror_files, max_pages, delay, insecure, json_out, via, **kw):
    """Add files or URLs as a new primary item (default kind: document).

    Metadata is looked for in what is added, and given options override
    it: an arXiv URL (or --identifier arxiv=ID, or an arXiv ID on a PDF's
    first page) gives title, authors, date, abstract and more from arXiv; a
    PDF its document information and DOI; an image its EXIF. kb says what
    it found; --no-guess turns this off.

    \b
      kb add --note "TPC noise rose after the 10-28 HV trip; check grounding."   # a brief note
      kb add https://arxiv.org/abs/2601.01234            # everything from arXiv; the PDF is added
      kb add slides.pdf --url https://indico.example/... --set doctype=presentation \\
         --title "TPC noise update" --summary "..." --creators "A. Person" --date 2026-10-28
      kb add slides.pdf --target ~/data/talks/          # copied into a dataset there, and datalad saved
      kb add noise.csv make_noise.py --kind dataset --set format=csv --title ... --runs 1200-1300
      kb add https://example.org/guide/ --spider --target ~/data/docs/guide/ \
         --set doctype=manual --creators "The Team" --set version=1.2 --exclude search.html
    """
    from . import content
    with content.no_check_certificate(insecure):
        _add(c, sources, kind, note_text, mode, cas_name, url, no_fetch, supersedes, extract, page, force, target,
             no_guess, defaults, spider, scope, exclude, mirror_files, max_pages, delay, json_out, via, **kw)


def _add(c, sources, kind, note_text, mode, cas_name, url, no_fetch, supersedes, extract, page, force, target,
         no_guess, defaults, spider, scope, exclude, mirror_files, max_pages, delay, json_out, via, **kw):
    from . import authoring, transforms
    kb = c.kb
    fields = _fields(kw)
    defaults = authoring.parse_set(defaults)
    if supersedes:
        fields["supersedes"] = [kb.get(supersedes).id]
    if spider:
        return _add_spider(kb, sources, kind, note_text, url, no_fetch, fields, scope=scope, exclude=exclude,
                           max_pages=max_pages, delay=delay, target=target, page=page, extract=extract,
                           mirror_files=mirror_files, defaults=defaults,
                           mode=mode, cas_name=cas_name, force=force, via=via, json_out=json_out)
    if scope or exclude or mirror_files:
        raise KBError("--scope, --exclude and --mirror go with --spider")
    if note_text is not None:
        if sources:
            raise KBError("give --note or files/URLs, not both")
        if kind != "document":
            raise KBError("a note is a document; drop --kind")
        rec = authoring.add_note(kb, sys.stdin.read() if note_text == "-" else note_text, fields, via=via)
        return _done(kb, rec, json_out)
    if not sources:
        raise KBError("nothing to add: give files or URLs, or --note TEXT")
    rec = authoring.add(kb, kind, list(sources), fields, mode=mode, cas_name=cas_name, url=url,
                        fetch=not no_fetch, force=force, via=via, target=target, guess=not no_guess,
                        defaults=defaults)
    if extract:
        made, failed = transforms.extract_missing(kb, rec)
        for r in made:
            ui.info(f"extracted {rec.id}#{r['name']} from #{r['derived_from']} with {r['transform']['name']}")
        for why in failed:
            ui.info(f"warning: text not extracted: {why} (kb doctor unextracted retries)")
        rec = kb.get(rec.id)
    if page:
        # a local page's styles and images are found next to the file given, not next to kb's copy
        bases = {r["name"]: Path(src).expanduser().resolve().as_uri()
                 for src, r in zip(sources, rec.renditions) if "://" not in src}
        made, failed = transforms.page_missing(kb, rec, bases)
        for r in made:
            ui.info(f"made {rec.id}#{r['name']} from #{r['derived_from']} with {r['transform']['name']}"
                    + (f" ({len(r['transform']['options']['missing'])} resource(s) missing)"
                       if r["transform"].get("options", {}).get("missing") else ""))
        for why in failed:
            ui.info(f"warning: no self-contained page made: {why} (kb rendition extract ID --transform monolith retries)")
        rec = kb.get(rec.id)
    _done(kb, rec, json_out)


def _add_spider(kb, sources, kind, note_text, url, no_fetch, fields, *, json_out, **kw):
    from . import spider
    if len(sources) != 1 or "://" not in sources[0] or note_text is not None:
        raise KBError("--spider takes one URL: the web document's first page")
    if kind != "document" or url or no_fetch:
        raise KBError("--spider makes documents from what it reads: drop --kind, --url and --no-fetch")
    got = spider.add(kb, sources[0], fields, **kw)
    for why in got.failed:
        ui.info(f"warning: {why}")
    ui.info(f"{got.whole.id}: {len(got.pages)} page(s), each part-of it"
            + (f"; {len(got.crawl.files)} file(s) they load kept beside them" if got.crawl.files else "")
            + (f"; {len(got.crawl.skipped)} link(s) not taken (kb item content {got.whole.id} pages)"
               if got.crawl.skipped else ""))
    _done(kb, got.whole, json_out)


@command(item_grp, "supersede", no_args_is_help=True)
@click.argument("ref")
@item_options
@click.option("--text", help="The corrected content.")
@click.option("--text-file", type=click.Path(dir_okay=False, allow_dash=True))
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def supersede_cmd(c, ref, text, text_file, json_out, via, **kw):
    """Correct an item: a new one that supersedes REF (fields inherited unless given)."""
    from .authoring import supersede
    kb = c.kb
    _done(kb, supersede(kb, ref, _fields(kw), _text(text, text_file), via=via), json_out)


@command(item_grp, "retract", no_args_is_help=True)
@click.argument("ref")
@click.option("--reason", required=True, help="Why it is withdrawn.")
@click.option("--by", help="Who withdraws it.")
@click.option("--evidence", multiple=True)
@click.option("--via")
@pass_ctx
def retract_cmd(c, ref, reason, by, evidence, via):
    """Withdraw REF without replacement (writes a retraction observation)."""
    from .authoring import retract
    kb = c.kb
    fields = {}
    if by:
        fields["asserted_by"] = [{"who": by}]
    if evidence:
        fields["evidence"] = list(evidence)
    _done(kb, retract(kb, ref, reason, fields, via=via))


def _relations_help() -> str:
    from .graph import RELATIONS
    return "\n".join(f"  {k:<15} {v[1]} (seen from the other: {v[0]})" for k, v in RELATIONS.items())


@command(item_grp, "link", no_args_is_help=True)
@click.argument("ref")
@click.argument("relation", type=click.Choice(["supports", "contradicts", "refines", "alternative-to",
                                               "compares-with", "uses", "part-of", "cites", "same-as"]))
@click.argument("other")
@click.option("--note", help="Why, in a few words.")
@click.option("--remove", is_flag=True, help="Remove the link instead.")
@pass_ctx
def item_link_cmd(c, ref, relation, other, note, remove):
    """Link REF to OTHER by RELATION (what REF is to OTHER); OTHER shows it under the inverse name.

    \b
    Relations:
    {relations}

    \b
      kb item link obs-a supports obs-b
      kb item link obs-lancedb alternative-to obs-sqlite-vec --note "embedded, own storage"
      kb item links obs-b            # its links, both ways
    """
    from .graph import link
    rec = link(c.kb, ref, relation, other, note, remove)
    click.echo(rec.id)


item_link_cmd.help = item_link_cmd.help.replace("{relations}", _relations_help())


@command(item_grp, "similar", no_args_is_help=True)
@click.argument("refs", nargs=-1, required=True)
@click.option("--limit", default=10, show_default=True)
@click.option("--old", "include_old", is_flag=True, help="Include superseded and retracted items.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def item_similar_cmd(c, refs, limit, include_old, json_out):
    """Items like REFS, by meaning: their own vectors are the query (what they have not got is embedded
    first, if an embedding service is set up). Without embeddings, by the words of their titles and
    summaries; kb says which."""
    from .search import similar
    kb = c.kb
    got = similar(kb, [kb.get(r).id for r in refs], limit, include_old)
    if json_out:
        return ui.emit_json(got)
    ui.info(got["note"])
    ui.item_list(got["rows"], long=True)


@command(item_grp, "links", no_args_is_help=True)
@click.argument("ref")
@click.option("--depth", default=1, show_default=True, help="Follow links this many steps.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def item_links_cmd(c, ref, depth, json_out):
    """REF's place in the graph: what it links to and what links to it (corrections, evidence, derivation,
    related, typed links), each named from REF's side."""
    from .graph import neighbours
    from .ids import parse_ref
    kb = c.kb
    ident = kb.get(parse_ref(ref)[0]).id
    rows = neighbours(kb, ident, depth)
    if json_out:
        return ui.emit_json(rows)
    for e in rows:
        rec = kb.items.get(e["other"])
        title = rec.data.get("title", "") if rec else "(not in this store)"
        pad = "  " * (e["depth"] - 1)
        click.echo(f"{pad}{e['item'] if e['depth'] > 1 else ''}{' ' if e['depth'] > 1 else ''}"
                   f"{e['label']:<16} {e['other']:<16} {title}")
    if not rows:
        ui.info("no links")


@command(item_grp, "set", no_args_is_help=True)
@click.argument("ref")
@click.argument("assignments", nargs=-1)
@click.option("--add", "adds", multiple=True, help="Append to a list field: key=value.")
@click.option("--remove", "removes", multiple=True, help="Remove from a list field: key=value.")
@click.option("--replace-ref", multiple=True, help="OLD=NEW in derived_from, evidence and related.")
@pass_ctx
def set_cmd(c, ref, assignments, adds, removes, replace_ref):
    """Change fields of an item, within policy (key=value; key=null deletes).

    On primary items only status, subject, tags, summary, evidence, related,
    identifiers and license may change; the rest needs kb item supersede.
    """
    from .edit import set_fields
    rec = set_fields(c.kb, ref, assignments, adds, removes, replace_ref)
    click.echo(rec.id)


@command(rendition_grp, "add", no_args_is_help=True)
@click.argument("ref")
@click.argument("file", type=click.Path(dir_okay=False, exists=True, path_type=Path))
@click.option("--name", help="Rendition name (default: file stem).")
@click.option("--role", default="derived", type=click.Choice(["derived", "metadata", "content", "original"]), show_default=True)
@click.option("--fidelity", type=click.Choice(["lossless", "extracted", "llm"]))
@click.option("--from", "source", help="Rendition it was derived from.")
@click.option("--tool", help="What made it, e.g. claude-opus-5-5.")
@click.option("--media-type")
@click.option("--notes")
@pass_ctx
def rendition_add_cmd(c, ref, file, name, role, fidelity, source, tool, media_type, notes):
    """Register FILE as a rendition of REF (held in the store if small, else in the content store)."""
    from .edit import add_rendition
    r = add_rendition(c.kb, ref, file, name, role, fidelity, source, tool, media_type, notes)
    click.echo(f"{c.kb.get(ref).id}#{r['name']}")


@command(artifact_grp, "list")
@click.option("--doctype", "doctypes", multiple=True, type=click.Choice(["technote", "demo", "notebook"]),
              help="Only these doctypes (repeatable).")
@click.option("--stale", "stale_only", is_flag=True, help="Only those whose inputs changed.")
@click.option("--all", "include_old", is_flag=True, help="Include superseded versions.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def artifact_list_cmd(c, doctypes, stale_only, include_old, json_out):
    """The store's artifacts: what each is, how much of its making is recorded, its inputs, and whether
    it is stale (an input changed since it was made).

    An artifact is a document of doctype technote, demo or notebook, made
    here, with the items it presents as its inputs:

    \b
      kb add note.pdf --set doctype=technote --set provenance=cited --derived-from obs-… --derived-from dat-… ...
      kb artifact list --stale
      kb open doc-…                     # a demo opens in your browser, from its source
    """
    from .artifacts import listing
    rows = listing(c.kb, doctypes, stale_only, include_old)
    if json_out:
        return ui.emit_json(rows)
    for r in rows:
        flag = "STALE " if r["stale"] else ""
        click.echo(f"{r['id']:<16} {r['doctype'] or '-':<9} {r['provenance']:<11} {flag}{r['title']}")
        extra = [f"{r['inputs']} input(s)"] + ([f"made with {', '.join(r['made_with'])}"] if r["made_with"] else [])
        click.echo(f"{'':<16} {'; '.join(extra)}" + (f"; {r['stale'][0]}" if r["stale"] else ""))
    if not rows:
        ui.info("no artifacts (documents of doctype technote, demo or notebook)")


@command(artifact_grp, "start", no_args_is_help=True)
@click.argument("path", type=click.Path(file_okay=False, path_type=Path))
@click.option("--title", required=True, help="What the artifact is to be.")
@click.option("--no-prompts", is_flag=True, help="Don't keep the prompts given to an LLM here.")
@click.option("--largefiles", metavar="SIZE", help="Annex only files above SIZE (default 1MB, or the setting "
                                                    "workspace.largefiles); smaller files are plain git.")
@click.option("--ignore", multiple=True, metavar="PATTERN", help="Also ignore this .gitignore pattern (repeatable).")
@pass_ctx
def artifact_start_cmd(c, path, title, no_prompts, largefiles, ignore):
    """Make PATH an artifact workspace: a DataLad dataset (made if PATH is new, used if it is one) where an
    artifact is made.

    A new dataset is set up so annex stays out of the way: only files
    above 1MB are annexed, they are unlocked (writable, not read-only
    links), and build products (*.o *.so *.a, build/, /bin /lib /include,
    ...) are ignored. To make a directory that already holds work a
    workspace: kb artifact adopt.

    Work there as usual. kb notes, without being asked, what it gives you
    to read there (the artifact's inputs), what you run with kb artifact
    run, and (with kb's hooks) the prompts and edits of an LLM session.
    There is no workspace to switch to or from: kb finds it from the
    working directory. When the artifact is ready: kb artifact finish.

    \b
      kb artifact start ~/work/noise-note --title "TPC noise after the grounding fix"
      cd ~/work/noise-note
    """
    from .artifacts import start
    ws, data = start(c.kb, path, title, prompts=not no_prompts, largefiles=largefiles, ignore=ignore)
    click.echo(str(ws))
    ui.info(f"artifact workspace {data['id']} ({data['title']}); its dataset is source {data['source']}")


@command(artifact_grp, "adopt", no_args_is_help=True)
@click.argument("path", type=click.Path(file_okay=False, exists=True, path_type=Path))
@click.option("--title", help="What the artifact is to be (default: the directory's name).")
@click.option("--no-prompts", is_flag=True, help="Don't keep the prompts given to an LLM here.")
@click.option("--largefiles", metavar="SIZE", help="Annex only files above SIZE (default 1MB, or the setting "
                                                    "workspace.largefiles); smaller files are plain git.")
@click.option("--ignore", multiple=True, metavar="PATTERN", help="Also ignore this .gitignore pattern (repeatable).")
@pass_ctx
def artifact_adopt_cmd(c, path, title, no_prompts, largefiles, ignore):
    """Make the existing directory PATH an artifact workspace, around the work that is there.

    Nothing is moved or changed. kb makes the directory a DataLad dataset
    (or uses the git repository or dataset it is) and sets it up so annex
    stays out of the way: only files above 1MB are annexed, they are
    unlocked (writable, not read-only links), and build products (*.o
    *.so *.a, build/, /bin /lib /include /install, LaTeX leftovers ...) are
    ignored. Git repositories nested in it (clones with their own history
    and remotes) are ignored too, and their remotes and commits noted
    (.kb-artifact/repos.json; finish keeps the note current). What is
    there is then saved. Add patterns with --ignore, or for all
    workspaces: kb config set workspace.ignore '["*.root"]'.

    Run again on a workspace, it refreshes the settings and picks up new
    clones. Your own git ignore rules (~/.config/git/ignore) still
    apply: kb says nothing of the files they hide, so check
    git status --ignored for files you expected.

    \b
      kb artifact adopt ~/dune/xero/topics/noise --title "Noise in the xenon runs"
      git -C ~/dune/xero/topics/noise status --ignored
    """
    from .artifacts import adopt
    r = adopt(c.kb, path, title, prompts=not no_prompts, largefiles=largefiles, ignore=ignore)
    click.echo(str(r["workspace"]))
    for line in r["done"]:
        ui.info(line)
    ui.info(f"artifact workspace {r['data']['id']} ({r['data']['title']}); its dataset is source {r['data']['source']}")


@command(artifact_grp, "status")
@pass_ctx
def artifact_status_cmd(c):
    """The artifact workspace here (from the working directory), and what its journal holds so far."""
    from . import journal
    from .artifacts import _journals, _here
    ws = _here()
    data = journal.read_workspace(ws)
    here, store = _journals(c.kb, ws)
    counts: dict[str, int] = {}
    for e in here:
        counts[e.get("kind", "?")] = counts.get(e.get("kind", "?"), 0) + 1
    click.echo(f"{ws}\t{data['title']}")
    ui.info(f"started {data['started'][:16]}; " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items()))
            + (f"; {len(store)} entries elsewhere in the same sessions" if store else "")
            + (f"; finished as {data['artifact']}" if data.get("artifact") else ""))


@command(artifact_grp, "run", no_args_is_help=True)
@click.argument("command", nargs=-1, required=True)
@click.option("--input", "inputs", multiple=True, metavar="REF",
              help="An item (or ID#NAME) the command reads: copied into inputs/ and declared (repeatable).")
@click.option("--output", "outputs", multiple=True, help="A file the command makes (repeatable; else what changed).")
@click.option("-m", "--message", help="The commit message.")
@pass_ctx
def artifact_run_cmd(c, command, inputs, outputs, message):
    """Run COMMAND in the artifact workspace under datalad run, recording what it read and made.

    \b
      kb artifact run --input dat-… -- python fit.py inputs/dat-…-noise.csv
      kb artifact run -- latexmk -pdf note.tex
    """
    from .artifacts import run
    r = run(c.kb, list(command), list(inputs), list(outputs), message)
    click.echo(r["commit"] or "(nothing changed)")
    ui.info(f"ran {r['command']}" + (f"; made {', '.join(r['outputs'][:5])}" if r["outputs"] else ""))


@command(artifact_grp, "inputs")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def artifact_inputs_cmd(c, json_out):
    """The items read while making the artifact here: its candidate inputs, for kb artifact finish.

    'here' means read in the workspace; 'session' means read elsewhere in
    the same session (kept only with finish --with-session). Prune with
    finish --drop ID; add one with finish --input ID.
    """
    from .artifacts import candidates
    rows = candidates(c.kb)
    if json_out:
        return ui.emit_json(rows)
    for r in rows:
        click.echo(f"{r['id']:<16} {r['where']:<8} {r['reads']:>3}x {','.join(r['how']):<14} {r['title']}")
    if not rows:
        ui.info("nothing read here yet")


@command(artifact_grp, "finish", no_args_is_help=True)
@click.argument("output", type=click.Path(dir_okay=False, exists=True, path_type=Path))
@item_options
@click.option("--doctype", type=click.Choice(["technote", "demo", "notebook"]),
              help="Default: the sidecar's, else technote.")
@click.option("--published-at", metavar="URL", help="Where it is published (a claude.ai artifact's URL, say): "
                                                    "kept as an identifier.")
@click.option("--drop", multiple=True, metavar="ID", help="Not an input after all (repeatable).")
@click.option("--input", "add", multiple=True, metavar="ID", help="An input kb didn't see read (repeatable).")
@click.option("--with-session", is_flag=True, help="Also what was read elsewhere in the same sessions.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def artifact_finish_cmd(c, output, doctype, published_at, drop, add, with_session, json_out, via, **kw):
    """Harvest the workspace: OUTPUT (its PDF, or its demo's page) becomes an artifact document.

    Its inputs are the items read in the workspace (kb artifact inputs;
    --drop, --input, --with-session adjust them), pinned as they are now. Its
    process record (the 'process' rendition: reads, runs, LLM sessions,
    commits; kb artifact steps ID) says how it was made, and its provenance
    is 'recorded' if it has runs or LLM steps, else 'cited'. Prompts given
    here become prompt documents, part of it. Finishing again makes a new
    version that supersedes the last.

    A note's sidecar, note.toml (or NAME.note.toml beside OUTPUT), gives
    defaults for the fields (title, summary, subject, creators, date,
    doctype, tags, identifiers, published_at), the inputs it presents
    (inputs = ["obs-…"]) and, for the record, its source files and build
    command. Options override it.

    \b
      kb artifact finish note.pdf --summary "..." --creators "A. Person" --date 2026-11-02 --subject ...
      kb artifact finish site/index.html --doctype demo --drop obs-… --summary ...
    """
    from .artifacts import finish
    fields = _fields(kw)
    if doctype:
        fields["doctype"] = doctype
    r = finish(c.kb, output, fields, list(drop), list(add), with_session, published_at=published_at)
    if json_out:
        return ui.emit_json(r)
    click.echo(r["artifact"])
    ui.info(f"{len(r['inputs'])} input(s), {len(r['process']['steps'])} step(s), provenance "
            f"{r['process']['level']}" + (f", {len(r['prompts'])} prompt document(s)" if r["prompts"] else ""))


@command(artifact_grp, "steps", no_args_is_help=True)
@click.argument("ref")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def artifact_steps_cmd(c, ref, json_out):
    """How an artifact was made: the steps of its process record (reads, runs, LLM sessions, commits)."""
    from .artifacts import steps_view
    p = steps_view(c.kb, ref)
    if json_out:
        return ui.emit_json(p)
    click.echo(f"{p['title']}: provenance {p['level']}, workspace {p['workspace']}")
    for s in p["steps"]:
        if s["type"] == "kb":
            line = f"read {len(s['reads'])} item(s): " + ", ".join(r.split("@")[0] for r in s["reads"][:6])
        elif s["type"] == "code":
            line = f"ran {s['command']} ({s['commit'][:8]}) -> {', '.join(s['outputs'][:4]) or '-'}"
        elif s["type"] == "llm":
            line = (f"LLM session {str(s['session'])[:8]} ({s.get('model') or 'model not recorded'}): "
                    f"{s['prompts']} prompt(s), edited {', '.join(s['files'][:4]) or 'nothing'}")
        else:
            line = f"commit {s['commit'][:8]} by {s.get('author')}: {s.get('message', '')}"
        click.echo(f"  {s['id']:<4} {s['type']:<6} {line}")
    if p.get("wrote"):
        click.echo(f"  wrote {', '.join(p['wrote'])}")


@command(rendition_grp, "summary", no_args_is_help=True)
@click.argument("ref")
@click.argument("file", type=click.Path(dir_okay=False, exists=True, path_type=Path))
@click.option("--model", help="The model that wrote it (default: the co-author, $KB_COAUTHOR).")
@pass_ctx
def rendition_summary_cmd(c, ref, file, model):
    """Record FILE, an LLM's summary of an item, as its rendition 'summary' (replacing an earlier one).

    REF is ID (its original, else its content) or ID#NAME. The summary is
    indexed like extracted text (a hit says in #summary), and goes stale
    when what it summarizes changes; kb doctor then asks for a new one.
    kb writes no summaries itself: an LLM does, and registers it here.

    \b
      kb rendition summary doc-… summary.md --model claude-opus-5-5
    """
    from .edit import set_summary
    r = set_summary(c.kb, ref, file, model)
    click.echo(f"{c.kb.get(ref.split('#')[0]).id}#{r['name']}")


@command(rendition_grp, "locate", no_args_is_help=True)
@click.argument("ref")
@click.option("--cas", "cas_name", help="Copy into this content store (the default one if neither option is given).")
@click.option("--url", help="Add this URL as a mirror (fetched and hash-checked).")
@click.option("--file", type=click.Path(dir_okay=False, exists=True, path_type=Path),
              help="Local copy to store, when the content is not reachable otherwise.")
@pass_ctx
def rendition_locate_cmd(c, ref, cas_name, url, file):
    """Add a mirror (content-store copy or URL) to rendition REF = ID#NAME; content must match its hash."""
    from .edit import add_location
    loc = add_location(c.kb, ref, cas_name, url, file)
    click.echo(json.dumps(loc))


@command(rendition_grp, "extract", no_args_is_help=True)
@click.argument("ref", required=False)
@click.option("--from", "source", help="Source rendition (default: the first original).")
@click.option("--transform", help="Transform name (see kb rendition transforms).")
@click.option("--name", help="Name of the derived rendition (default: text; page for a page transform).")
@click.option("--force", is_flag=True, help="Redo even if up to date.")
@click.option("--stale", "all_stale", is_flag=True, help="Redo every stale derived rendition.")
@pass_ctx
def extract_cmd(c, ref, source, transform, name, force, all_stale):
    """Derive a text (or summary) rendition from REF's original.

    \b
      kb rendition extract doc-123                       # text, for search
      kb rendition extract doc-123 --transform monolith  # a web page made self-contained: #page
    """
    from . import graph, transforms
    kb = c.kb
    if all_stale:
        for s in graph.stale_renditions(kb):
            rec = kb.get(s.id)
            r = rec.rendition(s.rendition)
            transforms.extract(kb, rec, r["derived_from"], r["transform"]["name"], s.rendition, force=True)
            click.echo(f"{s.id}#{s.rendition}")
        return
    if not ref:
        raise KBError("give an item or --stale")
    r = transforms.extract(kb, kb.get(ref), source, transform, name, force)
    click.echo(f"{kb.get(ref).id}#{r['name']}")
    ui.info(f"{r['transform']['name']} {r['transform'].get('version', '')}: {r['size']} bytes, fidelity {r['fidelity']}")


@command(rendition_grp, "transforms")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def transforms_cmd(c, json_out):
    """List transforms and whether they are available here."""
    from .transforms import registry
    rows = [{"name": t.name, "available": t.available(), "purpose": t.purpose, "fidelity": t.fidelity,
             "output": t.output_type, "media_types": list(t.media_types), "description": t.description}
            for t in registry(c.kb)]
    if json_out:
        return ui.emit_json(rows)
    for r in rows:
        mark = "yes" if r["available"] else "no "
        click.echo(f"{r['name']:<14} {mark}  {r['description']}")
        click.echo(f"{'':<19} {', '.join(r['media_types'])}")


# -- reading ------------------------------------------------------------------

@command(main, "show", no_args_is_help=True)
@click.argument("ref")
@click.option("--format", "fmt", default="text", show_default=True,
              type=click.Choice(["text", "md", "llm", "json", "view"]),
              help="text/md: for people; llm: compact markdown with the full content; json: the item JSON; "
                   "view: the rendered view model as JSON.")
@click.option("--json", "fmt", flag_value="json", help="Same as --format json.")
@click.option("--depth", default=4, show_default=True, help="How deep to unfold nested knowledge sets.")
@pass_ctx
def show_cmd(c, ref, fmt, depth):
    """One item: facts, links, where the material is, an excerpt (sets: as a tree)."""
    from . import render as r
    kb = c.kb
    rec = kb.get(ref)
    _served(kb, [rec.id], "show")
    if fmt == "json":
        return ui.emit_json(rec.data)
    if fmt == "llm":
        from .context import _Out, _item_context
        return click.echo(_item_context(kb, rec, _Out(10**9)), nl=False)
    look = r.Lookup(kb)
    v = r.item_view(rec, look, kb, kb.cfg.raw)
    if rec.kind == "kset":
        v["tree"] = r.tree_view(rec.data, look, depth)
    if fmt == "view":
        return click.echo(r.to_json(v))
    click.echo(r.item_text(v, md=fmt == "md"))
    if rec.kind == "kset":
        click.echo("")
        click.echo("\n".join(r._tree_lines(v["tree"])))


@command(main, "open", no_args_is_help=True)
@click.argument("ref")
@click.option("--text", is_flag=True, help="Open the text (as extracted from the file, and searched) instead.")
@click.option("--print", "print_only", is_flag=True, help="Only print the file's path; open nothing.")
@click.option("--no-fetch", is_flag=True, help="Only what is here: don't download or datalad get.")
@pass_ctx
def open_cmd(c, ref, text, print_only, no_fetch):
    """Open an item's file with the application your desktop uses for its type.

    REF is an item (its original: for a hit in extracted text, the file the
    text came from) or ID#NAME (that rendition). Content not on this machine
    is fetched first (a download, or datalad get). The path is printed.
    The opener is the first of open.rules in your config whose environment
    matches (an SSH session, say), else open.command, else xdg-open (open
    on macOS); one with terminal = true runs in this terminal.

    \b
      kb open doc-wyy1zah3qt            # the image, in your image viewer
      kb open doc-wyy1zah3qt --text     # the text read from it
      kb open doc-…#slides --print      # just the path, for other tools
    """
    from . import opener
    rec, r, path = opener.path(c.kb, ref, text, fetch=not no_fetch)
    _served(c.kb, [f"{rec.id}#{r['name']}"], "open")
    click.echo(str(path))
    if not print_only:
        how = opener.choose_opener(c.kb)
        ui.info(f"opening {rec.id}#{r['name']} ({r['media_type']}) with {' '.join(how.command or ['the association'])}"
                f" ({how.why})")
        opener.launch(c.kb, path, how)


@command(main, "ls")
@click.option("--kind", type=click.Choice(KINDS))
@click.option("--subject", help="Subject path or prefix.")
@click.option("--runs", help="Overlapping run range: N or FIRST-LAST.")
@click.option("--status", type=click.Choice(["draft", "unverified", "verified", "disputed"]))
@click.option("--since", help="Created on or after (date).")
@click.option("--all", "include_old", is_flag=True, help="Include superseded and retracted items.")
@click.option("--limit", type=int)
@click.option("-l", "--long", is_flag=True, help="Show when each item was created (local time) and its summary.")
@click.option("-t", "by_time", is_flag=True, help="Order by when items were created, newest first.")
@click.option("-r", "--reverse", is_flag=True, help="Reverse the order (with -t: oldest first).")
@click.option("--tag", "tags", multiple=True, help="Only items with this tag (repeatable: all of them).")
@click.option("--subjects", is_flag=True, help="List subject paths in use, with counts.")
@click.option("--tags", "list_tags", is_flag=True, help="List tags in use, with counts.")
@click.option("--reach", default=0, help="Also list neighbor stores up to this many hops away.")
@click.option("--in", "only", multiple=True, help="Also list this neighbor store (repeatable).")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def ls_cmd(c, kind, subject, runs, status, since, include_old, limit, long, by_time, reverse, tags, subjects,
           list_tags, reach, only, json_out):
    """List items (current ones unless --all), by title; -t: newest first; -r reverses.

    As with ls, --limit takes the first ones of the listing:
    kb ls -t --limit 10 lists the ten newest items.
    """
    from . import query
    from .context import parse_run_window
    kb = c.kb
    if subjects or list_tags:
        counts = query.subjects(kb) if subjects else query.tags(kb)
        if json_out:
            return ui.emit_json(counts)
        for subj, n in counts.items():
            click.echo(f"{n:>5}  {subj}")
        return
    order = "time" if by_time else "title"
    if reach or only:
        from .federated import ls
        rows = ls(kb, reach, list(only), kind=kind, subject=subject, runs=parse_run_window(runs), status=status,
                  include_old=include_old, since=since, limit=limit, tags=tags, order=order, reverse=reverse)
        if json_out:
            return ui.emit_json(rows)
        return ui.item_list(rows, long, with_store=True, created=long)
    rows = query.ls(kb, kind, subject, parse_run_window(runs), status, include_old, since, limit, tags, order, reverse)
    if json_out:
        return ui.emit_json(rows)
    ui.item_list(rows, long, created=long)


@command(main, "search", no_args_is_help=True)
@click.argument("words", nargs=-1, required=True)
@click.option("-s", "--semantic", "mode", flag_value="semantic", help="Match meaning (needs kb store embed).")
@click.option("--hybrid", "mode", flag_value="hybrid", help="Fuse word and meaning matches.")
@click.option("--all", "include_old", is_flag=True, help="Include superseded items.")
@click.option("--limit", default=20, show_default=True)
@click.option("--reach", default=0, help="Also search neighbor stores up to this many hops away.")
@click.option("--in", "only", multiple=True, help="Also search this neighbor store (repeatable).")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def search_cmd(c, words, mode, include_old, limit, reach, only, json_out):
    """Search titles, summaries, subjects and the text of items (words; a trailing * matches a prefix).

    Text means each item's text renditions that are here: notes and pages,
    text files, and text extracted from PDFs, slides and the like (kb add
    extracts it). A hit in such text names the rendition (#text) and the
    original it came from. --semantic matches meaning (kb store embed
    first); --hybrid fuses both rankings (reciprocal rank fusion).
    """
    from .federated import search
    rows = search(c.kb, " ".join(words), mode or "text", limit, include_old, reach, list(only))
    if json_out:
        return ui.emit_json(rows)
    if not rows:
        ui.info("no matches" + ("" if mode in ("semantic", "hybrid") else
                                " (words are matched as they are, a trailing * for prefixes; "
                                "-s searches by meaning, if embeddings are set up)"))
    some = False
    for r in rows:
        if r.get("match") == "some" and not some:
            some = True
            click.echo("-- items with some of the words:")
        click.echo(ui.item_line(r, store=r["store"] if (reach or only) else None))
        pad = "" .ljust(29 if (reach or only) else 16)
        if r.get("rendition"):
            mt = f" ({r['media_type']})" if r.get("media_type") else ""
            src = (f", from #{r['from']}" + (f" ({r['from_media_type']})" if r.get("from_media_type") else "")
                   if r.get("from") else "")
            click.echo(f"{pad} in #{r['rendition']}{mt}" + (f", page {r['page']}" if r.get("page") else "") + src)
        if r.get("snip"):
            click.echo(f"{pad} {' '.join(r['snip'].split())}")


@command(main, "context", no_args_is_help=True)
@click.argument("target", nargs=-1, required=True)
@click.option("--runs", help="Only items valid for these runs: N or FIRST-LAST.")
@click.option("--budget", default=12000, show_default=True, help="Maximum characters of output.")
@click.option("--reach", default=0, help="Also include neighbor stores up to this many hops away.")
@click.option("--in", "only", multiple=True, help="Also include this neighbor store (repeatable).")
@pass_ctx
def context_cmd(c, target, runs, budget, reach, only):
    """What the KB knows about a subject, an item, or some words; compact markdown for LLMs."""
    from .context import parse_run_window
    from .federated import context
    from .ids import is_ref
    text = " ".join(target)
    click.echo(context(c.kb, text, parse_run_window(runs), budget, reach, list(only)), nl=False)
    if is_ref(text) and text.split("#")[0] in c.kb.items:        # one item, read in full
        _served(c.kb, [text], "context")


@command(rendition_grp, "path", no_args_is_help=True)
@click.argument("ref")
@click.option("--no-fetch", is_flag=True, help="Don't download URL content.")
@pass_ctx
def path_cmd(c, ref, no_fetch):
    """A local file with a rendition's content (ID#NAME), fetched or materialized as needed."""
    from .edit import rendition_path
    click.echo(str(rendition_path(c.kb, ref, fetch=not no_fetch)))
    _served(c.kb, [ref], "path")


@command(rendition_grp, "verify")
@click.argument("refs", nargs=-1)
@click.option("--record", is_flag=True, help="Store hashes for URL renditions that have none.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def verify_cmd(c, refs, record, json_out):
    """Re-fetch URL originals and compare with their recorded sha256."""
    from .content import verify
    kb = c.kb
    recs = [kb.get(r) for r in refs] if refs else list(kb.items.values())
    report = verify(kb, recs, record)
    if json_out:
        return ui.emit_json(report)
    for item in report:
        click.echo(f"{item['result']:<12} {item['ref']}  {item['url']}")
        if item.get("detail"):
            click.echo(f"{'':<13}{item['detail']}")
    if any(i["result"] == "changed" for i in report):
        sys.exit(1)


@command(item_grp, "deps", no_args_is_help=True)
@click.argument("ref")
@click.option("-r", "--reverse", is_flag=True, help="What uses REF, rather than what REF uses.")
@click.option("-t", "--transitive", is_flag=True)
@pass_ctx
def deps_cmd(c, ref, reverse, transitive):
    """Inputs of an item, or (-r) the items built on it."""
    from . import graph
    kb = c.kb
    ident = kb.get(ref).id
    ids = graph.rdeps(kb, ident, transitive) if reverse else graph.deps(kb, ident, transitive)
    for i in ids:
        r = kb.items.get(i)
        click.echo(ui.item_line({"id": i, "kind": r.kind if r else "?", "status": r.data.get("status") if r else None,
                                   "title": r.data.get("title") if r else "(missing)",
                                   "current": kb.is_current(i)}))


@command(item_grp, "graph")
@click.option("--format", "fmt", default="dot", type=click.Choice(["dot", "json"]), show_default=True)
@pass_ctx
def dag_cmd(c, fmt):
    """The derivation and supersession graph (dot | json)."""
    from .graph import dag
    click.echo(dag(c.kb, fmt))


@item_grp.command("schema")
@click.argument("kind", required=False)
@click.option("--markdown", is_flag=True, help="The whole reference as markdown.")
@handle_errors
def schema_cmd(kind, markdown):
    """Without KIND, list kinds; with KIND, print its JSON Schema."""
    from . import schema
    if markdown:
        from .schemadoc import render
        return click.echo(render(), nl=False)
    if not kind:
        click.echo(f"schema revision {schema.REVISION}")
        for k in KINDS:
            click.echo(f"  {k:<12} {schema.show(k).get('description', '')[:100]}")
        click.echo("shared definitions: kb item schema common;  common fields: kb item schema item")
        return
    ui.emit_json(schema.show(kind))


# -- integrity ----------------------------------------------------------------

@command(main, "check")
@click.argument("ids", nargs=-1)
@click.option("--deep", is_flag=True, help="Also re-hash every stored blob.")
@click.option("--hook", is_flag=True, hidden=True)
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def check_cmd(c, ids, deep, hook, json_out):
    """Consistency scan: schema, kinds, stored content, tampering, access, references. Exit 1 on errors.

    Append-only itself is enforced by the database on every write.
    """
    from . import checks
    if hook:
        return _hook_check(c)
    kb = c.kb
    probs = checks.check(kb, [kb.get(i).id for i in ids] or None, deep=deep)
    if json_out:
        ui.emit_json([p.as_dict() for p in probs])
    else:
        ui.problems(probs)
        ui.summary_counts(probs)
    if any(p.level == "error" for p in probs):
        sys.exit(1)


def _hook_check(c):
    from .hooks import run
    code, text = run("check", sys.stdin.read(), c.root)
    if text:
        print(text, file=sys.stderr)
    if code:
        sys.exit(code)


@command(main, "status")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def status_cmd(c, json_out):
    """The store at a glance: items, inbox, edges, content stores, and what needs attention."""
    from .status import status
    v = status(c.kb, c.context)
    if json_out:
        return ui.emit_json(v)
    ui.status(v)


@command(main, "doctor")
@click.argument("codes", nargs=-1)
@click.option("--fix", is_flag=True, help="Apply fixes: 'auto' ones, and 'ask' ones you confirm.")
@click.option("-y", "--yes", is_flag=True, help="With --fix: apply 'ask' fixes without asking.")
@click.option("--quick", is_flag=True, help="Only the cheap diagnoses (those kb status runs).")
@click.option("--approved", help="The human's approval (agents, when the fix's autonomy is 'ask').")
@click.option("--list", "list_remedies", is_flag=True, help="List the problems kb doctor knows.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def doctor_cmd(c, codes, fix, yes, quick, approved, list_remedies, json_out):
    """Find common problems and fix them: automatically where safe, after asking otherwise.

    Each finding is 'auto' (safe; --fix applies it), 'ask' (--fix asks first)
    or 'manual' (advice). Name CODES to run only those diagnoses.

    \b
      kb doctor                 # what is wrong, and how it would be fixed
      kb doctor --fix           # fix it
      kb doctor stale --fix -y  # only stale things, without questions
    """
    from . import doctor
    if list_remedies:
        rows = [{"code": r.code, "title": r.title, "quick": r.quick, "fixes": r.apply is not None}
                for r in doctor.REMEDIES.values()]
        if json_out:
            return ui.emit_json(rows)
        for r in rows:
            click.echo(f"{r['code']:<15} {'quick' if r['quick'] else 'full ':<6} "
                       f"{'fixes' if r['fixes'] else 'advice':<7} {r['title']}")
        return
    kb = c.kb
    found = doctor.diagnose(kb, list(codes) or None, quick)
    if not fix:
        if json_out:
            ui.emit_json([f.as_dict() for f in found])
        elif found:
            ui.findings([f.as_dict() for f in found])
            n = {m: sum(f.mode == m for f in found) for m in doctor.MODES}
            ui.info(f"{len(found)} finding(s): {n['auto']} fixed by kb doctor --fix, {n['ask']} after asking, "
                    f"{n['manual']} need you")
        else:
            ui.info("no problems found")
        sys.exit(1 if found else 0)

    def confirm(f):
        if yes:
            return True
        if not sys.stdin.isatty():
            return False
        return click.confirm(f"{f.summary}\n  fix: {f.fix}\n  apply?", default=False)

    results = doctor.treat(kb, found, confirm, approved)
    if json_out:
        ui.emit_json(results)
    else:
        for r in results:
            mark = {"fixed": "green", "failed": "red", "skipped": "yellow"}.get(r["result"])
            click.echo(click.style(f"{r['result']:<8}", fg=mark) + f"{r['code']:<15} {r['summary']}")
            click.echo(f"{'':<23} {r['detail']}")
        if not results:
            ui.info("no problems found")
    sys.exit(1 if any(r["result"] != "fixed" for r in results) else 0)


@command(main, "lint")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def lint_cmd(c, json_out):
    """Advice needing judgment: stale things, overlaps, old unverified claims ... (never fails)."""
    from .lint import lint
    probs = lint(c.kb)
    if json_out:
        return ui.emit_json([p.as_dict() for p in probs])
    ui.problems(probs)
    ui.summary_counts(probs)


@command(item_grp, "stale")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def stale_cmd(c, json_out):
    """Derived renditions, topics and views whose inputs changed."""
    from .graph import stale
    items = stale(c.kb)
    if json_out:
        return ui.emit_json([s.as_dict() for s in items])
    for s in items:
        where = s.id + (f"#{s.rendition}" if s.rendition else "")
        click.echo(f"{s.what:<9} {where}")
        for r in s.reasons:
            click.echo(f"{'':<10}- {r}")


@command(item_grp, "stamp", no_args_is_help=True)
@click.argument("refs", nargs=-1, required=True)
@pass_ctx
def stamp_cmd(c, refs):
    """Pin a topic's inputs by digest after revising it."""
    from .graph import stamp
    for r in refs:
        click.echo(stamp(c.kb, r).id)


@command(store_grp, "reindex")
@click.option("--fetch", is_flag=True,
              help="Fetch text that is not on this machine (URLs, DataLad content) to index it too.")
@pass_ctx
def reindex_cmd(c, fetch):
    """Rebuild the store's query tables (search, subjects, runs, references) from the items."""
    n = c.kb.reindex(fetch)
    ui.info(f"reindexed {n} items")


@command(store_grp, "content")
@click.argument("path", type=click.Path(file_okay=False, path_type=Path), required=False)
@click.option("--create", is_flag=True, help="Make it now (default place: content/ beside kb.sqlite).")
@click.option("--shared", is_flag=True, help="Share it among the users of this computer (kb source share).")
@click.option("--group", help="With --shared: the Unix group.")
@pass_ctx
def store_content_cmd(c, path, create, shared, group):
    """The store's content dataset: where large content with no other home goes (a DataLad dataset).

    Content too large for the database goes to a content store (cas) if one
    is configured, else to this dataset, else is recorded as local to this
    machine. kb makes the dataset on first need, at content/ beside
    kb.sqlite. Give PATH to put it elsewhere (or to adopt a dataset there).
    It is an ordinary datalad source: share it, give it siblings, push it.

    \b
      kb store content                      # where it is
      kb store content /data/kb-content     # make (or adopt) it there
    """
    from .content import content_dataset
    found = content_dataset(c.kb, create=bool(path or create or shared), path=path, shared=shared, group=group)
    if found is None:
        ui.info("no content dataset yet (kb makes one on first need; kb store content --create makes it now)")
        return
    rec, root = found
    click.echo(f"{root}\t{rec.id}")


@command(store_grp, "embed")
@pass_ctx
def embed_cmd(c):
    """Embed what the search index holds that the model has no vectors for (needs [embed] configured).

    Vectors are a cache in ~/.cache/wckb/vectors.sqlite, by model and text:
    unchanged text is never embedded twice, and each model keeps its own.
    """
    from .embed import embed
    r = embed(c.kb)
    ui.info(f"{r['identity']}: embedded {r['embedded']} of {r['total']} texts; "
            f"{r['cached']} vectors of this model in {r['file']}")


# -- views ----------------------------------------------------------------------

@command(view_grp, "build")
@click.argument("refs", nargs=-1)
@click.option("--stale", "only_stale", is_flag=True, help="Build every stale view, inputs first.")
@click.option("--world", is_flag=True, help="Re-extract stale renditions, reindex, build stale views.")
@click.option("--publish", "publish_too", is_flag=True, help="Publish what was built.")
@pass_ctx
def build_cmd(c, refs, only_stale, world, publish_too):
    """Build views: run their tool out of tree and write manifest.json."""
    from . import build, graph
    kb = c.kb
    if world or only_stale:
        if world:
            report = build.world(kb, ui.info, publish_too)
        else:
            stale = [r.id for r in kb.items.values() if r.kind == "view" and build.view_staleness(kb, r)]
            report = {"built": [], "failed": [], "published": []}
            for vid in graph.topo_order(kb, stale):
                try:
                    build.build(kb, vid, ui.info)
                    report["built"].append(vid)
                    if publish_too:
                        report["published"].append(build.publish(kb, vid)["path"])
                except KBError as exc:
                    report["failed"].append({"id": vid, "error": str(exc)})
        ui.emit_json(report)
        if report["failed"]:
            sys.exit(1)
        return
    if not refs:
        raise KBError("give views to build, or --stale / --world")
    for r in refs:
        man = build.build(kb, r, ui.info)
        click.echo(f"{man['view']}: {len(man['outputs'])} output(s) in "
                   f"{(kb.cfg.build_dir / man['view'] / 'out').relative_to(kb.root)}")
        if publish_too:
            click.echo(build.publish(kb, r)["path"])


@command(view_grp, "publish", no_args_is_help=True)
@click.argument("refs", nargs=-1, required=True)
@pass_ctx
def publish_cmd(c, refs):
    """Copy a freshly built view to the publish store as an immutable version."""
    from .build import publish
    for r in refs:
        e = publish(c.kb, r)
        click.echo(e.get("url") or e["path"])


# -- FAIR, migration, tooling --------------------------------------------------

@command(data_grp, "describe", no_args_is_help=True)
@click.argument("targets", nargs=-1, required=True)
@click.option("--schema", "scheme", default="frictionless", show_default=True, type=click.Choice(["frictionless"]),
              help="Description standard: frictionless = a Data Package (datapackage.json).")
@pass_ctx
def data_describe_cmd(c, targets, scheme):
    """Describe tabular data (CSV/TSV): a dataset item (the description is kept as its
    'datapackage' metadata rendition) or files (printed only).

    \b
      kb data describe dat-...
      kb data describe noise.csv gains.tsv
    """
    from . import fair
    files = [Path(t) for t in targets]
    if all(f.is_file() for f in files):
        return ui.emit_json(fair.describe_files(files))
    if len(targets) != 1:
        raise KBError("give one dataset item, or files")
    ui.emit_json(fair.datapackage(c.kb, targets[0]))


@command(data_grp, "export", no_args_is_help=True)
@click.argument("refs", nargs=-1, required=True)
@click.option("--format", "fmt", default="ro-crate", show_default=True, type=click.Choice(["ro-crate"]),
              help="Package format: ro-crate = RO-Crate 1.1.")
@click.option("-o", "--output", type=click.Path(file_okay=False, path_type=Path), required=True)
@click.option("--no-copy", is_flag=True, help="Reference content by URL instead of copying files.")
@pass_ctx
def data_export_cmd(c, refs, fmt, output, no_copy):
    """Package items and their content for use outside kb."""
    from .fair import rocrate
    click.echo(rocrate(c.kb, list(refs), output, copy=not no_copy))


@command(store_grp, "migrate")
@click.option("--dry-run", is_flag=True)
@pass_ctx
def migrate_cmd(c, dry_run):
    """Upgrade every item to this kb's schema version (in one transaction)."""
    from .migrate import migrate
    ids = migrate(c.kb, dry_run=dry_run)
    ui.info(f"{'would migrate' if dry_run else 'migrated'} {len(ids)} item(s)")
    for i in ids:
        click.echo(i)


@command(hook_grp, "check")
@pass_ctx
def hook_check_cmd(c):
    """PostToolUse: validate an edit Claude made in a kb item checkout; problems go back to Claude (exit 2)."""
    _hook_check(c)


@command(hook_grp, "recall")
@pass_ctx
def hook_recall_cmd(c):
    """UserPromptSubmit: print the few items that look relevant to the prompt."""
    from .hooks import run
    _, text = run("recall", sys.stdin.read(), c.root)
    if text:
        click.echo(text)


@command(hook_grp, "artifact")
@pass_ctx
def hook_artifact_cmd(c):
    """UserPromptSubmit and PostToolUse: in an artifact workspace, note the prompt or the file written."""
    from .hooks import run
    run("artifact", sys.stdin.read(), c.root)


@command(hook_grp, "session")
@pass_ctx
def hook_session_cmd(c):
    """SessionStart: one short status note about the store."""
    from .hooks import run
    _, text = run("session", sys.stdin.read(), c.root)
    if text:
        click.echo(text)


# -- neighbors and promotion ---------------------------------------------------

@command(edge_grp, "list")
@click.option("--depth", default=2, show_default=True, help="Follow neighbors of neighbors this far.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def neighbor_list_cmd(c, depth, json_out):
    """This store's neighborhood."""
    from .federation import describe
    kb = c.kb
    rows = describe(kb, depth)
    if json_out:
        return ui.emit_json(rows)
    click.echo(f"here: {kb.cfg.name} ({kb.cfg.scope}, access {kb.cfg.access}, id {kb.cfg.id})")
    for r in rows:
        avail = "" if r.get("available", True) else "  [not available here: kb edge fetch, or add --path]"
        extra = f"{r.get('scope', '?')}, access {r.get('access', '?')}, {r.get('items', '?')} items"
        click.echo(f"{'  ' * r['distance']}{r['label']:<24} {r['relation']:<5} {extra}{avail}")


@command(edge_grp, "add", no_args_is_help=True)
@click.argument("name")
@click.option("--relation", default="up", type=click.Choice(["up", "peer", "down", "twin"]), show_default=True,
              help="up: broader; down: narrower; peer: sibling; twin: a copy of this same store (kb sync).")
@click.option("--path", help="The store's directory on this machine (needed to write to it).")
@click.option("--url", help="A published read-only snapshot of it (kb edge fetch downloads it).")
@click.option("--exchange", type=click.Path(file_okay=False, exists=True),
              help="Land 'pr': a git clone of the neighbor's bundle exchange repository.")
@click.option("--shared", is_flag=True, help="Declare it in the store's settings, for everyone; default is this machine only (.kb/local.toml).")
@click.option("--land", "--mode", "mode", default="apply", type=click.Choice(["apply", "inbox", "pr"]),
              show_default=True, help="How pushes land there: applied, into its inbox for review, or as a pull request.")
@click.option("--push", "push_form", type=click.Choice(["select", "all", "none"]),
              help="What goes here -> there (default by relation: up select, down all, peer select).")
@click.option("--pull", "pull_form", type=click.Choice(["select", "all", "none"]),
              help="What comes there -> here (default: up all, down select, peer select).")
@click.option("--accept", type=click.Choice(["direct", "review"]), help="Pulled items: applied, or into the inbox for review.")
@click.option("--prefer", type=click.Choice(["ours", "theirs", "newer"]),
              help="Who wins on mutable fields when the same item arrives changed along another path.")
@click.option("--relabel", type=click.Choice(["public", "collaboration", "group", "private"]),
              help="Access level that more restricted items may be relabelled to when pushed here.")
@click.option("--description", default="")
@pass_ctx
def neighbor_add_cmd(c, name, relation, path, url, exchange, shared, mode, push_form, pull_form, accept,
                     prefer, relabel, description):
    """Link a neighbor store, and say how knowledge moves along the edge."""
    from .federation import add
    ui.emit_json(add(c.kb, name, relation, path, url, shared, mode, relabel, description, push=push_form,
                     pull=pull_form, accept=accept, prefer=prefer, exchange=exchange))


@command(edge_grp, "remove", no_args_is_help=True)
@click.argument("name")
@pass_ctx
def neighbor_remove_cmd(c, name):
    """Unlink a neighbor store."""
    from .federation import remove
    for f in remove(c.kb, name):
        click.echo(f"removed from {f}")


@command(edge_grp, "fetch")
@click.argument("names", nargs=-1)
@pass_ctx
def neighbor_fetch_cmd(c, names):
    """Download (or refresh) the published snapshots of URL-only neighbors, into the cache."""
    from .federation import fetch
    for name, what in fetch(c.kb, list(names) or None):
        click.echo(f"{name}: {what}")


@command(edge_grp, "candidates", no_args_is_help=True)
@click.argument("target")
@click.option("--all", "include_all", is_flag=True, help="Include items already pushed and unchanged.")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def candidates_cmd(c, target, include_all, json_out):
    """Items worth pushing to neighbor TARGET, best first, with reasons and blockers."""
    from .push import candidates
    rows = candidates(c.kb, target, include_all)
    if json_out:
        return ui.emit_json([x.as_dict() for x in rows])
    for x in rows:
        click.echo(f"{x.id:<16} {x.state:<8} {x.score:>3}  {x.title}")
        if x.reasons:
            click.echo(f"{'':<30}{'; '.join(x.reasons)}")
        for b in x.blockers:
            click.echo(click.style(f"{'':<30}blocked: {b}", fg="yellow"))


@command(main, "push", no_args_is_help=True)
@click.argument("refs", nargs=-1)
@click.option("--to", "target", required=True, help="Neighbor to send to.")
@click.option("--deep", is_flag=True, help="Also send everything the items reference, recursively.")
@click.option("--with-deps", "deep", is_flag=True, hidden=True)
@click.option("--nested", default="follow", type=click.Choice(["follow", "inherit"]), show_default=True,
              help="Nested knowledge sets: use their own depth, or this one.")
@click.option("--all", "all_items", is_flag=True, help="Send every new or changed item (the 'all' form).")
@click.option("--access", type=click.Choice(["public", "collaboration", "group", "private"]),
              help="Relabel more restricted items to this level in the copy (a deliberate human decision).")
@click.option("--land", "--mode", "mode", type=click.Choice(["apply", "inbox", "pr"]),
              help="Override how it lands there: applied, its inbox, or a pull request (the edge's default otherwise).")
@click.option("--approved", help="The human's approval, in their words (needed by agents under 'ask' autonomy).")
@click.option("--title", help="Title of the knowledge set made for this transfer.")
@click.option("--message", "-m", help="A note for the receiver (the bundle's note, or the pull request's title).")
@click.option("--dry-run", is_flag=True)
@pass_ctx
def push_cmd(c, refs, target, deep, nested, all_items, access, mode, approved, title, message, dry_run):
    """Send knowledge to a neighbor: items (a new knowledge set is made of them), a ks- set, or --all.

    \b
      kb push --to home obs-... obs-...            # shallow: just these
      kb push --to home top-... --deep             # the topic and everything it cites
      kb push --to group ks-... --land inbox       # an existing set, for review in its inbox
      kb push --to group ks-... --land pr          # ... or as a pull request in its exchange repository
    """
    from .push import push
    ui.emit_json(push(c.kb, target, list(refs), deep=deep, nested=nested, all_items=all_items, access=access,
                      mode=mode, approved=approved, dry_run=dry_run, message=message, title=title))


@command(main, "pull", no_args_is_help=True)
@click.argument("refs", nargs=-1)
@click.option("--from", "source", help="Neighbor to receive from (default: the nearest reachable store having each item).")
@click.option("--dangling", is_flag=True, help="Every item referenced here but not present (from wherever it is).")
@click.option("--deep", is_flag=True, help="Also take everything the items reference, recursively.")
@click.option("--nested", default="follow", type=click.Choice(["follow", "inherit"]), show_default=True)
@click.option("--all", "all_items", is_flag=True, help="Take every new or changed item (the 'all' form; needs --from).")
@click.option("--land", type=click.Choice(["apply", "inbox"]),
              help="Override how it lands here (default from the edge's accept: direct = apply, review = inbox).")
@click.option("--approved", help="The human's approval, in their words (needed by agents under 'ask' autonomy).")
@click.option("--message", "-m")
@click.option("--dry-run", is_flag=True)
@pass_ctx
def pull_cmd(c, refs, source, dangling, deep, nested, all_items, land, approved, message, dry_run):
    """Receive knowledge from a neighbor, or fetch items referenced here from wherever they are.

    \b
      kb pull --from group                         # what the edge's pull form says
      kb pull --from group ks-...                  # a knowledge set
      kb pull obs-... doc-...                      # these, from the nearest store that has them
      kb pull --dangling                           # everything referenced here but missing
    """
    from . import push as p
    if source:
        if dangling:
            raise KBError("--dangling takes items from wherever they are; leave out --from")
        return ui.emit_json(p.pull(c.kb, source, list(refs), deep=deep, nested=nested, all_items=all_items,
                                   approved=approved, dry_run=dry_run, land=land, message=message))
    if not refs and not dangling:
        raise KBError("name items, or --dangling, or a neighbor with --from")
    if all_items or land or message:
        raise KBError("--all, --land and --message go with --from")
    ui.emit_json(p.obtain(c.kb, list(refs), deep=deep, dangling=dangling, approved=approved, dry_run=dry_run))


@command(main, "sync")
@click.argument("names", nargs=-1)
@pass_ctx
def sync_cmd(c, names):
    """Sync twins (copies of this same store): new and changed items both ways, later change wins."""
    from .sync import sync
    ui.emit_json(sync(c.kb, list(names) or None))


@command(edge_grp, "ledger")
@click.option("--limit", default=20, show_default=True)
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def transfers_cmd(c, limit, json_out):
    """The transfer ledger: what this store sent and received."""
    from .transfer import ledger
    rows = ledger(c.kb)[-limit:]
    if json_out:
        return ui.emit_json(rows)
    for e in rows:
        other = e.get("to") or e.get("to_name") if e["dir"] == "out" else e.get("from_name") or e.get("edge")
        acts = {}
        for it in e.get("items", []):
            acts[it["action"]] = acts.get(it["action"], 0) + 1
        arrow = "->" if e["dir"] == "out" else "<-"
        click.echo(f"{e['at'][:19]}  {arrow} {str(other):<12} {e['set']}  {e.get('land', e.get('direction', ''))}  "
                   + ", ".join(f"{n} {a}" for a, n in acts.items()) + f"  ({e.get('approved', '')})")


@command(kset_grp, "new", no_args_is_help=True)
@click.argument("members", nargs=-1, required=True)
@click.option("--deep", is_flag=True, help="Deep: members and everything they reference (default shallow).")
@click.option("--nested", default="follow", type=click.Choice(["follow", "inherit"]), show_default=True)
@click.option("--title")
@click.option("--summary")
@click.option("--purpose", default="transfer", show_default=True)
@pass_ctx
def kset_new_cmd(c, members, deep, nested, title, summary, purpose):
    """Make a knowledge set: a selection to transfer, bundle, or read."""
    from .push import make_kset
    rec = make_kset(c.kb, list(members), "deep" if deep else "shallow", nested, title, summary, purpose,
                    allow_dangling=False)
    click.echo(rec.id)


@command(kset_grp, "expand", no_args_is_help=True)
@click.argument("ref")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def kset_expand_cmd(c, ref, json_out):
    """The items a knowledge set denotes here, and what it references that is missing."""
    from .transfer import expand
    kb = c.kb
    e = expand(kb.get(ref).data, lambda i: kb.items[i].data if i in kb.items else None)
    out = {"items": e.items, "missing": [{"from": f, "id": i, "member": m} for f, i, m in e.missing]}
    if json_out:
        return ui.emit_json(out)
    from .render import Lookup, _tree_lines, tree_view
    click.echo("\n".join(_tree_lines(tree_view(kb.get(ref).data, Lookup(kb)))))
    click.echo(f"\n{len(e.items)} item(s) denoted ({kb.get(ref).data['depth']}, references followed accordingly)")
    for f, i, m in e.missing:
        click.echo(f"{i:<16} missing ({'member' if m else 'referenced'} from {f}): kb pull {i}")


# -- store settings, content, history ------------------------------------------------

@command(config_grp, "show")
@click.option("--json", "json_out", is_flag=True, help="As JSON instead of TOML.")
@click.option("--blame", is_flag=True,
              help="Show the settings in effect (the store's, then the config files, .kb/local.toml and KB_* "
                   "variables applied on top), each line ending in a comment naming where its value comes from.")
@pass_ctx
def config_show_cmd(c, json_out, blame):
    """All store settings, as TOML that could be a config file (the config files and .kb/local.toml apply on top).

    \b
      kb config show             # what is in the store's database
      kb config show --blame     # what is in effect, and which file or database set each line
    """
    if blame:
        if json_out:
            raise KBError("--blame comments TOML lines; it does not combine with --json")
        from .config import blame as find, blame_text
        raw, source = find(c.kb.root, c.kb.settings())
        return sys.stdout.write(blame_text(raw, source, f"settings in effect for the store {c.kb.cfg.name} ({c.kb.root})"))
    if json_out:
        return ui.emit_json(c.kb.settings())
    from .config import toml_text
    sys.stdout.write(toml_text(c.kb.settings(), f"settings of the store {c.kb.cfg.name} ({c.kb.root})"))


@command(config_grp, "get", no_args_is_help=True)
@click.argument("key")
@pass_ctx
def config_get_cmd(c, key):
    """One setting (KEY or KEY.SUB)."""
    head, _, rest = key.partition(".")
    v = c.kb.setting(head)
    for part in rest.split(".") if rest else []:
        v = (v or {}).get(part)
    ui.emit_json(v)


@command(config_grp, "set", no_args_is_help=True)
@click.argument("key")
@click.argument("value")
@pass_ctx
def config_set_cmd(c, key, value):
    """Set KEY (or KEY.SUB) to VALUE (JSON if it parses, else a string); 'null' removes it.

    \b
      kb config set cas.default '{"path": "/eos/group/kb-cas"}'
      kb config set views.publish_path /eos/group/www/kb
      kb config set links.indico https://indico.example.org
    """
    kb = c.kb
    try:
        v = json.loads(value)
    except json.JSONDecodeError:
        v = value
    head, _, rest = key.partition(".")
    if head in ("policy", "autonomy", "neighbors", "policy_lock"):
        raise KBError(f"'{head}' is managed by kb {'edge' if head == 'neighbors' else 'policy'}")
    cur = kb.setting(head)
    if rest:
        cur = dict(cur or {})
        node = cur
        parts = rest.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        if v is None:
            node.pop(parts[-1], None)
        else:
            node[parts[-1]] = v
        v = cur
    kb.set_setting(head, v)
    ui.emit_json(kb.setting(head))


@command(store_grp, "snapshot", no_args_is_help=True)
@click.argument("dest", type=click.Path(path_type=Path))
@pass_ctx
def snapshot_cmd(c, dest):
    """Write a consistent single-file copy of the store, to publish read-only or as a backup.

    A neighbor added with --url reads such a copy (kb edge fetch downloads it).
    """
    click.echo(c.kb.snapshot(dest))


@command(item_grp, "content", no_args_is_help=True)
@click.argument("ref")
@click.argument("name", required=False)
@click.option("--file", "file", type=click.Path(dir_okay=False, allow_dash=True), help="Replace the content with this file (- for stdin).")
@pass_ctx
def content_cmd(c, ref, name, file):
    """Print an item's text content, or replace it (--file) on an editable item (topics, views, drafts).

    For REF with an @anchor (doc-…@limitations), only that section of a web page's text."""
    from .edit import content_name, set_content
    from .ids import parse_anchor
    kb = c.kb
    rec = kb.get(ref)
    anchor = parse_anchor(ref)[2]
    if anchor is not None:
        if file is not None:
            raise KBError("a section can't be replaced: give the item without @anchor")
        from .sections import text
        _served(kb, [rec.id], "content")
        return click.echo(text(kb, rec, anchor, name or "text"), nl=False)
    name = name or content_name(rec)
    if file is None:
        t = rec.text(name)
        if t is None:
            raise KBError(f"{rec.id}#{name} is not text held in the store (kb rendition path {rec.id}#{name})")
        _served(kb, [f"{rec.id}#{name}"], "content")
        return click.echo(t, nl=False)
    text = sys.stdin.read() if file == "-" else Path(file).read_text()
    click.echo(set_content(kb, rec.id, text, name).id)


@command(item_grp, "checkout", no_args_is_help=True)
@click.argument("ref")
@click.argument("directory", required=False, type=click.Path(file_okay=False, path_type=Path))
@pass_ctx
def checkout_cmd(c, ref, directory):
    """Write an item (item.json) and its content files into a directory for editing."""
    from .edit import checkout
    click.echo(checkout(c.kb, ref, directory))


@command(item_grp, "checkin", no_args_is_help=True)
@click.argument("directory", type=click.Path(file_okay=False, exists=True, path_type=Path))
@click.option("--dry-run", is_flag=True, help="Validate only.")
@pass_ctx
def checkin_cmd(c, directory, dry_run):
    """Apply a checkout's changes (fields within policy, changed/added/removed content files)."""
    from .edit import CHECKOUT_MARK, checkin
    from .items import Store
    mark = json.loads((directory / CHECKOUT_MARK).read_text()) if (directory / CHECKOUT_MARK).exists() else {}
    kb = Store.open(Path(mark["store"])) if mark.get("store") and c.root is None else c.kb
    ui.emit_json(checkin(kb, directory, dry_run))


@command(item_grp, "edit", no_args_is_help=True)
@click.argument("ref")
@click.option("--content", "what", flag_value="content", default=None, help="Edit the content, not the JSON.")
@pass_ctx
def edit_cmd(c, ref, what):
    """Edit an item in $EDITOR (its JSON, or --content), validated and applied within policy."""
    from .edit import edit
    ui.emit_json(edit(c.kb, ref, what or "item"))


@command(main, "log")
@click.argument("ref", required=False)
@click.option("--action", help="Only this kind of event (create, set, transfer-in, publish, review ...).")
@click.option("--limit", default=30, show_default=True)
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def log_cmd(c, ref, action, limit, json_out):
    """History: what happened to an item (or the store), when, by whom, with whose approval."""
    kb = c.kb
    rows = kb.events(kb.get(ref).id if ref else None, action, limit)
    if json_out:
        return ui.emit_json(rows)
    for e in rows:
        appr = f"  (approved: {e['approved']})" if e.get("approved") else ""
        det = e.get("detail") or {}
        brief = ", ".join(f"{k}={v}" for k, v in det.items() if isinstance(v, (str, int)) and k not in ("from",))[:80]
        who = e["actor"] + (f" with {', '.join(det['with'])}" if det.get("with") else "")
        click.echo(f"{e['at'][:19]}  {e['action']:<13} {e['item'] or '':<16} {who}{appr}  {brief}")


# -- assets: abstract files and file sets ------------------------------------------------

def _split_ref(ref: str) -> tuple[str, str]:
    a, _, v = ref.partition("@")
    return a, v or "latest"


@command(asset_grp, "new", no_args_is_help=True)
@click.option("--type", "asset_type", required=True, type=click.Choice(["file", "fileset"]))
@click.option("--title", required=True)
@click.option("--summary")
@click.option("--subject", multiple=True)
@click.option("--match", default="exact", type=click.Choice(["exact", "content"]), show_default=True,
              help="Versions differ by paths and content (exact), or by content only (renames are not new versions).")
@pass_ctx
def asset_new_cmd(c, asset_type, title, summary, subject, match):
    """Make an asset: a stable reference to a file or a file set, wherever its bytes are."""
    from . import assets
    fields = {"title": title, "summary": summary or title}
    if subject:
        fields["subject"] = list(subject)
    click.echo(assets.new(c.kb, asset_type, fields, match).id)


@command(asset_grp, "bind", no_args_is_help=True)
@click.argument("ref")
@click.argument("name")
@click.option("--source", "source_type", required=True, help="Source type (kb source types lists them): fs, url, datalad, kb ...")
@click.option("--locator", help="Source-specific identifiers as JSON, e.g. '{\"root\": \"eos-group\", \"path\": \"talks/x\"}'.")
@click.option("--set", "sets", multiple=True, help="Locator field key=value (repeatable), instead of --locator.")
@click.option("--versioning", default="none", type=click.Choice(["none", "native", "pattern", "map"]), show_default=True,
              help="How the source's versions relate to the asset's.")
@click.option("--pattern", help="With pattern versioning: where versions are, e.g. '{version}' or 'v{version}/slides.pdf'.")
@click.option("--map", "maps", multiple=True, help="NATIVE=LABEL (repeatable): the source's version id to the asset's label.")
@click.option("--priority", type=int, help="Lower is tried first.")
@click.option("--note")
@pass_ctx
def asset_bind_cmd(c, ref, name, source_type, locator, sets, versioning, pattern, maps, priority, note):
    """Say that source NAME can supply asset REF, and how its versions map.

    \b
      kb asset bind as-... eos --source fs --set root=eos-group --set path=talks/2026-10-28
      kb asset bind as-... history --source fs --set root=/data/slides --versioning pattern --pattern 'v{version}'
      kb asset bind as-... indico --source url --set url=https://indico.example/.../slides.pdf
    """
    from . import assets
    from .authoring import parse_set
    loc = json.loads(locator) if locator else {}
    loc.update(parse_set(sets))
    mapping = dict(m.split("=", 1) for m in maps) if maps else None
    rec = assets.bind(c.kb, ref, name, source_type, loc, versioning, pattern, mapping, priority, note)
    click.echo(f"{rec.id}: bound {name}")


@command(asset_grp, "unbind", no_args_is_help=True)
@click.argument("ref")
@click.argument("name")
@pass_ctx
def asset_unbind_cmd(c, ref, name):
    """Remove a binding (registered versions stay)."""
    from . import assets
    click.echo(assets.unbind(c.kb, ref, name).id)


@command(asset_grp, "scan", no_args_is_help=True)
@click.argument("ref")
@click.option("--binding", "only", multiple=True, help="Only these bindings.")
@click.option("--no-remote", is_flag=True, help="Don't contact remote sources (URLs ...).")
@click.option("--register", "do_register", is_flag=True, help="Register what is new.")
@click.option("--keep", default="auto", type=click.Choice(["auto", "yes", "no"]), show_default=True,
              help="Copy registered content into the store (auto: when it came from an unversioned source).")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def asset_scan_cmd(c, ref, only, no_remote, do_register, keep, json_out):
    """What each source offers, related to the asset's versions: known, new, conflict, unreachable."""
    from . import assets
    kb = c.kb
    seen = assets.scan(kb, ref, list(only) or None, remote=not no_remote)
    rows = [s.as_dict() for s in seen]
    done = assets.register(kb, ref, seen, keep=keep) if do_register else None
    if json_out:
        return ui.emit_json({"offers": rows, "registered": done})
    for r in rows:
        ver = f" = {r['version']}" if r["version"] else ""
        nat = f" [{r['native']}]" if r["native"] else ""
        click.echo(f"{r['binding']:<12} {r['status']:<11}{ver:<8} {r['files']:>4} file(s){nat}  {r['where']}")
        if r["detail"]:
            click.echo(f"{'':<14}{r['detail']}")
    if done:
        for d in done:
            click.echo(f"registered {d['label']} ({d['files']} file(s) from {d['from']}" + (", kept in the store" if d.get("kept") else "") + ")")


@command(asset_grp, "add", no_args_is_help=True)
@click.argument("ref")
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.option("--label", help="Version label (default: the next vN).")
@click.option("--note")
@pass_ctx
def asset_add_cmd(c, ref, path, label, note):
    """Register a file (or a directory, for a file set) as a new version, kept in the store."""
    from . import assets
    d = assets.add_version(c.kb, ref, path, label, note)
    click.echo(f"{d['label']}: {d['files']} file(s)")


@command(asset_grp, "versions", no_args_is_help=True)
@click.argument("ref")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def asset_versions_cmd(c, ref, json_out):
    """The asset's registered versions, and where each was seen."""
    from . import assets
    from .render import size, when
    a = assets.get_asset(c.kb, ref)
    vs = a.data.get("versions", [])
    if json_out:
        return ui.emit_json(vs)
    for v in vs:
        total = sum(f.get("size") or 0 for f in v.get("files", []))
        seen = ", ".join(sorted({s["binding"] + (f"[{s['native']}]" if s.get("native") else "") for s in v.get("sightings", [])}))
        click.echo(f"{v['label']:<10} {len(v.get('files', [])):>4} file(s) {size(total):>10}  "
                   f"{when(v.get('registered')):<22} seen in: {seen or '-'}")


@command(asset_grp, "resolve", no_args_is_help=True)
@click.argument("ref")
@click.option("--path", "member", help="One file of a file set.")
@click.option("--to", "dest", type=click.Path(file_okay=False, path_type=Path), help="Copy the files here.")
@click.option("--no-remote", is_flag=True)
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def asset_resolve_cmd(c, ref, member, dest, no_remote, json_out):
    """One well-defined, verified version: REF[@VERSION] (VERSION: a label, latest, current, digest:SHA)."""
    from . import assets
    a, v = _split_ref(ref)
    res = assets.resolve(c.kb, a, v, member, remote=not no_remote)
    if dest:
        assets.materialize(res, dest)
    if json_out:
        return ui.emit_json(res.as_dict())
    click.echo(f"{res.asset} {res.version or '(unregistered)'} from {res.binding} ({res.where})")
    for rel, p in res.files.items():
        click.echo(f"  {rel}  ->  {dest / rel if dest else p}")
    for n in res.notes:
        click.echo(f"  note: {n}")


@command(source_grp, "types")
@click.option("--json", "json_out", is_flag=True)
def source_types_cmd(json_out):
    """Kinds of data source: source items (what kb source add makes), location sources (where a rendition's
    bytes are) and asset sources (what bindings use)."""
    from .assets import sources_table as asset_sources
    from .locations import sources_table as location_sources
    from .sources import types_table
    rows = types_table() + location_sources() + asset_sources()
    if json_out:
        return ui.emit_json(rows)
    for r in rows:
        state = r["status"] if r["available"] or r["status"] != "implemented" else "unavailable"
        click.echo(f"{r['interface']:<9} {r['type']:<8} {state:<12} {r['what']}"
                   + (f"  locator {r['locator']}" if r.get("locator") else ""))
        for k, v in (r.get("options") or {}).items():
            click.echo(f"{'':<31}-o {k}=...: {v}")
        if r.get("needs"):
            click.echo(f"{'':<31}needs: {r['needs']}")


def _ask_location(rec, suggestion):
    """Ask where a new DataLad clone goes (only when a person is at the terminal)."""
    click.echo(f"DataLad dataset {rec.data.get('title')} ({rec.id}) is not on this machine.", err=True)
    answer = click.prompt("Clone it to (empty: don't)", default=str(suggestion), err=True).strip()
    return Path(answer).expanduser() if answer else None


@command(source_grp, "list")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def source_list_cmd(c, json_out):
    """Source items in this store (DataLad datasets ...), and whether each is on this machine."""
    from .sources import report_all
    rows = report_all(c.kb)
    if json_out:
        return ui.emit_json(rows)
    for r in rows:
        click.echo(f"{r['id']:<16} {r['type']:<8} {r['title']}")
        click.echo(f"{'':<16} {'here: ' + r['here'] if r['here'] else 'not on this machine'}; "
                   f"used by {len(r['used_by'])} item(s)" + (f"; same as {', '.join(r['same_as'])}" if r["same_as"] else ""))
    if not rows:
        ui.info("no sources yet (kb source add PATH|URL)")


@command(source_grp, "add", no_args_is_help=True)
@click.argument("targets", nargs=-1, required=True)
@click.option("--type", "source_type", help="The kind of source (kb source types); default: guessed from TARGETS.")
@click.option("--just-guess", is_flag=True, help="Only say which type would be used (or why none fits); add nothing.")
@click.option("--name", help="Identity for a source without one of its own (a filesystem tree; default: its directory name).")
@click.option("--title")
@click.option("--summary")
@click.option("--no-check", is_flag=True, help="Don't check that the TARGETS name one and the same source.")
@click.option("--target", type=click.Path(file_okay=False, path_type=Path),
              help="Where a source made from a URL goes (a clone, an Indico site's dataset); default: derived from "
                   "the URL. With --shared and a local dataset: where your shared clone goes.")
@click.option("--shared", is_flag=True,
              help="Share it among the users of this computer: a source made from a URL is made shared (as its "
                   "owner); a local dataset gets a shared clone here (its annex is the owner's).")
@click.option("--group", help="With --shared: the Unix group (default: that of the target's directory).")
@click.option("-o", "--option", "options", multiple=True, metavar="KEY=VALUE",
              help="An option of the source type (kb source types lists them), e.g. -o since=2025-01-01.")
@pass_ctx
def source_add_cmd(c, targets, source_type, just_guess, name, title, summary, no_check, target, shared, group,
                   options):
    """Describe a source (local paths and/or URLs naming it) as a source item, so items can refer to it.

    The type is guessed from TARGETS unless --type says: datalad (a DataLad
    dataset), indico (an Indico site's dataset: a URL whose host has the
    label 'indico', or such a dataset), docdb (a DocDB site's dataset: the
    URL of a page of the site, such as .../cgi-bin/sso/ListBy?topicid=30, or
    such a dataset), git (a git repository without DataLad), filesystem (a
    plain directory: only with --type filesystem). Adding a source this
    store already describes gives it the new URLs and paths instead.

    From the URL of a category or event of an Indico site, kb makes the
    site's DataLad dataset (once) and ingests what the URL names into it
    with git-annex-remote-indico, under datalad run.  A DocDB URL (a
    document, a topic and those below it, an event, an author, a search) is
    ingested the same way, with git-annex-remote-docdb; each document it
    finds becomes a document item (kb source update keeps them current).

    \b
      kb source add ~/data/tpc-calib                     # a DataLad dataset you have (its remotes are recorded)
      kb source add ~/data/tpc-calib https://github.com/org/tpc-calib.git   # a clone and where it is shared
      kb source add https://github.com/org/tpc-calib.git  # cloned into sources.datalad.dir to learn its ID
      kb source add https://indico.bnl.gov/category/201/ -o since=2025-01-01   # the site's dataset, ingested
      kb source add --shared --target /srv/datalad/indico/bnl https://indico.bnl.gov/event/27078/   # as its owner
      kb source add --shared /srv/datalad/indico/bnl     # a shared clone of it, for you
      kb source add 'https://docs.dunescience.org/cgi-bin/sso/ListBy?topicid=30' -o text=yes   # DocDB documents
      kb source add --type filesystem /eos/group/talks --name eos-talks   # a directory tree (never guessed)
      kb source add --just-guess https://example.org/x   # what kind of source is this?
    """
    from . import sources
    if just_guess:
        g = sources.guess(list(targets), only=source_type)
        if g.type:
            click.echo(g.type)
            ui.info(g.explain())
            for w in g.warnings:
                ui.info(f"warning: {w}")
            return
        click.echo(f"cannot guess: {g.explain()}")
        sys.exit(1)
    opts = {}
    for o in options:
        k, eq, v = o.partition("=")
        if not eq or not k:
            raise KBError(f"-o wants KEY=VALUE, got {o!r}")
        opts[k.strip()] = v.strip()
    if group and not shared:
        raise KBError("--group goes with --shared")
    rec = sources.add(c.kb, list(targets), source_type, title, summary, check=not no_check, name=name,
                      target=target, shared=shared, group=group, options=opts)
    click.echo(rec.id)
    ui.info(f"{rec.data['title']}: {rec.data['source_type']} source {rec.data['source_id']}")


@command(source_grp, "update")
@click.argument("refs", nargs=-1)
@pass_ctx
def source_update_cmd(c, refs):
    """Bring sources up to date with the service they are made from (default: every one that can be).

    For a DocDB source: each URL it was added with (its selections) is asked
    of the site again, under datalad run; a document with a newer version,
    or whose information changed, gets a new item that supersedes the old
    one (keeping its tags and subjects); new documents get new items.  Only
    documents that changed are fetched.

    \b
      kb source update                                   # every DocDB source
      kb source update src-...                           # one
    """
    from . import sources
    for rec, done in sources.update(c.kb, list(refs)):
        click.echo(f"{rec.id}\t{done}")


@command(source_grp, "share", no_args_is_help=True)
@click.argument("target")
@click.option("--unshare", is_flag=True, help="Stop sharing it instead.")
@click.option("--type", "source_type", help="The kind of source (default: guessed from the directory).")
@click.option("--group", help="The Unix group to share with (default: that of the directory).")
@pass_ctx
def source_share_cmd(c, target, unshare, source_type, group):
    """Share a source directory among the users of this computer (or stop, with --unshare).

    TARGET is a directory, or a source item (src-...) that is on this machine.
    What is done depends on the directory's role:

    \b
    - an owner's directory (a dataset, repository or directory tree): shared
      with the group: core.sharedRepository=group, the group's permissions,
      setgid directories (run again, it repairs); --unshare takes the group's
      write permission away (it may still read);
    - a shared clone of someone's dataset (kb source add --shared PATH made
      one): set up to put what it gets where the group can read it, trusting
      the owner's repository; --unshare gives it an annex of its own (what it
      had must be got again).

    \b
      kb source share /srv/datalad/indico/bnl            # as its owner
      kb source share ~/.cache/wckb/indico/bnl-1a2b3c4d  # your clone made by hand
      kb source share --unshare src-...
    """
    from . import sources
    kb = None
    if target.startswith("src-"):
        kb = c.kb
    kind, path, done = sources.share(kb, target, source_type, group, unshare)
    for line in done or ["nothing to do"]:
        ui.info(line)
    click.echo(f"{path}\t{kind}\t{'not shared' if unshare else 'shared'}")


@command(source_grp, "show", no_args_is_help=True)
@click.argument("ref")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def source_show_cmd(c, ref, json_out):
    """One source: its identity, where it can be had from, its clone here, and the items using it."""
    from . import sources
    rec = c.kb.get(ref)
    if rec.kind != "source":
        raise KBError(f"{rec.id} is a {rec.kind}, not a source (kb source list)")
    r = sources.report(c.kb, rec)
    if json_out:
        return ui.emit_json(r)
    click.echo(f"{r['id']}  {r['title']}  ({r['type']} {r['source_id']})")
    for u in r["urls"]:
        click.echo(f"  url    {u}")
    for p in r["paths"]:
        click.echo(f"  path   {p['host']}:{p['path']}")
    hint = f"kb source clone {r['id']}" if r["type"] in ("datalad", "indico", "docdb", "git") else "mount it, or set filesystems." + r["source_id"] + ".path"
    click.echo(f"  here   {r['here'] or 'not on this machine (' + hint + ')'}")
    if r["same_as"]:
        click.echo(f"  same source as {', '.join(r['same_as'])} (one local copy serves them all)")
    click.echo(f"  used by {len(r['used_by'])} item(s)" + (": " + " ".join(r["used_by"][:8]) if r["used_by"] else ""))


@command(source_grp, "clone", no_args_is_help=True)
@click.argument("ref")
@click.option("--to", "dest", type=click.Path(file_okay=False, path_type=Path),
              help="Where (default: the existing clone, or sources.datalad.dir, or ask if sources.datalad.new = ask).")
@pass_ctx
def source_clone_cmd(c, ref, dest):
    """Make sure this machine has a clone of source REF (content is still fetched only when needed)."""
    from . import datasets
    path, made = datasets.clone(c.kb, ref, dest)
    click.echo(path)
    ui.info("cloned" if made else "already here")


@command(source_grp, "link", no_args_is_help=True)
@click.argument("ref")
@click.argument("path", type=click.Path(file_okay=False, exists=True, path_type=Path))
@pass_ctx
def source_link_cmd(c, ref, path):
    """Tell kb that PATH is a clone of source REF (checked by dataset ID); every store of yours will use it."""
    from . import datasets
    click.echo(datasets.link(c.kb, ref, path))


# -- bundles, inbox, review ----------------------------------------------------------

@command(bundle_grp, "make", no_args_is_help=True)
@click.argument("refs", nargs=-1, required=True)
@click.option("-o", "--output", type=click.Path(path_type=Path), default=".", show_default=True,
              help="File or directory to write.")
@click.option("--deep", is_flag=True, help="When naming items: also everything they reference.")
@click.option("--note", help="A note for the reviewers.")
@pass_ctx
def bundle_make_cmd(c, refs, output, deep, note):
    """Bundle a knowledge set (ks-...), or a new set made of the named items."""
    from . import bundle as bundles
    from .push import _selection
    kb = c.kb
    ks = _selection(kb, list(refs), "deep" if deep else "shallow", "follow", None)
    b = bundles.make(kb, ks.id, note=note)
    click.echo(bundles.write(b, output))
    ui.info(f"bundle {b['id'][:12]}: set {ks.id}, {len(b['items'])} item(s)")


def _load_bundle(c, what: str):
    """A bundle file, or an inbox entry (bundle id prefix or set id)."""
    from . import bundle as bundles
    p = Path(what)
    if p.exists():
        return bundles.read(p)
    return bundles.bundle_of(c.kb, what)


@command(bundle_grp, "show", no_args_is_help=True)
@click.argument("what")
@click.option("--format", "fmt", default="text", type=click.Choice(["text", "md", "json"]), show_default=True)
@click.option("--against/--no-against", default=True, help="Compare with this store (what accepting would do).")
@click.option("--depth", default=4, show_default=True)
@pass_ctx
def bundle_show_cmd(c, what, fmt, against, depth):
    """Render a bundle (file or inbox entry) for review: provenance, plan, tree, items with excerpts and links."""
    from . import render as r
    b = _load_bundle(c, what)
    store_kb = None
    if against:
        try:
            store_kb = c.kb
        except KBError:
            store_kb = None
    v = r.bundle_view(b, store_kb, depth)
    click.echo(r.to_json(v) if fmt == "json" else r.bundle_text(v, md=fmt == "md"), nl=fmt == "json")


@command(bundle_grp, "check", no_args_is_help=True)
@click.argument("what")
@pass_ctx
def bundle_check_cmd(c, what):
    """Verify a bundle and say what applying it here would do (exit 1 if it can't be applied cleanly)."""
    from . import bundle as bundles
    out = bundles.check(c.kb, _load_bundle(c, what))
    ui.emit_json(out)
    if not out["ok"]:
        sys.exit(1)


@command(bundle_grp, "apply", no_args_is_help=True)
@click.argument("file", type=click.Path(dir_okay=False, exists=True, path_type=Path))
@click.option("--access", type=click.Choice(["public", "collaboration", "group", "private"]))
@click.option("--approved")
@pass_ctx
def bundle_apply_cmd(c, file, access, approved):
    """Apply a bundle file directly (skipping the inbox; agents: per 'accept' autonomy)."""
    from . import bundle as bundles
    kb = c.kb
    who = bundles._guard(kb, approved)
    ui.emit_json(bundles.apply(kb, bundles.read(file), approved=who, access=access))


@command(inbox_grp, "list")
@click.option("--status", default="pending", type=click.Choice(["pending", "accepted", "rejected", "all"]),
              show_default=True)
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def inbox_list_cmd(c, status, json_out):
    """Inbox entries (pending ones unless --status says otherwise)."""
    from . import bundle as bundles
    rows = bundles.entries(c.kb, status)
    if json_out:
        return ui.emit_json([e.as_dict() for e in rows])
    for e in rows:
        verdicts = ", ".join(f"{r['reviewer_kind']}:{r['verdict']}" for r in e.reviews) or "no reviews"
        click.echo(f"{e.bundle[:12]}  {e.status:<9} {e.set_id:<16} from {e.sender_name or e.sender}  "
                   f"{e.received_at[:10]}  ({verdicts})")


@command(inbox_grp, "receive", no_args_is_help=True)
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
@click.option("--accept", "accept_all", is_flag=True,
              help="Accept them too (they were reviewed elsewhere, e.g. by a merged pull request).")
@click.option("--approved", help="The human's approval (agents under 'ask' accept autonomy).")
@pass_ctx
def inbox_receive_cmd(c, paths, accept_all, approved):
    """Put bundle files into the inbox for review; for a directory, every bundle under it.

    A directory is typically a clone of an exchange repository after merges.
    """
    from . import bundle as bundles
    for p in paths:
        if p.is_dir():
            ui.emit_json(bundles.import_dir(c.kb, p, accept_all, approved))
            continue
        e = bundles.receive(c.kb, bundles.read(p), note=f"received from {p}")
        if accept_all:
            bundles.accept(c.kb, e.bundle, approved)
            e = bundles.get(c.kb, e.bundle)
        click.echo(f"{e.bundle[:12]} {e.status}")


@command(inbox_grp, "show", no_args_is_help=True)
@click.argument("ref")
@click.option("--format", "fmt", default="text", type=click.Choice(["text", "md", "json"]), show_default=True)
@pass_ctx
def review_show_cmd(c, ref, fmt):
    """An inbox entry: the bundle rendered against this store, then the reviews so far."""
    from . import bundle as bundles
    from . import render as r
    kb = c.kb
    e = bundles.get(kb, ref)
    v = r.bundle_view(bundles.bundle_of(kb, ref), kb)
    v["inbox"] = e.as_dict()
    if fmt == "json":
        return click.echo(r.to_json(v))
    click.echo(r.bundle_text(v, md=fmt == "md"))
    click.echo(("## " if fmt == "md" else "") + f"Reviews ({e.status})")
    for rv in e.reviews:
        click.echo(f"- {rv['at'][:16]} {rv['reviewer']} ({rv['reviewer_kind']}): {rv['verdict']}. {rv['text'] or ''}")
    if not e.reviews:
        click.echo("- none yet")


@command(inbox_grp, "review", no_args_is_help=True)
@click.argument("ref")
@click.option("--verdict", required=True, type=click.Choice(["accept", "reject", "changes", "comment"]))
@click.option("--text", required=True, help="Your reasoning, for the person who decides.")
@click.option("--reviewer", help="Who (default: you, or 'claude' when run by an agent).")
@pass_ctx
def inbox_review_cmd(c, ref, verdict, text, reviewer):
    """Record a review (people and LLMs). An LLM's verdict is advice; deciding follows the 'accept' autonomy."""
    from . import bundle as bundles
    e = bundles.review(c.kb, ref, verdict, text, reviewer)
    click.echo(f"{e.bundle[:12]}: {len(e.reviews)} review(s)")


@command(inbox_grp, "accept", no_args_is_help=True)
@click.argument("ref")
@click.option("--note")
@click.option("--access", type=click.Choice(["public", "collaboration", "group", "private"]),
              help="Relabel more restricted items to this level (a deliberate decision).")
@click.option("--approved", help="The human's approval (agents under 'ask' accept autonomy).")
@pass_ctx
def review_accept_cmd(c, ref, note, access, approved):
    """Accept an entry: apply its bundle to this store in one transaction."""
    from . import bundle as bundles
    ui.emit_json(bundles.accept(c.kb, ref, approved, note, access))


@command(inbox_grp, "reject", no_args_is_help=True)
@click.argument("ref")
@click.option("--reason", required=True)
@click.option("--approved")
@pass_ctx
def review_reject_cmd(c, ref, reason, approved):
    """Reject an entry, saying why (kept with the entry and in the store's history)."""
    from . import bundle as bundles
    e = bundles.reject(c.kb, ref, reason, approved)
    click.echo(f"{e.bundle[:12]} {e.status}")


# -- git, forges, secrets -----------------------------------------------------------

def _repo_arg(fn):
    return click.option("--repo", type=click.Path(file_okay=False, exists=True, path_type=Path), default=".",
                        show_default=True, help="The repository.")(fn)


@command(exchange_hooks_grp, "install")
@click.argument("names", nargs=-1)
@_repo_arg
def git_hooks_install_cmd(names, repo):
    """Add the kb block to hook scripts (existing hooks are kept)."""
    from .githooks import DEFAULT, install
    for p in install(repo, list(names) or DEFAULT):
        click.echo(f"installed {p}")


@command(exchange_hooks_grp, "remove")
@click.argument("names", nargs=-1)
@_repo_arg
def git_hooks_remove_cmd(names, repo):
    """Remove the kb block from hook scripts."""
    from .githooks import HOOKS, remove
    for p in remove(repo, list(names) or HOOKS):
        click.echo(f"removed kb from {p}")


@command(exchange_hooks_grp, "status")
@_repo_arg
def git_hooks_status_cmd(repo):
    """Which git hooks run kb."""
    from .githooks import status
    for name, st in status(repo).items():
        click.echo(f"{name:<12} {st}")


@command(exchange_grp, "init", no_args_is_help=True)
@click.argument("path", type=click.Path(file_okay=False, path_type=Path))
def exchange_init_cmd(path):
    """Create an exchange repository (git, README, hooks) for a store's incoming bundles."""
    from .githooks import init_exchange
    for p in init_exchange(path):
        click.echo(f"created {p}")


def _git_hook(which, repo):
    import os
    for v in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX"):
        if which != "pre-commit" or v != "GIT_INDEX_FILE":
            os.environ.pop(v, None)    # set by git for hooks; would confuse kb's own git calls
    from . import githooks
    repo = Path(repo).resolve()
    if which == "pre-commit":
        code, text = githooks.run_pre_commit(repo)
    elif which == "pre-push":
        code, text = githooks.run_pre_push(repo, sys.stdin.read())
    else:
        code, text = githooks.run_post_merge(repo)
    if text:
        print(text, file=sys.stderr)
    sys.exit(code)


@command(hook_grp, "git-pre-commit")
@click.option("--repo", default=".")
def hook_git_pre_commit_cmd(repo):
    """git pre-commit: staged bundles verify; existing bundles are untouched."""
    _git_hook("pre-commit", repo)


@command(hook_grp, "git-pre-push")
@click.option("--repo", default=".")
@click.argument("args", nargs=-1)
def hook_git_pre_push_cmd(repo, args):
    """git pre-push: the same for every commit being pushed."""
    _git_hook("pre-push", repo)


@command(hook_grp, "git-post-merge")
@click.option("--repo", default=".")
@click.argument("args", nargs=-1)
def hook_git_post_merge_cmd(repo, args):
    """git post-merge: a one-line notice about bundles to import."""
    _git_hook("post-merge", repo)


@command(forge_grp, "list")
@pass_ctx
def forge_list_cmd(c):
    """Configured forges and where their tokens come from."""
    from . import forge, secrets
    for f in forge.configured(c.kb.cfg.raw):
        src = secrets.parse(f.token).describe() if f.token is not None else "env (" + ", ".join(
            s.split(":", 1)[1] for s in f.token_specs() if s.startswith("env:")) + ")"
        click.echo(f"{f.name:<12} {f.type:<8} {f.host:<24} token from {src}")


@command(forge_grp, "add", no_args_is_help=True)
@click.argument("name")
@click.option("--type", "ftype", required=True, type=click.Choice(["github", "gitea", "forgejo", "gogs"]))
@click.option("--host", required=True)
@click.option("--api", help="API base URL (default: https://HOST/api/v1, or api.github.com).")
@click.option("--token-from", help="Secret spec, e.g. 'cmd:pass show kb/forge/NAME' (recommended) or file:PATH.")
def forge_add_cmd(name, ftype, host, api, token_from):
    """Add a forge to your user config (tokens are personal; never in a store)."""
    from .forge import add_config
    try:
        p = add_config(name, ftype, host, api, token_from)
    except KBError as exc:
        raise click.ClickException(str(exc)) from None
    click.echo(f"added [forges.{name}] to {p}; next: kb forge auth {name}")


@command(forge_grp, "auth", no_args_is_help=True)
@click.argument("name")
@click.option("--token-from", help="Try this secret spec instead of the configured one.")
@pass_ctx
def forge_auth_cmd(c, name, token_from):
    """Explain how to get and store a token for forge NAME, then test it."""
    from . import forge, secrets
    fc = forge.by_name(c.kb.cfg.raw, name)
    click.echo(f"Forge {fc.name}: {fc.type} at {fc.host}")
    click.echo(f"1. Create a token at {fc.token_page}")
    click.echo(f"   with {fc.scopes}.")
    click.echo(f"2. Store it in pass (recommended):  pass insert kb/forge/{fc.name}")
    click.echo(f"   and point kb at it:  token = {{command = \"pass show\", id = \"kb/forge/{fc.name}\"}}")
    click.echo(f"   in [forges.{fc.name}] of {forge.user_config_path()}")
    click.echo("   (or a file readable only by you: chmod 600 FILE; token = {file = \"FILE\"};")
    click.echo(f"    or the environment: KB_FORGE_TOKEN_{fc.name.upper()} / KB_FORGE_TOKEN)")
    click.echo("3. Testing...")
    try:
        cl = forge.client(fc, token_from)
        click.echo(f"   token works: logged in as {cl.whoami()} ({secrets.mask(cl.token)})")
    except KBError as exc:
        click.echo(f"   not yet: {exc}")
        sys.exit(1)


def _repo(c, forge_name, repo, remote):
    from . import forge
    r = forge.repo_for(c.kb.cfg.raw, c.kb.root, remote, forge_name, repo)
    return forge.client(r.forge), r


def _repo_options(fn):
    for o in reversed([
        click.option("--forge", "forge_name", help="Forge name (default: matched from the git remote's host)."),
        click.option("--repo", help="OWNER/NAME (default: from the git remote)."),
        click.option("--remote", default="origin", show_default=True),
    ]):
        fn = o(fn)
    return fn


@command(pr_grp, "create", no_args_is_help=True)
@click.option("--head", required=True, help="Branch with the changes (push it first, or use kb push --land pr).")
@click.option("--base", help="Target branch (default: the current branch).")
@click.option("--title", required=True)
@click.option("--body", default="")
@_repo_options
@pass_ctx
def pr_create_cmd(c, head, base, title, body, forge_name, repo, remote):
    """Open a pull request."""
    from . import gitutil
    cl, r = _repo(c, forge_name, repo, remote)
    ui.emit_json(cl.pr_create(r.owner, r.name, head, base or gitutil.current_branch(c.kb.root), title, body))


@command(pr_grp, "list")
@click.option("--state", default="open", type=click.Choice(["open", "closed", "all"]), show_default=True)
@click.option("--json", "json_out", is_flag=True)
@_repo_options
@pass_ctx
def pr_list_cmd(c, state, json_out, forge_name, repo, remote):
    """List pull requests."""
    cl, r = _repo(c, forge_name, repo, remote)
    rows = cl.pr_list(r.owner, r.name, state)
    if json_out:
        return ui.emit_json(rows)
    for p in rows:
        click.echo(f"#{p['number']:<5} {p['state']:<7} {p['head']} -> {p['base']}  {p['title']}  ({p['author']})")


@command(pr_grp, "show", no_args_is_help=True)
@click.argument("number", type=int)
@_repo_options
@pass_ctx
def pr_show_cmd(c, number, forge_name, repo, remote):
    """One pull request."""
    cl, r = _repo(c, forge_name, repo, remote)
    ui.emit_json(cl.pr_get(r.owner, r.name, number))


@command(pr_grp, "merge", no_args_is_help=True)
@click.argument("number", type=int)
@click.option("--method", default="merge", type=click.Choice(["merge", "squash", "rebase"]), show_default=True)
@click.option("--message")
@click.option("--approved", help="The human's approval (agents under 'ask' merge autonomy).")
@_repo_options
@pass_ctx
def pr_merge_cmd(c, number, method, message, approved, forge_name, repo, remote):
    """Merge a pull request (agents: per 'merge' autonomy)."""
    _guard_forge(c.kb, "merge", approved)
    cl, r = _repo(c, forge_name, repo, remote)
    ui.emit_json(cl.pr_merge(r.owner, r.name, number, method, message))


@command(pr_grp, "close", no_args_is_help=True)
@click.argument("number", type=int)
@click.option("--approved")
@_repo_options
@pass_ctx
def pr_close_cmd(c, number, approved, forge_name, repo, remote):
    """Close a pull request without merging (agents: per 'merge' autonomy)."""
    _guard_forge(c.kb, "merge", approved)
    cl, r = _repo(c, forge_name, repo, remote)
    ui.emit_json(cl.pr_close(r.owner, r.name, number))


@command(pr_grp, "comment", no_args_is_help=True)
@click.argument("number", type=int)
@click.option("--body", required=True)
@_repo_options
@pass_ctx
def pr_comment_cmd(c, number, body, forge_name, repo, remote):
    """Comment on a pull request."""
    cl, r = _repo(c, forge_name, repo, remote)
    ui.emit_json(cl.pr_comment(r.owner, r.name, number, body))


def _guard_forge(kb, action, approved):
    if not kb.cfg.is_agent:
        return
    level = kb.cfg.autonomy_for(action)
    if level == "never":
        raise KBError(f"autonomy: {action} of pull requests is reserved for the human")
    if level == "ask" and not approved:
        raise KBError(f"autonomy: {action} needs the human's approval; ask, then pass --approved \"<their words>\"")


@secret_grp.command("test", no_args_is_help=True)
@click.argument("spec")
@handle_errors
def secret_test_cmd(spec):
    """Resolve SPEC and show where it came from, masked: cmd:pass show NAME | file:PATH | env:VAR | value:..."""
    from . import secrets
    s = secrets.parse(spec)
    click.echo(f"{s.describe()} -> {secrets.mask(secrets.resolve(s))}")


# -- the web browser ----------------------------------------------------------------

@command(main, "web")
@click.option("--host", default="127.0.0.1", show_default=True,
              help="The address to listen on: 127.0.0.1 (this computer only), 0.0.0.0 (every interface), a name ...")
@click.option("--port", default=7700, show_default=True, help="The TCP port (0: any free one).")
@click.option("--socket", "socket_path", type=click.Path(path_type=Path), is_flag=False, flag_value="",
              help="Listen on a Unix socket instead of TCP (only you may connect; default with no PATH: "
                   "$XDG_RUNTIME_DIR/kb/web.sock). Forward it with ssh -L.")
@click.option("--token", metavar="SPEC", help="The token clients give, as a secret spec (file:PATH, env:VAR, ...); "
                                               "default on TCP: a new one each time.")
@click.option("--no-token", is_flag=True, help="Want no token (127.0.0.1 only): anyone on this computer can read the store.")
@click.option("--allow-host", "allow_hosts", multiple=True, metavar="NAME",
              help="Accept requests for this host name too (repeatable), e.g. behind a proxy or an SSH forward.")
@click.option("--theme", type=click.Choice(["auto", "light", "dark"]), default="auto", show_default=True,
              help="The colour theme until a reader picks one (auto follows the browser's).")
@click.option("--open", "open_it", is_flag=True, help="Open it in the web browser.")
@pass_ctx
def web_cmd(c, host, port, socket_path, token, no_token, allow_hosts, theme, open_it):
    """A web UI for the store: search, browse, read items and their files, add web pages.

    It serves the store of the store context (read-only: what it adds goes
    through kb add, in the background). On TCP it listens on this computer
    only, unless --host says otherwise, and wants a token: open the address
    it prints, which carries the token once. On a Unix socket only you can
    connect. The wckb-connector add-on reaches the same pages with no port
    at all, through its native host (kb browser).

    \b
      kb web                               # http://localhost:7700/?token=...
      kb web --port 0 --open               # any free port, opened in the browser
      kb web --socket                      # $XDG_RUNTIME_DIR/kb/web.sock
      ssh -N -L 7700:/run/user/1000/kb/web.sock lab     # ... and read it from another computer
    """
    from . import web
    why = web.available()
    if why:
        raise KBError(why)
    from .config import store_context
    from .web.serve import default_socket, serve
    ctx = store_context(root=c.root)
    if socket_path is not None and str(socket_path) == "":
        socket_path = default_socket()

    def ready(url):
        ui.info(f"kb web for the store {ctx.name} ({ctx.location}): {url}")
        ui.info("stop it with Ctrl-C")
        if open_it and socket_path is None:
            import webbrowser
            webbrowser.open(url)
    serve(ctx, host, port, socket_path, token, no_token, allow_hosts, ready, theme=theme)


@command(browser_grp, "install")
@click.option("--route", metavar="ROUTE",
              help="Where the store is: local (this computer: the default), ssh://[USER@]HOST[:PORT] (kb runs "
                   "there over SSH), unix:PATH or tcp://HOST:PORT (a socket forwarded by ssh -L to kb browser "
                   "serve there). Kept from before unless given.")
@click.option("--remote-kb", metavar="COMMAND", help="ssh: the kb command on the remote host (default: kb), e.g. "
                                                      "~/.local/bin/kb.")
@click.option("--ssh-option", "ssh_options", multiple=True, metavar="OPT",
              help="ssh: an option for ssh (repeatable), e.g. -oControlMaster=auto.")
@click.option("--token", metavar="SPEC", help="tcp: the secret spec of the server's token, e.g. "
                                               "file:~/.config/kb/browser-token (see kb secret test).")
@click.option("--profile", metavar="NAME|DIR", help="The Firefox profile to put the add-on in (default: the "
                                                     "default profile).")
@click.option("--xpi", type=click.Path(dir_okay=False, exists=True, path_type=Path),
              help="Put this add-on file in the profile (a signed one), not one packed from kb's copy.")
@click.option("--no-addon", is_flag=True, help="Only connect: the add-on is installed from Firefox (see kb browser pack).")
@click.option("--no-test", is_flag=True, help="Don't try the route afterwards.")
def browser_install_cmd(route, remote_kb, ssh_options, token, profile, xpi, no_addon, no_test):
    """Connect Firefox to kb: the native messaging host, its route, and the wckb-connector add-on.

    Firefox runs the native host for the add-on, and only for it. The host
    answers here (route local) or relays to kb on another computer: over an
    SSH login (route ssh://HOST: keys or an agent, nothing typed), or to a
    socket forwarded by ssh -L from one where kb browser serve listens there
    (unix:PATH, or tcp://HOST:PORT with a token). The add-on is put in a
    Firefox profile, where Firefox finds it when next started and asks to
    enable it. Firefox installs only add-ons Mozilla signed: an unsigned one
    can be tried for a session (about:debugging, Load Temporary Add-on), or
    kept in Developer Edition, Nightly or ESR (xpinstall.signatures.required
    false). Run it again to change the route.

    \b
      kb browser install                                   # the store is on this computer
      kb browser install --route ssh://me@lab.example.org --remote-kb '~/.local/bin/kb'
      kb browser install --route unix:/run/user/1000/kb-lab.sock --no-addon
    """
    from . import browser
    from .connector import Client, parse_route, read_settings
    got = browser.install(route, remote_kb, ssh_options, token, profile, xpi, addon=not no_addon)
    ui.info(f"route {got['route']} (in {got['settings']})")
    for f in got["host"]:
        ui.info(f"wrote {f}")
    a = got.get("addon")
    if a:
        ui.info(f"put the add-on {a['version']} in the Firefox profile {a['profile']}: {a['path']}")
        ui.info("restart Firefox; it asks whether to enable wckb-connector. Then set the store context in "
                "the add-on's settings.")
        if not a["signed"]:
            ui.info("warning: this add-on file is not signed by Mozilla: release Firefox will not enable it. "
                    "Try it for a session with about:debugging (Load Temporary Add-on: "
                    f"{browser.ADDON_DIR / 'manifest.json'}), or see docs/howto/browser.md")
    if not no_test:
        c = Client(parse_route(got["route"]), read_settings())
        try:
            h = c.call("hello", timeout=60)
            ui.info(f"route works: kb {h['kb']} on {h['host']}")
        except KBError as exc:
            ui.info(f"warning: the route does not work yet: {exc}")
        finally:
            c.close()


@command(browser_grp, "status")
@click.option("--context", "context_name", metavar="NAME", help="Also ask kb about this store context.")
@click.option("--url", metavar="URL", help="Also ask whether the store holds this URL (with --context).")
@click.option("--profile", metavar="NAME", help="Only this Firefox profile.")
@click.option("--no-test", is_flag=True, help="Don't try the route.")
@click.option("--json", "json_out", is_flag=True)
def browser_status_cmd(context_name, url, profile, no_test, json_out):
    """What connects Firefox to kb: the native host, the route (tried), and the add-on in each profile."""
    from . import browser
    from .connector import Client
    v = browser.status(profile)
    if not no_test:
        c = Client()
        try:
            v["test"] = {"hello": c.call("hello", timeout=60)}
            if context_name:
                v["test"]["info"] = c.call("info", context=context_name)
                if url:
                    v["test"]["lookup"] = c.call("lookup", context=context_name, urls=[url])["results"][url]
        except KBError as exc:
            v["test"] = v.get("test", {}) | {"error": str(exc)}
        finally:
            c.close()
    if json_out:
        return ui.emit_json(v)
    ui.browser_status(v)


@command(browser_grp, "pack")
@click.option("-o", "--output", type=click.Path(path_type=Path), help="The file (or directory) to write.")
@click.option("--open", "open_it", is_flag=True, help="Then hand it to Firefox, which asks whether to install it.")
def browser_pack_cmd(output, open_it):
    """Write the wckb-connector add-on as a file (.xpi), to install from Firefox.

    Firefox: Add-ons and themes, the gear, Install Add-on From File (or
    --open). Release Firefox wants it signed by Mozilla; kb browser install
    --help says what else works. kb browser install --no-addon still sets up
    kb's side.
    """
    from . import browser
    xpi = browser.pack(output)
    click.echo(xpi)
    if open_it:
        browser.open_in_firefox(xpi)
        ui.info(f"gave {xpi.name} to Firefox")


@command(browser_grp, "serve")
@click.option("--stdio", is_flag=True, help="On stdin and stdout (what an ssh route runs).")
@click.option("--socket", "socket_path", type=click.Path(path_type=Path),
              help="On this Unix socket (default: $XDG_RUNTIME_DIR/kb/browser.sock), only you may use.")
@click.option("--listen", metavar="HOST:PORT", help="On a TCP address instead, e.g. 127.0.0.1:7766; clients give a token.")
@click.option("--token", metavar="SPEC", help="With --listen: the token's secret spec (default: browser.token, "
                                               "else ~/.config/kb/browser-token, made if missing).")
def browser_serve_cmd(stdio, socket_path, listen, token):
    """Answer the add-on's requests here, for a browser on another computer.

    Run it where the store is, and forward its socket to the browser's
    computer with ssh -L; there, kb browser install --route unix:PATH (or
    tcp://HOST:PORT). An ssh route needs no server: it runs kb browser serve
    --stdio itself.

    \b
      kb browser serve                                    # here, on a Unix socket
      ssh -N -L /run/user/1000/kb-lab.sock:/run/user/1000/kb/browser.sock lab   # on the browser's computer
    """
    from . import connector
    if sum(map(bool, (stdio, socket_path, listen))) > 1:
        raise KBError("give one of --stdio, --socket and --listen")
    connector.serve(stdio, socket_path, listen, token,
                    ready=None if stdio else (lambda where: ui.info(f"serving the browser add-on on {where}")))


@command(browser_grp, "uninstall")
@click.option("--profile", metavar="NAME|DIR", help="The Firefox profile to take the add-on from (default: the default).")
@click.option("--keep-addon", is_flag=True, help="Leave the add-on in the profile.")
def browser_uninstall_cmd(profile, keep_addon):
    """Disconnect Firefox from kb: remove the native host and its manifest, and the add-on kb put in a profile."""
    from . import browser
    prof = None if keep_addon else browser.pick_profile(profile)
    for f in browser.uninstall(prof, addon=not keep_addon):
        ui.info(f"removed {f}")


@command(browser_grp, "host", hidden=True)
@click.argument("args", nargs=-1)
def browser_host_cmd(args):
    """The native messaging host: Firefox runs it (ARGS: the manifest's path and the add-on's ID)."""
    from . import connector
    connector.host()


# -- policy ---------------------------------------------------------------------

@command(policy_grp, "list")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def policy_list_cmd(c, json_out):
    """Policies available here (this store, reachable stores, builtins); * = selected."""
    from . import policy
    kb = c.kb
    sel = {policy.parse_spec(x)[0]: x for x in policy.settings(kb).get("policy", {}).get("use", [])}
    rows = [{"name": e.name, "version": e.version, "type": e.type, "stage": e.stage, "source": e.source,
             "selected": e.name in sel, "summary": e.summary} for e in policy.available(kb)]
    if json_out:
        return ui.emit_json(rows)
    for r in rows:
        mark = "*" if r["selected"] else " "
        click.echo(f"{mark} {r['name']:<20} v{r['version']:<3} {r['type']:<12} {r['stage']:<10} {r['source']:<10} {r['summary']}")


@command(policy_grp, "show", no_args_is_help=True)
@click.argument("spec")
@pass_ctx
def policy_show_cmd(c, spec):
    """A policy's metadata and content (NAME, NAME@N or NAME@draft)."""
    from .policy import resolve
    e = resolve(c.kb, spec)
    click.echo(f"# {e.spec} ({e.type}, {e.stage}, from {e.source})" + (f", based on {e.based_on}" if e.based_on else ""))
    if e.summary:
        click.echo(e.summary)
    click.echo("")
    click.echo(e.content, nl=False)


def _read_content(file):
    if file is None:
        return None
    return sys.stdin.read() if str(file) == "-" else Path(file).read_text()


@command(policy_grp, "new", no_args_is_help=True)
@click.argument("name")
@click.option("--type", "ptype", required=True, type=click.Choice(["instructions", "skill", "hook", "settings"]))
@click.option("--file", "file", required=True, type=click.Path(dir_okay=False, allow_dash=True))
@click.option("--title")
@click.option("--summary")
@click.option("--order", type=int, help="Position of an instructions snippet (lower first).")
@click.option("--applies-to", multiple=True, help="Store scope it is meant for (repeatable).")
@pass_ctx
def policy_new_cmd(c, name, ptype, file, title, summary, order, applies_to):
    """Create a draft policy in this store."""
    from .policy import new
    rec = new(c.kb, name, ptype, _read_content(file), title, summary, order, applies_to)
    click.echo(f"{rec.id} {name}@{rec.data['version']} (draft)")


@command(policy_grp, "edit", no_args_is_help=True)
@click.argument("name")
@click.option("--file", "file", required=True, type=click.Path(dir_okay=False, allow_dash=True))
@pass_ctx
def policy_edit_cmd(c, name, file):
    """Replace the content of this store's draft of NAME."""
    from .policy import edit
    rec = edit(c.kb, name, _read_content(file))
    click.echo(f"{rec.id} {name}@{rec.data['version']} (draft)")


@command(policy_grp, "revise", no_args_is_help=True)
@click.argument("name")
@click.option("--file", "file", type=click.Path(dir_okay=False, allow_dash=True), help="New content (default: copy current).")
@pass_ctx
def policy_revise_cmd(c, name, file):
    """Start the next version as a draft here (forks builtin or neighbor policies)."""
    from .policy import revise
    rec = revise(c.kb, name, _read_content(file))
    click.echo(f"{rec.id} {name}@{rec.data['version']} (draft; edit, then kb policy release {name})")


@command(policy_grp, "release", no_args_is_help=True)
@click.argument("name")
@click.option("--approved", help="The human's approval (agents under 'ask' policy autonomy).")
@pass_ctx
def policy_release_cmd(c, name, approved):
    """Freeze this store's draft of NAME as a released version."""
    from .policy import release
    rec = release(c.kb, name, approved)
    click.echo(f"{rec.id} {name}@{rec.data['version']} released")


@command(policy_grp, "deprecate", no_args_is_help=True)
@click.argument("name")
@click.option("--approved")
@pass_ctx
def policy_deprecate_cmd(c, name, approved):
    """Mark the latest released version of NAME here as deprecated."""
    from .policy import deprecate
    rec = deprecate(c.kb, name, approved)
    click.echo(f"{rec.id} {name}@{rec.data['version']} deprecated")


@command(policy_grp, "use", no_args_is_help=True)
@click.argument("specs", nargs=-1, required=True)
@click.option("--approved")
@pass_ctx
def policy_use_cmd(c, specs, approved):
    """Select policies (NAME follows the latest release; NAME@N pins). Then kb policy enact."""
    from .policy import use
    click.echo(" ".join(use(c.kb, list(specs), approved)))


@command(policy_grp, "drop", no_args_is_help=True)
@click.argument("names", nargs=-1, required=True)
@click.option("--approved")
@pass_ctx
def policy_drop_cmd(c, names, approved):
    """Deselect policies. Then kb policy enact."""
    from .policy import drop
    click.echo(" ".join(drop(c.kb, list(names), approved)))


@command(policy_grp, "enact")
@click.option("--target", help="Override the target: a directory, or 'user' for ~/.claude.")
@click.option("--dry-run", is_flag=True, help="Show what would change.")
@pass_ctx
def policy_enact_cmd(c, target, dry_run):
    """Write the selected policies: CLAUDE.md block, skills, hooks; record them in policy.lock.json."""
    from .policy import enact
    r = enact(c.kb, target, dry_run)
    click.echo(f"target: {r['target']}")
    click.echo("policies: " + ", ".join(r["policies"]))
    for ch in r["changes"]:
        click.echo(f"{ch['action']:<7} {ch['path']}")
        if dry_run and ch["diff"]:
            click.echo(ch["diff"])
    if not r["changes"]:
        click.echo("nothing to change")


@command(policy_grp, "status")
@click.option("--json", "json_out", is_flag=True)
@pass_ctx
def policy_status_cmd(c, json_out):
    """What needs attention: unenacted selections, newer versions, hand edits of enacted files."""
    from .policy import status
    items = status(c.kb)
    if json_out:
        return ui.emit_json(items)
    for i in items:
        click.echo(f"{i.get('policy', '-'):<20} {i['what']}")
        click.echo(f"{'':<20} fix: {i['fix']}")
    if not items:
        click.echo("policy is enacted and current")


@command(policy_grp, "diff", no_args_is_help=True)
@click.argument("name")
@click.option("--against", help="Compare with this version instead of the enacted text.")
@pass_ctx
def policy_diff_cmd(c, name, against):
    """Enacted text vs its source version (or two versions)."""
    from .policy import diff
    click.echo(diff(c.kb, name, against) or "no difference", nl=False)


@command(policy_grp, "capture", no_args_is_help=True)
@click.argument("name")
@pass_ctx
def policy_capture_cmd(c, name):
    """Turn edits made to an enacted CLAUDE.md snippet or skill into a draft version here."""
    from .policy import capture
    rec = capture(c.kb, name)
    click.echo(f"{rec.id} {name}@{rec.data['version']} (draft; review, then kb policy release {name})")


@command(policy_grp, "autonomy")
@click.argument("assignments", nargs=-1)
@pass_ctx
def policy_autonomy_cmd(c, assignments):
    """Show autonomy, or set it (people only): capture=auto review=ask push=ask push.home=auto ..."""
    from .policy import AUTONOMY_MEANING, set_autonomy
    kb = c.kb
    if assignments:
        set_autonomy(kb, list(assignments))
        from .items import Store
        kb = Store.open(kb.root)
    from .federation import neighbors
    for key in ("capture", "review", "curate", "policy", "pull", "accept", "merge"):
        if key in kb.cfg.autonomy:
            click.echo(f"{key:<16} {kb.cfg.autonomy_for(key):<6} {AUTONOMY_MEANING[key]}")
    for n in [x.name for x in neighbors(kb)] or ["default"]:
        click.echo(f"{'push.' + n:<16} {kb.cfg.autonomy_for('push', n):<6} {AUTONOMY_MEANING['push']}")
    if assignments:
        click.echo("now run kb policy enact so CLAUDE.md shows the change")


@command(cli_grp, "search", no_args_is_help=True)
@click.argument("words", nargs=-1, required=True)
@click.option("--limit", default=8, show_default=True, help="Suggest at most this many commands.")
@click.option("--json", "json_out", is_flag=True)
def cli_search_cmd(words, limit, json_out):
    """Suggest command lines for a task, from the words of every command's name, help and options.

    Words match the names, help texts and options of all of kb's commands
    (plurals and -ing/-ed forms too, the beginnings of longer words, and a
    few synonyms: delete finds retract, find finds search). Each suggestion
    is the command with its required arguments and the options that matched;
    kb COMMAND --help says the rest.
    """
    from .cmdline import search
    rows = search(main, " ".join(words), limit)
    if json_out:
        return ui.emit_json(rows)
    if not rows:
        return ui.info("no command matches those words (kb --help lists them all)")
    ui.command_hits(rows)


@command(cli_grp, "tree")
@click.argument("path", nargs=-1)
@click.option("-o", "--options", is_flag=True, help="Show each command's options.")
@click.option("-d", "--doc", is_flag=True, help="Show each command's whole help text.")
@click.option("-O", "--option-doc", is_flag=True, help="Show each command's options with their help (implies --options).")
@click.option("--json", "json_out", is_flag=True, help="The tree as nested JSON objects, with all of the above.")
def cli_tree_cmd(path, options, doc, option_doc, json_out):
    """The command tree: every command with its arguments, or the branch at PATH.

    PATH names a family or a command, its words separated by spaces or dots:
    kb cli tree item, kb cli tree forge pr, kb cli tree forge.pr.merge.
    Hidden commands are left out unless PATH names one.
    """
    from .cmdline import tree
    node = tree(main, " ".join(path))
    if json_out:
        return ui.emit_json(node)
    ui.command_tree(node, options=options, doc=doc, option_doc=option_doc)


if __name__ == "__main__":
    main()
