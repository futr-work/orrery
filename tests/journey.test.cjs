const { test } = require("node:test");
const assert = require("node:assert/strict");
require("../public/journey.js");
const { analyze } = globalThis.Journey;

const event = (type, t, page = "product", element = "buy") => ({type, t, page, element});
const session = (id, events, overrides = {}) => ({
  id, events, market: "DK", device: "mobile", consent: true, complete: true,
  startedAt: "2026-12-20T10:00:00Z", ...overrides,
});
const stages = ["landing", "product", "add", "cart", "checkout", "payment", "purchase"];

test("each ordered stage counts once, including after skipped or duplicate events", () => {
  const full = session("full", [...stages, "purchase"].map((type, t) => event(type, t)));
  const gap = session("gap", ["product", "landing", "add", "purchase"].map((type, t) => event(type, t)));
  const saved = session("saved", [event("cart", 0), event("checkout", 10)]);
  const data = analyze([full, gap, saved]);
  assert.deepEqual(data.funnel, {landing: 2, product: 1, add: 1, cart: 1, checkout: 1, payment: 1, purchase: 1});
  assert.equal(data.eligible.length, 3);
  assert.deepEqual(data.friction, []);
});

test("skip withheld, incomplete, duplicate, gapped, malformed and reversed sessions before counting", () => {
  const events = [event("landing", 0)];
  const data = analyze([
    session("a", events, {consent: "yes"}), session("b", events, {complete: false}),
    session("c", events), session("c", events, {consent: false}), null,
    session("d", [event("landing", 3), event("product", 2)]),
    session("e", [event("landing", 0), event("product", 1800001)]),
    session("f", [event("landing", 86400001)]), session("g", [], {}),
    session("h", events, {startedAt: "invalid"}), session("i", [event("click", -5)]),
  ]);
  assert.equal(data.excluded, 11);
  assert.equal(data.funnel.landing, 0);
  assert.deepEqual(data.eligible, []);
});

test("only normalized fields reach the replay timeline", () => {
  const row = session("clean", [{...event("click", 0), value: "private"}], {email: "private"});
  const data = analyze([row]);
  assert.ok(!JSON.stringify(data).includes("private"));
  assert.deepEqual(data.friction, []);
});

test("one rage burst per cluster with affected sessions and a testable proposal", () => {
  const burst = [0, 300, 750, 1000, 4000, 4100, 4200].map(t => event("click", t));
  const data = analyze([session("first", burst), session("next", burst.slice(0, 3))]);
  const rage = data.friction.find(row => row.kind === "rage");
  assert.equal(rage.count, 3);
  assert.deepEqual(rage.sessionIds, ["first", "next"]);
  assert.ok(data.suggestions.some(row => row.title.includes("buy") && row.evidence && row.measure && row.change));
});

test("responses within 1500ms and right-censored clicks are not dead", () => {
  const data = analyze([session("a", [
    event("click", 0), event("change", 1500), event("click", 2000),
    event("cart", 3501), event("click", 4000), event("click", 4200, "cart", "pay"),
  ])]);
  assert.deepEqual(data.friction, [{kind: "dead", element: "buy", page: "product", count: 1, sessionIds: ["a"]}]);
});

test("U-turns need a recent page entry, and repeated back events do not double count", () => {
  const data = analyze([session("a", [
    event("page", 0, "shipping"), event("back", 9999, "cart"), event("back", 10001),
    event("page", 11000), event("back", 21001),
  ])]);
  assert.equal(data.friction.length, 1);
  assert.equal(data.friction[0].page, "shipping");
  assert.equal(data.friction[0].kind, "u-turn");
  assert.equal(data.friction[0].count, 1);
});

test("lead funnels require ordered custom stages and use the specified completion guardrail", () => {
  const keys = ["landing", "content", "cta", "lead"];
  const a = session("one", keys.map((type, t) => event(type, t)));
  const b = session("two", [
    event("landing", 0), event("click", 100), event("content", 300),
    event("lead", 2500), event("click", 3000), event("end", 5500),
  ]);
  const result = analyze([a, b], keys);
  assert.deepEqual(result.funnel, {landing: 2, content: 2, cta: 1, lead: 1});
  assert.equal(result.friction[0].count, 1);
  assert.match(result.suggestions[0].measure, /lead/);
  assert.doesNotMatch(result.suggestions[0].measure, /purchase/);
  assert.equal(analyze([a]).eligible.length, 0);
});

test("stage validation rejects unsafe, ambiguous and oversized definitions even without data", () => {
  for (const stages of [null, "text", [], ["one"], ["a", "a"], new Array(2),
    Array.from({length: 13}, (_, i) => "stage" + i),
    ...["constructor", "prototype", "__proto__", "toString", "click", "page", "change", "end",
      "back", 0, {}, "a/b", "a\n", "a".repeat(41)].map(key => ["landing", key])]) {
    assert.throws(() => analyze([], stages), TypeError);
  }
  assert.deepEqual(analyze([], ["ad-1", "free_trial"]).funnel, {"ad-1": 0, free_trial: 0});
});
