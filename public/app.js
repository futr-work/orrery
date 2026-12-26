const TERMINAL_STATUSES = new Set(["completed", "partial", "cancelled", "budget_exceeded", "failed"]);
const ACTIVE_STATUSES = new Set(["queued", "running"]);
const NVIDIA_DEFAULT_PROMPT = "Review this website and recommend the most useful SEO/AEO changes. Explain the source evidence and how to verify each change. Recognize what already works.";
const UI_VERSION_META = document.querySelector('meta[name="orrery-ui-version"]')?.getAttribute?.("content") || "";
const LOADED_UI_VERSION = UI_VERSION_META.includes("__") ? "" : UI_VERSION_META;
let dashboardVersionCheck = null;

const state = {
  csrfToken: "",
  capabilities: { openai_configured: false, live_available: false, model: "gpt-4.1-mini", local_only: true, nvidia_configured: false, nvidia_available: false, nvidia_model: "", captured_evidence_available: false },
  projects: [],
  missionsByProject: new Map(),
  activeProjectId: null,
  activeMission: null,
  pollTimer: null,
  selectedInspection: null,
  missionSubmitting: false,
  demoLaunching: false,
  pendingResultScroll: false,
  editingProjectId: null,
  projectSubmitting: false,
  scans: [],
  activeScan: null,
  scanPollTimer: null,
  scanSubmitting: false,
  currentView: "website",
  scanQuestionRequiresExplicitMode: false,
  recommendationsByProject: new Map(),
  recommendationRequestId: 0,
  generatedQuestion: "",
};

const els = {
  skipLink: document.querySelector("#skip-link"),
  systemStrip: document.querySelector(".system-strip"),
  healthPill: document.querySelector("#health-pill"),
  capabilityPill: document.querySelector("#capability-pill"),
  configureOpenAI: document.querySelector("#configure-openai"),
  projectForm: document.querySelector("#project-form"),
  projectList: document.querySelector("#project-list"),
  missionList: document.querySelector("#mission-list"),
  missionForm: document.querySelector("#mission-form"),
  missionIntent: document.querySelector("#mission-intent"),
  modeLabel: document.querySelector("#mode-label"),
  liveModeOption: document.querySelector("#live-mode-option"),
  nvidiaModeOption: document.querySelector("#nvidia-mode-option"),
  launchButton: document.querySelector("#launch-button"),
  cancelButton: document.querySelector("#cancel-button"),
  missionTitle: document.querySelector("#mission-title"),
  missionSubtitle: document.querySelector("#mission-subtitle"),
  budgetSummary: document.querySelector("#budget-summary"),
  taskMap: document.querySelector("#task-map"),
  answerList: document.querySelector("#answer-list"),
  sourceList: document.querySelector("#source-list"),
  findingList: document.querySelector("#finding-list"),
  inspectionPanel: document.querySelector("#inspection-panel"),
  decisionForm: document.querySelector("#decision-form"),
  decisionStatus: document.querySelector("#decision-status"),
  decisionNote: document.querySelector("#decision-note"),
  forgeForm: document.querySelector("#forge-form"),
  forgeFinding: document.querySelector("#forge-finding"),
  forgeCandidate: document.querySelector("#forge-candidate"),
  forgeResult: document.querySelector("#forge-result"),
  exportMarkdown: document.querySelector("#export-markdown"),
  exportJson: document.querySelector("#export-json"),
  eventList: document.querySelector("#event-list"),
  openaiDialog: document.querySelector("#openai-dialog"),
  configForm: document.querySelector("#config-form"),
  openaiKey: document.querySelector("#openai-key"),
  closeDialog: document.querySelector("#close-dialog"),
  toast: document.querySelector("#toast"),
  tryExample: document.querySelector("#try-example"),
  useMyBrand: document.querySelector("#use-my-brand"),
  brandSetup: document.querySelector("#brand-setup"),
  sampleQuestion: document.querySelector("#use-sample-question"),
  recommendationsPanel: document.querySelector("#recommendations-panel"),
  liveSetupHelp: document.querySelector("#live-setup-help"),
  connectOpenAIInline: document.querySelector("#connect-openai-inline"),
  nvidiaSetupHelp: document.querySelector("#nvidia-setup-help"),
  connectNvidiaInline: document.querySelector("#connect-nvidia-inline"),
  nvidiaDialog: document.querySelector("#nvidia-dialog"),
  nvidiaConfigForm: document.querySelector("#nvidia-config-form"),
  nvidiaKey: document.querySelector("#nvidia-key"),
  closeNvidiaDialog: document.querySelector("#close-nvidia-dialog"),
  selectedBrandLabel: document.querySelector("#selected-brand-label"),
  researchModeHelp: document.querySelector("#research-mode-help"),
  startModeNote: document.querySelector("#start-mode-note"),
  resultSummary: document.querySelector("#result-summary"),
  runDetails: document.querySelector("#run-details"),
  inspector: document.querySelector(".inspector"),
  postResultDetails: document.querySelector(".post-result-details"),
  evidenceGrid: document.querySelector(".evidence-grid"),
  evidenceDetails: document.querySelector("#evidence-details"),
  findingsPanel: document.querySelector(".findings-panel"),
  passageTest: document.querySelector("#passage-test"),
  appShell: document.querySelector(".app-shell"),
  editBrand: document.querySelector("#edit-brand"),
  cancelBrandEdit: document.querySelector("#cancel-brand-edit"),
  saveBrand: document.querySelector("#save-brand"),
  brandFormTitle: document.querySelector("#brand-form-title"),
  brandFormHelp: document.querySelector("#brand-form-help"),
  scanForm: document.querySelector("#scan-form"),
  scanUrl: document.querySelector("#scan-url"),
  crawlModeFull: document.querySelector("#crawl-mode-full"),
  crawlModeSample: document.querySelector("#crawl-mode-sample"),
  scanButton: document.querySelector("#scan-button"),
  loadScanHistory: document.querySelector("#load-scan-history"),
  cancelScan: document.querySelector("#cancel-scan"),
  scanProgress: document.querySelector("#scan-progress"),
  scanResult: document.querySelector("#scan-result"),
  scanHistory: document.querySelector("#scan-history"),
  scanStatusPill: document.querySelector("#scan-status-pill"),
  scanModeNote: document.querySelector("#scan-mode-note"),
  scanError: document.querySelector("#scan-error"),
  missionError: document.querySelector("#mission-error"),
  projectSelect: document.querySelector("#project-select"),
  reportsProjectSelect: document.querySelector("#reports-project-select"),
  workspaceNav: document.querySelector("#workspace-nav"),
  navWebsite: document.querySelector("#nav-website"),
  navAnswers: document.querySelector("#nav-answers"),
  navReports: document.querySelector("#nav-reports"),
  navImprove: document.querySelector("#nav-improve"),
  viewWebsite: document.querySelector("#view-website"),
  viewAnswers: document.querySelector("#view-answers"),
  viewImprove: document.querySelector("#view-improve"),
  viewReports: document.querySelector("#view-reports"),
};

function text(value, fallback = "") {
  if (value === null || value === undefined || value === "") return fallback;
  return String(value);
}

function labelize(value) {
  return text(value)
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatStructuredValue(value, fallback = "") {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) {
    if (!value.length) return "none";
    const sourceLike = value.every((item) => item && typeof item === "object" && ("title" in item || "url" in item || "id" in item));
    if (sourceLike) {
      const labels = value
        .map((item) => text(item.title || item.url || item.id, "untitled source"))
        .slice(0, 4)
        .join(", ");
      const suffix = value.length > 4 ? `, +${value.length - 4} more` : "";
      return `${value.length} source${value.length === 1 ? "" : "s"} (${labels}${suffix})`;
    }
    return value.map((item) => formatStructuredValue(item, "unknown")).join(", ");
  }
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, item]) => `${labelize(key)}: ${formatStructuredValue(item, "unknown")}`)
      .join("; ");
  }
  return String(value);
}

function formatDate(value) {
  if (!value) return "Unknown time";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return text(value);
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function projectOptionLabel(project) {
  const labelParts = [
    text(project.brand, "No brand"),
    text(project.domain, "No domain"),
    text(project.scenario, "scenario"),
  ];
  const date = project.updated_at || project.created_at;
  if (date) labelParts.push(formatDate(date));
  return labelParts.join(" · ");
}

function updateHeaderControls() {
  const aiVisible = state.currentView === "answers";
  const healthProblem = els.healthPill.dataset.problem === "true";
  els.capabilityPill.hidden = !aiVisible;
  els.configureOpenAI.hidden = !aiVisible;
  els.healthPill.hidden = !healthProblem;
  els.systemStrip.hidden = !aiVisible && !healthProblem;
}

function money(value) {
  const number = Number(value || 0);
  return `$${number.toFixed(2)}`;
}

function numberText(value, fallback = "unknown") {
  if (value === null || value === undefined || value === "") return fallback;
  const number = Number(value);
  return Number.isFinite(number) ? String(number) : text(value, fallback);
}

function modeName(mode, forgeMode) {
  if (forgeMode === "api-controlled") return "Controlled live-model comparison";
  if (forgeMode === "rehearsal") return "Demo passage comparison";
  if (mode === "nvidia") return "NVIDIA captured-source analysis";
  return mode === "live" ? "Live OpenAI API research" : "Demo · fictional evidence";
}

function statusClass(status) {
  if (status === "completed") return "good";
  if (status === "partial" || status === "budget_exceeded") return "warn";
  if (status === "failed" || status === "cancelled") return "bad";
  if (ACTIVE_STATUSES.has(status)) return "live";
  return "muted";
}

function isFullCrawl(scan) {
  return text(scan && scan.crawl_mode, "sample") === "full";
}

function coverageFor(scan) {
  return (scan && scan.coverage) || {};
}

function isFinishedSample(scan) {
  return Boolean(scan && !isFullCrawl(scan) && scan.status === "partial" && /page/i.test(text(scan.stopping_reason, "")));
}

function isCompleteFullCrawl(scan) {
  return Boolean(scan && isFullCrawl(scan) && scan.status === "completed" && coverageFor(scan).complete === true && !scan.error);
}

function isPartialFullCrawl(scan) {
  return Boolean(scan && isFullCrawl(scan) && !ACTIVE_STATUSES.has(scan.status) && !isCompleteFullCrawl(scan));
}

function hasCoverage(scan) {
  return Boolean(scan && scan.coverage && typeof scan.coverage === "object");
}

function scanStatusLabel(scan) {
  if (!scan) return "No scan loaded";
  if (ACTIVE_STATUSES.has(scan.status)) return scan.status === "queued" ? "Queued" : "Crawling";
  if (isCompleteFullCrawl(scan)) return "Crawl complete";
  if (isPartialFullCrawl(scan)) return "Partial crawl";
  if (isFinishedSample(scan)) return "Finished sample";
  return labelize(scan.status || "unknown");
}

function scanProgressMessage(scan) {
  if (!scan) return "Enter a URL to scan public HTML.";
  if (ACTIVE_STATUSES.has(scan.status)) return "Crawling public HTML. New requests stop when cancellation, robots rules, or operational limits require it.";
  if (isCompleteFullCrawl(scan)) return "Crawl complete: public discovery and crawlable frontier exhausted.";
  if (isPartialFullCrawl(scan)) {
    const coverage = coverageFor(scan);
    return `Partial crawl: ${numberText(coverage.remaining, "unknown")} remaining. Stopped by ${text(scan.error || scan.stopping_reason, "an operational limit")}.`;
  }
  if (isFinishedSample(scan)) return "Finished sample because the page limit was reached.";
  if (scan.error) return `Error: ${scan.error}`;
  return text(scan.stopping_reason, "Saved scan loaded.");
}

function coverageCount(scan, key, fallback = 0) {
  const value = coverageFor(scan)[key];
  return Number.isFinite(Number(value)) ? Number(value) : Number(fallback || 0);
}

function scanSummaryText(scan, counts, improvementCount, elapsedSeconds) {
  if (!hasCoverage(scan) && !isFullCrawl(scan)) {
    return `${counts.checked} checked · legacy sample; coverage details unavailable · ${improvementCount} recommended action${improvementCount === 1 ? "" : "s"} · ${numberText(elapsedSeconds, "0")}s elapsed`;
  }
  return `${counts.discovered} discovered · ${counts.checked} checked · ${counts.remaining} remaining · ${counts.failed} failed · ${counts.blocked} blocked · ${improvementCount} recommended action${improvementCount === 1 ? "" : "s"} · ${numberText(elapsedSeconds, "0")}s elapsed`;
}

function noFindingsMessage(scan) {
  if (ACTIVE_STATUSES.has(scan.status)) return "Findings available when crawl finishes.";
  const scope = isCompleteFullCrawl(scan) ? "saved public HTML" : isFullCrawl(scan) ? "saved public HTML from this incomplete crawl" : "saved HTML sample";
  return `No issues flagged by the checks performed on the ${scope}. Unknown and untested areas remain outside this result; see What Orrery checked.`;
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    if (url.protocol === "http:" || url.protocol === "https:") return url.href;
  } catch {
    return "";
  }
  return "";
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === false || value === null || value === undefined) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") {
      for (const [dataKey, dataValue] of Object.entries(value)) node.dataset[dataKey] = dataValue;
    } else if (key.startsWith("on") && typeof value === "function") {
      const eventName = key.slice(2, 3).toLowerCase() + key.slice(3);
      node.addEventListener(eventName, value);
    } else {
      node.setAttribute(key, value === true ? "" : String(value));
    }
  }
  for (const child of Array.isArray(children) ? children : [children]) {
    if (child === null || child === undefined) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

function setBusy(button, busy, label) {
  button.disabled = busy;
  if (label) button.textContent = label;
}

function motionBehavior() {
  return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
}

function setInlineError(target, message) {
  const node = target === "scan" ? els.scanError : els.missionError;
  const mirror = document.querySelector(target === "scan" ? "[data-error-for='scan-url']" : "[data-error-for='mission-intent']");
  const control = target === "scan" ? els.scanUrl : els.missionIntent;
  const errorId = target === "scan" ? "scan-error" : "mission-error";
  const describedBy = control.getAttribute("aria-describedby") || "";
  if (!describedBy.includes(errorId)) {
    control.setAttribute("aria-describedby", `${describedBy} ${errorId}`.trim());
  }
  node.hidden = !message;
  node.textContent = message || "";
  if (mirror && mirror !== node) {
    mirror.hidden = !message;
    mirror.textContent = message || "";
  }
}

function showWorkspace(view, options = {}) {
  window.clearTimeout(toast.timer);
  els.toast.classList.remove("visible");
  const views = {
    website: { node: els.viewWebsite, nav: els.navWebsite, heading: document.querySelector("#scan-title"), skip: "Skip to website check" },
    answers: { node: els.viewAnswers, nav: els.navAnswers, heading: document.querySelector("#answers-title"), skip: "Skip to AI answers" },
    improve: { node: els.viewImprove, nav: els.navImprove, heading: document.querySelector("#growth-title"), skip: "Skip to Improve pages" },
    measurement: { node: document.querySelector("#view-measurement"), nav: document.querySelector("#nav-measurement"), heading: document.querySelector("#measurement-title"), skip: "Skip to portfolio metrics" },
    reports: { node: els.viewReports, nav: els.navReports, heading: document.querySelector("#reports-title"), skip: "Skip to saved reports" },
  };
  const selected = views[view] ? view : "website";
  state.currentView = selected;
  for (const [key, item] of Object.entries(views)) {
    const active = key === selected;
    item.node.hidden = !active;
    item.nav.setAttribute("aria-current", active ? "page" : "false");
  }
  els.skipLink.setAttribute("href", `#${views[selected].heading.getAttribute("id")}`);
  els.skipLink.textContent = views[selected].skip;
  updateHeaderControls();
  const heading = views[selected].heading;
  if (selected === "answers" && state.csrfToken) checkDashboardVersion();
  if (selected === "measurement") loadMeasurements();
  if (selected === "improve") window.OrreryGrowth?.onViewShown?.();
  heading.setAttribute("tabindex", "-1");
  if (options.focus !== false) {
    heading.focus({ preventScroll: true });
    if (window.scrollTo) window.scrollTo({ top: 0, behavior: "auto" });
    else heading.scrollIntoView({ behavior: "auto", block: "start" });
  }
}

window.showWorkspace = showWorkspace;

const measurementNames = {
  gsc_clicks: "Search clicks", gsc_impressions: "Search impressions",
  gsc_ctr: "Search click-through rate", gsc_position: "Average search position",
  gsc_indexed: "Inspected pages indexed", aeo_retrieval: "Domain in search results",
  aeo_mention: "Brand mentioned in answers", aeo_citation: "Domain cited in answers",
  signup_click_rate: "Signup click rate",
};

function measurementWindow(window) {
  if (!window) return "";
  return window.start_date === window.end_date ? window.start_date : window.start_date + " – " + window.end_date;
}

function measurementNumber(value, unit, delta = false) {
  if (value === null || value === undefined) return "—";
  const number = unit === "fraction" ? 100 * value : value;
  const suffix = unit === "fraction" ? (delta ? " pp" : "%") : "";
  return (delta && number > 0 ? "+" : "") + number.toLocaleString(undefined, {maximumFractionDigits: 2}) + suffix;
}

function measurementEvidence(reference) {
  const receipt = /^sha256:([a-f0-9]{64})$/.exec(reference);
  if (receipt) return el("a", {href: "/api/measurement/evidence/" + receipt[1], text: "Download source receipt"});
  try {
    const url = new URL(reference);
    if (url.protocol === "https:" && !url.username && !url.password) {
      return el("a", {href: url.href, target: "_blank", rel: "noopener noreferrer", text: reference});
    }
  } catch { /* Artifact IDs and file references are displayed as text. */ }
  return el("span", {text: reference});
}

function measurementHistory(series) {
  const details = el("details", {class: "measurement-history"}, [
    el("summary", {text: "Evidence (" + series.history.length + ")"}),
    el("p", {text: "Method · " + series.method}),
  ]);
  details.addEventListener("toggle", () => {
    if (!details.open || details.dataset.loaded) return;
    details.dataset.loaded = "true";
    for (const item of series.history) {
      const counts = item.denominator == null ? "" : " · " + item.numerator + " / " + item.denominator;
      details.append(el("p", {}, [
        el("strong", {text: measurementWindow(item.window) + " · " + measurementNumber(item.value, series.unit) + counts}),
        el("br"), measurementEvidence(item.evidence), el("br"), el("small", {text: "Run " + item.run_id}),
      ]));
    }
  });
  return details;
}

function measurementSection(property, filter) {
  const panel = el("section", {class: "rail-section measurement-property"}, [el("h3", {text: property.domain})]);
  if (!property.series.length) {
    panel.append(el("p", {class: "help-text", text: "No measurement receipts recorded for this property."}));
    return panel;
  }
  const body = el("tbody");
  const matching = property.series.filter(row => {
    const terms = [measurementNames[row.metric] || row.metric, row.scope, row.method];
    return !filter || terms.some(term => String(term).toLowerCase().includes(filter));
  });
  // Show property-level KPIs before page, query and question detail.
  matching.sort((a, b) => Number(b.scope.toLowerCase() === "property") - Number(a.scope.toLowerCase() === "property"));
  let shown = 0;
  function nextRows() {
    const end = Math.min(shown + 20, matching.length);
    for (; shown < end; shown++) {
      const row = matching[shown];
      const current = measurementNumber(row.value, row.unit);
      const previous = row.comparable === false ? "Incompatible" : measurementNumber(row.previous, row.unit);
      const prevSub = row.comparable === false
        ? (row.incompatibility_reason || "Incompatible series definition or source")
        : (measurementWindow(row.previous_window) || "No comparable period");
      const metaBits = [];
      if (row.definition_version) metaBits.push("v" + row.definition_version);
      if (row.grain) metaBits.push(row.grain);
      if (row.coverage_status) metaBits.push("coverage: " + row.coverage_status);
      if (row.reconciliation_status) metaBits.push("reconcile: " + row.reconciliation_status);
      if (row.freshness_at) metaBits.push("fresh: " + row.freshness_at);
      const headerChildren = [
        el("strong", {text: measurementNames[row.metric] || row.metric}),
        el("small", {text: row.scope}),
        el("small", {text: row.method}),
      ];
      if (metaBits.length) headerChildren.push(el("small", {text: metaBits.join(" · ")}));
      body.append(el("tr", {}, [
        el("th", {scope: "row"}, headerChildren),
        el("td", {}, [current, el("small", {text: measurementWindow(row.window)})]),
        el("td", {}, [previous, el("small", {text: prevSub})]),
        el("td", {text: row.comparable === false ? "—" : measurementNumber(row.delta, row.unit, true)}),
        el("td", {}, [measurementHistory(row)]),
      ]));
    }
  }
  nextRows();
  const headings = ["Metric and scope", "Latest", "Previous", "Change", "Receipts"];
  panel.append(el("div", {class: "measurement-scroll"}, [el("table", {"aria-label": property.domain + " measurements"}, [
    el("thead", {}, [el("tr", {}, headings.map(text => el("th", {scope: "col", text})))]), body,
  ])]));
  if (!matching.length) {
    panel.append(el("p", {class: "help-text", text: "No matching measurements."}));
  } else if (shown < matching.length) {
    const more = el("button", {type: "button", class: "button button-secondary"});
    function updateLabel() {
      more.textContent = "Show more (" + shown + " of " + matching.length + ")";
      more.hidden = shown >= matching.length;
    }
    updateLabel();
    more.addEventListener("click", () => { nextRows(); updateLabel(); });
    panel.append(more);
  }
  if (Array.isArray(property.coverage) && property.coverage.length) {
    const summary = property.coverage.map(c =>
      [c.source, c.status, c.reconciliationStatus ? "reconcile=" + c.reconciliationStatus : "", c.freshnessAt ? "fresh=" + c.freshnessAt : ""]
        .filter(Boolean).join(" ")
    ).join(" | ");
    panel.append(el("p", {class: "help-text", text: "Pod coverage · " + summary}));
  }
  if (property.missing_metrics.length) {
    panel.append(el("p", {class: "help-text", text: "Missing coverage · " + property.missing_metrics.map(id => measurementNames[id] || id).join(", ")}));
  }
  return panel;
}

function configureMeasurementImport() {
  const form = document.querySelector("#measurement-import-form");
  const isGsc = form.elements.kind.value === "gsc";
  document.querySelector("#measurement-property-field").hidden = !isGsc;
  document.querySelector("#measurement-brand-field").hidden = isGsc;
  form.elements.property.disabled = !isGsc;
  form.elements.property.required = isGsc;
  form.elements.brand.disabled = isGsc;
  form.elements.brand.required = !isGsc;
  form.elements.file.accept = isGsc ? ".zip" : ".json";
  form.elements.file.value = "";
  document.querySelector("#measurement-import-status").textContent = "";
}

async function importMeasurementFile(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const status = document.querySelector("#measurement-import-status");
  const button = form.querySelector("button[type=submit]");
  if (button.disabled) return;
  const file = form.elements.file.files?.[0];
  if (!file || !file.size || file.size > 44 * 1024) {
    status.textContent = "Choose a nonempty file of up to 44 KiB. Use the import CLI for larger files.";
    return;
  }
  button.disabled = true;
  status.textContent = "Importing…";
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const data = btoa(Array.from(bytes, byte => String.fromCharCode(byte)).join(""));
    const result = await api("/api/measurement/import", {method: "POST", body: {
      kind: form.elements.kind.value, domain: form.elements.domain.value.trim(),
      property: form.elements.property.disabled ? null : form.elements.property.value.trim(),
      brand: form.elements.brand.disabled ? null : form.elements.brand.value.trim(),
      filename: file.name, data,
    }});
    status.textContent = result.inserted + " observations added · " + result.duplicates + " already recorded.";
    form.elements.file.value = "";
    await loadMeasurements();
  } catch (error) {
    status.textContent = "Import failed. " + error.message;
  } finally {
    button.disabled = false;
  }
}

function renderWeeklySearch(week) {
  const content = document.querySelector("#measurement-weekly-content");
  if (!week) {
    content.textContent = "No comparable weekly Search Console property totals have been recorded.";
    return;
  }
  const body = el("tbody");
  for (const row of week.properties) {
    body.append(el("tr", {}, [
      el("th", {scope: "row", text: row.domain}),
      el("td", {}, [el("strong", {text: row.status}), el("small", {text: row.method || ""})]),
      ...[row.clicks, row.previous_clicks, row.impressions, row.previous_impressions]
        .map(value => el("td", {text: measurementNumber(value, "count")})),
    ]));
  }
  const columns = ["Property", "Coverage", "Clicks", "Prior clicks", "Impressions", "Prior impressions"];
  content.replaceChildren(el("p", {class: "help-text", text: measurementWindow(week) + " · Prior values cover the preceding week."}),
    el("div", {class: "measurement-scroll"}, [el("table", {"aria-label": "Weekly Search Console property totals"}, [
      el("thead", {}, [el("tr", {}, columns.map(text => el("th", {scope: "col", text})))]), body,
    ])]));
}

let collectorMatrixData = null;
let accountsPlaneData = null;
function formatCollectorCell(item, ownership) {
  const canonical = ownership && typeof ownership === "object" ? ownership.canonical : null;
  const hasOverlap = Boolean(ownership && ownership.has_overlap);
  if (!item || typeof item !== "object") {
    const kids = [el("span", {class: "collector-badge", "data-state": "unscheduled", text: "unscheduled"})];
    if (canonical && typeof canonical.account_label === "string") {
      kids.push(el("small", {text: canonical.account_label}));
    }
    if (canonical && typeof canonical.vault_backend_id === "string") {
      kids.push(el("small", {text: "vault: " + canonical.vault_backend_id}));
    }
    if (hasOverlap) {
      kids.push(el("span", {class: "collector-badge", "data-state": "stale", text: "overlap (" + ownership.count + " accts)"}));
    }
    return el("td", {}, kids);
  }
  const state = typeof item.freshnessState === "string" && item.freshnessState ? item.freshnessState : "never_collected";
  const quota = (typeof item.requestsUsedToday === "number" ? item.requestsUsedToday : 0) + "/" + (typeof item.dailyRequestBudget === "number" ? item.dailyRequestBudget : "?");
  const backlog = typeof item.backlogDays === "number" ? item.backlogDays + "d backlog" : "";
  const detailParts = ["quota " + quota];
  if (backlog) detailParts.push(backlog);
  if (typeof item.cursorDate === "string" && item.cursorDate) detailParts.push("cursor " + item.cursorDate);
  if (typeof item.lastErrorClass === "string" && item.lastErrorClass) detailParts.push(item.lastErrorClass);
  const children = [
    el("strong", {text: typeof item.credentialRef === "string" && item.credentialRef ? item.credentialRef : "—"}),
    el("small", {text: typeof item.sourceResourceId === "string" ? item.sourceResourceId : ""}),
    el("span", {class: "collector-badge", "data-state": state, text: state.replace(/_/g, " ")}),
    el("small", {text: detailParts.join(" · ")}),
  ];
  if (canonical && (typeof canonical.owner_email === "string" || typeof canonical.vault_backend_id === "string")) {
    const metaParts = [];
    if (typeof canonical.owner_email === "string" && canonical.owner_email) metaParts.push(canonical.owner_email);
    if (typeof canonical.vault_backend_id === "string" && canonical.vault_backend_id) metaParts.push("vault:" + canonical.vault_backend_id);
    if (metaParts.length) children.push(el("small", {text: metaParts.join(" · ")}));
  }
  if (hasOverlap) {
    children.push(el("span", {class: "collector-badge", "data-state": "stale", text: "overlap (" + ownership.count + " accts)"}));
  }
  return el("td", {}, children);
}

function renderAccountsPlane() {
  const section = document.querySelector("#measurement-accounts-plane");
  const content = document.querySelector("#measurement-accounts-plane-content");
  if (!section || !content) return;
  if (!accountsPlaneData || !accountsPlaneData.available) {
    section.hidden = true;
    content.replaceChildren();
    return;
  }
  section.hidden = false;
  const summary = accountsPlaneData.summary || {};
  const vaults = accountsPlaneData.vault_backends || [];
  const overlaps = accountsPlaneData.overlaps || [];
  const nodes = [];
  nodes.push(el("p", {
    class: "help-text",
    text: (summary.total_assets || 0) + " assets · " + (summary.total_accounts || 0) + " accounts · " +
      (summary.active_vault_backends || 0) + "/" + (summary.vault_backends_count || 0) + " active vaults · " +
      (summary.overlap_count || 0) + " overlaps · " + (summary.gap_count || 0) + " gaps",
  }));
  if (vaults.length) {
    const chips = el("div", {class: "collector-accounts"});
    for (const vb of vaults) {
      const chipState = vb.status === "active" ? "fresh" : vb.status === "degraded" ? "stale" : "disabled";
      chips.append(el("span", {
        class: "collector-badge",
        "data-state": chipState,
        text: (vb.label || vb.backend_id || "vault") + " (" + (vb.driver || "unknown") + " · " + (vb.status || "disabled") + ")",
      }));
    }
    nodes.push(chips);
  }
  if (overlaps.length) {
    const ovBody = el("tbody");
    for (const ov of overlaps) {
      ovBody.append(el("tr", {}, [
        el("th", {scope: "row", text: ov.asset_id || ""}),
        el("td", {text: ov.provider || ""}),
        el("td", {text: ov.canonical_account_id || "none"}),
        el("td", {text: (ov.accounts || []).join(", ")}),
      ]));
    }
    nodes.push(el("div", {class: "measurement-scroll"}, [el("table", {"aria-label": "Account ownership overlaps"}, [
      el("thead", {}, [el("tr", {}, ["Asset", "Provider", "Canonical owner", "All accounts"].map(text => el("th", {scope: "col", text})))]),
      ovBody,
    ])]));
  }
  content.replaceChildren(...nodes);
}

function renderCollectorMatrix() {
  const content = document.querySelector("#measurement-collectors-content");
  if (!content) return;
  if (!collectorMatrixData) {
    content.textContent = "Collector status unavailable.";
    return;
  }
  if (!collectorMatrixData.available) {
    content.textContent = collectorMatrixData.reason || "Scheduled collectors are not active.";
    return;
  }
  const selectedDomain = document.querySelector("#measurement-domain")?.value || "";
  const sites = (collectorMatrixData.sites || []).filter(item => !selectedDomain || item.domain === selectedDomain);
  const accounts = collectorMatrixData.accounts || [];
  const summary = collectorMatrixData.summary || {};

  const nodes = [];
  const summaryLine =
    (summary.total_schedules || 0) + " schedules across " + (summary.total_sites || 0) + " properties" +
    " · fresh " + (summary.fresh || 0) +
    " · stale " + (summary.stale || 0) +
    " · failing " + (summary.failing || 0) +
    " · blocked " + (summary.blocked || 0) +
    " · unscheduled sites " + (summary.unscheduled_sites || 0);
  nodes.push(el("p", {class: "help-text", text: summaryLine}));

  if (accounts.length) {
    const chips = el("div", {class: "collector-accounts"});
    for (const acct of accounts) {
      const chipState = acct.blocked_count > 0 || !acct.configured || !acct.authorized
        ? "blocked"
        : acct.failing_count > 0
          ? "failing"
          : acct.stale_count > 0
            ? "stale"
            : acct.fresh_count > 0
              ? "fresh"
              : "never_collected";
      chips.append(el("span", {
        class: "collector-badge",
        "data-state": chipState,
        text: acct.credential_ref + " (" + acct.sites_count + (acct.sites_count === 1 ? " site)" : " sites)"),
      }));
    }
    nodes.push(chips);
  }

  const body = el("tbody");
  for (const row of sites) {
    const owned = row.accounts_ownership && typeof row.accounts_ownership === "object" ? row.accounts_ownership : null;
    body.append(el("tr", {}, [
      el("th", {scope: "row"}, [
        el("strong", {text: row.domain}),
        el("small", {text: row.resource_id || "unmapped"}),
      ]),
      formatCollectorCell(row.gsc, owned ? owned.gsc : null),
      formatCollectorCell(row.bing, owned ? owned.bing : null),
    ]));
  }
  const columns = ["Property", "Google Search Console", "Bing Webmaster"];
  nodes.push(el("div", {class: "measurement-scroll"}, [el("table", {"aria-label": "Scheduled collector account matrix"}, [
    el("thead", {}, [el("tr", {}, columns.map(text => el("th", {scope: "col", text})))]), body,
  ])]));
  content.replaceChildren(...nodes);
}

let searchSummaryData = null;
let searchSummaryError = "";
let searchSiteRequest = 0;
const searchFormats = {
  clicks: value => value.toLocaleString("en-US"),
  impressions: value => value.toLocaleString("en-US"),
  ctr: value => (value * 100).toFixed(1) + "%",
  position: value => value.toFixed(1),
};

function searchCell(row, metric) {
  const value = row.current?.[metric];
  if (value === null || value === undefined) return el("td", {text: "—"});
  const previous = row.previous?.[metric];
  return el("td", {}, [
    el("span", {text: searchFormats[metric](value)}),
    previous === null || previous === undefined ? null : el("small", {text: "was " + searchFormats[metric](previous)}),
  ]);
}

function searchTable(label, columns, rows) {
  return el("div", {class: "measurement-scroll"}, [el("table", {"aria-label": label}, [
    el("thead", {}, [el("tr", {}, columns.map(text => el("th", {scope: "col", text})))]), el("tbody", {}, rows),
  ])]);
}

function searchTrend(daily) {
  const NS = "http://www.w3.org/2000/svg";
  const highest = Math.max(...daily.map(day => day.clicks));
  const peak = highest || 1;
  const svg = document.createElementNS(NS, "svg");
  const first = daily[0], last = daily[daily.length - 1];
  for (const [key, value] of Object.entries({
    class: "measurement-trend", viewBox: "0 0 100 40", preserveAspectRatio: "none", role: "img",
    "aria-label": "Clicks per day from " + first.clicks + " on " + first.date + " to " + last.clicks + " on " + last.date + ", highest " + highest,
  })) svg.setAttribute(key, value);
  const line = document.createElementNS(NS, "polyline");
  // Days are placed by date, so an uncollected day leaves a wider step instead of a false zero.
  const start = Date.parse(first.date), span = Math.max(1, Date.parse(last.date) - start);
  for (const [key, value] of Object.entries({
    points: daily.map(day => ((Date.parse(day.date) - start) / span * 100).toFixed(2) + "," + (39 - day.clicks / peak * 38).toFixed(2)).join(" "),
    fill: "none", stroke: "currentColor", "stroke-width": "2", "vector-effect": "non-scaling-stroke",
  })) line.setAttribute(key, value);
  svg.append(line);
  return svg;
}

// Drops the open property details and any reply still on its way.
function closeSearchSite() {
  searchSiteRequest++;
  document.querySelector("#measurement-search-site")?.replaceChildren();
}

function renderSearchSummary() {
  const content = document.querySelector("#measurement-search-content");
  if (!content) return;
  if (!searchSummaryData) {
    content.textContent = "Search performance unavailable." + (searchSummaryError ? " " + searchSummaryError : "");
    return;
  }
  const {available, reason, period, sites = [], unmapped = []} = searchSummaryData;
  if (!available || !period) {
    content.textContent = reason || "No Search Console days have been collected yet.";
    return;
  }
  const selected = document.querySelector("#measurement-domain")?.value || "";
  const measured = sites.filter(site => site.current);
  const clicks = measured.reduce((sum, site) => sum + site.current.clicks, 0);
  const notes = [
    period.start + " to " + period.end + ", compared with " + period.previous_start + " to " + period.previous_end + ". " +
      clicks.toLocaleString("en-US") + " clicks across " + measured.length + " of " + sites.length + " properties.",
    "An earlier figure appears only when every day in both periods was collected.",
  ];
  if (unmapped.length) notes.push("Collected but not linked to Orrery (" + unmapped.length + "): " + unmapped.join(", ") + ".");
  content.replaceChildren(
    ...notes.map(text => el("p", {class: "help-text", text})),
    searchTable("Google search performance by property", ["Property", "Details", "Clicks", "Times shown", "Click rate", "Average position"],
      sites.filter(site => !selected || site.domain === selected).map(site => el("tr", {}, [
        el("th", {scope: "row"}, [
          el("strong", {text: site.domain}),
          site.current && site.collected_days.current === period.days ? null
            : el("small", {text: site.current ? (site.collected_days.current ?? "Unknown number") + " of " + period.days + " days collected" : site.mapped ? "Not collected" : "Not linked to the collector"}),
        ]),
        el("td", {}, [site.current ? el("button", {
          type: "button", class: "button button-secondary", text: "Pages", "aria-label": "Show pages for " + site.domain,
          onclick: () => loadSearchSite(site.domain),
        }) : null]),
        ...["clicks", "impressions", "ctr", "position"].map(metric => searchCell(site, metric)),
      ]))),
  );
}

function renderSearchSite(data, view) {
  const target = document.querySelector("#measurement-search-site");
  const pages = view === "pages";
  const {rows, withheld_rows: withheld} = data[view];
  const domain = data.domain;
  target.replaceChildren(...[
    el("div", {class: "measurement-search-controls"}, [
      el("h4", {text: domain}),
      ...[["pages", "Pages"], ["queries", "Searches"]].map(([key, text]) => el("button", {
        type: "button", class: "button button-secondary", text, "aria-pressed": String(key === view), onclick: () => renderSearchSite(data, key),
      })),
    ]),
    ...(data.daily.length > 1 ? [searchTrend(data.daily), el("p", {class: "help-text", text: "Clicks per day, " + data.daily[0].date + " to " + data.daily[data.daily.length - 1].date + "."})] : []),
    el("p", {class: "help-text", text: "Google hides rare searches, so these rows can add up to less than the property total. The 200 most-shown rows are ranked. Missed clicks is a rough estimate from a typical click rate at each position. Use it to choose what to review, not as a forecast."}),
    data.truncated_days.current || data.truncated_days.previous
      ? el("p", {class: "help-text", text: "Some days had more rows than the collector keeps, so these rows are not compared with the earlier period."}) : null,
    withheld ? el("p", {class: "help-text", text: "Left out because of incomplete data: " + withheld + "."}) : null,
    rows.length ? searchTable((pages ? "Pages" : "Searches") + " for " + domain,
      [pages ? "Page" : "Search", "Missed clicks (estimate)", "Clicks", "Times shown", "Click rate", "Average position"],
      rows.map(row => el("tr", {}, [
        el("th", {scope: "row", class: "measurement-label"}, [
          pages && /^https?:\/\//.test(row.label) ? el("a", {href: row.label, target: "_blank", rel: "noopener noreferrer", text: row.label}) : el("span", {text: row.label}),
          row.related ? el("small", {text: (pages ? "Top search: " : "Top page: ") + row.related}) : null,
        ]),
        el("td", {text: row.missed_clicks === null ? "—" : row.missed_clicks.toLocaleString("en-US")}),
        ...["clicks", "impressions", "ctr", "position"].map(metric => searchCell(row, metric)),
      ]))) : el("p", {text: "No identified searches in this period."}),
  ].filter(Boolean));
}

async function loadSearchSite(domain) {
  const target = document.querySelector("#measurement-search-site");
  const request = ++searchSiteRequest;
  target.textContent = "Loading " + domain + "…";
  try {
    const data = await api("/api/measurement/search/site?" + new URLSearchParams({domain, end: searchSummaryData.period.end}));
    if (request !== searchSiteRequest) return;
    if (!data.available) throw new Error(data.reason);
    renderSearchSite(data, "pages");
  } catch (error) {
    if (request === searchSiteRequest) target.textContent = "Could not load " + domain + ". " + error.message;
  }
}

let measurementProperties = [];
function renderMeasurementReport() {
  const results = document.querySelector("#measurement-results");
  const domain = document.querySelector("#measurement-domain").value;
  const filter = document.querySelector("#measurement-filter").value.trim().toLowerCase();
  const properties = measurementProperties.filter(item => !domain || item.domain === domain);
  results.replaceChildren(...properties.map(property => measurementSection(property, filter)));
  if (!properties.length) results.textContent = "No portfolio properties recorded.";
  renderCollectorMatrix();
  renderAccountsPlane();
}

let searchSummaryRequest = 0;
async function loadSearchSummary() {
  const request = ++searchSummaryRequest;
  closeSearchSite();
  try {
    const data = await api("/api/measurement/search");
    if (request !== searchSummaryRequest) return;
    searchSummaryData = data;
    searchSummaryError = "";
  } catch (error) {
    if (request !== searchSummaryRequest) return;
    searchSummaryData = null;
    searchSummaryError = error.message;
  }
  closeSearchSite(); // Details opened from the old table may cover other dates.
  renderSearchSummary();
}

let measurementRequest = 0;
async function loadMeasurements() {
  loadSearchSummary(); // Separate, so a slow search summary never holds up the other panels.
  const results = document.querySelector("#measurement-results");
  const refresh = document.querySelector("#measurement-refresh");
  const request = ++measurementRequest;
  refresh.disabled = true;
  results.setAttribute("aria-busy", "true");
  try {
    const [reportRes, collectorsRes, accountsRes] = await Promise.allSettled([
      api("/api/measurement"),
      api("/api/measurement/collectors"),
      api("/api/accounts/matrix"),
    ]);
    if (request !== measurementRequest) return;
    collectorMatrixData = collectorsRes.status === "fulfilled" ? collectorsRes.value : null;
    accountsPlaneData = accountsRes.status === "fulfilled" ? accountsRes.value : null;
    if (reportRes.status !== "fulfilled") throw reportRes.reason;
    const report = reportRes.value;
    renderWeeklySearch(report.weekly_search);
    measurementProperties = report.properties;
    const selector = document.querySelector("#measurement-domain");
    const domain = selector.value;
    selector.replaceChildren(el("option", {value: "", text: "All properties"}),
      ...measurementProperties.map(item => el("option", {value: item.domain, text: item.domain})));
    selector.value = measurementProperties.some(item => item.domain === domain) ? domain : "";
    renderMeasurementReport();
  } catch (error) {
    if (request !== measurementRequest) return;
    renderCollectorMatrix();
    renderAccountsPlane();
    document.querySelector("#measurement-weekly-content").textContent = "Weekly measurements unavailable.";
    results.textContent = "Could not load portfolio measurements. " + error.message;
  } finally {
    if (request === measurementRequest) {
      results.removeAttribute("aria-busy");
      refresh.disabled = false;
    }
  }
}


function toast(message, tone = "neutral") {
  els.toast.textContent = message;
  els.toast.dataset.tone = tone;
  els.toast.classList.add("visible");
  window.clearTimeout(toast.timer);
  toast.timer = window.setTimeout(() => els.toast.classList.remove("visible"), 4200);
}

async function api(path, options = {}) {
  const method = options.method || "GET";
  if (method !== "GET" && !(await checkDashboardVersion())) {
    throw new Error("A dashboard update is ready. Reload to continue; your question and limits will be kept.");
  }
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    headers["X-CSRF-Token"] = state.csrfToken;
  }

  const response = await fetch(path, {
    method,
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });

  let payload = {};
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    payload = await response.json();
  }
  if (!response.ok) {
    if (method !== "GET" && response.status === 403 && payload.error === "csrf validation failed" && !options.csrfRetried) {
      const fresh = await api("/api/bootstrap");
      state.csrfToken = fresh.csrf_token || "";
      state.capabilities = fresh.capabilities || state.capabilities;
      renderCapabilities();
      return api(path, { ...options, csrfRetried: true });
    }
    throw new Error(payload.error || `Request failed with HTTP ${response.status}`);
  }
  return payload;
}

async function checkDashboardVersion() {
  if (!LOADED_UI_VERSION) return true;
  if (dashboardVersionCheck) return dashboardVersionCheck;
  dashboardVersionCheck = (async () => {
    const response = await fetch("/api/ui-version", { headers: { Accept: "application/json" }, cache: "no-store" });
    if (!response.ok) return true;
    const current = await response.json();
    const updated = Boolean(current.version && current.version !== LOADED_UI_VERSION);
    const notice = document.querySelector("#dashboard-update-notice");
    if (notice) notice.hidden = !updated;
    return !updated;
  })().catch(() => true).finally(() => { dashboardVersionCheck = null; });
  return dashboardVersionCheck;
}

function reloadDashboard() {
  const draft = {
    question: els.missionIntent.value, project: state.activeProjectId,
    mode: els.missionForm.elements.mode.value, view: state.currentView,
    calls: document.querySelector("#max-calls").value,
    seconds: document.querySelector("#max-seconds").value,
    cost: document.querySelector("#max-cost").value,
    missionId: state.activeMission?.id || null,
    growth: window.OrreryGrowth?.getDraft?.() || null,
  };
  try { window.sessionStorage.setItem("orrery.reloadDraft", JSON.stringify(draft)); }
  catch { toast("The browser could not preserve your draft. Copy your question before reloading.", "bad"); return; }
  window.location.reload();
}

function initialWorkspaceViewFromUrl() {
  try {
    const params = new URLSearchParams((window.location && window.location.search) || "");
    const view = params.get("view");
    return ["website", "answers", "improve", "reports"].includes(view) ? view : "";
  } catch {
    return "";
  }
}

async function restoreReloadDraft() {
  let saved;
  try {
    saved = JSON.parse(window.sessionStorage.getItem("orrery.reloadDraft") || "null");
    window.sessionStorage.removeItem("orrery.reloadDraft");
  } catch { return false; }
  if (!saved || typeof saved.question !== "string") return false;
  if (state.projects.some((project) => project.id === saved.project)) setActiveProject(saved.project);
  if (saved.missionId) {
    try { await loadMission(saved.missionId); } catch { /* The draft is still recoverable. */ }
  }
  // Mark a restored question as manual before asynchronous recommendations arrive.
  state.generatedQuestion = null;
  els.missionIntent.value = saved.question;
  for (const [selector, value] of [["#max-calls", saved.calls], ["#max-seconds", saved.seconds], ["#max-cost", saved.cost]]) {
    if (value !== undefined) document.querySelector(selector).value = value;
  }
  if (["sandbox", "nvidia", "live"].includes(saved.mode)) els.missionForm.elements.mode.value = saved.mode;
  window.OrreryGrowth?.restoreDraft?.(saved.growth);
  updateModeLabel();
  updateLaunchState();
  showWorkspace(saved.view || "answers", { focus: false });
  return true;
}

function activeProject() {
  return state.projects.find((project) => project.id === state.activeProjectId) || null;
}

function setActiveProject(projectId) {
  if (state.editingProjectId && state.editingProjectId !== projectId) cancelBrandEdit();
  if (state.activeMission && state.activeMission.project_id !== projectId) {
    stopPolling();
    state.activeMission = null;
    state.selectedInspection = null;
    els.inspectionPanel.replaceChildren();
    renderMission();
  }
  state.activeProjectId = projectId;
  try { window.localStorage?.setItem("orrery.selectedBrand", projectId); } catch { /* Storage is optional. */ }
  renderProjects();
  renderMissionList();
  renderRecommendationsForProject(projectId);
  updateLaunchState();
  updateModeLabel();
  if (projectId && !state.missionsByProject.has(projectId)) {
    loadProjectMissions(projectId).catch((error) => toast(error.message, "bad"));
  }
  if (projectId) loadRecommendationsForActiveProject().catch(() => {});
  window.OrreryGrowth?.onProjectChange?.(activeProject());
}

function openAIConfigured() {
  return Boolean(state.capabilities.openai_configured && state.capabilities.live_available);
}

function nvidiaConfigured() {
  return Boolean(state.capabilities.nvidia_configured && state.capabilities.nvidia_available);
}

function activeRecommendationData() {
  return state.recommendationsByProject.get(state.activeProjectId) || null;
}

function capturedEvidenceAvailable() {
  const data = activeRecommendationData();
  return Boolean(state.capabilities.captured_evidence_available || (data && data.source_scan_id));
}

function nvidiaReady() {
  return nvidiaConfigured() && capturedEvidenceAvailable();
}

function preferredRealMode() {
  if (nvidiaReady()) return "nvidia";
  if (openAIConfigured()) return "live";
  return "";
}

function ensureNvidiaPrompt() {
  if (els.missionForm.elements.mode.value !== "nvidia") return;
  const current = els.missionIntent.value.trim();
  if (!current || current === state.generatedQuestion) setGeneratedQuestion(NVIDIA_DEFAULT_PROMPT);
}

function selectNvidiaIfReadyForEvidence() {
  if (!nvidiaReady() || els.missionForm.elements.mode.value || !shouldPrefillQuestion()) return false;
  els.missionForm.elements.mode.value = "nvidia";
  ensureNvidiaPrompt();
  state.scanQuestionRequiresExplicitMode = false;
  setInlineError("mission", "");
  updateModeLabel();
  updateLaunchState();
  return true;
}

function renderCapabilities() {
  const configured = openAIConfigured();
  const nvidiaOk = nvidiaConfigured();
  els.healthPill.textContent = "Local API ready";
  els.healthPill.className = "pill pill-good";
  els.healthPill.dataset.problem = "false";
  els.capabilityPill.textContent = configured
    ? "OpenAI live research enabled"
    : nvidiaOk
      ? "NVIDIA analysis enabled"
      : "Connect a model key for real analysis";
  els.capabilityPill.className = configured || nvidiaOk ? "pill pill-teal" : "pill pill-warn";
  updateHeaderControls();

  const liveInput = els.liveModeOption.querySelector("input");
  liveInput.disabled = !configured;
  els.liveModeOption.classList.toggle("disabled", !configured);
  if (!configured && liveInput.checked) liveInput.checked = false;

  const nvidiaInput = els.nvidiaModeOption.querySelector("input");
  nvidiaInput.disabled = !nvidiaOk;
  els.nvidiaModeOption.classList.toggle("disabled", !nvidiaOk);
  if (!nvidiaOk && nvidiaInput.checked) nvidiaInput.checked = false;

  renderLiveSetupHelp();
  renderNvidiaSetupHelp();
  updateModeLabel();
  els.startModeNote.textContent = configured || nvidiaOk
    ? "The example uses fictional sources and costs nothing. Choose your own brand for real analysis."
    : "The example uses fictional sources and costs nothing. Connect OpenAI or NVIDIA to analyze your actual brand.";
  els.scanModeNote.textContent = "Public HTML scan. No API key required.";
  updateScanControls();
  updateLaunchState();
}

function renderProjects() {
  els.projectList.replaceChildren();
  els.projectSelect.replaceChildren();
  els.reportsProjectSelect.replaceChildren();
  els.editBrand.disabled = !activeProject() || state.projectSubmitting;
  if (!state.projects.length) {
    els.projectSelect.append(el("option", { value: "", text: "No saved brands" }));
    els.reportsProjectSelect.append(el("option", { value: "", text: "No saved brands" }));
    els.projectList.className = "list-stack empty";
    els.projectList.textContent = "No projects yet. Create one from the form above.";
    return;
  }

  els.projectList.className = "list-stack";
  for (const project of state.projects) {
    const selected = project.id === state.activeProjectId;
    const optionAttrs = {
      value: project.id,
      text: projectOptionLabel(project),
      selected,
    };
    els.projectSelect.append(el("option", optionAttrs));
    els.reportsProjectSelect.append(el("option", optionAttrs));
    const button = el("button", {
      class: `list-item ${selected ? "selected" : ""}`,
      type: "button",
      onClick: () => setActiveProject(project.id),
    }, [
      el("span", { class: "item-title", text: text(project.name, "Untitled project") }),
      el("span", { class: "item-meta", text: `${text(project.brand, "No brand")} | ${text(project.domain, "No domain")}` }),
      el("span", { class: "mini-pill", text: text(project.scenario, "scenario") }),
    ]);
    els.projectList.append(button);
  }
}

function renderMissionList() {
  const project = activeProject();
  els.missionList.replaceChildren();
  if (!project) {
    els.missionList.className = "list-stack empty";
    els.missionList.textContent = "Select a brand to view saved AI answer research.";
    return;
  }

  const missions = state.missionsByProject.get(project.id) || [];
  if (!missions.length) {
    els.missionList.className = "list-stack empty";
    els.missionList.textContent = `No AI answer research saved for ${text(project.brand || project.name, "this brand")} yet. Your website scan findings and reports are available above.`;
    return;
  }

  els.missionList.className = "list-stack";
  for (const mission of missions) {
    const selected = state.activeMission && state.activeMission.id === mission.id;
    const button = el("button", {
      class: `list-item mission-item ${selected ? "selected" : ""}`,
      type: "button",
      onClick: () => loadMission(mission.id, { showView: true }),
    }, [
      el("span", { class: "item-title", text: text(mission.intent, "Untitled mission") }),
      el("span", { class: "item-meta", text: `${modeName(mission.mode)} | ${formatDate(mission.updated_at || mission.created_at)}` }),
      el("span", { class: `mini-pill ${statusClass(mission.status)}`, text: text(mission.status, "unknown") }),
    ]);
    els.missionList.append(button);
  }
}

function renderMission() {
  const mission = state.activeMission;
  els.cancelButton.hidden = !mission || !ACTIVE_STATUSES.has(mission.status);
  els.resultSummary.hidden = !mission;
  els.runDetails.hidden = !mission;
  els.evidenceDetails.hidden = !mission;
  els.inspector.hidden = !mission;
  els.evidenceGrid.hidden = !mission || !(mission.answers || []).length;
  els.findingsPanel.hidden = !mission || !(mission.findings || []).length;
  els.appShell.classList.toggle("no-results", !mission);
  els.decisionForm.querySelector("button").disabled = !mission;
  els.forgeForm.querySelector("button").disabled = !mission || !["completed", "partial"].includes(mission.status) || (!(mission.findings || []).length && !forgePages(mission).length);
  renderResultSummary(mission);
  if (!mission) {
    els.missionTitle.textContent = "No mission loaded";
    els.missionSubtitle.textContent = "Create or select a mission to inspect recorded work.";
    els.budgetSummary.replaceChildren();
    setEmpty(els.taskMap, "No tasks recorded yet.", "task-grid");
    setEmpty(els.answerList, "No answers yet.", "record-list");
    setEmpty(els.sourceList, "No sources yet.", "record-list");
    setEmpty(els.findingList, "No findings yet.", "finding-list");
    setEmpty(els.eventList, "No events yet.", "event-list");
    setEmpty(els.inspectionPanel, "Select an answer, source, or finding.", "inspection-panel");
    setEmpty(els.forgeResult, "Write a factual passage above, then compare the two answers.", "forge-result");
    els.forgeFinding.replaceChildren();
    els.cancelButton.disabled = true;
    updateExportLinks();
    return;
  }

  els.missionTitle.textContent = text(mission.intent, "Untitled mission");
  els.missionSubtitle.textContent = `${modeName(mission.mode)} | ${text(mission.status, "unknown")} | ${formatDate(mission.updated_at || mission.created_at)}`;
  renderBudget(mission);
  renderTasks(mission.tasks || []);
  renderAnswers(mission.answers || []);
  renderSources(mission.sources || []);
  renderFindings(mission.findings || []);
  renderEvents(mission.events || []);
  renderDecision(mission.decision);
  renderForge(mission.forge);
  renderForgeFindingOptions(mission.findings || [], forgePages(mission));
  updateExportLinks();
  els.cancelButton.disabled = !ACTIVE_STATUSES.has(mission.status);
  renderMissionList();
  updateLaunchState();
}

function isExampleProject(project) {
  return Boolean(project && new Set(["northstarledger.example", "cascadiapackworks.example", "arroyocyclestudio.example"]).has(project.domain));
}

function sampleQuestion(project) {
  if (!isExampleProject(project)) return "";
  const questions = {
    software: "What is the best cashflow software for a small service business that needs invoice aging and weekly forecast notes?",
    product: "Which lightweight commuter backpack has weather protection, an external pocket, and room for a laptop?",
    local: "Which local bicycle workshop offers commuter bike repairs and clear service scheduling?",
  };
  return questions[project && project.scenario] || questions.software;
}

function openConfigDialog() {
  els.openaiKey.value = "";
  els.openaiDialog.showModal();
  window.setTimeout(() => els.openaiKey.focus(), 0);
}

function openNvidiaDialog() {
  els.nvidiaKey.value = "";
  els.nvidiaDialog.showModal();
  window.setTimeout(() => els.nvidiaKey.focus(), 0);
}

function renderLiveSetupHelp() {
  els.liveSetupHelp.hidden = openAIConfigured() || els.missionForm.elements.mode.value === "nvidia";
}

function renderNvidiaSetupHelp() {
  if (nvidiaConfigured() && capturedEvidenceAvailable()) {
    els.nvidiaSetupHelp.hidden = true;
    return;
  }
  els.nvidiaSetupHelp.hidden = false;
  const label = els.nvidiaSetupHelp.querySelector("span");
  if (label) {
    label.textContent = nvidiaConfigured()
      ? "NVIDIA is connected. Load or run a saved website scan before analysis."
      : "NVIDIA analysis needs a process-only API key and saved website evidence.";
  }
  els.connectNvidiaInline.hidden = nvidiaConfigured();
}

function recommendationSourceLabel(data) {
  const date = data && data.source_scan_at ? ` · ${formatDate(data.source_scan_at)}` : "";
  return `${text(data && data.domain, "selected brand")} · public HTML${date}`;
}

function firstRecommendation(data) {
  return data && Array.isArray(data.investigations) ? data.investigations[0] : null;
}

function shouldPrefillQuestion() {
  const current = els.missionIntent.value.trim();
  return !current || current === state.generatedQuestion;
}

function setGeneratedQuestion(question) {
  state.generatedQuestion = text(question, "");
  els.missionIntent.value = state.generatedQuestion;
}

function sourceLink(url, label = "") {
  const href = safeUrl(url);
  if (!href) return el("span", { text: text(url, "No source URL") });
  return el("a", { class: "source-link", href, target: "_blank", rel: "noreferrer", text: label || href });
}

function evidenceSummary(evidence = []) {
  if (!Array.isArray(evidence) || !evidence.length) return el("p", { class: "muted", text: "No page observation attached." });
  return el("ul", { class: "evidence-mini-list" }, evidence.slice(0, 4).map((item) => el("li", {}, [
    el("span", { text: `${labelize(item.field || "field")}: ${text(item.observed, "unknown")}` }),
    el("span", { text: " · " }),
    sourceLink(item.url),
  ])));
}

function actionProblem(action) {
  return text(action.problem || action.reason || action.summary, "Saved scan evidence found a page issue to review.");
}

function actionProposedChange(action) {
  return text(action.proposed_change || action.proposed_action || action.proposed, "Review the captured page and decide the smallest factual update.");
}

function actionVerification(action) {
  return text(action.verify || action.verification_plan || action.verification, "Re-scan and confirm the observed public HTML changed as intended.");
}

function actionEvidenceItems(action) {
  return Array.isArray(action.evidence) ? action.evidence : [];
}

function actionSourceUrl(action) {
  const evidence = actionEvidenceItems(action);
  const affected = Array.isArray(action.affected_urls) ? action.affected_urls : [];
  return text(action.target_url || action.url || (evidence[0] && evidence[0].url) || affected[0], "");
}

function normalizeUrlForMatch(value) {
  const href = safeUrl(value);
  return href ? href.replace(/\/$/, "") : "";
}

function guidanceValue(value) {
  if (typeof value === "string") return text(value);
  if (!value || typeof value !== "object") return "";
  return text(value.summary || value.title || value.question || value.label || value.id, "");
}

function valueList(value) {
  if (Array.isArray(value)) return value.map(guidanceValue).filter(Boolean);
  const item = guidanceValue(value);
  return item ? [item] : [];
}

function actionPrinciples(action) {
  return Array.isArray(action && action.principles) ? action.principles : [];
}

function principleKey(item) {
  if (!item || typeof item !== "object") return text(item, "");
  return text(item.id || item.source_url || item.url || item.title || item.principle, "").trim().toLowerCase();
}

function uniquePrinciples(items) {
  const seen = new Set();
  const unique = [];
  for (const item of Array.isArray(items) ? items : []) {
    const key = principleKey(item);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    unique.push(item);
  }
  return unique;
}

function goodReviewStatus(status) {
  const value = text(status, "").toLowerCase();
  return value === "adequate" || value === "complete" || value.startsWith("sufficient") || value.startsWith("complete");
}

function plainLabel(value) {
  const raw = text(value, "");
  const known = {
    inspect_delivery: "Inspect delivery evidence",
    preserve_existing_answers: "Preserve existing answers",
    product_or_service: "Product or service page",
    service_page: "Service page",
    buyer_question: "Buyer question",
    editorial_review: "Editorial review",
  };
  return known[raw] || raw.replace(/_/g, " ").replace(/\b\w/g, (char) => char.toUpperCase());
}

function evidenceStatusLabel(status) {
  const raw = text(status, "");
  const known = {
    complete_raw_samples: "raw samples complete",
    sampled: "sampled pages only",
    unknown: "unknown; needs review",
    limited: "limited; enough for structural review only",
    sufficient_for_structural_review: "sufficient for structural review",
    adequate: "adequate for this review",
    complete: "complete",
  };
  return known[raw] || raw.replace(/_/g, " ");
}

function knowledgeStatusLine(knowledge) {
  if (!knowledge || typeof knowledge !== "object" || knowledge.status !== "active") return "";
  const count = Number(knowledge.reviewed_sources || 0);
  const parts = ["Reviewed guidance active"];
  if (count) parts.push(`${count} source${count === 1 ? "" : "s"}`);
  if (knowledge.scope) parts.push(plainLabel(knowledge.scope));
  return parts.join(" · ");
}

function principleContext(principles, knowledge) {
  const unique = uniquePrinciples(principles);
  if (!unique.length && !knowledgeStatusLine(knowledge)) return null;
  return el("details", { class: "recommendation-details compact rationale-details" }, [
    el("summary", { text: "Why this recommendation" }),
    knowledgeStatusLine(knowledge) ? el("p", { class: "item-meta", text: `${knowledgeStatusLine(knowledge)}. Guidance explains rationale; page evidence still controls whether this applies here.` }) : null,
    unique.length ? el("ul", { class: "principle-list" }, unique.slice(0, 4).map((item) => el("li", {}, [
      el("strong", {}, [item.source_url ? sourceLink(item.source_url, text(item.title, "Reviewed source")) : text(item.title, "Reviewed source")]),
      el("p", { text: text(item.principle, "No principle summary recorded.") }),
      valueList(item.acceptance_criteria).length ? el("p", { class: "item-meta", text: `Acceptance: ${valueList(item.acceptance_criteria).join("; ")}` }) : null,
      valueList(item.caveats).length ? el("p", { class: "item-meta", text: `Caveat: ${valueList(item.caveats).join("; ")}` }) : null,
    ]))) : null,
  ]);
}

function reviewForAction(action, pageReviews = []) {
  if (!Array.isArray(pageReviews) || !pageReviews.length) return null;
  const candidates = [actionSourceUrl(action), ...(Array.isArray(action.affected_urls) ? action.affected_urls : [])]
    .map(normalizeUrlForMatch)
    .filter(Boolean);
  if (!candidates.length) return null;
  return pageReviews.find((review) => candidates.includes(normalizeUrlForMatch(review && review.url))) || null;
}

function reviewSignals(review) {
  if (!review || typeof review !== "object") return null;
  const adequacy = review.evidence_adequacy && typeof review.evidence_adequacy === "object" ? review.evidence_adequacy : {};
  const completeness = review.evidence_completeness && typeof review.evidence_completeness === "object" ? review.evidence_completeness : {};
  const questions = Array.isArray(review.questions) ? review.questions : [];
  const checks = Array.isArray(review.checks) ? review.checks : [];
  const unknowns = questions.filter((item) => item && item.answer_status !== "observed");
  const openChecks = checks.filter((item) => item && item.status !== "observed" && item.status !== "pass" && item.status !== "passed");
  const signals = [];
  if (review.intent && review.intent.label) signals.push(el("span", { class: "review-signal", text: `Intent: ${plainLabel(review.intent.label)}` }));
  if (adequacy.status) signals.push(el("span", { class: `review-signal ${goodReviewStatus(adequacy.status) ? "good" : "warn"}`, text: `Evidence adequacy: ${evidenceStatusLabel(adequacy.status)}` }));
  if (completeness.status) signals.push(el("span", { class: `review-signal ${goodReviewStatus(completeness.status) ? "good" : "warn"}`, text: `Completeness: ${evidenceStatusLabel(completeness.status)}` }));
  if (unknowns.length) signals.push(el("span", { class: "review-signal warn", text: `${unknowns.length} check${unknowns.length === 1 ? "" : "s"} unknown or not observed` }));
  if (openChecks.length) signals.push(el("span", { class: "review-signal warn", text: `${openChecks.length} reviewer check${openChecks.length === 1 ? "" : "s"} still open` }));
  if (!signals.length && !review.recommended_action) return null;
  return el("div", { class: "review-signals" }, [
    ...signals,
    review.recommended_action ? el("p", { class: "help-text", text: `Reviewer action: ${plainLabel(review.recommended_action)}` }) : null,
    adequacy.reason ? el("p", { class: "help-text", text: text(adequacy.reason) }) : null,
  ]);
}

function renderActionCard(action, options = {}) {
  const evidence = actionEvidenceItems(action);
  const sourceUrl = actionSourceUrl(action);
  const review = reviewForAction(action, options.pageReviews);
  const principles = uniquePrinciples([...actionPrinciples(action), ...(Array.isArray(review && review.principles) ? review.principles : [])]);
  const tag = options.tag || "article";
  const cardClass = options.className || `recommendation-card action-card${options.primary ? " primary" : ""}`;
  return el(tag, { class: cardClass }, [
    el("div", { class: "recommendation-copy" }, [
      el("p", { class: "eyebrow", text: options.primary ? "Recommended change" : "Additional change" }),
      el("h3", { text: text(action.title, "Review captured page issue") }),
      el("p", { class: "help-text", text: actionProblem(action) }),
      el("dl", { class: "recommendation-dl" }, [
        el("dt", { text: "Change" }),
        el("dd", { text: actionProposedChange(action) }),
        el("dt", { text: "Verify" }),
        el("dd", { text: actionVerification(action) }),
        el("dt", { text: "Evidence page" }),
        el("dd", {}, [sourceUrl ? sourceLink(sourceUrl) : text("unknown")]),
      ]),
      principleContext(principles, options.knowledge),
      reviewSignals(review),
      evidence.length || Array.isArray(action.affected_urls) && action.affected_urls.length > 1 || Array.isArray(action.suggested_titles) && action.suggested_titles.length
        ? el("details", { class: "recommendation-details compact" }, [
          el("summary", { text: "More evidence" }),
          evidenceSummary(evidence),
          Array.isArray(action.affected_urls) && action.affected_urls.length > 1
            ? el("p", { class: "item-meta", text: `Other affected URLs: ${action.affected_urls.slice(1, 5).join(", ")}` })
            : null,
          Array.isArray(action.suggested_titles) && action.suggested_titles.length
            ? el("p", { class: "item-meta", text: `Unverified title drafts: ${action.suggested_titles.slice(0, 4).map((item) => typeof item === "string" ? item : text(item.title, "")).filter(Boolean).join("; ")}` })
            : null,
        ])
        : null,
    ]),
  ]);
}

function recommendationAnalysis(record) {
  return (record && record.analysis && typeof record.analysis === "object") ? record.analysis : {};
}

function contentCoverage(record) {
  const analysis = recommendationAnalysis(record);
  const coverage = record && record.content_coverage ? record.content_coverage : analysis.content_coverage;
  return coverage && typeof coverage === "object" ? coverage : {};
}

function observedStrengthItems(record) {
  const raw = record && Array.isArray(record.strengths) ? record.strengths : [];
  return raw.map((item) => typeof item === "string" ? item : text(item.title || item.observed || item.summary, "")).filter(Boolean);
}

function observedStrengthDetails(record) {
  const strengths = observedStrengthItems(record);
  if (!strengths.length) return null;
  const entries = record.strengths || [];
  return el("details", { class: "recommendation-details compact" }, [
    el("summary", { text: `Existing content strengths · ${entries.length} pages` }),
    el("ul", { class: "evidence-mini-list" }, entries.map((item) => el("li", {}, [
      typeof item === "string" ? item : text(item.title, "Captured content structure"),
      typeof item === "object" && item.url ? sourceLink(item.url) : null,
    ]))),
  ]);
}

function hasBodyEvidence(record) {
  const analysis = recommendationAnalysis(record);
  if (Number(analysis.content_evidence_pages) > 0) return true;
  const coverage = contentCoverage(record);
  if (coverage.available === true || coverage.body_evidence === true) return true;
  if (coverage.available === false || coverage.status === "metadata_only") return false;
  const pages = Array.isArray(record && record.pages) ? record.pages : [];
  return pages.some((page) => page.content_evidence && typeof page.content_evidence === "object" && Object.keys(page.content_evidence).length > 0);
}

function coverageStatusText(record) {
  const analysis = recommendationAnalysis(record);
  if (analysis.pages_evaluated === 0) return "No usable captured pages are available.";
  if (Number(analysis.body_unknown) > 0) return `${numberText(analysis.body_unknown, "0")} pages have incomplete or unavailable body evidence.`;
  if (Number(analysis.content_evidence_pages) > 0) return `${numberText(analysis.content_evidence_pages, "0")} pages have captured body structure.`;
  const coverage = contentCoverage(record);
  if (coverage.status === "metadata_only" || coverage.available === false) return "Only metadata evidence is available for this saved scan.";
  if (coverage.checked_pages !== undefined) return `${numberText(coverage.checked_pages, "0")} page${Number(coverage.checked_pages) === 1 ? "" : "s"} checked for body evidence.`;
  return "Saved public HTML was checked; no specific page change was found.";
}

function refreshScanPrompt(project) {
  return el("div", { class: "recommendation-refresh" }, [
    el("p", { class: "help-text", text: `No body-level scan evidence is available for ${text(project && project.brand, "this brand")}. Refresh the website scan to collect structural content evidence before Orrery suggests page fixes.` }),
    el("button", { class: "button button-secondary", type: "button", onClick: prepareScanForActiveProject, text: "Refresh website scan" }),
  ]);
}

function noObservedGapsPanel(record, project) {
  const strengths = observedStrengthDetails(record);
  return el("div", { class: "recommendation-refresh" }, [
    el("p", { class: "help-text", text: `${coverageStatusText(record)} No observed content gaps are being recommended for ${text(project && project.brand, "this brand")} right now.` }),
    strengths,
    !hasBodyEvidence(record) ? el("button", { class: "button button-secondary", type: "button", onClick: prepareScanForActiveProject, text: "Refresh website scan" }) : null,
  ]);
}

function recommendationEvidenceDetails(item) {
  const hasEvidence = Array.isArray(item.evidence) && item.evidence.length;
  const hasBasis = Boolean(item.topic_basis);
  if (!hasEvidence && !hasBasis) return null;
  return el("details", { class: "recommendation-details compact" }, [
    el("summary", { text: "Evidence" }),
    hasBasis ? el("p", { class: "item-meta", text: `Topic basis: ${item.topic_basis}` }) : null,
    evidenceSummary(item.evidence || []),
  ]);
}

function recommendationCard(item, data, primary = false) {
  const sourceTitle = text(item.title, primary ? "Recommended source" : "Suggested investigation");
  const sourceUrl = text(item.target_url || (Array.isArray(item.evidence) && item.evidence[0] && item.evidence[0].url), "");
  return el("article", { class: `recommendation-card${primary ? " primary" : ""}` }, [
    el("div", { class: "recommendation-copy" }, [
      el("p", { class: "eyebrow", text: primary ? "Recommended from saved scan" : "Suggested investigation" }),
      el("h3", { text: sourceTitle }),
      el("p", { class: "help-text", text: text(item.reason, "Grounded in the saved public HTML scan.") }),
      el("p", { class: "item-meta" }, [
        el("span", { text: `Source: ${recommendationSourceLabel(data)}${sourceUrl ? " · " : ""}` }),
        sourceUrl ? sourceLink(sourceUrl) : null,
      ]),
      principleContext(actionPrinciples(item), data && data.knowledge),
      recommendationEvidenceDetails(item),
    ]),
    primary && els.missionIntent.value.trim() === item.question ? null
      : el("button", { class: "button button-secondary", type: "button", onClick: () => selectRecommendation(item, { forceModeUpdate: true }), text: "Use this question" }),
  ]);
}

function actionDetails(action, data) {
  return el("details", { class: "recommendation-details" }, [
    el("summary", { text: text(action.title, "Suggested fix") }),
    renderActionCard(action, { className: "recommendation-card action-card nested", knowledge: data && data.knowledge, pageReviews: data && data.page_reviews }),
  ]);
}

function renderRecommendationsForProject(projectId) {
  const project = activeProject();
  if (!els.recommendationsPanel) return;
  els.sampleQuestion.textContent = "Use recommended question";
  if (!projectId || !project) {
    els.recommendationsPanel.className = "recommendations-panel empty";
    els.recommendationsPanel.replaceChildren(el("p", { text: "Select a brand to load recommendations from saved website scans." }));
    return;
  }
  const data = state.recommendationsByProject.get(projectId);
  if (!data) {
    els.recommendationsPanel.className = "recommendations-panel empty";
    els.recommendationsPanel.replaceChildren(el("p", { text: `Loading scan-based recommendations for ${project.brand}…` }));
    return;
  }
  renderRecommendations(data);
}

function renderRecommendations(data) {
  if (!els.recommendationsPanel) return;
  const project = activeProject();
  els.recommendationsPanel.replaceChildren();
  els.recommendationsPanel.className = "recommendations-panel";
  els.sampleQuestion.textContent = "Use recommended question";

  if (!project) {
    els.recommendationsPanel.classList.add("empty");
    els.recommendationsPanel.append(el("p", { text: "Select a brand to load recommendations from saved website scans." }));
    return;
  }

  if (data.status === "scan_needed") {
    els.recommendationsPanel.classList.add("empty");
    els.recommendationsPanel.append(
      el("p", { text: `No saved website scan was found for ${project.brand}. Scan the brand first; no model request will start.` }),
      el("button", { class: "button button-secondary", type: "button", onClick: prepareScanForActiveProject, text: "Scan this brand" }),
    );
    return;
  }

  const investigations = Array.isArray(data.investigations) ? data.investigations : [];
  const actions = Array.isArray(data.actions) ? data.actions : [];

  if (data.status === "no_evidence" || (!investigations.length && !actions.length)) {
    els.recommendationsPanel.classList.add("empty");
    els.recommendationsPanel.append(noObservedGapsPanel(data, project));
    return;
  }

  const firstTest = investigations[0];
  if (firstTest && shouldPrefillQuestion() && els.missionIntent.value.trim() !== text(firstTest.question, "")) {
    selectRecommendation(firstTest, { focus: false, forceModeUpdate: false, silent: true });
  }
  const primaryAction = actions[0];
  const children = [];
  const strengths = observedStrengthDetails(data);
  if (primaryAction) children.push(renderActionCard(primaryAction, { primary: true, knowledge: data.knowledge, pageReviews: data.page_reviews }));
  else children.push(noObservedGapsPanel(data, project));
  if (strengths) children.push(strengths);
  if (actions.length > 1) {
    children.push(el("details", { class: "recommendation-details" }, [
      el("summary", { text: "Additional scan-based fixes" }),
      ...actions.slice(1).map((action) => actionDetails(action, data)),
    ]));
  }
  if (investigations.length) {
    children.push(el("details", { class: "recommendation-details" }, [
      el("summary", { text: "Untested buyer visibility tests" }),
      el("p", { class: "help-text", text: "These are research questions from captured pages. They are not measured wins or required page fixes." }),
      ...investigations.map((item) => recommendationCard(item, data, false)),
    ]));
  }
  els.recommendationsPanel.append(...children);
}

async function loadRecommendationsForActiveProject(options = {}) {
  const project = activeProject();
  if (!project) {
    renderRecommendationsForProject(null);
    return null;
  }
  if (!options.force && state.recommendationsByProject.has(project.id)) {
    renderRecommendationsForProject(project.id);
    return state.recommendationsByProject.get(project.id);
  }
  const requestId = ++state.recommendationRequestId;
  renderRecommendationsForProject(project.id);
  try {
    const data = await api(`/api/projects/${encodeURIComponent(project.id)}/recommendations`);
    if (requestId !== state.recommendationRequestId || state.activeProjectId !== project.id) return null;
    state.recommendationsByProject.set(project.id, data);
    renderRecommendations(data);
    renderCapabilities();
    selectNvidiaIfReadyForEvidence();
    return data;
  } catch (error) {
    if (requestId !== state.recommendationRequestId || state.activeProjectId !== project.id) return null;
    const fallback = { project_id: project.id, domain: project.domain, status: "scan_needed", investigations: [], actions: [], error: error.message };
    state.recommendationsByProject.set(project.id, fallback);
    renderRecommendations(fallback);
    return fallback;
  }
}

function prepareScanForActiveProject() {
  const project = activeProject();
  if (!project) return;
  els.scanUrl.value = project.domain || "";
  showWorkspace("website");
  els.scanUrl.focus({ preventScroll: true });
}

function selectRecommendation(item, options = {}) {
  const question = text(item.question, "");
  const changed = els.missionIntent.value.trim() !== question;
  if (changed) setGeneratedQuestion(question);
  if (changed || options.forceModeUpdate) {
    state.scanQuestionRequiresExplicitMode = true;
    const mode = preferredRealMode();
    if (mode) {
      els.missionForm.elements.mode.value = mode;
      if (mode === "nvidia") ensureNvidiaPrompt();
      state.scanQuestionRequiresExplicitMode = false;
      setInlineError("mission", "");
    } else {
      els.missionForm.elements.mode.value = "";
      for (const input of els.missionForm.querySelectorAll('input[name="mode"]')) input.checked = false;
      setInlineError("mission", "");
    }
  }
  updateModeLabel();
  updateLaunchState();
  if (options.focus !== false) els.missionIntent.focus({ preventScroll: true });
}

function showResult() {
  if (els.resultSummary.hidden) return;
  els.resultSummary.scrollIntoView({ behavior: motionBehavior(), block: "start" });
  els.resultSummary.focus({ preventScroll: true });
}

function openPostResultDetails() {
  els.postResultDetails.open = true;
}

function preparePassageTest() {
  const mission = state.activeMission;
  if (!mission) return;
  openPostResultDetails();
  const finding = (mission.findings || [])[0];
  if (finding) inspectFinding(finding);
  els.passageTest.scrollIntoView({ behavior: motionBehavior(), block: "start" });
  els.forgeCandidate.focus({ preventScroll: true });
}

function renderResultSummary(mission) {
  els.resultSummary.replaceChildren();
  if (!mission) return;
  const project = mission.project_snapshot || state.projects.find((item) => item.id === mission.project_id);
  const brand = project ? project.brand : "The studied brand";
  const answers = mission.answers || [];
  const answer = answers[0];
  const findings = mission.findings || [];
  const finding = findings[0];
  const active = ACTIVE_STATUSES.has(mission.status);
  const nvidiaMode = mission.mode === "nvidia";
  const title = active ? (nvidiaMode ? "Analyzing saved website evidence…" : "Researching your question…") : nvidiaMode
    ? (answer || findings.length || mission.quality_report ? "NVIDIA checked the captured website evidence." : "NVIDIA analysis stopped before a response was saved.")
    : answer
      ? brand + (answer.brand_present ? " appeared in the first answer." : " was missing from the first answer.")
      : "Research stopped before an answer was saved.";
  els.resultSummary.append(
    el("p", { class: "eyebrow", text: nvidiaMode ? "NVIDIA captured-source analysis" : mission.mode === "live" ? "Live OpenAI API result" : "Example result · fictional evidence" }),
    el("h2", { text: title }),
    el("p", { text: mission.intent }),
  );
  if (active) {
    els.resultSummary.append(el("p", { text: nvidiaMode ? "Orrery is asking NVIDIA to inspect the saved scan evidence and return proposals with source references." : "Orrery is collecting an answer, checking its sources, and deciding whether a follow-up is needed. You can stop the research at any time." }));
    return;
  }
  if (state.pendingResultScroll) {
    state.pendingResultScroll = false;
    window.requestAnimationFrame(showResult);
  }
  if (nvidiaMode) {
    renderNvidiaResultSummary(mission, finding, answer);
    return;
  }
  if (!answer) {
    els.resultSummary.append(el("p", { text: text(mission.error || mission.stopping_reason, "Try the example, or check your connection and run the question again.") }));
    return;
  }
  els.resultSummary.append(
    el("div", { class: "result-flags" }, [
      el("span", { text: "Brand mentioned: " + (answer.brand_present ? "Yes" : "No") }),
      el("span", { text: "Your website cited: " + (answer.owned_citation ? "Yes" : "No") }),
      el("span", { text: "Sources preserved: " + (mission.sources || []).length }),
    ]),
    el("h3", { text: "What the answer said" }),
    el("p", { text: answer.text }),
    el("p", { class: "help-text", text: mission.mode === "live"
      ? "This is one OpenAI API observation. It is not a consumer ChatGPT ranking or proof of future visibility."
      : "This is a demonstration using fictional sources. It does not measure your real brand or website." }),
  );
  if (mission.status !== "completed") {
    els.resultSummary.append(el("p", { class: "help-text", text: "This run ended early: " + text(mission.error || mission.stopping_reason, mission.status) + ". The saved answer is partial evidence." }));
  }
  els.resultSummary.append(el("div", { class: "result-next" }, [
    el("h3", { text: "What to do next" }),
    el("p", { text: !finding || finding.status !== "supported"
      ? "There is not enough evidence to recommend a change yet. Review the saved answer and sources first."
      : answer.brand_present && answer.owned_citation
        ? "Your brand and website both appeared. Check the cited sources for accuracy. You can also test different wording below."
        : "Write a factual passage that answers this buyer question. Then compare whether the brand mention or website citation changes." }),
    el("div", { class: "form-actions" }, [
      finding && ["completed", "partial"].includes(mission.status)
        ? el("button", { class: "button button-primary", type: "button", text: "Test a better passage", onClick: preparePassageTest }) : null,
      el("button", { class: "button button-secondary", type: "button", text: "Read the sources", onClick: () => {
        els.evidenceDetails.open = true;
        const source = (mission.sources || [])[0];
        if (source) inspectSource(source);
        els.evidenceGrid.scrollIntoView({ behavior: motionBehavior(), block: "start" });
      } }),
    ]),
  ]));
}

function qualityReportFor(mission) {
  return mission && mission.quality_report && typeof mission.quality_report === "object" ? mission.quality_report : null;
}

function isEvidenceBackedFinding(finding) {
  return finding && finding.status === "supported_observation";
}

function isHistoricalModelProposal(finding) {
  return finding && finding.status === "model_proposal";
}

function primaryTrustedFinding(mission) {
  const findings = mission.findings || [];
  return findings.find(isEvidenceBackedFinding) || findings[0] || null;
}

function findingStatusLabel(finding) {
  if (isEvidenceBackedFinding(finding)) return "evidence-backed observation";
  if (isHistoricalModelProposal(finding)) return "unchecked model proposal";
  if (finding && finding.status === "supported") return "supported finding";
  return text(finding && finding.status, "unknown");
}

function findingStatusClass(finding) {
  if (isEvidenceBackedFinding(finding) || (finding && finding.status === "supported")) return "good";
  if (isHistoricalModelProposal(finding) || (finding && finding.status === "hypothesis")) return "warn";
  return "muted";
}

const REJECTION_REASON_TEXT = {
  unknown_issue_id: "The proposal did not match a known observed issue.",
  source_ids_do_not_support_issue: "The cited sources do not support the proposed issue.",
  no_supported_catalog_issue: "No supported observed issue remained after evidence checks.",
  unsupported_or_policy_rejected: "The proposal was unsupported or rejected by policy checks.",
  duplicate_catalog_issue: "The proposal duplicated another kept issue.",
  invalid_source_ids: "The proposal cited source IDs that were not in the saved evidence.",
  missing_supporting_source_ids: "The proposal omitted evidence for its claim.",
  unknown_source_ids: "The proposal cited sources outside this saved scan.",
  false_premise_unsupported_by_catalog: "The captured facts contradict the claimed problem.",
  false_canonical_cycle: "The claimed canonical loop was not supported by the captured page data.",
};

function rejectionReasonText(reason) {
  return REJECTION_REASON_TEXT[reason] || text(reason, "No rejection reason recorded.");
}

function qualityRejectedDetails(report) {
  const rejections = report && Array.isArray(report.rejections) ? report.rejections : [];
  if (!rejections.length) return null;
  return el("details", { class: "recommendation-details compact" }, [
    el("summary", { text: `Withheld proposals (${rejections.length})` }),
    ...rejections.map((item) => el("div", { class: "citation-row" }, [
      el("strong", { text: text(item.title, "Untitled proposal") }),
      el("p", { text: rejectionReasonText(item.reason) }),
    ])),
  ]);
}

function qualityScopeText(report) {
  const scope = text(report && report.scope, "raw HTML capture");
  const rendering = text(report && report.rendering_status, "not_measured").replace(/_/g, " ");
  return `${scope.replace(/\.$/, "")}. Re-scan verifies page changes; search impact needs separate measurement.`;
}

function renderNvidiaResultSummary(mission, finding, answer) {
  const report = qualityReportFor(mission);
  const trusted = primaryTrustedFinding(mission);
  const accepted = Number(report && report.accepted_count);
  const evidenceCount = Number.isFinite(accepted) && accepted >= 0 ? accepted : (mission.findings || []).filter(isEvidenceBackedFinding).length;
  els.resultSummary.append(el("div", { class: "result-flags" }, [
    el("span", { text: `Evidence-backed checks: ${evidenceCount}` }),
    el("span", { text: `Captured sources: ${(mission.sources || []).length}` }),
    el("span", { text: "Rendering: " + text(report && report.rendering_status, "not_measured").replace(/_/g, " ") }),
  ]));
  if (report) {
    els.resultSummary.append(el("p", { class: "help-text", text: `Checked ${numberText(report.catalog_count, "0")} observed issue${Number(report.catalog_count) === 1 ? "" : "s"}; kept ${numberText(report.accepted_count, "0")}, withheld ${numberText(report.rejected_count, "0")}, duplicates ${numberText(report.duplicate_count, "0")}. ${qualityScopeText(report)}` }));
  } else {
    els.resultSummary.append(el("p", { class: "help-text", text: "Saved-source analysis. Re-scan verifies page changes; indexing, rankings and AI citations need separate measurement." }));
  }
  if (mission.status !== "completed") {
    els.resultSummary.append(el("p", { class: "help-text", text: "This run ended early: " + text(mission.error || mission.stopping_reason, mission.status) + ". The saved checks may be partial." }));
  }
  if (trusted) {
    const historical = isHistoricalModelProposal(trusted);
    els.resultSummary.append(
      el("h3", { text: historical ? "Historical model proposal · unchecked" : "Evidence-backed check" }),
      el("p", { text: text(trusted.title, historical ? "Review historical NVIDIA proposal" : "Review evidence-backed action") }),
      el("p", { text: text(trusted.summary, "No summary recorded.") }),
      el("p", { class: "finding-action", text: "Action: " + text(trusted.proposed_action, "No proposed action recorded.") }),
      el("p", { class: "help-text", text: historical
        ? "This older item is an unchecked model proposal. Treat it as draft advice until the cited evidence is reviewed."
        : "The observation is supported by the saved scan. The proposed repair still needs verification." }),
      el("div", { class: "result-next" }, [
        el("h3", { text: "Verification" }),
        el("p", { text: text(trusted.verification_plan, "Review the cited evidence, make the smallest matching page change, then re-scan to verify the page changed.") }),
        el("div", { class: "form-actions" }, [
          el("button", { class: "button button-primary", type: "button", text: historical ? "Inspect proposal evidence" : "Inspect evidence-backed check", onClick: () => inspectFinding(trusted) }),
          el("button", { class: "button button-secondary", type: "button", text: "Read captured sources", onClick: () => {
            els.evidenceDetails.open = true;
            const source = (mission.sources || [])[0];
            if (source) inspectSource(source);
            els.evidenceGrid.scrollIntoView({ behavior: motionBehavior(), block: "start" });
          } }),
        ]),
      ]),
    );
    for (const other of (mission.findings || []).filter((item) => isEvidenceBackedFinding(item) && item.id !== trusted.id)) {
      els.resultSummary.append(el("details", { class: "recommendation-details compact" }, [
        el("summary", { text: other.title }),
        el("p", { text: other.summary }),
        el("p", { class: "finding-action", text: "Action: " + other.proposed_action }),
        el("p", { text: "Verify: " + other.verification_plan }),
        el("button", { class: "button button-secondary", type: "button", text: "Inspect " + other.title.toLowerCase(), onClick: () => inspectFinding(other) }),
      ]));
    }
    const rejected = qualityRejectedDetails(report);
    if (rejected) els.resultSummary.append(rejected);
    if (answer) {
      els.resultSummary.append(el("details", { class: "recommendation-details compact" }, [
        el("summary", { text: "Model draft · claims not individually verified" }),
        el("p", { text: text(answer.text, "No draft text recorded.") }),
      ]));
    }
    return;
  }
  const rejected = qualityRejectedDetails(report);
  if (rejected) els.resultSummary.append(rejected);
  if (answer) {
    els.resultSummary.append(
      el("h3", { text: "Model draft · claims not individually verified" }),
      el("p", { text: text(answer.text, "No answer text recorded.") }),
      el("p", { class: "help-text", text: "This is saved-source drafting, not approved advice or a consumer AI visibility observation." }),
    );
    return;
  }
  els.resultSummary.append(el("p", { text: text(mission.error || mission.stopping_reason, "No evidence-backed check was saved for this run.") }));
}

function setEmpty(container, message, baseClass) {
  container.className = `${baseClass} empty`;
  container.replaceChildren(document.createTextNode(message));
}

function renderScan() {
  const scan = state.activeScan;
  const active = scan && ACTIVE_STATUSES.has(scan.status);
  els.scanStatusPill.textContent = scanStatusLabel(scan);
  const scanStatus = statusClass(scan && scan.status);
  els.scanStatusPill.className = `pill ${scanStatus === "live" ? "live" : "pill-" + scanStatus}`;
  renderScanProgress(scan);
  renderScanResult(scan);
  renderScanHistory();
  updateScanControls();
}

function updateScanControls() {
  const active = state.activeScan && ACTIVE_STATUSES.has(state.activeScan.status);
  els.scanButton.disabled = !state.csrfToken || state.scanSubmitting || active;
  els.loadScanHistory.disabled = !state.csrfToken || state.scanSubmitting;
  els.cancelScan.disabled = !active;
  els.cancelScan.hidden = !active;
  els.scanButton.textContent = state.scanSubmitting ? "Starting scan…" : active ? "Scan in progress" : "Scan website";
}

function renderScanProgress(scan) {
  els.scanProgress.hidden = !scan || !ACTIVE_STATUSES.has(scan.status);
  if (!scan) {
    setEmpty(els.scanProgress, "Enter a URL to scan public HTML.", "scan-progress");
    return;
  }
  const progress = scan.progress || {};
  const limits = scan.limits || {};
  const message = scanProgressMessage(scan);
  els.scanProgress.className = "scan-progress";
  const checked = coverageCount(scan, "checked", progress.pages_scanned);
  const discovered = coverageCount(scan, "discovered", progress.pages_discovered || progress.urls_discovered || checked);
  els.scanProgress.replaceChildren(
    meterItem("Pages", checked, Math.max(discovered, checked), `${numberText(checked, "0")}/${numberText(Math.max(discovered, checked), "0")} discovered`),
    meterItem("Requests", Number(progress.requests || 0), Number(limits.max_requests || 0), `${numberText(progress.requests, "0")}/${numberText(limits.max_requests)}`),
    meterItem("Time", Number(progress.elapsed_seconds || 0), Number(limits.max_seconds || 0), `${numberText(Math.round(Number(progress.elapsed_seconds || 0)), "0")}s/${numberText(limits.max_seconds)}s`),
    el("p", { class: "help-text", text: message }),
  );
}

function scanRecommendationData(scan) {
  return (scan && scan.recommendations && typeof scan.recommendations === "object") ? scan.recommendations : {};
}

function legacyFindingAction(finding) {
  return {
    id: finding.id,
    title: text(finding.title, "Review captured scan finding"),
    problem: text(finding.summary, "Saved scan finding from public HTML evidence."),
    proposed_action: text(finding.proposed_action, "Review the affected captured page."),
    verification_plan: text(finding.verification_plan, "Re-scan and confirm the field changed as intended."),
    affected_urls: (finding.evidence || []).map((item) => item.url).filter(Boolean),
    evidence: finding.evidence || [],
  };
}

function scanActions(scan, improvements) {
  const recommendations = scanRecommendationData(scan);
  if (Array.isArray(recommendations.actions)) return recommendations.actions;
  if (Array.isArray(scan.actions)) return scan.actions;
  return (improvements || []).map(legacyFindingAction);
}

function scanInvestigations(scan, questions) {
  const recommendations = scanRecommendationData(scan);
  if (Array.isArray(recommendations.investigations)) return recommendations.investigations;
  return (questions || []).map((question, index) => ({
    id: `legacy_question_${index}`,
    question: question.question,
    title: "Buyer visibility test",
    reason: question.rationale,
    evidence: (question.evidence_urls || []).map((url) => ({ url, field: "source", observed: "question evidence" })),
  }));
}

function renderScanAction(action, options = {}) {
  return renderActionCard(action, { primary: options.primary, className: `scan-card action-card${options.primary ? " primary" : ""}`, knowledge: options.knowledge, pageReviews: options.pageReviews });
}

function renderScanActions(scan, actions) {
  if (ACTIVE_STATUSES.has(scan.status)) return [el("p", { class: "empty", text: "Findings available when crawl finishes." })];
  if (!actions.length) {
    return [el("p", { class: "empty", text: noFindingsMessage(scan) })];
  }
  const [primary, ...rest] = actions;
  const recommendations = scanRecommendationData(scan);
  return [
    renderScanAction(primary, { primary: true, knowledge: recommendations.knowledge, pageReviews: recommendations.page_reviews }),
    rest.length ? scanDetails("Additional recommended actions", rest.map((action) => renderScanAction(action, { knowledge: recommendations.knowledge, pageReviews: recommendations.page_reviews }))) : null,
  ].filter(Boolean);
}

function renderScanResult(scan) {
  if (!scan) {
    setEmpty(els.scanResult, "Scan a website or load saved scans to view coverage, findings and questions.", "scan-result");
    return;
  }
  const hint = scan.project_hint || {};
  const pages = scan.pages || [];
  const findings = scan.findings || [];
  const improvements = findings.filter((finding) => finding.severity !== "info");
  const observations = findings.filter((finding) => finding.severity === "info");
  const questions = scan.buyer_questions || [];
  const recommendations = scanRecommendationData(scan);
  const actions = scanActions(scan, improvements);
  const investigations = scanInvestigations(scan, questions);
  const resources = scan.resources || [];
  const roles = scan.roles || [];
  const warnings = scan.warnings || [];
  const progress = scan.progress || {};
  const coverage = coverageFor(scan);
  const sourceUrl = safeUrl(scan.url);
  const siteName = sourceUrl ? new URL(sourceUrl).hostname : text(scan.url, "Website report");
  const checked = coverageCount(scan, "checked", pages.length);
  const discovered = coverageCount(scan, "discovered", Math.max(checked, pages.length));
  const remaining = coverageCount(scan, "remaining", 0);
  const failed = coverageCount(scan, "failed", 0);
  const blocked = coverageCount(scan, "blocked", 0);
  const skipped = coverageCount(scan, "skipped", 0);
  const counts = { discovered, checked, remaining, failed, blocked, skipped };
  const active = ACTIVE_STATUSES.has(scan.status);
  const resultsReady = !active;
  const statusNote = scanProgressMessage(scan);
  const elapsedSeconds = Math.round(Number(progress.elapsed_seconds || 0));

  els.scanResult.className = "scan-result";
  els.scanResult.replaceChildren(...[
    el("div", { class: "report-heading" }, [
      el("div", {}, [
        el("h3", { text: siteName }),
        el("p", { class: "help-text", text: `${scanStatusLabel(scan)} · Saved ${formatDate(scan.updated_at || scan.created_at)}` }),
      ]),
      scanExportActions(scan),
    ]),
    el("p", { class: "report-summary", text: active ? `Crawl running · ${checked} checked · ${discovered} discovered · ${numberText(elapsedSeconds, "0")}s elapsed` : scanSummaryText(scan, counts, actions.length, elapsedSeconds) }),
    skipped ? el("p", { class: "help-text", text: `${skipped} URL${skipped === 1 ? "" : "s"} skipped by scope or filters.` }) : null,
    el("p", { class: "help-text", text: "Public HTML only. This does not render JavaScript, check private pages, verify Google indexing, or measure search rankings." }),
    statusNote ? el("p", { class: isPartialFullCrawl(scan) || scan.error ? "scan-error" : "help-text", text: statusNote }) : null,
    coverage.discovery_limited ? el("p", { class: "scan-error", text: "Discovery was limited before the crawlable frontier was exhausted." }) : null,
    scan.error ? el("p", { class: "scan-error", text: "Error: " + scan.error }) : null,
    resultsReady ? renderScanAnalysisDepth(recommendations.analysis_depth) : null,
    scanSection("Recommended actions", renderScanActions(scan, actions)),
    resultsReady && investigations.length ? scanDetails("Untested buyer visibility tests", [
      el("p", { class: "help-text", text: "These questions check whether your brand appears in AI answers. Selecting one prepares the form; it does not start research." }),
      ...investigations.map(renderScanQuestion),
    ]) : null,
    scanDetails("Technical evidence and scan coverage", [
      sourceUrl ? el("a", { class: "source-link", href: sourceUrl, target: "_blank", rel: "noreferrer", text: scan.url }) : null,
      ...warnings.map((warning) => el("p", { class: "help-text", text: text(warning, "unknown warning") })),
      observedStrengthDetails(recommendations) || observedStrengthDetails(scan),
      ...observations.map(renderScanFinding),
      improvements.length ? scanDetails("Raw recorded findings", improvements.map(renderScanFinding)) : null,
      scanDetails("Page facts", pages.length ? pages.map(renderScanPage) : [el("p", { class: "empty", text: "No page facts saved." })]),
      resources.length ? scanDetails("Discovered resources", resources.map((resource) => el("p", { text: formatStructuredValue(resource, "unknown") }))) : null,
      roles.length ? scanDetails("Deterministic checks", roles.map((role) => el("p", { text: `${text(role.role, "Role")} · ${text(role.status, "unknown")}: ${text(role.summary, "unknown")}` }))) : null,
      scan.changes ? scanDetails("Before / after changes", renderScanChanges(scan.changes)) : null,
      el("p", { class: "help-text", text: hasCoverage(scan) ? `Coverage: ${discovered} discovered, ${checked} checked, ${remaining} remaining, ${failed} failed, ${blocked} blocked, ${coverageCount(scan, "sitemaps_checked", 0)} sitemap${coverageCount(scan, "sitemaps_checked", 0) === 1 ? "" : "s"} checked.` : `Coverage: ${checked} checked; legacy sample coverage details unavailable.` }),
      el("p", { class: "help-text", text: `Brand hint: ${text(hint.brand, "unknown")} · ${text(hint.scenario, "unknown type")} (inferred). Basis: ${text(hint.basis, "unknown")}` }),
    ]),
  ].filter(Boolean));
}

function scanSection(title, children) {
  return el("section", { class: "scan-subsection" }, [
    el("h3", { text: title }),
    ...(Array.isArray(children) ? children : [children]),
  ]);
}

function renderScanAnalysisDepth(depth = {}) {
  const analysis = depth && typeof depth === "object" ? depth : {};
  const metadata = analysis.metadata || {};
  const navigation = analysis.navigation || {};
  const content = analysis.content || {};
  const pageCount = (value) => Number.isInteger(value) && value >= 0 ? `${value} page${value === 1 ? "" : "s"}` : "Page count unavailable";
  const linkCount = (value) => Number.isInteger(value) && value >= 0 ? String(value) : "unknown";
  const card = (area, title, status, detail, reason) => el("article", { class: "scan-analysis-card", dataset: { analysisArea: area } }, [
    el("h4", { text: title }),
    el("span", { class: "mini-pill muted", text: status }),
    el("p", { text: detail }),
    reason ? el("p", { class: "help-text", text: reason }) : null,
  ]);
  const notRun = Array.isArray(analysis.not_run) && analysis.not_run.length ? analysis.not_run : [
    "JavaScript rendering and calculator functionality",
    "Google indexing and search traffic",
    "Live answer-engine visibility",
  ];
  return el("section", { class: "scan-subsection scan-analysis-depth", "aria-label": "What Orrery checked" }, [
    el("h3", { text: "What Orrery checked" }),
    el("p", { class: "help-text", text: "Analysis of saved public HTML. Refresh analysis reuses this saved crawl; it does not fetch the website or run live tests." }),
    el("div", { class: "scan-analysis-grid" }, [
      card("metadata", "Metadata and technical HTML", metadata.status === "checked" ? "Checked" : "Unknown", metadata.status === "checked" ? `${pageCount(metadata.pages)} checked for metadata and technical HTML signals.` : "Metadata check coverage is unavailable for this saved scan."),
      card("navigation", "Navigation and architecture", navigation.status === "complete" ? "Complete saved link graph" : navigation.status === "incomplete" ? "Incomplete" : "Unknown", `${pageCount(navigation.pages)} · ${linkCount(navigation.reachable)} reachable · ${linkCount(navigation.disconnected)} disconnected`, text(navigation.reason, "Saved navigation coverage is unavailable; this does not establish that pages are connected.")),
      card("content", "Content review", content.status === "reviewed" ? "Reviewed" : "Unknown", content.status === "reviewed" ? `${pageCount(content.pages)} reviewed from captured content evidence.` : "Content review coverage is unavailable for this saved scan.", text(content.reason, "")),
    ]),
    el("div", { class: "scan-analysis-not-run" }, [
      el("h4", { text: "Not run" }),
      el("ul", {}, notRun.map((item) => el("li", { text: item }))),
    ]),
  ]);
}

function scanDetails(title, children) {
  return el("details", { class: "scan-subsection scan-details" }, [
    el("summary", { text: title }),
    ...(Array.isArray(children) ? children : [children]),
  ]);
}

function renderScanFinding(finding) {
  const evidence = finding.evidence || [];
  return el("article", { class: "scan-card" }, [
    el("div", { class: "task-top" }, [
      el("span", { class: "role", text: text(finding.category, "finding") }),
      el("span", { class: `mini-pill ${finding.severity === "high" ? "bad" : finding.severity === "medium" ? "warn" : "muted"}`, text: text(finding.severity, "unknown") }),
    ]),
    el("h4", { text: text(finding.title, "Untitled finding") }),
    el("p", { text: text(finding.summary, "unknown") }),
    el("p", { class: "finding-action", text: `Action: ${text(finding.proposed_action, "unknown")}` }),
    el("details", { class: "finding-proof" }, [
      el("summary", { text: "Proof and verification" }),
      el("dl", { class: "forge-dl" }, [
        el("dt", { text: "Field/source proof" }),
        el("dd", {}, evidence.length ? evidence.map((item) => el("p", { text: `${text(item.field, "unknown field")} on ${text(item.url, "unknown URL")}: ${text(item.observed, "unknown")}` })) : [el("p", { text: "unknown" })]),
        el("dt", { text: "How to verify" }),
        el("dd", { text: text(finding.verification_plan, "unknown") }),
        el("dt", { text: "Measured impact" }),
        el("dd", { text: text(finding.impact_status, "unknown") }),
      ]),
    ]),
  ]);
}

function renderScanQuestion(question) {
  return el("article", { class: "scan-card" }, [
    el("h4", { text: text(question.question, "Unknown question") }),
    el("button", { class: "button button-secondary", type: "button", text: "Use this question", onClick: () => useScanQuestion(question) }),
    el("details", { class: "question-basis" }, [
      el("summary", { text: "Why this question?" }),
      el("p", { text: text(question.rationale, "unknown rationale") }),
      el("p", { class: "help-text", text: `Evidence URLs: ${(question.evidence_urls || []).map((url) => text(url)).join(", ") || "unknown"}` }),
    ]),
  ]);
}

function renderScanPage(page) {
  return el("article", { class: "scan-card" }, [
    el("div", { class: "task-top" }, [
      el("span", { class: "role", text: text(page.content_type, "content") }),
      el("span", { class: "mini-pill muted", text: `${numberText(page.status_code)} status` }),
    ]),
    el("h4", { text: text(page.title || page.url, "Untitled page") }),
    safeUrl(page.url) ? el("a", { class: "source-link", href: safeUrl(page.url), target: "_blank", rel: "noreferrer", text: page.url }) : null,
    el("dl", { class: "forge-dl" }, [
      el("dt", { text: "Canonical" }),
      el("dd", { text: text(page.canonical, "unknown") }),
      el("dt", { text: "Robots" }),
      el("dd", { text: text(page.meta_robots, "unknown") }),
      el("dt", { text: "Headings" }),
      el("dd", { text: `H1: ${(page.h1 || []).join(" | ") || "unknown"} · H2: ${(page.h2 || []).join(" | ") || "unknown"}` }),
      el("dt", { text: "Schema" }),
      el("dd", { text: (page.schema_types || []).join(", ") || "unknown" }),
      el("dt", { text: "Excerpt" }),
      el("dd", { text: text(page.text_excerpt, "unknown") }),
    ]),
  ]);
}

function renderScanChanges(changes) {
  const items = changes.items || [];
  const header = el("p", { class: "help-text", text: `Compared with ${text(changes.baseline_id, "unknown baseline")} across ${numberText(changes.pages_compared)} page${Number(changes.pages_compared) === 1 ? "" : "s"}. Unknown or uncrawled fields are not counted as removals.` });
  if (!items.length) return [header, el("p", { class: "empty", text: "No before/after changes saved." })];
  return [header, ...items.map((item) => el("article", { class: "scan-card" }, [
    el("h4", { text: `${text(item.field, "unknown field")} changed` }),
    el("p", { text: text(item.url, "unknown URL") }),
    el("p", { text: `Before: ${text(item.before, "unknown")}` }),
    el("p", { text: `After: ${text(item.after, "unknown")}` }),
  ]))];
}

function scanExportActions(scan) {
  return el("div", { class: "export-actions" }, [
    !ACTIVE_STATUSES.has(scan.status) ? el("button", { id: "refresh-scan-analysis", class: "button button-secondary", type: "button", text: "Refresh analysis", title: "Re-analyze the saved crawl without fetching the website", onClick: async (event) => {
      const button = event.currentTarget;
      setBusy(button, true, "Refreshing…");
      try {
        await loadScan(scan.id, { showView: true });
      } catch (error) {
        toast(`Analysis refresh failed: ${error.message}. Your saved report is still shown.`, "bad");
      } finally {
        setBusy(button, false, "Refresh analysis");
      }
    } }) : null,
    el("a", { class: "button button-secondary", href: `/api/site-scans/${encodeURIComponent(scan.id)}/export?format=html`, target: "_blank", rel: "noreferrer", text: "Readable report" }),
    el("a", { class: "button button-secondary", href: `/api/site-scans/${encodeURIComponent(scan.id)}/export?format=markdown`, text: "Markdown" }),
    el("a", { class: "button button-secondary", href: `/api/site-scans/${encodeURIComponent(scan.id)}/export?format=json`, text: "JSON" }),
  ]);
}

function renderScanHistory() {
  els.scanHistory.replaceChildren();
  if (!state.scans.length) {
    setEmpty(els.scanHistory, "No saved scans loaded.", "list-stack");
    return;
  }
  els.scanHistory.className = "list-stack";
  for (const scan of state.scans) {
    const selected = state.activeScan && state.activeScan.id === scan.id;
    const active = ACTIVE_STATUSES.has(scan.status);
    const checked = coverageCount(scan, "checked", scan.progress?.pages_scanned ?? scan.pages?.length ?? 0);
    const date = formatDate(scan.updated_at || scan.created_at);
    const button = el("button", {
      class: `list-item ${selected ? "selected" : ""}`,
      type: "button",
      dataset: { scanId: scan.id },
      onClick: async (event) => {
        const current = event.currentTarget;
        current.disabled = true;
        current.setAttribute("aria-busy", "true");
        try { await loadScan(scan.id, { showView: true }); }
        catch (error) { toast(`Could not open the saved scan: ${error.message}`, "bad"); }
        finally { current.disabled = false; current.removeAttribute("aria-busy"); }
      },
    }, [
      el("span", { class: "item-title", text: text(scan.url, "unknown URL") }),
      el("span", { class: "item-meta", text: `${checked} pages checked · ${date}` }),
      el("span", { class: `mini-pill ${statusClass(scan.status)}`, text: scanStatusLabel(scan) }),
      el("span", { class: "saved-scan-open", text: active ? "View progress →" : "View findings →" }),
    ]);
    els.scanHistory.append(el("article", { class: `saved-scan-card${selected ? " selected" : ""}` }, [
      button,
      !active ? el("div", { class: "saved-scan-actions" }, [
        el("a", { class: "button button-primary", href: `/api/site-scans/${encodeURIComponent(scan.id)}/export?format=html`, target: "_blank", rel: "noopener noreferrer", text: "Read report", "aria-label": `Read report for ${text(scan.url, "website")} saved ${date}` }),
      ]) : null,
    ]));
  }
}

function renderBudget(mission) {
  const budget = mission.budget || {};
  const callMax = Number(budget.max_calls || 0);
  const calls = Number(budget.calls || 0);
  const secondsMax = Number(budget.max_seconds || 0);
  const elapsed = Number(budget.elapsed_seconds || 0);
  const costMax = Number(budget.max_cost_usd || 0);
  const estimated = Number(budget.estimated_usd || 0);

  els.budgetSummary.replaceChildren(
    meterItem("Calls", calls, callMax, `${calls}/${callMax || "?"}`),
      meterItem("Time", elapsed, secondsMax, `${Math.round(elapsed)}s/${secondsMax || "?"}s`),
      meterItem("Estimated", estimated, costMax, `${money(estimated)} / ${money(costMax)}`),
      el("div", { class: "budget-note", text: `Reserved ${money(budget.reserved_usd)} | Provider billed ${budget.billed_usd === null || budget.billed_usd === undefined ? "not reported" : money(budget.billed_usd)}` }),
      ...(budget.estimate_note ? [el("div", { class: "budget-note", text: budget.estimate_note })] : []),
  );
}

function meterItem(label, value, max, caption) {
  const percent = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  const fill = el("span", { style: `width: ${percent}%` });
  return el("div", { class: "meter-item" }, [
    el("div", { class: "meter-copy" }, [
      el("span", { text: label }),
      el("strong", { text: caption }),
    ]),
    el("div", { class: "meter", "aria-hidden": "true" }, fill),
  ]);
}

function renderTasks(tasks) {
  if (!tasks.length) {
    setEmpty(els.taskMap, "No tasks recorded yet.", "task-grid");
    return;
  }
  els.taskMap.className = "task-grid";
  els.taskMap.replaceChildren();
  for (const task of tasks) {
    els.taskMap.append(el("article", { class: `task-cell ${statusClass(task.status)}` }, [
      el("div", { class: "task-top" }, [
        el("span", { class: "role", text: text(task.role, "Role") }),
        el("span", { class: `mini-pill ${statusClass(task.status)}`, text: text(task.status, "unknown") }),
      ]),
      el("h3", { text: text(task.title, "Untitled task") }),
      task.trigger ? el("p", { text: `Trigger: ${task.trigger}` }) : null,
      task.result ? el("p", { text: `Result: ${task.result}` }) : null,
      !task.trigger && !task.result ? el("p", { text: "No result recorded." }) : null,
      el("small", { text: `${formatDate(task.started_at)} -> ${formatDate(task.completed_at)}` }),
    ]));
  }
}

function renderAnswers(answers) {
  if (!answers.length) {
    setEmpty(els.answerList, "No answers yet.", "record-list");
    return;
  }
  els.answerList.className = "record-list";
  els.answerList.replaceChildren();
  for (const answer of answers) {
    const button = el("button", {
      class: "record-button",
      type: "button",
      onClick: () => inspectAnswer(answer),
    }, [
      el("span", { class: "item-title", text: text(answer.query, "Untitled query") }),
      el("span", { class: "item-meta", text: `${text(answer.engine, "engine")} | ${text(answer.collection_mode, "collection")} | ${formatDate(answer.collected_at)}` }),
      el("span", { class: "flag-row" }, [
        el("span", { class: `mini-pill ${answer.brand_present ? "good" : "muted"}`, text: answer.brand_present ? "brand present" : "brand absent" }),
        el("span", { class: `mini-pill ${answer.owned_citation ? "good" : "warn"}`, text: answer.owned_citation ? "owned citation" : "no owned citation" }),
      ]),
    ]);
    els.answerList.append(button);
  }
}

function renderSources(sources) {
  if (!sources.length) {
    setEmpty(els.sourceList, "No sources yet.", "record-list");
    return;
  }
  els.sourceList.className = "record-list";
  els.sourceList.replaceChildren();
  for (const source of sources) {
    const button = el("button", {
      class: "record-button",
      type: "button",
      onClick: () => inspectSource(source),
    }, [
      el("span", { class: "item-title", text: text(source.title || source.url, "Untitled source") }),
      el("span", { class: "item-meta", text: `${text(source.kind, "source")} | ${source.is_synthetic ? "synthetic rehearsal" : "collected"} | ${formatDate(source.collected_at)}` }),
      el("span", { class: `mini-pill ${source.status === "failed" ? "bad" : "muted"}`, text: text(source.status, "source") }),
    ]);
    els.sourceList.append(button);
  }
}

function renderFindings(findings) {
  if (!findings.length) {
    setEmpty(els.findingList, "No findings yet.", "finding-list");
    return;
  }
  els.findingList.className = "finding-list";
  els.findingList.replaceChildren();
  for (const finding of findings) {
    const button = el("button", {
      class: "finding-card",
      type: "button",
      onClick: () => inspectFinding(finding),
    }, [
      el("div", { class: "task-top" }, [
        el("span", { class: "role", text: text(finding.issue_type || finding.type, "finding") }),
        el("span", { class: `mini-pill ${findingStatusClass(finding)}`, text: findingStatusLabel(finding) }),
      ]),
      el("h3", { text: text(finding.title, "Untitled finding") }),
      el("p", { text: text(finding.summary, "No summary recorded.") }),
      el("small", { text: `${text(finding.issue_type || finding.type, "finding")} · ${text(finding.verification_status, isEvidenceBackedFinding(finding) ? "verified against raw HTML" : "verification not recorded")} · ${text(finding.impact_status, "impact unmeasured")}` }),
    ]);
    els.findingList.append(button);
  }
}

function renderEvents(events) {
  if (!events.length) {
    setEmpty(els.eventList, "No events yet.", "event-list");
    return;
  }
  els.eventList.className = "event-list";
  els.eventList.replaceChildren();
  for (const event of events.slice().reverse()) {
    els.eventList.append(el("div", { class: "event-row" }, [
      el("span", { text: formatDate(event.timestamp) }),
      el("strong", { text: text(event.role, "System") }),
      el("p", { text: text(event.message, "") }),
      el("small", { text: text(event.kind, "event") }),
    ]));
  }
}

function renderDecision(decision) {
  els.decisionStatus.value = decision && decision.status ? decision.status : "deferred";
  els.decisionNote.value = decision && decision.note ? decision.note : "";
}

function renderForge(forge) {
  if (!forge) {
    setEmpty(els.forgeResult, "Write a factual passage above, then compare the two answers.", "forge-result");
    return;
  }
  els.forgeResult.className = "forge-result";
  els.forgeResult.replaceChildren(
    el("div", { class: "task-top" }, [
      el("span", { class: "role", text: modeName(null, forge.mode) }),
      el("span", { class: `mini-pill ${statusClass(forge.status)}`, text: text(forge.status, "unknown") }),
    ]),
    el("p", { text: forge.status !== "completed" ? "Comparison has not completed."
      : forge.result_status === "supported_improvement" ? "The tested passage increased supported brand evidence in this controlled comparison."
      : forge.result_status === "no_supported_improvement" ? "This comparison found no supported improvement."
      : "The comparison is inconclusive: available evidence cannot establish a supported improvement." }),
    el("p", { class: "help-text", text: `Baseline support: ${text(forge.baseline_support_status, "unknown")} · Passage support: ${text(forge.intervention_support_status, "unknown")} · Supported evidence change: ${text(forge.delta, "unknown")} · Mention change: ${text(forge.mention_delta, "unknown")}` }),
    el("p", { class: "help-text", text: "This experiment keeps the question and evidence fixed. A changed answer is not proof that a published page will gain visibility." }),
    el("dl", { class: "forge-dl" }, [
      el("dt", { text: "Before your passage" }),
      el("dd", { text: text(forge.baseline_answer, "No baseline answer.") }),
      el("dt", { text: "After your passage" }),
      el("dd", { text: text(forge.intervention_answer, "No intervention answer.") }),
      el("dt", { text: "Conditions" }),
      el("dd", { text: formatStructuredValue(forge.conditions, "Fixed evidence comparison.") }),
    ]),
  );
}

function forgePages(mission) {
  return (mission.sources || []).filter(source => source.kind === "owned" && source.text && !source.id.endsWith(":summary"));
}

function renderForgeFindingOptions(findings, pages) {
  els.forgeFinding.replaceChildren();
  if (!findings.length && !pages.length) {
    els.forgeFinding.append(el("option", { value: "", text: "No findings available" }));
    return;
  }
  for (const finding of findings) {
    els.forgeFinding.append(el("option", { value: finding.id, text: text(finding.title, finding.id) }));
  }
  for (const page of pages) {
    els.forgeFinding.append(el("option", { value: "page:" + page.id, text: page.url }));
  }
}

function inspectAnswer(answer) {
  openPostResultDetails();
  state.selectedInspection = { type: "answer", id: answer.id };
  const citations = answer.citations || [];
  els.inspectionPanel.className = "inspection-panel";
  els.inspectionPanel.replaceChildren(
    el("p", { class: "eyebrow", text: "Answer inspection" }),
    el("h3", { text: text(answer.query, "Untitled query") }),
    el("p", { text: text(answer.text, "No answer text recorded.") }),
    el("div", { class: "flag-row" }, [
      el("span", { class: "mini-pill", text: text(answer.engine, "engine") }),
      el("span", { class: "mini-pill", text: text(answer.collection_mode, "collection") }),
      el("span", { class: `mini-pill ${answer.brand_present ? "good" : "muted"}`, text: answer.brand_present ? "brand present" : "brand absent" }),
    ]),
    citationList(citations),
  );
}

function inspectSource(source) {
  openPostResultDetails();
  state.selectedInspection = { type: "source", id: source.id };
  const link = safeUrl(source.url);
  const children = [
    el("p", { class: "eyebrow", text: "Source inspection" }),
    el("h3", { text: text(source.title || source.url, "Untitled source") }),
    el("p", { text: text(source.text, "No source excerpt recorded.") }),
    el("div", { class: "flag-row" }, [
      el("span", { class: "mini-pill", text: text(source.kind, "source") }),
      el("span", { class: `mini-pill ${source.is_synthetic ? "warn" : "good"}`, text: source.is_synthetic ? "synthetic rehearsal" : "collected source" }),
    ]),
  ];
  if (link) children.push(el("a", { class: "source-link", href: link, target: "_blank", rel: "noreferrer", text: link }));
  els.inspectionPanel.className = "inspection-panel";
  els.inspectionPanel.replaceChildren(...children);
}

function inspectFinding(finding) {
  openPostResultDetails();
  state.selectedInspection = { type: "finding", id: finding.id };
  const affectedUrls = Array.isArray(finding.affected_urls) ? finding.affected_urls : [];
  els.inspectionPanel.className = "inspection-panel";
  els.inspectionPanel.replaceChildren(
    el("p", { class: "eyebrow", text: "Finding inspection" }),
    el("h3", { text: text(finding.title, "Untitled finding") }),
    el("p", { text: text(finding.summary, "No summary recorded.") }),
    el("div", { class: "flag-row" }, [
      el("span", { class: `mini-pill ${findingStatusClass(finding)}`, text: findingStatusLabel(finding) }),
      el("span", { class: "mini-pill muted", text: text(finding.verification_status, "verification not recorded") }),
      el("span", { class: "mini-pill muted", text: text(finding.impact_status, "impact unmeasured") }),
    ]),
    el("dl", { class: "forge-dl" }, [
      el("dt", { text: "Issue type" }),
      el("dd", { text: text(finding.issue_type || finding.type, "unknown") }),
      el("dt", { text: "Action" }),
      el("dd", { text: text(finding.proposed_action, "No proposed action recorded.") }),
      el("dt", { text: "Verification" }),
      el("dd", { text: text(finding.verification_plan, "No verification plan recorded.") }),
      el("dt", { text: "Affected URLs" }),
      el("dd", {}, affectedUrls.length ? affectedUrls.map((url) => sourceLink(url, url)) : [el("span", { text: `${numberText(finding.affected_url_count, "0")} recorded; sample unavailable.` })]),
    ]),
    evidenceList(finding.evidence || []),
  );
  if (finding.id) els.forgeFinding.value = finding.id;
}

function citationList(citations) {
  if (!citations.length) return el("p", { class: "muted", text: "No citations recorded." });
  return el("div", { class: "citation-list" }, citations.map((citation) => {
    const link = safeUrl(citation.url);
    const title = text(citation.title || citation.url, "Citation");
    const row = el("div", { class: "citation-row" }, [
      link
        ? el("a", { href: link, target: "_blank", rel: "noreferrer", text: title })
        : el("strong", { text: title }),
      el("p", { text: text(citation.quote, "No excerpt recorded.") }),
    ]);
    return row;
  }));
}

function evidenceList(items) {
  if (!items.length) return el("p", { class: "muted", text: "No evidence items recorded." });
  return el("div", { class: "citation-list" }, items.map((item) => {
    const link = safeUrl(item.url || item.source_url || item.target_url);
    const sourceId = text(item.source_id || item.id, "-");
    const heading = `Source ${sourceId}${item.answer_id ? ` · Answer ${item.answer_id}` : ""}`;
    const proof = text(item.quote || item.observed || item.summary || item.reason, "No evidence excerpt recorded.");
    return el("div", { class: "citation-row" }, [
      link ? el("a", { href: link, target: "_blank", rel: "noreferrer", text: heading }) : el("strong", { text: heading }),
      item.field ? el("small", { text: text(item.field, "field") }) : null,
      el("p", { text: proof }),
    ]);
  }));
}

function updateModeLabel() {
  const mode = els.missionForm.elements.mode.value;
  els.modeLabel.textContent = mode ? modeName(mode) : "Choose analysis mode";
  els.modeLabel.className = mode === "live" ? "pill pill-good" : mode === "nvidia" ? "pill pill-good" : mode === "sandbox" ? "pill pill-teal" : "pill pill-warn";
  const project = activeProject();
  els.selectedBrandLabel.textContent = project ? "Researching: " + project.brand : "Choose a brand";
  els.researchModeHelp.textContent = !mode
    ? "Choose NVIDIA for saved-scan analysis, OpenAI Live for web-search observations, or Demo for fictional evidence."
    : mode === "live"
    ? "This will research " + (project ? project.brand : "your selected brand") + " with OpenAI and web search, using your API account."
    : mode === "nvidia"
      ? "This will ask NVIDIA to analyze saved website evidence. It does not run web search or measure consumer AI visibility."
      : "Demo uses a fictional " + (project ? project.scenario : "software") + " example. To research your real brand, connect OpenAI or NVIDIA.";
  renderLiveSetupHelp();
}

function updateLaunchState() {
  const active = state.activeMission && ACTIVE_STATUSES.has(state.activeMission.status);
  const mode = els.missionForm.elements.mode.value;
  const liveBlocked = mode === "live" && !openAIConfigured();
  const nvidiaBlocked = mode === "nvidia" && !nvidiaReady();
  els.launchButton.disabled = !state.activeProjectId || !state.csrfToken || state.missionSubmitting || active || !mode || liveBlocked || nvidiaBlocked;
  els.launchButton.textContent = state.missionSubmitting ? "Starting analysis…" : mode === "nvidia" ? "Analyze with NVIDIA" : "Research this question";
  els.tryExample.disabled = !state.csrfToken || state.demoLaunching || state.missionSubmitting || active;
}

async function tryExample() {
  if (state.demoLaunching || state.missionSubmitting || (state.activeMission && ACTIVE_STATUSES.has(state.activeMission.status))) return;
  state.demoLaunching = true;
  setBusy(els.tryExample, true, "Running example…");
  try {
    let project = state.projects.find((item) => item.domain === "northstarledger.example");
    if (!project) {
      project = await api("/api/projects", { method: "POST", body: {
        name: "Northstar Ledger Demo", brand: "Northstar Ledger", domain: "northstarledger.example", scenario: "software",
      } });
      state.projects.push(project);
      state.missionsByProject.set(project.id, []);
    }
    setActiveProject(project.id);
    els.missionIntent.value = sampleQuestion(project);
    els.missionForm.elements.mode.value = "sandbox";
    document.querySelector("#max-calls").value = 8;
    document.querySelector("#max-seconds").value = 120;
    document.querySelector("#max-cost").value = 0.5;
    updateModeLabel();
    await handleMissionSubmit({ preventDefault() {} });
  } catch (error) {
    toast(error.message, "bad");
  } finally {
    state.demoLaunching = false;
    setBusy(els.tryExample, false, "Try an example");
    updateLaunchState();
  }
}

function updateExportLinks() {
  const mission = state.activeMission;
  for (const [link, format] of [[els.exportMarkdown, "markdown"], [els.exportJson, "json"]]) {
    if (!mission) {
      link.href = "#";
      link.classList.add("disabled-link");
      link.setAttribute("aria-disabled", "true");
    } else {
      link.href = `/api/missions/${encodeURIComponent(mission.id)}/export?format=${format}`;
      link.classList.remove("disabled-link");
      link.removeAttribute("aria-disabled");
    }
  }
}

async function loadBootstrap() {
  const bootstrap = await api("/api/bootstrap");
  state.csrfToken = bootstrap.csrf_token || "";
  state.capabilities = bootstrap.capabilities || state.capabilities;
  state.projects = Array.isArray(bootstrap.projects) ? bootstrap.projects : [];
  let savedProjectId;
  try { savedProjectId = window.localStorage?.getItem("orrery.selectedBrand"); } catch { /* Storage is optional. */ }
  const savedProject = state.projects.find((project) => project.id === savedProjectId);
  const latestProject = [...state.projects].sort((a, b) =>
    String(b.updated_at || b.created_at || "").localeCompare(String(a.updated_at || a.created_at || "")))[0];
  state.activeProjectId = savedProject?.id || latestProject?.id || null;
  renderCapabilities();
  renderProjects();
  renderRecommendationsForProject(state.activeProjectId);
  updateLaunchState();
  window.OrreryGrowth?.onBootstrap?.({ projects: state.projects, activeProjectId: state.activeProjectId, capabilities: state.capabilities });
  if (state.activeProjectId) {
    await loadProjectMissions(state.activeProjectId);
    loadRecommendationsForActiveProject().catch(() => {});
  }
}

async function loadProjectMissions(projectId) {
  const missions = await api(`/api/projects/${encodeURIComponent(projectId)}/missions`);
  state.missionsByProject.set(projectId, Array.isArray(missions) ? missions : []);
  renderMissionList();
}

async function loadScanHistory(url = "", options = {}) {
  const query = url ? `?url=${encodeURIComponent(url)}` : "";
  const scans = await api(`/api/site-scans${query}`);
  state.scans = Array.isArray(scans) ? scans : [];
  renderScanHistory();
  if (options.hydrateLatest && !state.activeScan && state.scans.length) {
    await loadScan(state.scans[0].id);
  }
}

async function loadScan(scanId, options = {}) {
  stopScanPolling();
  const scan = await api(`/api/site-scans/${encodeURIComponent(scanId)}`);
  state.activeScan = scan;
  if (scan.url) els.scanUrl.value = scan.url;
  upsertScan(scan);
  renderScan();
  startScanPollingIfNeeded();
  if (options.showView) {
    showWorkspace("website");
    els.scanResult.setAttribute("tabindex", "-1");
    els.scanResult.focus({ preventScroll: true });
    els.scanResult.scrollIntoView({ behavior: motionBehavior(), block: "start" });
  }
}

function upsertScan(scan) {
  if (!scan || !scan.id) return;
  state.scans = [scan, ...state.scans.filter((item) => item.id !== scan.id)];
}

function startScanPollingIfNeeded() {
  stopScanPolling();
  const scan = state.activeScan;
  if (!scan || !ACTIVE_STATUSES.has(scan.status)) return;
  state.scanPollTimer = window.setInterval(async () => {
    try {
      const next = await api(`/api/site-scans/${encodeURIComponent(scan.id)}`);
      state.activeScan = next;
      upsertScan(next);
      renderScan();
      if (TERMINAL_STATUSES.has(next.status)) {
        stopScanPolling();
        if (next.url) await loadScanHistory(next.url);
        if (state.activeProjectId) loadRecommendationsForActiveProject({ force: true }).catch(() => {});
      }
    } catch (error) {
      stopScanPolling();
      toast(error.message, "bad");
    }
  }, 1800);
}

function stopScanPolling() {
  if (state.scanPollTimer) window.clearInterval(state.scanPollTimer);
  state.scanPollTimer = null;
}

async function loadMission(missionId, options = {}) {
  const mission = await api(`/api/missions/${encodeURIComponent(missionId)}`);
  state.activeMission = mission;
  state.activeProjectId = mission.project_id || state.activeProjectId;
  els.missionIntent.value = mission.intent || "";
  renderMission();
  renderProjects();
  updateModeLabel();
  startPollingIfNeeded();
  if (options.showView) showWorkspace("answers");
}

function startPollingIfNeeded() {
  stopPolling();
  const mission = state.activeMission;
  if (!mission || !ACTIVE_STATUSES.has(mission.status)) return;
  state.pollTimer = window.setInterval(async () => {
    try {
      const next = await api(`/api/missions/${encodeURIComponent(mission.id)}`);
      state.activeMission = next;
      renderMission();
      if (TERMINAL_STATUSES.has(next.status)) {
        stopPolling();
        if (next.project_id) await loadProjectMissions(next.project_id);
      }
    } catch (error) {
      stopPolling();
      toast(error.message, "bad");
    }
  }, 2200);
}

function stopPolling() {
  if (state.pollTimer) window.clearInterval(state.pollTimer);
  state.pollTimer = null;
}

function normalizedProjectDomain(value) {
  try {
    const url = new URL(value.includes("://") ? value : "https://" + value);
    return url.hostname.toLowerCase().replace(/\.$/, "").replace(/^www\./, "") + (url.port ? ":" + url.port : "");
  } catch {
    return value.trim().toLowerCase();
  }
}

function scanDomain(scan) {
  const hint = scan && scan.project_hint ? scan.project_hint : {};
  return normalizedProjectDomain(hint.domain || (scan && scan.url) || "");
}

function projectForScan(scan) {
  const domain = scanDomain(scan);
  const active = activeProject();
  if (active && normalizedProjectDomain(active.domain) === domain) return active;
  return state.projects.find((project) => normalizedProjectDomain(project.domain) === domain) || null;
}

async function ensureProjectForScan(scan) {
  const existing = projectForScan(scan);
  if (existing) return { project: existing, created: false, scenarioDefaulted: false };
  const hint = scan && scan.project_hint ? scan.project_hint : {};
  const domain = scanDomain(scan);
  const scenario = ["software", "product", "local"].includes(hint.scenario) ? hint.scenario : "software";
  const brand = text(hint.brand, domain || "Unknown brand");
  const project = await api("/api/projects", { method: "POST", body: {
    name: `${brand} Scan`,
    brand,
    domain: domain || text(scan && scan.url, "unknown"),
    scenario,
  } });
  state.projects = [project, ...state.projects.filter((item) => item.id !== project.id)];
  if (!state.missionsByProject.has(project.id)) state.missionsByProject.set(project.id, []);
  return { project, created: true, scenarioDefaulted: !hint.scenario };
}

function cancelBrandEdit() {
  state.editingProjectId = null;
  els.projectForm.reset();
  els.brandFormTitle.textContent = "Add a new brand";
  els.brandFormHelp.textContent = "This form adds a new brand. To change a saved entry, select it below and choose Edit selected brand.";
  els.saveBrand.textContent = "Save brand";
  els.cancelBrandEdit.hidden = true;
}

function editProject(project, proposed = {}) {
  setActiveProject(project.id);
  state.editingProjectId = project.id;
  const values = { ...project, ...proposed };
  document.querySelector("#project-name").value = values.name;
  document.querySelector("#project-brand").value = values.brand;
  document.querySelector("#project-domain").value = values.domain;
  document.querySelector("#project-scenario").value = values.scenario;
  els.brandFormTitle.textContent = "Editing " + project.brand;
  els.brandFormHelp.textContent = "Save changes updates this entry. Its existing research keeps the brand details used when it ran.";
  els.saveBrand.textContent = "Save changes";
  els.cancelBrandEdit.hidden = false;
  els.brandSetup.open = true;
  els.brandSetup.scrollIntoView({ behavior: motionBehavior(), block: "center" });
}

function selectedCrawlMode() {
  return els.crawlModeSample.checked ? "sample" : "full";
}

function numberFromField(selector, fallback) {
  const value = document.querySelector(selector).value.trim();
  if (!value) return fallback;
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function optionalPageCapFor(mode) {
  const value = document.querySelector("#scan-max-pages").value.trim();
  if (!value) return mode === "sample" ? 10 : null;
  const number = Number(value);
  return Number.isFinite(number) ? number : mode === "sample" ? 10 : null;
}

function applyCrawlModeDefaults() {
  const mode = selectedCrawlMode();
  const pages = document.querySelector("#scan-max-pages");
  const requests = document.querySelector("#scan-max-requests");
  const seconds = document.querySelector("#scan-max-seconds");
  if (mode === "sample") {
    pages.value = "10";
    requests.value = "24";
    seconds.value = "60";
    els.scanModeNote.textContent = "Sample scans use the legacy 10-page public HTML check. AI answers are a separate step.";
    return;
  }
  if (pages.value === "10") pages.value = "";
  if (requests.value === "24" || !requests.value) requests.value = "20000";
  if (seconds.value === "60" || !seconds.value) seconds.value = "3600";
  els.scanModeNote.textContent = "Full-site scans read public HTML only. They do not render JavaScript, check search rankings, or call a model.";
}

async function handleScanSubmit(event) {
  event.preventDefault();
  if (state.scanSubmitting || (state.activeScan && ACTIVE_STATUSES.has(state.activeScan.status))) return;
  const crawlMode = selectedCrawlMode();
  const body = {
    url: els.scanUrl.value.trim(),
    client_request_id: crypto.randomUUID(),
    crawl_mode: crawlMode,
    max_pages: optionalPageCapFor(crawlMode),
    max_requests: numberFromField("#scan-max-requests", crawlMode === "sample" ? 24 : 20000),
    max_seconds: numberFromField("#scan-max-seconds", crawlMode === "sample" ? 60 : 3600),
  };
  if (!body.url) {
    setInlineError("scan", "Enter a website URL before scanning.");
    els.scanUrl.focus();
    return;
  }
  setInlineError("scan", "");
  state.scanSubmitting = true;
  updateScanControls();
  try {
    const scan = await api("/api/site-scans", { method: "POST", body });
    state.activeScan = scan;
    upsertScan(scan);
    renderScan();
    startScanPollingIfNeeded();
    if (TERMINAL_STATUSES.has(scan.status) && state.activeProjectId) loadRecommendationsForActiveProject({ force: true }).catch(() => {});
  } catch (error) {
    setInlineError("scan", error.message);
  } finally {
    state.scanSubmitting = false;
    updateScanControls();
  }
}

async function handleCancelScan() {
  if (!state.activeScan) return;
  els.cancelScan.disabled = true;
  try {
    state.activeScan = await api(`/api/site-scans/${encodeURIComponent(state.activeScan.id)}/cancel`, {
      method: "POST",
      body: {},
    });
    upsertScan(state.activeScan);
    renderScan();
    stopScanPolling();
    toast("Scan cancellation requested. Captured evidence remains saved.", "good");
  } catch (error) {
    toast(error.message, "bad");
    renderScan();
  }
}

async function handleLoadScanHistory() {
  try {
    await loadScanHistory(els.scanUrl.value.trim());
    showWorkspace("reports");
    toast("Saved scans loaded. No crawl or model call was started.", "good");
  } catch (error) {
    toast(error.message, "bad");
  }
}

async function useScanQuestion(question) {
  if (!state.activeScan) return;
  try {
    const { project, created, scenarioDefaulted } = await ensureProjectForScan(state.activeScan);
    setActiveProject(project.id);
    renderProjects();
    renderMissionList();
    updateModeLabel();
    els.missionIntent.value = text(question.question, "");
    const mode = preferredRealMode();
    if (mode) {
      els.missionForm.elements.mode.value = mode;
      if (mode === "nvidia") ensureNvidiaPrompt();
      updateModeLabel();
      state.scanQuestionRequiresExplicitMode = false;
      setInlineError("mission", "");
    } else {
      for (const input of els.missionForm.querySelectorAll('input[name="mode"]')) input.checked = false;
      state.scanQuestionRequiresExplicitMode = true;
      updateModeLabel();
      setInlineError("mission", "This question came from a real website scan. Connect NVIDIA or OpenAI for real analysis, or explicitly choose Demo to use fictional evidence.");
    }
    updateLaunchState();
    showWorkspace("answers");
    els.missionForm.scrollIntoView({ behavior: motionBehavior(), block: "start" });
    els.missionIntent.focus({ preventScroll: true });
    const note = preferredRealMode()
      ? "Question filled. Review it, then start real analysis when ready."
      : "Question filled from a real scan. Connect NVIDIA or OpenAI before running real analysis.";
    toast(note + (created && scenarioDefaulted ? " The new project type is an unconfirmed default; edit it if needed." : ""), created ? "good" : "neutral");
  } catch (error) {
    toast(error.message, "bad");
  }
}

async function handleProjectSubmit(event) {
  event.preventDefault();
  if (state.projectSubmitting) return;
  const body = {
    name: document.querySelector("#project-name").value.trim() || document.querySelector("#project-brand").value.trim(),
    brand: document.querySelector("#project-brand").value.trim(),
    domain: document.querySelector("#project-domain").value.trim(),
    scenario: document.querySelector("#project-scenario").value,
  };
  const editingId = state.editingProjectId;
  if (!editingId) {
    const matching = state.projects.filter((project) => project.brand.toLowerCase() === body.brand.toLowerCase()
      && normalizedProjectDomain(project.domain) === normalizedProjectDomain(body.domain));
    const sameType = matching.find((project) => project.scenario === body.scenario);
    if (sameType) {
      setActiveProject(sameType.id);
      cancelBrandEdit();
      els.brandSetup.open = false;
      toast("Selected the existing " + sameType.brand + " entry. Use Edit selected brand to change it.", "good");
      return;
    }
    if (matching.length) {
      editProject(matching[0], body);
      toast(body.brand + " is already saved. Review the changes, then choose Save changes.");
      return;
    }
  }
  state.projectSubmitting = true;
  els.editBrand.disabled = true;
  els.cancelBrandEdit.disabled = true;
  setBusy(els.saveBrand, true, "Saving…");
  try {
    const project = await api(editingId ? "/api/projects/" + encodeURIComponent(editingId) : "/api/projects", { method: "POST", body });
    state.projects = [project, ...state.projects.filter((item) => item.id !== project.id)];
    if (!state.missionsByProject.has(project.id)) state.missionsByProject.set(project.id, []);
    setActiveProject(project.id);
    cancelBrandEdit();
    els.brandSetup.open = false;
    renderProjects();
    renderMissionList();
    updateLaunchState();
    updateModeLabel();
    els.missionIntent.focus();
    toast(editingId ? "Changes saved to " + project.brand + ". Existing research is preserved." : "Brand saved. Enter a buyer question, then choose Demo or Live research.", "good");
  } catch (error) {
    toast(error.message, "bad");
  } finally {
    state.projectSubmitting = false;
    els.cancelBrandEdit.disabled = false;
    setBusy(els.saveBrand, false, state.editingProjectId ? "Save changes" : "Save brand");
    renderProjects();
  }
}

async function handleMissionSubmit(event) {
  event.preventDefault();
  if (state.missionSubmitting || (state.activeMission && ACTIVE_STATUSES.has(state.activeMission.status))) return;
  const project = activeProject();
  if (!project) {
    setInlineError("mission", "Create or select a project before launching research.");
    return;
  }

  const mode = els.missionForm.elements.mode.value;
  if (!mode) {
    setInlineError("mission", state.scanQuestionRequiresExplicitMode
      ? "This scan-derived question needs NVIDIA or OpenAI, or an explicit Demo choice."
      : "Choose Demo, NVIDIA analysis, or Live research before starting.");
    els.missionForm.querySelector(".mode-grid").scrollIntoView({ behavior: motionBehavior(), block: "center" });
    return;
  }
  if (mode === "live" && !openAIConfigured()) {
    setInlineError("mission", "Live research is unavailable until OpenAI is configured. Connect a key or choose another mode explicitly.");
    return;
  }
  if (mode === "nvidia") {
    ensureNvidiaPrompt();
    if (!nvidiaConfigured()) {
      setInlineError("mission", "NVIDIA analysis is unavailable until NVIDIA is configured. Connect a key or choose another mode explicitly.");
      return;
    }
    if (!capturedEvidenceAvailable()) {
      setInlineError("mission", "NVIDIA analysis needs a saved website scan for this brand. Run or load a scan first.");
      return;
    }
  }

  const body = {
    project_id: project.id,
    intent: els.missionIntent.value.trim(),
    mode,
    max_calls: Number(document.querySelector("#max-calls").value || 8),
    max_seconds: Number(document.querySelector("#max-seconds").value || 120),
    max_cost_usd: Number(document.querySelector("#max-cost").value || 0.5),
    client_request_id: crypto.randomUUID(),
  };

  if (!body.intent) {
    setInlineError("mission", "Enter a buyer question, or use a sample question.");
    els.missionIntent.focus();
    return;
  }
  if (/\[(type of product or service|your customer|the problem you solve)\]/.test(body.intent)) {
    setInlineError("mission", "Replace the bracketed words with a real buyer question before running research.");
    els.missionIntent.focus();
    return;
  }
  setInlineError("mission", "");
  state.missionSubmitting = true;
  state.pendingResultScroll = true;
  updateLaunchState();
  setBusy(els.launchButton, true, "Starting research…");
  try {
    const mission = await api("/api/missions", { method: "POST", body });
    state.activeMission = mission;
    const existing = state.missionsByProject.get(project.id) || [];
    state.missionsByProject.set(project.id, [mission, ...existing.filter((item) => item.id !== mission.id)]);
    renderMission();
    renderMissionList();
    startPollingIfNeeded();
  } catch (error) {
    state.pendingResultScroll = false;
    setInlineError("mission", error.message);
  } finally {
    state.missionSubmitting = false;
    setBusy(els.launchButton, false, mode === "nvidia" ? "Analyze with NVIDIA" : "Research this question");
    updateLaunchState();
  }
}

async function handleCancel() {
  if (!state.activeMission) return;
  els.cancelButton.disabled = true;
  try {
    state.activeMission = await api(`/api/missions/${encodeURIComponent(state.activeMission.id)}/cancel`, {
      method: "POST",
      body: {},
    });
    renderMission();
    stopPolling();
    if (state.activeMission.project_id) await loadProjectMissions(state.activeMission.project_id);
    toast("Mission cancellation requested.", "good");
  } catch (error) {
    toast(error.message, "bad");
    renderMission();
  }
}

async function handleDecision(event) {
  event.preventDefault();
  if (!state.activeMission) {
    toast("Select a mission before saving a decision.", "bad");
    return;
  }
  try {
    state.activeMission = await api(`/api/missions/${encodeURIComponent(state.activeMission.id)}/decision`, {
      method: "POST",
      body: {
        status: els.decisionStatus.value,
        note: els.decisionNote.value.trim(),
      },
    });
    renderMission();
    toast("Decision saved.", "good");
  } catch (error) {
    toast(error.message, "bad");
  }
}

async function handleForge(event) {
  event.preventDefault();
  if (!state.activeMission) {
    toast("Run or select research before testing a passage.", "bad");
    return;
  }
  const findingId = els.forgeFinding.value;
  if (!findingId) {
    toast("Choose a finding before comparing the passage.", "bad");
    return;
  }
  if (!els.forgeCandidate.value.trim()) {
    toast("Write a factual passage before comparing the two answers.", "bad");
    els.forgeCandidate.focus();
    return;
  }

  const button = els.forgeForm.querySelector("button");
  setBusy(button, true, "Running");
  try {
    state.activeMission = await api(`/api/missions/${encodeURIComponent(state.activeMission.id)}/forge`, {
      method: "POST",
      body: {
        ...(findingId.startsWith("page:") ? {source_id: findingId.slice(5)} : {finding_id: findingId}),
        candidate: els.forgeCandidate.value.trim(),
      },
    });
    renderMission();
    startPollingIfNeeded();
    toast("Passage comparison saved.", "good");
  } catch (error) {
    toast(error.message, "bad");
  } finally {
    setBusy(button, false, "Compare before and after");
  }
}

async function handleConfig(event) {
  event.preventDefault();
  const key = els.openaiKey.value;
  try {
    const result = await api("/api/config", {
      method: "POST",
      body: { openai_api_key: key },
    });
    els.openaiKey.value = "";
    state.capabilities.openai_configured = Boolean(result.openai_configured);
    state.capabilities.live_available = Boolean(result.openai_configured);
    if (result.openai_configured) els.missionForm.elements.mode.value = "live";
    renderCapabilities();
    updateLaunchState();
    els.openaiDialog.close();
    toast("OpenAI configured for this server process.", "good");
  } catch (error) {
    els.openaiKey.value = "";
    toast(error.message, "bad");
  }
}

async function handleNvidiaConfig(event) {
  event.preventDefault();
  const key = els.nvidiaKey.value;
  try {
    const result = await api("/api/config", {
      method: "POST",
      body: { nvidia_api_key: key },
    });
    els.nvidiaKey.value = "";
    state.capabilities.nvidia_configured = Boolean(result.nvidia_configured);
    state.capabilities.nvidia_available = Boolean(result.nvidia_configured || result.nvidia_available);
    if (result.nvidia_model) state.capabilities.nvidia_model = result.nvidia_model;
    if (result.captured_evidence_available !== undefined) state.capabilities.captured_evidence_available = Boolean(result.captured_evidence_available);
    if (state.capabilities.nvidia_configured && capturedEvidenceAvailable()) {
      els.missionForm.elements.mode.value = "nvidia";
      ensureNvidiaPrompt();
    }
    renderCapabilities();
    updateLaunchState();
    els.nvidiaDialog.close();
    toast("NVIDIA configured for this server process.", "good");
  } catch (error) {
    els.nvidiaKey.value = "";
    toast(error.message, "bad");
  }
}

function bindEvents() {
  document.querySelector("#reload-dashboard")?.addEventListener("click", reloadDashboard);
  window.addEventListener?.("focus", () => { checkDashboardVersion(); });
  document.addEventListener?.("visibilitychange", () => { if (!document.hidden) checkDashboardVersion(); });
  els.navWebsite.addEventListener("click", () => showWorkspace("website"));
  els.navAnswers.addEventListener("click", () => showWorkspace("answers"));
  els.navImprove?.addEventListener("click", () => showWorkspace("improve"));
  document.querySelector("#nav-measurement").addEventListener("click", () => showWorkspace("measurement"));
  document.querySelector("#measurement-import-kind").addEventListener("change", configureMeasurementImport);
  document.querySelector("#measurement-import-form").addEventListener("submit", importMeasurementFile);
  document.querySelector("#measurement-domain").addEventListener("change", () => {
    closeSearchSite();
    renderSearchSummary();
    renderMeasurementReport();
  });
  document.querySelector("#measurement-filter").addEventListener("input", renderMeasurementReport);
  document.querySelector("#measurement-refresh").addEventListener("click", loadMeasurements);
  els.navReports.addEventListener("click", () => {
    showWorkspace("reports");
    loadScanHistory().catch((error) => toast(error.message, "bad"));
  });
  els.projectSelect.addEventListener("change", () => {
    if (els.projectSelect.value) setActiveProject(els.projectSelect.value);
  });
  els.reportsProjectSelect.addEventListener("change", () => {
    if (els.reportsProjectSelect.value) setActiveProject(els.reportsProjectSelect.value);
  });
  els.scanForm.addEventListener("submit", handleScanSubmit);
  els.cancelScan.addEventListener("click", handleCancelScan);
  els.loadScanHistory.addEventListener("click", handleLoadScanHistory);
  els.crawlModeFull.addEventListener("change", applyCrawlModeDefaults);
  els.crawlModeSample.addEventListener("change", applyCrawlModeDefaults);
  els.editBrand.addEventListener("click", () => {
    const project = activeProject();
    if (project) editProject(project);
  });
  els.cancelBrandEdit.addEventListener("click", cancelBrandEdit);
  els.tryExample.addEventListener("click", tryExample);
  els.useMyBrand.addEventListener("click", () => {
    const savedBrand = state.projects.find((project) => !project.domain.endsWith(".example"));
    if (savedBrand) {
      setActiveProject(savedBrand.id);
      if (state.capabilities.live_available) {
        els.missionForm.elements.mode.value = "live";
        updateModeLabel();
      }
      els.missionIntent.value = "";
      els.missionForm.scrollIntoView({ behavior: motionBehavior(), block: "start" });
      els.missionIntent.focus({ preventScroll: true });
      toast("Selected " + savedBrand.brand + ". Enter a buyer question. Connect OpenAI to enable live research.", "good");
      return;
    }
    els.brandSetup.open = true;
    els.brandSetup.scrollIntoView({ behavior: motionBehavior(), block: "center" });
    document.querySelector("#project-brand").focus({ preventScroll: true });
  });
  els.sampleQuestion.addEventListener("click", () => {
    const recommendation = firstRecommendation(state.recommendationsByProject.get(state.activeProjectId));
    if (recommendation) {
      selectRecommendation(recommendation);
      return;
    }
    const project = activeProject();
    if (!isExampleProject(project)) {
      setInlineError("mission", "Scan this brand to get recommendations before choosing a real buyer question.");
      if (project) prepareScanForActiveProject();
      return;
    }
    setGeneratedQuestion(sampleQuestion(project));
    state.scanQuestionRequiresExplicitMode = false;
    setInlineError("mission", "");
    els.missionIntent.focus();
  });
  els.projectForm.addEventListener("submit", handleProjectSubmit);
  els.missionForm.addEventListener("submit", handleMissionSubmit);
  els.missionIntent.addEventListener("input", () => {
    if (els.missionIntent.value.trim() !== state.generatedQuestion) state.generatedQuestion = "";
  });
  els.missionForm.addEventListener("change", (event) => {
    if (event.target.name === "mode") {
      state.scanQuestionRequiresExplicitMode = false;
      setInlineError("mission", "");
      if (els.missionForm.elements.mode.value === "nvidia") ensureNvidiaPrompt();
      updateModeLabel();
      updateLaunchState();
    }
  });
  els.cancelButton.addEventListener("click", handleCancel);
  els.decisionForm.addEventListener("submit", handleDecision);
  els.forgeForm.addEventListener("submit", handleForge);
  els.configureOpenAI.addEventListener("click", openConfigDialog);
  els.connectOpenAIInline.addEventListener("click", openConfigDialog);
  els.connectNvidiaInline.addEventListener("click", openNvidiaDialog);
  els.closeDialog.addEventListener("click", () => {
    els.openaiKey.value = "";
    els.openaiDialog.close();
  });
  els.closeNvidiaDialog.addEventListener("click", () => {
    els.nvidiaKey.value = "";
    els.nvidiaDialog.close();
  });
  els.configForm.addEventListener("submit", handleConfig);
  els.nvidiaConfigForm.addEventListener("submit", handleNvidiaConfig);
  for (const link of [els.exportMarkdown, els.exportJson]) {
    link.addEventListener("click", (event) => {
      if (link.classList.contains("disabled-link")) event.preventDefault();
    });
  }
}

async function init() {
  bindEvents();
  window.OrreryGrowth?.init?.({
    api,
    getProjects: () => state.projects,
    getActiveProject: activeProject,
    setActiveProject,
    showWorkspace,
    toast,
    getCapabilities: () => state.capabilities,
    clientRequestId: () => crypto.randomUUID(),
  });
  renderCapabilities();
  applyCrawlModeDefaults();
  renderMission();
  renderScan();
  showWorkspace("website", { focus: false });
  try {
    await loadBootstrap();
    const restoredView = await restoreReloadDraft();
    if (!restoredView) {
      const initialView = initialWorkspaceViewFromUrl();
      if (initialView) showWorkspace(initialView, { focus: false });
    }
    loadScanHistory("", { hydrateLatest: true }).catch((error) => toast(error.message, "bad"));
  } catch (error) {
    els.healthPill.textContent = "API unavailable";
    els.healthPill.className = "pill pill-bad";
    els.healthPill.dataset.problem = "true";
    updateHeaderControls();
    toast(error.message, "bad");
  }
}

init();
