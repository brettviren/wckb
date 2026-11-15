"""The graph of items: derivation (dependencies, staleness, stamping) and links.

Edges run from a derived item to its inputs (``derived_from``).  A topic or
view pins each input by digest once stamped or built; when an input's digest
changes or it stops being current, the derived item is stale.

Items also link to each other: by correction (``supersedes``, ``retracts``),
evidence, derivation, untyped ``related`` and typed ``links`` (the
knowledge graph: ``RELATIONS``).  Every reference is kept in the ``refs``
query table, so links *to* an item (back links) are found as easily as its
own; :func:`neighbours` gives both, each named from that item's side.
"""

import json
from dataclasses import dataclass, field

from .errors import KBError
from .ids import parse_ref
from .items import Store, Item


#: Typed link relations: what an item is to the one it links to, and the name of the link seen from the
#: other end.  Kept in step with the enum of ``links[].rel`` in schemas/v1/item.json.
RELATIONS = {
    "supports": ("supported by", "gives evidence or an argument for it"),
    "contradicts": ("contradicted by", "disagrees with it"),
    "refines": ("refined by", "adds detail to it, or narrows it"),
    "alternative-to": ("alternative to", "can be used instead of it"),
    "compares-with": ("compared with", "is compared with it (the same benchmark, the same question)"),
    "uses": ("used by", "relies on it, or is built with it"),
    "part-of": ("has part", "is a part of it"),
    "cites": ("cited by", "refers to it"),
    "same-as": ("same as", "is the same thing, described twice"),
}

#: How the other kinds of reference read, from the item that has them and from the item they point to.
REF_LABELS = {
    "supersedes": ("corrects", "corrected by"), "retracts": ("withdraws", "withdrawn by"),
    "evidence": ("evidence", "evidence for"), "derived_from": ("built from", "used to build"),
    "related": ("related", "related"), "members": ("has member", "member of"), "source": ("source", "source of"),
}


#: Doctypes of documents made here to present knowledge (decisions/0004).
ARTIFACT_DOCTYPES = ("technote", "demo", "notebook")


def is_artifact(data: dict) -> bool:
    return data.get("kind") == "document" and (data.get("doctype") in ARTIFACT_DOCTYPES or "provenance" in data)


def pin(kb: Store, inputs: list) -> list:
    """Inputs pinned by the digest they have now (those not in this store stay as they are)."""
    out = []
    for x in inputs:
        ref = x["ref"] if isinstance(x, dict) else x
        out.append({"ref": ref, "digest": kb.ref_digest(ref)} if kb.exists(ref) else x)
    return out


def label(rel: str, outgoing: bool) -> str:
    if rel in RELATIONS:
        return rel if outgoing else RELATIONS[rel][0]
    pair = REF_LABELS.get(rel, (rel, f"{rel} of"))
    return pair[0] if outgoing else pair[1]


def neighbours(kb: Store, ident: str, depth: int = 1) -> list[dict]:
    """The items linked to IDENT, in both directions, up to DEPTH steps: dicts with from, to, rel, label
    (as seen from ``from``'s side when ``direction`` is out), depth."""
    out, seen, frontier = [], {ident}, [ident]
    for d in range(1, depth + 1):
        nxt = []
        for node in frontier:
            for src, dst, rel in kb.conn.execute("SELECT src, dst, rel FROM refs WHERE src = ? OR dst = ?",
                                                 (node, node)):
                other = dst if src == node else src
                out.append({"from": src, "to": dst, "rel": rel, "depth": d,
                            "direction": "out" if src == node else "in", "item": node, "other": other,
                            "label": label(rel, src == node)})
                if other not in seen:
                    seen.add(other)
                    nxt.append(other)
        frontier = nxt
    unique, keys = [], set()
    for e in out:
        k = (e["from"], e["to"], e["rel"])
        if k not in keys:
            keys.add(k)
            unique.append(e)
    return unique


def link(kb: Store, ident: str, rel: str, other: str, note: str | None = None, remove: bool = False) -> Item:
    """Add (or REMOVE) the typed link IDENT --rel--> OTHER."""
    import copy
    from .authoring import _known
    if rel not in RELATIONS:
        raise KBError(f"no relation {rel!r}; relations: {', '.join(RELATIONS)}")
    rec = kb.get(ident)
    other = parse_ref(other)[0]
    if not remove and not _known(kb, other):
        raise KBError(f"no item {other} here or in any reachable store")
    data = copy.deepcopy(rec.data)
    links = [x for x in data.get("links", []) if not (x["rel"] == rel and x["ref"] == other)]
    if not remove:
        links.append({"rel": rel, "ref": other, **({"note": note} if note else {})})
    if links:
        data["links"] = links
    else:
        data.pop("links", None)
    if data == rec.data:
        return rec
    return kb.save(Item(data, kb), "set", {"fields": ["links"], "link": rel, "ref": other, "removed": remove})


@dataclass
class Stale:
    id: str
    kind: str
    what: str                     # "rendition", "topic", "view", "item"
    reasons: list[str] = field(default_factory=list)
    rendition: str | None = None

    def as_dict(self):
        return {"id": self.id, "kind": self.kind, "what": self.what,
                "rendition": self.rendition, "reasons": self.reasons}


def deps(kb: Store, ident: str, transitive: bool = False) -> list[str]:
    seen: list[str] = []
    todo = [ident]
    while todo:
        rec = kb.get(todo.pop(0))
        for ref in rec.inputs():
            dep = parse_ref(ref)[0]
            if dep not in seen and dep != ident:
                seen.append(dep)
                if transitive and dep in kb.items:
                    todo.append(dep)
    return seen


def reverse_edges(kb: Store) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for rec in kb.items.values():
        for ref in rec.inputs():
            out.setdefault(parse_ref(ref)[0], []).append(rec.id)
        for ref in rec.data.get("evidence", []):
            if "://" not in ref:
                out.setdefault(parse_ref(ref)[0], []).append(rec.id)
    return out


def rdeps(kb: Store, ident: str, transitive: bool = False) -> list[str]:
    kb.get(ident)
    edges = reverse_edges(kb)
    seen: list[str] = []
    todo = [ident]
    while todo:
        for user in edges.get(todo.pop(0), []):
            if user not in seen and user != ident:
                seen.append(user)
                if transitive:
                    todo.append(user)
    return seen


def topo_order(kb: Store, ids) -> list[str]:
    """*ids* ordered so every item comes after those of its inputs also in *ids*."""
    wanted = set(ids)
    out: list[str] = []
    state: dict[str, int] = {}

    def visit(i, path):
        if state.get(i) == 2:
            return
        if state.get(i) == 1:
            raise KBError("derivation cycle: " + " -> ".join(path + [i]))
        state[i] = 1
        if i in kb.items:
            for ref in kb.items[i].inputs():
                d = parse_ref(ref)[0]
                if d in wanted:
                    visit(d, path + [i])
        state[i] = 2
        out.append(i)

    for i in sorted(wanted):
        visit(i, [])
    return out


def _input_problems(kb: Store, rec: Item, pinned: dict[str, str]) -> list[str]:
    reasons = []
    for ref in rec.inputs():
        ident = parse_ref(ref)[0]
        if not kb.exists(ref):
            reasons.append(f"input {ref} does not exist")
            continue
        if not kb.is_current(ident):
            reasons.append(f"input {ident} is superseded/retracted by {', '.join(kb.superseded_by[ident])}")
        if ref not in pinned:
            reasons.append(f"input {ref} not stamped")
        elif pinned[ref] != kb.ref_digest(ref):
            reasons.append(f"input {ref} changed since stamped")
    return reasons


def stale_renditions(kb: Store) -> list[Stale]:
    out = []
    for rec in kb.items.values():
        for r in rec.renditions:
            if r["role"] != "derived":
                continue
            try:
                src = rec.rendition(r["derived_from"])
            except KBError:
                out.append(Stale(rec.id, rec.kind, "rendition", [f"source rendition {r['derived_from']} is gone"], r["name"]))
                continue
            if r.get("source_sha256") != src.get("sha256"):
                out.append(Stale(rec.id, rec.kind, "rendition", [f"{r['derived_from']} changed"], r["name"]))
    return out


def topic_staleness(kb: Store, rec: Item) -> list[str]:
    pinned = {d["ref"]: d["digest"] for d in rec.data.get("derived_from", [])
              if isinstance(d, dict) and "digest" in d}
    return _input_problems(kb, rec, pinned)


def stale(kb: Store) -> list[Stale]:
    from .build import view_staleness
    out = stale_renditions(kb)
    for rec in kb.items.values():
        if rec.kind == "view":
            reasons = view_staleness(kb, rec)
            if reasons:
                out.append(Stale(rec.id, rec.kind, "view", reasons))
        elif rec.data.get("derived_from"):
            reasons = topic_staleness(kb, rec)
            if reasons:
                what = "topic" if rec.kind == "topic" else "artifact" if is_artifact(rec.data) else "item"
                out.append(Stale(rec.id, rec.kind, what, reasons))
    return out


def stamp(kb: Store, ident: str) -> Item:
    """Pin a derived item's inputs by digest (after revising it)."""
    import copy
    rec = kb.get(ident)
    if rec.frozen and rec.kind != "document":
        raise KBError(f"{rec.id} is frozen; frozen items are not stamped")
    # a document (an artifact) is frozen in what it says, not in which versions of its inputs it presents
    if rec.kind == "view":
        raise KBError("views are pinned by kb view build, which records a manifest")
    missing = [ref for ref in rec.inputs() if not kb.exists(ref)]
    if missing:
        raise KBError(f"cannot stamp {rec.id}: inputs not in this store: {', '.join(missing)} (kb pull fetches them)")
    data = copy.deepcopy(rec.data)
    data["derived_from"] = [{"ref": ref, "digest": kb.ref_digest(ref)} for ref in rec.inputs()]
    return kb.save(Item(data, kb), "stamp")


def dag(kb: Store, fmt: str = "json") -> str:
    nodes = {i: {"kind": r.kind, "title": r.data.get("title", ""), "current": kb.is_current(i)}
             for i, r in kb.items.items()}
    edges = [(i, parse_ref(ref)[0]) for i, r in kb.items.items() for ref in r.inputs()]
    edges += [(new, old) for old, news in kb.superseded_by.items() for new in news]
    if fmt == "json":
        return json.dumps({"nodes": nodes, "edges": edges}, indent=2)
    if fmt == "dot":
        lines = ["digraph kb {", "  rankdir=LR;"]
        for i, n in nodes.items():
            style = "" if n["current"] else ", style=dashed"
            label = f"{i}\\n{n['title'][:40]}".replace('"', "'")
            lines.append(f'  "{i}" [label="{label}"{style}];')
        lines += [f'  "{a}" -> "{b}";' for a, b in edges]
        lines.append("}")
        return "\n".join(lines)
    raise KBError("dag format is json or dot")


# -- associations: everything an item is linked to, both ways ---------------------------------------

#: How people are linked to an item: (field, label from the item, label from the person).
PEOPLE_LINKS = (("created.by", "recorded by", "recorded"), ("created.with", "with", "took part in"),
                ("creators", "created by", "creator of"), ("asserted_by", "asserted by", "asserted"))


def _people(kb: Store) -> dict[str, str]:
    """Person items by their ID, and by their name and handles (lower case)."""
    import json as _json
    out = {}
    for ident, name, title, handles in kb.conn.execute(
            "SELECT id, json_extract(json, '$.name'), json_extract(json, '$.title'), json_extract(json, '$.handles') "
            "FROM items WHERE kind = 'person'"):
        out[ident] = ident
        for n in (name, title, *(_json.loads(handles).values() if handles else ())):
            if n:
                out.setdefault(str(n).lower(), ident)
    return out


def _brief(kb: Store, ident: str) -> dict:
    r = kb.conn.execute("SELECT kind, json_extract(json, '$.title'), json_extract(json, '$.status') FROM items "
                        "WHERE id = ?", (ident,)).fetchone()
    if r is None:
        return {"id": ident, "here": False}
    return {"id": ident, "kind": r[0], "title": r[1], "status": r[2], "here": True,
            "current": kb.is_current(ident)}


def _group(pairs: list[tuple[str, dict]], limit: int) -> list[dict]:
    groups: dict[str, list] = {}
    for lab, it in pairs:
        if all(x.get("id") != it.get("id") or x.get("name") != it.get("name") for x in groups.get(lab, [])):
            groups.setdefault(lab, []).append(it)
    return [{"label": lab, "items": items[:limit], "total": len(items)} for lab, items in sorted(groups.items())]


def associations(kb: Store, ident: str, limit: int = 40) -> dict:
    """The item's links to others (out) and others' to it (in), grouped by how they read from its side:
    references and typed links (the refs table), and people (who recorded it, created it, asserted it;
    for a person, what they did).  A group lists at most LIMIT items, with its total."""
    rec = kb.get(ident)
    out = [(label(rel, True), _brief(kb, dst))
           for dst, rel in kb.conn.execute("SELECT dst, rel FROM refs WHERE src = ? AND dst != ?", (ident, ident))]
    inn = [(label(rel, False), _brief(kb, src))
           for src, rel in kb.conn.execute("SELECT src, rel FROM refs WHERE dst = ? AND src != ?", (ident, ident))]
    people = _people(kb)
    d = rec.data
    agents = {"created.by": [(d.get("created") or {}).get("by")], "created.with": (d.get("created") or {}).get("with", []),
              "creators": d.get("creators", []), "asserted_by": [a.get("who") for a in d.get("asserted_by", [])]}
    for field, lab, _ in PEOPLE_LINKS:
        for who in agents[field]:
            if not who:
                continue
            pid = people.get(who) or people.get(str(who).lower())
            out.append((lab, _brief(kb, pid) if pid else {"name": who, "here": False}))
    if rec.kind == "person":
        names = [ident] + [n for n in (d.get("name"), d.get("title")) if n]
        marks = ",".join("?" * len(names))
        for field, _, lab in PEOPLE_LINKS:
            if field == "created.by":
                q = f"SELECT id FROM items WHERE json_extract(json, '$.created.by') IN ({marks})"
            elif field == "created.with":
                q = f"SELECT i.id FROM items i, json_each(i.json, '$.created.with') w WHERE w.value IN ({marks})"
            elif field == "creators":
                q = f"SELECT i.id FROM items i, json_each(i.json, '$.creators') w WHERE w.value IN ({marks})"
            else:
                q = (f"SELECT i.id FROM items i, json_each(i.json, '$.asserted_by') w "
                     f"WHERE json_extract(w.value, '$.who') IN ({marks})")
            inn += [(lab, _brief(kb, r[0])) for r in kb.conn.execute(q, names) if r[0] != ident]
    return {"out": _group(out, limit), "in": _group(inn, limit)}


def related_all(kb: Store, ident: str, direction: str, lab: str) -> list[dict]:
    """Every item in one group of associations() (no limit)."""
    got = associations(kb, ident, limit=10**9)
    return next((g["items"] for g in got[direction] if g["label"] == lab), [])
