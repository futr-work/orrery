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
  constructor(tag = "div", ownerDocument = null) {
    this.tag = tag;
    this.ownerDocument = ownerDocument;
    this.children = [];
    this.dataset = {};
    this.attributes = {};
    this.events = {};
    this.nodeType = tag === "#text" ? 3 : 1;
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.open = false;
    this.href = "";
    this.id = "";
    this.className = "";
    this.classList = {
      values: new Set(),
      add: (...items) => items.forEach((item) => this.classList.values.add(item)),
      remove: (...items) => items.forEach((item) => this.classList.values.delete(item)),
      contains: (item) => this.classList.values.has(item) || this.className.split(/\s+/).includes(item),
      toggle: (item, force) => {
        const enabled = force === undefined ? !this.classList.values.has(item) : Boolean(force);
        if (enabled) this.classList.values.add(item);
        else this.classList.values.delete(item);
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
  replaceChildren(...items) { this.children = items; this.textContent = ""; }
  addEventListener(event, handler) { this.events[event] = handler; }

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
  reset() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  scrollIntoView() {}

  setAttribute(key, value) {
    this.attributes[key] = String(value);
    if (key === "href") this.href = String(value);
    if (key === "id") this.id = String(value);
    if (key === "role" && this.ownerDocument) this.ownerDocument.roleNodes.add(this);
  }

  getAttribute(key) { return this.attributes[key] ?? null; }
  removeAttribute(key) { delete this.attributes[key]; }

  focus() {
    if (this.ownerDocument) this.ownerDocument.activeElement = this;
  }

  querySelector(selector) {
    return this.ownerDocument ? this.ownerDocument.querySelector(`${this.selector || this.tag} ${selector}`) : new FakeNode(selector);
  }

  querySelectorAll(selector) {
    return this.ownerDocument ? this.ownerDocument.querySelectorAll(`${this.selector || this.tag} ${selector}`) : [];
  }

  allText() {
    return [
      this.textContent,
      ...this.children.map((child) => (child && typeof child.allText === "function" ? child.allText() : String(child || ""))),
    ].join("");
  }
}

function createDocument() {
  const document = {
    nodes: new Map(),
    roleNodes: new Set(),
    activeElement: null,
    querySelector(selector) {
      if (!this.nodes.has(selector)) {
        const node = new FakeNode(selector, this);
        node.selector = selector;
        if (selector.startsWith("#") && !selector.includes(" ")) {
          node.id = selector.slice(1);
          node.attributes.id = node.id;
        }
        this.nodes.set(selector, node);
      }
      return this.nodes.get(selector);
    },
    querySelectorAll(selector) {
      if (selector === '[role="alert"], [role=alert]') return [...this.roleNodes];
      return [...this.nodes.entries()].filter(([key]) => key === selector).map(([, node]) => node);
    },
    createElement(tag) { return new FakeNode(tag, this); },
    createTextNode(text) {
      const node = new FakeNode("#text", this);
      node.textContent = String(text);
      return node;
    },
  };
  for (const id of [
    "skip-link", "workspace-nav", "nav-website", "nav-answers", "nav-reports",
    "view-website", "view-answers", "view-reports",
    "scan-form", "scan-url", "scan-button", "scan-progress", "scan-result", "scan-history", "scan-status-pill",
    "mission-form", "mission-intent", "launch-button", "mission-list", "project-list", "result-summary", "source-list",
    "health-pill", "capability-pill", "configure-openai", "live-mode-option", "mode-label", "research-mode-help", "start-mode-note", "scan-mode-note",
    "project-form", "project-name", "project-brand", "project-domain", "project-scenario", "project-select", "reports-project-select", "brand-setup", "edit-brand", "cancel-brand-edit", "save-brand",
    "try-example", "use-my-brand", "use-sample-question", "recommendations-panel", "live-setup-help", "connect-openai-inline", "selected-brand-label", "cancel-button", "inspection-panel",
    "decision-form", "decision-status", "decision-note", "forge-form", "forge-finding", "forge-candidate", "forge-result",
    "export-markdown", "export-json", "task-map", "answer-list", "finding-list", "run-details", "inspector", "evidence-grid", "passage-test",
    "crawl-mode-full", "crawl-mode-sample", "scan-max-pages", "scan-max-requests", "scan-max-seconds", "max-calls", "max-seconds", "max-cost", "toast",
  ]) document.querySelector(`#${id}`);
  document.querySelector(".app-shell");
  document.querySelector(".inspector");
  document.querySelector(".evidence-grid");
  document.querySelector(".findings-panel");
  document.querySelector("#live-mode-option input");
  document.querySelector("#decision-form button");
  document.querySelector("#forge-form button");
  document.querySelector("#view-website h2");
  document.querySelector("#view-answers h2");
  document.querySelector("#view-reports h2");
  document.querySelector("#skip-link").setAttribute("href", "#scan-title");
  document.querySelector("[data-error-for='scan-url']").setAttribute("role", "alert");
  document.querySelector("[data-error-for='mission-intent']").setAttribute("role", "alert");
  document.querySelector("#crawl-mode-full").checked = true;
  document.querySelector("#crawl-mode-sample").checked = false;
  document.querySelector("#scan-max-pages").value = "";
  document.querySelector("#scan-max-requests").value = "20000";
  document.querySelector("#scan-max-seconds").value = "3600";
  document.querySelector("#max-calls").value = "8";
  document.querySelector("#max-seconds").value = "120";
  document.querySelector("#max-cost").value = "0.50";
  return document;
}

function jsonResponse(payload, ok = true, status = 200) {
  return { ok, status, headers: { get: () => "application/json" }, async json() { return payload; } };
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
    window: { setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {} },
  };
  context.globalThis = context;
  const expose = `\nglobalThis.__app = {\n    state, els, api,\n    showWorkspace: typeof showWorkspace === "undefined" ? undefined : showWorkspace,\n    handleScanSubmit: typeof handleScanSubmit === "undefined" ? undefined : handleScanSubmit,\n    handleMissionSubmit: typeof handleMissionSubmit === "undefined" ? undefined : handleMissionSubmit,\n    useScanQuestion: typeof useScanQuestion === "undefined" ? undefined : useScanQuestion,\n    loadScan: typeof loadScan === "undefined" ? undefined : loadScan,\n    loadMission: typeof loadMission === "undefined" ? undefined : loadMission,\n    renderScanResult: typeof renderScanResult === "undefined" ? undefined : renderScanResult,\n    renderMission: typeof renderMission === "undefined" ? undefined : renderMission,\n    renderSources: typeof renderSources === "undefined" ? undefined : renderSources,\n    renderProjects: typeof renderProjects === "undefined" ? undefined : renderProjects,\n    setActiveProject: typeof setActiveProject === "undefined" ? undefined : setActiveProject,\n    renderCapabilities: typeof renderCapabilities === "undefined" ? undefined : renderCapabilities,\n    renderScanFinding: typeof renderScanFinding === "undefined" ? undefined : renderScanFinding,\n    inspectAnswer: typeof inspectAnswer === "undefined" ? undefined : inspectAnswer,\n    inspectSource: typeof inspectSource === "undefined" ? undefined : inspectSource,\n    inspectFinding: typeof inspectFinding === "undefined" ? undefined : inspectFinding,\n    preparePassageTest: typeof preparePassageTest === "undefined" ? undefined : preparePassageTest,\n    applyCrawlModeDefaults: typeof applyCrawlModeDefaults === "undefined" ? undefined : applyCrawlModeDefaults,\n    loadRecommendationsForActiveProject: typeof loadRecommendationsForActiveProject === "undefined" ? undefined : loadRecommendationsForActiveProject,\n    renderRecommendations: typeof renderRecommendations === "undefined" ? undefined : renderRecommendations,\n    selectRecommendation: typeof selectRecommendation === "undefined" ? undefined : selectRecommendation,\n    sampleQuestion: typeof sampleQuestion === "undefined" ? undefined : sampleQuestion,\n    bindEvents: typeof bindEvents === "undefined" ? undefined : bindEvents\n  };\n`;
  vm.runInNewContext(appSource.replace(/\ninit\(\);\s*$/, expose + "\nglobalThis.__app.renderScanHistory = renderScanHistory; globalThis.__app.renderMissionList = renderMissionList;"), context, { filename: "public/app.js" });
  context.__app.state.csrfToken = "csrf-test";
  context.__app.document = document;
  return context.__app;
}

function requireFunction(app, name) {
  assert.equal(typeof app[name], "function", `${name} must be exposed by public/app.js`);
}

function currentCalls(calls) {
  return calls.map((call) => `${call.method} ${call.url}`);
}

function descendants(node) {
  return node.children.flatMap((child) => child && child.nodeType === 1 ? [child, ...descendants(child)] : []);
}


function installModeRadios(app, initialValue = "") {
  const radios = ["sandbox", "live"].map((value) => ({ value, checked: value === initialValue, name: "mode" }));
  Object.defineProperty(app.els.missionForm.elements, "mode", {
    configurable: true,
    get() {
      return {
        get value() {
          const selected = radios.find((radio) => radio.checked);
          return selected ? selected.value : "";
        },
        set value(next) {
          for (const radio of radios) radio.checked = radio.value === next;
        },
      };
    },
  });
  app.els.missionForm.querySelectorAll = (selector) => selector === 'input[name="mode"]' ? radios : [];
  return radios;
}

await test("dashboard exposes one visible main view and aria-current nav state", () => {
  assert.match(html, /id=["']workspace-nav["']/);
  for (const id of ["nav-website", "nav-answers", "nav-reports", "view-website", "view-answers", "view-reports"]) {
    assert.match(html, new RegExp(`id=["']${id}["']`), `missing #${id}`);
  }
  const app = loadApp(async () => jsonResponse({}));
  requireFunction(app, "showWorkspace");

  app.showWorkspace("website");
  assert.equal(app.document.querySelector("#view-website").hidden, false);
  assert.equal(app.document.querySelector("#view-answers").hidden, true);
  assert.equal(app.document.querySelector("#view-reports").hidden, true);
  assert.equal(app.document.querySelector("#nav-website").getAttribute("aria-current"), "page");

  app.showWorkspace("answers", { focus: true });
  assert.equal(app.document.querySelector("#view-website").hidden, true);
  assert.equal(app.document.querySelector("#view-answers").hidden, false);
  assert.equal(app.document.querySelector("#nav-answers").getAttribute("aria-current"), "page");
  assert.ok([app.document.querySelector("#view-answers h2"), app.document.querySelector("#answers-title")].includes(app.document.activeElement));
});


await test("full-site scan submit sends uncapped default payload", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    return jsonResponse({ id: "scan_full", status: "queued", crawl_mode: "full", coverage: { complete: false } });
  });
  requireFunction(app, "handleScanSubmit");
  app.els.scanUrl.value = "quoteotter.com";
  app.els.crawlModeFull.checked = true;
  app.els.crawlModeSample.checked = false;
  app.document.querySelector("#scan-max-pages").value = "";
  app.document.querySelector("#scan-max-requests").value = "20000";
  app.document.querySelector("#scan-max-seconds").value = "3600";

  await app.handleScanSubmit({ preventDefault() {} });

  assert.equal(calls[0].url, "/api/site-scans");
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[0].body.crawl_mode, "full");
  assert.equal(calls[0].body.max_pages, null);
  assert.equal(calls[0].body.max_requests, 20000);
  assert.equal(calls[0].body.max_seconds, 3600);
});

await test("full-site scan accepts explicit 100 page cap", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    return jsonResponse({ id: "scan_cap", status: "queued", crawl_mode: "full", coverage: { complete: false } });
  });
  app.els.scanUrl.value = "quoteotter.com";
  app.els.crawlModeFull.checked = true;
  app.els.crawlModeSample.checked = false;
  app.document.querySelector("#scan-max-pages").value = "100";

  await app.handleScanSubmit({ preventDefault() {} });

  assert.equal(calls[0].body.crawl_mode, "full");
  assert.equal(calls[0].body.max_pages, 100);
});

await test("sample crawl mode applies legacy defaults", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    return jsonResponse({ id: "scan_sample", status: "queued", crawl_mode: "sample" });
  });
  app.els.scanUrl.value = "quoteotter.com";
  requireFunction(app, "applyCrawlModeDefaults");
  app.els.crawlModeFull.checked = false;
  app.els.crawlModeSample.checked = true;
  app.applyCrawlModeDefaults();

  await app.handleScanSubmit({ preventDefault() {} });

  assert.equal(calls[0].body.crawl_mode, "sample");
  assert.equal(calls[0].body.max_pages, 10);
  assert.equal(calls[0].body.max_requests, 24);
  assert.equal(calls[0].body.max_seconds, 60);
});

await test("website check is the initial no-key workspace", () => {
  const app = loadApp(async () => jsonResponse({}));
  requireFunction(app, "showWorkspace");
  app.state.capabilities = { openai_configured: false, live_available: false };
  app.showWorkspace("website");
  assert.equal(app.document.querySelector("#view-website").hidden, false);
  assert.equal(app.document.querySelector("#scan-button").disabled, false);
  assert.equal(app.document.querySelector("#configure-openai").hidden, true);
});

await test("scan question handoff opens AI answers without posting a mission", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/projects") return jsonResponse({ id: "proj_scan", brand: "Acme", domain: "acme.example", scenario: "software" });
    throw new Error(`unexpected request ${url}`);
  });
  requireFunction(app, "showWorkspace");
  app.state.activeScan = { id: "scan_1", url: "https://acme.example/", project_hint: { brand: "Acme", domain: "acme.example", scenario: "software" } };
  app.state.capabilities = { openai_configured: true, live_available: true };

  await app.useScanQuestion({ question: "What purpose does Acme serve?", evidence_urls: ["https://acme.example/"] });

  assert.equal(app.document.querySelector("#view-answers").hidden, false);
  assert.equal(app.els.missionIntent.value, "What purpose does Acme serve?");
  assert.equal(calls.some((call) => call.url === "/api/missions"), false);
});


await test("scan question handoff updates launch button after mode changes", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/projects") return jsonResponse({ id: "proj_mode", brand: "Acme", domain: "acme.example", scenario: "software" });
    if (url === "/api/missions") return jsonResponse({ id: "mission_unexpected" });
    return jsonResponse([]);
  });
  app.state.activeScan = { id: "scan_mode", url: "https://acme.example/", project_hint: { brand: "Acme", domain: "acme.example", scenario: "software" } };
  app.state.capabilities = { openai_configured: true, live_available: true };
  installModeRadios(app, "");

  await app.useScanQuestion({ question: "What purpose does Acme serve?", evidence_urls: ["https://acme.example/"] });

  assert.equal(app.els.missionForm.elements.mode.value, "live");
  assert.equal(app.els.launchButton.disabled, false);
  assert.equal(calls.some((call) => call.url === "/api/missions"), false);

  app.state.activeScan = { id: "scan_mode_2", url: "https://acme.example/next", project_hint: { brand: "Acme", domain: "acme.example", scenario: "software" } };
  app.state.capabilities = { openai_configured: false, live_available: false };
  installModeRadios(app, "sandbox");
  app.els.launchButton.disabled = false;
  calls.length = 0;

  await app.useScanQuestion({ question: "What proof does Acme show?", evidence_urls: ["https://acme.example/"] });

  assert.equal(app.els.missionForm.elements.mode.value, "");
  assert.equal(app.els.launchButton.disabled, true);
  assert.equal(calls.some((call) => call.url === "/api/missions"), false);
});

await test("no-key scan question cannot submit as implicit demo", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/projects") return jsonResponse({ id: "proj_no_key", brand: "Acme", domain: "acme.example", scenario: "software" });
    if (url === "/api/missions") return jsonResponse({ id: "mission_bad" });
    return jsonResponse([]);
  });
  app.state.activeScan = { id: "scan_1", url: "https://acme.example/", project_hint: { brand: "Acme", domain: "acme.example", scenario: "software" } };
  app.state.capabilities = { openai_configured: false, live_available: false };

  await app.useScanQuestion({ question: "What purpose does Acme serve?", evidence_urls: ["https://acme.example/"] });
  assert.notEqual(app.els.missionForm.elements.mode.value, "sandbox");
  await app.handleMissionSubmit({ preventDefault() {} });

  assert.equal(calls.some((call) => call.url === "/api/missions"), false);
  assert.match(app.document.querySelector("[data-error-for='mission-intent']").textContent, /connect openai|choose demo|demo choice/i);
});

await test("explicit demo choice can still post a sandbox mission", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/missions") return jsonResponse({ id: "mission_demo", project_id: "proj_demo", intent: "Demo question", mode: "sandbox", status: "queued" });
    return jsonResponse([]);
  });
  app.state.projects = [{ id: "proj_demo", brand: "Acme", domain: "acme.example", scenario: "software" }];
  app.state.activeProjectId = "proj_demo";
  app.state.missionsByProject.set("proj_demo", []);
  app.els.missionIntent.value = "Demo question";
  app.els.missionForm.elements.mode.value = "sandbox";

  await app.handleMissionSubmit({ preventDefault() {} });

  assert.deepEqual(currentCalls(calls), ["POST /api/missions"]);
  assert.equal(calls[0].body.mode, "sandbox");
});

await test("opening cached scan navigates to Website via GET only", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET" });
    assert.equal(options.method || "GET", "GET");
    assert.match(url, /^\/api\/site-scans\/scan_saved/);
    return jsonResponse({ id: "scan_saved", url: "https://example.com/", status: "completed", pages: [], findings: [], buyer_questions: [] });
  });
  requireFunction(app, "showWorkspace");

  let scrolled = false;
  app.els.scanResult.scrollIntoView = () => { scrolled = true; };
  await app.loadScan("scan_saved", { showView: true });

  assert.deepEqual(currentCalls(calls), ["GET /api/site-scans/scan_saved"]);
  assert.equal(app.document.querySelector("#view-website").hidden, false);
  assert.equal(app.document.activeElement, app.els.scanResult);
  assert.equal(app.els.scanResult.getAttribute("tabindex"), "-1");
  assert.equal(scrolled, true);
});

await test("saved report cards expose captured pages and a direct internal human report", () => {
  const app = loadApp(() => { throw new Error("Rendering history must not start requests"); });
  app.state.scans = [{ id: "saved/id", url: "https://birthverse.example/", status: "completed", crawl_mode: "full", coverage: { complete: true, checked: 438, remaining: 0 }, pages: [], created_at: "2026-10-19T17:31:00Z" }];
  app.renderScanHistory();
  assert.match(app.els.scanHistory.allText(), /438 pages checked/);
  assert.match(app.els.scanHistory.allText(), /View findings/);
  assert.match(app.els.scanHistory.allText(), /Read report/);
  const link = descendants(app.els.scanHistory).find(node => node.tag === "a");
  assert.equal(link.href, "/api/site-scans/saved%2Fid/export?format=html");
  assert.equal(link.getAttribute("target"), "_blank");
  assert.match(link.getAttribute("rel"), /noreferrer/);
  assert.ok(!link.href.includes("birthverse.example"), "Read report must not navigate to the scanned website");
});

await test("active saved scans offer progress without presenting a finished report", () => {
  const app = loadApp(() => { throw new Error("Rendering must not make requests"); });
  app.state.scans = [{ id: "running", url: "https://example.com/", status: "running", pages: [], progress: { pages_scanned: 8 } }];
  app.renderScanHistory();
  assert.match(app.els.scanHistory.allText(), /View progress/);
  assert.equal(descendants(app.els.scanHistory).filter(node => node.tag === "a").length, 0);
});

await test("failed saved report opening shows a visible error and leaves the card usable", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET" });
    return jsonResponse({ error: "Report is temporarily unavailable" }, false, 503);
  });
  app.state.scans = [{ id: "saved", url: "https://example.com/", status: "completed", pages: [] }];
  app.renderScanHistory();
  const button = descendants(app.els.scanHistory).find(node => node.tag === "button");
  await button.events.click({ currentTarget: button });
  assert.deepEqual(currentCalls(calls), ["GET /api/site-scans/saved"]);
  assert.match(app.els.toast.textContent, /Could not open the saved scan: Report is temporarily unavailable/);
  assert.equal(button.disabled, false);
  assert.equal(button.getAttribute("aria-busy"), null);
  assert.equal(app.state.activeScan, null);
});

await test("empty AI research explains that website reports remain available", () => {
  const app = loadApp(() => { throw new Error("No automatic research"); });
  app.state.projects = [{ id: "birthverse", name: "BirthVerse", brand: "BirthVerse" }];
  app.state.activeProjectId = "birthverse";
  app.renderMissionList();
  assert.match(app.els.missionList.allText(), /No AI answer research saved for BirthVerse/);
  assert.match(app.els.missionList.allText(), /website.*reports.*above/i);
  assert.doesNotMatch(app.els.missionList.allText(), /No missions/);
});

await test("saved scan report shows native analysis scope and readable export", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.renderScanResult({
    id: "scan/escaped", url: "https://example.com/", status: "completed", pages: [], findings: [],
    recommendations: {
      actions: [{ id: "review", title: "Review the guide", proposed_action: "Check the captured guide." }],
      analysis_depth: {
        version: 1,
        metadata: { status: "checked", pages: 8 },
        navigation: { status: "complete", pages: 8, reachable: 6, disconnected: 2, reason: "Links were evaluated from saved pages." },
        content: { status: "reviewed", pages: 5, reason: "Three pages lack captured body evidence." },
        not_run: ["JavaScript rendering and calculator functionality", "Google indexing and search traffic", "Live answer-engine visibility"],
      },
    },
  });
  const nodes = descendants(app.els.scanResult);
  const section = nodes.find((node) => node.className.includes("scan-analysis-depth"));
  assert.ok(section, "analysis scope must be a visible report section");
  assert.equal(section.tag, "section");
  assert.match(section.allText(), /What Orrery checked/);
  assert.match(section.allText(), /8 pages checked for metadata/);
  assert.match(section.allText(), /Complete saved link graph/);
  assert.match(section.allText(), /6 reachable · 2 disconnected/);
  assert.match(section.allText(), /5 pages reviewed/);
  assert.match(section.allText(), /Three pages lack captured body evidence/);
  assert.match(section.allText(), /Not runJavaScript rendering and calculator functionalityGoogle indexing and search trafficLive answer-engine visibility/);
  assert.match(section.allText(), /does not fetch the website or run live tests/);
  assert.equal(descendants(section).filter((node) => node.className.split(/\s+/).includes("good")).length, 0);
  assert.match(app.els.scanResult.allText(), /1 recommended action/);
  assert.doesNotMatch(app.els.scanResult.allText(), /improvements found/);
  const readable = nodes.find((node) => node.tag === "a" && node.textContent === "Readable report");
  assert.equal(readable.href, "/api/site-scans/scan%2Fescaped/export?format=html");
  assert.equal(readable.getAttribute("target"), "_blank");
  assert.equal(readable.getAttribute("rel"), "noreferrer");
  for (const format of ["markdown", "json"]) assert.ok(nodes.some((node) => node.href === `/api/site-scans/scan%2Fescaped/export?format=${format}`));
});

await test("unknown and incomplete analysis never become clean checks", () => {
  const app = loadApp(async () => jsonResponse({}));
  const scan = { id: "unknown", status: "completed", crawl_mode: "full", coverage: { complete: true }, pages: [], findings: [] };
  app.renderScanResult(scan);
  let section = descendants(app.els.scanResult).find((node) => node.className.includes("scan-analysis-depth"));
  assert.equal(descendants(section).filter((node) => node.className === "mini-pill muted" && node.textContent === "Unknown").length, 3);
  assert.match(section.allText(), /unknown reachable · unknown disconnected/);
  assert.doesNotMatch(section.allText(), /0 reachable|0 disconnected|No issues/);
  assert.match(app.els.scanResult.allText(), /No issues flagged by the checks performed on the saved public HTML/);
  assert.match(app.els.scanResult.allText(), /Unknown and untested areas remain outside this result/);
  scan.recommendations = { analysis_depth: {
    metadata: { status: "checked", pages: 4 },
    navigation: { status: "incomplete", pages: 4, reachable: null, disconnected: null, reason: "Saved links do not cover all crawled pages." },
    content: { status: "unknown", pages: 0, reason: "Only metadata is saved." },
  } };
  app.renderScanResult(scan);
  section = descendants(app.els.scanResult).find((node) => node.className.includes("scan-analysis-depth"));
  assert.match(section.allText(), /Incomplete/);
  assert.match(section.allText(), /Saved links do not cover all crawled pages/);
  assert.match(section.allText(), /Only metadata is saved/);
  assert.doesNotMatch(section.allText(), /Complete saved link graph|0 pages reviewed/);
  assert.ok(descendants(section).every((node) => !node.className.split(/\s+/).includes("good")));
});

await test("refresh analysis reloads saved crawl through one GET", async () => {
  const calls = [];
  const updated = { id: "saved", status: "completed", pages: [], findings: [], recommendations: { analysis_depth: { metadata: { status: "checked", pages: 3 } } } };
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET" });
    return jsonResponse(updated);
  });
  const original = { id: "saved", status: "completed", pages: [], findings: [] };
  app.state.activeScan = original;
  app.state.scans = [original];
  app.renderScanResult(original);
  const button = descendants(app.els.scanResult).find((node) => node.id === "refresh-scan-analysis");
  assert.ok(button);
  await button.events.click({ currentTarget: button });
  assert.deepEqual(currentCalls(calls), ["GET /api/site-scans/saved"]);
  assert.equal(app.state.activeScan, updated);
  assert.equal(app.state.scans.length, 1);
  assert.match(app.els.scanResult.allText(), /3 pages checked for metadata/);
  assert.equal(app.document.querySelector("#view-website").hidden, false);
});

await test("failed analysis refresh preserves report and history", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET" });
    return jsonResponse({ error: "Saved scan unavailable" }, false, 503);
  });
  const scan = { id: "saved", status: "completed", pages: [], findings: [] };
  app.state.activeScan = scan;
  app.state.scans = [scan];
  app.renderScanResult(scan);
  const previousReport = app.els.scanResult.allText();
  const previousHistory = app.state.scans;
  const button = descendants(app.els.scanResult).find((node) => node.id === "refresh-scan-analysis");
  await button.events.click({ currentTarget: button });
  assert.deepEqual(currentCalls(calls), ["GET /api/site-scans/saved"]);
  assert.equal(app.state.activeScan, scan);
  assert.equal(app.state.scans, previousHistory);
  assert.equal(app.els.scanResult.allText(), previousReport);
  assert.equal(button.disabled, false);
  assert.equal(button.textContent, "Refresh analysis");
  assert.match(app.els.toast.textContent, /Analysis refresh failed: Saved scan unavailable.*saved report is still shown/);
});

await test("opening saved mission navigates to AI answers via GET only", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET" });
    assert.equal(options.method || "GET", "GET");
    assert.match(url, /^\/api\/missions\/mission_saved/);
    return jsonResponse({ id: "mission_saved", project_id: "proj_1", intent: "Saved question", mode: "live", status: "completed", answers: [], sources: [], findings: [] });
  });
  requireFunction(app, "showWorkspace");

  await app.loadMission("mission_saved");

  assert.deepEqual(currentCalls(calls), ["GET /api/missions/mission_saved"]);
  assert.equal(app.document.querySelector("#view-answers").hidden, false);
});

await test("inline input errors persist near forms", async () => {
  const app = loadApp(async () => jsonResponse({}));
  app.state.projects = [];
  app.els.missionIntent.value = "";
  app.els.missionForm.elements.mode.value = "";

  await app.handleMissionSubmit({ preventDefault() {} });

  const alerts = [...app.document.roleNodes].map((node) => node.textContent).filter(Boolean).join("\n");
  assert.match(alerts, /project|question|demo|openai/i);
  assert.match(app.document.querySelector("#mission-intent").getAttribute("aria-describedby") || "", /error/i);
});

await test("page-limit partial scan reads as a finished sample, not an error", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.renderScanResult({
    id: "scan_partial",
    url: "https://example.com/",
    status: "partial",
    stopping_reason: "page_limit",
    progress: { pages_scanned: 10, requests: 12, elapsed_seconds: 3 },
    limits: { max_pages: 10, max_requests: 24, max_seconds: 60 },
    pages: [],
    findings: [],
    buyer_questions: [],
    resources: [],
    roles: [],
    warnings: [],
  });

  const text = app.els.scanResult.allText().toLowerCase();
  assert.match(text, /finished|sample|page limit/);
  assert.doesNotMatch(text, /error:/);
});


await test("active full crawl is labeled running not partial and does not claim final findings", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.renderScanResult({
    id: "scan_running",
    url: "https://example.com/",
    status: "running",
    crawl_mode: "full",
    coverage: { complete: false, discovered: 42, checked: 12, remaining: 30, failed: 0, blocked: 0 },
    progress: { pages_scanned: 12, elapsed_seconds: 8 },
    pages: [], findings: [], buyer_questions: [{ question: "Should stay hidden", rationale: "pending" }], resources: [], roles: [], warnings: [],
  });

  const text = app.els.scanResult.allText().toLowerCase();
  assert.match(text, /crawling/);
  assert.doesNotMatch(text, /partial crawl/);
  assert.match(text, /findings available when crawl finishes/);
  assert.doesNotMatch(text, /0 recommended actions|0 improvements found/);
  assert.doesNotMatch(text, /What Orrery checked|Refresh analysis/);
  assert.doesNotMatch(text, /next: research an ai answer/);
});

await test("legacy sample without coverage does not invent remaining counts", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.renderScanResult({
    id: "scan_legacy",
    url: "https://example.com/",
    status: "completed",
    progress: { elapsed_seconds: 3 },
    pages: Array.from({ length: 10 }, (_, index) => ({ url: `https://example.com/${index}`, status_code: 200 })),
    findings: [], buyer_questions: [], resources: [], roles: [], warnings: [],
  });

  const text = app.els.scanResult.allText().toLowerCase();
  assert.match(text, /10 checked · legacy sample; coverage details unavailable/);
  assert.doesNotMatch(text, /0 remaining/);
  assert.doesNotMatch(text, /10 discovered/);
});

await test("full crawl coverage labels distinguish complete and partial reports", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.renderScanResult({
    id: "scan_full_complete",
    url: "https://example.com/",
    status: "completed",
    crawl_mode: "full",
    coverage: { complete: true, discovered: 120, checked: 120, remaining: 0, failed: 0, blocked: 0, skipped: 2, sitemaps_checked: 3 },
    progress: { elapsed_seconds: 20 },
    pages: [], findings: [], buyer_questions: [], resources: [], roles: [], warnings: [],
  });
  let text = app.els.scanResult.allText().toLowerCase();
  assert.match(text, /crawl complete/);
  assert.match(text, /120 discovered/);
  assert.doesNotMatch(text, /partial crawl/);

  app.renderScanResult({
    id: "scan_full_partial",
    url: "https://example.com/",
    status: "completed",
    crawl_mode: "full",
    stopping_reason: "request_limit",
    coverage: { complete: false, discovered: 150, checked: 100, remaining: 50, failed: 1, blocked: 3, skipped: 0, discovery_limited: true },
    progress: { elapsed_seconds: 30 },
    pages: [], findings: [], buyer_questions: [], resources: [], roles: [], warnings: [],
  });
  text = app.els.scanResult.allText().toLowerCase();
  assert.match(text, /partial crawl/);
  assert.match(text, /50 remaining/);
  assert.match(text, /request_limit/);
  assert.match(text, /discovery was limited/);
});

await test("source facts are rendered as escaped text", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.state.activeMission = {
    id: "mission_1",
    project_id: "proj_1",
    intent: "Question",
    mode: "live",
    status: "completed",
    budget: {},
    tasks: [],
    answers: [],
    sources: [{ id: "src_1", title: "<img src=x onerror=alert(1)>", url: "https://example.com/?q=<bad>", kind: "consulted" }],
    findings: [],
    events: [],
  };

  app.renderMission();

  const text = app.els.sourceList.allText();
  assert.match(text, /<img src=x onerror=alert\(1\)>/);
  assert.equal("innerHTML" in app.els.sourceList, false);
});


await test("demo mode is not checked by default in HTML", () => {
  const sandboxInput = html.match(/<input[^>]+name=["']mode["'][^>]+value=["']sandbox["'][^>]*>/s);
  assert.ok(sandboxInput, "missing sandbox mode input");
  assert.doesNotMatch(sandboxInput[0], /\bchecked\b/i);
});

await test("no-key manual query cannot post until demo is explicitly chosen", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/missions") return jsonResponse({ id: "mission_unexpected" });
    return jsonResponse([]);
  });
  app.state.projects = [{ id: "proj_manual", brand: "Acme", domain: "acme.example", scenario: "software" }];
  app.state.activeProjectId = "proj_manual";
  app.state.missionsByProject.set("proj_manual", []);
  app.state.capabilities = { openai_configured: false, live_available: false };
  app.els.missionIntent.value = "What purpose does Acme serve?";
  app.els.missionForm.elements.mode.value = "";

  await app.handleMissionSubmit({ preventDefault() {} });

  assert.equal(calls.some((call) => call.url === "/api/missions"), false);
  assert.match(app.document.querySelector("[data-error-for='mission-intent']").textContent, /choose demo|connect openai|live research/i);
});


await test("recommendations use real scan questions without bracket templates", async () => {
  const app = loadApp(async () => jsonResponse({}));
  requireFunction(app, "renderRecommendations");
  requireFunction(app, "sampleQuestion");
  app.state.projects = [{ id: "proj_quote", brand: "QuoteOtter", domain: "quoteotter.com", scenario: "software" }];
  app.state.activeProjectId = "proj_quote";
  app.els.missionIntent.value = "";

  app.renderRecommendations({
    project_id: "proj_quote",
    domain: "quoteotter.com",
    status: "ready",
    evidence_mode: "public-html",
    source_scan_id: "scan_40",
    source_scan_at: "2026-10-05T12:00:00Z",
    investigations: [{
      id: "inv_moving",
      title: "Moving insurance buyers",
      question: "Which moving insurance option best protects a customer comparing QuoteOtter coverage?",
      reason: "The saved scan found a moving-insurance H1 and title.",
      target_url: "https://quoteotter.com/moving-insurance",
      topic_basis: "H1: Moving insurance",
      evidence: [{ field: "h1", url: "https://quoteotter.com/moving-insurance", observed: "Moving insurance" }],
    }],
    actions: [],
  });

  assert.equal(app.els.missionIntent.value, "Which moving insurance option best protects a customer comparing QuoteOtter coverage?");
  assert.doesNotMatch(app.els.missionIntent.value, /\[/);
  assert.match(app.els.recommendationsPanel.allText(), /quoteotter\.com/i);
  assert.doesNotMatch(app.sampleQuestion(app.state.projects[0]), /\[/);
});

await test("recommendation prefill preserves manual buyer question edits", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.state.projects = [{ id: "proj_manual_rec", brand: "Acme", domain: "acme.example", scenario: "software" }];
  app.state.activeProjectId = "proj_manual_rec";
  app.els.missionIntent.value = "Manual question I already wrote";
  app.state.generatedQuestion = "Earlier generated question";

  app.renderRecommendations({
    project_id: "proj_manual_rec",
    domain: "acme.example",
    status: "ready",
    investigations: [{ id: "inv_1", question: "Generated recommendation", title: "Generated", reason: "Evidence", evidence: [] }],
    actions: [],
  });

  assert.equal(app.els.missionIntent.value, "Manual question I already wrote");
});

await test("stale recommendation responses are ignored after brand changes", async () => {
  let resolveFirst;
  const first = new Promise((resolve) => { resolveFirst = resolve; });
  const app = loadApp(async (url) => {
    if (url.includes("proj_a/recommendations")) return first;
    if (url.includes("proj_b/recommendations")) return jsonResponse({
      project_id: "proj_b",
      domain: "bravo.example",
      status: "ready",
      investigations: [{ id: "inv_b", question: "What plumbing proof does Bravo show?", title: "Bravo plumbing", reason: "Saved H1", evidence: [] }],
      actions: [],
    });
    return jsonResponse([]);
  });
  app.state.projects = [
    { id: "proj_a", brand: "Acme", domain: "acme.example", scenario: "software" },
    { id: "proj_b", brand: "Bravo", domain: "bravo.example", scenario: "local" },
  ];
  app.state.missionsByProject.set("proj_a", []);
  app.state.missionsByProject.set("proj_b", []);

  app.setActiveProject("proj_a");
  app.setActiveProject("proj_b");
  await Promise.resolve();
  resolveFirst(jsonResponse({
    project_id: "proj_a",
    domain: "acme.example",
    status: "ready",
    investigations: [{ id: "inv_a", question: "What moving proof does Acme show?", title: "Acme moving", reason: "Saved H1", evidence: [] }],
    actions: [],
  }));
  await Promise.resolve();
  await Promise.resolve();

  assert.match(app.els.recommendationsPanel.allText(), /Bravo|bravo\.example|plumbing/i);
  assert.doesNotMatch(app.els.recommendationsPanel.allText(), /Acme moving|acme\.example/i);
});



await test("real brand recommendation button scans instead of using canned fallback", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.state.projects = [{ id: "proj_real_no_rec", brand: "QuoteOtter", domain: "quoteotter.com", scenario: "software" }];
  app.state.activeProjectId = "proj_real_no_rec";
  app.bindEvents();

  app.els.sampleQuestion.events.click();

  assert.equal(app.els.scanUrl.value, "quoteotter.com");
  assert.equal(app.document.querySelector("#view-website").hidden, false);
  assert.equal(app.els.missionIntent.value, "");
  assert.match(app.document.querySelector("[data-error-for='mission-intent']").textContent, /scan this brand/i);
  assert.equal(app.sampleQuestion(app.state.projects[0]), "");
});

await test("fictional demo projects can still use canned sample questions", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.state.projects = [{ id: "proj_demo_sample", brand: "Northstar Ledger", domain: "northstarledger.example", scenario: "software" }];
  app.state.activeProjectId = "proj_demo_sample";
  app.bindEvents();

  app.els.sampleQuestion.events.click();

  assert.match(app.els.missionIntent.value, /cashflow software/i);
  assert.doesNotMatch(app.els.missionIntent.value, /\[/);
});

await test("primary recommendation stays compact and shows exact target URL", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.state.projects = [{ id: "proj_source", brand: "QuoteOtter", domain: "quoteotter.com", scenario: "software" }];
  app.state.activeProjectId = "proj_source";
  const question = "Which moving insurance option best protects a customer comparing QuoteOtter coverage?";

  app.renderRecommendations({
    project_id: "proj_source",
    domain: "quoteotter.com",
    status: "ready",
    investigations: [{
      id: "inv_source",
      title: "Moving insurance page",
      question,
      reason: "The saved scan found a moving insurance H1.",
      target_url: "https://quoteotter.com/moving-insurance",
      topic_basis: "H1: Moving insurance",
      evidence: [{ field: "h1", url: "https://quoteotter.com/moving-insurance", observed: "Moving insurance" }],
    }],
    actions: [],
  });

  const panelText = app.els.recommendationsPanel.allText();
  assert.match(panelText, /Moving insurance page/);
  assert.match(panelText, /saved scan found/i);
  assert.match(panelText, /https:\/\/quoteotter\.com\/moving-insurance/);
  assert.doesNotMatch(panelText, new RegExp(question.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
});

await test("recommendations render scan fixes even when no investigation exists", () => {
  const app = loadApp(async () => jsonResponse({}));
  app.state.projects = [{ id: "proj_actions", brand: "Acme", domain: "acme.example", scenario: "software" }];
  app.state.activeProjectId = "proj_actions";

  app.renderRecommendations({
    project_id: "proj_actions",
    domain: "acme.example",
    status: "ready",
    investigations: [],
    actions: [{
      id: "action_1",
      title: "Add comparison proof",
      reason: "The saved scan found unsupported claims.",
      proposed_action: "Add a short customer comparison.",
      verification_plan: "Re-scan the page.",
      affected_urls: ["https://acme.example/"],
      evidence: [{ field: "title", url: "https://acme.example/", observed: "Best option" }],
    }],
  });

  const panelText = app.els.recommendationsPanel.allText();
  assert.match(panelText, /Recommended change/);
  assert.match(panelText, /Change.*Add a short customer comparison/);
  assert.match(panelText, /Verify.*Re-scan the page/);
  assert.match(panelText, /Add comparison proof/);
  assert.doesNotMatch(panelText, /No buyer-question recommendation/);
});

await test("cached recommendation rerender does not clear explicit demo for same question", () => {
  const app = loadApp(async () => jsonResponse({}));
  installModeRadios(app, "sandbox");
  app.state.projects = [{ id: "proj_same", brand: "Acme", domain: "acme.example", scenario: "software" }];
  app.state.activeProjectId = "proj_same";
  app.state.capabilities = { openai_configured: false, live_available: false };
  const question = "Which insurance proof does Acme show?";
  app.els.missionIntent.value = question;
  app.state.generatedQuestion = question;

  app.renderRecommendations({
    project_id: "proj_same",
    domain: "acme.example",
    status: "ready",
    investigations: [{ id: "inv_same", title: "Insurance proof", question, reason: "Saved H1", evidence: [] }],
    actions: [],
  });

  assert.equal(app.els.missionForm.elements.mode.value, "sandbox");
  assert.equal(app.document.querySelector("[data-error-for='mission-intent']").textContent, "");
});

await test("missing-key live setup is adjacent and opens the OpenAI dialog", () => {
  assert.match(html, /id=["']live-setup-help["']/);
  assert.match(html, /id=["']connect-openai-inline["']/);
  const app = loadApp(async () => jsonResponse({}));
  app.state.capabilities = { openai_configured: false, live_available: false };

  app.renderCapabilities();
  assert.equal(app.els.liveSetupHelp.hidden, false);
  app.bindEvents();
  app.els.connectOpenAIInline.events.click();
  assert.equal(app.els.openaiDialog.open, true);
});

await test("selecting a real recommendation never auto-posts and chooses live only when configured", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/missions") return jsonResponse({ id: "mission_bad" });
    return jsonResponse([]);
  });
  app.state.projects = [{ id: "proj_live_rec", brand: "QuoteOtter", domain: "quoteotter.com", scenario: "software" }];
  app.state.activeProjectId = "proj_live_rec";
  installModeRadios(app, "sandbox");
  app.state.capabilities = { openai_configured: false, live_available: false };

  app.selectRecommendation({ id: "inv_1", question: "Which moving insurance option cites QuoteOtter?", title: "Moving insurance" });
  assert.equal(app.els.missionForm.elements.mode.value, "");
  assert.equal(app.document.querySelector("[data-error-for='mission-intent']").hidden, true, "choosing a question is not a failed research request");
  app.renderCapabilities();
  assert.equal(app.els.liveSetupHelp.hidden, false, "missing-key guidance stays visible beside Live");
  assert.equal(calls.some((call) => call.url === "/api/missions"), false);

  app.state.capabilities = { openai_configured: true, live_available: true };
  app.selectRecommendation({ id: "inv_2", question: "Which plumbing insurance page explains QuoteOtter?", title: "Plumbing" });
  assert.equal(app.els.missionForm.elements.mode.value, "live");
  assert.equal(calls.some((call) => call.url === "/api/missions"), false);
});

await test("OpenAI key controls are contextual to AI answers", () => {
  const app = loadApp(async () => jsonResponse({}));
  requireFunction(app, "showWorkspace");

  app.showWorkspace("website");
  assert.equal(app.els.configureOpenAI.hidden, true);

  app.showWorkspace("answers");
  assert.equal(app.els.configureOpenAI.hidden, false);
});

await test("skip link follows the active workspace heading", () => {
  const app = loadApp(async () => jsonResponse({}));
  requireFunction(app, "showWorkspace");

  app.showWorkspace("website", { focus: false });
  assert.equal(app.document.querySelector("#skip-link").getAttribute("href"), "#scan-title");
  app.showWorkspace("answers", { focus: false });
  assert.equal(app.document.querySelector("#skip-link").getAttribute("href"), "#answers-title");
  app.showWorkspace("reports", { focus: false });
  assert.equal(app.document.querySelector("#skip-link").getAttribute("href"), "#reports-title");
});

await test("reports brand filter mirrors active project without writes", () => {
  assert.match(html, /id=["']reports-project-select["']/);
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET" });
    return jsonResponse([]);
  });
  requireFunction(app, "renderProjects");
  requireFunction(app, "setActiveProject");
  assert.ok(app.els.reportsProjectSelect, "reports-project-select must be wired in els");

  app.state.projects = [
    { id: "proj_a", brand: "Acme", domain: "acme.example", scenario: "software" },
    { id: "proj_b", brand: "Bravo", domain: "bravo.example", scenario: "local" },
  ];
  app.state.missionsByProject.set("proj_a", []);
  app.state.missionsByProject.set("proj_b", []);
  app.setActiveProject("proj_b");

  assert.equal(app.els.projectSelect.value, "proj_b");
  assert.equal(app.els.reportsProjectSelect.value, "proj_b");
  assert.equal(calls.every((call) => call.method === "GET"), true);
});

await test("post-result details are collapsed by default", () => {
  assert.doesNotMatch(html, /<details[^>]+id=["']run-details["'][^>]*\bopen\b/i);
  assert.doesNotMatch(html, /<details[^>]+class=["'][^"']*post-result-details[^"']*["'][^>]*\bopen\b/i);
});


await test("scan finding keeps source proof recheck and impact inside a closed details disclosure", () => {
  const app = loadApp(async () => jsonResponse({}));
  requireFunction(app, "renderScanFinding");

  const card = app.renderScanFinding({
    category: "content",
    severity: "medium",
    title: "Missing comparison proof",
    summary: "The scan saw a broad claim without nearby support.",
    proposed_action: "Add a factual comparison example.",
    verification_plan: "Re-scan and confirm the claim has nearby evidence.",
    impact_status: "unmeasured",
    evidence: [{ field: "title", url: "https://example.com/", observed: "Best option" }],
  });

  const visibleText = card.children
    .filter((child) => child && child.tag !== "details")
    .map((child) => child.allText())
    .join("\n");
  const details = card.children.find((child) => child && child.tag === "details");

  assert.match(visibleText, /Missing comparison proof/);
  assert.match(visibleText, /broad claim without nearby support/);
  assert.match(visibleText, /Add a factual comparison example/);
  assert.ok(details, "source proof/recheck/impact must be in a details disclosure");
  assert.equal(details.open, false);
  assert.match(details.allText(), /Field\/source proof/);
  assert.match(details.allText(), /How to verify/);
  assert.match(details.allText(), /Measured impact/);
});

await test("inspection and passage actions open post-result details before focusing targets", () => {
  const app = loadApp(async () => jsonResponse({}));
  requireFunction(app, "inspectAnswer");
  requireFunction(app, "inspectSource");
  requireFunction(app, "inspectFinding");
  requireFunction(app, "preparePassageTest");

  app.els.postResultDetails.open = false;
  app.inspectAnswer({ id: "answer_1", query: "Question", text: "Answer text", citations: [] });
  assert.equal(app.els.postResultDetails.open, true);
  assert.match(app.els.inspectionPanel.allText(), /Answer inspection/);

  app.els.postResultDetails.open = false;
  app.inspectSource({ id: "source_1", title: "Source title", url: "https://example.com/", text: "Source excerpt", kind: "consulted" });
  assert.equal(app.els.postResultDetails.open, true);
  assert.match(app.els.inspectionPanel.allText(), /Source inspection/);

  app.els.postResultDetails.open = false;
  app.inspectFinding({ id: "finding_1", title: "Finding title", summary: "Finding summary", proposed_action: "Act", verification_plan: "Verify", evidence: [] });
  assert.equal(app.els.postResultDetails.open, true);
  assert.match(app.els.inspectionPanel.allText(), /Finding inspection/);

  app.els.postResultDetails.open = false;
  app.state.activeMission = {
    findings: [{ id: "finding_2", title: "Improve answer", summary: "Needs proof", proposed_action: "Add passage", verification_plan: "Compare", evidence: [] }],
  };
  app.preparePassageTest();
  assert.equal(app.els.postResultDetails.open, true);
  assert.equal(app.document.activeElement, app.els.forgeCandidate);
});


await test("expired CSRF refreshes once and preserves the rejected mutation payload", async () => {
  const calls = [];
  const app = loadApp(async (url, options = {}) => {
    calls.push({ url, method: options.method, headers: options.headers, body: options.body });
    if (url === "/api/bootstrap") return jsonResponse({ csrf_token: "fresh-csrf", capabilities: { openai_configured: false, live_available: false } });
    return calls.length === 1 ? jsonResponse({ error: "csrf validation failed" }, false, 403) : jsonResponse({ id: "created-once" });
  });
  const body = { project_id: "project", intent: "Keep this exact draft", mode: "sandbox", client_request_id: "fixed-request" };
  const result = await app.api("/api/missions", { method: "POST", body });
  assert.equal(result.id, "created-once");
  assert.deepEqual(calls.map((call) => call.url), ["/api/missions", "/api/bootstrap", "/api/missions"]);
  assert.equal(calls[0].body, calls[2].body);
  assert.equal(calls[2].headers["X-CSRF-Token"], "fresh-csrf");
});

await test("CSRF retry is finite and unrelated forbidden responses never retry", async () => {
  const calls = [];
  const app = loadApp(async (url) => {
    calls.push(url);
    return url === "/api/bootstrap" ? jsonResponse({ csrf_token: "fresh-csrf" }) : jsonResponse({ error: "csrf validation failed" }, false, 403);
  });
  await assert.rejects(app.api("/api/missions", { method: "POST", body: { client_request_id: "same-request" } }), /csrf validation failed/);
  assert.deepEqual(calls, ["/api/missions", "/api/bootstrap", "/api/missions"]);
  const otherCalls = [];
  const forbidden = loadApp(async (url) => { otherCalls.push(url); return jsonResponse({ error: "permission denied" }, false, 403); });
  await assert.rejects(forbidden.api("/api/missions", { method: "POST", body: {} }), /permission denied/);
  assert.deepEqual(otherCalls, ["/api/missions"]);
});
