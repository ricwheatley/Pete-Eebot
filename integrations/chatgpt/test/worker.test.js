import assert from "node:assert/strict";
import test from "node:test";
import { sample, setup } from "./support.js";

test("discovery, tool annotations and notification safety", async t => {
  const { rpc } = await setup();
  const spy = t.mock.method(globalThis, "fetch", () => { throw Error(); });
  assert.deepEqual((await rpc("server/discover")).result.supportedVersions, ["2026-07-28"]);
  assert.equal((await rpc("initialize", { protocolVersion: "2025-06-18" })).result.protocolVersion, "2025-06-18");
  const { tools } = (await rpc("tools/list")).result;
  const { instructions } = (await rpc("server/discover")).result;
  assert.match(instructions, /Never recommend or infer a deload/);
  assert.match(instructions, /Original targets do not carry over/);
  assert.match(tools.find(x => x.name === "get_coach_state").description, /Ignore deload_due/);
  assert.match(tools.find(x => x.name === "get_coach_report").description, /dated schedule/);
  assert.equal(tools.length, 8);
  assert.deepEqual(tools.filter(x => !x.annotations.readOnlyHint).map(x => x.name),
    ["log_nutrition_macros", "update_nutrition_log"]);
  const params = { name: "log_nutrition_macros", arguments: {
    draft: { ...sample, client_event_id: "test" }, confirmed: true,
  } };
  assert.equal((await rpc("tools/call", params, null)).error.code, -32600);
  assert.equal(spy.mock.callCount(), 0);
});

test("owner pin, disabled switches, confirmation, request allowlist", async t => {
  const { call, env, headers } = await setup();
  const spy = t.mock.method(globalThis, "fetch", () => { throw Error(); });
  const { draft } = await call("prepare_nutrition_log", sample);
  const save = data => call("log_nutrition_macros", { draft, confirmed: true, ...data });
  for (const bad of [{ profile: "other" }, { url: "x" }, { photo: "x" }, { notes: "x".repeat(501) },
    { protein_g: false }, { fiber_g: 501 }, { fat_g: -1 }, { timestamp: "2026-02-30T01:00:00Z" }]) {
    assert.equal((await save({ draft: { ...draft, ...bad } })).outcome, "invalid_arguments");
  }
  assert.equal((await save({ confirmed: false })).outcome, "invalid_arguments");
  assert.equal((await call("get_nutrition_log", { log_id: 1, client_event_id: "x" })).outcome, "supply_one_id");
  assert.equal((await call("get_nutrition_daily_summary", { date: "2026-02-29" })).outcome, "invalid_arguments");
  delete env.PETE_WRITES;
  assert.equal((await save()).outcome, "writes_disabled");
  delete env.PETE_NUTRITION_TOKEN;
  assert.equal((await call("get_nutrition_log", { log_id: 1 })).outcome, "disabled");
  headers["oai-authenticated-user-id"] = "another-user";
  assert.equal((await save()).outcome, "owner_required");
  delete headers["oai-authenticated-user-id"];
  assert.equal((await save()).outcome, "owner_required");
  assert.equal(spy.mock.callCount(), 0);
});

test("errors are sanitised and never automatically retried", async t => {
  const { call, env } = await setup();
  const { draft } = await call("prepare_nutrition_log", sample);
  let status;
  const spy = t.mock.method(globalThis, "fetch", async () => {
    if (status === 0) throw Error(env.PETE_NUTRITION_TOKEN);
    return Response.json({ error: env.PETE_NUTRITION_TOKEN }, { status });
  });
  const cases = [[401, "unauthorized"], [403, "forbidden"], [404, "not_found"], [409, "conflict_read_again"],
    [429, "rate_limited"], [500], [503], [200], [0]];
  for (const [code, outcome = "unknown_check_original_id"] of cases) {
    status = code;
    const result = await call("log_nutrition_macros", { draft, confirmed: true });
    assert.deepEqual(result, { outcome, client_event_id: draft.client_event_id });
  }
  assert.equal(spy.mock.callCount(), cases.length);
});

test("missing, stale or mismatched verification cannot confirm a save", async t => {
  const { call } = await setup();
  const { draft } = await call("prepare_nutrition_log", sample);
  const { timestamp, ...rest } = draft;
  const row = { ...rest, id: 1, eaten_at: timestamp, local_date: "2026-06-19", calories_est: 582,
    revision: "a".repeat(64), duplicate: false, warnings: [] };
  let read;
  const spy = t.mock.method(globalThis, "fetch", async (_url, { method }) => {
    if (method === "POST") return Response.json(row);
    if (!read) throw Error();
    return Response.json({ ...row, ...read });
  });
  for (read of [null, { revision: "b".repeat(64) }, { id: 2 }, { notes: "other" }, { client_event_id: "other" }]) {
    const response = await call("log_nutrition_macros", { draft, confirmed: true });
    assert.equal(response.outcome, "unknown_check_original_id");
  }
  assert.equal(spy.mock.callCount(), 10);
});

test("the worker never follows an upstream redirect with the bearer", async t => {
  const { call } = await setup();
  const spy = t.mock.method(globalThis, "fetch", async (_url, init) => {
    assert.equal(init.redirect, "manual");
    assert.equal(init.credentials, "omit");
    assert.equal(init.cache, undefined);
    assert.equal(init.headers["Cache-Control"], "no-store");
    return Response.redirect("https://fixture.invalid/elsewhere", 302);
  });
  const read = await call("get_nutrition_log", { log_id: 1 });
  assert.equal(read.outcome, "read_unavailable_http_302");
  const { draft } = await call("prepare_nutrition_log", sample);
  const save = await call("log_nutrition_macros", { draft, confirmed: true });
  assert.equal(save.outcome, "unknown_check_original_id");
  assert.equal(spy.mock.callCount(), 2);
});

test("console mode checks access before sending any meal and fails closed", async t => {
  const { call, env } = await setup();
  env.PETE_WRITES = "console";
  const { draft } = await call("prepare_nutrition_log", sample);
  const revision = crypto.randomUUID();
  let access = { management: "console", writes_enabled: false, revision: null };
  const spy = t.mock.method(globalThis, "fetch", async () => {
    if (!access) throw Error("offline");
    return Response.json(access);
  });
  assert.deepEqual(await call("get_nutrition_access"), { outcome: "access", writes_enabled: false });
  const save = confirmed => call("log_nutrition_macros", { draft, confirmed });
  assert.equal((await save(false)).outcome, "invalid_arguments");
  assert.equal(spy.mock.callCount(), 1);
  assert.equal((await save(true)).outcome, "writes_disabled");
  assert.equal((await call("update_nutrition_log", {
    log_id: 1, revision: "a".repeat(64), changes: { protein_g: 50 }, confirmed: true,
  })).outcome, "writes_disabled");
  access = { management: "server", writes_enabled: true, revision };
  assert.equal((await save(true)).outcome, "writes_disabled");
  access = { management: "console", writes_enabled: true, revision: "bogus" };
  assert.equal((await save(true)).outcome, "writes_disabled");
  access = null;
  assert.equal((await save(true)).outcome, "access_unverified");
  for (const { arguments: [url, init] } of spy.mock.calls) {
    assert.equal(new URL(url).pathname, "/api/v1/nutrition/access");
    assert.equal(init.method, "GET");
    assert.equal(init.body, undefined);
  }
});

test("coach read requires owner, independent token and a single calendar date", async t => {
  const { call, env, headers, rpc } = await setup();
  const name = "get_coach_state";
  const spec = (await rpc("tools/list")).result.tools.find(tool => tool.name === name);
  assert.equal(spec.annotations.readOnlyHint, true);
  const date = "2026-08-22";
  const read = (args = { date }) => call(name, args);
  const spy = t.mock.method(globalThis, "fetch", async () => Response.json({}, { status: 403 }));
  assert.equal((await read()).outcome, "disabled");
  env.PETE_COACH_TOKEN = env.PETE_NUTRITION_TOKEN;
  assert.equal((await read()).outcome, "disabled");
  env.PETE_COACH_TOKEN = "pe_coach_" + "d".repeat(64);
  for (const bad of [{}, { date, profile: "other" }, { date, url: "x" }, { date: "2026-02-29" },
    { date: "20260822" }, { date: date + "&profile_id=2" }]) {
    assert.equal((await read(bad)).outcome, "invalid_arguments");
  }
  headers["oai-authenticated-user-id"] = "other";
  assert.equal((await read()).outcome, "owner_required");
  assert.equal(spy.mock.callCount(), 0);
});

test("coach read preserves signed deltas, zeros, nulls and quality, rejects unrelated data", async t => {
  const { call, env } = await setup();
  delete env.PETE_NUTRITION_TOKEN;
  delete env.PETE_WRITES;
  env.PETE_COACH_TOKEN = "pe_coach_" + "d".repeat(64);
  const date = "2026-08-22";
  const state = {
    date,
    summary: { readiness_state: "amber", data_reliability_flag: "low",
      possible_underfueling_flag: false, deload_due: false },
    derived: { weight_rate_pct_bw_per_week: -1.25, sleep_debt_7d_minutes: 0,
      rhr_delta_vs_28d_bpm: null, hrv_delta_vs_28d_ms: null, run_load_7d_km: null, strength_load_7d_kg: null },
    baselines: { weight_avg_7d_kg: 79, weight_avg_prev_7d_kg: 80, sleep_avg_7d_minutes: 420,
      rhr_avg_7d_bpm: null, rhr_avg_28d_bpm: null, hrv_avg_7d_ms: null, hrv_avg_28d_ms: null },
    data_quality: { last_sync_at: date, stale_days: 0, completeness_pct: 50, primary_fields: ["weight_kg"],
      reliability_flag: "low", jefit: "unavailable", jefit_synced_at: null, jefit_routine: null },
    workout_data_quality: { running_available: false, strength_available: false, strength_status: "unavailable",
      strength_load_status: "unavailable", strength_reason: "unavailable", running_status: "empty" },
    missing_subjective_inputs: ["hunger_0_10"], coaching_notes: [],
  };
  let response = state;
  const spy = t.mock.method(globalThis, "fetch", async () => Response.json(response));
  const read = () => call("get_coach_state", { date });
  assert.deepEqual(await read(), { outcome: "coach_state", coach_state: state });
  const [url, init] = spy.mock.calls[0].arguments;
  assert.equal(url, "https://api.myroadmapp.com/api/v1/coach_state?date=" + date);
  assert.equal(init.method, "GET");
  assert.equal(init.redirect, "manual");
  assert.equal(init.credentials, "omit");
  assert.equal(init.headers.Authorization, "Bearer " + env.PETE_COACH_TOKEN);
  for (const extra of [{ date: "2026-08-21" }, { profile: "foreign" }, { derived: {} }]) {
    response = { ...state, ...extra };
    assert.equal((await read()).outcome, "unverified_coach_state");
  }
  spy.mock.mockImplementation(async () => Response.json({ secret: "hidden" }, { status: 403 }));
  assert.deepEqual(await read(), { outcome: "forbidden" });
});

test("one pinned owner-only GET per typed report, matching the Python examples", async t => {
  const { readFile } = await import("node:fs/promises");
  const { call, env, headers, rpc } = await setup();
  const name = "get_coach_report";
  const read = args => call(name, args);
  const tools = (await rpc("tools/list")).result.tools;
  assert.equal(tools.find(x => x.name === name).annotations.readOnlyHint, true);
  let data;
  const spy = t.mock.method(globalThis, "fetch", async () => Response.json(data));
  assert.equal((await read({ report: "morning" })).outcome, "disabled");
  delete env.PETE_NUTRITION_TOKEN;
  env.PETE_COACH_TOKEN = "pe_coach_" + "b".repeat(64);
  for (const args of [{}, { report: "other" }, { report: "morning", profile: "a" },
    { report: "weekly", url: "x" }, { report: "weekly", date: "2026-05-08" }]) {
    assert.equal((await read(args)).outcome, "invalid_arguments");
  }
  assert.equal(spy.mock.callCount(), 0);
  for (const report of ["morning", "weekly"]) {
    data = JSON.parse(await readFile(new URL("../examples/" + report + ".json", import.meta.url)));
    const before = spy.mock.callCount();
    const result = await read({ report });
    assert.equal(result.outcome, "coach_report");
    assert.deepEqual(result.report, data);
    assert.equal(spy.mock.callCount(), before + 1);
    const [url, init] = spy.mock.calls.at(-1).arguments;
    assert.equal(url, "https://api.myroadmapp.com/api/v1/coach_report?report=" + report);
    assert.equal(init.method, "GET");
    assert.equal(init.headers.Authorization, "Bearer " + env.PETE_COACH_TOKEN);
    assert.equal(init.redirect, "manual");
    assert.equal(init.credentials, "omit");
    const guidance = "not_applicable"; // Monday is a JEFIT rest day.
    assert.equal(result.report.decision_confidence.run_guidance, guidance);
    data.decision_confidence.run_guidance = report === "morning" ? "clear_for_intensity" : "controlled_as_planned";
    assert.equal((await read({ report })).outcome, "unverified_coach_report");
    data.decision_confidence.run_guidance = guidance;
    data.decision_confidence.withhold_intensity = false;
    assert.equal((await read({ report })).outcome, "unverified_coach_report");
    data.decision_confidence.withhold_intensity = true;
    data[report].raw = "private";
    assert.equal((await read({ report })).outcome, "unverified_coach_report");
  }
  delete headers["oai-authenticated-user-id"];
  assert.equal((await read({ report: "weekly" })).outcome, "owner_required");
});
