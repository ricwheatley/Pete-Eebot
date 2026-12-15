import assert from "node:assert/strict";
import test from "node:test";
import { sample, setup } from "./support.js";

test("discovery, tool annotations and notification safety", async t => {
  const { rpc } = await setup();
  const spy = t.mock.method(globalThis, "fetch", () => { throw Error(); });
  assert.deepEqual((await rpc("server/discover")).result.supportedVersions, ["2026-07-28"]);
  assert.equal((await rpc("initialize", { protocolVersion: "2025-06-18" })).result.protocolVersion, "2025-06-18");
  const { tools } = (await rpc("tools/list")).result;
  assert.equal(tools.length, 5);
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
