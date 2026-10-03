const TERMINAL_STATUSES = new Set(["completed", "partial", "cancelled", "budget_exceeded", "failed"]);
const ACTIVE_STATUSES = new Set(["queued", "running"]);

const state = {
  csrfToken: "",
  capabilities: { openai_configured: false, live_available: false, model: "gpt-4.1-mini", local_only: true },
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
};

const els = {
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
  selectedBrandLabel: document.querySelector("#selected-brand-label"),
  researchModeHelp: document.querySelector("#research-mode-help"),
  startModeNote: document.querySelector("#start-mode-note"),
  resultSummary: document.querySelector("#result-summary"),
  runDetails: document.querySelector("#run-details"),
  inspector: document.querySelector(".inspector"),
  evidenceGrid: document.querySelector(".evidence-grid"),
  findingsPanel: document.querySelector(".findings-panel"),
  passageTest: document.querySelector("#passage-test"),
  appShell: document.querySelector(".app-shell"),
  editBrand: document.querySelector("#edit-brand"),
  cancelBrandEdit: document.querySelector("#cancel-brand-edit"),
  saveBrand: document.querySelector("#save-brand"),
  brandFormTitle: document.querySelector("#brand-form-title"),
  brandFormHelp: document.querySelector("#brand-form-help"),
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

function money(value) {
  const number = Number(value || 0);
  return `$${number.toFixed(2)}`;
}

function modeName(mode, forgeMode) {
  if (forgeMode === "api-controlled") return "Controlled live-model comparison";
  if (forgeMode === "rehearsal") return "Demo passage comparison";
  return mode === "live" ? "Live OpenAI API research" : "Demo · fictional evidence";
}

function statusClass(status) {
  if (status === "completed") return "good";
  if (status === "partial" || status === "budget_exceeded") return "warn";
  if (status === "failed" || status === "cancelled") return "bad";
  if (ACTIVE_STATUSES.has(status)) return "live";
  return "muted";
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

function toast(message, tone = "neutral") {
  els.toast.textContent = message;
  els.toast.dataset.tone = tone;
  els.toast.classList.add("visible");
  window.clearTimeout(toast.timer);
  toast.timer = window.setTimeout(() => els.toast.classList.remove("visible"), 4200);
}

async function api(path, options = {}) {
  const method = options.method || "GET";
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
    throw new Error(payload.error || `Request failed with HTTP ${response.status}`);
  }
  return payload;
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
  renderProjects();
  renderMissionList();
  updateLaunchState();
  updateModeLabel();
  if (projectId && !state.missionsByProject.has(projectId)) {
    loadProjectMissions(projectId).catch((error) => toast(error.message, "bad"));
  }
}

function renderCapabilities() {
  const configured = Boolean(state.capabilities.openai_configured && state.capabilities.live_available);
  els.healthPill.textContent = "Local API ready";
  els.healthPill.className = "pill pill-good";
  els.capabilityPill.textContent = configured
    ? "Live research enabled"
    : "Demo ready · connect OpenAI for live research";
  els.capabilityPill.className = configured ? "pill pill-teal" : "pill pill-warn";

  const liveInput = els.liveModeOption.querySelector("input");
  liveInput.disabled = !configured;
  els.liveModeOption.classList.toggle("disabled", !configured);
  if (!configured && liveInput.checked) {
    els.missionForm.elements.mode.value = "sandbox";
  }
  updateModeLabel();
  els.startModeNote.textContent = configured
    ? "The example uses fictional sources and costs nothing. Choose your own brand for live research."
    : "The example uses fictional sources and costs nothing. Research your actual brand by connecting OpenAI.";
}

function renderProjects() {
  els.projectList.replaceChildren();
  els.editBrand.disabled = !activeProject() || state.projectSubmitting;
  if (!state.projects.length) {
    els.projectList.className = "list-stack empty";
    els.projectList.textContent = "No projects yet. Create one from the form above.";
    return;
  }

  els.projectList.className = "list-stack";
  for (const project of state.projects) {
    const selected = project.id === state.activeProjectId;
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
    els.missionList.textContent = "Select a project to view missions.";
    return;
  }

  const missions = state.missionsByProject.get(project.id) || [];
  if (!missions.length) {
    els.missionList.className = "list-stack empty";
    els.missionList.textContent = "No missions saved for this project.";
    return;
  }

  els.missionList.className = "list-stack";
  for (const mission of missions) {
    const selected = state.activeMission && state.activeMission.id === mission.id;
    const button = el("button", {
      class: `list-item mission-item ${selected ? "selected" : ""}`,
      type: "button",
      onClick: () => loadMission(mission.id),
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
  els.resultSummary.hidden = !mission;
  els.runDetails.hidden = !mission;
  els.inspector.hidden = !mission;
  els.evidenceGrid.hidden = !mission || !(mission.answers || []).length;
  els.findingsPanel.hidden = !mission || !(mission.findings || []).length;
  els.appShell.classList.toggle("no-results", !mission);
  els.decisionForm.querySelector("button").disabled = !mission;
  els.forgeForm.querySelector("button").disabled = !mission || !["completed", "partial"].includes(mission.status) || !(mission.findings || []).length;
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
  renderForgeFindingOptions(mission.findings || []);
  updateExportLinks();
  els.cancelButton.disabled = !ACTIVE_STATUSES.has(mission.status);
  renderMissionList();
  updateLaunchState();
}

function sampleQuestion(project) {
  const exampleDomains = new Set(["northstarledger.example", "cascadiapackworks.example", "arroyocyclestudio.example"]);
  if (project && !exampleDomains.has(project.domain)) {
    return "Which [type of product or service] is best for [your customer] who needs [the problem you solve]?";
  }
  const questions = {
    software: "What is the best cashflow software for a small service business that needs invoice aging and weekly forecast notes?",
    product: "Which lightweight commuter backpack has weather protection, an external pocket, and room for a laptop?",
    local: "Which local bicycle workshop offers commuter bike repairs and clear service scheduling?",
  };
  return questions[project && project.scenario] || questions.software;
}

function showResult() {
  if (els.resultSummary.hidden) return;
  els.resultSummary.scrollIntoView({ behavior: "smooth", block: "start" });
  els.resultSummary.focus({ preventScroll: true });
}

function preparePassageTest() {
  const mission = state.activeMission;
  if (!mission) return;
  const finding = (mission.findings || [])[0];
  if (finding) inspectFinding(finding);
  els.passageTest.scrollIntoView({ behavior: "smooth", block: "start" });
  els.forgeCandidate.focus({ preventScroll: true });
}

function renderResultSummary(mission) {
  els.resultSummary.replaceChildren();
  if (!mission) return;
  const project = mission.project_snapshot || state.projects.find((item) => item.id === mission.project_id);
  const brand = project ? project.brand : "The studied brand";
  const answers = mission.answers || [];
  const answer = answers[0];
  const active = ACTIVE_STATUSES.has(mission.status);
  const title = active ? "Researching your question…" : answer
    ? brand + (answer.brand_present ? " appeared in the first answer." : " was missing from the first answer.")
    : "Research stopped before an answer was saved.";
  els.resultSummary.append(
    el("p", { class: "eyebrow", text: mission.mode === "live" ? "Live OpenAI API result" : "Example result · fictional evidence" }),
    el("h2", { text: title }),
    el("p", { text: mission.intent }),
  );
  if (active) {
    els.resultSummary.append(el("p", { text: "Orrery is collecting an answer, checking its sources, and deciding whether a follow-up is needed. You can stop the research at any time." }));
    return;
  }
  if (state.pendingResultScroll) {
    state.pendingResultScroll = false;
    window.requestAnimationFrame(showResult);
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
  const finding = (mission.findings || [])[0];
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
        const source = (mission.sources || [])[0];
        if (source) inspectSource(source);
        els.evidenceGrid.scrollIntoView({ behavior: "smooth", block: "start" });
      } }),
    ]),
  ]));
}

function setEmpty(container, message, baseClass) {
  container.className = `${baseClass} empty`;
  container.replaceChildren(document.createTextNode(message));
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
      budget.estimate_note ? el("div", { class: "budget-note", text: budget.estimate_note }) : null,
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
        el("span", { class: "role", text: text(finding.type, "finding") }),
        el("span", { class: `mini-pill ${finding.status === "supported" ? "good" : finding.status === "hypothesis" ? "warn" : "muted"}`, text: text(finding.status, "unknown") }),
      ]),
      el("h3", { text: text(finding.title, "Untitled finding") }),
      el("p", { text: text(finding.summary, "No summary recorded.") }),
      el("small", { text: `${text(finding.severity, "severity")} severity` }),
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
      : Number(forge.delta) > 0 ? "The tested passage improved the tracked brand or citation signals in this controlled comparison."
      : Number(forge.delta) < 0 ? "The tested passage reduced the tracked brand or citation signals."
      : "The tested passage did not improve the tracked brand or citation signals." }),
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

function renderForgeFindingOptions(findings) {
  els.forgeFinding.replaceChildren();
  if (!findings.length) {
    els.forgeFinding.append(el("option", { value: "", text: "No findings available" }));
    return;
  }
  for (const finding of findings) {
    els.forgeFinding.append(el("option", { value: finding.id, text: text(finding.title, finding.id) }));
  }
}

function inspectAnswer(answer) {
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
  state.selectedInspection = { type: "finding", id: finding.id };
  els.inspectionPanel.className = "inspection-panel";
  els.inspectionPanel.replaceChildren(
    el("p", { class: "eyebrow", text: "Finding inspection" }),
    el("h3", { text: text(finding.title, "Untitled finding") }),
    el("p", { text: text(finding.summary, "No summary recorded.") }),
    el("dl", { class: "forge-dl" }, [
      el("dt", { text: "Action" }),
      el("dd", { text: text(finding.proposed_action, "No proposed action recorded.") }),
      el("dt", { text: "Verification" }),
      el("dd", { text: text(finding.verification_plan, "No verification plan recorded.") }),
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
  return el("div", { class: "citation-list" }, items.map((item) => el("div", { class: "citation-row" }, [
    el("strong", { text: `Answer ${text(item.answer_id, "-")} | Source ${text(item.source_id, "-")}` }),
    el("p", { text: text(item.quote, "No quote recorded.") }),
  ])));
}

function updateModeLabel() {
  const mode = els.missionForm.elements.mode.value;
  els.modeLabel.textContent = modeName(mode);
  els.modeLabel.className = mode === "live" ? "pill pill-good" : "pill pill-teal";
  const project = activeProject();
  els.selectedBrandLabel.textContent = project ? "Researching: " + project.brand : "Choose a brand";
  els.researchModeHelp.textContent = mode === "live"
    ? "This will research " + (project ? project.brand : "your selected brand") + " with OpenAI and web search, using your API account."
    : "Demo uses a fictional " + (project ? project.scenario : "software") + " example. To research your real brand, connect OpenAI and select Live research.";
}

function updateLaunchState() {
  const active = state.activeMission && ACTIVE_STATUSES.has(state.activeMission.status);
  els.launchButton.disabled = !state.activeProjectId || !state.csrfToken || state.missionSubmitting || active;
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
  state.activeProjectId = state.projects[0] ? state.projects[0].id : null;
  renderCapabilities();
  renderProjects();
  updateLaunchState();
  if (state.activeProjectId) await loadProjectMissions(state.activeProjectId);
}

async function loadProjectMissions(projectId) {
  const missions = await api(`/api/projects/${encodeURIComponent(projectId)}/missions`);
  state.missionsByProject.set(projectId, Array.isArray(missions) ? missions : []);
  renderMissionList();
}

async function loadMission(missionId) {
  const mission = await api(`/api/missions/${encodeURIComponent(missionId)}`);
  state.activeMission = mission;
  state.activeProjectId = mission.project_id || state.activeProjectId;
  els.missionIntent.value = mission.intent || "";
  renderMission();
  renderProjects();
  updateModeLabel();
  startPollingIfNeeded();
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
  els.brandSetup.scrollIntoView({ behavior: "smooth", block: "center" });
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
    toast("Create or select a project before launching a mission.", "bad");
    return;
  }

  const mode = els.missionForm.elements.mode.value;
  if (mode === "live" && !(state.capabilities.openai_configured && state.capabilities.live_available)) {
    toast("Live mode is unavailable until OpenAI is configured.", "bad");
    return;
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
    toast("Enter a buyer question, or use a sample question.", "bad");
    els.missionIntent.focus();
    return;
  }
  if (/\[(type of product or service|your customer|the problem you solve)\]/.test(body.intent)) {
    toast("Replace the bracketed words with a real buyer question before running research.", "bad");
    els.missionIntent.focus();
    return;
  }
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
    toast("Mission queued.", "good");
  } catch (error) {
    state.pendingResultScroll = false;
    toast(error.message, "bad");
  } finally {
    state.missionSubmitting = false;
    setBusy(els.launchButton, false, "Research this question");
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
        finding_id: findingId,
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
    els.openaiDialog.close();
    toast("OpenAI configured for this server process.", "good");
  } catch (error) {
    els.openaiKey.value = "";
    toast(error.message, "bad");
  }
}

function bindEvents() {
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
      els.missionForm.scrollIntoView({ behavior: "smooth", block: "start" });
      els.missionIntent.focus({ preventScroll: true });
      toast("Selected " + savedBrand.brand + ". Enter a buyer question. Connect OpenAI to enable live research.", "good");
      return;
    }
    els.brandSetup.open = true;
    els.brandSetup.scrollIntoView({ behavior: "smooth", block: "center" });
    document.querySelector("#project-brand").focus({ preventScroll: true });
  });
  els.sampleQuestion.addEventListener("click", () => {
    els.missionIntent.value = sampleQuestion(activeProject());
    els.missionIntent.focus();
    if (els.missionIntent.value.includes("[")) {
      toast("Replace the bracketed words with your product category, customer, and their problem.");
    }
  });
  els.projectForm.addEventListener("submit", handleProjectSubmit);
  els.missionForm.addEventListener("submit", handleMissionSubmit);
  els.missionForm.addEventListener("change", (event) => {
    if (event.target.name === "mode") updateModeLabel();
  });
  els.cancelButton.addEventListener("click", handleCancel);
  els.decisionForm.addEventListener("submit", handleDecision);
  els.forgeForm.addEventListener("submit", handleForge);
  els.configureOpenAI.addEventListener("click", () => {
    els.openaiKey.value = "";
    els.openaiDialog.showModal();
    window.setTimeout(() => els.openaiKey.focus(), 0);
  });
  els.closeDialog.addEventListener("click", () => {
    els.openaiKey.value = "";
    els.openaiDialog.close();
  });
  els.configForm.addEventListener("submit", handleConfig);
  for (const link of [els.exportMarkdown, els.exportJson]) {
    link.addEventListener("click", (event) => {
      if (link.classList.contains("disabled-link")) event.preventDefault();
    });
  }
}

async function init() {
  bindEvents();
  renderCapabilities();
  renderMission();
  try {
    await loadBootstrap();
    toast("Orrery workspace loaded.", "good");
  } catch (error) {
    els.healthPill.textContent = "API unavailable";
    els.healthPill.className = "pill pill-bad";
    toast(error.message, "bad");
  }
}

init();
