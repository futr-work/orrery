import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const root = path.resolve(import.meta.dirname, "..");
const html = fs.readFileSync(path.join(root, "public", "index.html"), "utf8");
const appSource = fs.readFileSync(path.join(root, "public", "app.js"), "utf8");

async function test(name, fn) {
  try {
    await fn();
    console.log(`ok - ${name}`);
  } catch (error) {
    console.error(`not ok - ${name}`);
    console.error(error.stack || error.message);
    process.exitCode = 1;
  }
}

class FakeNode {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.dataset = {};
    this.attributes = {};
    this.events = {};
    this.nodeType = tag === "#text" ? 3 : 1;
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.hidden = false;
    this.open = false;
    this.className = "";
    this.classList = {
      values: new Set(),
      add: (...items) => items.forEach((item) => this.classList.values.add(item)),
      remove: (...items) => items.forEach((item) => this.classList.values.delete(item)),
      contains: (item) => this.classList.values.has(item) || this.className.split(/\s+/).includes(item),
      toggle: (item, force) => {
        if (force === false) this.classList.values.delete(item);
        else this.classList.values.add(item);
      },
    };
    this.elements = { mode: { value: "" } };
  }

  append(...items) {
    this.children.push(...items);
    for (const item of items) {
      if (item && item.attributes && Object.prototype.hasOwnProperty.call(item.attributes, "selected") && Object.prototype.hasOwnProperty.call(item.attributes, "value")) {
        this.value = item.attributes.value;
      }
    }
  }

  replaceChildren(...items) {
    this.children = items;
  }

  setAttribute(key, value) {
    this.attributes[key] = String(value);
    if (key === "href") this.href = String(value);
    if (key === "id") this.id = String(value);
  }

  addEventListener(event, handler) {
    this.events[event] = handler;
  }

  cloneNode(deep = false) {
    const clone = new FakeNode(this.tag, this.ownerDocument);
    clone.textContent = this.textContent;
    clone.value = this.value;
    clone.disabled = this.disabled;
    clone.hidden = this.hidden;
    clone.checked = this.checked;
    clone.open = this.open;
    clone.href = this.href;
    clone.className = this.className;
    clone.attributes = { ...this.attributes };
    clone.dataset = { ...this.dataset };
    if (deep) clone.children = this.children.map((child) => child && typeof child.cloneNode === "function" ? child.cloneNode(true) : child);
    return clone;
  }

  querySelector() {
    return new FakeNode("div");
  }

  querySelectorAll() {
    return [];
  }

  reset() {}
  focus() {}
  scrollIntoView() {}
  showModal() {}
  close() {}

  allText() {
    return [
      this.textContent,
      ...this.children.map((child) => (child && typeof child.allText === "function" ? child.allText() : String(child || ""))),
    ].join("");
  }
}

function createDocument() {
  const nodes = new Map();
  return {
    nodes,
    querySelector(selector) {
      if (!nodes.has(selector)) nodes.set(selector, new FakeNode(selector));
      return nodes.get(selector);
    },
    createElement(tag) {
      return new FakeNode(tag);
    },
    createTextNode(text) {
      const node = new FakeNode("#text");
      node.textContent = String(text);
      return node;
    },
  };
}

function loadApp(fetchImpl) {
  const document = createDocument();
  const context = {
    console,
    document,
    fetch: fetchImpl,
    crypto: { randomUUID: () => "uuid-test" },
    URL,
    Intl,
    Date,
    Number,
    String,
    Boolean,
    Array,
    Map,
    Set,
    window: {
      setInterval: () => 1,
      clearInterval: () => {},
      setTimeout: () => 1,
      clearTimeout: () => {},
    },
  };
  context.globalThis = context;
  const source = appSource.replace(/\ninit\(\);\s*$/, "\nglobalThis.__app = { state, els, useScanQuestion, renderScanFinding, loadScanHistory, loadScan, renderScanResult, showWorkspace };\n");
  vm.runInNewContext(source, context, { filename: "public/app.js" });
  context.__app.state.csrfToken = "csrf-test";
  return context.__app;
}

function jsonResponse(payload, ok = true, status = 200) {
  return {
    ok,
    status,
    headers: { get: () => "application/json" },
    async json() { return payload; },
  };
}

function hasId(id) {
  return html.includes(`id="${id}"`) || html.includes(`id='${id}'`);
}

await test("scan UI exposes URL-first form and result regions", () => {
  for (const id of ["scan-form", "scan-url", "scan-button", "cancel-scan", "scan-history", "scan-status-pill", "scan-progress", "scan-result", "crawl-mode-full", "crawl-mode-sample"]) {
    assert.equal(hasId(id), true, `missing #${id}`);
  }
  assert.match(html, /Observed facts/);
});


await test("scan URL field accepts bare domains before API normalization", () => {
  assert.match(html, /<input[^>]+id=["']scan-url["'][^>]+type=["']text["']/s);
  assert.match(html, /<input[^>]+id=["']scan-url["'][^>]+inputmode=["']url["']/s);
});

await test("full-site crawl is default and page cap has no native 20-page ceiling", () => {
  assert.match(html, /id=["']crawl-mode-full["'][^>]+value=["']full["'][^>]+checked/s);
  assert.match(html, /id=["']crawl-mode-sample["'][^>]+value=["']sample["']/s);
  const pageInput = html.match(/<input[^>]+id=["']scan-max-pages["'][^>]*>/s)?.[0] || "";
  assert.match(pageInput, /placeholder=["']No page cap["']/);
  assert.doesNotMatch(pageInput, /max=["']20["']/);
  assert.match(html, /id=["']scan-max-requests["'][^>]+value=["']20000["']/s);
  assert.match(html, /id=["']scan-max-seconds["'][^>]+value=["']3600["']/s);
});

await test("using a scan question creates or reuses a project without starting a mission", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/projects") {
      return jsonResponse({ id: "proj_new", brand: "Acme", domain: "acme.example", scenario: "software" });
    }
    if (url === "/api/projects/proj_new/recommendations") {
      return jsonResponse({ project_id: "proj_new", domain: "acme.example", status: "scan_needed", investigations: [], actions: [] });
    }
    throw new Error(`unexpected request ${url}`);
  });
  app.state.activeScan = {
    id: "scan_1",
    url: "https://acme.example/",
    project_hint: { brand: "Acme", domain: "acme.example", scenario: "software" },
  };
  app.state.capabilities = { openai_configured: true, live_available: true };

  await app.useScanQuestion({ question: "How does Acme help buyers?", evidence_urls: ["https://acme.example/"] });

  assert.deepEqual(calls.map((call) => `${call.method} ${call.url}`), ["POST /api/projects", "GET /api/projects/proj_new/recommendations"]);
  assert.equal(calls[0].body.brand, "Acme");
  assert.equal(app.els.missionIntent.value, "How does Acme help buyers?", app.els.toast.textContent || "mission intent was not filled");
  assert.equal(app.els.missionForm.elements.mode.value, "live");
  assert.equal(app.state.activeProjectId, "proj_new");
  assert.equal(calls.some((call) => call.url === "/api/missions"), false);

  calls.length = 0;
  app.state.activeScan = {
    id: "scan_2",
    url: "https://www.acme.example/new",
    project_hint: { brand: "Acme", domain: "www.acme.example", scenario: "software" },
  };
  await app.useScanQuestion({ question: "What proof does Acme show?", evidence_urls: ["https://acme.example/"] });

  assert.equal(calls.some((call) => call.url === "/api/missions"), false);
  assert.equal(calls.every((call) => call.method === "GET" && /recommendations$/.test(call.url)), true);
  assert.equal(app.els.missionIntent.value, "What proof does Acme show?");
  assert.equal(app.state.activeProjectId, "proj_new");
});

await test("loading cached scan history reads without creating scans or missions", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET" });
    assert.equal(options.method || "GET", "GET");
    assert.match(url, /^\/api\/site-scans/);
    return jsonResponse([{ id: "scan_saved", url: "https://example.com/", status: "completed" }]);
  });

  await app.loadScanHistory("https://example.com/");

  assert.deepEqual(calls.map((call) => `${call.method} ${call.url}`), ["GET /api/site-scans?url=https%3A%2F%2Fexample.com%2F"]);
  assert.equal(app.state.scans[0].id, "scan_saved");
  assert.equal(calls.some((call) => call.method === "POST"), false);
});

await test("rendered scan evidence is inserted as text rather than HTML", () => {
  const app = loadApp(async () => jsonResponse({}));
  const node = app.renderScanFinding({
    category: "content",
    severity: "medium",
    title: "Unsafe evidence <script>alert(1)</script>",
    summary: "Observed <img src=x onerror=alert(1)>",
    evidence: [{ field: "title", url: "https://example.com/?x=<bad>", observed: "<svg onload=alert(1)>" }],
    proposed_action: "Keep text safe <b>here</b>",
    verification_plan: "Review rendered text.",
    impact_status: "unmeasured",
  });

  const renderedText = node.allText();
  assert.match(renderedText, /<svg onload=alert\(1\)>/);
  assert.equal(node.children.some((child) => child && child.tag === "script"), false);
  assert.equal("innerHTML" in node, false);
});
