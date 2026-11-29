import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { button, designTurns, enter, newPart, requireTestDeployment, revision, save } from "./support";

async function send(page: Page, prompt: string) {
  const submitted = page.waitForResponse(response => response.request().method() === "POST" &&
    /\/api\/design\/threads\/[a-f0-9-]+\/turns$/.test(response.url()));
  await page.getByRole("textbox", { name: "设计要求" }).fill(prompt);
  await button(page, "发送").click();
  const result = await submitted;
  expect(result.status()).toBe(202);
  return result.json();
}

async function confirm(page: Page, number: number) {
  const turn = designTurns(page).last();
  const confirm = turn.getByRole("button", { name: "确认并保存" });
  await expect(confirm).toBeEnabled({ timeout: 85_000 });
  await confirm.click();
  await expect(turn.getByText("已保存 · 修订 " + number, { exact: true })).toBeVisible({ timeout: 25_000 });
}

async function bridgeConversation(page: Page, level: "G2" | "G3") {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(240_000);
  await enter(page);
  const first = await send(page, [
    "新建一个名为曲面过渡样件的零件项目。单位毫米。",
    "左侧工作线 leftline 从 (-10,0,0) 到 (0,0,0)，沿 Y 方向拉伸曲面 20，特征标识 leftsheet。",
    "右侧工作线 rightline 从 (10,0,3) 到 (20,0,3)，沿 Y 方向拉伸曲面 20，特征标识 rightsheet。",
    "只显示 leftsheet 和 rightsheet，等待我确认后保存。",
  ].join("\n"));
  await confirm(page, 1);
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const thread = await (await page.request.get("/api/design/threads/" + first.thread_id, { headers: auth })).json();
  const id = thread.project_id;
  const initial = await revision(page.request, id, 1);
  expect(initial.measurements.size).toEqual([30, 20, 3]);
  await button(page, "俯视").click();
  await button(page, "拾取边").click();
  const canvas = page.getByLabel("设计三维视口", { exact: true });
  await expect(canvas).toHaveAttribute("aria-busy", "false");
  const tangent = Math.tan(19 * Math.PI / 180);
  const chips=page.getByLabel("本轮参考几何").getByRole("button",{name:/^移除 边/});
  for (const [index,[x,z]] of [[-.04,0],[10.04,3]].entries()) {
    await button(page,"俯视").click();
    const {width,height}=(await canvas.boundingBox())!;
    const distance=Math.hypot(30,20,3)/2/Math.sin(Math.atan(tangent*Math.min(1,width/height)))*1.15;
    const pixels=height/(2*tangent*(distance+1.5-z));
    await canvas.click({position:{x:width/2+(x-5)*pixels,y:height/2}});
    await expect(chips).toHaveCount(index+1);
  }
  await expect(page.getByLabel("本轮参考几何").getByRole("button", { name: /^移除 边/ })).toHaveCount(2);
  const answer = await send(page, [
    `在这两条选中的边之间做一张桥接过渡面，特征名 transition，两端都达到 ${level}。`,
    `保留原来的两张支撑面可见，用实测检查 transition 与两张支撑面的 ${level}，曲率差容差 0.001 每毫米。`,
    ...(level === "G3" ? ["G3 曲率变化率差容差 0.0001 每平方毫米。"] : []),
    "让我确认保存，再交付 STEP。",
  ].join("\n"));
  expect(answer.thread_id).toBe(first.thread_id);
  expect(answer.context.part.selections).toMatchObject([{ kind: "edge", reference: { source: "leftsheet" } },
    { kind: "edge", reference: { source: "rightsheet" } }]);
  const turn = designTurns(page).last();
  const label = level === "G3" ? "G3 曲率变化率连续" : "G2 曲率连续";
  await expect(turn.locator(".conversation-check").filter({ hasText: label })).toHaveCount(2, { timeout: 85_000 });
  await confirm(page, 2);
  const bridge = await revision(page.request, id, 2);
  expect(bridge.document.features.at(-1)).toMatchObject({ kind: "surface_blend", first: { edge: { source: "leftsheet" } },
    second: { edge: { source: "rightsheet" } } });
  if (level === "G3") {
    expect(bridge.document.features.at(-1)).toMatchObject({ first: { continuity: "g3" }, second: { continuity: "g3" } });
  }
  expect(bridge.measurements.surface_area).toBeGreaterThan(600);
  const download = turn.getByRole("button", { name: "下载 STEP", exact: true });
  await expect(download).toBeVisible({ timeout: 12_000 });
  const pending = page.waitForEvent("download", { timeout: 35_000 });
  await download.click();
  const file = await pending;
  expect((await readFile((await file.path())!)).subarray(0, 13).toString()).toBe("ISO-10303-21;");
  await page.reload();
  await expect(designTurns(page)).toHaveCount(2);
  await expect(turn.locator(".conversation-check").filter({ hasText: label })).toHaveCount(2);
  await expect(turn.getByRole("button", { name: "下载 STEP", exact: true })).toBeVisible();
}

test("E42B uses one diagnosed rim in a real conversation, preserves the second opening, then delivers the closed duct",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated deployment with a real model");
  test.setTimeout(320_000);
  await enter(page);
  const id=await newPart(page,"E42B 两端开口的外壳 "+randomUUID().slice(0,8));
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  const initial=await request.post("/api/projects/"+id+"/revisions",{headers,data:{command_id:randomUUID(),base_revision:0,
    document:{features:[{id:"rim",kind:"curve",curve_type:"polyline",closed:true,points:[[0,0,0],[20,0,0],[20,15,0],[0,15,0]]},
      {id:"walls",kind:"surface_extrude",curve:"rim",axis:"Z",distance:10}],outputs:["walls"]}}});
  expect(initial.status(),await initial.text()).toBe(201);
  await page.reload();await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(id);await button(page,"设计对话").click();
  const start=await send(page,"只检查 walls 片体的壳内接缝和所有开边，显示每个开口的测量结果，暂时保持零件原样。");
  const diagnosis=designTurns(page).first();
  const reference=diagnosis.getByRole("button",{name:"引用开口 2",exact:true});
  await expect(reference).toBeVisible({timeout:90_000});await reference.click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("walls");
  const picked=await send(page,"只补上我刚引用的这个开口，按 G0 与原壳缝合，另一个开口保持敞开。只显示补好的壳，先让我确认。");
  expect(picked.thread_id).toBe(start.thread_id);
  const selected=picked.context.part.selections.find((s:{kind:string})=>s.kind==="edge");
  await confirm(page,2);
  const repaired=await revision(request,id,2);
  const cap=repaired.document.features.find((f:{kind:string})=>f.kind==="surface_cap");
  expect(cap.edge).toEqual(selected.reference);
  expect(repaired.document.outputs).toEqual([cap.id]);
  expect(repaired.measurements.surface_area).toBeCloseTo(1000,5);
  const check=await request.post("/api/projects/"+id+"/revisions/2/surface-continuity",{headers,data:{first:cap.id}});
  expect(check.ok(),await check.text()).toBe(true);
  const found=await check.json();expect(found.openings).toHaveLength(1);
  const z=found.open_boundaries[found.openings[0].seed_index].points[4][2];
  expect(Math.abs(z-selected.point_on_edge[2])).toBeCloseTo(10,5);
  await page.reload();
  await send(page,"那还剩几个？");
  const counted=designTurns(page).last();
  await expect(counted).toContainText("1 个闭环、4 条开边",{timeout:90_000});
  await send(page,"比较修补前后的开口数。");
  const compared=designTurns(page).last();
  const table=compared.getByRole("region",{name:"开口修订对比"});
  await expect(table).toBeVisible({timeout:90_000});
  await expect(table.getByRole("row").nth(1).getByRole("cell")).toHaveText(["2","8","0"]);
  await expect(table.getByRole("row").nth(2).getByRole("cell")).toHaveText(["1","4","0"]);
  await table.getByRole("button",{name:"修订 1 · walls"}).click();
  await expect(page.getByRole("heading",{name:/修订 1 · 引用回看/})).toBeVisible();
  await table.getByRole("button",{name:"修订 2 · "+cap.id}).click();
  await expect(page.getByRole("heading",{name:/修订 2 · 引用回看/})).toBeVisible();
  await button(page,"查看已保存模型").click();
  const remaining=compared.getByRole("button",{name:"引用开口 1",exact:true});
  await expect(remaining).toBeVisible();await remaining.click();
  await expect(page.getByLabel("本轮文档引用")).toContainText(cap.id);
  await send(page,"补上这个剩余开口，与壳缝合，再将闭壳封为实体。只显示最后的实体，确认后交付 STEP。");
  await confirm(page,3);
  const solid=await revision(request,id,3);
  expect(solid.measurements.solid_count).toBe(1);expect(solid.measurements.volume).toBeCloseTo(3000,5);
  const pending=page.waitForEvent("download");
  await designTurns(page).last().getByRole("button",{name:"下载 STEP",exact:true}).click();
  const file=await pending;
  expect((await readFile((await file.path())!)).toString().match(/ADVANCED_FACE\(/g)).toHaveLength(6);
  await page.reload();await expect(designTurns(page)).toHaveCount(5);
  await send(page,"还剩几个？");
  await expect(designTurns(page).last()).toContainText("0 个闭环、0 条开边",{timeout:90_000});
  await send(page,"修订 1 当时呢？");
  const historical=designTurns(page).last();
  await expect(historical).toContainText("2 个闭环、8 条开边",{timeout:90_000});
  await historical.getByRole("button",{name:"回看 walls · 修订 1",exact:true}).click();
  await expect(page.getByRole("heading",{name:/修订 1 · 引用回看/})).toBeVisible();
  await send(page,"现在还有几个？");
  await expect(designTurns(page).last()).toContainText("修订 3",{timeout:90_000});
  await expect(designTurns(page).last()).toContainText("0 个闭环、0 条开边");
  expect((await revision(request,id,3)).measurements.volume).toBeCloseTo(3000,5);
});

test("E42G keeps inspection history with its part when two open shells share a feature name",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model");
  test.setTimeout(200_000);
  await enter(page);
  const host=await newPart(page,"母件双开口 "+randomUUID().slice(0,8));
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  const part=await request.post("/api/projects/"+host+"/parts",{headers,data:{id:randomUUID(),name:"带底子件"}});
  expect(part.status(),await part.text()).toBe(201);
  const child=(await part.json()).id;
  const rim={kind:"curve",id:"rim",closed:true,points:[[0,0,0],[20,0,0],[20,15,0],[0,15,0]]};
  for(const [id,name] of [[host,"walls"],[child,"original"]]){
    const sheet=await request.post("/api/projects/"+id+"/revisions",{headers,data:{command_id:randomUUID(),base_revision:0,
      document:{features:[rim,{kind:"surface_extrude",id:name,curve:"rim",axis:"Z",distance:10}],outputs:[name]}}});
    expect(sheet.status(),await sheet.text()).toBe(201);
  }
  const childPath="/api/projects/"+child;
  const diagnosed=await request.post(childPath+"/revisions/1/surface-continuity",{headers,data:{first:"original"}});
  expect(diagnosed.ok()).toBe(true);
  const lower=(await diagnosed.json()).openings[0].edge;
  const doc=(await revision(request,child,1)).document;
  const capped=await request.post(childPath+"/revisions",{headers,data:{command_id:randomUUID(),base_revision:1,
    document:{...doc,features:[...doc.features,{kind:"surface_cap",id:"walls",edge:lower}],outputs:["walls"]}}});
  expect(capped.status(),await capped.text()).toBe(201);
  await page.reload();await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(host);await button(page,"设计对话").click();
  await send(page,"只检查当前零件的 walls 曲面开口，列出自由边。");
  await expect(designTurns(page).last()).toContainText("2 个闭环、8 条开边",{timeout:90_000});
  const docs=page.locator("details").filter({has:page.getByLabel("参考文档",{exact:true})});
  await docs.locator("summary").click();
  await page.getByLabel("参考文档",{exact:true}).selectOption("part/"+child);
  await expect(page.getByRole("heading",{name:"带底子件 · 修订 2"})).toBeVisible();
  const other=await send(page,"还有几个？");
  expect(other.context.part.project_id).toBe(child);
  await expect(designTurns(page).last()).toContainText("请指定这次要检查的文档和片体",{timeout:45_000});
  expect(await designTurns(page).last().getByRole("button",{name:/引用开口/}).count()).toEqual(0);
  await send(page,"只检查带底子件的 walls 曲面，测量开口。");
  await expect(designTurns(page).last()).toContainText("1 个闭环、4 条开边",{timeout:90_000});
  await send(page,"我想翻回第一版看看，当时这个数是多少来着？");
  const past=designTurns(page).last();
  await expect(past).toContainText("2 个闭环、8 条开边",{timeout:45_000});
  await past.getByRole("button",{name:"回看 original · 修订 1"}).click();
  await expect(page.getByRole("heading",{name:"带底子件 · 修订 1 · 引用回看"})).toBeVisible();
  const again=await send(page,"现在还剩几个？");
  expect(again.context.part).toMatchObject({project_id:child,revision:2,selections:[]});
  await expect(designTurns(page).last()).toContainText("修订 2 的 walls 有 1 个闭环",{timeout:45_000});
  await page.reload();
  await expect(designTurns(page)).toHaveCount(5);
  expect((await revision(request,host,1)).document.outputs).toEqual(["walls"]);
  expect((await revision(request,child,2)).document.outputs).toEqual(["walls"]);
});

test("E42J resolves a branched repair by the planar cap actually picked in the viewport",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model");
  test.setTimeout(210_000);
  await enter(page);
  const id=await newPart(page,"分支开口检查 "+randomUUID().slice(0,8));
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  const path="/api/projects/"+id+"/revisions";
  const wall=[{kind:"curve",id:"rim",closed:true,points:[[0,0,0],[20,0,0],[20,15,0],[0,15,0]]},
    {kind:"surface_extrude",id:"walls",curve:"rim",axis:"Z",distance:10}];
  let saved=await request.post(path,{headers,data:{command_id:randomUUID(),base_revision:0,document:{features:wall,outputs:["walls"]}}});
  expect(saved.status(),await saved.text()).toBe(201);
  await page.reload();await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(id);await button(page,"设计对话").click();
  await send(page,"检查 walls 片体的全部开口。");
  await expect(designTurns(page).last()).toContainText("2 个闭环、8 条开边",{timeout:90_000});
  const report=await request.post(path+"/1/surface-continuity",{headers,data:{first:"walls"}});
  expect(report.ok()).toBe(true);
  const caps=(await report.json()).openings.map((o:{center_mm:number[];edge:unknown})=>({
    kind:"surface_cap",id:o.center_mm[2]>5?"upper_cap":"lower_cap",edge:o.edge}));
  saved=await request.post(path,{headers,data:{command_id:randomUUID(),base_revision:1,
    document:{features:[...wall,...caps],outputs:["lower_cap","upper_cap"]}}});
  expect(saved.status(),await saved.text()).toBe(201);
  await page.reload();await send(page,"还剩几个？");
  await expect(designTurns(page).last()).toContainText("多个可见结果",{timeout:45_000});
  await button(page,"俯视").click();await button(page,"拾取面").click();
  const view=page.getByLabel("设计三维视口",{exact:true});
  await expect(view).toHaveAttribute("aria-busy","false");const box=(await view.boundingBox())!;
  await view.click({position:{x:box.width/2,y:box.height/2}});
  const next=await send(page,"那还剩几个？");
  expect(next.context.part.selections[0].reference.source).toBe("upper_cap");
  await expect(designTurns(page).last()).toContainText("修订 2 的 upper_cap 有 1 个闭环、4 条开边",{timeout:45_000});
  expect((await revision(request,id,2)).document.outputs).toEqual(["lower_cap","upper_cap"]);
});

test("E42K repairs a selected shell, revises the assembly and reimports its STEP from one browser conversation", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment with a real model.");
  test.setTimeout(300_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  async function post(path: string, data: unknown) {
    const response = await request.post(path, { headers, data });
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  }
  function persist(path: string, base: number, document: unknown) {
    return post(path + "/revisions", { command_id: randomUUID(), base_revision: base, document });
  }

  const project = await post("/api/projects", { name: "壳体装配验证 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + project.id;
  await persist(root, 0, { features: [
    { id: "outline", kind: "sketch", profiles: [{ kind: "rectangle", width: 40, height: 30 }] },
    { id: "base", kind: "extrude", sketch: "outline", distance: 5 }], outputs: ["base"] });
  const duct = await post(root + "/parts", { id: randomUUID(), name: "检修壳体" });
  const partPath = "/api/projects/" + duct.id;
  const walls = [
    { kind: "curve", id: "rim", closed: true, points: [[0, 0, 0], [20, 0, 0], [20, 15, 0], [0, 15, 0]] },
    { kind: "surface_extrude", id: "walls", curve: "rim", axis: "Z", distance: 10 },
  ];
  await persist(partPath, 0, { features: walls, outputs: ["walls"] });
  const report = await post(partPath + "/revisions/1/surface-continuity", { first: "walls" });
  const bottom = report.openings.find((opening: { center_mm: number[] }) => opening.center_mm[2] < 1);
  await persist(partPath, 1, { features: [...walls, { kind: "surface_cap", id: "shell_with_floor", edge: bottom.edge }],
    outputs: ["shell_with_floor"] });
  const assembly = await post(root + "/assemblies", { name: "检修总装" });
  const assemblyPath = root + "/assemblies/" + assembly.id;
  await persist(assemblyPath, 0, { instances: [
    { id: "base", name: "底座", fixed: true, source: { kind: "part", project_id: project.id, revision: 1 } },
    { id: "housing", name: "检修壳体", fixed: true, translation: [30, 0, 0],
      source: { kind: "part", project_id: duct.id, revision: 2 } }], mates: [] });

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(project.id);
  await button(page, "设计对话").click();
  const selector = page.getByLabel("参考文档", { exact: true });
  const referencePanel = page.locator("details").filter({ has: selector });
  await referencePanel.locator("summary").click();
  await selector.selectOption("part/" + duct.id);
  await expect(page.getByRole("heading", { name: "检修壳体 · 修订 2" })).toBeVisible();
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const view = page.getByLabel("设计三维视口", { exact: true });
  await expect(view).toHaveAttribute("aria-busy", "false");
  const bounds = (await view.boundingBox())!;
  await view.click({ position: { x: bounds.width / 2, y: bounds.height / 2 } });
  const diagnosis = await send(page, "检查我选的这个面所属的 shell_with_floor 片体，列出剩余开口。");
  expect(diagnosis.context.part).toMatchObject({ project_id: duct.id, revision: 2,
    selections: [{ kind: "face", reference: { source: "shell_with_floor" } }] });
  const inspected = designTurns(page).last();
  await expect(inspected).toContainText("1 个闭环、4 条开边", { timeout: 90_000 });
  await inspected.getByRole("button", { name: "引用开口 1", exact: true }).click();
  const repair = await send(page, "补上这个开口，与原壳缝合，再将闭壳封为实体。只显示最后的实体，等我确认保存。");
  expect(repair.thread_id).toBe(diagnosis.thread_id);
  const boundary = repair.context.part.selections.find((pick: { kind: string }) => pick.kind === "edge");
  expect(boundary.reference.source).toBe("shell_with_floor");
  await confirm(page, 3);
  const repaired = await revision(request, duct.id, 3);
  const newFeatures = repaired.document.features.slice(walls.length + 1);
  expect(newFeatures).toEqual(expect.arrayContaining([
    expect.objectContaining({ kind: "surface_cap", edge: boundary.reference }),
  ]));
  expect(repaired.measurements.solid_count).toBe(1);
  expect(repaired.measurements.volume).toBeCloseTo(3000, 5);

  if (!(await selector.isVisible())) await referencePanel.locator("summary").click();
  await selector.selectOption("assembly/" + assembly.id);
  await expect(page.getByRole("heading", { name: "检修总装 · 修订 1" })).toBeVisible();
  const change = await send(page, "修改检修总装。把现有 housing 实例的来源更新为刚修好的检修壳体修订 3，"
    + "将它从 (30,0,0) 移到 (50,0,0) 毫米。保留底座和两个实例的固定状态，确认后保存。");
  expect(change.thread_id).toBe(diagnosis.thread_id);
  expect(change.context.assembly).toMatchObject({ id: assembly.id, revision: 1 });
  await confirm(page, 2);
  const response = await request.get(assemblyPath + "/revisions/2", { headers });
  expect(response.ok()).toBe(true);
  const updated = await response.json();
  expect(updated.document.instances).toHaveLength(2);
  const housing = updated.document.instances.find((item: { id: string }) => item.id === "housing");
  expect(housing).toMatchObject({ source: { kind: "part", project_id: duct.id, revision: 3 }, fixed: true });
  expect(updated.measurements.placements.housing.translation).toEqual([50, 0, 0]);
  expect(updated.measurements.placements.base.translation).toEqual([0, 0, 0]);
  const delivered = await send(page, "下载刚保存的检修总装修订 2 的 STEP 文件。");
  expect(delivered.thread_id).toBe(diagnosis.thread_id);
  const download = designTurns(page).last().getByRole("button", { name: "下载 STEP", exact: true });
  await expect(download).toBeVisible({ timeout: 90_000 });
  const pending = page.waitForEvent("download");
  await download.click();
  const file = await pending;
  const bytes = await readFile((await file.path())!);
  expect(bytes.toString()).toContain("NEXT_ASSEMBLY_USAGE_OCCURRENCE");
  await page.reload();
  await expect(designTurns(page)).toHaveCount(4);

  const exchange = await page.context().newPage();
  await enter(exchange);
  const copy = await newPart(exchange, "总装 STEP 回读 " + randomUUID().slice(0, 8));
  await button(exchange, "零件").click();
  await exchange.getByLabel("STEP 源文件").setInputFiles({ name: "housing-assembly.step",
    mimeType: "application/octet-stream", buffer: bytes });
  const reread = await save(exchange, copy, 1);
  expect(reread.measurements.solid_count).toBe(2);
  expect(reread.measurements.volume).toBeCloseTo(9000, 5);
  expect(reread.measurements.size).toEqual([90, 30, 10]);
});

test("E45 uses two exact picked edges in the same conversation for a measured G2 bridge and delivers its STEP", async ({ page }) => {
  await bridgeConversation(page, "G2");
});

test("E54 constructs and checks both G3 ends from exact picked edges in a real conversation", async ({ page }) => {
  await bridgeConversation(page, "G3");
});

test("E57I keeps four selected support edges through two real conversation turns and delivers both revisions", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(330_000);
  await enter(page);
  const id = await newPart(page, "E57I 对话补片 " + randomUUID().slice(0, 8));
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const root = "/api/projects/" + id;
  const supports = { west: [-4, 0, 0, 8], east: [10, 14, 0, 8], south: [0, 10, -4, 0], north: [0, 10, 8, 12] };
  const features = Object.entries(supports).map(([key, [x0, x1, y0, y1]]) => ({ id: key, kind: "surface_control_net",
    degrees: [1, 1], poles: [[[x0, y0, 0], [x0, y1, 0]], [[x1, y0, 0], [x1, y1, 0]]] }));
  const initial = await request.post(root + "/revisions", { headers: auth,
    data: { base_revision: 0, command_id: randomUUID(), document: { features, outputs: Object.keys(supports) } } });
  expect(initial.status(), await initial.text()).toBe(201);
  await page.reload();
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(id);
  await button(page, "设计对话").click();
  await button(page, "俯视").click();
  await button(page, "拾取边").click();
  const viewport = page.getByLabel("设计三维视口", { exact: true });
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await viewport.boundingBox())!;
  const tangent = Math.tan(19 * Math.PI / 180);
  const distance = Math.hypot(18, 16) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
  const pixels = height / (2 * tangent * distance);
  const references = page.getByLabel("本轮参考几何").getByRole("button", { name: /^移除 边/ });
  for (const [index, [x, y]] of [[-0.09, 4], [10.09, 4], [5, -0.09], [5, 8.09]].entries()) {
    await viewport.click({ position: { x: width / 2 + (x - 5) * pixels, y: height / 2 - (y - 4) * pixels } });
    await expect(references).toHaveCount(index + 1);
  }
  const first = await send(page, "用这四条选中的边做一张四边连续性补片。沿 XY 投影，按选边顺序用作 U 最小、U 最大、V 最小、V 最大四边。"
    + "四条都直接使用当前选中的精确边引用。U 最小边设置 G2，其他三边设置 G3。保留四个原支撑面，只添加这一张补片，让我确认后交付 STEP。");
  expect(first.context.part.selections).toMatchObject(Object.keys(supports).map(source => ({ kind: "edge", reference: { source } })));
  await confirm(page, 2);
  const added = await revision(request, id, 2);
  const original = added.document.features.at(-1);
  expect(original).toMatchObject({ kind: "surface_corner_patch", u_min: { continuity: "g2" },
    u_max: { continuity: "g3" }, v_min: { continuity: "g3" }, v_max: { continuity: "g3" } });
  for (const [index, key] of ["u_min", "u_max", "v_min", "v_max"].entries()) {
    expect(original[key].edge).toEqual(first.context.part.selections[index].reference);
  }
  const second = await send(page, "把刚才那张补片的 U 最小边从 G2 提升为 G3，其他三条边、引用、容差和原支撑面保持原样。确认后再次交付 STEP。");
  expect(second.thread_id).toBe(first.thread_id);
  expect(second.context.part.revision).toBe(2);
  await confirm(page, 3);
  const updated = await revision(request, id, 3);
  expect(updated.document).toEqual({ ...added.document,
    features: [...added.document.features.slice(0, -1), { ...original, u_min: { ...original.u_min, continuity: "g3" } }] });
  expect(updated.measurements.surface_area).toBeCloseTo(224, 6);
  for (const index of [0, 1]) {
    const download = page.waitForEvent("download", { timeout: 40_000 });
    await designTurns(page).nth(index).getByRole("button", { name: "下载 STEP", exact: true }).click();
    const file = await download;
    expect(file.suggestedFilename()).toBe(`revision-${index + 2}.step`);
    const step = (await readFile((await file.path())!)).toString();
    expect(step.match(/ADVANCED_FACE\(/g)).toHaveLength(5);
  }
});

test("E60F adds position tolerance to a picked assembly hole and edits its value in the same real dialogue", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(330_000);
  await enter(page);
  const id = await newPart(page, "E60F 装配标注对话 " + randomUUID().slice(0, 8));
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const root = "/api/projects/" + id;
  async function post(path: string, data: object) {
    const response = await request.post(path, { headers: auth, data });
    expect(response.status(), await response.text()).toBe(201);
    return response.json();
  }
  const features = [
    { id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 16 }] },
    { id: "blank", kind: "extrude", sketch: "profile", distance: 5 },
    { id: "bore", kind: "holes", body: "blank", diameter: 3, centers: [[0, 0]] },
  ];
  await post(root + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { features, outputs: ["bore"] } });
  const source = { kind: "part", project_id: id, revision: 1 };
  const assembly = await post(root + "/assemblies", { name: "定位接口" });
  const path = root + "/assemblies/" + assembly.id;
  const bound = (side: string) => ({ path: ["fixture"], part: source, geometry: { source: "bore", side } });
  const initial = await post(path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    instances: [{ id: "holePart", name: "目标孔板", fixed: true, source },
      { id: "fixture", name: "定位基座", fixed: true, source, translation: [36, 0, 0] }],
    manufacturing_marks: [
      { id: "firstDatum", kind: "datum", letter: "A", reference: bound("+Z") },
      { id: "secondDatum", kind: "datum", letter: "B", reference: bound("+X") },
    ],
  } });
  await page.reload();
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(id);
  await button(page, "装配").click();
  await page.getByLabel("打开装配", { exact: true }).selectOption(assembly.id);
  const workbench = page.getByRole("region", { name: "装配工作台", exact: true });
  await expect(workbench.getByRole("heading", { name: "定位接口", exact: true })).toBeVisible();
  await expect(workbench.locator(".saved-state")).toContainText("已保存 · 装配修订 1");
  await button(page, "设计对话").click();
  await expect(page.getByRole("heading", { name: "定位接口 · 修订 1" })).toBeVisible();
  await button(page, "俯视").click();
  await button(page, "拾取边").click();
  const canvas = page.getByLabel("设计三维视口", { exact: true });
  await expect(canvas).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await canvas.boundingBox())!;
  const tangent = Math.tan(19 * Math.PI / 180);
  const distance = Math.hypot(...initial.measurements.size) / 2 /
    Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
  const scale = height / (2 * tangent * (distance - 2.5));
  await canvas.click({ position: { x: width / 2 + (-1.57 - 18) * scale, y: height / 2 } });
  await expect(page.getByLabel("本轮参考几何").getByRole("button", { name: /^移除 边/ })).toHaveCount(1);
  const first = await send(page, "只在当前总装定位接口为这个选中的孔添加总装级孔位置度。圆柱公差带直径 0.075 mm，最大实体条件 MMC。"
    + "依次引用已经保存的总装基准 A、B。保留原有的组件和基准，确认后交付 STEP。");
  const selected = first.context.assembly.selections[0];
  expect(selected).toMatchObject({ kind: "edge", path: ["holePart"], document: source, reference: { source: "bore" } });
  await confirm(page, 2);
  const before = await (await request.get(path + "/revisions/2", { headers: auth })).json();
  expect(before.document.manufacturing_marks.slice(0, 2)).toEqual(initial.document.manufacturing_marks);
  const mark = before.document.manufacturing_marks[2];
  expect(mark).toMatchObject({ kind: "position", value_mm: 0.075, material: "MMC", datums: ["firstDatum", "secondDatum"],
    reference: { part: source, path: ["holePart"], geometry: selected.reference } });
  const second = await send(page, "把刚才总装这个孔的位置度公差带直径改成 0.05 mm。只编辑已有标注的这个值，保留选孔引用、材料条件和基准顺序。确认后再次交付 STEP。");
  expect(second.thread_id).toBe(first.thread_id);
  await confirm(page, 3);
  const after = await (await request.get(path + "/revisions/3", { headers: auth })).json();
  expect(after.document).toEqual({ ...before.document,
    manufacturing_marks: [...initial.document.manufacturing_marks, { ...mark, value_mm: 0.05 }] });
  for (const [index, value] of [0.075, 0.05].entries()) {
    const download = page.waitForEvent("download");
    await designTurns(page).nth(index).getByRole("button", { name: "下载 STEP", exact: true }).click();
    const step = (await readFile((await (await download).path())!)).toString();
    expect(step).toContain(`LENGTH_MEASURE(${value})`);
    expect(step).toContain("COMPONENT_PATH_SHAPE_ASPECT");
  }
});

test("E38 guides a real model from a spatial cover through viewport selection, a manual edit, checks and delivery", async ({ page }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(300_000);
  await enter(page);
  const first = await send(page, [
    "新建曲面盖板，坐标和尺寸都用毫米。空间引导折线的标识为 guide，依次通过 (0,-10,0)、(12,-13,4)、(23,-10,6)。",
    "用闭合折线 left_border 作为截面边界，四个点是 (0,0,0)、(30,0,0)、(30,20,0)、(0,20,0)，填充曲面命名 left。",
    "用闭合折线 right_border 的四个点 (30,0,0)、(50,0,0)、(50,20,0)、(30,20,0) 填充曲面 right。",
    "构建后续裁切用的竖直曲面 cutter，从 (15,-5,-5) 到 (15,25,-5) 的直线沿 Z 正向拉伸 10。",
    "本轮只显示 guide、left、right，保留 cutter 在特征树中供后续使用。",
  ].join("\n"));
  await confirm(page, 1);
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const threadPath = "/api/design/threads/" + first.thread_id;
  const thread = await (await page.request.get(threadPath, { headers: auth })).json();
  const id: string = thread.project_id;
  const start = await revision(page.request, id, 1);
  expect([...start.document.outputs].sort()).toEqual(["guide", "left", "right"]);
  expect(start.measurements.surface_area).toBeCloseTo(1000, 6);

  await expect(button(page, "拾取特征")).toBeEnabled();
  await button(page, "俯视").click();
  await button(page, "拾取特征").click();
  const canvas = page.getByLabel("设计三维视口", { exact: true });
  const { width, height } = (await canvas.boundingBox())!;
  const radius = Math.hypot(50, 33, 6) / 2;
  const tangent = Math.tan(19 * Math.PI / 180);
  const distance = radius / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
  const pixelsPerMillimeter = height / (2 * tangent * (distance + 1));
  await canvas.click({ position: { x: width / 2 + (6 - 25) * pixelsPerMillimeter,
    y: height / 2 - (-11.5 - 3.5) * pixelsPerMillimeter } });
  await expect(button(page, "移除 特征 guide")).toBeVisible();
  const extended = await send(page, "把这条曲线从终点沿切线延长 5 mm，延长特征命名 longer。在预览中用延长曲线替换源线，两个面保持不变。");
  expect(extended.context.part).toMatchObject({ revision: 1, selections: [{ kind: "feature", source: "guide" }] });
  await confirm(page, 2);
  const longer = await revision(page.request, id, 2);
  expect(longer.measurements.curve_length).toBeCloseTo(start.measurements.curve_length + 5, 6);
  expect(longer.document.features.find((item: { id: string }) => item.id === "longer").curve).toBe("guide");

  await button(page, "打开零件工作台").click();
  await page.locator(".feature-list button").filter({ has: page.getByText("right_border", { exact: true }) }).click();
  await button(page, "编辑曲面特征").click();
  await page.getByLabel("点 2 X mm", { exact: true }).fill("52");
  await page.getByLabel("点 3 X mm", { exact: true }).fill("52");
  await button(page, "应用曲面命令").click();
  expect((await save(page, id, 3)).measurements.surface_area).toBeCloseTo(1040, 6);

  await button(page, "设计对话").click();
  await expect(page.getByRole("heading", { name: / · 修订 3$/ })).toBeVisible();
  const final = await send(page, [
    "用刚才预留的切割面裁掉左侧盖板的外侧，保留包含 (22,10,0) mm 的区域，把剪切结果命名为 trimmed。",
    "检查它和右侧盖板在接合边的曲面连续性。只输出这两个曲面，让我确认保存后交付 IGES 和 STEP。",
  ].join("\n"));
  expect(final.context.part.revision).toBe(3);
  const last = designTurns(page).last();
  await expect(last.getByText(/G1 切向连续|G2 曲率连续/)).toBeVisible({ timeout: 85_000 });
  await last.getByRole("button", { name: "定位接合边" }).click();
  await confirm(page, 4);
  const clipped = await revision(page.request, id, 4);
  expect(clipped.measurements.surface_area).toBeCloseTo(740, 6);
  expect(clipped.document.features.find((item: { id: string }) => item.id === "trimmed").tool).toBe("cutter");

  const files = [];
  for (const format of ["iges", "step"] as const) {
    const pendingDownload = page.waitForEvent("download");
    await last.getByRole("button", { name: "下载 " + format.toUpperCase(), exact: true }).click();
    const download = await pendingDownload;
    expect(download.suggestedFilename()).toBe("revision-4." + format);
    files.push([format, await readFile((await download.path())!)] as const);
  }
  await page.reload();
  await expect(designTurns(page)).toHaveCount(3);
  await expect(last.getByRole("button", { name: "下载 IGES", exact: true })).toBeVisible();
  await expect(page.getByLabel("设计三维视口", { exact: true })).toBeVisible();

  for (const [format, bytes] of files) {
    const imported = await newPart(page, "E38 回读 " + format + " " + randomUUID().slice(0, 8));
    await page.getByLabel(format.toUpperCase() + " 源文件", { exact: true }).setInputFiles({
      name: "cover." + (format === "iges" ? "igs" : "step"), mimeType: "application/octet-stream", buffer: bytes,
    });
    const rebuilt = await save(page, imported, 1);
    expect(rebuilt.measurements.surface_area).toBeCloseTo(740, 5);
    expect(rebuilt.measurements.solid_count).toBe(0);
  }
});

test("E32 pins an oblique face for a blind hole and measures the angle between two later picks", async ({ page }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(230_000);
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const name = "E32 倾斜安装板 " + randomUUID().slice(0, 8);
  const created = await page.request.post("/api/projects", { headers: auth, data: { name } });
  const { id } = await created.json();
  const root = "/api/projects/" + id;
  const initial = await page.request.post(root + "/revisions", { headers: auth, data: {
    base_revision: 0, command_id: randomUUID(), document: {
      features: [
        { id: "outline", kind: "sketch", profiles: [{ kind: "rectangle", width: 80, height: 50 }] },
        { id: "plate", kind: "extrude", sketch: "outline", distance: 6 },
        { id: "sloped", kind: "transform", source: "plate", axis: "Y", angle: 30 },
      ],
      outputs: ["sloped"],
    },
  } });
  expect(initial.status()).toBe(201);
  const base = await initial.json();
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(id);
  await button(page, "设计对话").click();
  const canvas = page.getByLabel("设计三维视口", { exact: true });
  await expect(button(page, "拾取面")).toBeVisible();

  async function pickTop() {
    await button(page, "俯视").click();
    const { width, height } = (await canvas.boundingBox())!;
    await canvas.click({ position: { x: width * 0.54, y: height * 0.45 } });
  }
  async function pickSide() {
    await button(page, "右视").click();
    const { width, height } = (await canvas.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const radius = Math.hypot(...base.measurements.size) / 2;
    const distance = radius / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const millimetersFromCamera = distance - 40 * Math.cos(Math.PI / 6);
    await canvas.click({ position: { x: width / 2, y: height / 2 + 20 * height / (2 * tangent * millimetersFromCamera) } });
  }

  await button(page, "拾取面").click();
  await pickTop();
  await expect(button(page, "移除 面 sloped")).toBeVisible();
  const first = await send(page, "在这个面中心沿内法线钻一个直径 8 mm、深 5 mm 的盲孔。保留已有几何和倾角，特征命名 blind。");
  const selected = first.context.part.selections[0];
  expect(first.context.part.revision).toBe(1);
  expect(selected.reference.source).toBe("sloped");
  expect(selected.reference.normal[0]).toBeCloseTo(0.5, 6);
  expect(selected.reference.normal[2]).toBeCloseTo(Math.sqrt(3) / 2, 6);
  await button(page, "清空选区").click();
  await button(page, "拾取面").click();
  await pickSide();
  await confirm(page, 2);
  const committed = await revision(page.request, id, 2);
  expect(base.measurements.volume - committed.measurements.volume).toBeCloseTo(80 * Math.PI, 5);
  const hole = committed.document.features.find((item: { id: string }) => item.id === "blind");
  expect(hole.depth).toBe(5);
  expect(hole.support).toEqual(selected.reference);
  const center = Array.isArray(hole.centers[0]) ? hole.centers[0] : hole.centers[0].point;
  expect(center[0]).toBeCloseTo(selected.center_uv_mm[0], 6);
  expect(center[1]).toBeCloseTo(selected.center_uv_mm[1], 6);

  await expect(button(page, "拾取面")).toBeVisible();
  await button(page, "拾取面").click();
  await pickTop();
  await pickSide();
  const second = await send(page, "这两个面夹角多少？保持已保存模型原样。");
  expect(second.context.part.revision).toBe(2);
  expect(second.context.part.selections).toHaveLength(2);
  const result = designTurns(page).last();
  await expect(result.getByText("90 °", { exact: true })).toBeVisible({ timeout: 85_000 });
  await page.reload();
  await expect(designTurns(page)).toHaveCount(2);
  const thread = await (await page.request.get("/api/design/threads/" + first.thread_id, { headers: auth, maxRetries: 2 })).json();
  expect(thread.turns[0].context.part.selections).toEqual([selected]);
  expect(thread.turns[1].result.measurements.geometric_checks[0].value).toBeCloseTo(90, 7);
  const oldGeometry = page.waitForResponse(reply => reply.url().endsWith(`/api/projects/${id}/revisions/1/export/glb`));
  await designTurns(page).first().getByRole("button", { name: "回看本轮选区" }).click();
  expect((await oldGeometry).ok()).toBe(true);
  await expect(page.getByRole("heading", { name: /修订 1 · 引用回看$/ })).toBeVisible();
  await expect(button(page, "拾取面")).toHaveCount(0);
  await button(page, "查看已保存模型").click();
  await expect(page.getByRole("heading", { name: / · 修订 2$/ })).toBeVisible();
});

test("E32 sends a true curved face from the viewport with exact local geometry", async ({ page }) => {
  await enter(page);
  const id = await newPart(page, "E32 圆柱面 " + randomUUID().slice(0, 8));
  await page.getByText("模型定义", { exact: true }).click();
  await page.getByLabel("模型定义 JSON", { exact: true }).fill(JSON.stringify({ parameters: {}, features: [
    { id: "round", kind: "sketch", profiles: [{ kind: "circle", diameter: 20 }] },
    { id: "cylinder", kind: "extrude", sketch: "round", distance: 20 },
  ], outputs: ["cylinder"] }));
  await button(page, "应用到草稿").click();
  await save(page, id, 1);
  await button(page, "设计对话").click();
  await expect(button(page, "拾取面")).toBeEnabled();
  await button(page, "前视").click();
  await button(page, "拾取面").click();
  const canvas = page.getByLabel("设计三维视口", { exact: true });
  const box = (await canvas.boundingBox())!;
  await canvas.click({ position: { x: box.width / 2, y: box.height / 2 } });
  await expect(page.getByLabel("本轮参考几何")).toContainText("面");
  const turn = await send(page, "这个面是曲面吗？说出内核测得的面类型和面积，本轮只回答。");
  expect(turn.context.part).toMatchObject({ project_id: id, revision: 1, selections: [{ kind: "face", source: "cylinder",
    surface: { type: "cylinder" } }] });
  const pick = turn.context.part.selections[0];
  expect(Math.hypot(pick.point_mm[0], pick.point_mm[1])).toBeCloseTo(10, 5);
  expect(pick.point_mm[2]).toBeCloseTo(10, 1);
  expect(pick.surface.area_mm2).toBeCloseTo(400 * Math.PI, 6);
  await expect(page.getByLabel("随消息发送的选区")).toContainText("圆柱面");
  await expect(designTurns(page).last().locator(".conversation-response"))
    .toContainText("圆柱面，内核实测面积为 1,256.6371 mm²");
});

test("E31 retries a STEP attachment and carries its picked face through edits to a pinned drawing", async ({ page }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(300_000);
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const seed = await page.request.post("/api/projects", { headers: auth, data: { name: "E31 STEP 源样件" } });
  const { id } = await seed.json();
  const seedRoot = "/api/projects/" + id;
  const source = await page.request.post(seedRoot + "/revisions", { headers: auth, data: {
    base_revision: 0, command_id: randomUUID(), document: {
      features: [
        { id: "outline", kind: "sketch", profiles: [{ kind: "rectangle", width: 80, height: 50 }] },
        { id: "body", kind: "extrude", sketch: "outline", distance: 6 },
      ],
      outputs: ["body"],
    },
  } });
  expect(source.status()).toBe(201);
  const bytes = await (await page.request.get(seedRoot + "/revisions/1/export/step", { headers: auth })).body();
  await enter(page);
  const first = await send(page, "我要依照一个 STEP 原件的实际安装面做底座。还没有提供文件，也没有标出安装面，先确认需要的资料。");
  const taskPath = "/api/design/threads/" + first.thread_id;
  const last = designTurns(page).last();
  await expect(last.locator(".conversation-response")).toContainText(/上传|STEP|提供/, { timeout: 75_000 });
  const input = page.getByLabel("设计附件文件", { exact: true });
  await input.setInputFiles({ name: "source.step", mimeType: "application/octet-stream", buffer: Buffer.from("invalid file") });
  await expect(page.getByRole("alert")).toContainText("缺少有效的 STEP 文件头");
  const imported = page.waitForResponse(r => r.request().method() === "POST" &&
    r.url().includes(taskPath + "/attachments/step?"), {timeout: 75_000});
  await input.setInputFiles({ name: "source.step", mimeType: "application/octet-stream", buffer: bytes });
  const importedResponse = await imported;
  expect(importedResponse.ok(), await importedResponse.text()).toBe(true);
  await expect(button(page, "查看 source.step")).toBeVisible();
  await expect(page.getByRole("heading", { name: "source.step · 修订 1" })).toBeVisible();
  const attached = await (await page.request.get(taskPath, { headers: auth })).json();
  const attachment = attached.attachments[0];
  expect(attached.attachments).toHaveLength(1);
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const view = page.getByLabel("设计三维视口", { exact: true });
  const { width, height } = (await view.boundingBox())!;
  await view.click({ position: { x: width / 2, y: height / 2 } });
  const applied = await send(page, [
    "按这个 STEP 的选中面做底座。保持原实体，在这个面的局部中心 (0,0) 上加 30 × 20 mm、向面外拉伸 4 mm 的矩形凸台。",
    "草图用精确的选中面作为 support。凸台命名 pad。将凸台与 STEP 原件并成一个实体作为唯一输出，等待我确认。",
  ].join("\n"));
  expect(applied.context.part).toMatchObject({ project_id: attachment.part_id, revision: 1,
    selections: [{ kind: "face", reference: { source: "imported", side: "+Z" } }] });
  await confirm(page, 2);
  const pad = await revision(page.request, attachment.part_id, 2);
  expect(pad.measurements.volume).toBeCloseTo(26400, 5);
  expect(pad.measurements.solid_count).toBe(1);
  expect(pad.document.features[0].asset_id).toBe(attachment.asset_id);
  const extrusion = pad.document.features.find(item => item.kind === "extrude");
  expect(extrusion).toBeTruthy();
  await button(page, "打开零件工作台").click();
  await page.locator(".feature-list").getByText(extrusion.id, { exact: true }).click();
  await button(page, "编辑特征").click();
  await page.getByLabel("拉伸距离 mm", { exact: true }).fill("5");
  await button(page, "应用特征").click();
  expect((await save(page, attachment.part_id, 3)).measurements.volume).toBeCloseTo(27000, 5);
  await button(page, "设计对话").click();
  await expect(page.getByRole("heading", { name: "source.step · 修订 3" })).toBeVisible();
  await send(page, "请从刚修改并确认的底座修订 3 创建 A3 工程图，图纸命名 STEP 安装底座图，包含前视、俯视和右视。");
  await confirm(page, 1);
  const end = await (await page.request.get(taskPath, { headers: auth })).json();
  const destination = end.turns.at(-1).result.destination;
  expect(destination.kind).toBe("drawing");
  const row = await page.request.get(`/api/projects/${end.project_id}/drawings/${destination.id}/revisions/1`, { headers: auth });
  expect((await row.json()).document.source).toMatchObject({ kind: "part", project_id: attachment.part_id, revision: 3 });
  await page.reload();
  await expect(button(page, "查看 source.step")).toBeVisible();
  const sheet = page.getByRole("group", { name: "工程图纸预览" });
  await expect(sheet).toBeVisible();
  await expect(sheet).toContainText("STEP 安装底座图");
});

test("E04 switches between real modelling and the same dialogue and reverts to the previous geometry", async ({ page }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(260_000);
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  await enter(page);
  const first = await send(page, [
    "从空白创建 80 × 50 × 6 mm 的安装板，坐标使用毫米。草图 outline 使用居中的矩形。",
    "拉伸特征 pad 的距离直接使用 6 mm。在 (±30, ±15) mm 打四个直径 6 mm 通孔，打孔特征叫 bores。",
    "只输出有孔的零件，等待确认保存。",
  ].join("\n"));
  await confirm(page, 1);
  const task = "/api/design/threads/" + first.thread_id;
  const record = await (await page.request.get(task, { headers: auth })).json();
  const id = record.project_id;
  const original = await revision(page.request, id, 1);
  expect(original.measurements.size).toEqual([80, 50, 6]);
  expect(original.measurements.volume).toBeCloseTo(24000 - 216 * Math.PI, 5);

  await button(page, "打开零件工作台").click();
  await page.locator(".feature-list").getByText("pad", { exact: true }).click();
  await button(page, "编辑特征").click();
  await page.getByLabel("拉伸距离 mm", { exact: true }).fill("8");
  await button(page, "应用特征").click();
  const handEdited = await save(page, id, 2);
  expect(handEdited.measurements.size).toEqual([80, 50, 8]);
  await page.locator(".feature-list").getByText("bores", { exact: true }).click();
  await button(page, "设计对话").click();
  await expect(button(page, "移除 特征 bores")).toBeVisible();
  const edited = await send(page, "把选中的打孔特征的四个孔全部改成直径 8 mm，保持孔位和板厚。"
    + "精确测量顶面孔边到板外轮廓的最小孔边距，预览供我确认。");
  expect(edited.context.part).toMatchObject({ revision: 2, selections: [{ kind: "feature", source: "bores" }] });
  const result = designTurns(page).last();
  await expect(result.getByText("6 mm", { exact: true })).toBeVisible({ timeout: 85_000 });
  await confirm(page, 3);
  const changed = await revision(page.request, id, 3);
  expect(changed.measurements.volume).toBeCloseTo(32000 - 512 * Math.PI, 5);
  await button(page, "打开零件工作台").click();
  await button(page, "撤销").click();
  await expect(page.getByRole("banner").getByText("已保存 · 修订 4", { exact: true })).toBeVisible();
  expect((await revision(page.request, id, 4)).measurements.volume).toBeCloseTo(handEdited.measurements.volume, 5);
});

test("E11 E25 propagates a published hole move into a pinned assembly and repairs its drawing dimension", async ({ page }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(300_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  async function post(path: string, data: unknown) {
    const reply = await page.request.post(path, { headers, data });
    expect(reply.status(), await reply.text()).toBe(201);
    return reply.json();
  }
  async function get(path: string) {
    const reply = await page.request.get(path, { headers, maxRetries: 2 });
    expect(reply.status(), await reply.text()).toBe(200);
    return reply.json();
  }
  const p = await post("/api/projects", { name: "E11 电机与底座 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + p.id;
  const base = await post(root + "/parts", { id: randomUUID(), name: "底座" });
  const saveDocument = (path: string, number: number, document: object) =>
    post(path + "/revisions", { base_revision: number, command_id: randomUUID(), document });
  const features = [
    { id: "outline", kind: "sketch", profiles: [{ kind: "rectangle", width: 100, height: 50, center: [50, 0] }] },
    { id: "pad", kind: "extrude", sketch: "outline", distance: 6 },
  ];
  const location = { kind: "feature_hole", source: "drill", center: "locator" };
  const published = {
    定位点: { ...location, component: "point" },
    定位轴: { ...location, component: "axis" },
    安装面: { kind: "plane", reference: { source: "drill", side: "+Z" } },
  };
  await saveDocument(root, 0, { parameters: { locator_x: 30 }, features: [...features,
    { id: "drill", kind: "holes", body: "pad", diameter: 6, support: { source: "pad", side: "+Z" },
      centers: [{ id: "locator", point: [{ parameter: "locator_x" }, 0] }] },
  ], outputs: ["drill"], publications: published });
  const linkedPart = "/api/projects/" + base.id;
  const dependent = await saveDocument(linkedPart, 0, { features: [...features,
    { id: "source_point", kind: "datum_point", link: { kind: "point_publication", project_id: p.id, revision: 1, publication: "定位点" } },
    { id: "hole_plane", kind: "datum_plane", origin: { kind: "datum_point", source: "source_point" } },
    { id: "drill", kind: "holes", body: "pad", diameter: 6, support: { kind: "datum_plane", source: "hole_plane" },
      centers: [{ id: "locator", point: [0, 0] }] },
  ], outputs: ["drill"], publications: published });
  expect(dependent.measurements.publications.定位轴.origin[0]).toBeCloseTo(30);
  const createdAssembly = await post(root + "/assemblies", { name: "电机总装" });
  const assembly = root + "/assemblies/" + createdAssembly.id;
  const instances = [
    { id: "motor", name: "电机", source: { kind: "part", project_id: p.id, revision: 1 }, fixed: true },
    { id: "base", name: "底座", source: { kind: "part", project_id: base.id, revision: 1 }, translation: [0, 0, 9] },
  ];
  await saveDocument(assembly, 0, { instances, mates: [
    { id: "gap", kind: "plane", first: { instance: "motor", side: "+Z" }, second: { instance: "base", side: "-Z" }, gap: 3 },
    { id: "center", kind: "coaxial", first: { instance: "motor", publication: "定位轴" }, second: { instance: "base", publication: "定位轴" } },
  ] });
  const createdDrawing = await post(root + "/drawings", { name: "孔位图" });
  const drawing = root + "/drawings/" + createdDrawing.id;
  await saveDocument(drawing, 0, { title: "孔位图", paper: "A3", include_bom: true,
    source: { kind: "assembly", assembly_id: createdAssembly.id, revision: 1 },
    views: [{ id: "top", kind: "top" }], notes: [{ id: "work_note", text: "加工后去毛刺", position: [12, 22] }],
    annotations: [{ id: "x_position", kind: "dimension", view: "top", measure: "hole_x", hole: [30, 0] }],
  });
  const oldSheet = await get(drawing + "/revisions/1/sheet");
  expect(oldSheet.annotations.find(item => item.id === "x_position").text).toBe("30");
  const delivery = await page.request.post(root + "/document-export-jobs", { headers, data: {
    command_id: randomUUID(), delivery: { kind: "assembly", document_id: createdAssembly.id, revision: 1, format: "step" },
  } });
  expect(delivery.status()).toBe(202);
  const oldJob = await delivery.json();
  const deliveryPath = root + "/export-jobs/" + oldJob.id;
  await expect.poll(async () => (await get(deliveryPath)).status, { timeout: 35_000 }).toBe("succeeded");
  const step = await page.request.get(deliveryPath + "/file", { headers, maxRetries: 2 });
  expect(step.ok()).toBe(true);
  const oldStep = await step.body();
  expect(oldStep.subarray(0, 13).toString()).toBe("ISO-10303-21;");

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  await send(page, "请把当前电机零件的定位孔参数 locator_x 从 30 mm 改为 25 mm，保持零件外形、所有发布名称和其它参数，等我确认。");
  await confirm(page, 2);
  expect((await revision(page.request, p.id, 2)).measurements.publications.定位轴.origin[0]).toBeCloseTo(25);
  await button(page, "打开零件工作台").click();
  await page.getByText("关联基准", { exact: true }).click();
  await button(page, "查看下游影响").click();
  const links = page.getByLabel("下游文档", { exact: true });
  await expect(links).toContainText("电机总装");
  await expect(links).toContainText("孔位图");

  await page.getByLabel("零件文档", { exact: true }).selectOption(base.id);
  await expect(page.locator(".project-heading")).toHaveText("底座");
  await page.getByText("关联基准", { exact: true }).click();
  await button(page, "检查源修订").click();
  await button(page, "采用源修订 2").click();
  const updated = await save(page, base.id, 2);
  expect(updated.measurements.publications.定位轴.origin[0]).toBeCloseTo(25);
  await button(page, "装配").click();
  await page.getByLabel("打开装配", { exact: true }).selectOption(createdAssembly.id);
  for (const component of ["motor", "base"]) {
    await page.locator(".assembly-explorer .feature-list").getByRole("button", { name: new RegExp(` ${component}$`) }).click();
    await button(page, "采用新来源修订").click();
  }
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2", { exact: true })).toBeVisible();
  const current = await get(assembly + "/revisions/2");
  expect(current.document.instances.map(item => item.source.revision)).toEqual([2, 2]);
  expect(current.measurements.placements.base.translation[2]).toBeCloseTo(9);
  await button(page, "工程图").click();
  await button(page, "刷新图纸来源").click();
  await page.getByLabel("打开图纸", { exact: true }).selectOption(createdDrawing.id);
  await button(page, "采用图纸来源新修订").click();
  await button(page, "预览图纸").click();
  await expect(page.getByRole("alert").filter({ hasText: /x_position/ })).toBeVisible({ timeout: 75_000 });
  await button(page, "读取孔位和装配实例").click();
  const hole = page.getByRole("combobox", { name: "关联孔中心", exact: true });
  await expect(hole.locator('option[value="0"]')).toHaveText("25，0 mm · Ø6");
  await hole.selectOption("0");
  await button(page, "保存图纸修订").click();
  await expect(page.getByText("已保存 · 图纸修订 2", { exact: true })).toBeVisible();
  const currentSheet = await get(drawing + "/revisions/2/sheet");
  expect(currentSheet.annotations.find(item => item.id === "x_position").text).toBe("25");
  expect(currentSheet.texts.some(item => item.text === "加工后去毛刺")).toBe(true);
  expect((await get(drawing + "/revisions/1/sheet")).annotations.find(item => item.id === "x_position").text).toBe("30");
  expect((await get(assembly + "/revisions/1")).document.instances.map(item => item.source.revision)).toEqual([1, 1]);
  const deliveredAgain = await page.request.get(deliveryPath + "/file", { headers, maxRetries: 2 });
  expect(deliveredAgain.headers()["x-content-sha256"]).toBe(step.headers()["x-content-sha256"]);
  expect((await deliveredAgain.body()).equals(oldStep)).toBe(true);
  expect((await get(drawing + "/revisions/2")).document.source.revision).toBe(2);
  const pending = page.waitForEvent("download");
  await button(page, "下载图纸").click();
  const pdf = await pending;
  expect((await readFile((await pdf.path())!)).subarray(0, 5).toString()).toBe("%PDF-");
});
