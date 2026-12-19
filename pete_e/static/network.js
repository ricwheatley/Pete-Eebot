(() => {
  const {labels, pages, phases, read, save, clear} = networkTimings;
  const byId = id => document.getElementById("net-" + id);
  const state = read();
  const status = byId("state");
  const stop = byId("stop");
  const note = byId("note");
  const size = 256 * 1024;
  const controls = document.querySelectorAll("[data-test], [data-time], #net-clear");
  let active = null;
  let expiry;
  let recordingTimer;

  function persist() {
    const stored = save(state);
    window.clearTimeout(expiry);
    expiry = window.setTimeout(reset, 1800000);
    return stored;
  }

  function median(numbers) {
    const values = numbers.filter(Number.isFinite).sort((a, b) => a - b);
    if (!values.length) return null;
    const middle = Math.floor(values.length / 2);
    return (values[middle] + values[Math.floor((values.length - 1) / 2)]) / 2;
  }

  const ms = value => Number.isFinite(value) ? Math.round(value) + " ms" : "—";
  function breakdown(item) {
    return "First byte " + ms(item.first) + " · Pete " + ms(item.app) +
      "\nDNS " + ms(item.dns) + " · TCP " + ms(item.tcp) + " · TLS " + ms(item.tls);
  }

  function summary(run) {
    if (!Array.isArray(run?.samples)) return [];
    const samples = run.samples.filter(item => Number.isFinite(item?.total));
    const times = samples.map(item => item.total);
    return [
      ms(median(times)), ms(run.samples[0]?.total), ms(Math.min(...times)), ms(Math.max(...times)),
      ms(median(samples.map(item => item.first))), ms(median(samples.map(item => item.app))),
      samples.length + "/" + run.samples.length,
      run.download?.total > 0 ? (size * 8 / run.download.total / 1000).toFixed(2) + " Mbps" :
        run.download ? "Failed" : "Skipped",
    ];
  }

  function line(parent, tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
  }

  function detail(parent, name, item) {
    line(parent, "h3", name);
    line(parent, "p", breakdown(item));
  }

  function chartDetail(parent, trend) {
    const {stages, reads, caches} = networkTimings;
    if (!Object.hasOwn(caches, trend?.cache)) return;
    const age = ["hit", "recent"].includes(trend.cache) && Number.isInteger(trend.age)
      ? " · Full read " + trend.age + " s ago" : "";
    if (Number.isFinite(trend.ms?.history)) line(parent, "h4", "Chart cache · " + caches[trend.cache] + age);
    const duration = key => ms(trend.ms?.[key]) +
      (Array.isArray(trend.failed) && trend.failed.includes(key) ? " (unavailable)" : "");
    for (const [stage, label] of Object.entries(stages)) {
      if (!Number.isFinite(trend.ms?.[stage])) continue;
      const parts = [];
      for (const [name, title] of Object.entries(reads)) {
        const key = stage + "_" + name;
        if (Number.isFinite(trend.ms[key])) parts.push(title + "\u00a0" + duration(key).replace(" ms", "\u00a0ms"));
      }
      line(parent, "h4", label + " · " + duration(stage));
      if (parts.length) line(parent, "p", parts.join(" · "));
    }
  }

  function visitDetail(parent, visit) {
    const name = labels[visit.label] + " · " + visit.page;
    if (Number.isFinite(visit.abandoned)) {
      line(parent, "h3", name + " · Abandoned after " + ms(visit.abandoned));
    } else {
      detail(parent, name + (visit.parts ? " · Shell " : " · Load ") + ms(visit.load), visit);
      const tap = Number.isFinite(visit.tap) ? "Tap to load " + ms(visit.tap) + " · " : "";
      line(parent, "p", tap + "Document download " + ms(visit.download));
    }
    if (visit.page !== "Trends") return;
    if (visit.trend) chartDetail(parent, visit.trend);
    const outcomes = {ready: "Ready", failed: "Failed", timeout: "Timeout",
      abandoned: "Abandoned", cancelled: "Cancelled"};
    for (const item of visit.parts || []) {
      if (!Object.hasOwn(outcomes, item.state)) continue;
      const title = item.name === "summary" ? "Summary" :
        "Chart" + (Number.isInteger(item.days) ? " · " + item.days + " days" : "");
      line(parent, "h4", title + " · " + outcomes[item.state] + " · " + ms(item.total));
      const parts = [];
      if (!visit.direct && Number.isFinite(item.ready)) parts.push("From tap " + ms(item.ready));
      if (Number.isFinite(item.first)) parts.push("Headers " + ms(item.first));
      if (Number.isFinite(item.app)) parts.push("Pete " + ms(item.app));
      if (Number.isFinite(item.download)) parts.push("Download " + ms(item.download));
      if (Number.isFinite(item.bytes)) parts.push((item.bytes / 1024).toFixed(1) + " KiB");
      if (Number.isFinite(item.draw)) parts.push("Draw " + item.draw.toFixed(1) + " ms");
      if (parts.length) line(parent, "p", parts.join(" · "));
      if (item.trend) chartDetail(parent, item.trend);
    }
  }

  function failure(error) {
    if (Number.isInteger(error)) return "HTTP " + error;
    if (error === "timeout") return "8 s timeout";
    if (error === "invalid") return "Invalid response";
    return "Network error";
  }

  function render() {
    const grid = byId("grid");
    const samples = byId("samples");
    const visits = byId("visits");
    grid.replaceChildren();
    samples.replaceChildren();
    visits.replaceChildren();
    const wifi = summary(state.wifi);
    const mobile = summary(state.mobile);
    byId("results").hidden = !wifi.length && !mobile.length;
    const fields = ["Median", "First try", "Fastest", "Slowest", "First byte¹", "Pete¹", "Passed", "Download"];
    ["Small tests", "Wi-Fi", "5G"].forEach(title => line(grid, "b", title));
    fields.forEach((field, i) => {
      line(grid, "span", field);
      line(grid, "strong", wifi[i] ?? "—");
      line(grid, "strong", mobile[i] ?? "—");
    });
    for (const [key, label] of Object.entries(labels)) {
      const run = state[key];
      if (!Array.isArray(run?.samples)) continue;
      const attempts = run.download ? [...run.samples, run.download] : run.samples;
      attempts.forEach((item, i) => {
        const name = label + " · " + (i === run.samples.length ? "Download" : "Request " + (i + 1));
        if (item?.total != null) detail(samples, name + " · " + ms(item.total), item);
        else line(samples, "h3", name + " · " + failure(item?.error));
      });
    }
    for (const visit of state.visits) {
      if (!Object.values(pages).includes(visit?.page) || !Object.hasOwn(labels, visit.label)) continue;
      visitDetail(visits, visit);
    }
    byId("copy").disabled = !!active || (byId("results").hidden && !visits.childElementCount);
  }

  async function request(kind, run) {
    const url = new URL("/console/maintenance/network/" + kind, location.href);
    const controller = new AbortController();
    run.controller = controller;
    const timer = window.setTimeout(() => controller.abort(), 8000);
    try {
      const start = performance.now();
      const response = await fetch(url, {
        credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
        headers: {"X-CSRF-Token": readCookie("peteeebot_csrf") || ""},
      });
      if (response.status !== 200) return {error: response.status};
      const bytes = await response.arrayBuffer();
      const total = performance.now() - start;
      if (response.headers.get("content-type") !== "application/octet-stream" ||
          (kind === "ping" ? bytes.byteLength !== 4 || new TextDecoder().decode(bytes) !== "pete" :
            bytes.byteLength !== size)) return {error: "invalid"};
      // Resource Timing may arrive just after the response body. Ignore previous requests.
      await new Promise(resolve => window.setTimeout(resolve, 0));
      const entries = performance.getEntriesByName(url.href, "resource");
      const entry = entries[entries.length - 1];
      const timing = phases(entry?.startTime >= start && entry.responseEnd > 0 ? entry : null);
      const duration = response.headers.get("server-timing")?.match(/\bpete;dur=([\d.]+)/);
      if (duration) timing.app = Number(duration[1]);
      return {...timing, total};
    } catch {
      return {error: controller.signal.aborted ? "timeout" : "network"};
    } finally {
      window.clearTimeout(timer);
    }
  }

  function cancel() {
    if (!active) return;
    active.cancelled = true;
    active.controller?.abort();
  }

  async function test(key) {
    if (active) return;
    finish();
    const run = {samples: []};
    active = run;
    controls.forEach(button => { button.disabled = true; });
    byId("copy").disabled = true;
    stop.hidden = false;
    note.textContent = "";
    let failures = 0;
    let message = "";
    try {
      for (let i = 1; i <= 6; i++) {
        status.textContent = labels[key] + (i === 6 ? " · Downloading 256 KiB…" : " · Request " + i + " of 5…");
        const item = await request(i === 6 ? "download" : "ping", run);
        if (run.cancelled) {
          status.textContent = "Cancelled. Previous results kept.";
          return;
        }
        if (i === 6) run.download = item;
        else run.samples.push(item);
        if (!item.error) continue;
        failures++;
        if (item.error === 429) message = "Too many tests. Wait a minute.";
        else if ([401, 403].includes(item.error)) message = "Refresh and check your sign-in.";
        else if (item.error === "invalid") message = "Unexpected response from Pete.";
        else if (failures >= 2) message = "Check your connection and try again.";
        if (message) break;
      }
      state[key] = {samples: run.samples, download: run.download};
      if (!persist()) note.textContent = "Storage unavailable. Keep this page open to compare tests.";
      status.textContent = labels[key] + (failures ? " · " + failures + " failed. " + message : " test complete.");
    } finally {
      active = null;
      stop.hidden = true;
      controls.forEach(button => { button.disabled = false; });
      render();
    }
  }

  function finish() {
    if (state.recording) Object.assign(state, read());
    window.clearTimeout(recordingTimer);
    byId("finish").hidden = true;
    byId("recording").textContent = "";
    if (state.recording) {
      const end = Math.min(Date.now(), state.recording.until);
      for (const visit of state.visits) networkTimings.abandon(visit, end);
      delete state.recording;
      persist();
      render();
    }
  }

  function reset() {
    cancel();
    delete state.recording;
    finish();
    delete state.wifi;
    delete state.mobile;
    state.visits = [];
    clear();
    render();
    status.textContent = "Results cleared.";
    note.textContent = "";
  }

  document.querySelectorAll("[data-test]").forEach(button => {
    button.addEventListener("click", () => test(button.dataset.test));
  });
  document.querySelectorAll("[data-time]").forEach(button => {
    button.addEventListener("click", () => {
      finish();
      if (!performance.getEntriesByType("navigation").length) {
        byId("recording").textContent = "This browser doesn’t expose page timings.";
        return;
      }
      const label = button.dataset.time;
      state.recording = {label, until: Date.now() + 300000};
      if (!persist()) {
        delete state.recording;
        byId("recording").textContent = "Page timing needs tab storage.";
        return;
      }
      byId("recording").textContent = labels[label] + " timing on. Open a page from the menu.";
      byId("finish").hidden = false;
      recordingTimer = window.setTimeout(finish, 300000);
    });
  });
  byId("finish").addEventListener("click", finish);
  stop.addEventListener("click", cancel);
  window.addEventListener("pagehide", cancel);
  document.addEventListener("visibilitychange", () => { if (document.hidden) cancel(); });
  byId("clear").addEventListener("click", reset);
  byId("copy").addEventListener("click", async () => {
    const parts = [];
    if (!byId("results").hidden) {
      const cells = Array.from(byId("grid").children, el => el.textContent);
      while (cells.length) parts.push(cells.splice(0, 3).join(" | "));
    }
    for (const area of ["samples", "visits"]) {
      for (const el of byId(area).children) parts.push(el.textContent);
    }
    try {
      await navigator.clipboard.writeText(parts.join("\n").replaceAll("\u00a0", " "));
      note.textContent = "Timings copied.";
    } catch {
      note.textContent = "Couldn’t copy. Take a screenshot of the results instead.";
    }
  });
  if (state.expires) expiry = window.setTimeout(reset, Math.max(0, state.expires - Date.now()));
  finish();
  render();
})();
