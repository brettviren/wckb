"use strict";
// kb web, with no port: its pages come from kb through the native host (op "web"), and this page shows
// them.  The address after # is kb web's (web.html#/item/doc-...); links and forms are followed here.
// A kb web page (it says so: <meta name="kb-web">) is shown as this page; a file is shown in a frame: a web
// page sandboxed, with no scripts, a PDF or an image as it is.

const DEFAULTS = {profiles: [{name: "default", context: "", source: ""}], active: "default"};
let context = "";
let styled = false;
let refresh = null;
let shownBlob = null;

// kb web's cookies (the colour theme), kept here: the native host keeps nothing between requests.
let jar = {};

async function ask(args) {
  const cookie = Object.entries(jar).map(([k, v]) => `${k}=${v}`).join("; ");
  const r = await browser.runtime.sendMessage({kb: {op: "web", args: Object.assign({context, cookie}, args)}});
  const set = r && r.headers && r.headers["Set-Cookie"];
  if (set) {
    const [pair] = set.split(";");
    const at = pair.indexOf("=");
    if (at > 0) {
      jar[pair.slice(0, at).trim()] = pair.slice(at + 1).trim();
      browser.storage.local.set({webCookies: jar});
    }
  }
  return r;
}

function bytes(b64) {
  const s = atob(b64 || "");
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

// The whole body of a reply, asking for the rest when it came in parts.
async function whole(path, first) {
  const parts = [bytes(first.body)];
  let r = first, offset = parts[0].length;
  while (r.more && parts[parts.length - 1].length) {
    r = await ask({path, offset});
    parts.push(bytes(r.body));
    offset += parts[parts.length - 1].length;
  }
  return parts;
}

function typeOf(r) {
  return ((r.headers && r.headers["Content-Type"]) || "application/octet-stream").split(";")[0].trim();
}

// A Location kb web gave, as a path of its own (or null: elsewhere on the web).
function inside(loc) {
  if (loc.startsWith("/")) return loc;
  const m = /^https?:\/\/localhost(?::\d+)?(\/.*)$/.exec(loc);
  return m ? m[1] : null;
}

function go(path) {
  if (location.hash === "#" + path) show(path);
  else location.hash = "#" + path;
}

function fail(message) {
  const p = document.createElement("p");
  p.className = "kb-error";
  p.textContent = `kb: ${message}`;
  document.body.replaceChildren(p);
}

async function show(path, method = "GET", form = null) {
  clearTimeout(refresh);
  if (shownBlob) { URL.revokeObjectURL(shownBlob); shownBlob = null; }
  let r;
  try {
    r = await ask({path, method, form});
    for (let n = 0; n < 5 && r.status >= 300 && r.status < 400 && r.headers.Location; n++) {
      const next = inside(r.headers.Location);
      if (next === null) {                       // content kept only on the web: read it there
        await browser.tabs.create({url: r.headers.Location});
        return history.back();
      }
      path = next;
      history.replaceState(null, "", "#" + path);
      r = await ask({path});
    }
  } catch (e) {
    return fail(e.message);
  }
  const type = typeOf(r);
  if (type === "text/html") {
    const text = await new Blob(await whole(path, r)).text();
    const doc = new DOMParser().parseFromString(text, "text/html");
    if (doc.querySelector('meta[name="kb-web"]')) return page(doc);
    return file(path, r, type, text);
  }
  return file(path, r, type);
}

async function page(doc) {
  if (!styled) {
    const css = await ask({path: "/static/kb.css"});
    const style = document.createElement("style");
    style.textContent = new TextDecoder().decode(bytes(css.body));
    document.head.append(style);
    styled = true;
  }
  document.title = doc.title;
  const theme = doc.documentElement.getAttribute("data-theme");
  if (theme) document.documentElement.setAttribute("data-theme", theme);
  document.body.replaceChildren(...Array.from(doc.body.childNodes, n => document.adoptNode(n)));
  window.scrollTo(0, 0);
  const meta = doc.querySelector('meta[http-equiv="refresh"]');
  if (meta) refresh = setTimeout(() => show(location.hash.slice(1) || "/"), 1000 * (parseInt(meta.content, 10) || 5));
  for (const img of document.querySelectorAll('img[src^="/"]')) {
    const p = img.getAttribute("src");
    ask({path: p}).then(async r => {
      img.src = URL.createObjectURL(new Blob(await whole(p, r), {type: typeOf(r)}));
    }).catch(() => {});
  }
}

async function file(path, r, type, html = null) {
  const name = decodeURIComponent(path.split("?")[0].split("/").pop() || "file");
  const disposition = (r.headers && r.headers["Content-Disposition"]) || "";
  const blob = new Blob(html === null ? await whole(path, r) : [html], {type});
  const url = shownBlob = URL.createObjectURL(blob);
  if (disposition.startsWith("attachment")) {
    const a = Object.assign(document.createElement("a"), {href: url, download: name});
    document.body.append(a);
    a.click();
    a.remove();
    return history.back();
  }
  const bar = document.createElement("div");
  bar.id = "kb-bar";
  const back = Object.assign(document.createElement("a"), {href: "#", textContent: "← back"});
  back.addEventListener("click", e => { e.preventDefault(); history.back(); });
  const save = Object.assign(document.createElement("a"), {href: url, download: name, textContent: `save ${name}`});
  bar.append(back, save, Object.assign(document.createElement("span"), {textContent: type}));
  const frame = document.createElement("iframe");
  frame.id = "kb-frame";
  if (html !== null) {                            // a web page: shown, never run (no scripts, its own origin)
    frame.setAttribute("sandbox", "");
    frame.srcdoc = html;
  } else {
    frame.src = url;
  }
  document.title = name;
  document.body.replaceChildren(bar, frame);
}

document.addEventListener("click", e => {
  const a = e.target.closest && e.target.closest("a[href]");
  if (!a || a.hasAttribute("download")) return;
  const href = a.getAttribute("href");
  if (href.startsWith("/")) {
    e.preventDefault();
    go(href);
  } else if (/^https?:/i.test(href)) {
    e.preventDefault();
    browser.tabs.create({url: href});
  }
});

document.addEventListener("submit", e => {
  const f = e.target;
  e.preventDefault();
  const action = f.getAttribute("action") || location.hash.slice(1) || "/";
  const data = new FormData(f);
  if ((f.getAttribute("method") || "get").toLowerCase() === "post") {
    show(action, "POST", Array.from(data.entries()).filter(([, v]) => typeof v === "string"));
  } else {
    go(action.split("?")[0] + "?" + new URLSearchParams(Array.from(data.entries())));
  }
});

window.addEventListener("hashchange", () => show(location.hash.slice(1) || "/"));

(async () => {
  const s = Object.assign({}, DEFAULTS, await browser.storage.local.get(Object.assign({webCookies: {}}, DEFAULTS)));
  jar = s.webCookies || {};
  const p = s.profiles.find(x => x.name === s.active) || s.profiles[0] || {};
  context = p.context || "";
  if (!context) return fail("no store context: set one in the add-on's settings");
  show(location.hash.slice(1) || "/");
})();
