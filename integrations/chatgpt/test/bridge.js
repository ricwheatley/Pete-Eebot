// Split transport for pytest. Replace fetch before any call. No socket or external URL is opened.
import assert from "node:assert/strict";
import { createInterface } from "node:readline";
import { setup, sample } from "./support.js";

const replies = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
globalThis.fetch = async (url, init) => {
  assert.equal(new URL(url).origin, "https://api.myroadmapp.com");
  assert.equal(init.redirect, "manual");
  assert.equal(init.credentials, "omit");
  assert.equal(init.headers["Cache-Control"], "no-store");
  assert.equal(init.headers.Authorization, "Bearer pe_nut_" + "e".repeat(64));
  assert.ok(!init.headers.Cookie);
  const { pathname, search } = new URL(url);
  console.log(JSON.stringify({ path: pathname + search, method: init.method, body: init.body,
    accessRevision: init.headers["X-Nutrition-Revision"], revision: init.headers["If-Match"] }));
  const { status, data } = JSON.parse((await replies.next()).value);
  return Response.json(data, { status });
};

const { call, env } = await setup();
if (process.argv.includes("--console")) env.PETE_WRITES = "console";
assert.deepEqual(await call("get_nutrition_access", {}), { outcome: "access", writes_enabled: true });
const { draft, calories_est } = await call("prepare_nutrition_log", sample);
assert.equal(calories_est, 582);
const create = () => call("log_nutrition_macros", { draft, confirmed: true });
const saved = await create();
assert.equal(saved.outcome, "created", JSON.stringify(saved));
const { id, revision } = saved.receipt;
assert.equal(saved.receipt.local_date, "2026-06-19");
assert.equal((await create()).outcome, "duplicate");
const edit = () => call("update_nutrition_log", {
  confirmed: true, log_id: id, revision, changes: { protein_g: 50, fiber_g: null, alcohol_g: 5, estimated_total_calories: 667 },
});
const updated = await edit();
assert.equal(updated.outcome, "updated", JSON.stringify(updated));
assert.equal(updated.receipt.calories_est, 667);
assert.equal(updated.receipt.fiber_g, null);
assert.equal((await edit()).outcome, "conflict_read_again");
assert.equal((await create()).outcome, "conflict_read_again");
const read = await call("get_nutrition_log", { client_event_id: draft.client_event_id });
assert.deepEqual(read.receipt, updated.receipt);
const day = await call("get_nutrition_daily_summary", { date: "2026-06-19" });
assert.equal(day.outcome, "summary", JSON.stringify(day));
assert.equal(day.summary.meals_logged, 1);
assert.equal(day.summary.total_estimated_calories, 667);
process.stdin.destroy();
