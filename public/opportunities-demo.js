// Fictional, reproducible rehearsal. No visitor or customer data.
(() => {
  const steps = ["landing", "guide", "compare", "cta", "form", "submit", "lead"];
  const sessions = Array.from({length: 120}, (_, i) => {
    const events = [];
    const depth = [7, 5, 4, 3, 2, 2, 2, 1, 5, 4, 2, 1][i % 12];
    for (const [index, type] of steps.slice(0, depth).entries()) {
      if (["guide","form"].includes(type)) events.push({type:"page",page:type,t:index*8000});
      events.push({type, t: index * 8000, page: type});
    }
    const page = events.at(-1).page;
    const t = events.at(-1).t + 1800;
    if (depth === 5 || i % 12 === 4) {
      const element = depth === 5 ? "request-demo" : "next-guide";
      for (const delay of (i % 12 === 1 ? [0, 200, 460] : [0])) {
        events.push({type: "click", page, element, t: t + delay});
      }
      events.push({type: "back", page, t: t + 3600});
    } else if (i % 12 === 5) events.push({type: "back", page, t});
    return {id: "visit-" + (i + 1), consent: true, complete: i % 29 !== 0,
      startedAt: new Date(Date.UTC(2026, 11, 17, 0, 80 * i)).toISOString(),
      market: i % 5 < 3 ? "US" : "DK", device: i % 7 < 4 ? "mobile" : "desktop", events};
  });
  const keywords = [
    ["market analysis tools", 4, 7, 2400, 2, 11, "/tools"],
    ["competitor research", 12, 16, 8100, 3, 6, "/research"],
    ["survey questions", 8, 4, 4400, 12, 2, "/surveys"],
    ["how to size a market", 2, 2, 1600, 8, 5, "/guides/sizing"],
    ["industry outlook", 0, 18, 3600, 6, 1, null],
    ["research report template", 0, 0, 2900, 9, 4, null],
    ["customer interviews", 17, 22, 1900, 3, 12, "/interviews"],
    ["brand perception", 6, 10, 1700, 5, 8, "/brand"],
    ["market segmentation", 9, 15, 5400, 14, 3, "/guides/segments"],
    ["survey sample size", 1, 3, 1300, 4, 7, "/calculator"],
    ["survey tools", 11, 13, 2300, 2, 3, "/tools"]
  ].map(([query,position,previous,volume,a,b,path],i)=>({
    query,position,previous,volume,path,market:i%4===3?"GB":"US",device:i%3?"desktop":"mobile",
    competitors:{"atlas.example":a,"fieldwork.example":b}
  }));
  const searchConsole = {through:"2026-12-23",pages:[
    {domain:"northwind.example",path:"/tools",title:"Research tools",query:"market analysis tools",clicks:144,impressions:6400,position:4.4,previous:{clicks:121,impressions:6200,position:6}},
    {domain:"northwind.example",path:"/guides/sizing",title:"Market sizing",query:"how to size a market",clicks:260,impressions:2500,position:2.1,previous:{clicks:282,impressions:2400,position:2.4}},
    {domain:"journal.example",path:"/reports",title:"Field reports",query:"research reports",clicks:88,impressions:1200,position:3.2}
  ]};
  const backlinks = [
    {from:"https://library.example/reading",to:"/tools",anchor:"market tools",status:"new"},
    {from:"https://lab.example/research",to:"/tools",anchor:"research toolkit",status:"active"},
    {from:"https://library.example/statistics",to:"/calculator",anchor:"sample size",status:"active"},
    {from:"https://roundup.example/sources",to:"/research",anchor:"research",status:"lost"}
  ];
  globalThis.demoOpportunities = {site:"Northwind Research",stages:steps,sessions,keywords,backlinks,searchConsole};
})();
