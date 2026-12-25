// Local analysis of compact, consented event summaries. Never replay DOM snapshots or form values.
(() => {
  "use strict";
  const defaults = ["landing", "product", "add", "cart", "checkout", "payment", "purchase"];
  const reserved = new Set(["click", "change", "back", "page", "end", "prototype",
    ...Object.getOwnPropertyNames(Object.prototype).map(key => key.toLowerCase())]);
  const pageTypes = new Set(["page", "landing", "product", "cart", "checkout", "payment", "purchase"]);
  const label = value => typeof value === "string" && /^[\p{L}\p{N} _:#./-]{1,100}$/u.test(value)
    ? value : "unknown";

  function normalize(row, responses) {
    if (row?.consent !== true || row.complete !== true || typeof row.id !== "string" ||
        !row.id.trim() || label(row.id) !== row.id || !Array.isArray(row.events) || !row.events.length ||
        typeof row.startedAt !== "string" || !Number.isFinite(Date.parse(row.startedAt))) return null;
    const events = [];
    let previous;
    let page = "unknown";
    for (const event of row.events) {
      const { type, t } = event ?? {};
      if (!Number.isFinite(t) || t < 0 || t > 86400000 ||
          (previous !== undefined && (t < previous || t - previous > 1800000)) ||
          !(responses.has(type) || type === "click" || type === "end")) return null;
      previous = t;
      page = event.page ? label(event.page) : pageTypes.has(type) ? type : page;
      events.push({ type, t, page, element: label(event.element) });
    }
    return { id: row.id, startedAt: new Date(row.startedAt).toISOString(), market: label(row.market),
      device: label(row.device), consent: true, complete: true, events };
  }

  function detect(session, groups, responses) {
    function record(kind, page, element) {
      const key = JSON.stringify([kind, page, element]);
      if (!groups.has(key)) groups.set(key, { kind, page, element, count: 0, sessionIds: new Set() });
      const group = groups.get(key);
      group.count++;
      group.sessionIds.add(session.id);
    }

    // Walking backwards gives each click its next observable response in constant time.
    let response;
    const last = session.events.at(-1).t;
    for (let i = session.events.length - 1; i >= 0; i--) {
      const e = session.events[i];
      if (responses.has(e.type)) response = e.t;
      if (e.type === "click" && e.element !== "unknown" && last - e.t >= 1500 &&
          (response === undefined || response - e.t > 1500)) record("dead", e.page, e.element);
    }

    let entry;
    let prior;
    let secondLast;
    let raging = false;
    for (const e of session.events) {
      if (pageTypes.has(e.type)) entry = e;
      if (e.type === "back") {
        if (entry && e.t - entry.t <= 10000) record("u-turn", entry.page, "page");
        entry = null;
      }
      if (e.type !== "click" || e.element === "unknown" || e.element !== prior?.element ||
          e.page !== prior?.page || e.t - prior.t > 1000) {
        secondLast = null;
        raging = false;
      } else {
        if (!raging && secondLast && e.t - secondLast.t <= 1000) {
          record("rage", e.page, e.element);
          raging = true;
        }
        secondLast = prior;
      }
      prior = e.type === "click" ? e : null;
    }
  }

  const experiments = {
    rage: ["Repeated clicks", "Check response latency. Test immediate progress feedback and guard against duplicate submissions."],
    dead: ["Unanswered clicks", "Verify the target and handler in the recording. Test a working action or remove misleading button styling."],
    "u-turn": ["Quick returns", "Compare the referring action with the destination. Test clearer link text and a matching page heading."],
  };

  function analyze(sessions, stages = defaults) {
    if (!Array.isArray(stages) || stages.length < 2 || stages.length > 12 ||
        new Set(stages).size !== stages.length || [...stages].some(key =>
          typeof key !== "string" || !/^[a-z][a-z0-9_-]{0,39}$/.test(key) || reserved.has(key))) {
      throw new TypeError("Choose 2–12 unique, non-reserved lowercase stage keys (up to 40 characters each).");
    }
    const responses = new Set([...defaults, ...stages, "change", "back", "page"]);
    if (!Array.isArray(sessions)) throw new TypeError("Expected a sessions array.");
    const ids = new Map();
    for (const row of sessions) ids.set(row?.id, (ids.get(row?.id) || 0) + 1);
    const funnel = Object.fromEntries(stages.map(stage => [stage, 0]));
    const eligible = [];
    const groups = new Map();
    for (const row of sessions) {
      if (ids.get(row?.id) !== 1) continue;
      const session = normalize(row, responses);
      if (!session) continue;
      eligible.push(session);
      let step = 0;
      for (const event of session.events) {
        if (event.type === stages[step]) funnel[stages[step++]]++;
      }
      detect(session, groups, responses);
    }
    const friction = Array.from(groups.values(), group => ({...group, sessionIds: [...group.sessionIds]}))
      .sort((a, b) => b.sessionIds.length - a.sessionIds.length || b.count - a.count);
    const suggestions = friction.map(({kind, page, element, count, sessionIds}) => {
      const [name, change] = experiments[kind];
      return {
        title: name + " on " + page + (kind === "u-turn" ? "" : " · " + element),
        evidence: count + " signals in " + sessionIds.length + " of " + eligible.length + " eligible sessions.",
        change,
        measure: "Compare the share of eligible sessions with this signal across matched market and device groups. " +
          "Monitor completion from " + stages[0] + " to " + stages.at(-1) + " as a guardrail.",
      };
    });
    return { eligible, excluded: sessions.length - eligible.length, funnel, friction, suggestions };
  }

  globalThis.Journey = { analyze };
})();
