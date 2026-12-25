(() => {
  "use strict";

  // Explicit merchandising assumptions, independent of the other products in the import.
  const limits = Object.freeze({
    search: 35, impressions: 15, reviews: 5, bestseller: 5,
    lineFit: 15, priceFit: 10, engravable: 10, margin: 5,
  });
  const valid = value => Number.isFinite(value) && value >= 0;
  const round = value => Math.round(value * 10) / 10;
  const identity = value => value.trim().toLowerCase();

  function rank(products, markets) {
    if (!Array.isArray(products)) throw new TypeError("Expected a product list.");
    if (!products.length) return [];
    if (!markets || typeof markets !== "object" || Array.isArray(markets))
      throw new TypeError("Expected market weights.");
    const weights = Object.entries(markets);
    const total = weights.reduce((sum, [, weight]) => sum + weight, 0);
    if (!valid(total) || total === 0 || weights.some(([name, weight]) => !name.trim() || !valid(weight)))
      throw new TypeError("Use nonnegative market weights with a positive total.");

    const groups = new Map();
    const seen = new Set();
    for (const row of products) {
      if (typeof row?.stocked !== "boolean" ||
          [row.brand, row.model, row.sku].some(value => typeof value !== "string" || !value.trim()))
        throw new TypeError("Each product needs brand, model, SKU and a boolean stocked flag.");
      const brand = identity(row.brand);
      const key = JSON.stringify([brand, identity(row.model)]);
      const skuKey = JSON.stringify([brand, identity(row.sku)]);
      if (seen.has(skuKey)) throw new TypeError("Duplicate SKU for the same brand.");
      seen.add(skuKey);
      if (!groups.has(key)) groups.set(key, { stockedCount: 0, missing: [] });
      const group = groups.get(key);
      if (row.stocked) group.stockedCount++;
      else group.missing.push(row);
    }

    const results = [];
    for (const { missing, stockedCount } of groups.values()) {
      if (!missing.length) continue;
      const warnings = [];
      // Sibling variants often repeat the same model-level observations. Never add them.
      function peak(read, label) {
        let best = null;
        for (const row of missing) {
          const value = read(row);
          if (valid(value)) best = Math.max(best ?? 0, value);
        }
        if (best === null) warnings.push("Missing " + label);
        return best;
      }
      const search = Object.fromEntries(weights.filter(([, weight]) => weight > 0)
        .map(([market]) => [market, peak(row => row.search?.[market], market + " search volume")]));
      // Uncovered markets keep their weight. Removing them would inflate measured demand.
      const demand = Object.entries(search).reduce((sum, [market, volume]) =>
        sum + (volume ?? 0) * (markets[market] / total), 0);
      const impressions = peak(row => row.impressions, "Search Console impressions");
      const reviews = peak(row => row.reviews, "brand reviews");
      let margin = Infinity;
      for (const { price, cost } of missing) {
        if (!valid(price) || !price || !valid(cost) || !Number.isFinite(100 * (1 - cost / price))) {
          margin = null;
          warnings.push("Missing price or cost. Margin unverified.");
          break;
        }
        margin = Math.min(margin, 100 * (1 - cost / price));
      }
      if (margin !== null && margin < 0) warnings.push("At least one variant would sell below cost.");
      const breakdown = {
        search: round(limits.search * Math.min(1, demand / 1000)),
        impressions: round(limits.impressions * Math.min(1, (impressions ?? 0) / 10000)),
        reviews: round(limits.reviews * Math.min(1, (reviews ?? 0) / 100)),
        margin: round(limits.margin * Math.min(1, Math.max(0, margin ?? 0) / 50)),
      };
      for (const field of ["bestseller", "lineFit", "priceFit", "engravable"]) {
        if (!missing.some(row => typeof row[field] === "boolean")) warnings.push("Missing " + field);
        breakdown[field] = missing.some(row => row[field] === true) ? limits[field] : 0;
      }
      results.push({
        brand: missing[0].brand.trim(), model: missing[0].model.trim(), stockedCount,
        variants: missing.map(row => row.sku.trim()).sort(), search, demand: round(demand),
        impressions, reviews, margin: margin === null ? null : round(margin),
        engravable: breakdown.engravable > 0, warnings, breakdown,
        score: Math.round(Object.values(breakdown).reduce((sum, points) => sum + points, 0)),
      });
    }
    return results.sort((a, b) => b.score - a.score || b.demand - a.demand ||
      a.brand.localeCompare(b.brand) || a.model.localeCompare(b.model));
  }

  globalThis.Assortment = Object.freeze({ rank, limits });
})();
