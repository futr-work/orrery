// Pure report functions are also usable by offline Node consumers.
(() => {
  "use strict";
  const validName = x => typeof x === "string" && x.trim() && x.length <= 400;
  const rank = n => Number.isFinite(n) && n >= 0 && n <= 1000000;
  const top = n => n > 0 && n <= 10;
  const fmt = n => n == null ? "—" : n.toLocaleString("en-US", {maximumFractionDigits:2});
  const pos = n => n === 0 ? "Outside range" : fmt(n);
  function analyze(data) {
    const {keywords = [], backlinks = []} = data;
    if (!Array.isArray(keywords) || !Array.isArray(backlinks)) throw TypeError("Use arrays for keywords and backlinks.");
    const keys = new Set(), rivals = new Map();
    const rows = keywords.map(k => {
      if (!validName(k?.query) || !rank(k.position) || (k.previous != null && !rank(k.previous)) ||
          [k.market,k.device,k.path].some(v=>v!=null && !validName(v)) ||
          [k.volume,k.clicks,k.impressions].some(v=>v!=null && (!Number.isSafeInteger(v)||v<0)) ||
          (k.competitors!=null && (typeof k.competitors !== "object" || Array.isArray(k.competitors))))
        throw TypeError("Invalid keyword, dimensions, rank or volume.");
      const key = JSON.stringify([k.query.trim().toLowerCase(),k.market??"All",k.device??"All"]);
      if (keys.has(key)) throw TypeError("Duplicate keyword in this market and device.");
      keys.add(key);
      const peers = Object.entries(k.competitors ?? {});
      for (const [host,place] of peers) {
        if (!validName(host) || !rank(place)) throw TypeError("Invalid competitor rank.");
        if (!rivals.has(host)) rivals.set(host,{host,observed:0,shared:0,wins:0,gaps:0,top10:0});
        const r = rivals.get(host);
        r.observed++;
        if (place && k.position) r.shared++;
        if (place && (!k.position || place < k.position)) r.wins++;
        if (top(place)) { r.top10++; if (!top(k.position)) r.gaps++; }
      }
      const delta = k.previous && k.position ? k.previous-k.position : null;
      const leader = peers.filter(([,p])=>p>0).sort((a,b)=>a[1]-b[1])[0];
      return {query:k.query,market:k.market??"All",device:k.device??"All",path:k.path,
        position:k.position,previous:k.previous,volume:k.volume,clicks:k.clicks,impressions:k.impressions,
        delta,leader,competitors:Object.fromEntries(peers),gap:!!leader && top(leader[1]) && !top(k.position)};
    });
    const links = backlinks.map(link=>{
      if (!validName(link?.from) || !validName(link.to) || !["new","active","lost"].includes(link.status) ||
          (link.anchor!=null && !validName(link.anchor))) throw TypeError("Invalid backlink record.");
      const url = new URL(link.from);
      if (!["https:","http:"].includes(url.protocol) || url.username || url.password || url.search || url.hash)
        throw TypeError("Use public referring URLs without credentials, queries or fragments.");
      return {host:url.hostname,from:link.from,to:link.to,anchor:link.anchor,status:link.status};
    });
    const live = links.filter(l=>l.status!=="lost");
    return {rows, links, live:live.length, referring:new Set(live.map(l=>l.host)).size,
      competitors:[...rivals.values()].sort((a,b)=>b.gaps-a.gaps || b.wins-a.wins),
      gaps:rows.filter(k=>k.gap).sort((a,b)=>(b.volume??-1)-(a.volume??-1)),
      top10:rows.filter(k=>top(k.position)).length};
  }

  function render(root,data,page) {
    const el = (tag, text, cls) => {
      const n = document.createElement(tag);
      if (text!=null) n.textContent=text;
      if (cls) n.className=cls;
      return n;
    };
    const report = analyze(data);
    const panel = el("section",null,"sheet");
    const controls = el("div",null,"row"), result = el("div",null,"sheet");
    const search = el("input");
    search.type="search";
    search.placeholder=page==="backlinks"?"Filter links":"Filter keywords";
    search.setAttribute("aria-label",search.placeholder);
    controls.append(search);
    panel.append(controls);
    root.append(panel,result);
    function select(label,values) {
      const node=el("select");
      node.setAttribute("aria-label",label);
      node.add(new Option("All "+label,""));
      for(const v of new Set(values)) node.add(new Option(v,v));
      if(node.options.length>1) controls.append(node);
      node.onchange=()=>draw();
      return node;
    }
    const isLinks=page==="backlinks";
    const market=select(isLinks?"statuses":"markets",isLinks?report.links.map(l=>l.status):report.rows.map(k=>k.market));
    const device=select("devices",isLinks?[]:report.rows.map(k=>k.device));
    const summary = (...values)=>{
      const group=el("div",null,"summary");
      for (const [label,value] of values) {
        const box=el("div");
        box.append(el("small",label),el("strong",fmt(value)));
        group.append(box);
      }
      result.append(group);
    };
    function table(headers,rows) {
      const wrapper=el("div",null,"scroll"), t=el("table"), head=t.createTHead().insertRow();
      headers.forEach(h=>head.append(el("th",h)));
      const body=t.createTBody();
      let offset=0;
      const more=el("button","Show more","button button-secondary");
      function add() {
        for (const values of rows.slice(offset,offset+100)){
          const tr=body.insertRow();
          for (const v of values) tr.insertCell().textContent=v??"—";
        }
        offset+=100;
        more.hidden=offset>=rows.length;
      }
      more.onclick=add;
      add();
      wrapper.append(t);
      result.append(wrapper,more);
    }
    function draw() {
      result.replaceChildren();
      const q=search.value.trim().toLowerCase();
      if(isLinks) {
        const links=report.links.filter(l=>(!market.value||l.status===market.value) &&
          [l.from,l.to,l.anchor].join(" ").toLowerCase().includes(q));
        const live=links.filter(l=>l.status!=="lost");
        summary(["Active links",live.length],["Referring hosts",new Set(live.map(l=>l.host)).size],["Lost",links.length-live.length]);
        result.append(el("p","Status comes from the import. No domains were crawled.","note"));
        if (!links.length) return result.append(el("p","No matching backlink records in this import."));
        return table(["Source","Target","Anchor","Status"],links.map(l=>[l.from,l.to,l.anchor,l.status]));
      }
      const filtered=(data.keywords??[]).filter(k=>k.query.toLowerCase().includes(q) &&
        (!market.value||market.value===(k.market??"All")) && (!device.value||device.value===(k.device??"All")));
      const a=analyze({keywords:filtered});
      summary(["Tracked searches",a.rows.length],["Top 10",a.top10],["Content gaps",a.competitors.length?a.gaps.length:null]);
      if(!a.rows.length) return result.append(el("p","No matching keywords."));
      if(page==="competitors" || page==="gaps"){
        result.append(el("p","A gap means a competitor ranks in the top 10 and your site is outside it. Only supplied observations count.","note"));
        if (!a.competitors.length) return result.append(el("p","Add competitor positions to your keyword data to compare coverage."));
        if(page==="competitors") return table(["Competitor","Compared","Both ranked","Ahead of you","Top 10","Gaps"],
          a.competitors.map(r=>[r.host,r.observed,r.shared,r.wins,r.top10,r.gaps]));
      }
      if(page==="overview"){
        const bars=el("div",null,"summary");
        for(const [label,min,max] of [["1–3",0,3],["4–10",3,10],["11–20",10,20],["21–50",20,50],["51+",50,Infinity],["Outside range",-1,0]]){
          const n=a.rows.filter(k=>k.position>min&&k.position<=max).length;
          const box=el("div"),meter=el("meter");
          meter.max=a.rows.length; meter.value=n; meter.style.width="100%";
          meter.setAttribute("aria-label","Positions "+label);
          box.append(el("b",label+" · "+n),meter); bars.append(box);
        }
        result.append(el("h2","Position distribution"),bars,el("h2","Largest position changes"));
      }
      let rows=page==="gaps"?a.gaps:a.rows;
      if(page==="overview") rows=rows.filter(k=>k.delta!==null&&k.delta!==0)
        .sort((a,b)=>Math.abs(b.delta)-Math.abs(a.delta)).slice(0,10);
      if(!rows.length) return result.append(el("p",page==="gaps"?"No gaps in this comparison.":"No changes between comparable numeric positions. See Keywords for all observations."));
      result.append(el("p","Positive movement means a better position. Volume is imported monthly demand. A dash means unavailable.","note"));
      table(["Keyword","Market","Device","Position","Previous","Change","Volume","Clicks","Impressions","Best competitor","Page"],
        rows.map(k=>[k.query,k.market,k.device,pos(k.position),pos(k.previous),
          k.delta!=null?(k.delta>0?"+":"")+fmt(k.delta):k.previous===0&&k.position?"New":k.previous&&k.position===0?"Lost":"—",
          fmt(k.volume),fmt(k.clicks),fmt(k.impressions),k.leader?k.leader.join(" · "):null,k.path]));
    }
    search.oninput=draw;
    draw();
  }
  globalThis.Explorer=Object.freeze({analyze,render});
})();
