(() => {
  "use strict";

  const MAX_CSV_BYTES = 50_000;
  const MAX_CSV_ROWS = 500;

  const state = {
    api: null,
    getProjects: () => [],
    getActiveProject: () => null,
    setActiveProject: null,
    showWorkspace: null,
    toast: null,
    getCapabilities: () => ({}),
    clientRequestId: () => String(Date.now()),
    initialized: false,
    projectId: null,
    data: null,
    workerData: null,
    evidenceData: null,
    evidenceDrafts: {},
    evidenceEpoch: 0,
    evidenceBusy: false,
    discoveryData: null,
    discoveryEpoch: 0,
    discoveryBusy: false,
    discoveryLoading: false,
    discoverySelection: new Set(),
    discoveryQueries: [],
    discoveryCatalog: null,
    workerEdits: {},
    selectedOpportunityId: "",
    selectedCycleId: "",
    selectedWorkerBriefId: "",
    customOpportunity: null,
    loading: false,
    requestId: 0,
    draftRequestId: 0,
    manualSourceDomainProjectId: null,
    draftRestored: null,
  };

  const els = {};

  function text(value, fallback = "") {
    if (value === null || value === undefined || value === "") return fallback;
    return String(value);
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2).toLowerCase(), value);
      else node.setAttribute(key, String(value));
    }
    const list = Array.isArray(children) ? children : [children];
    for (const child of list) {
      if (child === null || child === undefined) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function field(selector) {
    return document.querySelector(selector);
  }

  function setError(message) {
    if (!els.error) return;
    els.error.hidden = !message;
    els.error.textContent = message || "";
  }

  function setStatus(message, tone = "neutral") {
    if (!els.status) return;
    els.status.hidden = !message;
    els.status.dataset.tone = tone;
    els.status.textContent = message || "";
  }

  function setWorkerStatus(message, tone = "neutral") {
    setStatus(message, tone);
    if (message && state.toast) state.toast(message, tone);
  }

  function activeProject() {
    return state.getActiveProject() || null;
  }

  function normalizeHost(value) {
    const raw = text(value).trim().toLowerCase();
    if (!raw) return "";
    try {
      return new URL(raw.includes("://") ? raw : `https://${raw}`).hostname.replace(/^www\./, "");
    } catch {
      return raw.replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0];
    }
  }

  function domainMatchesProject(sourceDomain, project) {
    const source = normalizeHost(sourceDomain);
    const target = normalizeHost(project && project.domain);
    return Boolean(source && target && source === target);
  }

  function csvStats(csv) {
    const bytes = new TextEncoder().encode(csv).length;
    const rows = csv.split(/\r?\n/).filter((line) => line.trim()).length;
    return { bytes, rows };
  }

  function formatDate(value) {
    if (!value) return "unknown date";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return text(value, "unknown date");
    return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }

  function metricText(metrics, delta = false) {
    if (!metrics || typeof metrics !== "object") return "Metrics unknown";
    const labels = { clicks: "Search clicks", impressions: "Search impressions", ctr: "CTR", position: "Average position", sessions: "Sessions", conversions: "Goal completions", conversion_rate: "Conversion rate" };
    const values = Object.entries(labels).filter(([key]) => typeof metrics[key] === "number" && Number.isFinite(metrics[key]));
    if (!values.length) return "Metrics unknown";
    return values.map(([key, label]) => {
      const value = metrics[key];
      const rate = key === "ctr" || key === "conversion_rate";
      const display = rate ? `${(value * 100).toFixed(1)}${delta ? " percentage points" : "%"}` : String(Number(value.toFixed(2)));
      return `${label}: ${display}`;
    }).join(" · ");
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

  function sourceLink(url, label = "") {
    const href = safeUrl(url);
    if (!href) return el("span", { text: text(url, "Source URL unknown") });
    return el("a", { class: "source-link", href, target: "_blank", rel: "noreferrer", text: label || href });
  }

  function currentMode() {
    const checked = document.querySelector('input[name="growth-draft-mode"]:checked');
    return checked ? checked.value : "manual";
  }

  function nvidiaReady() {
    const caps = state.getCapabilities() || {};
    return Boolean(caps.nvidia_configured && caps.nvidia_available);
  }

  function selectedOpportunity() {
    if (state.customOpportunity && state.customOpportunity.id === state.selectedOpportunityId) return state.customOpportunity;
    const opportunities = (state.data && state.data.opportunities) || [];
    return opportunities.find((item) => item.id === state.selectedOpportunityId) || opportunities[0] || null;
  }

  function selectedCycle() {
    const cycles = (state.data && state.data.cycles) || [];
    return cycles.find((item) => item.id === state.selectedCycleId) || cycles[0] || null;
  }

  function latestVersion(cycle) {
    const versions = Array.isArray(cycle && cycle.versions) ? cycle.versions : [];
    return versions[versions.length - 1] || null;
  }

  function expectedHash(cycle) {
    const latest = latestVersion(cycle);
    return text(latest && latest.hash, text(cycle && (cycle.expected_hash || cycle.hash), ""));
  }

  function expectedVersion(cycle) {
    const latest = latestVersion(cycle);
    return text(latest && latest.version, text(cycle && (cycle.expected_version || cycle.version), ""));
  }

  function canMutateCycle(cycle) {
    return Boolean(expectedHash(cycle) && expectedVersion(cycle));
  }

  function workerOwnedCycle(cycle) {
    return text(cycle?.client_request_id).startsWith("worker:");
  }

  function canApproveCycle(cycle) {
    return !workerOwnedCycle(cycle) && canMutateCycle(cycle) && !["draft_held", "held", "drafting", "approved", "published", "evaluated"].includes(text(cycle && cycle.status));
  }

  function isApproved(cycle) {
    return Boolean(cycle && (cycle.status === "approved" || (Array.isArray(cycle.approvals) && cycle.approvals.length)));
  }

  function isPublicationReported(cycle) {
    return Boolean(cycle && (cycle.status === "published" || cycle.status === "evaluated" || (cycle.publication && Object.keys(cycle.publication).length)));
  }

  function cycleTitle(cycle) {
    return text(cycle && (cycle.title || cycle.opportunity_title || cycle.target_url), "Page improvement draft");
  }

  function sourceKind() {
    return field('input[name="growth-import-kind"]:checked')?.value || "gsc";
  }

  function templateHeaders(kind = sourceKind()) {
    return kind === "posthog" ? "Path,Sessions,Conversions\n" : "Top pages,Clicks,Impressions,CTR,Position\n";
  }

  function updateTemplateLink() {
    if (!els.templateLink) return;
    const kind = sourceKind();
    els.templateLink.href = `data:text/csv;charset=utf-8,${encodeURIComponent(templateHeaders(kind))}`;
    els.templateLink.download = kind === "posthog" ? "orrery-posthog-template.csv" : "orrery-gsc-template.csv";
    els.templateLink.textContent = kind === "posthog" ? "Download PostHog CSV template" : "Download GSC CSV template";
  }

  function updateImportFieldVisibility() {
    const posthog = sourceKind() === "posthog";
    els.conversionGoal?.closest("label")?.classList.toggle("is-muted", !posthog);
    els.trafficSegment?.closest("label")?.classList.toggle("is-muted", !posthog);
    if (!posthog) {
      if (els.conversionGoal) els.conversionGoal.value = "";
      if (els.trafficSegment) els.trafficSegment.value = "unknown";
    }
    updateTemplateLink();
  }

  function resetProjectScopedState(project) {
    state.requestId += 1;
    state.draftRequestId += 1;
    state.loading = false;
    if (els.draftButton) els.draftButton.disabled = false;
    state.data = null;
    state.selectedOpportunityId = "";
    state.selectedCycleId = "";
    state.selectedWorkerBriefId = "";
    state.customOpportunity = null;
    state.workerData = null;
    state.evidenceData = null;
    state.evidenceEpoch += 1;
    state.evidenceBusy = false;
    resetDiscovery();
    if (els.evidenceForm) { els.evidenceForm.hidden = true; delete els.evidenceForm.dataset.projectId; }
    setEvidenceMessage();
    sessionStorage.removeItem("orrery.growthDraft");
    if (els.sourceDomain) {
      els.sourceDomain.value = text(project && project.domain, "");
      state.manualSourceDomainProjectId = project && project.id;
    }
  }

  function api(path, options) {
    if (!state.api) return Promise.reject(new Error("Growth API is unavailable."));
    return state.api(path, options);
  }

  function renderProjectSelect() {
    if (!els.projectSelect) return;
    const projects = state.getProjects() || [];
    const active = activeProject();
    els.projectSelect.replaceChildren();
    if (!projects.length) {
      els.projectSelect.append(el("option", { value: "", text: "No saved brands" }));
      els.projectSelect.disabled = true;
      return;
    }
    els.projectSelect.disabled = false;
    for (const project of projects) {
      els.projectSelect.append(el("option", { value: project.id, text: `${text(project.brand, project.name || "Brand")} · ${text(project.domain, "domain unknown")}` }));
    }
    if (active) {
      els.projectSelect.value = active.id;
      if (els.sourceDomain && (!els.sourceDomain.value || state.manualSourceDomainProjectId !== active.id)) {
        els.sourceDomain.value = text(active.domain, "");
        state.manualSourceDomainProjectId = active.id;
      }
    }
  }

  function renderLimits() {
    if (!els.limits) return;
    const limits = (state.data && state.data.limits) || {};
    els.limits.textContent = `CSV imports are limited to ${text(limits.max_csv_kb, "50")}KB and ${text(limits.max_rows, "500")} rows. Orrery stores the import as read-only evidence; it does not connect to Google, PostHog, a CMS, or your website.`;
  }

  function renderImports() {
    if (!els.importList) return;
    const imports = (state.data && state.data.imports) || [];
    if (!imports.length) {
      els.importList.className = "growth-list empty";
      els.importList.textContent = "No read-only analytics imports yet.";
      renderEvaluateSelectors();
      return;
    }
    els.importList.className = "growth-list";
    els.importList.replaceChildren(...imports.map((item) => el("article", { class: "growth-row" }, [
      el("div", {}, [
        el("h4", { text: `${text(item.source_kind || item.kind, "import").toUpperCase()} · ${text(item.source_domain, "domain unknown")}` }),
        el("p", { class: "help-text", text: `${text(item.start_date, "start unknown")} to ${text(item.end_date, "end unknown")} · ${text(item.row_count, "unknown")} rows` }),
      ]),
      el("span", { class: "mini-pill muted", text: text(item.status, "read-only") }),
    ])));
    renderEvaluateSelectors();
  }

  function capturedPageDetails() {
    const overviewPages = (state.data && (state.data.pages || ((state.data.overview || {}).pages))) || [];
    if (!overviewPages.length) return null;
    return el("details", { class: "scan-details" }, [
      el("summary", { text: `Captured pages (${overviewPages.length})` }),
      el("p", { class: "help-text", text: "Choose a captured page to prepare a manual draft even if it is not in the top opportunities." }),
      ...overviewPages.slice(0, 80).map((page) => el("button", { class: "growth-cycle", type: "button", onClick: () => selectCapturedPage(page) }, [
        el("span", { class: "item-title", text: text(page.title || page.url, "Captured page") }),
        el("span", { class: "item-meta", text: text(page.url, "URL unknown") }),
      ])),
    ]);
  }

  function renderOpportunity(item, selected) {
    const metrics = { ...(item.gsc_baseline || {}), ...(item.posthog_baseline || {}), ...(item.source_metrics || item.metrics || {}) };
    const missing = item.missing_data || item.unknowns || [];
    const outcome = item.outcome_context || {};
    return el("button", { class: `growth-opportunity${selected ? " selected" : ""}`, type: "button", onClick: () => selectOpportunity(item.id) }, [
      el("span", { class: "item-title", text: text(item.title || item.page_url, "Untitled page") }),
      el("span", { class: "item-meta", text: text(item.page_url || item.url, "Existing page URL unknown") }),
      el("span", { class: "help-text", text: text(item.why || item.reason, "Opportunity reason unknown.") }),
      el("small", { text: `${text(item.action_type, "page update")} · ${metricText(metrics)}` }),
      outcome.reason ? el("small", { text: `Work context: ${outcome.reason} Next: ${text(outcome.next_action, "Review current work")}` }) : null,
      missing.length ? el("small", { text: `Missing data: ${missing.map((value) => text(value)).join(", ")}` }) : el("small", { text: "Missing data: unknown" }),
    ]);
  }

  function renderOpportunities() {
    if (!els.opportunities) return;
    const opportunities = (state.data && state.data.opportunities) || [];
    if (!opportunities.length) {
      const pages = capturedPageDetails();
      if (pages) {
        els.opportunities.className = "growth-list";
        els.opportunities.replaceChildren(
          el("p", { class: "help-text", text: "No ranked opportunities yet. You can choose a captured existing page manually." }),
          pages,
        );
      } else {
        els.opportunities.className = "growth-list empty";
        els.opportunities.textContent = "Import GSC or PostHog CSV data to see existing-page opportunities.";
        state.selectedOpportunityId = "";
      }
      renderDraftPanel();
      return;
    }
    const hasCustomSelection = state.customOpportunity && state.customOpportunity.id === state.selectedOpportunityId;
    if (!state.selectedOpportunityId || (!hasCustomSelection && !opportunities.some((item) => item.id === state.selectedOpportunityId))) {
      state.selectedOpportunityId = opportunities[0].id;
      state.customOpportunity = null;
    }
    els.opportunities.className = "growth-list";
    const pageDetails = capturedPageDetails();
    els.opportunities.replaceChildren(...[
      hasCustomSelection ? renderOpportunity(state.customOpportunity, true) : null,
      ...opportunities.map((item) => renderOpportunity(item, item.id === state.selectedOpportunityId)),
      pageDetails,
    ].filter(Boolean));
    renderDraftPanel();
    renderActiveImprovement();
    renderDiscovery();
    loadDiscovery();
  }

  function selectCapturedPage(page) {
    state.customOpportunity = {
      id: `captured:${text(page.url, "unknown")}`,
      page_url: page.url,
      title: page.title || page.url,
      why: "Captured page selected manually from the latest website scan.",
      action_type: "manual_page_revision",
      scan_id: page.scan_id,
      evidence: [{ field: "captured_page", observed: text(page.title || page.url, "Captured page"), url: page.url }],
      source_import_ids: [],
    };
    state.selectedOpportunityId = state.customOpportunity.id;
    renderOpportunities();
  }

  function renderDraftPanel() {
    if (!els.draftPanel) return;
    const opportunity = selectedOpportunity();
    if (!opportunity) {
      els.draftPanel.hidden = true;
      return;
    }
    els.draftPanel.hidden = false;
    const nvidiaInput = field("#growth-mode-nvidia");
    if (nvidiaInput) {
      nvidiaInput.disabled = !nvidiaReady();
      nvidiaInput.closest(".mode-option")?.classList.toggle("disabled", !nvidiaReady());
      if (nvidiaInput.disabled && nvidiaInput.checked) field("#growth-mode-manual").checked = true;
    }
    const source = text(opportunity.page_url || opportunity.url, "Existing page URL unknown");
    els.draftPanel.querySelector("#growth-selected-page").textContent = source;
    els.draftPanel.querySelector("#growth-selected-why").textContent = text(opportunity.why || opportunity.reason, "Opportunity reason unknown.");
    const note = els.draftPanel.querySelector("#growth-draft-mode-note");
    if (note) note.textContent = nvidiaReady()
      ? "Manual draft is the default. Choose NVIDIA only when you explicitly want a model draft from the imported evidence."
      : "Manual draft is available now. Connect NVIDIA in AI answers before choosing NVIDIA draft mode.";
  }

  function renderCycles() {
    if (!els.cycleList) return;
    const cycles = (state.data && state.data.cycles) || [];
    if (!cycles.length) {
      els.cycleList.className = "growth-list empty";
      els.cycleList.textContent = "No improvement cycles yet.";
      renderCycle(null);
      return;
    }
    if (!state.selectedCycleId || !cycles.some((item) => item.id === state.selectedCycleId)) state.selectedCycleId = cycles[0].id;
    els.cycleList.className = "growth-list";
    els.cycleList.replaceChildren(...cycles.map((cycle) => el("button", { class: `growth-cycle${cycle.id === state.selectedCycleId ? " selected" : ""}`, type: "button", onClick: () => selectCycle(cycle.id) }, [
      el("span", { class: "item-title", text: cycleTitle(cycle) }),
      el("span", { class: "item-meta", text: `${statusLabel(cycle.status)} · ${formatDate(cycle.updated_at || cycle.created_at)}` }),
    ])));
    renderCycle(selectedCycle());
  }

  function evidenceItems(items) {
    if (!Array.isArray(items) || !items.length) return [el("p", { class: "empty", text: "Supporting evidence unknown." })];
    return items.map((item) => {
      const url = text(item.url || item.source_url || item.page_url, "");
      const label = text(item.title || item.field || url, "Evidence source");
      return el("div", { class: "citation-row" }, [
        url ? el("a", { href: url, target: "_blank", rel: "noreferrer", text: label }) : el("strong", { text: label }),
        el("p", { text: text(item.observed || item.quote || item.summary || item.text, "No excerpt recorded.") }),
      ]);
    });
  }

  function baselineEvidenceItems(cycle) {
    const frozen = cycle.frozen_evidence || {};
    if (Array.isArray(frozen.evidence)) return frozen.evidence;
    if (Array.isArray(cycle.supporting_evidence)) return cycle.supporting_evidence;
    if (Array.isArray(cycle.evidence)) return cycle.evidence;
    return [];
  }

  function baselineText(cycle) {
    const frozen = cycle.frozen_evidence || {};
    if (typeof frozen === "string") return frozen;
    const evidence = baselineEvidenceItems(cycle);
    if (evidence.length) return evidence.map((item) => `${text(item.field, "evidence")}: ${text(item.observed || item.quote || item.text, "unknown")}`).join("\n\n");
    return text(cycle.baseline_text || cycle.frozen_baseline || frozen.excerpt || frozen.text || cycle.baseline, "Frozen metadata/excerpt unavailable.");
  }

  function workerSteps(cycle) {
    const steps = cycle.timeline || cycle.worker_steps || cycle.steps || [];
    if (!Array.isArray(steps) || !steps.length) return [el("li", { text: "Draft steps unknown." })];
    return steps.map((step) => el("li", { text: `${text(step.step || step.role || step.status || step.title, "Step")} · ${text(step.summary || step.message || step.status || step, "unknown")}` }));
  }

  function versionProvenance(cycle) {
    const latest = latestVersion(cycle) || {};
    return text(latest.provenance_status || latest.provenance || cycle.provenance_status || cycle.provenance || cycle.draft_provenance, "unknown");
  }

  function rollbackScope(cycle) {
    const latest = latestVersion(cycle) || {};
    return text(latest.rollback_scope || cycle.rollback_scope, "captured metadata and excerpts only");
  }

  function statusLabel(status) {
    const labels = {
      draft: "Draft ready",
      drafting: "Drafting",
      draft_held: "Held for review",
      approved: "Approved",
      published: "Publication reported",
      evaluated: "Evaluated",
    };
    return labels[status] || text(status, "Draft").replace(/_/g, " ");
  }

  function sourceKindLabel(kind) {
    return kind === "posthog" ? "PostHog" : kind === "gsc" ? "GSC" : text(kind, "Source");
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
      limited: "limited; more evidence needed",
      sufficient_for_structural_review: "sufficient for structural review",
      adequate: "adequate for this review",
      complete: "complete",
    };
    return known[raw] || raw.replace(/_/g, " ");
  }

  function cycleEditorialGuidance(cycle) {
    const latest = latestVersion(cycle) || {};
    const items = Array.isArray(cycle && cycle.editorial_guidance) ? cycle.editorial_guidance : latest.editorial_guidance;
    return Array.isArray(items) ? items : [];
  }

  function cycleEditorialReview(cycle) {
    const latest = latestVersion(cycle) || {};
    const review = (cycle && cycle.editorial_review) || latest.editorial_review;
    return review && typeof review === "object" ? review : {};
  }

  function cycleRevisionDelta(cycle) {
    const latest = latestVersion(cycle) || {};
    const delta = (cycle && cycle.revision_delta) || latest.revision_delta;
    return delta && typeof delta === "object" ? delta : {};
  }

  function reviewQuestionItems(review) {
    const direct = Array.isArray(review.questions) ? review.questions : [];
    const pageReviews = Array.isArray(review.page_reviews) ? review.page_reviews : [];
    return [
      ...direct,
      ...pageReviews.flatMap((page) => Array.isArray(page.questions) ? page.questions : []),
    ];
  }

  function renderEditorialGuidance(cycle) {
    const items = uniquePrinciples(cycleEditorialGuidance(cycle));
    if (!items.length) return null;
    return el("details", { class: "scan-details growth-guidance" }, [
      el("summary", { text: `Why this draft · ${items.length} reviewed principle${items.length === 1 ? "" : "s"}` }),
      el("p", { class: "help-text", text: "Reviewed guidance explains draft rationale. It is not evidence that this page already creates new reader value." }),
      el("ul", { class: "principle-list" }, items.slice(0, 6).map((item) => el("li", {}, [
        el("strong", {}, [item.source_url ? sourceLink(item.source_url, text(item.title, "Reviewed source")) : text(item.title, "Reviewed source")]),
        el("p", { text: text(item.principle, "No principle summary recorded.") }),
        valueList(item.acceptance_criteria).length ? el("p", { class: "item-meta", text: `Acceptance: ${valueList(item.acceptance_criteria).join("; ")}` }) : null,
        valueList(item.caveats).length ? el("p", { class: "item-meta", text: `Caveat: ${valueList(item.caveats).join("; ")}` }) : null,
      ]))),
    ]);
  }

  function renderReviewerSignals(cycle) {
    const review = cycleEditorialReview(cycle);
    const delta = cycleRevisionDelta(cycle);
    const adequacy = review.evidence_adequacy && typeof review.evidence_adequacy === "object" ? review.evidence_adequacy : {};
    const completeness = review.evidence_completeness && typeof review.evidence_completeness === "object" ? review.evidence_completeness : {};
    const adequacyStatus = text(adequacy.status || review.evidence_adequacy_status, "");
    const completenessStatus = text(completeness.status || review.evidence_completeness_status, "");
    const questions = reviewQuestionItems(review);
    const checks = Array.isArray(review.checks) ? review.checks : [];
    const unknowns = questions.filter((item) => item && item.answer_status !== "observed");
    const openChecks = checks.filter((item) => item && item.status !== "observed" && item.status !== "pass" && item.status !== "passed");
    const status = text(delta.status, "");
    const signals = [];

    if (adequacyStatus) {
      signals.push(el("span", { class: `review-signal ${goodReviewStatus(adequacyStatus) ? "good" : "warn"}`, text: `Evidence adequacy: ${evidenceStatusLabel(adequacyStatus)}` }));
    }
    if (completenessStatus) {
      signals.push(el("span", { class: `review-signal ${goodReviewStatus(completenessStatus) ? "good" : "warn"}`, text: `Completeness: ${evidenceStatusLabel(completenessStatus)}` }));
    }
    if (unknowns.length) {
      signals.push(el("span", { class: "review-signal warn", text: `${unknowns.length} review check${unknowns.length === 1 ? "" : "s"} unknown or not observed` }));
    }
    if (openChecks.length) {
      signals.push(el("span", { class: "review-signal warn", text: `${openChecks.length} reviewer check${openChecks.length === 1 ? "" : "s"} still open` }));
    }
    if (status) {
      signals.push(el("span", { class: `review-signal ${status === "changed" ? "good" : "warn"}`, text: `Revision delta: ${status.replace(/_/g, " ")}` }));
    }

    if (!signals.length && !review.recommended_action && !delta.summary && !adequacy.reason) return null;
    return el("div", { class: "growth-review-signals" }, [
      ...signals,
      status === "unchanged" ? el("p", { class: "inline-alert", text: "The latest draft is reported unchanged. Do not approve it as new reader value without an actual revision." }) : null,
      status === "unknown" ? el("p", { class: "inline-alert", text: "The backend could not confirm whether this draft changed the baseline. Review the text before approval." }) : null,
      review.recommended_action ? el("p", { class: "help-text", text: `Reviewer action: ${plainLabel(review.recommended_action)}` }) : null,
      delta.summary ? el("p", { class: "help-text", text: `Revision check: ${text(delta.summary)}` }) : null,
      adequacy.reason ? el("p", { class: "help-text", text: text(adequacy.reason) }) : null,
      el("p", { class: "help-text", text: "Human edits and provenance show review control only; follow-up imports are still needed to observe reader or search impact." }),
    ]);
  }

  function renderTechnicalCycleDetails(cycle) {
    return el("details", { class: "scan-details" }, [
      el("summary", { text: "Version details" }),
      el("p", { class: "help-text", text: `Version ${text(expectedVersion(cycle), "unknown")} · hash ${text(expectedHash(cycle), "unknown")}` }),
    ]);
  }

  function renderCycle(cycle) {
    if (!els.cyclePanel) return;
    if (!cycle) {
      els.cyclePanel.className = "growth-cycle-panel empty";
      delete els.cyclePanel.dataset.growthCycleId;
      els.cyclePanel.replaceChildren(document.createTextNode("Select an opportunity and prepare a draft."));
      return;
    }
    const sameCycle = els.cyclePanel.dataset.growthCycleId === text(cycle.id);
    const openSections = sameCycle ? new Set(Array.from(els.cyclePanel.querySelectorAll("details[open] > summary"), node => node.textContent)) : new Set();
    const retainedFields = sameCycle ? Array.from(els.cyclePanel.querySelectorAll("input[id], select[id]"), node => [node.id, node.value]) : [];
    const focusedId = sameCycle && els.cyclePanel.contains(document.activeElement) ? document.activeElement.id : "";
    els.cyclePanel.className = "growth-cycle-panel";
    els.cyclePanel.dataset.growthCycleId = text(cycle.id, "");
    const latest = latestVersion(cycle);
    const baseline = baselineText(cycle);
    const proposed = text(cycle.revised_text || (latest && latest.text) || cycle.proposed_text || cycle.draft_text, "");
    els.cyclePanel.replaceChildren(...[
      el("div", { class: "report-heading" }, [
        el("div", {}, [
          el("h3", { text: cycleTitle(cycle) }),
          el("p", { class: "help-text", text: `${text(cycle.mode, "manual").replace(/_/g, " ")} · ${statusLabel(cycle.status)}` }),
        ]),
        el("div", { class: "export-actions" }, [
          el("a", { class: "button button-secondary", href: `/api/projects/${encodeURIComponent(state.projectId)}/growth/cycles/${encodeURIComponent(cycle.id)}/export?format=markdown`, text: "Markdown" }),
          el("a", { class: "button button-secondary", href: `/api/projects/${encodeURIComponent(state.projectId)}/growth/cycles/${encodeURIComponent(cycle.id)}/export?format=json`, text: "JSON" }),
        ]),
      ]),
      cycle.safe_error_reason ? el("p", { class: "inline-alert", text: text(cycle.safe_error_reason, "Draft was held for review.") }) : null,
      cycle.status === "drafting" ? el("p", { class: "help-text", text: "Draft is still being prepared. Orrery will refresh this cycle shortly." }) : null,
      !canMutateCycle(cycle) ? el("p", { class: "help-text", text: "Approval and publication are disabled until the backend returns a version and hash." }) : null,
      ["draft_held", "held"].includes(cycle.status) ? el("p", { class: "help-text", text: "This held draft cannot be approved or recorded as published." }) : null,
      el("div", { class: "growth-two-column" }, [
        el("section", {}, [el("h4", { text: "Frozen baseline" }), el("p", { text: baseline })]),
        el("section", {}, [
          el("label", { for: "growth-revised-text" }, [el("span", { text: "Proposed revision" })]),
          proposed.includes("Proposed metadata values to review:")
            ? el("div", { class: "finding-action" }, proposed.split("Proposed metadata values to review:")[1].split("\n\n")[0].trim().split("\n").map((line) => el("p", { text: line.replace(/^- /, "") })))
            : null,
          el("textarea", { id: "growth-revised-text", rows: "9", readonly: workerOwnedCycle(cycle) }, proposed),
          workerOwnedCycle(cycle) ? el("p", { class: "help-text", text: "This revision belongs to a worker brief. Review and edit it in the worker handoff so its draft, approval and measurement evidence stay bound to the same revision." }) : null,
        ]),
      ]),
      el("details", { class: "scan-details" }, [
        el("summary", { text: "Supporting evidence and provenance" }),
        el("p", { class: "help-text", text: "These checks explain controlled source-based draft provenance. They are not fact validation, SEO proof, ranking measurement, or AI-citation measurement." }),
        el("div", { class: "citation-list" }, evidenceItems(baselineEvidenceItems(cycle))),
        cycle.frozen_baseline_imports && cycle.frozen_baseline_imports.length ? el("p", { class: "help-text", text: `Frozen imports: ${cycle.frozen_baseline_imports.map((item) => text(item.id || item.source_kind || item)).join(", ")}` }) : null,
        el("h4", { text: "Worker steps" }),
        el("ol", {}, workerSteps(cycle)),
        el("p", { class: "help-text", text: `Provenance: ${versionProvenance(cycle)}. Rollback scope: ${rollbackScope(cycle)}.` }),
      ]),
      renderEditorialGuidance(cycle),
      renderReviewerSignals(cycle),
      el("div", { class: "form-actions" }, [
        workerOwnedCycle(cycle) ? el("button", { id: "growth-open-worker", class: "button button-secondary", type: "button", text: "Open worker revision", onClick: () => openCycleWorker(cycle) }) : null,
        el("button", { id: "growth-approve", class: "button button-primary", type: "button", text: "Approve reviewed revision", disabled: !canApproveCycle(cycle), onClick: approveCycle }),
      ]),
      renderTechnicalCycleDetails(cycle),
      renderPublicationPanel(cycle),
      renderEvaluationPanel(cycle),
    ].filter((node) => node !== null && node !== undefined));
    restoreCycleDraft(cycle.id);
    renderEvaluateSelectors();
    for (const summary of els.cyclePanel.querySelectorAll("details > summary")) {
      if (openSections.has(summary.textContent)) summary.parentElement.open = true;
    }
    for (const [id, value] of retainedFields) {
      const node = document.getElementById(id);
      if (node && (node.tagName !== "SELECT" || Array.from(node.options).some(option => option.value === value))) node.value = value;
    }
    if (focusedId) document.getElementById(focusedId)?.focus({ preventScroll: true });
    renderActiveImprovement();
  }

  function renderPublicationPanel(cycle) {
    return el("details", { class: "scan-details" }, [
      el("summary", { text: "Record publication" }),
      el("p", { class: "help-text", text: "This is a user-reported journal entry. Orrery does not publish to or change the customer website." }),
      el("form", { id: "growth-publication-form", class: "growth-inline-form", onSubmit: recordPublication }, [
        el("label", {}, [el("span", { text: "Published URL" }), el("input", { id: "growth-publication-url", name: "url", type: "url", placeholder: text(cycle.target_url || cycle.url || cycle.page_url, "https://example.com/page") })]),
        el("label", {}, [el("span", { text: "Published date" }), el("input", { id: "growth-published-date", name: "published_date", type: "date" })]),
        !isApproved(cycle) ? el("p", { class: "help-text", text: "Approve the reviewed revision before recording publication." }) : null,
        el("button", { class: "button button-secondary", type: "submit", disabled: !canMutateCycle(cycle) || !isApproved(cycle) || isPublicationReported(cycle), text: "Record publication" }),
      ]),
    ]);
  }

  function renderEvaluationPanel(cycle) {
    return el("details", { class: "scan-details" }, [
      el("summary", { text: "Evaluate observed changes" }),
      el("p", { class: "help-text", text: "Import follow-up GSC or PostHog data first, then compare observed changes. Missing data remains unknown." }),
      renderEvaluationResult(cycle),
      el("form", { id: "growth-evaluate-form", class: "growth-inline-form", onSubmit: evaluateCycle }, [
        el("label", {}, [el("span", { text: "GSC follow-up import" }), el("select", { id: "growth-evaluate-gsc", name: "gsc_import_id" })]),
        el("label", {}, [el("span", { text: "PostHog follow-up import" }), el("select", { id: "growth-evaluate-posthog", name: "posthog_import_id" })]),
        !isPublicationReported(cycle) ? el("p", { class: "help-text", text: "Record publication before evaluating follow-up imports." }) : null,
        el("button", { class: "button button-secondary", type: "submit", disabled: !isPublicationReported(cycle), text: "Evaluate observed changes" }),
      ]),
    ]);
  }

  function renderEvaluationResult(cycle) {
    const result = cycle && cycle.evaluation && (cycle.evaluation.result || cycle.evaluation);
    if (!result) return null;
    const deltas = Array.isArray(result.deltas) ? result.deltas : [];
    const needsMoreData = result.status === "needs_more_data" || Boolean(result.needs_more_data);
    const reason = text(result.reason || (result.needs_more_data && result.needs_more_data.reason), "reason unknown");
    const recommendation = needsMoreData ? "Wait" : text(result.recommendation, "Investigate");
    return el("div", { class: "growth-evaluation-result" }, [
      el("h4", { text: `Recommendation: ${recommendation}` }),
      needsMoreData ? el("p", { class: "help-text", text: `Needs more data: ${reason}` }) : null,
      deltas.length ? el("div", { class: "citation-list" }, deltas.map((delta) => el("div", { class: "citation-row" }, [
        el("strong", { text: sourceKindLabel(delta.source_kind || delta.metric || delta.name) }),
        el("p", { text: metricText(delta.observed_deltas || delta, true) }),
      ]))) : el("p", { class: "help-text", text: "No observed deltas recorded yet." }),
    ]);
  }

  function renderEvaluateSelectors() {
    for (const [selector, kind] of [["#growth-evaluate-gsc", "gsc"], ["#growth-evaluate-posthog", "posthog"]]) {
      const select = field(selector);
      if (!select) continue;
      const imports = ((state.data && state.data.imports) || []).filter((item) => (item.source_kind || item.kind) === kind);
      select.replaceChildren(el("option", { value: "", text: `No ${kind.toUpperCase()} import selected` }), ...imports.map((item) => el("option", { value: item.id, text: `${text(item.source_domain, "domain")} · ${text(item.start_date, "?")} to ${text(item.end_date, "?")}` })));
    }
  }


  const evidenceFields = { target_url: "evidence-target-url", buyer_intent: "evidence-buyer-intent", criterion: "evidence-criterion", claim: "evidence-claim", qualification: "evidence-qualification", evidence_type: "evidence-type" };
  const relationshipLabels = { owned: "Owned", controlled: "Controlled", customer_partner: "Customer / partner", sponsored: "Sponsored", independent_editorial: "Independent editorial (declared)", unknown: "Unknown" };

  function setEvidenceMessage(message = "", error = false) {
    if (els.evidenceError) { els.evidenceError.hidden = !error || !message; els.evidenceError.textContent = error ? message : ""; }
    if (els.evidenceStatus) { els.evidenceStatus.hidden = error || !message; els.evidenceStatus.textContent = error ? "" : message; els.evidenceStatus.dataset.tone = "good"; }
  }

  function evidenceGaps() {
    return state.evidenceData?.project_id === state.projectId ? (state.evidenceData.gaps || []).filter(gap => gap.project_id === state.projectId) : [];
  }

  function evidenceCurrent(projectId, epoch) {
    return activeProject()?.id === projectId && state.projectId === projectId && state.evidenceEpoch === epoch;
  }

  function rememberEvidenceDraft() {
    const draft = state.evidenceDrafts[state.projectId];
    if (!draft || els.evidenceForm?.hidden || els.evidenceForm?.dataset.projectId !== state.projectId) return null;
    for (const [key, id] of Object.entries(evidenceFields)) draft[key] = field(`#${id}`)?.value || "";
    draft.sources = Array.from(els.evidenceSources.querySelectorAll("[data-evidence-source]")).map(card => Object.fromEntries(Array.from(card.querySelectorAll("[data-source-field]")).map(input => [input.dataset.sourceField, input.value])));
    return draft;
  }

  function evidenceSelect(options, value, attrs = {}) {
    return el("select", attrs, Object.entries(options).map(([key, label]) => el("option", { value: key, text: label, selected: key === value })));
  }

  function renderEvidenceSources(draft) {
    els.evidenceSources.replaceChildren(...draft.sources.map((source, index) => {
      const control = (label, key, type = "text") => el("label", {}, [el("span", { text: label }), el(type === "textarea" ? "textarea" : "input", { "data-source-field": key, type: type === "textarea" ? null : type, value: type === "textarea" ? null : text(source[key]), rows: type === "textarea" ? "3" : null, required: ["source_url", "supporting_quote"].includes(key), "aria-label": `Source ${index + 1} ${label}` }, type === "textarea" ? text(source[key]) : [])]);
      return el("div", { class: "evidence-source", "data-evidence-source": index }, [
        el("div", { class: "evidence-source-head" }, [el("h4", { text: `Source ${index + 1}` }), el("button", { type: "button", class: "button button-secondary", "data-remove-source": index, text: "Remove source", "aria-label": `Remove source ${index + 1}`, onClick: () => { const current = rememberEvidenceDraft(); if (!current || state.evidenceBusy) return; current.sources.splice(index, 1); renderEvidenceSources(current); } })]),
        control("Source URL", "source_url", "url"), control("Exact supporting quote", "supporting_quote", "textarea"),
        el("div", { class: "worker-grid" }, [
          el("label", {}, [el("span", { text: "Source relationship" }), evidenceSelect(relationshipLabels, source.relationship || "unknown", { "data-source-field": "relationship", "aria-label": `Source ${index + 1} relationship` })]),
          el("label", {}, [el("span", { text: "Support stance" }), evidenceSelect({ unknown: "Unknown", support: "Supports claim", contradict: "Contradicts claim" }, source.stance || "unknown", { "data-source-field": "stance", "aria-label": `Source ${index + 1} support stance` })]),
        ]),
        el("details", { class: "scan-details" }, [el("summary", { text: "Optional source disclosures" }), el("div", { class: "worker-stack" }, [control("Publisher group", "publisher_group"), control("Origin group", "origin_group"), control("Source date (ISO date or datetime)", "date")])]),
      ]);
    }));
    field("#evidence-add-source").disabled = draft.sources.length >= 10 || state.evidenceBusy;
  }

  function openEvidenceForm(gap = null) {
    const project = activeProject();
    if (!project || state.evidenceBusy) return;
    let draft = gap ? { ...gap, request_id: state.clientRequestId(), requestPayload: "", sources: (gap.sources || []).map(source => ({ ...source })) } : state.evidenceDrafts[project.id];
    if (!draft) {
      const brief = selectedWorkerBrief();
      const opportunity = state.selectedOpportunityId ? selectedOpportunity() : null;
      draft = { target_url: opportunity?.page_url || opportunity?.url || brief?.target_url || "", buyer_intent: opportunity?.buyer_intent || brief?.buyer_intent || "", criterion: "", claim: "", qualification: "", evidence_type: "case_study", sources: [], request_id: state.clientRequestId() };
    }
    state.evidenceDrafts[project.id] = draft;
    els.evidenceForm.dataset.projectId = project.id;
    els.evidenceForm.hidden = false;
    field("#evidence-form-title").textContent = draft.id ? `Edit buyer criterion · revision ${draft.version}` : "Add buyer criterion";
    for (const [key, id] of Object.entries(evidenceFields)) field(`#${id}`).value = text(draft[key]);
    renderEvidenceSources(draft);
    setEvidenceMessage();
    field("#evidence-criterion")?.focus({ preventScroll: true });
  }

  function renderEvidenceGaps() {
    if (!els.evidenceList) return;
    const project = activeProject();
    field("#evidence-add-criterion").disabled = !project || state.evidenceBusy;
    const gaps = evidenceGaps();
    if (!gaps.length) {
      els.evidenceList.className = "growth-list empty";
      els.evidenceList.textContent = !project ? "Choose a saved brand to record evidence gaps." : state.evidenceData?.error ? `Evidence gaps unavailable: ${state.evidenceData.error}` : "No buyer criteria recorded yet. Add a criterion to document its evidence gap.";
    } else {
      els.evidenceList.className = "evidence-table-wrap";
      const cell = (label, children) => el("td", { "data-label": label, role: "cell" }, children);
      const table = el("table", { class: "evidence-table", role: "table", "aria-label": "Declared evidence gaps" }, [
        el("thead", { role: "rowgroup" }, el("tr", { role: "row" }, ["Buyer criterion", "Brand claim", "Evidence", "Source relationship", "Next action"].map(label => el("th", { scope: "col", role: "columnheader", text: label })))),
        el("tbody", { role: "rowgroup" }, gaps.map(gap => el("tr", { "data-evidence-gap": gap.id, role: "row" }, [
          cell("Buyer criterion", [el("strong", { text: gap.criterion }), el("p", { text: gap.buyer_intent }), sourceLink(gap.target_url, "Target page")]),
          cell("Brand claim", [el("p", { text: gap.claim }), gap.qualification ? el("p", { class: "help-text", text: gap.qualification }) : null]),
          cell("Evidence", [el("p", { text: plainLabel(gap.evidence_type) }), el("p", { text: `${(gap.sources || []).length} declared sources · semantic adequacy unverified` }), el("p", { class: "help-text", text: `${gap.metrics?.distinct_declared_groups ?? "Unknown"} declared groups · ${gap.metrics?.independent_editorial_groups ?? "Unknown"} declared independent editorial groups` })]),
          cell("Source relationship", (gap.sources || []).length ? (gap.sources || []).map(source => el("p", {}, [sourceLink(source.source_url, relationshipLabels[source.relationship] || "Unknown"), ` · ${plainLabel(source.stance || "unknown")}`])) : el("p", { text: "No sources declared" })),
          cell("Next action", [el("p", { text: gap.recommendation?.why || "Document proof needed for this criterion." }), el("p", { class: "help-text", text: `${gap.recommendation?.publisher_type || "Publisher undecided"} · ${gap.recommendation?.format || "Format undecided"}` }), el("div", { class: "report-actions" }, [
            el("button", { type: "button", class: "button button-secondary", "data-edit-gap": gap.id, disabled: state.evidenceBusy, text: "Edit", onClick: () => openEvidenceForm(gap) }),
            el("button", { type: "button", class: "button button-secondary", "data-brief-gap": gap.id, disabled: state.evidenceBusy, text: "Create evidence brief", onClick: () => createEvidenceBrief(gap) }),
          ])]),
        ]))),
      ]);
      els.evidenceList.replaceChildren(table);
    }
    if (!project) { els.evidenceForm.hidden = true; return; }
    if (els.evidenceForm.dataset.projectId !== project.id) {
      els.evidenceForm.hidden = true;
      if (state.evidenceDrafts[project.id]) openEvidenceForm();
    }
    els.evidenceForm.querySelectorAll("input, textarea, select, button").forEach(input => { input.disabled = state.evidenceBusy || (input.id === "evidence-add-source" && (state.evidenceDrafts[project.id]?.sources.length || 0) >= 10); });
  }

  async function saveEvidenceGap(event) {
    event.preventDefault();
    const project = activeProject();
    const draft = rememberEvidenceDraft();
    if (!project || !draft || state.evidenceBusy) return;
    const epoch = state.evidenceEpoch;
    const body = Object.fromEntries(Object.keys(evidenceFields).map(key => [key, draft[key]]));
    body.sources = draft.sources.map(source => Object.fromEntries(Object.entries(source).filter(([, value]) => value !== "")));
    if (draft.id) { body.id = draft.id; body.expected_version = draft.version; }
    const fingerprint = JSON.stringify(body);
    if (!draft.request_id || (draft.requestPayload && draft.requestPayload !== fingerprint)) draft.request_id = state.clientRequestId();
    draft.requestPayload = fingerprint;
    body.request_id = draft.request_id;
    state.evidenceBusy = true;
    setEvidenceMessage();
    renderEvidenceGaps();
    try {
      const result = await api(workerEndpoint(project, "/evidence-gaps"), { method: "POST", body });
      if (!evidenceCurrent(project.id, epoch)) return;
      const gap = result.gap || result;
      if (gap.project_id !== project.id) throw new Error("The saved criterion did not match this brand.");
      state.evidenceData = { ...(state.evidenceData || {}), project_id: project.id, gaps: [gap, ...evidenceGaps().filter(item => item.id !== gap.id)] };
      delete state.evidenceDrafts[project.id];
      els.evidenceForm.hidden = true;
      setEvidenceMessage("Buyer criterion saved as operator-reported evidence. Semantic adequacy remains unverified.");
    } catch (error) {
      if (evidenceCurrent(project.id, epoch)) setEvidenceMessage(error.message, true);
    } finally {
      if (evidenceCurrent(project.id, epoch)) { state.evidenceBusy = false; renderEvidenceGaps(); }
    }
  }

  async function createEvidenceBrief(gap) {
    const project = activeProject();
    if (!project || gap.project_id !== project.id || state.evidenceBusy) return;
    const epoch = state.evidenceEpoch;
    state.evidenceBusy = true;
    setEvidenceMessage();
    renderEvidenceGaps();
    try {
      const result = await api(workerEndpoint(project, `/evidence-gaps/${encodeURIComponent(gap.id)}/brief`), { method: "POST", body: { expected_version: gap.version } });
      if (!evidenceCurrent(project.id, epoch)) return;
      const brief = result.brief || result;
      if (brief.project_id !== project.id) throw new Error("The evidence brief did not match this brand.");
      await loadGrowth({ force: true });
      if (!evidenceCurrent(project.id, epoch)) return;
      replaceWorkerBrief(brief);
      els.workerPanel?.scrollIntoView({ behavior: "smooth", block: "start" });
      els.workerBriefSelect?.focus({ preventScroll: true });
      setEvidenceMessage("Evidence request opened in Worker handoff. Review the frozen proof request and limitations before drafting.");
    } catch (error) {
      if (evidenceCurrent(project.id, epoch)) setEvidenceMessage(error.message, true);
    } finally {
      if (evidenceCurrent(project.id, epoch)) { state.evidenceBusy = false; renderEvidenceGaps(); }
    }
  }

  function renderEvidenceRequest(brief) {
    const request = brief.evidence_request;
    if (!request) return null;
    const recommendation = request.recommendation || request;
    const describe = value => Array.isArray(value) ? value.join(" · ") : typeof value === "object" && value ? JSON.stringify(value) : text(value);
    return el("section", { class: "worker-card", id: "worker-evidence-request", "aria-label": "Frozen evidence request" }, [
      el("h4", { text: "Frozen evidence request" }),
      el("p", { text: `Buyer criterion: ${text(request.criterion, "Review saved criterion")} · revision ${text(request.version, "unknown")}` }),
      el("p", { text: `Brand claim: ${text(request.claim, "No claim recorded")}` }),
      request.qualification ? el("p", { class: "help-text", text: request.qualification }) : null,
      el("p", { text: `Recommended publisher: ${describe(recommendation.publisher_type) || "Undecided"} · Format: ${describe(recommendation.format) || "Undecided"}` }),
      el("p", { text: `Proof needed: ${describe(recommendation.evidence_needed) || "Review the saved buyer criterion and declared sources."}` }),
      el("p", { text: `Acceptance criteria: ${describe(recommendation.acceptance_criteria) || "Human review required."}` }),
      describe(request.limitations) ? el("p", { class: "help-text", text: describe(request.limitations) }) : null,
      el("p", { class: "help-text", text: "Operator-reported sources and group counts. Semantic adequacy is unverified; this request does not establish a search-engine citation or a measured outcome." }),
      el("details", { class: "scan-details" }, [el("summary", { text: "Frozen declared sources" }),
        ...(request.sources || []).map(source => el("div", { class: "citation-row" }, [sourceLink(source.source_url), el("p", { text: `${relationshipLabels[source.relationship] || "Unknown"} · ${plainLabel(source.stance || "unknown")}` }), el("blockquote", { text: source.supporting_quote })])),
        !(request.sources || []).length ? el("p", { text: "No sources were declared for this revision." }) : null,
      ]),
    ]);
  }

  function workerBriefs() {
    return (state.workerData && state.workerData.briefs) || [];
  }

  function selectedWorkerBrief() {
    const briefs = workerBriefs();
    if (!state.selectedWorkerBriefId || !briefs.some((item) => item.id === state.selectedWorkerBriefId)) {
      state.selectedWorkerBriefId = briefs[0] && briefs[0].id || "";
    }
    return briefs.find((item) => item.id === state.selectedWorkerBriefId) || null;
  }

  function workerEndpoint(project, path = "") {
    return `/api/projects/${encodeURIComponent(project.id)}/workers${path}`;
  }

  function workerEditKey(projectId, briefId) {
    return `${projectId}:${briefId}`;
  }

  function workerFieldValue(brief, id, fallback = "") {
    const edits = state.workerEdits[workerEditKey(brief.project_id, brief.id)] || {};
    return Object.prototype.hasOwnProperty.call(edits, id) ? edits[id] : fallback;
  }

  function rememberWorkerEdit(event) {
    const panel = els.workerBriefPanel;
    if (!panel?.dataset.briefId || !panel.dataset.projectId) return;
    const id = event.target.id;
    if (!["worker-draft-text", "worker-render-json", "worker-live-render-json", "worker-publication-url", "worker-published-date"].includes(id)) return;
    const key = workerEditKey(panel.dataset.projectId, panel.dataset.briefId);
    state.workerEdits[key] = { ...(state.workerEdits[key] || {}), [id]: event.target.value };
    updateWorkerApproval();
  }

  function clearWorkerEdit(brief, id) {
    const edits = state.workerEdits[workerEditKey(brief.project_id, brief.id)];
    if (edits) delete edits[id];
  }

  function workerCliText(project, brief) {
    if (!project || !brief) return "";
    const projectArg = project.id;
    const hosted = state.getCapabilities?.()?.local_only === false;
    const baseUrl = hosted ? window.location.origin : "http://127.0.0.1:8787";
    const hostedFlag = hosted ? " --allow-hosted" : "";
    return [
      ...(hosted ? ["# Set scoped ORRERY_ACCESS_CLIENT_ID and ORRERY_ACCESS_CLIENT_SECRET through your secret manager."] : []),
      `python3 scripts/orrery_worker.py --base-url ${baseUrl}${hostedFlag} --project ${projectArg} show --brief ${brief.id} > brief.json`,
      `node scripts/capture_page.mjs --url ${brief.target_url} --brief-file brief.json --output capture.json`,
      `python3 scripts/orrery_worker.py --base-url ${baseUrl}${hostedFlag} --project ${projectArg} render --brief ${brief.id} --file capture.json`,
    ].join("\n");
  }

  const adequacyLabels = {
    buyer_task_satisfied: "The page answers the declared buyer task",
    evidence_matches_claims: "The cited evidence supports the claims",
    cta_matches_goal: "The call to action matches the buyer goal",
  };

  function currentWorkerBrief(brief) {
    return brief?.applicability?.status === "current";
  }

  function workerDeliveryReady(brief) {
    return currentWorkerBrief(brief) || Boolean(brief?.applicability?.delivery_check_available && field("#worker-deployment-review")?.checked);
  }

  function workerDeliveryReview(brief) {
    return brief?.applicability?.delivery_check_available && field("#worker-deployment-review")?.checked ? { accept_deployment_change: true, reviewer: "operator" } : {};
  }

  function updateWorkerDelivery() {
    const brief = selectedWorkerBrief();
    const ready = workerDeliveryReady(brief) && brief?.draft?.hash && brief?.approval;
    const live = field("#worker-import-live-proof");
    const verify = field("#worker-verify-publication");
    if (live) live.disabled = !ready;
    if (verify) verify.disabled = !ready;
  }

  function workerApprovalReady(brief) {
    const draft = brief?.draft || {};
    const render = (brief?.render_checks || []).slice(-1)[0];
    return Boolean(currentWorkerBrief(brief) && draft.hash && draft.version && render?.status === "pass" && draft.status !== "held" && !brief.approval && workerFieldValue(brief, "worker-draft-text", draft.text || "") === (draft.text || ""));
  }

  function updateWorkerApproval() {
    const button = field("#worker-approve");
    if (button) button.disabled = !workerApprovalReady(selectedWorkerBrief()) || !Object.keys(adequacyLabels).every(key => field(`#worker-adequacy-${key}`)?.checked);
  }

  function renderActiveImprovement() {
    const panel = field("#growth-active-improvement");
    if (!panel) return;
    const brief = selectedWorkerBrief();
    const opportunity = selectedOpportunity();
    const cycle = brief ? ((state.data?.cycles || []).find(item => item.id === brief.measurement?.cycle_id)) : selectedCycle();
    const target = brief?.target_url || cycle?.target_url || cycle?.page_url || opportunity?.page_url;
    const readiness = brief?.measurement?.readiness || cycle?.measurement_readiness || {};
    const context = (state.data?.opportunities || []).find(item => (item.page_url || item.url) === target)?.outcome_context || {};
    let action = "Choose a page and create a worker brief";
    let reason = "No active brief selected.";
    let owner = "Operator";
    let focus = "#worker-target-url";
    if (brief) {
      if (!currentWorkerBrief(brief) && brief.applicability?.delivery_check_available && !brief.applicability?.delivery_verified) { action = "Review the deployed change and verify delivery"; reason = "The captured target page changed after approval. Explicit operator review is required before checking this delivery; draft changes still need a new brief."; focus = "#worker-deployment-review"; }
      else if (!currentWorkerBrief(brief) && !brief.applicability?.delivery_verified) { action = "Recapture page evidence"; reason = (brief.applicability?.reasons || []).join("; ") || "Evidence must be recaptured before this brief can advance."; focus = "#worker-recapture"; }
      else if (!brief.draft) { action = "Review draft against sources"; reason = "A sourced worker draft is needed."; focus = "#worker-draft-text"; owner = "Site worker, then operator"; }
      else if (brief.measurement?.sync_status === "conflict") { action = "Create a new worker revision and request human review"; reason = brief.measurement.reason || "The linked measurement revision differs from this worker approval. Resolve the revision conflict before recording outcomes."; focus = "#worker-draft-text"; }
      else if (brief.measurement?.sync_status === "pending") { action = "Retry measurement sync"; reason = brief.measurement.reason || "The brief is saved; its measurement link needs to be reconciled."; focus = "#worker-reconcile"; }
      else if (brief.draft.status === "held") { action = "Fix unsupported draft claims"; reason = "The draft is held by source checks."; focus = "#worker-draft-text"; }
      else if ((brief.render_checks || []).slice(-1)[0]?.status !== "pass") { action = "Import preview render proof"; reason = "The current draft needs desktop and mobile render evidence."; focus = "#worker-render-json"; owner = "Site worker, then operator"; }
      else if (!brief.approval) { action = "Review buyer task, evidence and call to action"; reason = "Human adequacy attestation is required for approval."; focus = "#worker-adequacy-buyer_task_satisfied"; }
      else if (brief.publication?.status !== "verified") { action = brief.publication?.functionality_status === "unknown" ? "Import live functional proof, then verify publication" : "Verify public publication"; reason = "Preview proof does not establish live delivery. Public readback and any required live interactions must pass."; focus = brief.publication?.functionality_status === "unknown" ? "#worker-live-render-json" : "#worker-publication-url"; }
      else { action = readiness.next_action || context.next_action || "Review traffic and conversions"; reason = readiness.reason || context.reason || "Publication verified; comparable follow-up evidence is needed to assess outcomes."; focus = "#worker-open-measurement"; }
    } else if (cycle) { action = cycle.measurement_readiness?.next_action || context.next_action || "Review the pending improvement cycle"; reason = cycle.measurement_readiness?.reason || context.reason || statusLabel(cycle.status); focus = "#growth-cycles-title"; }
    const age = brief?.applicability?.evidence_age_seconds;
    const evidenceDate = brief?.created_at || cycle?.created_at;
    const recent = context.latest_evaluation;
    panel.replaceChildren(...[
      el("h2", { text: "Active improvement" }),
      el("p", { class: "item-meta", text: text(target, "No page selected") }),
      el("p", {}, [el("strong", { text: "Next action: " }), action]),
      el("p", { class: "help-text", text: `Why / blocker: ${reason}` }),
      el("p", { class: "help-text", text: `Owner: ${owner} · Evidence age: ${Number.isFinite(age) ? `${Math.floor(age / 3600)} hours` : evidenceDate ? `captured ${formatDate(evidenceDate)}` : "unknown"}` }),
      el("p", { class: "help-text", text: `Linked measurement: ${text(brief?.measurement?.cycle_id || cycle?.id, "none yet")} · Recent outcome: ${recent ? text(recent.recommendation || recent.status || recent.summary, "Recorded evaluation") : "No observed outcome recorded"}` }),
      context.needs_attention && context.reason !== reason ? el("p", { class: "inline-alert", text: context.reason }) : null,
      el("button", { class: "button button-secondary", type: "button", text: "Go to next action", onClick: () => { const next = field(focus); next?.scrollIntoView({ behavior: "smooth", block: "center" }); next?.focus({ preventScroll: true }); } }),
    ].filter(Boolean));
  }

  function renderWorkerHandoff() {
    if (!els.workerPanel) return;
    const project = activeProject();
    const workerData = state.workerData || {};
    const topics = workerData.topic_decisions || [];
    const facts = workerData.facts || [];
    const briefs = workerBriefs();
    const brief = selectedWorkerBrief();

    if (els.workerTopicList) {
      if (!topics.length) {
        els.workerTopicList.className = "growth-list empty";
        els.workerTopicList.textContent = "Create a brief or run a scan to see worker topic decisions.";
      } else {
        els.workerTopicList.className = "growth-list";
        els.workerTopicList.replaceChildren(...topics.slice(0, 6).map((item) => el("article", { class: "growth-row" }, [
          el("strong", { text: `${plainLabel(item.decision)} · ${text(item.target_url, "target unknown")}` }),
          el("p", { class: "help-text", text: text(item.reason, "Reason unknown.") }),
          item.evidence_status ? el("small", { text: `Evidence: ${plainLabel(item.evidence_status)}` }) : null,
        ])));
      }
    }

    if (els.workerBriefSelect) {
      els.workerBriefSelect.replaceChildren();
      if (!briefs.length) {
        els.workerBriefSelect.append(el("option", { value: "", text: "No worker briefs yet" }));
        els.workerBriefSelect.disabled = true;
      } else {
        els.workerBriefSelect.disabled = false;
        for (const item of briefs) {
          els.workerBriefSelect.append(el("option", { value: item.id, text: `${statusLabel(item.status)} · ${text(item.target_url, "target")}` }));
        }
        els.workerBriefSelect.value = state.selectedWorkerBriefId;
      }
    }

    if (!els.workerBriefPanel) return;
    if (!project) {
      els.workerBriefPanel.className = "growth-cycle-panel empty";
      els.workerBriefPanel.textContent = "Choose a brand before creating a worker brief.";
      return;
    }
    if (!brief) {
      els.workerBriefPanel.className = "growth-cycle-panel empty";
      els.workerBriefPanel.textContent = facts.length ? "Create a worker brief for the page you want Grok or site workers to improve." : "Save approved brand facts first if the worker needs claims beyond captured page evidence.";
      return;
    }

    const draft = brief.draft || {};
    const measurement = brief.measurement || {};
    const latestRender = (brief.render_checks || []).slice(-1)[0] || null;
    const isCurrent = currentWorkerBrief(brief);
    const canReview = Boolean(brief.source_hash) && isCurrent;
    const canApprove = workerApprovalReady(brief);
    const measurementNeedsDate = measurement.cycle_id && measurement.status === "approved" && !String(measurement.publication_date_basis || "").includes("operator-reported");
    const canVerify = isCurrent && draft.hash && draft.version && brief.approval && (brief.status !== "publication_verified" || measurementNeedsDate);
    els.workerBriefPanel.className = "growth-cycle-panel";
    els.workerBriefPanel.dataset.projectId = brief.project_id;
    els.workerBriefPanel.dataset.briefId = brief.id;
    els.workerBriefPanel.replaceChildren(...[
      el("div", { class: "report-heading" }, [
        el("div", {}, [
          el("h3", { text: text(brief.target_url, "Worker brief") }),
          el("p", { class: "help-text", text: `${statusLabel(brief.status)} · source hash ${text(brief.source_hash, "unknown")}` }),
        ]),
        el("a", { class: "button button-secondary", href: workerEndpoint(project, `/briefs/${encodeURIComponent(brief.id)}`), text: "Brief JSON" }),
      ]),
      renderEvidenceRequest(brief),
      !isCurrent ? el("div", { class: "inline-alert" }, [
        el("p", { text: `Evidence ${text(brief.applicability?.status, "legacy")}: ${(brief.applicability?.reasons || ["Recapture source evidence before advancing this brief."]).join("; ")}` }),
        el("button", { id: "worker-recapture", class: "button button-secondary", type: "button", text: "Recapture page evidence", onClick: recaptureWorkerBrief }),
        el("p", { class: "help-text", text: "Creates a new brief with the same page and buyer intent. This brief and its history remain available." }),
      ]) : null,
      brief.applicability?.delivery_check_available ? el("fieldset", { class: "worker-card", onChange: updateWorkerDelivery }, [
        el("legend", { text: "Review deployed target change" }),
        el("p", { class: "help-text", text: "Only the target page capture changed. The approved source and draft stay frozen. Check after reviewing the deployed change, then import live proof or verify publication. A new check is required for each delivery request." }),
        el("label", { class: "adequacy-option" }, [el("input", { id: "worker-deployment-review", type: "checkbox" }), el("span", { text: "I reviewed the deployed target change and attest that this delivery should be checked against the frozen approved draft" })]),
        brief.publication?.deployment_change_review ? el("p", { class: "help-text", text: `Previous delivery review: ${text(brief.publication.deployment_change_review.reviewer, "operator")} attestation. Draft approval remains bound to its original source.` }) : null,
      ]) : null,
      el("details", { class: "scan-details" }, [
        el("summary", { text: "Component plan, evidence, and CLI" }),
        el("div", { class: "citation-list" }, [
          ...((brief.component_plan || []).map((item) => el("div", { class: "citation-row" }, [
            el("strong", { text: `${plainLabel(item.type)} · ${text(item.title, "component")}` }),
            el("p", { text: text(item.purpose, "Purpose unknown.") }),
          ]))),
          ...((brief.evidence || []).slice(0, 5).map((item) => el("div", { class: "citation-row" }, [
            el("strong", { text: `${text(item.id, "evidence")} · ${text(item.field, "source")}` }),
            el("p", { text: text(item.quote, "No quote recorded.") }),
          ]))),
        ]),
        el("pre", { class: "worker-cli", text: workerCliText(project, brief) }),
      ]),
      el("form", { id: "worker-draft-form", class: "worker-card", onSubmit: reviewWorkerDraft }, [
        el("h4", { id: "worker-draft-label", text: "Worker draft" }),
        el("p", { class: "help-text", text: "Paste plain draft text, or JSON with text and evidence_refs from the worker. Orrery does not auto-attach citations." }),
        el("textarea", { id: "worker-draft-text", rows: "7", "aria-labelledby": "worker-draft-label", placeholder: "{\"text\":\"Draft copy\",\"evidence_refs\":[{\"id\":\"e1\",\"supporting_quote\":\"Exact quote\"}]}" }, workerFieldValue(brief, "worker-draft-text", text(draft.text, ""))),
        draft.status ? el("p", { class: draft.status === "held" ? "inline-alert" : "help-text", text: `Draft status: ${statusLabel(draft.status)}` }) : null,
        draft.checks && draft.checks.length ? el("ul", { class: "worker-checks" }, draft.checks.map((check) => el("li", { class: check.status === "fail" ? "bad" : check.status === "warn" ? "warn" : "good", text: `${plainLabel(check.id)}: ${text(check.message || check.summary, check.status)}` }))) : null,
        el("button", { class: "button button-secondary", type: "submit", disabled: !canReview, text: "Review draft against sources" }),
      ]),
      el("form", { id: "worker-render-form", class: "worker-card", onSubmit: recordWorkerRender }, [
        el("h4", { id: "worker-render-label", text: "Rendered proof packet" }),
        el("textarea", { id: "worker-render-json", rows: "6", "aria-labelledby": "worker-render-label", spellcheck: "false", placeholder: "Paste capture.json from scripts/capture_page.mjs" }, workerFieldValue(brief, "worker-render-json")),
        latestRender ? el("p", { class: latestRender.status === "pass" ? "help-text" : "inline-alert", text: `Render status: ${latestRender.status}. Interaction checks are unknown unless the capture packet supplies them.` }) : null,
        el("button", { class: "button button-secondary", type: "submit", disabled: !isCurrent || !draft.hash, text: "Import render proof" }),
      ]),
      el("fieldset", { class: "worker-card", onChange: updateWorkerApproval }, [
        el("legend", { text: "Operator adequacy review" }),
        el("p", { class: "help-text", text: "Check each statement after your review. This records a human attestation; source and render checks do not establish it automatically." }),
        ...Object.entries(adequacyLabels).map(([key, label]) => el("label", { class: "adequacy-option" }, [el("input", { id: `worker-adequacy-${key}`, type: "checkbox", disabled: !canApprove }), el("span", { text: label })])),
        brief.approval ? el("p", { class: "help-text", text: `Attested by ${text(brief.approval.reviewer, "reviewer")} for the approved draft.` }) : null,
      ]),
      el("div", { class: "form-actions" }, [
        el("button", { id: "worker-approve", class: "button button-primary", type: "button", disabled: true, text: "Approve for site worker", onClick: approveWorkerBrief }),
        measurement.sync_status === "pending" && draft.hash ? el("button", { id: "worker-reconcile", class: "button button-secondary", type: "button", text: "Retry measurement sync", disabled: (!isCurrent && !brief.applicability?.delivery_verified) || !draft.hash, onClick: reconcileWorkerMeasurement }) : null,
        measurement.cycle_id ? el("button", { id: "worker-open-measurement", class: "button button-secondary", type: "button", text: "Review traffic and conversions", onClick: openWorkerMeasurement }) : null,
      ]),
      el("form", { id: "worker-live-render-form", class: "worker-card", onSubmit: recordWorkerLiveRender }, [
        el("h4", { id: "worker-live-render-label", text: "Live functional proof" }),
        el("p", { class: "help-text", text: "Import a separate capture of the public target URL for this exact draft: desktop and mobile plus passed interactions. Preview proof cannot establish live functionality. Independent public readback is still required." }),
        el("textarea", { id: "worker-live-render-json", rows: "6", "aria-labelledby": "worker-live-render-label", spellcheck: "false", placeholder: "Paste the public target capture packet" }, workerFieldValue(brief, "worker-live-render-json")),
        (brief.live_render_checks || []).length ? el("p", { class: "help-text", text: `Live render: ${text(brief.live_render_checks.slice(-1)[0].status)}. Worker-reported capture, separate from public readback.` }) : null,
        el("button", { id: "worker-import-live-proof", class: "button button-secondary", type: "submit", disabled: !isCurrent || !draft.hash || !brief.approval, text: "Import live functional proof" }),
      ]),
      el("form", { id: "worker-publication-form", class: "growth-inline-form", onSubmit: verifyWorkerPublication }, [
        el("label", {}, [el("span", { text: "Published URL" }), el("input", { id: "worker-publication-url", name: "url", type: "url", value: workerFieldValue(brief, "worker-publication-url", text(brief.target_url, "")) })]),
        el("label", {}, [el("span", { text: "Published date" }), el("input", { id: "worker-published-date", name: "published_date", type: "date", value: workerFieldValue(brief, "worker-published-date") })]),
        brief.publication ? el("p", { class: brief.publication.status === "verified" ? "help-text" : "inline-alert", text: `Publication: ${text(brief.publication.status)}. ${text(brief.publication.basis)}` }) : el("p", { class: "help-text", text: "This fetches the public page and checks the approved draft and expected components. It does not publish anything." }),
        brief.publication ? el("p", { class: "help-text", text: `Live content: ${text(brief.publication.content_status, "unknown")} · Structure: ${text(brief.publication.structure_status, "unknown")} · Functionality: ${text(brief.publication.functionality_status, "unknown")} · Adequacy: ${text(brief.publication.adequacy_status, "unreviewed")}` }) : null,
        measurement.sync_status === "conflict" ? el("p", { class: "inline-alert", text: `Measurement conflict: ${text(measurement.reason, "The linked revision differs from this worker approval.")} Create a new worker revision and request human review before measuring outcomes.` }) : null,
        measurement.sync_status === "pending" ? el("p", { class: "inline-alert", text: `Measurement sync pending: ${text(measurement.reason, "The saved brief needs its measurement link reconciled.")}` }) : null,
        measurement.cycle_id ? el("p", { class: measurementNeedsDate ? "inline-alert" : "help-text", text: `Measurement: ${statusLabel(measurement.status)}. ${text(measurement.publication_date_basis, "Publication date not recorded.")}` }) : null,
        el("button", { id: "worker-verify-publication", class: "button button-secondary", type: "submit", disabled: !canVerify, text: "Verify publication" }),
      ]),
    ].filter(Boolean));
    renderActiveImprovement();
  }

  function restoreCycleDraft(cycleId) {
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem("orrery.growthDraft") || "null"); } catch { return; }
    if (!saved || saved.cycleId !== cycleId || typeof saved.revisedText !== "string") return;
    const textarea = field("#growth-revised-text");
    if (textarea?.readOnly) return;
    if (textarea && !textarea.dataset.restored) {
      textarea.value = saved.revisedText;
      textarea.dataset.restored = "true";
    }
  }

  function saveCycleDraft() {
    const cycle = selectedCycle();
    const textarea = field("#growth-revised-text");
    if (!cycle || !textarea) return;
    try { sessionStorage.setItem("orrery.growthDraft", JSON.stringify({ cycleId: cycle.id, revisedText: textarea.value })); } catch { /* storage optional */ }
  }

  const DISCOVERY_GATES = {
    relevance: "Audience relevance",
    discovery: "Real discovery value",
    governance: "Editorial governance",
    paid: "No paid ranking-link requirement",
    network: "Network quality",
    automation: "Automation allowed",
    reciprocal: "No required reciprocal link",
  };

  function discoveryEndpoint(project, path = "") {
    return `/api/projects/${encodeURIComponent(project.id)}/discovery${path}`;
  }

  function discoveryMessage(message = "", bad = false) {
    const error = field("#discovery-error");
    const status = field("#discovery-status");
    if (error) { error.textContent = bad ? message : ""; error.hidden = !bad; }
    if (status) status.textContent = bad ? "" : message;
  }

  function resetDiscovery() {
    state.discoveryEpoch += 1;
    state.discoveryData = null;
    state.discoveryBusy = false;
    state.discoveryLoading = false;
    state.discoverySelection.clear();
    state.discoveryQueries = [];
    state.discoveryCatalog = null;
    field("#discovery-catalog-form")?.reset();
    field("#discovery-catalog")?.replaceChildren();
    ["#discovery-query-form", "#discovery-prospect-form", "#discovery-snapshot-form"].forEach(selector => field(selector)?.reset());
    const acknowledgement = field("#discovery-acknowledge");
    if (acknowledgement) acknowledgement.checked = false;
    discoveryMessage();
    renderDiscovery();
  }

  function discoveryCurrent(project, epoch) {
    return activeProject()?.id === project.id && state.discoveryEpoch === epoch;
  }

  function discoveryBusy(busy) {
    state.discoveryBusy = busy;
    field("#discovery-details")?.querySelectorAll("button, input, select, textarea").forEach(node => { node.disabled = busy || !activeProject(); });
    updateDiscoverySelection();
  }

  async function loadDiscovery({ force = false } = {}) {
    const project = activeProject();
    if (!project) { renderDiscovery(); return; }
    if (!field("#discovery-details")?.open) return;
    if (state.discoveryLoading || (!force && state.discoveryData?.project_id === project.id)) return;
    const epoch = state.discoveryEpoch;
    state.discoveryLoading = true;
    discoveryMessage("Loading saved growth opportunities…");
    try {
      const data = await api(discoveryEndpoint(project));
      if (!discoveryCurrent(project, epoch)) return;
      if (data.project_id && data.project_id !== project.id) throw new Error("Opportunity data belongs to another brand. Refresh this panel.");
      state.discoveryData = { ...data, project_id: project.id };
      discoveryMessage();
      renderDiscovery();
      return true;
    } catch (error) {
      if (discoveryCurrent(project, epoch)) discoveryMessage(error.message, true);
      return false;
    } finally {
      if (discoveryCurrent(project, epoch)) state.discoveryLoading = false;
    }
  }

  async function discoveryMutate(path, body, message, onSuccess) {
    const project = activeProject();
    if (!project) { discoveryMessage("Choose a saved brand first.", true); return; }
    if (state.discoveryBusy) return;
    const epoch = state.discoveryEpoch;
    discoveryBusy(true);
    discoveryMessage("Saving…");
    try {
      const result = await api(discoveryEndpoint(project, path), { method: "POST", body });
      if (!discoveryCurrent(project, epoch)) return;
      if (onSuccess) onSuccess(result);
      const refreshed = path === "/queries" || await loadDiscovery({ force: true });
      if (refreshed !== false && discoveryCurrent(project, epoch)) discoveryMessage(message);
    } catch (error) {
      if (discoveryCurrent(project, epoch)) discoveryMessage(error.message, true);
    } finally {
      if (discoveryCurrent(project, epoch)) discoveryBusy(false);
    }
  }

  function discoveryValue(form, name) {
    return text(new FormData(form).get(name)).trim();
  }

  function discoveryField(label, name, value = "", type = "text") {
    return el("label", {}, [el("span", { text: label }), el("input", { name, type, value: text(value), maxlength: type === "url" ? 2048 : 2000 })]);
  }

  function discoverySelect(label, name, value, options) {
    return el("label", {}, [el("span", { text: label }), el("select", { name }, options.map(([key, title]) => el("option", { value: key, selected: key === value, text: title })))]);
  }

  function discoveryReviewer() {
    return text(field("#discovery-reviewer")?.value).trim();
  }

  function updateDiscoverySelection() {
    const count = state.discoverySelection.size;
    const selection = field("#discovery-selection");
    if (selection) selection.textContent = `${count} selected of 10 maximum.`;
    const inspect = field("#discovery-inspect");
    const approve = field("#discovery-approve");
    const disabled = state.discoveryBusy || !activeProject() || count === 0 || count > 10;
    if (inspect) inspect.disabled = disabled;
    if (approve) approve.disabled = disabled || !field("#discovery-acknowledge")?.checked || !discoveryReviewer();
  }

  function selectedDiscoveryItems() {
    return (state.discoveryData?.prospects || []).filter(p => state.discoverySelection.has(p.id)).map(p => ({ id: p.id, expected_version: p.version }));
  }

  function renderDiscoveryQueries() {
    const container = field("#discovery-queries");
    if (!container) return;
    container.replaceChildren(...state.discoveryQueries.map(query => el("div", { class: "discovery-query" }, [
      el("strong", { text: text(query.label || query.kind, "Search query") }),
      sourceLink(query.url, text(query.query, "Open search")),
      query.manual_only ? el("small", { text: "Manual research only. A comment box is not permission to promote your product." }) : null,
    ])));
  }

  function renderDiscoveryReview(prospect) {
    const form = el("form", { "data-discovery-review": prospect.id, class: "discovery-form" });
    form.append(el("p", { class: "help-text", text: "Each pass or fail needs an evidence URL and a reason. These are your recorded reviews, not independent verification." }));
    Object.entries(DISCOVERY_GATES).forEach(([key, label]) => {
      const gate = prospect.gates?.[key] || {};
      const options = [["unknown", "Unknown - review required"], ["pass", "Pass"], ["fail", "Fail"]];
      if (key === "automation") options.push(["manual_only", "Manual only"]);
      form.append(el("fieldset", { class: "discovery-gate", "data-gate": key }, [
        el("legend", { text: label }),
        discoverySelect("Review result", `${key}.status`, gate.status || "unknown", options),
        discoveryField("Evidence URL", `${key}.evidence_url`, gate.evidence_url, "url"),
        discoveryField("Reason / supporting evidence", `${key}.note`, gate.note),
      ]));
    });
    form.append(el("button", { class: "button button-secondary", type: "submit", text: "Save quality review" }));
    form.addEventListener("submit", event => {
      event.preventDefault();
      const gates = {};
      for (const key of Object.keys(DISCOVERY_GATES)) gates[key] = { status: discoveryValue(form, `${key}.status`), evidence_url: discoveryValue(form, `${key}.evidence_url`), note: discoveryValue(form, `${key}.note`) };
      if (!discoveryReviewer()) { discoveryMessage("Enter the reviewer name above the prospect list.", true); field("#discovery-reviewer")?.focus(); return; }
      discoveryMutate(`/prospects/${encodeURIComponent(prospect.id)}/review`, { expected_version: prospect.version, reviewer: discoveryReviewer(), gates }, "Quality review saved. Approval must match this revision.");
    });
    return form;
  }

  function renderDiscoveryOutcome(prospect) {
    const form = el("form", { "data-discovery-outcome": prospect.id, class: "discovery-form" });
    const outcome = prospect.outcome || {};
    const outcomes = [["submitted", "Submitted"], ["awaiting_approval", "Awaiting editorial approval"], ["awaiting_email_verification", "Awaiting email verification"], ["published", "Published listing"], ["outcome_unknown", "Outcome unknown - do not resubmit"], ["failed", "Failed"], ["removed", "Removed"]];
    form.append(el("p", { class: "help-text", text: "Journal an action performed elsewhere. A saved outcome is user-reported; Orrery does not submit forms or verify that a listing is live." }),
      discoverySelect("Outcome", "status", outcomes.some(([key]) => key === prospect.status) ? prospect.status : "submitted", outcomes),
      discoveryField("Receipt or evidence URL", "evidence_url", "", "url"),
      discoveryField("Evidence note", "note"),
      discoveryField("Public listing URL (required when published)", "public_url", outcome.public_url || "", "url"),
      el("div", { class: "discovery-grid" }, [discoveryField("Observed link anchor", "anchor", outcome.anchor), discoveryField("Observed rel attributes (use none for no rel)", "rel", outcome.rel)]),
      discoveryField("Next check date (optional)", "next_check", "", "date"),
      el("button", { class: "button button-secondary", type: "submit", text: "Record outcome" }));
    form.addEventListener("submit", event => {
      event.preventDefault();
      const body = { expected_version: prospect.version };
      for (const key of ["status", "evidence_url", "note", "public_url", "anchor", "rel", "next_check"]) body[key] = discoveryValue(form, key);
      discoveryMutate(`/prospects/${encodeURIComponent(prospect.id)}/outcome`, body, "Outcome saved as a user report. No submission was sent.");
    });
    return form;
  }

  function renderDiscoveryProspect(prospect) {
    const eligibility = typeof prospect.eligibility === "object" ? prospect.eligibility : { status: prospect.eligible ? "eligible" : "requires_review" };
    const checkbox = el("input", { type: "checkbox", class: "discovery-select", "aria-label": `Select ${text(prospect.url)}`, checked: state.discoverySelection.has(prospect.id) });
    checkbox.addEventListener("change", () => {
      if (checkbox.checked && state.discoverySelection.size >= 10) { checkbox.checked = false; discoveryMessage("Select at most ten prospects per batch.", true); return; }
      if (checkbox.checked) state.discoverySelection.add(prospect.id); else state.discoverySelection.delete(prospect.id);
      updateDiscoverySelection();
    });
    const inspection = prospect.inspection || {};
    const events = prospect.events || prospect.history || [];
    const outcome = prospect.outcome || {};
    return el("article", { class: "discovery-prospect", "data-discovery-prospect": prospect.id }, [
      el("div", { class: "discovery-prospect-head" }, [checkbox, el("div", {}, [
        sourceLink(prospect.url), el("p", { class: "item-meta", text: `${text(prospect.kind, "Prospect").replace(/_/g, " ")} · ${text(prospect.status, "not attempted").replace(/_/g, " ")} · revision ${text(prospect.version, "unknown")}` }),
      ])]),
      el("p", { class: "help-text", text: `Quality: ${text(eligibility.status, "requires review").replace(/_/g, " ")}${eligibility.reason ? ` · ${eligibility.reason}` : ""}` }),
      prospect.notes ? el("p", { text: prospect.notes }) : null,
      outcome.public_url ? sourceLink(outcome.public_url, "Reported public listing") : null,
      outcome.note ? el("p", { class: "help-text", text: `Latest user-reported outcome: ${outcome.note}${outcome.next_check ? ` · Next manual check: ${outcome.next_check}` : ""}` }) : null,
      inspection.status || inspection.status_code ? el("p", { class: "help-text", text: `Last page check: ${text(inspection.status || inspection.classification, "observed")} ${text(inspection.status_code)}${inspection.final_url ? ` · ${inspection.final_url}` : ""}` }) : null,
      el("details", { class: "scan-details" }, [el("summary", { text: "Review seven quality checks" }), renderDiscoveryReview(prospect)]),
      el("details", { class: "scan-details" }, [el("summary", { text: "Record a manual submission outcome" }), renderDiscoveryOutcome(prospect)]),
      events.length ? el("details", { class: "scan-details" }, [el("summary", { text: `Saved activity (${events.length})` }), ...events.map(event => el("p", { class: "help-text", text: `${text(event.recorded_at || event.at || event.created_at)} · ${text(event.type || event.action || event.status, "event")} ${text(event.note || event.message || (typeof event.detail === "string" ? event.detail : event.detail?.note))}` }))]) : null,
    ]);
  }

  function renderDiscoverySnapshots() {
    const target = field("#discovery-snapshots");
    if (!target) return;
    const snapshots = state.discoveryData?.snapshots || [];
    target.classList.toggle("empty", !snapshots.length);
    if (!snapshots.length) { target.textContent = "No imported market signals."; return; }
    target.replaceChildren(...snapshots.map(snapshot => {
      const rows = snapshot.rows || [];
      const comparison = snapshot.comparison || {};
      return el("details", { class: "scan-details discovery-snapshot" }, [
        el("summary", { text: `${text(snapshot.metric_kind, "Market estimate").replace(/_/g, " ")} · ${text(snapshot.observed_at, "date unknown")} · ${rows.length} rows` }),
        sourceLink(snapshot.source_url, "Imported source"),
        el("p", { class: "help-text", text: "User-imported estimate. Traffic and payment-intent signals do not establish revenue or causal growth." }),
        ...rows.map(row => el("p", { text: `${text(row.domain)}${row.keyword ? ` · ${row.keyword}` : ""}: ${text(row.value, "unknown")}` })),
        comparison.baseline_id ? el("p", { class: "help-text", text: `Compared with compatible snapshot ${comparison.baseline_id}` }) : el("p", { class: "help-text", text: "No compatible earlier snapshot; change is unknown." }),
        ...(comparison.items || []).map(row => el("p", { class: "help-text", text: `${text(row.domain)}${row.keyword ? ` · ${row.keyword}` : ""}: ${text(row.before, "unknown")} → ${text(row.after, "unknown")} · change ${text(row.delta, "unknown")} · ${row.percent_change === null || row.percent_change === undefined ? "percentage change unknown" : `${Number(row.percent_change).toFixed(1)}%`}` })),
      ]);
    }));
  }

  function renderDiscovery() {
    const project = activeProject();
    const target = field("#discovery-list");
    if (!target) return;
    const prospects = project && state.discoveryData?.project_id === project.id ? state.discoveryData.prospects || [] : [];
    const known = new Set(prospects.map(p => p.id));
    state.discoverySelection = new Set([...state.discoverySelection].filter(id => known.has(id)));
    target.classList.toggle("empty", !prospects.length);
    if (!prospects.length) target.textContent = project ? "No saved prospects yet. Build a search query, review a result and save its URL." : "Choose a saved brand to discover relevant growth opportunities.";
    else target.replaceChildren(...prospects.map(renderDiscoveryProspect));
    const exports = field("#discovery-exports");
    if (exports) exports.replaceChildren(...(project ? ["json", "markdown"].map(format => el("a", { class: "button button-secondary", href: discoveryEndpoint(project, `/export?format=${format}`), text: format === "json" ? "Export JSON" : "Export ledger" })) : []));
    renderDiscoveryQueries();
    renderDiscoverySnapshots();
    discoveryBusy(state.discoveryBusy);
  }

  async function loadDiscoveryCatalog(event) {
    event?.preventDefault();
    const project = activeProject();
    if (!project || state.discoveryBusy) return;
    const epoch = state.discoveryEpoch;
    const query = text(field("#discovery-catalog-query")?.value).trim();
    discoveryBusy(true);
    discoveryMessage("Loading historical candidates…");
    try {
      const result = await api(discoveryEndpoint(project, `/catalog?q=${encodeURIComponent(query)}`));
      if (!discoveryCurrent(project, epoch)) return;
      state.discoveryCatalog = result;
      const target = field("#discovery-catalog");
      target.replaceChildren(
        el("p", { class: "help-text", text: `${text(result.total, "Unknown")} matching candidates · showing up to ${text(result.limit, "10")} · historical and unverified` }),
        sourceLink(result.source_url, "Source directory list"),
        el("p", { class: "help-text", text: `Pinned source revision: ${text(result.source_commit, "unknown")}` }),
        ...(result.candidates || []).map(candidate => el("div", { class: "discovery-query" }, [
          sourceLink(candidate.url, candidate.domain || candidate.url),
          el("button", { type: "button", class: "button button-secondary", text: "Use this candidate", onClick: () => {
            field("#discovery-url").value = text(candidate.url);
            field("#discovery-kind").value = "directory";
            field("#discovery-url").focus();
            discoveryMessage("Candidate selected for review. Save it to start its evidence ledger.");
          } }),
        ])),
      );
      discoveryMessage("Historical candidates loaded. No directory pages were fetched.");
    } catch (error) {
      if (discoveryCurrent(project, epoch)) discoveryMessage(error.message, true);
    } finally {
      if (discoveryCurrent(project, epoch)) discoveryBusy(false);
    }
  }

  function bindDiscovery() {
    field("#discovery-catalog-form")?.addEventListener("submit", loadDiscoveryCatalog);
    field("#discovery-details")?.addEventListener("toggle", () => loadDiscovery());
    field("#discovery-query-form")?.addEventListener("submit", event => {
      event.preventDefault();
      discoveryMutate("/queries", { topic: field("#discovery-topic").value.trim(), market: field("#discovery-market").value.trim() }, "Search links prepared. Open and review the results yourself.", result => { state.discoveryQueries = result.queries || []; renderDiscoveryQueries(); });
    });
    field("#discovery-prospect-form")?.addEventListener("submit", event => {
      event.preventDefault();
      discoveryMutate("/prospects", { url: field("#discovery-url").value.trim(), kind: field("#discovery-kind").value, account_alias: field("#discovery-account").value.trim(), notes: field("#discovery-notes").value.trim(), client_request_id: state.clientRequestId() }, "Prospect saved. Review the seven quality checks before approval.", () => field("#discovery-prospect-form")?.reset());
    });
    field("#discovery-reviewer")?.addEventListener("input", updateDiscoverySelection);
    field("#discovery-acknowledge")?.addEventListener("change", updateDiscoverySelection);
    field("#discovery-inspect")?.addEventListener("click", () => discoveryMutate("/inspect", { items: selectedDiscoveryItems() }, "Read-only page checks saved. Re-review any changed evidence before approval."));
    field("#discovery-approve")?.addEventListener("click", () => discoveryMutate("/approve", { items: selectedDiscoveryItems(), reviewer: discoveryReviewer(), acknowledge: Boolean(field("#discovery-acknowledge")?.checked) }, "Manual handoff approval saved. No forms were submitted.", () => { state.discoverySelection.clear(); field("#discovery-acknowledge").checked = false; }));
    field("#discovery-snapshot-form")?.addEventListener("submit", event => {
      event.preventDefault();
      const csv = field("#discovery-csv").value;
      if (new TextEncoder().encode(csv).length > MAX_CSV_BYTES) { discoveryMessage("Signal CSV exceeds 50KB. Import a smaller export.", true); return; }
      discoveryMutate("/snapshots", { csv_text: csv, source_url: field("#discovery-source").value.trim(), observed_at: field("#discovery-date").value, metric_kind: field("#discovery-metric").value, client_request_id: state.clientRequestId() }, "Market signals imported as estimates. No provider was connected.", () => { field("#discovery-csv").value = ""; });
    });
  }

  async function loadGrowth(options = {}) {
    const project = activeProject();
    state.projectId = project && project.id;
    renderProjectSelect();
    if (!project) {
      state.data = null;
      renderAll();
      return null;
    }
    if (state.loading && !options.force) return state.data;
    state.loading = true;
    const requestId = ++state.requestId;
    setStatus("Loading Improve pages data…");
    try {
      const [data, workerData, evidenceData] = await Promise.all([
        api(`/api/projects/${encodeURIComponent(project.id)}/growth`),
        api(`/api/projects/${encodeURIComponent(project.id)}/workers`),
        api(workerEndpoint(project, "/evidence-gaps")),
      ]);
      if (requestId !== state.requestId || state.projectId !== project.id) return null;
      state.data = data || { imports: [], opportunities: [], cycles: [], limits: {} };
      state.workerData = workerData || { facts: [], briefs: [], topic_decisions: [], limits: {} };
      state.evidenceData = evidenceData?.project_id === project.id ? evidenceData : { project_id: project.id, gaps: [], limits: {}, error: "Evidence gaps response did not match this brand." };
      setStatus("", "neutral");
      renderAll();
      return state.data;
    } catch (error) {
      if (requestId === state.requestId && state.projectId === project.id) {
        state.data = { imports: [], opportunities: [], cycles: [], limits: {}, error: error.message };
        state.workerData = { facts: [], briefs: [], topic_decisions: [], limits: {}, error: error.message };
        state.evidenceData = { project_id: project.id, gaps: [], limits: {}, error: error.message };
        setStatus("Improve pages data unavailable: " + error.message, "bad");
        renderAll();
      }
      return null;
    } finally {
      if (requestId === state.requestId && state.projectId === project.id) state.loading = false;
    }
  }

  function renderAll() {
    renderProjectSelect();
    renderLimits();
    renderImports();
    renderOpportunities();
    renderEvidenceGaps();
    renderWorkerHandoff();
    renderCycles();
    renderActiveImprovement();
  }

  function selectOpportunity(id) {
    state.selectedOpportunityId = id;
    const opportunity = selectedOpportunity();
    const target = els.workerTargetUrl;
    if (target && opportunity && (!target.value.trim() || target.value === target.dataset.fromOpportunity)) {
      target.value = text(opportunity.page_url || opportunity.url);
      target.dataset.fromOpportunity = target.value;
    }
    renderOpportunities();
  }

  async function pollCycleOnce(projectId, cycleId) {
    let current = await api(`/api/projects/${encodeURIComponent(projectId)}/growth/cycles/${encodeURIComponent(cycleId)}`);
    if (current && current.status === "drafting") {
      await new Promise((resolve) => setTimeout(resolve, 900));
      current = await api(`/api/projects/${encodeURIComponent(projectId)}/growth/cycles/${encodeURIComponent(cycleId)}`);
    }
    return current;
  }

  async function selectCycle(id) {
    state.selectedCycleId = id;
    const project = activeProject();
    if (!project || !id) return;
    const requestId = ++state.requestId;
    state.loading = false;
    try {
      const cycle = await api(`/api/projects/${encodeURIComponent(project.id)}/growth/cycles/${encodeURIComponent(id)}`);
      if (requestId !== state.requestId || state.projectId !== project.id) return;
      const cycles = (state.data && state.data.cycles) || [];
      const nextCycles = [cycle, ...cycles.filter((item) => item.id !== cycle.id)];
      state.data = { ...(state.data || {}), cycles: nextCycles };
      state.selectedCycleId = cycle.id;
      renderCycles();
    } catch (error) {
      setStatus(error.message, "bad");
    }
  }

  async function handleImport(event) {
    event.preventDefault();
    const project = activeProject();
    if (!project) { setError("Choose a saved brand before importing data."); return; }
    const csv = els.csv.value || "";
    const stats = csvStats(csv);
    if (!csv.trim()) { setError("Paste a CSV export before importing."); return; }
    if (stats.bytes > MAX_CSV_BYTES) { setError("CSV is over 50KB. Export a smaller page-level file."); return; }
    if (stats.rows > MAX_CSV_ROWS + 1) { setError("CSV has more than 500 rows. Import a smaller page-level file."); return; }
    if (!domainMatchesProject(els.sourceDomain.value, project)) { setError("Source domain must match the selected brand domain."); return; }
    setError("");
    const sourceKind = field('input[name="growth-import-kind"]:checked')?.value || "gsc";
    if (sourceKind === "posthog" && !els.conversionGoal.value.trim()) { setError("PostHog imports require the user-reported conversion goal name."); return; }
    const body = {
      source_kind: sourceKind,
      csv_text: csv,
      start_date: els.startDate.value,
      end_date: els.endDate.value,
      source_domain: els.sourceDomain.value.trim(),
      conversion_goal: els.conversionGoal.value.trim(),
      traffic_segment: els.trafficSegment.value.trim() || "unknown",
      client_request_id: state.clientRequestId(),
    };
    els.importButton.disabled = true;
    try {
      await api(`/api/projects/${encodeURIComponent(project.id)}/growth/import`, { method: "POST", body });
      els.csv.value = "";
      setStatus("Import saved as read-only evidence. No model or website change was started.", "good");
      await loadGrowth({ force: true });
    } catch (error) {
      setError(error.message);
    } finally {
      els.importButton.disabled = false;
    }
  }

  async function prepareDraft(event) {
    event.preventDefault();
    const project = activeProject();
    const opportunity = selectedOpportunity();
    if (!project || !opportunity) { setError("Select an opportunity first."); return; }
    const mode = currentMode();
    if (mode === "nvidia" && !nvidiaReady()) { setError("NVIDIA draft mode requires a configured NVIDIA key. Choose manual draft or connect NVIDIA in AI answers."); return; }
    const draftRequestId = ++state.draftRequestId;
    const current = () => draftRequestId === state.draftRequestId && activeProject()?.id === project.id && state.projectId === project.id;
    // A pre-mutation overview must not overwrite the new cycle after this POST.
    state.requestId += 1;
    state.loading = false;
    setError("");
    els.draftButton.disabled = true;
    try {
      let cycle = await api(`/api/projects/${encodeURIComponent(project.id)}/growth/drafts`, {
        method: "POST",
        body: { opportunity_id: opportunity.id && !opportunity.id.startsWith("captured:") ? opportunity.id : undefined, page_url: opportunity.page_url || opportunity.url, mode, client_request_id: state.clientRequestId() },
      });
      if (!current()) return;
      if (cycle && cycle.status === "drafting" && cycle.id) {
        setStatus("Draft is already being prepared. Refreshing once for the latest saved cycle…", "neutral");
        cycle = await pollCycleOnce(project.id, cycle.id);
      }
      if (!current()) return;
      // Also fence an overview requested while the draft was being prepared.
      state.requestId += 1;
      state.loading = false;
      const cycles = (state.data && state.data.cycles) || [];
      state.data = { ...(state.data || {}), cycles: [cycle, ...cycles.filter((item) => item.id !== cycle.id)] };
      state.selectedCycleId = cycle.id;
      renderCycles();
      if (["draft_held", "held"].includes(cycle.status)) setStatus(text(cycle.safe_error_reason, "Draft held for review."), "bad");
      else if (cycle.status === "drafting") setStatus("Draft is still being prepared. Refresh the cycle before approval.", "neutral");
      else setStatus(mode === "nvidia" ? "NVIDIA draft prepared from imported evidence. Review before approval." : "Manual draft workspace prepared.", "good");
    } catch (error) {
      if (current()) setError(error.message);
    } finally {
      if (current()) els.draftButton.disabled = false;
    }
  }

  async function approveCycle() {
    const project = activeProject();
    const cycle = selectedCycle();
    const textarea = field("#growth-revised-text");
    if (!project || !cycle || !textarea) return;
    if (!canApproveCycle(cycle)) { setStatus("Approval requires a current draft version/hash and cannot run for held or already approved cycles.", "bad"); return; }
    try {
      const next = await api(`/api/projects/${encodeURIComponent(project.id)}/growth/cycles/${encodeURIComponent(cycle.id)}/approve`, {
        method: "POST",
        body: { revised_text: textarea.value, expected_hash: expectedHash(cycle), expected_version: expectedVersion(cycle) },
      });
      sessionStorage.removeItem("orrery.growthDraft");
      replaceCycle(next);
      setStatus("Reviewed revision approved for human publishing.", "good");
    } catch (error) {
      setStatus(error.message, "bad");
    }
  }

  async function recordPublication(event) {
    event.preventDefault();
    const project = activeProject();
    const cycle = selectedCycle();
    if (!project || !cycle) return;
    if (!canMutateCycle(cycle) || !isApproved(cycle) || isPublicationReported(cycle)) { setStatus("Publication journal requires an approved, unpublished cycle with a current version and hash.", "bad"); return; }
    const url = field("#growth-publication-url")?.value || "";
    const publishedDate = field("#growth-published-date")?.value || "";
    try {
      const next = await api(`/api/projects/${encodeURIComponent(project.id)}/growth/cycles/${encodeURIComponent(cycle.id)}/publication`, {
        method: "POST",
        body: { published_date: publishedDate, url, expected_hash: expectedHash(cycle), expected_version: expectedVersion(cycle) },
      });
      replaceCycle(next);
      setStatus("User-reported publication journal entry recorded. Orrery did not change the website.", "good");
    } catch (error) {
      setStatus(error.message, "bad");
    }
  }

  async function evaluateCycle(event) {
    event.preventDefault();
    const project = activeProject();
    const cycle = selectedCycle();
    if (!project || !cycle) return;
    if (!isPublicationReported(cycle)) { setStatus("Record publication before evaluating observed changes.", "bad"); return; }
    try {
      const next = await api(`/api/projects/${encodeURIComponent(project.id)}/growth/cycles/${encodeURIComponent(cycle.id)}/evaluate`, {
        method: "POST",
        body: {
          followup_import_ids: [field("#growth-evaluate-gsc")?.value, field("#growth-evaluate-posthog")?.value].filter(Boolean),
        },
      });
      replaceCycle(next);
      setStatus("Observed-change journal updated. Unknown metrics remain unknown.", "good");
    } catch (error) {
      setStatus(error.message, "bad");
    }
  }

  function replaceCycle(cycle) {
    const cycles = (state.data && state.data.cycles) || [];
    state.data = { ...(state.data || {}), cycles: [cycle, ...cycles.filter((item) => item.id !== cycle.id)] };
    state.selectedCycleId = cycle.id;
    renderCycles();
  }

  async function refreshWorkers(project) {
    if (!project) return null;
    state.workerData = await api(workerEndpoint(project));
    renderWorkerHandoff();
    return state.workerData;
  }

  async function saveWorkerFact(event) {
    event.preventDefault();
    const project = activeProject();
    if (!project) { setError("Choose a saved brand before saving facts."); return; }
    try {
      await api(workerEndpoint(project, "/facts"), {
        method: "POST",
        body: {
          claim: els.workerFactClaim?.value || "",
          source_url: els.workerFactSource?.value || "",
          supporting_quote: els.workerFactQuote?.value || "",
          availability: els.workerFactAvailability?.value || "released",
          reviewer: els.workerFactReviewer?.value || "operator",
        },
      });
      if (els.workerFactClaim) els.workerFactClaim.value = "";
      if (els.workerFactQuote) els.workerFactQuote.value = "";
      await refreshWorkers(project);
      setWorkerStatus("Brand fact saved for worker briefs.", "good");
    } catch (error) {
      setWorkerStatus(error.message, "bad");
    }
  }

  async function createWorkerBrief(event) {
    event.preventDefault();
    const project = activeProject();
    if (!project) { setError("Choose a saved brand before creating a worker brief."); return; }
    try {
      const brief = await api(workerEndpoint(project, "/briefs"), {
        method: "POST",
        body: {
          target_url: els.workerTargetUrl?.value || "",
          buyer_intent: els.workerBuyerIntent?.value || "",
          client_request_id: state.clientRequestId(),
        },
      });
      await refreshWorkers(project);
      state.selectedWorkerBriefId = brief.id;
      renderWorkerHandoff();
      setWorkerStatus("Worker brief created. Export it to Grok or a site worker, then paste the draft back here.", "good");
    } catch (error) {
      setWorkerStatus(error.message, "bad");
    }
  }

  async function recaptureWorkerBrief() {
    const project = activeProject();
    const brief = selectedWorkerBrief();
    if (!project || !brief) return;
    try {
      const next = await api(workerEndpoint(project, "/briefs"), { method: "POST", body: { target_url: brief.target_url, buyer_intent: brief.buyer_intent, client_request_id: state.clientRequestId() } });
      await refreshWorkers(project);
      state.selectedWorkerBriefId = next.id;
      renderWorkerHandoff();
      field("#worker-draft-text")?.focus({ preventScroll: true });
      setWorkerStatus("Page evidence recaptured in a new brief. Previous brief history is preserved.", "good");
    } catch (error) { setWorkerStatus(error.message, "bad"); }
  }

  async function recordWorkerLiveRender(event) {
    event.preventDefault();
    const project = activeProject();
    const brief = selectedWorkerBrief();
    if (!project || !brief || !workerDeliveryReady(brief)) return;
    try {
      const packet = JSON.parse(field("#worker-live-render-json")?.value || "");
      const next = await api(workerEndpoint(project, `/briefs/${encodeURIComponent(brief.id)}/live-render`), { method: "POST", body: { ...packet, ...workerDeliveryReview(brief) } });
      clearWorkerEdit(brief, "worker-live-render-json");
      replaceWorkerBrief(next);
      const passed = (next.live_render_checks || []).slice(-1)[0]?.status === "pass";
      setWorkerStatus(passed ? "Live functional proof imported. Verify publication to check independent public readback." : "Live functional proof is partial. Fix the public page or missing interaction checks, then capture again.", passed ? "good" : "bad");
    } catch (error) { setWorkerStatus("Live proof could not be imported. " + (error instanceof SyntaxError ? "Paste the complete public target capture packet." : error.message), "bad"); }
  }

  async function reviewWorkerDraft(event) {
    event.preventDefault();
    const project = activeProject();
    const brief = selectedWorkerBrief();
    const textarea = field("#worker-draft-text");
    if (!project || !brief || !textarea || !currentWorkerBrief(brief)) return;
    try {
      const rawText = textarea.value.trim();
      let body;
      if (rawText.startsWith("{")) {
        const parsed = JSON.parse(rawText);
        body = {
          expected_source_hash: brief.source_hash,
          text: parsed.text || parsed.draft_text || "",
          evidence_refs: Array.isArray(parsed.evidence_refs) ? parsed.evidence_refs : [],
        };
      } else {
        body = { expected_source_hash: brief.source_hash, text: textarea.value, evidence_refs: [] };
      }
      const next = await api(workerEndpoint(project, `/briefs/${encodeURIComponent(brief.id)}/draft`), {
        method: "POST",
        body,
      });
      clearWorkerEdit(brief, "worker-draft-text");
      replaceWorkerBrief(next);
      const unchanged = next.draft?.version === brief.draft?.version && next.draft?.hash === brief.draft?.hash;
      setWorkerStatus(unchanged ? "Draft unchanged. Existing render proof, approval and measurement history were preserved." : next.draft && next.draft.status === "held" ? "Draft held. Fix unsupported claims before rendering." : "Draft passed source checks and now needs rendered proof.", next.draft && next.draft.status === "held" ? "bad" : "good");
    } catch (error) {
      setWorkerStatus(error.message, "bad");
    }
  }

  async function recordWorkerRender(event) {
    event.preventDefault();
    const project = activeProject();
    const brief = selectedWorkerBrief();
    const draft = brief && brief.draft;
    if (!project || !brief || !draft || !currentWorkerBrief(brief)) return;
    try {
      const raw = field("#worker-render-json")?.value || "";
      const packet = JSON.parse(raw);
      if (packet.expected_source_hash !== brief.source_hash || packet.expected_hash !== draft.hash || Number(packet.expected_version) !== Number(draft.version)) {
        throw new Error("This preview belongs to different source data or a different draft. Capture the current draft and import it again.");
      }
      const next = await api(workerEndpoint(project, `/briefs/${encodeURIComponent(brief.id)}/render`), {
        method: "POST",
        body: packet,
      });
      clearWorkerEdit(brief, "worker-render-json");
      replaceWorkerBrief(next);
      setWorkerStatus((next.render_checks || []).slice(-1)[0]?.status === "pass" ? "Rendered proof passed. Complete the operator adequacy review before approval." : "Rendered proof is partial. Fix the preview and capture again.", (next.render_checks || []).slice(-1)[0]?.status === "pass" ? "good" : "bad");
    } catch (error) {
      const reason = error instanceof SyntaxError ? "Paste the complete capture.json generated by the worker." : error.message;
      setWorkerStatus("Preview could not be imported. " + reason, "bad");
    }
  }

  async function approveWorkerBrief() {
    const project = activeProject();
    const brief = selectedWorkerBrief();
    const draft = brief && brief.draft;
    if (!project || !brief || !draft || !currentWorkerBrief(brief)) return;
    const adequacyReview = Object.fromEntries(Object.keys(adequacyLabels).map(key => [key, field(`#worker-adequacy-${key}`)?.checked === true]));
    if (!workerApprovalReady(brief) || !Object.values(adequacyReview).every(Boolean)) { setWorkerStatus("Review and explicitly check all three adequacy statements before approval.", "bad"); return; }
    try {
      const next = await api(workerEndpoint(project, `/briefs/${encodeURIComponent(brief.id)}/approve`), {
        method: "POST",
        body: { expected_source_hash: brief.source_hash, expected_hash: draft.hash, expected_version: draft.version, reviewer: "operator", adequacy_review: adequacyReview },
      });
      replaceWorkerBrief(next);
      setWorkerStatus("Brief approved for the site worker. Orrery has not published anything.", "good");
    } catch (error) {
      setWorkerStatus(error.message, "bad");
    }
  }

  async function verifyWorkerPublication(event) {
    event.preventDefault();
    const project = activeProject();
    const brief = selectedWorkerBrief();
    const draft = brief && brief.draft;
    if (!project || !brief || !draft || !workerDeliveryReady(brief)) return;
    try {
      const publishedDate = field("#worker-published-date")?.value || "";
      const next = await api(workerEndpoint(project, `/briefs/${encodeURIComponent(brief.id)}/verify-publication`), {
        method: "POST",
        body: { expected_source_hash: brief.source_hash, expected_hash: draft.hash, expected_version: draft.version, url: field("#worker-publication-url")?.value || brief.target_url, published_date: publishedDate || undefined, ...workerDeliveryReview(brief) },
      });
      replaceWorkerBrief(next);
      const dateNote = next.measurement?.sync_status === "conflict" ? " Measurement conflict: create a new worker revision and request human review before measuring outcomes." : next.measurement && next.measurement.publication_date_basis && next.measurement.publication_date_basis.includes("operator-reported") ? " Measurement journal is ready for traffic and conversion review." : " Add the published date when you want the measurement journal to evaluate impact.";
      setWorkerStatus(next.publication && next.publication.status === "verified" ? `Publication verified by public readback.${dateNote}` : `Publication remains partial. Content: ${text(next.publication?.content_status, "unknown")}; structure: ${text(next.publication?.structure_status, "unknown")}; functionality: ${text(next.publication?.functionality_status, "unknown")}; adequacy: ${text(next.publication?.adequacy_status, "unreviewed")}. Review the missing proof and verify again.`, next.publication && next.publication.status === "verified" ? "good" : "bad");
    } catch (error) {
      setWorkerStatus(error.message, "bad");
    }
  }

  async function reconcileWorkerMeasurement() {
    const project = activeProject();
    const brief = selectedWorkerBrief();
    const draft = brief?.draft;
    if (!project || !draft || (!currentWorkerBrief(brief) && !brief.applicability?.delivery_verified)) return;
    try {
      const next = await api(workerEndpoint(project, `/briefs/${encodeURIComponent(brief.id)}/reconcile`), { method: "POST", body: { expected_source_hash: brief.source_hash, expected_hash: draft.hash, expected_version: draft.version } });
      replaceWorkerBrief(next);
      const status = next.measurement?.sync_status;
      setWorkerStatus(status === "synced" ? "Measurement link synchronized from the saved brief." : status === "conflict" ? "Measurement conflict. Create a new worker revision and request human review; the current approval cannot be projected onto a different revision." : "Measurement sync is still pending. Your brief and edits are preserved; retry when the measurement service is available.", status === "synced" ? "good" : "bad");
    } catch (error) { setWorkerStatus("Measurement sync could not be retried. " + error.message, "bad"); }
  }

  async function openCycleWorker(cycle) {
    const project = activeProject();
    if (!project || !workerOwnedCycle(cycle)) return;
    let brief = workerBriefs().find(item => item.measurement?.cycle_id === cycle.id);
    if (!brief) {
      try { await refreshWorkers(project); } catch (error) { setWorkerStatus(error.message, "bad"); return; }
      brief = workerBriefs().find(item => item.measurement?.cycle_id === cycle.id) || workerBriefs().find(item => text(cycle.client_request_id).startsWith(`worker:${item.id}:`));
    }
    if (!brief) { setWorkerStatus("The linked worker brief is unavailable. Refresh the saved briefs before editing this revision.", "bad"); return; }
    state.selectedWorkerBriefId = brief.id;
    renderWorkerHandoff();
    field("#worker-draft-text")?.scrollIntoView({ behavior: "smooth", block: "center" });
    field("#worker-draft-text")?.focus({ preventScroll: true });
    setWorkerStatus("Opened the source worker revision for review. Measurement history remains linked to its original draft.", "good");
  }

  async function openWorkerMeasurement() {
    const brief = selectedWorkerBrief();
    const measurement = brief && brief.measurement;
    if (!measurement || !measurement.cycle_id) return;
    const data = await loadGrowth({ force: true });
    if (!data) return;
    await selectCycle(measurement.cycle_id);
    field("#growth-cycles-title")?.scrollIntoView({ behavior: "smooth", block: "start" });
    setWorkerStatus("Opened the linked measurement cycle for traffic and conversion review.", "good");
  }

  function replaceWorkerBrief(brief) {
    const focused = document.activeElement;
    let focusTarget = null;
    if (els.workerBriefPanel?.contains(focused)) {
      const form = focused.closest("form");
      if (focused.id) focusTarget = `#${focused.id}`;
      else if (form?.id) focusTarget = `#${form.id} button[type='submit']`;
    }
    const briefs = workerBriefs();
    state.workerData = { ...(state.workerData || {}), briefs: [brief, ...briefs.filter((item) => item.id !== brief.id)] };
    state.selectedWorkerBriefId = brief.id;
    renderWorkerHandoff();
    if (focusTarget) {
      const target = field(focusTarget);
      const next = target && !target.disabled ? target : field("#worker-publication-url");
      next?.focus({ preventScroll: true });
    }
  }

  function getDraft() {
    const cycle = selectedCycle();
    const textarea = field("#growth-revised-text");
    return {
      cycleId: cycle && cycle.id,
      revisedText: textarea ? textarea.value : "",
      selectedOpportunityId: state.selectedOpportunityId,
      selectedCycleId: state.selectedCycleId,
      selectedWorkerBriefId: state.selectedWorkerBriefId,
      workerEdits: state.workerEdits,
      sourceKind: field('input[name="growth-import-kind"]:checked')?.value || "gsc",
      startDate: els.startDate?.value || "",
      endDate: els.endDate?.value || "",
      sourceDomain: els.sourceDomain?.value || "",
      conversionGoal: els.conversionGoal?.value || "",
      trafficSegment: els.trafficSegment?.value || "",
    };
  }

  function restoreDraft(draft) {
    if (!draft || typeof draft !== "object") return;
    state.draftRestored = draft;
    state.selectedOpportunityId = draft.selectedOpportunityId || state.selectedOpportunityId;
    state.selectedCycleId = draft.selectedCycleId || state.selectedCycleId;
    state.selectedWorkerBriefId = draft.selectedWorkerBriefId || state.selectedWorkerBriefId;
    state.workerEdits = draft.workerEdits || state.workerEdits;
    if (els.startDate) els.startDate.value = text(draft.startDate);
    if (els.endDate) els.endDate.value = text(draft.endDate);
    if (els.sourceDomain) els.sourceDomain.value = text(draft.sourceDomain);
    if (els.conversionGoal) els.conversionGoal.value = text(draft.conversionGoal);
    if (els.trafficSegment) els.trafficSegment.value = text(draft.trafficSegment);
    const mode = field(`input[name="growth-import-kind"][value="${draft.sourceKind || "gsc"}"]`);
    if (mode) mode.checked = true;
    if (draft.cycleId && typeof draft.revisedText === "string") {
      try { sessionStorage.setItem("orrery.growthDraft", JSON.stringify({ cycleId: draft.cycleId, revisedText: draft.revisedText })); } catch { /* storage optional */ }
    }
  }

  function cacheDom() {
    Object.assign(els, {
      view: field("#view-improve"),
      projectSelect: field("#growth-project-select"),
      importForm: field("#growth-import-form"),
      csv: field("#growth-csv"),
      startDate: field("#growth-start-date"),
      endDate: field("#growth-end-date"),
      sourceDomain: field("#growth-source-domain"),
      conversionGoal: field("#growth-conversion-goal"),
      trafficSegment: field("#growth-traffic-segment"),
      templateLink: field("#growth-template-link"),
      importButton: field("#growth-import-button"),
      refreshButton: field("#growth-refresh"),
      error: field("#growth-error"),
      status: field("#growth-status"),
      limits: field("#growth-limits"),
      importList: field("#growth-import-list"),
      opportunities: field("#growth-opportunity-list"),
      draftPanel: field("#growth-draft-panel"),
      draftForm: field("#growth-draft-form"),
      draftButton: field("#growth-draft-button"),
      cycleList: field("#growth-cycle-list"),
      cyclePanel: field("#growth-cycle-panel"),
      evidencePanel: field("#evidence-gap-panel"),
      evidenceForm: field("#evidence-gap-form"),
      evidenceList: field("#evidence-gap-list"),
      evidenceSources: field("#evidence-sources"),
      evidenceError: field("#evidence-gap-error"),
      evidenceStatus: field("#evidence-gap-status"),
      workerPanel: field("#worker-handoff-panel"),
      workerFactForm: field("#worker-fact-form"),
      workerFactClaim: field("#worker-fact-claim"),
      workerFactSource: field("#worker-fact-source"),
      workerFactQuote: field("#worker-fact-quote"),
      workerFactAvailability: field("#worker-fact-availability"),
      workerFactReviewer: field("#worker-fact-reviewer"),
      workerBriefForm: field("#worker-brief-form"),
      workerTargetUrl: field("#worker-target-url"),
      workerBuyerIntent: field("#worker-buyer-intent"),
      workerTopicList: field("#worker-topic-list"),
      workerBriefSelect: field("#worker-brief-select"),
      workerBriefPanel: field("#worker-brief-panel"),
    });
  }

  function bindEvents() {
    els.projectSelect?.addEventListener("change", () => {
      if (els.projectSelect.value && state.setActiveProject) state.setActiveProject(els.projectSelect.value);
    });
    els.importForm?.addEventListener("submit", handleImport);
    els.draftForm?.addEventListener("submit", prepareDraft);
    field("#evidence-add-criterion")?.addEventListener("click", () => openEvidenceForm());
    field("#evidence-cancel")?.addEventListener("click", () => {
      if (state.evidenceBusy) return;
      delete state.evidenceDrafts[state.projectId];
      els.evidenceForm.hidden = true;
      setEvidenceMessage();
    });
    els.evidenceForm?.addEventListener("submit", saveEvidenceGap);
    els.evidenceForm?.addEventListener("input", rememberEvidenceDraft);
    els.evidenceForm?.addEventListener("change", rememberEvidenceDraft);
    field("#evidence-add-source")?.addEventListener("click", () => {
      const draft = rememberEvidenceDraft();
      if (!draft || draft.sources.length >= 10 || state.evidenceBusy) return;
      draft.sources.push({ source_url: "", supporting_quote: "", relationship: "unknown", stance: "unknown" });
      renderEvidenceSources(draft);
      els.evidenceSources.lastElementChild?.querySelector("input")?.focus();
    });
    els.workerFactForm?.addEventListener("submit", saveWorkerFact);
    els.workerBriefForm?.addEventListener("submit", createWorkerBrief);
    els.workerBriefPanel?.addEventListener("input", rememberWorkerEdit);
    els.workerBriefSelect?.addEventListener("change", () => {
      state.selectedWorkerBriefId = els.workerBriefSelect.value;
      renderWorkerHandoff();
    });
    els.refreshButton?.addEventListener("click", () => loadGrowth({ force: true }));
    document.querySelectorAll('input[name="growth-import-kind"]').forEach((input) => input.addEventListener("change", updateImportFieldVisibility));
    els.sourceDomain?.addEventListener("input", () => { state.manualSourceDomainProjectId = state.projectId; });
    els.cyclePanel?.addEventListener("input", (event) => {
      if (event.target && event.target.id === "growth-revised-text") saveCycleDraft();
    });
  }

  function init(options = {}) {
    if (state.initialized) return;
    state.initialized = true;
    Object.assign(state, options);
    cacheDom();
    bindEvents();
    bindDiscovery();
    renderProjectSelect();
    updateImportFieldVisibility();
    renderAll();
  }

  function onBootstrap(payload = {}) {
    if (payload.capabilities && !state.getCapabilities) state.capabilities = payload.capabilities;
    renderProjectSelect();
    const project = activeProject();
    state.projectId = project && project.id;
    if (project) loadGrowth({ force: true });
    else renderAll();
  }

  function onProjectChange(project) {
    if ((project && project.id) !== state.projectId) resetProjectScopedState(project);
    state.projectId = project && project.id;
    renderProjectSelect();
    updateImportFieldVisibility();
    if (project) loadGrowth({ force: true });
    else renderAll();
  }

  function onViewShown() {
    const project = activeProject();
    renderProjectSelect();
    if (project && !state.data) loadGrowth({ force: true });
    loadDiscovery();
  }

  window.OrreryGrowth = { init, onBootstrap, onProjectChange, onViewShown, getDraft, restoreDraft };
})();
