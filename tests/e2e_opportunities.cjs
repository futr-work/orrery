// Local fixture routing keeps the test offline even when the browser is online.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH ||
  "/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
(async()=>{
  const browser=await chromium.launch({channel:"chrome"});
  try {
    const tab=await browser.newPage();
    const errors=[];
    tab.on("pageerror",e=>errors.push(e.message));
    tab.setDefaultTimeout(4000);
    await tab.route("**/*",route=>{
      const url=new URL(route.request().url());
      if(url.origin!=="https://local.test" || !/^\/[\w.-]+$/.test(url.pathname)) {
        errors.push(url.origin);return route.abort();
      }
      return route.fulfill({path:path.resolve(__dirname,"../public",url.pathname.slice(1))});
    });
    await tab.goto("https://local.test/opportunities.html");
    const click=name=>tab.getByRole("button",{name,exact:true}).first().click();
    const download=async name=>{
      const [file]=await Promise.all([tab.waitForEvent("download"),click(name)]);
      return JSON.parse(fs.readFileSync(await file.path(),"utf8"));
    };
    for(const width of [1280,390]){
      await tab.setViewportSize({width,height:840});
      for(const view of ["overview","keywords","competitors","gaps","backlinks","search","funnel","sessions","friction","suggestions"]){
        await tab.locator('[data-view="'+view+'"]').click();
        assert.ok((await tab.locator("#view").innerText()).trim().length>24,view);
        assert.ok(await tab.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),view);
        if(process.env.ORRERY_E2E_ARTIFACT_DIR && ["overview","search","friction"].includes(view))
          await tab.screenshot({path:path.join(process.env.ORRERY_E2E_ARTIFACT_DIR,view+width+".png")});
      }
    }
    await click("Keywords");
    const payload=await download("Export SEO evidence");
    assert.equal(payload.report.rows.length,11);
    assert.ok(!JSON.stringify(payload).includes("visit-"));
    await click("Search Console");
    await click("Review");
    await tab.getByLabel("Proposed description").fill("Compare research methods and tools for your next project.");
    await click("Approve proposal");
    assert.equal((await download("Download Futr.Work request")).name,"optimize_metadata");
    assert.equal((await download("Export brief")).proposal.approved,true);
    await click("Undo approval");
    assert.equal(await tab.getByText("Download Futr.Work request").count(),0);
    const input=tab.locator("#file");
    await input.setInputFiles({name:"sites.json",mimeType:"application/json",
      buffer:Buffer.from(JSON.stringify({site:"Site",backlinks:[{from:"https://example.org/a",to:"/",status:"new"}]}))});
    await tab.getByText("https://example.org/a").waitFor();
    assert.deepEqual(errors,[]);
    console.log("Passed all ten views, two sizes, evidence, approvals, download and backlink-only import");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
