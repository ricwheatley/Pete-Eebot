// Independent, read-only sections. A slow request must never block navigation.
(() => {
  const root = document.getElementById("trends");
  const byId = id => document.getElementById(id);
  const plot = byId("trend-plot");
  const canvas = byId("trend-canvas");
  const ctx = canvas.getContext("2d");
  const metricA = byId("metric-a");
  const metricB = byId("metric-b");
  const range = byId("trend-range");
  const startInput = byId("trend-start");
  const endInput = byId("trend-end");
  const today = root.dataset.today;
  const active = new Map();
  let series = [];
  let loaded = 0;

  function installChart(part, days) {
    const chart = JSON.parse(part.querySelector("#trend-data").textContent);
    const metrics = chart.metrics;
    series = chart.series ?? chart.days.map(([date, ...values]) => {
      const row = Object.create(null);
      row.date = date;
      values.forEach((value, index) => {
        if (Number.isFinite(value)) row[metrics[index].key] = value;
      });
      return row;
    });
    const a = metricA.value;
    const b = metricB.value;
    populateMetricSelect(metricA, metrics, "Metric A");
    populateMetricSelect(metricB, metrics, "Metric B");
    metricA.value = defaultMetricKey(metrics, [a, "weight_kg", "hr_resting", "steps"]);
    metricB.value = defaultMetricKey(metrics.filter(m => m.key !== metricA.value),
      [b, "sleep_asleep_minutes", "sleep_total_minutes", "hrv_sdnn_ms"]);
    loaded = days;
  }

  function draw() {
    const rows = series.filter(row => row.date >= startInput.value && row.date <= endInput.value);
    plot.hidden = !rows.length;
    byId("chart-status").textContent = rows.length ? "" : "No readings in this range. Try a longer range.";
    if (!rows.length) return;
    const theme = getComputedStyle(document.documentElement);
    const muted = theme.getPropertyValue("--muted");
    canvas.width = canvas.clientWidth || 800;
    ctx.font = "13px system-ui";
    ctx.fillStyle = muted;
    const selected = [metricA, metricB].filter((select) => select.value);
    if (!selected.length) {
      ctx.fillText("Choose a metric and a range with data", 4, 40);
      return;
    }
    const width = canvas.width;
    const height = (canvas.height - 24) / selected.length;
    const first = Date.parse(rows[0].date);
    const last = Date.parse(rows[rows.length - 1].date);
    selected.forEach((select, index) => {
      const top = index * height;
      const color = theme.getPropertyValue(index ? "--secondary" : "--accent");
      const points = rows.filter((row) => Number.isFinite(row[select.value]));
      const values = points.map((row) => row[select.value]);
      const label = select.selectedOptions[0].text;
      ctx.fillStyle = color;
      ctx.fillText(values.length ? label : label + " · No data", 4, top + 20, width - 8);
      if (!values.length) return;
      const min = Math.min(...values);
      const max = Math.max(...values);
      const bottom = top + height - 12;
      const y = (v) => bottom - (max === min ? 0.5 : (v - min) / (max - min)) * (height - 52);
      ctx.fillStyle = muted;
      for (const value of new Set([min, max])) {
        ctx.fillText(String(value), 4, y(value) + 4, 49);
        ctx.fillRect(58, y(value), width - 66, 0.4);
      }
      const x = (row) => 58 + (last === first ? 0.5 : (Date.parse(row.date) - first) / (last - first)) * (width - 66);
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      points.forEach((row) => ctx.lineTo(x(row), y(row[select.value])));
      ctx.stroke();
      ctx.fillStyle = color;
      if (points.length < 32) {
        points.forEach((row) => {
          ctx.beginPath();
          ctx.arc(x(row), y(row[select.value]), 3.5, 0, Math.PI * 2);
          ctx.fill();
        });
      }
    });
    ctx.fillStyle = muted;
    ctx.fillText(rows[0].date, 4, canvas.height - 3);
    if (last !== first) ctx.fillText(rows[rows.length - 1].date, width - 82, canvas.height - 3);
  }

  function cancel(name) {
    if (active.has(name)) {
      active.get(name).controller.abort();
      networkTimings.part(name, {state: "cancelled"});
    }
    active.delete(name);
  }

  async function load(name, days) {
    if (active.has(name) && active.get(name).days === days) return;
    cancel(name);
    const controller = new AbortController();
    const request = {controller, days};
    active.set(name, request);
    const timer = window.setTimeout(() => controller.abort(), 15000);
    const chart = name === "chart";
    const status = byId(name + "-status");
    const retry = byId(name + "-retry");
    const container = chart ? root.querySelector(".trend-chart") : byId("trend-summary");
    container.setAttribute("aria-busy", "true");
    retry.hidden = true;
    status.textContent = chart ? "Loading " + days + " days…" : "Checking your latest readings…";
    if (chart) plot.hidden = true;
    const started = performance.now();
    const sample = {state: "loading", days};
    networkTimings.part(name, sample);
    let part;
    try {
      const response = await fetch("/console/trends?view=" + name + (chart ? "&days=" + days : ""), {
        credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
      });
      const headers = performance.now();
      sample.first = headers - started;
      const timing = response.headers.get("server-timing")?.match(/pete;dur=([\d.]+)/);
      if (timing) sample.app = Number(timing[1]);
      if (!response.ok || !response.headers.get("content-type")?.startsWith("text/html")) throw Error();
      if (active.get(name) !== request) return;
      networkTimings.part(name, sample);
      const bytes = await response.arrayBuffer();
      sample.download = performance.now() - headers;
      sample.bytes = bytes.byteLength;
      if (active.get(name) !== request) return;
      const doc = new DOMParser().parseFromString(new TextDecoder().decode(bytes), "text/html");
      part = doc.querySelector("[data-trend-part]");
      if (part?.dataset.trendPart !== name || part.dataset.scope !== root.dataset.scope) {
        part = null;
        throw Error();
      }
      if (part.querySelector('[role="alert"]')) throw Error();
      if (chart) {
        installChart(part, days);
        const drawStart = performance.now();
        draw();
        sample.draw = performance.now() - drawStart;
      } else {
        const grid = part.querySelector(".trend-grid");
        if (!grid) throw Error();
        container.replaceChildren(grid);
      }
      sample.state = "ready";
    } catch {
      if (active.get(name) !== request) return;
      sample.state = controller.signal.aborted ? "timeout" : "failed";
      status.textContent = (chart ? "Chart" : "Summary") +
        (sample.state === "timeout" ? " timed out." : " unavailable.") +
        " Retry or reload to check your sign-in.";
      retry.hidden = false;
    } finally {
      window.clearTimeout(timer);
      if (active.get(name) === request) {
        active.delete(name);
        container.removeAttribute("aria-busy");
        sample.total = performance.now() - started;
        networkTimings.part(name, sample, part);
      }
    }
  }

  function selectRange() {
    const custom = range.value === "custom";
    byId("trend-dates").hidden = !custom;
    if (!custom) {
      endInput.value = today;
      const start = new Date(today);
      start.setUTCDate(start.getUTCDate() - Number(range.value) + 1);
      startInput.value = start.toISOString().slice(0, 10);
    }
    if (!startInput.value || !endInput.value || startInput.value < root.dataset.first ||
        endInput.value > today || startInput.value > endInput.value) {
      cancel("chart");
      root.querySelector(".trend-chart").removeAttribute("aria-busy");
      byId("chart-retry").hidden = true;
      plot.hidden = true;
      byId("chart-status").textContent = "Choose dates in the last year, with From on or before To.";
      return;
    }
    const days = (Date.parse(today) - Date.parse(startInput.value)) / 86400000 + 1;
    if (days > loaded) {
      load("chart", [28, 90, 180, 365].find(size => size >= days));
    } else {
      cancel("chart");
      root.querySelector(".trend-chart").removeAttribute("aria-busy");
      byId("chart-retry").hidden = true;
      draw();
    }
  }

  for (const control of [startInput, endInput, range]) control.addEventListener("change", selectRange);
  function redraw() { if (!plot.hidden) draw(); }
  for (const control of [metricA, metricB]) control.addEventListener("change", redraw);
  window.addEventListener("resize", redraw);
  window.addEventListener("accentchange", redraw);
  window.addEventListener("pagehide", () => {
    for (const {controller} of active.values()) controller.abort();
    active.clear();
  });
  byId("chart-retry").addEventListener("click", selectRange);
  if (root.dataset.live === "yes") {
    byId("summary-retry").addEventListener("click", () => load("summary"));
    load("summary");
  } else {
    installChart(root, Number(root.dataset.days));
  }
  selectRange();

  function populateMetricSelect(select, metrics, blankLabel) {
    select.replaceChildren(new Option(blankLabel, ""));
    metrics.forEach((m) => {
      const label = m.label || metricLabel(m.key);
      select.add(new Option(label, m.key));
    });
  }

  function metricLabel(key) {
    return String(key)
      .replace(/_/g, " ")
      .replace(/\b\w/g, (char) => char.toUpperCase());
  }

  function defaultMetricKey(metrics, preferredKeys) {
    for (const key of preferredKeys) {
      if (metrics.some((metric) => metric.key === key)) {
        return key;
      }
    }
    return metrics[0]?.key || "";
  }

})();
