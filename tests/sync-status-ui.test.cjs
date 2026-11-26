const { readFileSync } = require("node:fs");
const { runInNewContext } = require("node:vm");
const assert = require("node:assert/strict");
const test = require("node:test");

const html = readFileSync("app/static/index.html", "utf8");
const script = readFileSync("app/static/app.js", "utf8");
const stale = "Status feed is stale (lastUpdate=2026-11-25T16:59:06+00:00, age=102295s, limit=3600s). Preserving remote state";

function dashboard() {
  const elements = new Map(Array.from(html.matchAll(/id="([^"]+)"(?: class="([^"]+)")?/g), ([, id, classes]) => {
    const tokens = new Set(classes?.split(" "));
    return [id, {
      textContent: "",
      addEventListener() {},
      classList: {
        add: (token) => tokens.add(token),
        remove: (...removed) => removed.forEach((token) => tokens.delete(token)),
        toggle: (token, on) => on ? tokens.add(token) : tokens.delete(token),
        contains: (token) => tokens.has(token),
      },
    }];
  }));
  let response;
  let refresh;
  runInNewContext(script, {
    document: { getElementById: (id) => elements.get(id) },
    fetch: async (url) => {
      assert.equal(url, "/api/status");
      return { ok: true, json: () => response };
    },
    setInterval: (callback) => { refresh = callback; },
  });
  return {
    get: (id) => elements.get(id),
    async update(derived, errors = []) {
      response = { state_present: true, healthy: derived.status === "success", derived, errors };
      await refresh();
    },
  };
}

test("stale feed is a warning and other errors still show as errors after refresh", async () => {
  const view = dashboard();
  const snapshot = { status: "error", last_is_blocked: false, consecutive_failures: 329,
    last_success_at: "2026-11-25T17:58:56+00:00" };
  await view.update({ ...snapshot, sync_reason: "feed_stale", last_error: stale });
  assert.match(html, /<th>Sync result<\/th>/);
  assert.equal(view.get("blockStatus").textContent, "INACTIVE");
  assert.equal(view.get("healthPill").textContent, "ATTENTION");
  assert.equal(view.get("healthPill").classList.contains("warn"), true);
  assert.equal(view.get("syncStatus").textContent, "WAITING FOR FEED");
  assert.equal(view.get("syncStatus").classList.contains("bad"), false);
  assert.equal(view.get("errorPanel").classList.contains("hidden"), true);
  assert.equal(view.get("feedNotice").classList.contains("hidden"), false);
  assert.equal(view.get("feedAttempts").textContent, "329");
  assert.equal(view.get("feedErrorDetail").textContent, stale);
  assert.equal(view.get("failures").classList.contains("hidden"), true);
  const lastSuccess = view.get("lastSuccess").textContent;

  await view.update({ ...snapshot, sync_reason: null, last_error: "Network failure" });
  assert.equal(view.get("syncStatus").textContent, "error");
  assert.equal(view.get("syncStatus").classList.contains("bad"), true);
  assert.equal(view.get("errorPanel").textContent, "Network failure");
  assert.equal(view.get("feedNotice").classList.contains("hidden"), true);
  assert.equal(view.get("failures").classList.contains("hidden"), false);
  assert.equal(view.get("lastSuccess").textContent, lastSuccess);

  await view.update({ ...snapshot, sync_reason: "feed_stale", last_error: stale }, ["Invalid guard"]);
  assert.equal(view.get("syncStatus").textContent, "WAITING FOR FEED");
  assert.equal(view.get("healthPill").classList.contains("bad"), true);
  assert.equal(view.get("errorPanel").textContent, "Invalid guard");

  await view.update({ ...snapshot, status: "success", consecutive_failures: 0 });
  assert.equal(view.get("healthPill").textContent, "STABLE");
  assert.equal(view.get("syncStatus").textContent, "success");
  assert.equal(view.get("feedNotice").classList.contains("hidden"), true);
  assert.equal(view.get("errorPanel").classList.contains("hidden"), true);
});
