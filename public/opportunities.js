(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const tabs = [...document.querySelectorAll("nav button")];
  const view = byId("view");
  const filters = byId("filters");
  const demo = globalThis.demoOpportunities;
  const stageLabels = {landing:"Landing", product:"Product", add:"Added to cart", cart:"Cart",
    checkout:"Checkout", payment:"Payment", purchase:"Purchase"};
  let source, baseline, analysis, ranked, page, timer;
  let market = "", device = "", brand = "", watch = null;
  const decisions = new Map();
  const shortlist = new Set();

  // Dynamic text, including product labels and event identifiers, never becomes HTML.
  function el(tag, ...children) {
    const node = document.createElement(tag);
    node.append(...children);
    return node;
  }
  function styled(tag, cls, ...children) {
    const node = el(tag, ...children);
    node.className = cls;
    return node;
  }
  const row = (...items) => styled("div", "row", ...items);
  const note = text => styled("p", "note", text);
  const panel = (...items) => styled("div", "sheet", ...items);
  const stat = (label,value) => el("div", el("small",label),el("strong",value));
  const summary = (...items) => styled("div","summary",...items);
  const pct = (n,d) => d ? (100*n/d).toFixed(1) + "%" : "—";
  function action(label,run,primary=false) {
    const btn = styled("button",primary ? "button button-primary" : "button button-secondary",label);
    btn.onclick = run;
    return btn;
  }
  function filter(label, values, current, change) {
    const field = el("select", new Option("All " + label,""));
    field.setAttribute("aria-label",label);
    for (const item of [...new Set(values)].sort()) field.add(new Option(item,item));
    field.value = current;
    field.onchange = () => { change(field.value); watch = null; render(); };
    filters.append(field);
  }
  function table(headers,rows) {
    const body = el("tbody");
    const result = el("table",el("thead",el("tr", ...headers.map(h=>el("th",h)))),body);
    for (const cells of rows) body.append(el("tr",...cells.map(cell => el("td",cell))));
    return styled("div","scroll",result);
  }
  function download(name,payload) {
    const link = el("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:"application/json"}));
    link.download = name + ".json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href),1000);
  }
  function go(destination, ids=null) {
    page = destination;
    watch = ids;
    render();
    byId("title").focus();
  }
  function funnel() {
    const {eligible,funnel:f,friction} = analysis;
    const affected = new Set(friction.flatMap(item => item.sessionIds));
    const stages = source.stages ?? Object.keys(f);
    const first = stages[0], last = stages.at(-1);
    const labelFor = key => Object.hasOwn(stageLabels,key) ? stageLabels[key] :
      key.replace(/[-_]+/g," ").replace(/^./,letter=>letter.toUpperCase());
    const sheet = panel(summary(stat("Eligible sessions",eligible.length),stat(labelFor(last),f[last]),
      stat(labelFor(first)+" → "+labelFor(last),pct(f[last],f[first]))), el("h2","Ordered sessions"));
    let previous = null;
    for (const key of stages) {
      const label = labelFor(key);
      const meter = el("meter");
      meter.max = f[first] || 1;
      meter.value = f[key];
      meter.setAttribute("aria-label",label + " sessions");
      const lost = previous === null ? "Starting point" : previous ? pct(previous-f[key],previous)+" lost" : "—";
      sheet.append(styled("div","stage",el("b",label),meter,el("span",f[key]),el("small",lost)));
      previous = f[key];
    }
    sheet.append(note("Each step requires the preceding steps in order. Loss is relative to the previous step. Each session counts once per stage."),
      row(action("Review friction in "+affected.size+" sessions",()=>go("friction"),true),
          action("Browse sessions",()=>go("sessions"))));
    view.append(sheet);
  }

  function player(session) {
    clearInterval(timer);
    const list = el("ol");
    list.id = "timeline";
    session.events.forEach(event => list.append(el("li",
      (event.t/1000).toFixed(2)+"s · "+[event.type,event.page,event.element].filter(Boolean).join(" · "))));
    let pos = 0;
    const play = action("Play", () => {
      if (play.textContent === "Pause") return pause();
      if (pos === list.children.length - 1) select(0);
      play.textContent = "Pause";
      timer = setInterval(() => {
        if (pos+1 < list.children.length) select(pos+1);
        if (pos+1 >= list.children.length) pause();
      }, 750);
    },true);
    function pause() { clearInterval(timer); play.textContent = "Play"; }
    function select(index) {
      list.children[pos].removeAttribute("aria-current");
      pos = index;
      list.children[pos].setAttribute("aria-current","step");
      list.children[pos].scrollIntoView({block:"nearest"});
    }
    const controls = row(play, action("Previous",()=>{pause(); select(Math.max(0,pos-1));}),
      action("Next",()=>{pause(); select(Math.min(pos+1,list.children.length-1));}));
    byId("player").replaceChildren(panel(el("h2","Timeline · "+session.id),
      note("Sanitized events played at a fixed pace. Times are relative to session start."),controls,list));
    list.children[0].setAttribute("aria-current","step");
    play.focus();
  }
  function paginate(items,fields,build) {
    let start = 0;
    const holder = el("div");
    function update() {
      const prev = action("Previous",()=>{start-=25; update();});
      const next = action("Next",()=>{start+=25; update();});
      prev.disabled = start === 0;
      next.disabled = start+25 >= items.length;
      holder.replaceChildren(table(fields,items.slice(start,start+25).map(build)));
      if (items.length>25) holder.append(row(prev,el("small",(start+1)+"–"+Math.min(start+25,items.length)+" of "+items.length),next));
    }
    update();
    return holder;
  }
  function sessions() {
    const holder = el("div");
    holder.id = "player";
    view.append(holder);
    const subset = watch ? analysis.eligible.filter(s=>watch.includes(s.id)) : analysis.eligible;
    if (watch) view.append(row(el("b",subset.length+" affected sessions"),action("Show all sessions",()=>go("sessions"))));
    view.append(panel(paginate(subset,["Session","Start (UTC)","Market","Device","Events","Timeline"],s=>
      [s.id,new Date(s.startedAt).toISOString().slice(0,19).replace("T"," "),s.market,s.device,
       s.events.length,action("View timeline",()=>player(s))])));
  }
  function friction() {
    const groups = analysis.friction;
    if (!groups.length) return view.append(panel("No friction detected for these sessions."));
    view.append(panel(el("h2","Interaction signals"),
      note("Repeated clicks, clicks without a response and quick returns are leads for investigation. One session can show multiple signals."),
      paginate(groups,["Signal","Page","Element","Events","Sessions"],group =>
        [group.kind,group.page || "—",group.element || "—",group.count,
         action("View "+group.sessionIds.length,()=>go("sessions",group.sessionIds))])),
      row(action("Review suggestions",()=>go("suggestions"),true)));
  }

  function suggestions() {
    const ai = el("div");
    ai.id = "ai-review";
    view.append(note("These rule-based suggestions need review. Approval creates a local brief and does not change your site."),ai);
    globalThis.renderReview?.(ai,analysis);
    if (!analysis.suggestions.length) view.append(panel("No changes suggested for this selection."));
    for (const item of analysis.suggestions) {
      const key = JSON.stringify([market,device,item]);
      const status = decisions.get(key);
      function decide(value) { decisions.set(key,value); render(); }
      const controls = row(styled("span","decision",status || "Pending"));
      if (status === "Approved") controls.append(action("Download brief",()=>download("orrery-brief",{
        site:source.site,demo:source===demo,market,device,eligibleSessions:analysis.eligible.length,
        suggestion:item,decision:status
      }),true));
      if (status) controls.append(action("Reopen",()=>{decisions.delete(key); render();}));
      else controls.append(action("Approve",()=>decide("Approved"),true),action("Dismiss",()=>decide("Dismissed")));
      view.append(panel(el("h2",item.title),note(item.evidence),el("p",item.change),
        el("p",el("b","Measure "),item.measure),controls));
    }
  }
  function assortment() {
    filter("brands",ranked.map(item=>item.brand),brand,value=>brand=value);
    const items = ranked.filter(item=>!brand || item.brand===brand);
    if (!items.length) return view.append(panel("Import products with unstocked variants and market weights to rank opportunities."));
    const save = action("Export shortlist",()=>download("orrery-shortlist",{
      site:source.site,demo:source===demo,markets:source.markets,models:[...shortlist]
    }),true);
    function update() {
      save.textContent = "Export shortlist ("+shortlist.size+")";
      save.disabled = !shortlist.size;
    }
    update();
    const list = paginate(items,["Score / 100","Model","Weighted searches","Margin","Shortlist"],item=>{
      const button = action(shortlist.has(item) ? "Remove" : "Add",()=>{
        if (shortlist.has(item)) shortlist.delete(item);
        else shortlist.add(item);
        button.textContent = shortlist.has(item) ? "Remove" : "Add";
        update();
      });
      const evidence = el("details",el("summary","Evidence"),
        el("p","Missing variants · "+item.variants.join(", ")),
        el("p","Stocked variants · "+item.stockedCount),
        el("p","Search volume · "+Object.entries(item.search).map(([k,v])=>k+" "+(v??"unknown")).join(", ")),
        el("p","Points · "+Object.entries(item.breakdown).map(([key,value])=>key+" "+value+"/"+Assortment.limits[key]).join(" · ")),
        ...item.warnings.map(note));
      return [el("strong",item.score),el("div",el("strong",item.model),note(item.brand),evidence),
        item.demand,item.margin===null ? "Unknown" : item.margin+"%",button];
    });
    view.append(panel(row(el("h2",items.length+" models with missing variants"),save),
      note("Market weights · "+Object.entries(source.markets).map(([k,v])=>k+" "+v).join(" · ")),
      note("Scores prioritize review. Missing search data earns no points for that market. Margin shows the lowest known rate only when all variants have costs."),
      list));
  }

  function render() {
    clearInterval(timer);
    for (const tab of tabs) {
      const active = tab.dataset.view === page;
      tab.setAttribute("aria-current", active ? "page" : "false");
      if (active) {
        byId("title").textContent = tab.textContent;
        document.title = tab.textContent + " · Orrery";
        if (tab.parentElement.scrollWidth > tab.parentElement.clientWidth) {
          tab.parentElement.scrollLeft = tab.offsetLeft - 8;
        }
      }
    }
    filters.replaceChildren();
    view.replaceChildren();
    if (page === "assortment") return assortment();
    if (page === "search") return SearchOpportunities.render(view,source);
    if (["overview","keywords","competitors","gaps","backlinks"].includes(page)) {
      if (!source.keywords?.length && !(page==="backlinks" && source.backlinks?.length)) return view.append(panel("Import a keyword dataset to explore search visibility, competitors and content gaps."));
      filters.append(action("Export SEO evidence",()=>download("orrery-seo",{
        schema:"orrery.seo.v1",site:source.site,demo:source===demo,scope:"All imported SEO observations",
        through:source.searchConsole?.through??null,report:Explorer.analyze(source),
        search:source.searchConsole ? SearchOpportunities.analyze(source) : null
      })));
      return Explorer.render(view,source,page);
    }
    filter("markets",baseline.eligible.map(s=>s.market),market,value=>market=value);
    filter("devices",baseline.eligible.map(s=>s.device),device,value=>device=value);
    analysis = market || device ? Journey.analyze(baseline.eligible.filter(s=>
      (!market || market===s.market) && (!device || device===s.device)),source.stages) : baseline;
    if (analysis.eligible.length) ({funnel,sessions,friction,suggestions})[page]();
    else view.append(panel("No eligible sessions. Clear filters or import complete, consented visits."));
    view.append(note(analysis.eligible.length+" sessions in this selection · "+baseline.excluded+
      " excluded across the dataset for consent, completeness, duplicate IDs or invalid events."));
  }

  function load(data) {
    if (typeof data?.site!=="string" || !data.site.trim() ||
        ![data.sessions,data.products,data.keywords,data.backlinks,data.searchConsole?.pages].some(Array.isArray)) {
      throw new TypeError("Include a site and at least one data array.");
    }
    if (data.keywords !== undefined && !Array.isArray(data.keywords)) throw new TypeError("Expected a keywords array.");
    if (data.keywords !== undefined || data.backlinks !== undefined) Explorer.analyze(data);
    if (data.searchConsole) SearchOpportunities.analyze(data);
    const valid = Journey.analyze(data.sessions ?? [],data.stages);
    const models = Assortment.rank(data.products ?? [],data.markets);
    baseline = valid;
    ranked = models;
    source = data;
    device = market = brand = "";
    watch = null;
    shortlist.clear();
    decisions.clear();
    byId("error").textContent = "";
    byId("mode").textContent = data===demo ? "Demo data" : "Local import";
    byId("mode").classList.toggle("demo",data===demo);
    byId("reset").hidden = data===demo;
    byId("site").textContent = data.site;
    document.querySelector('[data-view="assortment"]').hidden = !data.products?.length;
    page = data.keywords?.length ? "overview" : data.searchConsole?.pages?.length ? "search" :
      data.backlinks?.length ? "backlinks" : data.sessions?.length ? "funnel" : data.products?.length ? "assortment" :
      data.searchConsole ? "search" : data.sessions ? "funnel" : "overview";
    render();
  }

  tabs.forEach(tab=>tab.onclick=()=>go(tab.dataset.view));
  byId("sample").onclick = ()=>download("orrery-sample",demo);
  byId("reset").onclick = ()=>load(demo);
  byId("import").onclick = ()=>byId("file").click();
  byId("file").onchange = async event=>{
    const file = event.target.files[0];
    if (!file) return;
    event.target.value = "";
    try {
      if (file.size>16*1024*1024) throw new TypeError("Choose a file under 16 MB.");
      load(JSON.parse(await file.text()));
    } catch (error) {
      byId("error").textContent = error instanceof TypeError ? error.message : "Invalid JSON. Use the sample format.";
    }
  };
  load(demo);
})();
