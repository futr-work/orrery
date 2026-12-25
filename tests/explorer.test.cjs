const {test} = require("node:test");
const assert = require("node:assert/strict");
require("../public/explorer.js");
require("../public/opportunities-demo.js");
const {analyze} = Explorer;
test("top ten, competition gaps and distinct active sources",()=>{
  const report=analyze(demoOpportunities);
  assert.equal(report.top10,6);
  assert.equal(report.gaps.length,5);
  assert.equal(report.live,3);
  assert.equal(report.referring,2);
  assert.equal(report.rows[0].delta,3);
  assert.deepEqual(report.rows[0].competitors,demoOpportunities.keywords[0].competitors);
  assert.ok(!JSON.stringify(report).includes("visit-"));
});
test("unknown comparison and prior outside range are distinct",()=>{
  const report=analyze({keywords:[{query:"a",position:5,previous:0},{query:"b",position:11}]});
  assert.equal(report.rows[0].delta,null);
  assert.equal(report.competitors.length,0);
  assert.equal(report.gaps.length,0);
});
test("reject duplicate observations, invalid ranks and sensitive link parameters",()=>{
  const k={query:"a",position:5};
  assert.throws(()=>analyze({keywords:[k,k]}));
  assert.throws(()=>analyze({keywords:[{...k,position:-1}]}));
  assert.throws(()=>analyze({backlinks:[{from:"https://example.org/?q=1",to:"/",status:"new"}]}));
});
