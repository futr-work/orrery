(() => {
  "use strict";

  const defaultCurve = [0.28, 0.16, 0.11, 0.08, 0.06, 0.045, 0.035, 0.028, 0.023, 0.02];
  const sample = {
    through: "2026-12-23",
    pages: [
      {domain: "northwind.example", path: "/gear/trail-lamp", query: "rechargeable trail lamp",
        title: "Trail lamp", description: "Explore our trail lamp.", clicks: 100, impressions: 6800,
        position: 3.4, previous: {clicks: 143, impressions: 5900, position: 3.8}},
      {domain: "northwind.example", path: "/guides/day-pack", query: "how to choose a day pack",
        title: "Day pack guide", description: "Compare day pack sizes.", clicks: 230, impressions: 5200,
        position: 4.2, previous: {clicks: 182, impressions: 4900, position: 4.5}},
      {domain: "journal.example", path: "/compass", query: "compass basics",
        title: "Field compass", description: "Read our guide.", clicks: 46, impressions: 800,
        position: 5.1, previous: {clicks: 35, impressions: 750, position: 5.9}},
      {domain: "journal.example", path: "/camp", title: "Camp essentials",
        clicks: 40, impressions: 920, position: 12.2}
    ]
  };

  function shift(day, offset) {
    return new Date(Date.parse(day) + offset * 86400000).toISOString().slice(0, 10);
  }

  function metrics(row) {
    const {clicks, impressions, position} = row;
    if (![clicks, impressions].every(Number.isSafeInteger) || clicks < 0 || impressions < clicks ||
        (impressions && (!Number.isFinite(position) || position < 1 || position > 1000000))) {
      throw new Error("Search Console requires valid click, impression and position values.");
    }
    return {clicks, impressions, position: impressions ? position : null,
      ctr: impressions ? clicks / impressions : null};
  }

  function aggregate(rows) {
    let clicks = 0, impressions = 0, weighted = 0;
    for (const row of rows) {
      clicks += row.clicks;
      impressions += row.impressions;
      weighted += row.impressions * row.position;
    }
    return metrics({clicks, impressions, position: impressions ? weighted / impressions : null});
  }

  function analyze(data, domain = "") {
    const {through, pages, ctrCurve = defaultCurve} = data.searchConsole ?? data;
    if (typeof through !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(through) ||
        !Number.isFinite(Date.parse(through)) || shift(through, 0) !== through || !Array.isArray(pages))
      throw new Error("Provide a Search Console through date and pages array.");
    if (!Array.isArray(ctrCurve) || !ctrCurve.length || ctrCurve.length > 100 ||
        ctrCurve.some(n => !Number.isFinite(n) || n < 0 || n > 1))
      throw new Error("CTR curve must contain 1–100 fractions between 0 and 1.");
    const seen = new Set();
    const domains = new Set();
    const rows = [];
    for (const page of pages) {
      if (typeof page?.domain !== "string" || !/^[a-z0-9.-]+$/i.test(page.domain) ||
          typeof page.path !== "string" || !/^\/[^?#\s]*$/.test(page.path) ||
          ["title","description","query"].some(k => page[k] != null && typeof page[k] !== "string"))
        throw new Error("Provide a domain, a path without query parameters, and text metadata.");
      const host = page.domain.toLowerCase();
      const id = host + page.path;
      if (seen.has(id)) throw new Error("Only one Search Console row per domain and path is allowed.");
      seen.add(id);
      domains.add(host);
      const current = metrics(page);
      const previous = page.previous == null ? null : metrics(page.previous);
      const expected = ctrCurve[Math.round(current.position) - 1] ?? null;
      const lost = expected === null ? null : Math.max(0, Math.round(current.impressions * expected) - current.clicks);
      if (!domain || host === domain) rows.push({
        id, domain: host, path: page.path, title: page.title ?? "", description: page.description ?? "",
        query: page.query ?? "", ...current, previous, expected, lost
      });
    }
    rows.sort((a, b) => (b.lost ?? -1) - (a.lost ?? -1) || b.impressions - a.impressions);
    const grouped = new Map();
    for (const page of rows) {
      if (!grouped.has(page.domain)) grouped.set(page.domain, []);
      grouped.get(page.domain).push(page);
    }
    const totals = group => ({
      current: aggregate(group),
      previous: group.length && group.every(r => r.previous) ? aggregate(group.map(r => r.previous)) : null,
      lost: group.some(r => r.lost !== null) ? group.reduce((n,r) => n + (r.lost ?? 0),0) : null
    });
    const byDomain = Array.from(grouped, ([host, group]) => ({
      host, pages: group.length, opportunities: group.filter(p => p.lost > 0).length, ...totals(group)
    })).sort((a,b) => b.current.clicks - a.current.clicks);
    return {through, from: shift(through,-27), priorFrom: shift(through,-55), priorThrough: shift(through,-28),
      ctrCurve, domains: [...domains].sort(), rows, byDomain, ...totals(rows)};
  }

  const states = new WeakMap();
  const count = n => n == null ? "—" : n.toLocaleString("en-US");
  const pct = n => n == null ? "—" : (n * 100).toFixed(2) + "%";
  const pos = n => n == null ? "—" : n.toFixed(1);
  function trend(value, previous, format = count) {
    if (value == null || previous == null) return format(value) + " (—)";
    const difference = value - previous;
    const change = format === pct ? (difference*100).toFixed(2) + " pp" : format(difference);
    return format(value) + " (" + (difference > 0 ? "+" : "") + change + ")";
  }

  function el(tag, cls, ...children) {
    const node = document.createElement(tag);
    node.className = cls;
    node.append(...children);
    return node;
  }
  const note = text => el("p","note",text);
  function action(text, run) {
    const button = el("button","button button-secondary",text);
    button.onclick = run;
    return button;
  }

  function render(root, data) {
    if (!data.searchConsole) {
      root.replaceChildren(note("Import 28-day Search Console page totals to review search opportunities."));
      return;
    }
    if (!states.has(data)) states.set(data, {domain: "", drafts: new Map()});
    const state = states.get(data);
    const result = analyze(data, state.domain);
    const {current, previous, rows, from, through, ctrCurve} = result;
    const select = el("select","",new Option("All domains",""));
    select.setAttribute("aria-label","Domain");
    result.domains.forEach(host => select.add(new Option(host, host)));
    select.value = state.domain;
    select.onchange = () => { state.domain = select.value; render(root,data); };
    const metric = (title,value) => el("div","",el("small","",title),el("strong","",value));
    const body = el("tbody","");
    const table = el("table","",el("thead","",el("tr","",
      ...["Page","Clicks","Impressions","CTR","Avg. position","Expected CTR","Lost clicks¹","Metadata"]
        .map(text => el("th","",text)))),body);
    const domains = el("tbody","");
    for (const item of result.byDomain) {
      const m = item.current, p = item.previous;
      domains.append(el("tr","", ...[item.host, trend(m.clicks,p?.clicks),trend(m.impressions,p?.impressions),
        trend(m.ctr,p?.ctr,pct),trend(m.position,p?.position,pos),count(item.pages),
        count(item.opportunities),count(item.lost)].map(value => el("td","",value))));
    }
    const sheet = el("div","sheet",
      el("div","row",el("h2","","Domains (28 days)"), select),
      note(from + " – " + through + " compared with " + result.priorFrom + " – " + result.priorThrough +
        ". Changes appear in parentheses. Missing comparisons show a dash."),
      el("div","summary",metric("Clicks",trend(current.clicks,previous?.clicks)),
        metric("Impressions",trend(current.impressions,previous?.impressions)),
        metric("Estimated missed clicks",count(result.lost))),
      el("div","summary",metric("Weighted CTR",trend(current.ctr,previous?.ctr,pct)),
        metric("Avg. position",trend(current.position,previous?.position,pos)),
        metric("Active domains",result.byDomain.filter(d=>d.current.impressions>0).length + " / " + result.byDomain.length)),
      el("div","scroll",el("table","",el("thead","",el("tr","",
        ...["Domain","Clicks","Impressions","CTR","Avg. position","Pages","Opportunities","Lost clicks¹"]
          .map(text => el("th","",text)))),domains)),
      el("h2","","Page opportunities"),
      el("div","scroll",table),
      note("¹ Estimated upside only. For each page, multiply impressions by expected CTR at the nearest whole position, round and subtract clicks. Negative gaps count as zero. Uncovered positions are excluded."),
      el("details","",el("summary","","Position CTR curve · " + (data.searchConsole.ctrCurve ? "imported" : "illustrative")),
        note(ctrCurve.map((v,i) => (i+1) + " · " + pct(v)).join("   /   "))));
    root.replaceChildren(sheet);
    if (!rows.length) sheet.append(note("No pages in this selection."));

    function edit(page, button) {
      const draft = state.drafts.get(page.id) ?? {
        title: page.query ? page.query + " | " + page.domain : page.title,
        description: page.description, targetKeyword:page.query, followUp: shift(new Date().toISOString().slice(0,10),28),
        approved: false
      };
      state.drafts.set(page.id,draft);
      const form = el("div","sheet",el("h2","",page.id),
        note("Current title · " + (page.title || "Unknown")),
        note("Current description · " + (page.description || "Unknown")),
        note("Query · " + (page.query || "Unavailable") + ". Verify wording against the page before approval."));
      for (const [field,label] of [["title","Proposed title"],["description","Proposed description"],["targetKeyword","Target keyword for Futr.Work"],["followUp","Follow-up date"]]) {
        const input = el(field === "description" ? "textarea" : "input","");
        if (field === "followUp") input.type = "date";
        input.value = draft[field];
        input.disabled = draft.approved;
        input.oninput = () => { draft[field] = input.value; };
        form.append(el("label","",label,input));
      }
      const message = note("Approval is local. No page will be changed or follow-up scheduled.");
      message.setAttribute("role","status");
      const buttons = el("div","row",action(draft.approved ? "Undo approval" : "Approve proposal",() => {
        if (!draft.approved && (!draft.title.trim() || !draft.description.trim() || !draft.followUp ||
            (draft.title.trim() === page.title.trim() && draft.description.trim() === page.description.trim()))) {
          message.textContent = "Change the metadata and supply a title, description and follow-up date.";
          return;
        }
        draft.approved = !draft.approved;
        button.textContent = draft.approved ? "Approved" : "Review";
        edit(page,button);
      }));
      if (draft.approved) buttons.append(action("Export brief",() => {
        const payload = {schema:"orrery.metadata.v1", demo:data===globalThis.demoOpportunities, page, proposal: draft, from, through, ctrCurve, site: data.site,
          measurement: "Compare clicks, CTR and position across equivalent 28-day windows after release."};
        const link = el("a","");
        link.href = URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:"application/json"}));
        link.download = "search-change.json";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href),1000);
      }));
      if (draft.approved && draft.targetKeyword.trim()) buttons.append(action("Download Futr.Work request",()=>{
        const request = {name:"optimize_metadata",arguments:{
          title:draft.title, description:draft.description, targetKeyword:draft.targetKeyword.trim(),
          url:"https://"+page.id
        }};
        const link = el("a","");
        link.href = URL.createObjectURL(new Blob([JSON.stringify(request,null,2)],{type:"application/json"}));
        link.download = (data===globalThis.demoOpportunities?"demo-":"")+"futr-metadata.json";
        link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      }));
      buttons.append(action("Close",() => form.remove()));
      form.append(buttons,message);
      root.replaceChildren(sheet,form);
      form.scrollIntoView({block:"nearest"});
    }

    for (const page of rows) {
      const button = action(state.drafts.get(page.id)?.approved ? "Approved" : "Review",() => edit(page,button));
      const row = el("tr","",el("td","wrap",page.id),
        ...[trend(page.clicks,page.previous?.clicks),trend(page.impressions,page.previous?.impressions),
          trend(page.ctr,page.previous?.ctr,pct),trend(page.position,page.previous?.position,pos),
          pct(page.expected),count(page.lost)].map(value => el("td","",value)),
        el("td","",button));
      body.append(row);
    }
  }

  globalThis.SearchOpportunities = Object.freeze({rankCurve: defaultCurve, sample, analyze, render});
})();
