// Run via @playwright/cli run-code --filename=frontend/scripts/release-check.js.
// Set the session viewport before running. No intercepted or mocked requests.
async page => {
  const root = "http://localhost:3000/";
  const { width, height } = page.viewportSize();
  const mobile = width <= 680;
  const report = { viewport: [width,height], modes:[], scenarios:[], links:[], httpErrors:[], consoleErrors:[], failures:[], aborted:[], responses:0 };
  const handlers = {
    console: msg => { if(msg.type()==="error")report.consoleErrors.push(msg.text()); },
    pageerror: err => report.consoleErrors.push(err.message),
    response: r => {report.responses++;if(r.status()>=400)report.httpErrors.push([r.status(),r.url()])},
    requestfailed: req => {
      const error=req.failure()?.errorText;
      const group=error==="net::ERR_ABORTED"?report.aborted:report.failures;
      group.push([error,req.url()]);
    },
  };
  for(const [k,fn] of Object.entries(handlers))page.on(k,fn);
  const button=name=>page.getByRole("button",{name,exact:true});
  const click=name=>button(name).click({timeout:7000});
  const visible=selector=>page.locator(selector).first().waitFor({state:"visible",timeout:8000});
  const assert=(check,what)=>{if(!check)throw new Error(what+" at "+page.url())};
  const checkUrl=async params=>{
    await page.waitForFunction(expected=>{
      const query=new URLSearchParams(window.location.search);
      return Object.entries(expected).every(([k,v])=>query.get(k)===v);
    },params,{timeout:6000});
  };
  const settle=async(ms=400)=>{
    await page.waitForTimeout(ms);
    await page.waitForLoadState("networkidle",{timeout:14000});
  };
  const shot=async name=>{
    await page.screenshot({path:"output/playwright/phase7-"+width+"-"+name+".png"});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"Viewport overflow");
    assert(!await page.locator(".cesium-widget-errorPanel, .notice[role=alert]").count(),"Globe or API failure");
  };
  const visit=async query=>{
    await page.goto(root+query,{waitUntil:"domcontentloaded"});
    await visible(".world canvas");
    await settle(query?2050:1300);
    report.links.push(page.url());
  };
  const modes=["Historical Discoveries","Discovery Timeline","AI Predictions","Geological Layers","Model Uncertainty","Blind Challenge","Similar Locations"];
  const ids=["discoveries","timeline","ai","geology","uncertainty","blind","similar"];
  const demo=[
    ["Blind Discovery: Tethyan Belt","tethyan",{mode:"blind",region:"tethyan_belt",model:"xgb_pu_unweighted"}],
    ["Predict Anywhere: High-Potential Andes","andes",{mode:"ai",h3:"84b22e5ffffffff"}],
    ["Geology Search: Unexplored Twins of Escondida","escondida",{mode:"similar",deposit:"usgs-copper-6fe57a263c576b3f",min_distance_km:"1500",only_unexplored:"true"}],
  ];
  async function checkDemo(id) {
    if(id==="tethyan"){
      await visible(".blind-protocol");
      assert(await page.getByRole("combobox",{name:"Blind Model"}).inputValue()==="xgb_pu_unweighted","Wrong blind model");
      assert((await page.locator(".blind-protocol").innerText()).includes("Tethyan Belt"),"Wrong holdout");
      assert(await button("Reveal Actual Discoveries").isVisible(),"Reveal unavailable");
      assert(!await page.locator(".discovery-list, .site-labels button").count(),"Blind spoiler");
    } else if(id==="andes"){
      await visible(".analysis-report");
      const text=await page.locator(".analysis-report").innerText();
      assert(text.includes("Unexplored Ground") && text.includes("98th") && text.includes("Exact TreeSHAP"),"Incorrect Andes analysis");
      assert(await page.locator(".effect-row").count()===6,"Incomplete SHAP");
    } else {
      await visible(".analog-match");
      assert((await page.locator(".analog-source").innerText()).includes("Escondida"),"Wrong source");
      assert(await button("> 1,500 km (Cross-Continental)").getAttribute("aria-pressed")==="true","Wrong distance");
      const rows=await page.locator(".analog-match").allInnerTexts();
      assert(rows.length===12 && rows.every(s=>s.includes("Unexplored Target")),"Wrong target filter");
    }
  }
  try {
    await visit("");
    await page.keyboard.press("/");
    assert(await page.getByRole("textbox",{name:"Search deposits or countries"}).evaluate(el=>el===document.activeElement),"Search not focused");
    await page.keyboard.press("Escape");
    await click("Analyze Region");
    await visible(".sketch-tools");
    await page.keyboard.press("Escape");
    await page.locator(".sketch-tools").waitFor({state:"hidden"});
    for(let i=0;i<modes.length;i++){
      const name=modes[i];
      await click(name);await checkUrl({mode:ids[i]});
      await settle(i>=5?2050:400);
      assert(await button(name).getAttribute("aria-pressed")==="true",name);
      if(i===1)assert(await page.getByRole("slider",{name:"Discovery year"}).isVisible(),"Timeline");
      if(i===5)await visible(".blind-protocol");
      if(i===6)await visible(".analog-match");
      report.modes.push(name);
      await shot(ids[i]);
    }
    await click("Map guide");
    await visible(".benchmark-grid");
    await shot("guide");
    await page.keyboard.press("Escape");
    await page.locator("dialog").waitFor({state:"hidden"});
    for(const [name,id,params] of demo){
      await click("Map guide");await visible(".benchmark-grid");await click(name);
      await checkUrl(params);await settle(2200);await checkDemo(id);
      await shot(id);
      report.scenarios.push(page.url());
      if(id==="andes"){
        await click("Copy link");
        await visible(".link-toast, .manual-link");
        report.copy=await page.locator(".link-toast").isVisible()?"Link copied":"Manual fallback";
        await shot("copy");
        await page.keyboard.press("Escape");
        await page.locator(".analysis-report").waitFor({state:"hidden",timeout:2500});
      }
    }
    for(const [,id,params] of demo){
      await visit("?"+new URLSearchParams(params));await checkUrl(params);
      await checkDemo(id);
    }
    await visit("?mode=discoveries&deposit=usgs-copper-6fe57a263c576b3f");
    await visible(".site-info");
    assert((await page.locator(".site-info").innerText()).includes("Escondida"),"Deposit link");
    await click("Find Similar Geology");
    await visible(".analog-match");await settle(2100);
    await checkUrl({mode:"similar",deposit:"usgs-copper-6fe57a263c576b3f"});
    await page.locator(".analog-compare").first().click();
    await visible(".comparison-drawer");await settle(2000);
    assert(await page.locator(".profile-axis").count()===6,"Missing comparison axes");
    await shot("comparison");
    const pair=page.url().split("?")[1];assert(pair.includes("compare="),"Pair link");
    await visit("?"+pair);await visible(".comparison-drawer");
    await page.keyboard.press("Escape");await visible(".similarity-drawer");
    await click("Historical Discoveries");await settle(2000);
    assert(!await page.locator(".orbit-key, .blind-drawer").count(),"Leaked layer");
    await shot("restored");
    assert(!report.httpErrors.length&&!report.consoleErrors.length&&!report.failures.length,JSON.stringify(report));
    return report;
  } finally {
    for(const [k,fn] of Object.entries(handlers))page.off(k,fn);
  }
}
