// wckb-connector: add web pages to a kb store, and show whether the page you are on is in it.
//
// The add-on talks to kb through Firefox's native messaging: the native host
// "wckb_connector" (written by `kb browser install`) runs kb here, or relays
// to kb on another computer over SSH.  Every request names the store context
// and the source, so kb keeps no state about them; see kb's connector module.
"use strict";

const HOST = "wckb_connector";

// The settings.  Profiles (a store context and a source, by name) are a list
// so that switching between several can come later; for now the first is used.
const DEFAULTS = {
  profiles: [{name: "default", context: "", source: ""}],
  active: "default",
  click: "plain",          // what clicking the toolbar button does: plain, spider, mirror, spider+mirror
  doctype: "other",        // the document type of a page, unless the page says
  webDoctype: "manual",    // ... and of a web document read page by page (spider, mirror)
  maxPages: 200,           // at most this many pages, when spidering
  lookup: true,            // ask kb about each page visited, to show whether it is in the store
  webUrl: "",              // kb web's address, to open it there; empty: in the add-on, through kb (no port)
};

const MODES = {
  "plain": "add",
  "spider": "add, with the pages it links to (spider)",
  "mirror": "add, with the files it loads (mirror)",
  "spider+mirror": "add, with the pages it links to and the files they load (spider and mirror)",
};

const STATES = {
  none:    {icon: "icons/kb-none.svg",    title: s => `Not in ${s.store || "kb"}: click to ${MODES[s.click]}`},
  added:   {icon: "icons/kb-added.svg",   title: s => `Show similar knowledge\nIn ${s.store || "kb"}: ${names(s.items)}`},
  covered: {icon: "icons/kb-covered.svg", title: s => `Within a web document in ${s.store || "kb"}: ${names(s.within)}; click to ${MODES[s.click]}`},
  adding:  {icon: "icons/kb-busy.svg",    title: s => `Adding to ${s.store || "kb"}…`},
  off:     {icon: "icons/kb-off.svg",     title: s => `kb: ${s.error}`},
  unknown: {icon: "icons/kb-none.svg",    title: s => `Click to ${MODES[s.click]} (to kb)`},
  na:      {icon: "icons/kb-na.svg",      title: () => "kb takes web pages (http, https) only"},
};

function names(items) {
  return (items || []).map(i => i.title ? `${i.id} (${i.title})` : i.id).join(", ");
}

async function settings() {
  return Object.assign({}, DEFAULTS, await browser.storage.local.get(DEFAULTS));
}

function profileOf(s) {
  return s.profiles.find(p => p.name === s.active) || s.profiles[0] || DEFAULTS.profiles[0];
}

// -- the connection to kb ------------------------------------------------------

let port = null;
let nextId = 1;
const pending = new Map();

function explain(message) {
  if (/No such native application|not found|does not exist/i.test(message || ""))
    return "kb's side is not set up here: run kb browser install";
  return message || "the kb connector stopped";
}

function connect() {
  if (port) return port;
  port = browser.runtime.connectNative(HOST);
  port.onMessage.addListener(onMessage);
  port.onDisconnect.addListener(p => {
    const why = explain(p.error && p.error.message);
    port = null;
    for (const {reject} of pending.values()) reject(new Error(why));
    pending.clear();
  });
  return port;
}

function call(op, args = {}, timeout = 30000) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`no answer from kb to ${op}`));
    }, timeout);
    pending.set(id, {
      resolve: r => { clearTimeout(timer); resolve(r); },
      reject: e => { clearTimeout(timer); reject(e); },
    });
    try {
      connect().postMessage(Object.assign({id, op}, args));
    } catch (e) {
      pending.delete(id);
      clearTimeout(timer);
      reject(new Error(explain(e.message)));
    }
  });
}

function onMessage(msg) {
  if (msg.event) return onEvent(msg);
  const p = pending.get(msg.id);
  if (!p) return;
  pending.delete(msg.id);
  if (msg.ok) p.resolve(msg.result);
  else p.reject(new Error(msg.error || "kb failed"));
}

async function onEvent(msg) {
  if (msg.event === "job") await finished(msg.job);
}

// -- the toolbar button ----------------------------------------------------------

function addable(url) {
  return /^https?:\/\//i.test(url || "");
}

async function show(tabId, state, detail = {}) {
  const s = await settings();
  const st = STATES[state] || STATES.unknown;
  const title = st.title(Object.assign({click: s.click}, detail));
  try {
    await browser.action.setIcon({tabId, path: st.icon});
    await browser.action.setTitle({tabId, title: title.slice(0, 500)});
  } catch {
    // the tab is gone
  }
}

async function refresh(tab) {
  if (!tab || tab.id === undefined) return;
  if (!addable(tab.url)) return show(tab.id, "na");
  const s = await settings();
  const p = profileOf(s);
  if (!p.context) return show(tab.id, "off", {error: "no store context: set one in the add-on's options"});
  if (!s.lookup) return show(tab.id, "unknown");
  try {
    const r = await call("lookup", {context: p.context, urls: [tab.url]});
    const x = r.results[tab.url] || {state: "none"};
    await show(tab.id, x.state, Object.assign({store: r.store}, x));
  } catch (e) {
    await show(tab.id, "off", {error: e.message});
  }
}

async function refreshUrl(url) {
  for (const tab of await browser.tabs.query({})) {
    if (tab.url && tab.url.split("#")[0] === url.split("#")[0]) await refresh(tab);
  }
}

browser.tabs.onActivated.addListener(async ({tabId}) => refresh(await browser.tabs.get(tabId)));
browser.tabs.onUpdated.addListener((_tabId, change, tab) => {
  if (change.url || change.status === "complete") refresh(tab);
});

// -- adding --------------------------------------------------------------------------

function notify(title, message) {
  return browser.notifications.create({type: "basic", title, message: message.slice(0, 900)});
}

// What the page says of itself, for a web document's creators.
async function pageMeta(tabId) {
  try {
    const [r] = await browser.scripting.executeScript({
      target: {tabId},
      func: () => {
        const m = n => {
          const e = document.querySelector(`meta[name="${n}"], meta[property="${n}"]`);
          return e && e.content ? e.content.trim() : "";
        };
        return {author: m("author"), site: m("og:site_name") || m("application-name")};
      },
    });
    return (r && r.result) || {};
  } catch {
    return {};
  }
}

async function add(tab, url, mode, fromLink = false) {
  const s = await settings();
  const p = profileOf(s);
  if (!addable(url)) return notify("kb", `Only web pages can be added: ${url}`);
  if (!p.context) {
    await notify("kb: no store context", "Set the store context in the add-on's options.");
    return browser.runtime.openOptionsPage();
  }
  const spider = mode.includes("spider"), mirror = mode.includes("mirror");
  // kb takes the page's own author when it names one; these are the fallbacks
  let creators = [];
  if (!fromLink && tab) {
    const meta = await pageMeta(tab.id);
    creators = [meta.author || meta.site].filter(Boolean);
  }
  try {
    const r = await call("add", {
      context: p.context, source: p.source || "", url, spider, mirror,
      doctype: spider || mirror ? s.webDoctype : s.doctype, creators, max_pages: s.maxPages,
    });
    await remember(r.job.id);
    if (tab && !fromLink) await show(tab.id, "adding");
    await notify("Adding to kb", `${url}\n${MODES[mode]}`);
  } catch (e) {
    await notify("kb: not added", e.message);
    if (tab && !fromLink) await refresh(tab);
  }
}

async function finished(job) {
  await forget(job.id);
  if (job.state === "done")
    await notify("Added to kb", `${job.item || ""} ${job.title || ""}\n${job.url}`.trim());
  else
    await notify("kb: adding failed", `${job.url}\n${job.error || ""}`);
  await refreshUrl(job.url);
}

browser.action.onClicked.addListener(async tab => {
  const s = await settings();
  const p = profileOf(s);
  if (p.context && addable(tab.url)) {
    try {
      const r = await call("lookup", {context: p.context, urls: [tab.url]});
      const x = r.results[tab.url] || {};
      if (x.state === "added") return showSimilar(tab, tab.url);
      if (x.state === "adding") return notify("kb", `Still adding ${tab.url}`);
    } catch (e) {
      return notify("kb: not reachable", e.message);
    }
  }
  return add(tab, tab.url, s.click);
});

// -- jobs: adds take a while, and this page may be stopped meanwhile --------------------------

async function running() {
  return (await browser.storage.local.get({jobs: []})).jobs;
}

async function remember(id) {
  const jobs = await running();
  if (!jobs.includes(id)) jobs.push(id);
  await browser.storage.local.set({jobs});
  browser.alarms.create("kb-jobs", {periodInMinutes: 1});
}

async function forget(id) {
  const jobs = (await running()).filter(j => j !== id);
  await browser.storage.local.set({jobs});
  if (!jobs.length) browser.alarms.clear("kb-jobs");
}

browser.alarms.onAlarm.addListener(async alarm => {
  if (alarm.name !== "kb-jobs") return;
  const ids = await running();
  if (!ids.length) return browser.alarms.clear("kb-jobs");
  try {
    const r = await call("jobs", {ids});
    const known = new Set(r.jobs.map(j => j.id));
    for (const job of r.jobs) if (job.state !== "running") await finished(job);
    for (const id of ids) if (!known.has(id)) await forget(id);
  } catch {
    // kb is not reachable now; try again at the next alarm
  }
});

// -- the context menu -------------------------------------------------------------------------

// -- similar knowledge: a page of the store's items like this one ------------------------------

// kb web's page at PATH: at its address, if one is set, else in the add-on's viewer (web.html), which asks
// kb for it through the native host: no port, nothing but the add-on can reach it.
async function openWeb(tab, path) {
  const s = await settings();
  const url = s.webUrl ? s.webUrl.replace(/\/+$/, "") + path : browser.runtime.getURL("web.html") + "#" + path;
  return browser.tabs.create({url, index: tab ? tab.index + 1 : undefined});
}

function showSimilar(tab, url) {
  return openWeb(tab, "/similar?" + new URLSearchParams({url}));
}

function menus() {
  browser.menus.removeAll();
  for (const [mode, what] of Object.entries(MODES)) {
    browser.menus.create({id: `page:${mode}`, contexts: ["page", "action"],
                          title: `This page: ${what}`});
  }
  for (const [mode, what] of Object.entries(MODES)) {
    browser.menus.create({id: `link:${mode}`, contexts: ["link"], title: `The linked page: ${what}`});
  }
  browser.menus.create({id: "similar", contexts: ["page", "action"], title: "Show similar knowledge"});
  browser.menus.create({id: "open", contexts: ["action"], title: "Open kb"});
  browser.menus.create({id: "options", contexts: ["action"], title: "kb settings…"});
}

browser.menus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === "options") return browser.runtime.openOptionsPage();
  if (info.menuItemId === "open") return openWeb(tab, "/");
  if (info.menuItemId === "similar") return showSimilar(tab, info.pageUrl || (tab && tab.url));
  const [where, mode] = String(info.menuItemId).split(":");
  if (where === "link") return add(tab, info.linkUrl, mode, true);
  return add(tab, info.pageUrl || (tab && tab.url), mode);
});

browser.runtime.onInstalled.addListener(menus);
browser.runtime.onStartup.addListener(menus);

// -- the options page asks kb through here ------------------------------------------------

browser.runtime.onMessage.addListener(msg => {
  if (msg && msg.kb) return call(msg.kb.op, msg.kb.args || {}, msg.kb.op === "web" ? 180000 : 30000);
  if (msg && msg.refresh) {
    return browser.tabs.query({active: true}).then(tabs => Promise.all(tabs.map(refresh)));
  }
  return undefined;
});
