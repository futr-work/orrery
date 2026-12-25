const { test } = require("node:test");
const assert = require("node:assert/strict");
require("../public/assortment.js");
const { rank, limits } = globalThis.Assortment;
const markets = { US: 65, DK: 35 };
const product = {
  brand: "Alpine", model: "Classic", sku: "red", stocked: false,
  price: 100, cost: 50, search: { US: 1000, DK: 1000 }, impressions: 10000, reviews: 100,
  bestseller: true, lineFit: true, priceFit: true, engravable: true,
};

test("each score is bounded and backed by individual contributions", () => {
  const [result] = rank([{ ...product, impressions: 20000, cost: 0, reviews: 101 }], markets);
  assert.deepEqual(result.breakdown, limits);
  assert.equal(result.score, 100);
  assert.deepEqual(result.warnings, []);
});

test("reweighting changes order while missing regional demand keeps its weight", () => {
  const a = { ...product, search: { US: 1000 } };
  const b = { ...product, sku: "blue", model: "Plus", search: { US: 100, DK: 1000 } };
  const first = rank([a, b], markets);
  assert.equal(first[0].demand, 650);
  assert.equal(first[0].search.DK, null);
  assert.match(first[0].warnings.join(), /DK search/);
  assert.equal(first[1].demand, 415);
  assert.equal(rank([a, b], { US: 1, DK: 2 })[0].model, "Plus");
});

test("only missing variants contribute to a model, with conservative gross margin", () => {
  const [result] = rank([
    product, { ...product, model: " CLASSIC ", sku: "green", cost: 80 },
    { ...product, sku: "blue", stocked: true, cost: 99 },
    { ...product, model: "Extra", sku: "orange", stocked: true },
  ], markets);
  assert.equal(result.stockedCount, 1);
  assert.deepEqual(result.variants, ["green", "red"]);
  assert.equal(result.margin, 20);
  assert.equal(result.demand, 1000);
  assert.equal(result.breakdown.margin, 2);
  assert.deepEqual(rank([{ ...product, stocked: true }], markets), []);
  assert.equal(rank([product, { ...product, brand: "Other" }], markets).length, 2);
});

test("missing evidence and losses never earn margin points", () => {
  const [result] = rank([{ brand: "A", model: "B", sku: "C", stocked: false }], markets);
  assert.equal(result.score, 0);
  assert.equal(result.margin, null);
  assert.match(result.warnings.join(), /Margin unverified/);
  const [loss] = rank([{ ...product, cost: 125 }], markets);
  assert.equal(loss.margin, -25);
  assert.equal(loss.breakdown.margin, 0);
  assert.match(loss.warnings.join(), /below cost/);
});

test("invalid weights, ambiguous stock and duplicate SKUs fail closed", () => {
  assert.deepEqual(rank([], {}), []);
  for (const weights of [{ US: 0 }, { US: -1, DK: 2 }, { US: "4" }, { US: NaN }, []])
    assert.throws(() => rank([product], weights), /market weights/);
  assert.throws(() => rank([{ ...product, stocked: "false" }], markets), /stocked/);
  assert.throws(() => rank([product, product], markets), /Duplicate SKU/);
});

test("a supplier with 3000 models can be ranked without changing the input", () => {
  const products = Array.from({ length: 3000 }, (_, i) =>
    ({ ...product, sku: String(i), model: "Model " + i, stocked: i % 3 === 0 }));
  assert.equal(rank(products, markets).length, 2000);
  assert.equal(products[0].model, "Model 0");
});
