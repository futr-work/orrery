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
  if (forgeMode === "api-controlled") return "API-controlled replay";
  if (forgeMode === "rehearsal") return "Controlled rehearsal";
  return mode === "live" ? "OpenAI native API observations" : "Rehearsal";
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
  state.activeProjectId = projectId;
  renderProjects();
  renderMissionList();
  updateLaunchState();
  if (projectId && !state.missionsByProject.has(projectId)) {
    loadProjectMissions(projectId).catch((error) => toast(error.message, "bad"));
  }
}

function renderCapabilities() {
  const configured = Boolean(state.capabilities.openai_configured && state.capabilities.live_available);
  els.healthPill.textContent = "Local API ready";
  els.healthPill.className = "pill pill-good";
  els.capabilityPill.textContent = configured
    ? `Live enabled: ${text(state.capabilities.model, "model")}`
    : "Live disabled until OpenAI is configured";
  els.capabilityPill.className = configured ? "pill pill-teal" : "pill pill-warn";

  const liveInput = els.liveModeOption.querySelector("input");
  liveInput.disabled = !configured;
  els.liveModeOption.classList.toggle("disabled", !configured);
  if (!configured && liveInput.checked) {
    els.missionForm.elements.mode.value = "sandbox";
  }
  updateModeLabel();
}

function renderProjects() {
  els.projectList.replaceChildren();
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
    setEmpty(els.forgeResult, "No Forge run recorded.", "forge-result");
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
    setEmpty(els.forgeResult, "No Forge run recorded.", "forge-result");
    return;
  }
  els.forgeResult.className = "forge-result";
  els.forgeResult.replaceChildren(
    el("div", { class: "task-top" }, [
      el("span", { class: "role", text: modeName(null, forge.mode) }),
      el("span", { class: `mini-pill ${statusClass(forge.status)}`, text: text(forge.status, "unknown") }),
    ]),
    el("p", { text: `Delta: ${text(forge.delta, "not measured")}` }),
    el("dl", { class: "forge-dl" }, [
      el("dt", { text: "Baseline" }),
      el("dd", { text: text(forge.baseline_answer, "No baseline answer.") }),
      el("dt", { text: "Intervention" }),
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
}

function updateLaunchState() {
  els.launchButton.disabled = !state.activeProjectId;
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
  renderMission();
  renderProjects();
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

async function handleProjectSubmit(event) {
  event.preventDefault();
  const body = {
    name: document.querySelector("#project-name").value.trim(),
    brand: document.querySelector("#project-brand").value.trim(),
    domain: document.querySelector("#project-domain").value.trim(),
    scenario: document.querySelector("#project-scenario").value,
  };
  setBusy(els.projectForm.querySelector("button"), true, "Creating");
  try {
    const project = await api("/api/projects", { method: "POST", body });
    state.projects = [project, ...state.projects.filter((item) => item.id !== project.id)];
    state.activeProjectId = project.id;
    state.missionsByProject.set(project.id, []);
    els.projectForm.reset();
    renderProjects();
    renderMissionList();
    updateLaunchState();
    toast("Project created.", "good");
  } catch (error) {
    toast(error.message, "bad");
  } finally {
    setBusy(els.projectForm.querySelector("button"), false, "Create Project");
  }
}

async function handleMissionSubmit(event) {
  event.preventDefault();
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

  setBusy(els.launchButton, true, "Launching");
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
    toast(error.message, "bad");
  } finally {
    setBusy(els.launchButton, false, "Launch Mission");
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
    toast("Select a mission before running Forge.", "bad");
    return;
  }
  const findingId = els.forgeFinding.value;
  if (!findingId) {
    toast("Choose a finding for the controlled replay.", "bad");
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
    toast("Forge replay recorded.", "good");
  } catch (error) {
    toast(error.message, "bad");
  } finally {
    setBusy(button, false, "Run Controlled Forge");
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
    renderCapabilities();
    els.openaiDialog.close();
    toast("OpenAI configured for this server process.", "good");
  } catch (error) {
    els.openaiKey.value = "";
    toast(error.message, "bad");
  }
}

function bindEvents() {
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
