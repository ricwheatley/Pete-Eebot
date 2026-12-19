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
    networkTimings.start(link.pathname);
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
      download: entry?.responseStart > 0 && entry.responseEnd >= entry.responseStart
        ? entry.responseEnd - entry.responseStart : null,
    };
  }
  // Inert, owner-only response data also works when Safari hides Server-Timing.
  const stages = {history: "Chart", coach: "Coach state", daily: "Daily summary"};
  const reads = {profile: "Profile", health: "Health", sql: "Health SQL", strength: "Strength",
    workouts: "Workouts", plan: "Plan", wait: "Wait"};
  const caches = {full: "Full window", recent: "Last 7 days", hit: "Hit", wait: "Shared read", bypass: "Bypassed"};
  function chartTiming(part) {
    const element = part ? part.querySelector("#trend-timings") : document.getElementById("trend-timings");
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

  let current;
  function enabled(data) {
    return data.recording?.until > Date.now() && Object.hasOwn(labels, data.recording.label);
  }
  function abandon(visit, now, leaving = null) {
    if (visit.pending) {
      visit.abandoned = Math.max(0, now - visit.started);
      delete visit.pending;
    }
    for (const item of visit.parts || []) {
      // Some browsers reject the fetch just before firing pagehide.
      if (item.state === "loading" || (item.state === "failed" && leaving?.has(item.name + item.started))) {
        item.state = "abandoned";
        item.total = Math.max(0, now - item.started);
      }
    }
  }
  function add(data, page) {
    data.sequence = (data.sequence || 0) + 1;
    const visit = {id: data.sequence, page, label: data.recording.label, started: Date.now(), pending: true};
    data.visits = [visit, ...data.visits].slice(0, 12);
    return visit;
  }
  // Persist the attempt while the previous page is still usable.
  function start(path) {
    if (!scope || !Object.hasOwn(pages, path)) return;
    const data = read();
    if (!enabled(data)) return;
    const previous = data.visits[0];
    if (previous?.pending && previous.id !== current) abandon(previous, Date.now());
    add(data, pages[path]);
    save(data);
  }
  function update(change) {
    if (!current) return;
    const data = read();
    const visit = data.visits.find(item => item.id === current);
    if (!visit || !enabled(data)) return;
    change(visit);
    save(data);
  }
  function part(name, sample, fragment) {
    update(visit => {
      const parts = visit.parts ??= [];
      let item = parts.find(row => row.name === name && row.state === "loading");
      if (!item) {
        item = {name, started: Date.now()};
        parts.push(item);
        if (parts.length > 6) parts.shift();
      }
      item.state = sample.state;
      if (sample.state === "cancelled") item.total = Math.max(0, Date.now() - item.started);
      for (const key of ["days", "first", "download", "bytes", "draw", "total", "app"]) {
        if (Number.isFinite(sample[key])) item[key] = sample[key];
      }
      if (fragment) item.trend = chartTiming(fragment);
      if (sample.state === "ready") item.ready = Math.max(0, Date.now() - visit.started);
    });
  }
  function record() {
    const page = pages[location.pathname];
    if (!page) return;
    const data = read();
    if (!enabled(data)) return;
    let visit = data.visits[0];
    if (!visit?.pending || visit.page !== page) {
      if (visit?.pending) abandon(visit, Date.now());
      visit = add(data, page);
      visit.direct = true;
    }
    current = visit.id;
    save(data);
    const finish = document.createElement("a");
    finish.href = "/console/maintenance/network";
    finish.className = "network-finish";
    finish.textContent = labels[data.recording.label] + " · Finish";
    document.querySelector(".topbar").append(finish);
    window.setTimeout(() => { finish.textContent = "View timings"; }, data.recording.until - Date.now());
    let leaving;
    document.addEventListener("click", event => {
      if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      const link = event.target.closest("a[href]");
      if (!link || link.target || link.hasAttribute("download") || link.hash) return;
      const row = read().visits.find(item => item.id === current);
      leaving = new Set(row?.parts?.filter(item => item.state === "loading").map(item => item.name + item.started));
    });
    window.addEventListener("pagehide", () => update(row => abandon(row, Date.now(), leaving)));
    window.addEventListener("load", () => window.setTimeout(() => {
      const entry = performance.getEntriesByType("navigation")[0];
      if (!entry?.loadEventEnd) return;
      update(row => {
        Object.assign(row, phases(entry));
        if (!row.direct) row.tap = Math.max(0, Date.now() - row.started);
        delete row.pending;
        if (page === "Trends") row.trend = chartTiming();
      });
    }, 0));
  }
  if (scope) record();
  return {clear, read, save, labels, pages, phases, stages, reads, caches, start, part, abandon};
})();
