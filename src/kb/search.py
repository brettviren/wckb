"""Search: full text (BM25), semantic (embeddings), or both fused by reciprocal rank (RRF).

Both look at the same rows (kb.query.fts): an item's head and the chunks of its text renditions, so every
hit says which rendition it is in, and, for extracted text, which original that came from."""

import functools

from . import query
from .embed import semantic
from .items import Store

RRF_K = 60


def _row(kb: Store, rid, score, snip="", rendition=None, page=None):
    rec = kb.items.get(rid)
    if rec is None:
        return None
    d = rec.data
    return {"id": rid, "kind": rec.kind, "title": d.get("title"), "summary": d.get("summary"),
            "status": d.get("status"), "current": int(kb.is_current(rid)), "score": score, "snip": snip,
            "page": page, **query._via(kb, rid, rendition or "")}


def search(kb: Store, text: str, mode: str = "text", limit: int = 20, include_old: bool = False,
           embedder=None) -> list[dict]:
    if mode == "text":
        return query.fts(kb, text, limit, include_old)
    row = functools.partial(_row, kb)
    sem = semantic(kb, text, limit * 3, embedder)
    if mode == "semantic":
        rows = [row(rid, s, rendition=rn, page=pg) for rid, s, rn, pg in sem]
    else:
        lex = query.fts(kb, text, limit * 3, include_old=True)
        scores: dict[str, float] = {}
        where = {rid: (rn, pg) for rid, _, rn, pg in sem}
        where.update({r["id"]: (r["rendition"], r["page"]) for r in lex})   # the words' rendition, when they matched
        snips = {r["id"]: r["snip"] for r in lex}
        for rank, r in enumerate(lex):
            scores[r["id"]] = scores.get(r["id"], 0) + 1 / (RRF_K + rank)
        for rank, (rid, *_) in enumerate(sem):
            scores[rid] = scores.get(rid, 0) + 1 / (RRF_K + rank)
        rows = [row(rid, s, snips.get(rid, ""), *where.get(rid, (None, None)))
                for rid, s in sorted(scores.items(), key=lambda kv: -kv[1])]
    rows = [r for r in rows if r and (include_old or r["current"])]
    return rows[:limit]


def similar(kb: Store, ids: list[str], limit: int = 20, include_old: bool = False, embedder=None) -> dict:
    """Items like the items IDS: by meaning (their vectors, kb.embed.similar), else, without embeddings, by
    words (their titles and summaries searched as text).  ``method`` says which, and ``note`` why."""
    from .errors import KBError
    from .embed import similar as by_meaning
    row = functools.partial(_row, kb)
    try:
        got = by_meaning(kb, ids, limit * 3, embedder)
    except KBError as exc:
        words = " ".join(f"{kb.get(i).data.get('title', '')} {kb.get(i).data.get('summary', '')}" for i in ids)
        lex = query.fts(kb, words, limit * 3, include_old=True)
        rows = [row(r["id"], r["score"], r["snip"], r["rendition"], r["page"]) for r in lex if r["id"] not in ids]
        out = {"method": "words", "note": f"by words, not meaning: {exc}"}
    else:
        rows = [row(rid, s, rendition=rn, page=pg) for rid, s, rn, pg in got["results"]]
        out = {"method": "meaning", "model": got["identity"], "embedded": got["embedded"],
               "note": (f"by meaning ({got['identity']})" + (
                   f"; only {got['vectors']} of the store's {got['texts']} texts have vectors: kb store embed"
                   if got["vectors"] < got["texts"] else ""))}
    rows = [r for r in rows if r and (include_old or r["current"])]
    return out | {"rows": rows[:limit]}
