const { test } = require("node:test");
const assert = require("node:assert/strict");
require("../public/search-opportunities.js");
const {analyze, sample} = globalThis.SearchOpportunities;
const through = "2026-01-10";
const page = {domain:"example.test",path:"/a",impressions:100,clicks:10,position:1.4};
const second = {...page,path:"/b",impressions:900,clicks:18,position:4.2};

test("portfolio and domain use impression-weighted positions and ratio of totals", () => {
  const result = analyze({through,pages:[page, second]});
  assert.equal(result.current.ctr, 28/1000);
  assert.equal(result.current.position, 3.92);
  assert.equal(result.byDomain.length, 1);
  assert.deepEqual(result.byDomain[0].current, result.current);
  assert.equal(result.from, "2025-12-14");
  assert.equal(result.priorThrough, "2025-12-13");
  assert.equal(result.priorFrom, "2025-11-16");
});

test("explicit CTR curve uses nearest rank and excludes uncovered ranks and negative gaps", () => {
  const result = analyze({through,pages:[page,second,{...page,path:"/c",clicks:90}],ctrCurve:[0.3,0.2]});
  assert.equal(result.lost,20);
  assert.equal(result.byDomain[0].opportunities,1);
  assert.deepEqual(result.rows.map(p => p.lost), [20,0,null]);
  assert.equal(result.rows[0].expected,0.3);
  assert.equal(analyze({through,pages:[second],ctrCurve:[0.1]}).lost, null);
});

test("domain selection can restore complete comparison coverage", () => {
  assert.equal(analyze(sample).previous, null);
  const result = analyze({searchConsole:sample},"northwind.example");
  assert.equal(result.rows.length,2);
  assert.equal(result.previous.clicks,325);
  assert.equal(result.current.clicks,330);
  assert.equal(result.lost,834);
  assert.equal(result.domains.length,2);
});

test("no impression data yields no measured rates or estimates", () => {
  const result = analyze({through,pages:[{...page,impressions:0,clicks:0}]});
  assert.equal(result.current.ctr,null);
  assert.equal(result.current.position,null);
  assert.equal(result.lost,null);
});

test("rejects repeated pages, invalid days, impossible metrics and parameter-bearing paths", () => {
  for (const bad of [{through:"2026-02-30"}, {ctrCurve:[2]}, {pages:[page,page]},
    {pages:[{...page,clicks:101}]},{pages:[{...page,path:"/a?user=123"}]},
    {pages:[{...page,previous:{clicks:3,impressions:5}}]}]) {
    assert.throws(() => analyze({through,pages:[page],...bad}));
  }
});
