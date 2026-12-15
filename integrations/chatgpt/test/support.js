import worker from "../worker/index.js";

export async function setup() {
  const headers = { "oai-authenticated-user-id": "synthetic-owner", "content-type": "application/json" };
  const res = await worker.fetch(new Request("https://fixture.invalid/", { headers }), {});
  const { your_owner_sha256 } = await res.json();
  const env = { PETE_OWNER_SHA256: your_owner_sha256, PETE_READS: "enabled", PETE_WRITES: "enabled",
    PETE_NUTRITION_TOKEN: "pe_nut_" + "e".repeat(64) };
  async function rpc(method, params, id = 1) {
    const req = new Request("https://fixture.invalid/mcp", {
      method: "POST", headers, body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
    });
    return (await worker.fetch(req, env)).json();
  }
  async function call(name, args) {
    const { result } = await rpc("tools/call", { name, arguments: args });
    return result.structuredContent ?? JSON.parse(result.content[0].text);
  }
  return { env, headers, rpc, call };
}
export const sample = {
  protein_g: 40, carbs_g: 65, fat_g: 18, fiber_g: 7, alcohol_g: 0,
  meal_label: "Synthetic", source: "photo_estimate", context: "lunch", confidence: "low",
  notes: "Synthetic estimate", estimated_total_calories: null, timestamp: "2026-06-18T23:15:00Z",
};
