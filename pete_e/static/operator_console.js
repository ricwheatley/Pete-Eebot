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

async function signIn(form) {
  const error = form.querySelector("[data-form-error]");
  if (error) {
    error.hidden = true;
    error.textContent = "";
  }

  const formData = new FormData(form);
  const response = await fetch("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({
      login: formData.get("login"),
      password: formData.get("password"),
      mfa_code: formData.get("mfa_code"),
    }),
  });
  const body = await response.json().catch(() => ({}));

  if (response.ok) {
    if (body.mfa_required) {
      const mfaField = form.querySelector("[data-mfa-field]");
      if (mfaField) {
        mfaField.hidden = false;
        mfaField.querySelector("input")?.focus();
      }
      if (error) {
        error.textContent = "Enter your MFA code.";
        error.hidden = false;
      }
      return;
    }
    window.location.assign(form.dataset.next || "/console");
    return;
  }

  if (error) {
    error.textContent = response.status === 429 ? "Too many attempts. Try again later." : "Sign in failed.";
    error.hidden = false;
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
  if (!canvas || !Array.isArray(window.trendsSeries) || !Array.isArray(window.trendMetrics)) {
    return;
  }
  const metricA = document.getElementById("metric-a");
  const metricB = document.getElementById("metric-b");
  const range = document.getElementById("trend-range");
  const startInput = document.getElementById("trend-start");
  const endInput = document.getElementById("trend-end");
  if (!metricA || !metricB || !range || !startInput || !endInput) return;

  const catalog = window.trendMetrics.length ? window.trendMetrics : metricCatalogFromSeries(window.trendsSeries);
  const metrics = catalog.filter((metric) => metric && metric.key);
  populateMetricSelect(metricA, metrics, "Metric A");
  populateMetricSelect(metricB, metrics, "Metric B");
  metricA.value = defaultMetricKey(metrics, ["weight_kg", "weight_avg_7d_kg"]) || "";
  metricB.value = defaultMetricKey(metrics, ["sleep_asleep_minutes", "sleep_avg_7d_minutes", "hrv_sdnn_ms"]) || "";
  if (metricB.value && metricB.value === metricA.value) {
    metricB.value = metrics.find((metric) => metric.key !== metricA.value)?.key || "";
  }
  const allDates = window.trendsSeries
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
    canvas.width = canvas.clientWidth || 800;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!allDates.length) {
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
      start.setDate(start.getDate() - days + 1);
      startInput.value = start.toISOString().slice(0, 10);
    }
    const rows = window.trendsSeries.filter((r) => {
      const d = new Date(r.date);
      return d >= start && d <= end;
    });
    const keys = [metricA.value, metricB.value].filter(Boolean);
    if (!rows.length || !keys.length) return;
    const values = rows.flatMap((r) => keys.map((k) => Number(r[k])).filter((v) => Number.isFinite(v)));
    if (!values.length) return;
    const min = Math.min(...values);
    const max = Math.max(...values);
    const pad = 24;
    const w = canvas.width || canvas.clientWidth;
    const h = canvas.height;
    const x = (i) => pad + (i * (w - pad * 2)) / Math.max(1, rows.length - 1);
    const y = (v) => h - pad - ((v - min) * (h - pad * 2)) / Math.max(1, max - min || 1);
    [["#3b82f6", keys[0]], ["#ef4444", keys[1]]].forEach(([color, key]) => {
      if (!key) return;
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      let started = false;
      rows.forEach((r, i) => {
        const v = Number(r[key]);
        if (!Number.isFinite(v)) return;
        const px = x(i);
        const py = y(v);
        if (!started) {
          ctx.moveTo(px, py);
          started = true;
        } else {
          ctx.lineTo(px, py);
        }
      });
      ctx.stroke();
    });
  }
  [metricA, metricB, range, startInput, endInput].forEach((el) => el.addEventListener("change", draw));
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

// The Plan page is rendered on the server. Announce navigation while it loads.
const planLink = document.querySelector('.nav-link[href="/console/plan"]');
if (planLink) {
  const label = planLink.textContent;
  planLink.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    planLink.setAttribute("aria-busy", "true");
    planLink.textContent = "Loading plan…";
  });
  window.addEventListener("pageshow", () => {
    planLink.removeAttribute("aria-busy");
    planLink.textContent = label;
  });
}


window.addEventListener("pagehide", () => {
  document.querySelectorAll("[data-upload-value]").forEach((panel) => {
    panel.querySelector("input").value = "";
    panel.hidden = true;
  });
});
