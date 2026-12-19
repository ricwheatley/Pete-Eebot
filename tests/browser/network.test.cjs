// Exercise the shipped timing and sampling code without a real network.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const vm = require("node:vm");

const base = readFileSync("pete_e/static/operator_console.js", "utf8");
const network = readFileSync("pete_e/static/network.js", "utf8");
const diagnostics = "/console/maintenance/network";

function browser({path = diagnostics, storage = new Map(), scope = "owner", responses = [], report} = {}) {
  const events = {};
  const elements = new Map();
  const calls = [];
  const element = () => ({
    children: [], dataset: {},
    append(item) { this.children.push(item); },
    replaceChildren() { this.children = []; },
    get childElementCount() { return this.children.length; },
    addEventListener(type, handler) { this[type] = handler; },
  });
  function get(id) {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  }
  if (report) get("trend-timings").textContent = JSON.stringify(report);
  get("test").dataset.test = "wifi";
  get("time").dataset.time = "mobile";
  let clock = 0;
  const context = vm.createContext({
    document: {
      body: {dataset: {networkScope: scope}}, cookie: "peteeebot_csrf=synthetic",
      createElement: element, getElementById: id => id.startsWith("net-") || id === "trend-timings" && report ? get(id) : null,
      addEventListener(name, handler) { if (name === "click") events.documentClick = handler; },
      querySelector: selector => selector === ".topbar" ? get("bar") : null,
      querySelectorAll: selector => {
        if (selector === "[data-test]") return [get("test")];
        if (selector === "[data-time]") return [get("time")];
        return [];
      },
    },
    location: {pathname: path, href: "https://example.test" + path + "?private=ignore"},
    window: {
      addEventListener(name, handler) { events[name] = handler; },
      setTimeout(handler, ms) { if (!ms) handler(); }, clearTimeout() {},
    },
    sessionStorage: {
      getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value),
      removeItem: key => storage.delete(key),
    },
    performance: {
      now: () => clock,
      getEntriesByType: () => [{startTime: 0, responseStart: 170, responseEnd: 200, loadEventEnd: 270,
        serverTiming: [{name: "pete", duration: 81}]}],
      getEntriesByName: () => [{startTime: 0, responseStart: 15, responseEnd: 18}],
    },
    fetch: async (url, options) => {
      calls.push({url, options});
      const {duration = 1, status = 200, body = "pete"} = responses.shift();
      clock += duration;
      if (status === 0) throw new Error("offline");
      return {
        status, headers: new Headers({"content-type":"application/octet-stream", "server-timing":"pete;dur=7.55"}),
        arrayBuffer: async () => typeof body === "string" ? new TextEncoder().encode(body).buffer : body,
      };
    },
    URL, TextDecoder, Headers, AbortController,
  });
  vm.runInContext(base, context);
  if (path === diagnostics) vm.runInContext(network, context);
  return {get, events, storage, calls, helpers: vm.runInContext("networkTimings", context)};
}

test("separate DNS, TCP and TLS, without reporting unavailable phases as instant", () => {
  const {helpers} = browser();
  const timing = helpers.phases({domainLookupStart: 5, domainLookupEnd: 12,
    connectStart: 12, secureConnectionStart: 24, connectEnd: 52, startTime: 3, responseStart: 77});
  assert.deepEqual([timing.dns, timing.tcp, timing.tls, timing.first], [7, 12, 28, 74]);
  const reused = helpers.phases({connectStart: 12, connectEnd: 12, secureConnectionStart: 0,
    domainLookupStart: 12, domainLookupEnd: 12});
  assert.deepEqual([reused.dns, reused.tcp, reused.tls, reused.app], [null, null, null, null]);
});

test("fixed same-origin requests, median excludes failures, stale resource timings ignored", async () => {
  const {get, calls, helpers} = browser({responses: [
    {duration: 300}, {duration: 10}, {status: 0}, {duration: 20}, {duration: 80},
    {duration: 100, body: new ArrayBuffer(262144)},
  ]});
  assert.equal(calls.length, 0);
  await get("test").click();
  assert.equal(calls.length, 6);
  calls.forEach(({url, options}, i) => {
    assert.equal(url.href, "https://example.test" + diagnostics + (i === 5 ? "/download" : "/ping"));
    assert.equal(options.cache, "no-store");
    assert.equal(options.redirect, "error");
    assert.equal(options.credentials, "same-origin");
    assert.equal(options.headers["X-CSRF-Token"], "synthetic");
  });
  const {samples} = helpers.read().wifi;
  assert.equal(samples[0].first, 15);
  assert.equal(samples[1].first, null);
  assert.equal(samples[1].app, 7.55);
  const cells = get("net-grid").children.map(el => el.textContent);
  assert.equal(cells[4], "50 ms");
  assert.ok(cells.includes("4/5") && cells.includes("20.97 Mbps"));
  get("net-clear").click();
  assert.equal(helpers.read().wifi, undefined);
});

test("stop early on rate limit, lost login, unexpected payload or repeated failure", async () => {
  for (const responses of [[{status: 429}], [{status: 401}], [{body: "html"}], [{status: 0}, {status: 0}]]) {
    const count = responses.length;
    const {get, calls} = browser({responses});
    await get("test").click();
    assert.equal(calls.length, count);
    assert.match(get("net-state").textContent, /failed/);
    assert.ok(get("net-grid").children.some(el => el.textContent === "Skipped"));
  }
});

test("only opted-in primary visits survive return, with expiry and owner session isolation", () => {
  const {storage, get} = browser();
  assert.equal(browser({path: "/console/food", storage}).get("bar").children.length, 0);
  get("time").click();
  assert.equal(browser({path: "/console/logs", storage}).get("bar").children.length, 0);
  const food = browser({path: "/console/food", storage});
  assert.equal(food.get("bar").children[0].href, diagnostics);
  food.events.load();
  const data = browser({storage}).helpers.read();
  assert.equal(data.recording, undefined);
  assert.equal(data.visits.length, 1);
  assert.equal(data.visits[0].page, "Food");
  assert.equal(data.visits[0].label, "mobile");
  assert.equal(data.visits[0].load, 270);
  assert.equal(data.visits[0].app, 81);
  assert.doesNotMatch(JSON.stringify(data), /private|synthetic|console|example/);
  const expired = new Map([["pete.network.v1", JSON.stringify({...data, expires: Date.now() - 1})]]);
  assert.equal(browser({storage: expired}).helpers.read().visits.length, 0);
  assert.equal(browser({storage, scope: "other"}).helpers.read().visits.length, 0);
});

test("Trends visits keep only known timings and show live reads alongside cache state", () => {
  const {storage, get} = browser();
  get("time").click();
  const report = {
    cache: "recent", age_seconds: 152, failed: ["history_strength", "private"],
    ms: {history: 96, history_sql: 70, history_strength: 2, coach: 20,
      daily: 10, daily_health: "private", unexpected: 9999},
    query: "private",
  };
  const trends = browser({path: "/console/trends", storage, report});
  trends.events.load();
  const returned = browser({storage});
  const data = returned.helpers.read();
  assert.doesNotMatch(JSON.stringify(data), /private|unexpected|query/);
  const text = returned.get("net-visits").children.map(el => el.textContent).join("\n");
  assert.match(text, /Chart cache · Last 7 days · Full read 152 s ago/);
  assert.match(text, /Health SQL\s70\sms/);
  assert.match(text, /Strength\s2\sms \(unavailable\)/);
  assert.match(text, /Coach state · 20 ms/);
  assert.match(text, /Daily summary · 10 ms/);
});

test("a second tap preserves the abandoned attempt even if the first document never arrives", () => {
  const session = browser();
  session.get("time").click();
  session.helpers.start("/console/trends");
  session.helpers.start("/console/food");
  const food = browser({path: "/console/food", storage: session.storage});
  food.events.load();
  const results = browser({storage: session.storage});
  const [completed, abandoned] = results.helpers.read().visits;
  assert.equal(completed.page, "Food");
  assert.equal(completed.download, 30);
  assert.equal(completed.load, 270);
  assert.equal(abandoned.page, "Trends");
  assert.ok(Number.isFinite(abandoned.abandoned));
  assert.equal(abandoned.load, undefined);
  assert.match(results.get("net-visits").children.map(el => el.textContent).join("\n"),
    /Trends · Abandoned after/);
});

test("a late chart cancellation keeps the completed summary and excludes untrusted data", () => {
  const {get, storage, helpers} = browser();
  get("time").click();
  helpers.start("/console/trends");
  const visit = browser({path: "/console/trends", storage});
  visit.events.load();
  visit.helpers.part("summary", {state: "ready", total: 111, download: 21, bytes: 2048, payload: "private"});
  visit.helpers.part("chart", {state: "loading", days: 28, first: 70});
  visit.events.documentClick({button: 0, target: {closest: () => ({hasAttribute: () => false})}});
  visit.helpers.part("chart", {state: "failed", total: 120});
  visit.events.pagehide();
  const returned = browser({storage});
  const data = returned.helpers.read();
  assert.doesNotMatch(JSON.stringify(data), /private/);
  const text = returned.get("net-visits").children.map(el => el.textContent).join("\n");
  assert.match(text, /Summary · Ready · 111 ms/);
  assert.match(text, /Download 21 ms · 2.0 KiB/);
  assert.match(text, /Chart · 28 days · Abandoned/);
  assert.match(text, /Headers 70 ms/);
});

test("recording is opt-in and retains real failures, timeouts and drawing times", () => {
  const session = browser();
  session.helpers.start("/console/trends");
  assert.equal(session.storage.size, 0);
  session.get("time").click();
  const visit = browser({path: "/console/trends", storage: session.storage});
  visit.events.load();
  visit.helpers.part("chart", {state: "failed", days: 28, total: 45});
  visit.helpers.part("chart", {state: "timeout", days: 28, total: 15000});
  visit.helpers.part("chart", {state: "ready", days: 28, total: 100, draw: 3.125});
  visit.events.pagehide();
  const returned = browser({storage: session.storage});
  const text = returned.get("net-visits").children.map(el => el.textContent).join("\n");
  assert.match(text, /Failed · 45 ms/);
  assert.match(text, /Timeout · 15000 ms/);
  assert.match(text, /Draw 3.1 ms/);
});
