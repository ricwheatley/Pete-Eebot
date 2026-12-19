function readCookie(name) {
  const prefix = `${name}=`;
  return document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix))
    ?.slice(prefix.length);
}

async function signOut() {
  const csrfToken = readCookie("peteeebot_csrf");
  const response = await fetch("/auth/logout", {
    method: "POST",
    headers: csrfToken ? { "X-CSRF-Token": csrfToken } : {},
    credentials: "same-origin",
  });
  if (response.ok || response.status === 401) {
    networkTimings.clear();
    window.location.assign("/login");
  }
}

function scrubCredentialQuery() {
  if (!window.location.pathname.endsWith("/login") || !window.location.search) {
    return;
  }
  const url = new URL(window.location.href);
  const credentialKeys = ["email", "login", "mfa_code", "password", "recovery_code", "totp_code", "username"];
  let changed = false;
  credentialKeys.forEach((key) => {
    if (url.searchParams.has(key)) {
      url.searchParams.delete(key);
      changed = true;
    }
  });
  if (changed) {
    window.history.replaceState({}, document.title, `${url.pathname}${url.search}${url.hash}`);
  }
}

async function timedResponse(url, options, read, timeout = 15000) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(url, { ...options, cache: "no-store", signal: controller.signal });
    return await read(response);
  } finally {
    window.clearTimeout(timer);
  }
}

async function signIn(form) {
  const button = form.querySelector('[type="submit"]');
  if (button.disabled) return;
  const error = form.querySelector("[data-form-error]");
  function show(message) {
    error.textContent = message;
    error.hidden = false;
  }
  error.hidden = true;
  button.disabled = true;
  button.textContent = "Signing in…";
  let navigating = false;
  try {
    const data = new FormData(form);
    const result = await timedResponse("/auth/login", {
      method: "POST",
      redirect: "error",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({
        login: data.get("login"),
        password: data.get("password"),
        mfa_code: data.get("mfa_code"),
      }),
    }, async (response) => {
      if (response.status === 429) return show("Too many attempts. Try again later.");
      if (response.status === 401) return show("Sign in failed. Check your details.");
      if (!response.ok) return show("Pete couldn’t sign you in. Try again later.");
      return response.json();
    });
    if (!result) {
      if (error.hidden) show("Pete couldn’t confirm sign-in. Try again.");
      return;
    }
    if (result.mfa_required) {
      const field = form.querySelector("[data-mfa-field]");
      field.hidden = false;
      field.querySelector("input").focus();
      return show("Enter your MFA code.");
    }
    if (result.authenticated !== true) return show("Pete couldn’t confirm sign-in. Try again.");
    button.textContent = "Opening Pete…";
    window.location.replace(form.dataset.next || "/console");
    navigating = true;
    // If navigation stalls, offer a GET without resubmitting credentials.
    window.setTimeout(() => {
      document.querySelector("[data-login-recovery]").hidden = false;
    }, 10000);
  } catch (err) {
    show(err.name === "AbortError" ? "Sign-in timed out. Check your connection and try again."
      : "Couldn’t reach Pete. Check your connection and try again.");
  } finally {
    if (!navigating) {
      button.disabled = false;
      button.textContent = "Sign in";
    }
  }
}

async function loadToday(panel) {
  const status = panel.querySelector('[role="status"]');
  const retry = panel.querySelector("button");
  retry.hidden = true;
  status.textContent = "Loading your training, nutrition and recovery…";
  try {
    const html = await timedResponse("/console?view=full", { credentials: "same-origin" }, (response) => {
      if (response.redirected && new URL(response.url).pathname === "/login") {
        window.location.replace("/login?next=/console");
        return null;
      }
      if (!response.ok || response.redirected) throw new Error();
      return response.text();
    });
    if (html === null) return;
    const page = new DOMParser().parseFromString(html, "text/html");
    const content = page.getElementById("main-content");
    if (!content || !content.querySelector(".daily")) throw new Error();
    content.querySelector("#connection")?.remove();
    panel.replaceWith(...content.childNodes);
    initToday();
  } catch {
    status.textContent = "Today’s data didn’t load. You can still use the menu.";
    retry.hidden = false;
  }
}

function commandPayload(form) {
  const formData = new FormData(form);
  const payload = {};
  formData.forEach((value, key) => {
    if (Object.prototype.hasOwnProperty.call(payload, key)) {
      payload[key] = Array.isArray(payload[key]) ? [...payload[key], value] : [payload[key], value];
    } else {
      payload[key] = value;
    }
  });
  return payload;
}

function setCommandResult(form, message, tone = "neutral") {
  const result = form.querySelector("[data-command-result]");
  if (!result) {
    return;
  }
  result.textContent = message;
  result.dataset.tone = tone;
  result.hidden = false;
}

function commandResultMessage(body) {
  const parts = [body.summary || `${body.command || "Command"} ${body.status}.`];
  if (body.message) {
    const label = body.message_type ? body.message_type.replace(/_/g, " ") : "message";
    parts.push(`--- ${label} preview ---\n${body.message}`);
  }
  if (body.report) {
    parts.push(`--- Morning Report ---\n${body.report}`);
  }
  if (body.secret) {
    parts.push(`TOTP secret: ${body.secret}`);
  }
  if (body.otp_uri) {
    parts.push(`URI: ${body.otp_uri}`);
  }
  if (Array.isArray(body.recovery_codes) && body.recovery_codes.length) {
    parts.push(`Recovery codes:\n${body.recovery_codes.join("\n")}`);
  }
  if (body.source_statuses && typeof body.source_statuses === "object") {
    const statuses = Object.entries(body.source_statuses)
      .map(([source, status]) => `${source}: ${status}`)
      .join(", ");
    if (statuses) {
      parts.push(`Sources: ${statuses}`);
    }
  }
  const identifiers = commandIdentifiers(body);
  if (identifiers) {
    parts.push(identifiers);
  }
  return parts.join("\n");
}

function jobStatusResultMessage(job, originalBody = {}) {
  const parts = [job.result_summary || `${job.operation || "Job"} ${job.status}.`];
  if (job.stdout_summary) {
    const label = originalBody.message_type ? originalBody.message_type.replace(/_/g, " ") : "message";
    if (originalBody.command === "message_preview") {
      parts.push(`--- ${label} preview ---\n${job.stdout_summary}`);
    } else {
      parts.push(job.stdout_summary);
    }
  }
  if (job.failure_reason) {
    parts.push(job.failure_reason);
  }
  const identifiers = commandIdentifiers({
    request_id: job.request_id,
    job_id: job.id,
    status_url: originalBody.status_url,
  });
  if (identifiers) {
    parts.push(identifiers);
  }
  return parts.join("\n");
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function pollCommandJob(form, statusApiUrl, originalBody) {
  const terminalStatuses = new Set(["succeeded", "failed", "timeout", "abandoned", "cancelled"]);
  for (let attempt = 0; attempt < 300; attempt += 1) {
    await sleep(attempt < 5 ? 1000 : 3000);
    const response = await fetch(statusApiUrl, {
      method: "GET",
      credentials: "same-origin",
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok || !body.job) {
      setCommandResult(form, commandFailureMessage(body), "danger");
      return;
    }
    const job = body.job;
    if (terminalStatuses.has(job.status)) {
      setCommandResult(form, jobStatusResultMessage(job, originalBody), job.status === "succeeded" ? "ok" : "danger");
      return;
    }
    setCommandResult(form, job.result_summary || `${job.operation || "Job"} ${job.status}.`, "neutral");
  }
  setCommandResult(form, "Command is still running. Check the job status page.", "neutral");
}

function commandIdentifiers(body) {
  const details = body.error?.details || body.detail || {};
  const requestId = body.request_id || body.correlation_id || body.error?.correlation_id || details.request_id;
  const jobId = body.job_id || details.job_id;
  const statusUrl = body.status_url || details.status_url;
  const parts = [];
  if (requestId) {
    parts.push(`Request ID: ${requestId}`);
  }
  if (jobId) {
    parts.push(`Job ID: ${jobId}`);
  }
  if (statusUrl) {
    parts.push(`Job: ${statusUrl}`);
  }
  return parts.join("\n");
}

function commandFailureMessage(body) {
  const detail = body.error?.message || body.detail?.message || body.detail || "Command failed.";
  const identifiers = commandIdentifiers(body);
  return identifiers ? `${String(detail)}\n${identifiers}` : String(detail);
}

async function submitCommand(form) {
  const button = form.querySelector("[data-command-submit]");
  const csrfToken = readCookie("peteeebot_csrf");
  const upload = form.querySelector("[data-upload-value]");
  if (upload) {
    upload.hidden = true;
    upload.querySelector("input").value = "";
  }
  const endpoint = form.dataset.endpoint;
  if (!endpoint) {
    return;
  }

  if (button) {
    button.disabled = true;
  }
  setCommandResult(form, "Running...", "neutral");

  try {
    const payload = commandPayload(form);
    // Keep an unacknowledged request stable across transport failures on this form.
    if (payload.profile && window.crypto?.randomUUID) {
      const inputs = JSON.stringify(payload);
      if (form.dataset.pendingInputs !== inputs) {
        form.dataset.pendingInputs = inputs;
        form.dataset.requestKey = window.crypto.randomUUID();
      }
      payload.request_key = form.dataset.requestKey;
    }
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
      },
      credentials: "same-origin",
      body: JSON.stringify(payload),
    });
    const body = await response.json();
    if (response.ok || response.status < 500) {
      delete form.dataset.pendingInputs;
      delete form.dataset.requestKey;
    }
    if (!response.ok) {
      setCommandResult(form, commandFailureMessage(body), "danger");
      return;
    }
    if (upload && body.upload_value) {
      const input = upload.querySelector("input");
      const copy = upload.querySelector("button");
      upload.hidden = false;
      input.value = body.upload_value;
      copy.textContent = "Copy header value";
      copy.onclick = async () => {
        try {
          await navigator.clipboard.writeText(input.value);
          copy.textContent = "Copied";
        } catch {
          input.select();
          copy.textContent = "Select and copy the full value";
        }
      };
      form.querySelector("[data-confirmation-input]").value = "";
    }
    setCommandResult(form, commandResultMessage(body), body.success === false ? "danger" : "ok");
    if (body.status_api_url && ["queued", "running"].includes(body.status)) {
      await pollCommandJob(form, body.status_api_url, body);
    }
    if (form.dataset.refreshOnSuccess === "true") {
      window.setTimeout(() => window.location.reload(), 700);
    }
  } catch (error) {
    setCommandResult(form, "Command request failed.", "danger");
  } finally {
    updateCommandButton(form);
  }
}

function updateCommandButton(form) {
  if (form.dataset.requiresConfirmation !== "true") {
    const unconfirmedButton = form.querySelector("[data-command-submit]");
    if (unconfirmedButton) {
      unconfirmedButton.disabled = false;
    }
    return;
  }
  const input = form.querySelector("[data-confirmation-input]");
  const button = form.querySelector("[data-command-submit]");
  if (!input || !button) {
    return;
  }
  button.disabled = input.value.trim() !== form.dataset.confirmation;
}

function initTrendChart() {
  const canvas = document.getElementById("trend-canvas");
  const data = document.getElementById("trend-data");
  if (!data) return;
  const chart = JSON.parse(data.textContent);
  const catalogData = chart.metrics;
  const series = chart.series ?? chart.days.map(([date, ...values]) => {
    const row = Object.create(null);
    row.date = date;
    values.forEach((value, index) => {
      if (Number.isFinite(value)) row[catalogData[index].key] = value;
    });
    return row;
  });
  if (!canvas || !Array.isArray(series) || !Array.isArray(catalogData)) {
    return;
  }
  const metricA = document.getElementById("metric-a");
  const metricB = document.getElementById("metric-b");
  const range = document.getElementById("trend-range");
  const startInput = document.getElementById("trend-start");
  const endInput = document.getElementById("trend-end");
  if (!metricA || !metricB || !range || !startInput || !endInput) return;

  const catalog = catalogData.length ? catalogData : metricCatalogFromSeries(series);
  const metrics = catalog.filter((metric) => metric && metric.key);
  populateMetricSelect(metricA, metrics, "Metric A");
  populateMetricSelect(metricB, metrics, "Metric B");
  metricA.value = defaultMetricKey(metrics, ["weight_kg", "weight_avg_7d_kg"]) || "";
  metricB.value = defaultMetricKey(metrics, ["sleep_asleep_minutes", "sleep_avg_7d_minutes", "hrv_sdnn_ms"]) || "";
  if (metricB.value && metricB.value === metricA.value) {
    metricB.value = metrics.find((metric) => metric.key !== metricA.value)?.key || "";
  }
  const allDates = series
    .map((row) => row?.date)
    .filter((value) => typeof value === "string" && !Number.isNaN(Date.parse(value)))
    .sort();
  startInput.value = allDates[0] || "";
  endInput.value = allDates[allDates.length - 1] || "";

  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return;
  }
  function draw() {
    const theme = getComputedStyle(document.documentElement);
    const muted = theme.getPropertyValue("--muted");
    canvas.width = canvas.clientWidth || 800;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.font = "13px system-ui";
    ctx.fillStyle = muted;
    if (!allDates.length) {
      ctx.fillText("No measurements yet", 4, 40);
      return;
    }
    const days = Number(range.value);
    const latest = new Date(endInput.value || allDates[allDates.length - 1]);
    let start = new Date(startInput.value || allDates[0]);
    let end = latest;
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
      return;
    }
    if (range.value !== "custom" && Number.isFinite(days)) {
      start = new Date(latest);
      start.setUTCDate(start.getUTCDate() - days + 1);
      startInput.value = start.toISOString().slice(0, 10);
    }
    const rows = series.filter((r) => {
      const d = new Date(r.date);
      return d >= start && d <= end;
    });
    const selected = [metricA, metricB].filter((select) => select.value);
    if (!selected.length || !rows.length) {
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
  [metricA, metricB, range, startInput, endInput].forEach((el) => el.addEventListener("change", () => {
    if (el === startInput || el === endInput) range.value = "custom";
    draw();
  }));
  window.addEventListener("resize", draw);
  window.addEventListener("accentchange", draw);
  draw();
}

function populateMetricSelect(select, metrics, blankLabel) {
  select.replaceChildren(new Option(blankLabel, ""));
  metrics.forEach((m) => {
    const label = m.label || metricLabel(m.key);
    select.add(new Option(label, m.key));
  });
}

function metricCatalogFromSeries(series) {
  if (!Array.isArray(series)) {
    return [];
  }
  const keys = new Set();
  series.forEach((row) => {
    if (!row || typeof row !== "object") {
      return;
    }
    Object.entries(row).forEach(([key, value]) => {
      if (key !== "date" && Number.isFinite(Number(value))) {
        keys.add(key);
      }
    });
  });
  return Array.from(keys)
    .sort()
    .map((key) => ({ key, label: metricLabel(key) }));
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

document.addEventListener("DOMContentLoaded", () => {
  scrubCredentialQuery();

  document.querySelectorAll("[data-logout]").forEach((button) => {
    button.addEventListener("click", () => {
      signOut();
    });
  });

  document.querySelectorAll("[data-login-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      signIn(form);
    });
  });

  document.querySelectorAll("[data-command-form]").forEach((form) => {
    updateCommandButton(form);
    form.addEventListener("input", () => {
      updateCommandButton(form);
    });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      submitCommand(form);
    });
  });
  try {
    initTrendChart();
  } catch (error) {
    console.error("Trend chart failed to initialize.", error);
  }
});

// Keep native navigation. Show which tab is waiting without moving the labels.
const mainNav = document.querySelector(".nav-list");
if (mainNav) {
  let clearTimer;
  function resetNavigation() {
    window.clearTimeout(clearTimer);
    mainNav.querySelector('[aria-busy]')?.removeAttribute("aria-busy");
  }
  mainNav.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest(".nav-link");
    if (!link) return;
    resetNavigation();
    link.setAttribute("aria-busy", "true");
    // A cancelled navigation can leave this document visible without pageshow.
    clearTimer = window.setTimeout(resetNavigation, 15000);
  });
  window.addEventListener("pageshow", resetNavigation);
}

window.addEventListener("pagehide", () => {
  document.querySelectorAll("[data-upload-value]").forEach((panel) => {
    panel.querySelector("input").value = "";
    panel.hidden = true;
  });
});

for (const viewSwitch of document.querySelectorAll("[data-view-owner]")) {
  viewSwitch.addEventListener("click", () => {
    const enabled = viewSwitch.getAttribute("aria-checked") === "true";
    const value = enabled ? "; Max-Age=0" : viewSwitch.dataset.viewOwner;
    document.cookie = `pete_standard_view=${value}; Path=/console; SameSite=Strict`;
    window.location.reload();
  });
}
window.addEventListener("pageshow", (event) => {
  if (event.persisted && document.querySelector(".app-shell")) window.location.reload();
});

function showPete(slot) {
  const poses = slot.dataset.petePoses.split(" ");
  const key = "pete.lastPose";
  // Only use the stored value to exclude a pose. Sources come from the installed app.
  let previous;
  try { previous = localStorage.getItem(key); } catch { /* Storage is optional. */ }
  const choices = poses.filter(url => url !== previous);
  const url = choices[Math.floor(Math.random() * choices.length)] || poses[0];
  const image = new Image();
  image.alt = "";
  image.decoding = "async";
  image.onload = () => {
    slot.replaceChildren(image);
    try { localStorage.setItem(key, url); } catch { /* Still show the pose. */ }
  };
  image.src = url;
}

function initToday() {
  const slot = document.querySelector("[data-pete-poses]");
  if (slot) showPete(slot);
  document.querySelectorAll("[data-day]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll("[data-day]").forEach((day) => {
        day.setAttribute("aria-pressed", String(day === button));
      });
      document.querySelectorAll("[data-sessions]").forEach((list) => {
        list.hidden = list.id !== button.getAttribute("aria-controls");
      });
    });
  });
}

const todayPanel = document.querySelector("[data-today-loading]");
if (todayPanel) {
  todayPanel.querySelector("button").addEventListener("click", () => loadToday(todayPanel));
  loadToday(todayPanel);
} else {
  initToday();
}

// No offline queue. In-flight actions still use their own receipt checks.
const connectionNotice = document.getElementById("connection");
if (connectionNotice) {
  const updateConnection = () => { connectionNotice.hidden = navigator.onLine; };
  window.addEventListener("online", updateConnection);
  window.addEventListener("offline", updateConnection);
  updateConnection();
}

// A short, opt-in comparison in this owner tab. Never save URLs or page content.
const networkTimings = (() => {
  const key = "pete.network.v1";
  const scope = document.body?.dataset?.networkScope;
  const pages = {
    "/console": "Today", "/console/talk": "Pete", "/console/food": "Food",
    "/console/plan": "Plan", "/console/trends": "Trends", "/console/account": "Account",
  };
  const labels = {wifi: "Wi-Fi", mobile: "5G"};
  function clear() {
    try { sessionStorage.removeItem(key); } catch { /* Optional storage. */ }
  }
  function read() {
    try {
      const data = JSON.parse(sessionStorage.getItem(key));
      if (scope && data?.scope === scope && data.expires > Date.now() && Array.isArray(data.visits)) return data;
      if (data) clear();
    } catch { /* Tests still work in memory. */ }
    return {visits: []};
  }
  function save(data) {
    if (!scope) return false;
    try {
      sessionStorage.setItem(key, JSON.stringify({...data, scope, expires: Date.now() + 1800000}));
      return true;
    } catch { return false; }
  }
  function phases(entry) {
    // A reused connection or a browser privacy restriction can hide any phase.
    const span = (end, start) => end > start && start > 0 ? end - start : null;
    return {
      dns: span(entry?.domainLookupEnd, entry?.domainLookupStart),
      tcp: span(entry?.secureConnectionStart, entry?.connectStart),
      tls: span(entry?.connectEnd, entry?.secureConnectionStart),
      first: entry?.responseStart > entry?.startTime ? entry.responseStart - entry.startTime : null,
      app: entry?.serverTiming?.find(item => item.name === "pete")?.duration ?? null,
      load: entry?.loadEventEnd || null,
    };
  }
  // Inert, owner-only response data also works when Safari hides Server-Timing.
  const stages = {history: "Chart", coach: "Coach state", daily: "Daily summary"};
  const reads = {profile: "Profile", health: "Health", sql: "Health SQL", strength: "Strength",
    workouts: "Workouts", plan: "Plan", wait: "Wait"};
  const caches = {full: "Full year", recent: "Last 7 days", hit: "Hit", wait: "Shared read", bypass: "Bypassed"};
  function chartTiming() {
    const element = document.getElementById("trend-timings");
    if (!element) return null;
    let data;
    try { data = JSON.parse(element.textContent); } catch { return null; }
    if (!Object.hasOwn(caches, data?.cache)) return null;
    const trend = {cache: data.cache, age: Number.isInteger(data.age_seconds) ? data.age_seconds : null,
      ms: {}, failed: []};
    for (const stage of Object.keys(stages)) {
      for (const key of [stage, ...Object.keys(reads).map(name => stage + "_" + name)]) {
        if (Number.isFinite(data.ms?.[key])) trend.ms[key] = data.ms[key];
        if (Array.isArray(data.failed) && data.failed.includes(key)) trend.failed.push(key);
      }
    }
    return trend;
  }
  function record() {
    const page = pages[location.pathname];
    if (!page) return;
    const {recording} = read();
    if (!(recording?.until > Date.now()) || !Object.hasOwn(labels, recording.label)) return;
    const finish = document.createElement("a");
    finish.href = "/console/maintenance/network";
    finish.className = "network-finish";
    finish.textContent = labels[recording.label] + " · Finish";
    document.querySelector(".topbar").append(finish);
    window.setTimeout(() => { finish.textContent = "View timings"; }, recording.until - Date.now());
    window.addEventListener("load", () => window.setTimeout(() => {
      const data = read();
      if (data.recording?.until !== recording.until) return;
      const entry = performance.getEntriesByType("navigation")[0];
      if (!entry?.loadEventEnd || entry.type === "back_forward") return;
      const visit = {page, label: recording.label, ...phases(entry)};
      if (page === "Trends") visit.trend = chartTiming();
      data.visits = [visit, ...data.visits].slice(0, 12);
      save(data);
    }, 0));
  }
  if (scope) record();
  return {clear, read, save, labels, pages, phases, stages, reads, caches};
})();
