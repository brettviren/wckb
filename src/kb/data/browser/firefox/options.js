"use strict";

const DEFAULTS = {
  profiles: [{name: "default", context: "", source: ""}],
  active: "default",
  click: "plain",
  doctype: "other",
  webDoctype: "manual",
  webUrl: "",
  maxPages: 200,
  lookup: true,
};

const $ = id => document.getElementById(id);

function kb(op, args = {}) {
  return browser.runtime.sendMessage({kb: {op, args}});
}

function say(text, ok) {
  const el = $("status");
  el.textContent = text;
  el.className = ok ? "ok" : "bad";
}

function fill(list, values) {
  const dl = $(list);
  dl.replaceChildren(...values.map(([value, label]) => {
    const o = document.createElement("option");
    o.value = value;
    if (label) o.label = label;
    return o;
  }));
}

async function load() {
  const s = Object.assign({}, DEFAULTS, await browser.storage.local.get(DEFAULTS));
  const p = s.profiles.find(x => x.name === s.active) || s.profiles[0];
  $("context").value = p.context || "";
  $("source").value = p.source || "";
  $("click").value = s.click;
  $("doctype").value = s.doctype;
  $("webDoctype").value = s.webDoctype;
  $("maxPages").value = s.maxPages;
  $("lookup").checked = s.lookup;
  $("webUrl").value = s.webUrl;
  try {
    const r = await kb("contexts");
    fill("contexts", r.contexts.map(c => [c.name, c.location]));
  } catch (e) {
    say(`kb: ${e.message}`, false);
  }
  if (p.context) sources(p.context);
}

async function sources(context) {
  try {
    const r = await kb("info", {context});
    fill("sources", r.sources.map(x => [x.id, `${x.title || ""} ${x.here ? "(" + x.here + ")" : "(not here)"}`]));
  } catch {
    fill("sources", []);
  }
}

async function save() {
  const s = Object.assign({}, DEFAULTS, await browser.storage.local.get(DEFAULTS));
  const profiles = s.profiles.slice();
  const i = Math.max(0, profiles.findIndex(x => x.name === s.active));
  profiles[i] = Object.assign({}, profiles[i] || {name: "default"},
                              {context: $("context").value.trim(), source: $("source").value.trim()});
  await browser.storage.local.set({
    profiles, active: profiles[i].name, click: $("click").value, doctype: $("doctype").value,
    webDoctype: $("webDoctype").value,
    maxPages: Math.max(1, parseInt($("maxPages").value, 10) || 200), lookup: $("lookup").checked,
    webUrl: $("webUrl").value.trim(),
  });
  browser.runtime.sendMessage({refresh: true});
}

async function test() {
  await save();
  const context = $("context").value.trim(), source = $("source").value.trim();
  try {
    const h = await kb("hello");
    let text = `kb ${h.kb} on ${h.host}` + (h.via ? ` (by ${h.via})` : " (here)");
    if (context) {
      const i = await kb("info", {context, source});
      text += `\nstore ${i.store} at ${i.location} (${i.located_by})`;
      if (i.source) text += i.source.error ? `\nsource: ${i.source.error}` : `\nsource at ${i.source.here}`;
      say(text, !(i.source && i.source.error));
    } else {
      say(text + "\nno store context set", false);
    }
  } catch (e) {
    say(`kb: ${e.message}`, false);
  }
}

$("save").addEventListener("click", async () => { await save(); say("Saved.", true); });
$("test").addEventListener("click", test);
$("context").addEventListener("change", () => sources($("context").value.trim()));
load();
