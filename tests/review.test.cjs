const test = require("node:test");
const assert = require("node:assert/strict");
require("../public/journey.js");
require("../public/opportunities-demo.js");
require("../public/review.js");

const analysis = Journey.analyze(demoOpportunities.sessions, demoOpportunities.stages);
global.document = {createElement: () => ({setAttribute(){}})};
const root = {replaceChildren(button, output){this.button=button; this.output=output;}};

test("local review never requests an unavailable model", async () => {
  let calls = 0;
  global.LanguageModel = {availability: async () => "downloadable", create: () => calls++};
  renderReview(root, analysis);
  await root.button.onclick();
  assert.equal(calls, 0);
  assert.match(root.output.textContent, /not ready/);
});

test("review uses aggregate counts and closes the on-device session", async () => {
  let sent, closed = false;
  global.LanguageModel = {
    availability: async () => "available",
    create: async () => ({
      prompt: async prompt => { sent = prompt; return "Test the payment step."; },
      destroy() { closed = true; }
    })
  };
  renderReview(root, analysis);
  await root.button.onclick();
  assert.equal(closed, true);
  assert.match(sent, /"lead":9/);
  assert.doesNotMatch(sent, /delivery-options|visit-|startedAt|gallery-next|Northwind/);
  assert.match(root.output.textContent, /AI hypothesis/);
});
