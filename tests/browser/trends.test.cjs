// Exercise the shipped Trends controller with deterministic, independently delayed fragments.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const vm = require("node:vm");
const script = readFileSync("pete_e/static/trends.js", "utf8");

function page() {
  const calls = [];
  const rendered = [];
  const samples = [];
  const elements = new Map();
  const ctx = new Proxy({}, {get: () => () => {}});
  const get = id => {
    if (!elements.has(id)) elements.set(id, {
      dataset: {}, value: "", hidden: false, selectedOptions: [{text: "Steps"}],
      getContext: () => ctx, querySelector: get,
      replaceChildren(child) { if (id === "trend-summary") rendered.push(child); },
      addEventListener(name, listener) { this[name] = listener; },
      add() {}, setAttribute() {}, removeAttribute() {},
    });
    return elements.get(id);
  };
  get("trends").dataset = {today: "2026-12-19", first: "2025-12-20", scope: "one", live: "yes"};
  get("trend-range").value = "28";
  vm.runInNewContext(script, {
    window: {setTimeout() {}, clearTimeout() {}, addEventListener() {}},
    document: {getElementById: get}, performance, AbortController, TextDecoder,
    getComputedStyle: () => ({getPropertyValue: () => "#111"}), Option: class {},
    networkTimings: {part: (name, sample) => samples.push({name, ...sample})},
    fetch: (url, options) => new Promise((resolve, reject) => calls.push({url, options, resolve, reject})),
    DOMParser: class {
      parseFromString(text) {
        const dataset = JSON.parse(text);
        return {querySelector: () => ({
          dataset,
          querySelector: selector => {
            if (selector === '[role="alert"]') return dataset.alert;
            if (selector === ".trend-grid") return "summary";
            return {textContent: JSON.stringify({
              days: [["2026-12-19", 0]], metrics: [{key: "steps", label: "Steps"}],
            })};
          },
        })};
      }
    },
  });
  const flush = () => new Promise(resolve => setImmediate(resolve));
  async function deliver(index, trendPart, extra = {}) {
    const data = JSON.stringify({trendPart, scope: "one", ...extra});
    calls[index].resolve({ok: true, headers: new Headers({"content-type":"text/html"}),
      arrayBuffer: async () => new TextEncoder().encode(data).buffer});
    await flush();
  }
  function range(value) {
    get("trend-range").value = value;
    get("trend-range").change();
  }
  return {calls, get, samples, rendered, deliver, range, flush};
}

test("28-day chart can draw before summary and stale range replies cannot overwrite it", async () => {
  const {calls, get, rendered, deliver, range, samples} = page();
  assert.deepEqual(calls.map(c => c.url), ["/console/trends?view=summary", "/console/trends?view=chart&days=28"]);
  for (const {options} of calls) {
    assert.equal(options.cache, "no-store");
    assert.equal(options.credentials, "same-origin");
    assert.equal(options.redirect, "error");
  }
  range("7");
  assert.equal(calls.length, 2);
  assert.equal(calls[1].options.signal.aborted, false);
  await deliver(1, "chart");
  assert.equal(get("trend-plot").hidden, false);
  assert.equal(rendered.length, 0);
  assert.ok(samples.some(s => s.name === "chart" && s.draw >= 0 && s.bytes > 0));
  range("7");
  range("28");
  assert.equal(calls.length, 2);
  range("365");
  range("90");
  assert.equal(calls[2].options.signal.aborted, true);
  assert.match(calls[3].url, /days=90$/);
  await deliver(3, "chart");
  await deliver(2, "chart");
  assert.deepEqual(samples.filter(s => s.state === "ready").map(s => s.days), [28, 90]);
  range("custom");
  get("trend-start").value = "2026-08-01";
  get("trend-start").change();
  assert.match(calls[4].url, /days=180$/);
  await deliver(4, "chart");
  range("90");
  assert.equal(calls.length, 5);
  await deliver(0, "summary");
  assert.deepEqual(rendered, ["summary"]);
});

test("summary survives a chart failure and retry only refetches that chart", async () => {
  const {calls, get, rendered, deliver, flush} = page();
  await deliver(0, "summary");
  calls[1].reject(new Error("offline"));
  await flush();
  assert.equal(get("chart-retry").hidden, false);
  get("chart-retry").click();
  assert.equal(calls.length, 3);
  assert.equal(calls[2].url, calls[1].url);
  await deliver(2, "chart");
  assert.equal(get("chart-retry").hidden, true);
  assert.deepEqual(rendered, ["summary"]);
});

test("ignore mismatched sessions and report unavailable data without injecting fragments", async () => {
  const {get, rendered, deliver} = page();
  await deliver(0, "summary", {scope: "other"});
  await deliver(1, "chart", {alert: true});
  assert.equal(rendered.length, 0);
  assert.equal(get("summary-retry").hidden, false);
  assert.equal(get("chart-retry").hidden, false);
  assert.equal(get("trend-plot").hidden, true);
});
