// Fictional, reproducible rehearsal. No visitor or customer data.
(() => {
  const steps = ["landing", "product", "add", "cart", "checkout", "payment", "purchase"];
  const sessions = Array.from({length: 120}, (_, i) => {
    const events = [];
    const depth = [7, 5, 4, 3, 2, 2, 2, 1, 5, 4, 2, 1][i % 12];
    for (const [index, type] of steps.slice(0, depth).entries()) {
      events.push({type, t: index * 8000, page: type === "add" ? "product" : type});
    }
    const page = events.at(-1).page;
    const t = events.at(-1).t + 1800;
    if (depth === 5 || i % 12 === 4) {
      const element = depth === 5 ? "delivery-options" : "gallery-next";
      for (const delay of (i % 12 === 1 ? [0, 200, 460] : [0])) {
        events.push({type: "click", page, element, t: t + delay});
      }
      events.push({type: "back", page, t: t + 3600});
    } else if (i % 12 === 5) events.push({type: "back", page, t});
    return {id: "visit-" + (i + 1), consent: true, complete: i % 29 !== 0,
      startedAt: new Date(Date.UTC(2026, 11, 17, 0, 80 * i)).toISOString(),
      market: i % 5 < 3 ? "US" : "DK", device: i % 7 < 4 ? "mobile" : "desktop", events};
  });
  const products = ["Summit flask", "Trail lamp", "Field compass", "Camp mug",
    "Pocket stove", "Day pack", "Ridge bottle", "Trail lamp"].map((model, i) => ({
    brand: i % 3 ? "Range" : "Tundra", model, sku: "SKU-" + (100 + i), stocked: i === 7,
    price: 40 + 5 * i, cost: i === 2 ? null : 18 + 4 * i,
    search: {US: 920 - i * 100, DK: 60 + i * 95}, impressions: 9200 - i * 1000,
    reviews: 12 + i * 9, bestseller: i === 1, lineFit: i !== 4, priceFit: i !== 5,
    engravable: i % 2 === 0
  }));
  globalThis.demoOpportunities = {site: "Northwind Outfitters", sessions, products, markets: {US: 65, DK: 35}};
})();
