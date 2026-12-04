"""Rendering for the CLI.  No data processing here, only presentation."""

import json
import sys

import click


def field_guide(kind: str, fields: list[dict]) -> str:
    """kb new KIND --help: the fields of KIND, required first, with how to give each and allowed values."""
    lines = [f"Fields of a {kind} (* required; + one of these):", ""]
    for f in fields:
        mark = "+" if f.get("either") else "*" if f["required"] else " "
        lines.append(f"  {mark} {f['name']:<14} {f['option']}")
        if f["enum"]:
            lines.append(f"    {'':<14} one of: {', '.join(map(str, f['enum']))}")
        if f["description"]:
            lines.append(f"    {'':<14} {f['description'].rstrip('.')}.")
    lines += ["", f"The full schema: kb item schema {kind}"]
    return "\n".join(lines)


def emit_json(obj) -> None:
    click.echo(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


def local_time(stamp: str | None) -> str:
    """An ISO UTC timestamp (2026-12-02T20:37:49Z) as local time to the minute, as ls -l shows times."""
    from datetime import datetime
    if not stamp:
        return "-"
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return stamp


def item_line(row, show_current: bool = True, store: str | None = None, created: bool = False) -> str:
    """One line per item: [store] id kind status [created] title (summary on --long)."""
    get = row.get if isinstance(row, dict) else (lambda k, d=None: row[k] if k in row.keys() else d)
    status = get("status") or "-"
    if created:
        status = f"{status:<10} {local_time(get('created_at')):<16}"
    mark = "" if not show_current or get("current", 1) else "  [superseded]"
    prefix = f"{store + ':':<12} " if store else ""
    also = get("also_in")
    if also:
        mark += f"  (also in {', '.join(also)})"
    return f"{prefix}{get('id'):<16} {get('kind'):<11} {status:<10} {get('title')}{mark}"


def item_list(rows, long: bool = False, with_store: bool = False, created: bool = False) -> None:
    for r in rows:
        click.echo(item_line(r, store=r.get("store") if with_store else None, created=created))
        if long:
            summary = r["summary"] if not isinstance(r, dict) else r.get("summary")
            click.echo(f"{'':<16} {summary}")


def problems(probs) -> None:
    for p in probs:
        color = "red" if p.level == "error" else "yellow"
        click.echo(click.style(f"{p.level}: ", fg=color) + f"{p.where}: [{p.code}] {p.message}")
        if p.hint:
            click.echo(f"    hint: {p.hint}")


def summary_counts(probs) -> None:
    e = sum(p.level == "error" for p in probs)
    w = sum(p.level == "warning" for p in probs)
    msg = f"{e} error(s), {w} warning(s)"
    click.echo(click.style(msg, fg="red" if e else ("yellow" if w else "green")), err=True)


def info(msg: str) -> None:
    """A message for the person (on stderr), logged at level info as well."""
    import logging
    from .logs import tell
    tell(logging.getLogger("kb.cli"), logging.INFO, msg)


def stderr(msg: str) -> None:
    print(msg, file=sys.stderr)


def command_hits(rows: list[dict]) -> None:
    """kb cli search: each suggested command line, what the command does, and the options that matched."""
    for r in rows:
        click.echo(click.style(r["line"], bold=True))
        click.echo(f"    {r['summary']}")
        width = max((len(o["option"]) for o in r["options"]), default=0)
        for o in r["options"]:
            click.echo(f"    {o['option']:<{width}}  {_first_sentence(o['help'])}".rstrip())


def command_tree(node: dict, options: bool = False, doc: bool = False, option_doc: bool = False) -> None:
    """kb cli tree: commands as a tree, each with its arguments; DOC adds help texts, OPTIONS the options
    (OPTION_DOC with their help)."""
    import shutil
    import textwrap
    width = min(shutil.get_terminal_size((100, 24)).columns, 120)

    def details(n, pre):
        lines = []
        if doc and n["help"]:
            lines += n["help"].splitlines()
        if (options or option_doc) and n["options"]:
            if lines:
                lines.append("")
            w = min(max(len(o["option"]) for o in n["options"]), 28)
            for o in n["options"]:
                name = o["option"] + (" (required)" if o["required"] and not option_doc else "")
                if not option_doc or not o["help"]:
                    lines.append(name)
                    continue
                room = max(width - len(pre) - w - 2, 30)
                text = textwrap.wrap(o["help"] + (" (required)" if o["required"] else ""), room)
                if len(o["option"]) > w:
                    lines += [name] + [" " * (w + 2) + t for t in text]
                else:
                    lines += [f"{name:<{w}}  {text[0]}"] + [" " * (w + 2) + t for t in text[1:]]
        for line in lines:
            click.echo((pre + line).rstrip())
        if lines and (doc or option_doc):
            click.echo(pre.rstrip())

    def label(n, name):
        return click.style(name, bold=True) + (f" {n['usage']}" if n["usage"] else "")

    def walk(n, prefix, last):
        click.echo(prefix + ("└── " if last else "├── ") + label(n, n["name"]))
        below = prefix + ("    " if last else "│   ")
        kids = n.get("commands", [])
        details(n, below + ("│   " if kids else "    "))
        for i, k in enumerate(kids):
            walk(k, below, i == len(kids) - 1)

    click.echo(label(node, node["command"]))
    kids = node.get("commands", [])
    details(node, "│   " if kids else "    ")
    for i, k in enumerate(kids):
        walk(k, "", i == len(kids) - 1)


def settings_rows(rows) -> None:
    """kb llm settings: setting, value, where it comes from."""
    w = max((len(r[0]) for r in rows), default=0)
    for name, value, source in rows:
        click.echo(f"{name:<{w}}  {value}" + (f"  ({source})" if source else ""))


def _first_sentence(text: str, most: int = 100) -> str:
    """TEXT up to the end of its first sentence, and at most MOST characters."""
    end = text.find(". ")
    text = text if end < 0 else text[:end + 1]
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


MODE_COLOR = {"auto": "green", "ask": "yellow", "manual": "cyan"}


def findings(rows: list[dict], indent: str = "") -> None:
    """Doctor findings: mode, code, what is wrong, and the fix."""
    for f in rows:
        mode = click.style(f"{f['mode']:<7}", fg=MODE_COLOR.get(f["mode"]))
        click.echo(f"{indent}{mode}{f['code']:<15} {f['summary']}")
        click.echo(f"{indent}{'':<22} fix: {f['fix']}")


def status(v: dict) -> None:
    s, it = v["store"], v["items"]
    click.echo(click.style(f"{s['name']}", bold=True) + f"  {s['scope']} store, access {s['access']}, id {s['id']}")
    click.echo(f"  at {s['root']}, as {s['user']} on {s['host']}")
    if v.get("context"):
        x = v["context"]
        click.echo(f"context   {x['name']} (named by {x['named_by']}; store: {x['located_by']})")
    click.echo("config    " + (", ".join(v.get("config_files") or []) or "no config files"))
    kinds = ", ".join(f"{n} {k}" for k, n in it["by_kind"].items()) or "none yet"
    click.echo(f"items     {it['current']} current ({kinds})" + (f"; {it['replaced']} superseded or retracted"
                                                                  if it["replaced"] else ""))
    if v["last_change"]:
        c = v["last_change"]
        click.echo(f"changed   {c['at'][:16].replace('T', ' ')} {c['action']} {c['item'] or ''} by {c['actor']}")
    pend = v["inbox"]["pending"]
    click.echo(f"inbox     {pend} pending" + (" (kb inbox list)" if pend else ""))
    for e in v["edges"]:
        state = "writable" if e["writable"] else ("readable" if e["available"] else "not available here")
        click.echo(f"edge      {e['name']} ({e['relation']}, pushes land by {e['land']}): {state}")
    if not v["edges"]:
        click.echo("edges     none (kb edge add NAME --relation up --path DIR)")
    for name, ok in v["content_stores"].items():
        click.echo(f"cas       {name}: {'mounted' if ok else 'not available here'}")
    cd = v.get("content_dataset")
    if cd:
        click.echo(f"content   {cd['path'] or 'not on this machine'} ({cd['id']})")
    for src in v.get("sources", []):
        click.echo(f"source    {src['id']} {src['type']} {src['title']}: "
                   + ("on this machine" if src["here"] else "not on this machine"))
    if v["attention"]:
        click.echo(click.style(f"\nNeeds attention ({len(v['attention'])}):", bold=True))
        findings(v["attention"], "  ")
        click.echo("\nkb doctor --fix applies the 'auto' fixes and asks about the others; kb doctor runs a full diagnosis.")
    else:
        click.echo("\nNothing needs attention (kb doctor runs a full diagnosis).")


def browser_status(v: dict) -> None:
    """kb browser status: the add-on, the native host, the route, the profiles, the test."""
    def yes(ok):
        return "ok" if ok else "MISSING" if ok is None else "WRONG"
    a = v["addon"]
    click.echo(f"add-on      wckb-connector {a['version']} ({a['id']}), files in {a['files']}")
    h = v["host"]
    click.echo(f"host        {h['script']}: " + (("python " + h["python"] + ("" if h["python_exists"] else " (GONE)"))
                                                  if h["exists"] else "not written (kb browser install)"))
    for m in v["manifests"]:
        click.echo(f"manifest    {m['path']}: {yes(m['ok']) if m['exists'] else 'missing (kb browser install)'}")
    click.echo(f"route       {v['route']} (from {v['settings']})")
    for p in v["profiles"]:
        what = (f"add-on {p.get('addon_version')}" + ("" if p.get("addon_signed") else ", unsigned")
                if p["addon"] else "no add-on put here by kb")
        click.echo(f"profile     {p['name']}{' (default)' if p['default'] else ''}: {what}")
    t = v.get("test")
    if t is None:
        return
    if t.get("hello"):
        hh = t["hello"]
        click.echo(f"test        kb {hh['kb']} answers on {hh['host']}" + (f" (by {hh['via']})" if hh.get("via") else ""))
    if t.get("info"):
        i = t["info"]
        click.echo(f"context     {i['context']}: store {i['store']} at {i['location']} ({i['located_by']}); "
                   f"{len(i['sources'])} source(s)")
    if t.get("lookup"):
        x = t["lookup"]
        ids = ", ".join(i["id"] for i in x.get("items", []) + x.get("within", []))
        click.echo(f"url         {x['state']}" + (f": {ids}" if ids else ""))
    if t.get("error"):
        click.echo(f"test        FAILED: {t['error']}")
