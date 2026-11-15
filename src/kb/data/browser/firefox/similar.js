"use strict";
// What the store holds like the page given (?context=...&url=...), asked of kb through the background page.

const $ = id => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) e.setAttribute(k, v);
  }
  for (const c of children) {
    if (c !== undefined && c !== null && c !== "") e.append(c);
  }
  return e;
}

function meta(item) {
  const parts = [item.doctype || item.kind];
  if (item.date) parts.push(item.date);
  if (item.creators && item.creators.length) parts.push(item.creators.join(", "));
  if (item.status) parts.push(item.status);
  return parts.filter(Boolean).join(" · ");
}

function title(item) {
  const text = item.title || item.id;
  return item.url ? el("a", {class: "title", href: item.url}, text) : el("span", {class: "title"}, text);
}

function entry(item, method) {
  const score = method === "meaning" && typeof item.score === "number"
    ? el("span", {class: "score", title: "cosine similarity"}, item.score.toFixed(2)) : null;
  const where = item.rendition ? ` · closest in #${item.rendition}` + (item.page ? `, page ${item.page}` : "") : "";
  return el("li", {},
    score, title(item),
    el("div", {class: "meta"}, meta(item), " · ", el("code", {}, item.id), where),
    item.summary ? el("p", {class: "summary"}, item.summary) : null,
    item.subject && item.subject.length ? el("div", {}, ...item.subject.map(s => el("span", {class: "chip"}, s))) : null);
}

async function main() {
  const q = new URLSearchParams(location.search);
  const context = q.get("context"), url = q.get("url");
  try {
    const r = await browser.runtime.sendMessage({kb: {op: "similar", args: {context, url, limit: 25}}});
    const of = r.of.map(i => i.title || i.id).join("; ");
    document.title = `Like: ${of}`;
    $("of").replaceChildren(`In ${r.store}, like `, ...r.of.flatMap((i, n) => [n ? ", " : "", title(i), " ", el("code", {}, i.id)]));
    $("note").textContent = r.note;
    if (!r.results.length) {
      $("results").replaceChildren(el("li", {}, "Nothing like it in the store yet."));
      return;
    }
    $("results").replaceChildren(...r.results.map(i => entry(i, r.method)));
  } catch (e) {
    $("of").replaceChildren(el("div", {class: "error"}, `kb: ${e.message}`));
  }
}

main();
