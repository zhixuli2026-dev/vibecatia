import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, designTurns, enter, requireTestDeployment } from "./support";

async function data(api: APIRequestContext, path: string, body?: unknown) {
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const reply = body === undefined ? await api.get(path, { headers }) : await api.post(path, { headers, data: body });
  expect(reply.ok(), await reply.text()).toBe(true);
  return reply.json();
}

async function saveRevision(api: APIRequestContext, path: string, document: unknown, base = 0) {
  return data(api, path + "/revisions", { base_revision: base, command_id: randomUUID(), document });
}

async function fixture(api: APIRequestContext) {
  const project = await data(api, "/api/projects", { name: "量规 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + project.id;
  const plate = { features: [{ id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: 40, height: 24 }] },
    { id: "solid", kind: "extrude", sketch: "profile", distance: 8 }], outputs: ["solid"] };
  await saveRevision(api, root, plate);
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const clamp = await data(api, root + "/assemblies", { name: "夹具" });
  await saveRevision(api, root + "/assemblies/" + clamp.id, { instances: [
    { id: "base", name: "定爪", source, fixed: true }, { id: "slide", name: "动爪", source, translation: [42, 0, 0] }],
    mates: [{ id: "opening", kind: "plane", first: { instance: "base", side: "+X" },
      second: { instance: "slide", side: "-X" }, gap: 2 }] });
  const top = await data(api, root + "/assemblies", { name: "总装" });
  const assembly = root + "/assemblies/" + top.id;
  const clampSource = { kind: "assembly", assembly_id: clamp.id, revision: 1 };
  await saveRevision(api, assembly, { instances: [
    { id: "left", name: "左工位", source: clampSource, fixed: true, mate_drives: { opening: 10 } },
    { id: "right", name: "右工位", source: clampSource, translation: [120, 0, 0], fixed: true, mate_drives: { opening: 30 } }] });
  const drawing = await data(api, root + "/drawings", { name: "检验图" });
  const drawingPath = root + "/drawings/" + drawing.id;
  const sheet = { title: "零件", views: [{ id: "top", kind: "top" }], dimension_extents: false,
    annotations: [{ id: "length", kind: "dimension", view: "top", measure: "width" }] };
  await saveRevision(api, drawingPath, { ...sheet, source, additional_pages: [{ ...sheet, title: "检验",
    annotations: [{ id: "length", kind: "dimension", view: "top", measure: "height" }] }] });
  return { project, root, top, assembly, clamp, drawing, drawingPath, plate };
}

async function prepare(page: Page, model: Awaited<ReturnType<typeof fixture>>, secondFace=false) {
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(model.project.id);
  await button(page, "设计对话").click();
  await page.getByText("引用项目文档", { exact: true }).click();
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const viewport = page.getByLabel("设计三维视口", { exact: true });
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await viewport.boundingBox())!;
  await viewport.click({ position: { x: width / 2, y: height / 2 } });
  if (secondFace) await viewport.click({position:{x:width*.60,y:height/2}});
  await button(page, "将当前选区加入本轮").click();
  const pins = page.getByLabel("本轮文档引用");
  await expect(pins).toContainText("+Z");
  const selector = page.getByLabel("参考文档", { exact: true });
  await selector.selectOption("assembly/" + model.top.id);
  await page.getByLabel("装配实例路径").selectOption("left/slide");
  await button(page, "将当前选区加入本轮").click();
  await expect(pins).toContainText("左工位 / 动爪");
  await selector.selectOption("drawing/" + model.drawing.id);
  await page.getByLabel("对话图纸页").selectOption("2");
  await button(page, "拾取尺寸 length").click();
  await button(page, "将当前选区加入本轮").click();
  await expect(pins).toContainText("第 2 页 · length · 24");
}

async function send(page: Page, prompt: string, status = 202) {
  const record = page.waitForResponse(response => response.request().method() === "POST" && /\/api\/design\/threads\/[\w-]+\/turns$/.test(response.url()));
  await page.getByRole("textbox", { name: "设计要求" }).fill(prompt);
  await button(page, "发送").click();
  const response = await record;
  expect(response.status(), await response.text()).toBe(status);
  return response.json();
}

test("E76A retains the three exact references, rejects a stale face and restores the drawing selection on reopen", async ({ page, request }) => {
  const model = await fixture(request);
  await prepare(page, model);
  await saveRevision(request, model.root, model.plate, 1);
  await send(page, "检查这三个参考。", 409);
  await expect(page.getByRole("alert")).toContainText("修订 2");
  await button(page, "移除引用 " + model.project.name).click();
  await page.getByLabel("参考文档", { exact: true }).selectOption("part/" + model.project.id);
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const viewport = page.getByLabel("设计三维视口", { exact: true });
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await viewport.boundingBox())!;
  await viewport.click({ position: { x: width / 2, y: height / 2 } });
  await button(page, "将当前选区加入本轮").click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("修订 2");
  const turn = await send(page, "检查这三个参考。");
  expect(turn.context.references).toHaveLength(3);
  expect(turn.context.part).toMatchObject({ revision: 2, selections: [{ kind: "face", reference: { source: "solid", side: "+Z" } }] });
  expect(turn.context.assembly.selections[0]).toMatchObject({ path: ["left", "slide"], document: { project_id: model.project.id, revision: 1 } });
  expect(turn.context.drawing.selections[0]).toMatchObject({ page: 2, annotation: "length", measured: { value_mm: 24 } });
  await page.reload();
  const history = page.getByLabel("随消息发送的文档引用");
  await expect(history).toContainText("左工位 / 动爪");
  await history.getByRole("button", { name: "回看 检验图" }).click();
  await expect(page.getByLabel("对话图纸页")).toHaveValue("2");
  await expect(page.locator("text.picked-dimension")).toHaveText("24");
  await history.getByRole("button", { name: "再次引用 检验图" }).click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("第 2 页 · length · 24");
});

test("E76D repairs one cut-away pick in place, retains the matched pick and other documents, and detects a second concurrent save", async ({page,request})=>{
  test.setTimeout(180_000);
  const model=await fixture(request);
  const capture=page.waitForResponse(r=>r.url().endsWith("/references/preview") && r.request().postDataJSON()?.references[0].selections.length===2);
  await prepare(page,model,true);
  const [old]=await (await capture).json();
  expect(old.picks).toHaveLength(2);
  const [x,y]=old.picks[1].point;
  expect(Math.hypot(x-old.picks[0].point[0],y-old.picks[0].point[1])).toBeGreaterThan(2);
  const changed={features:[{...model.plate.features[0],openings:[{kind:"circle",center:[x,y],diameter:3}]},
    {...model.plate.features[1],distance:14}],outputs:["solid"]};
  await saveRevision(request,model.root,changed,1);
  const prompt="核对我选定的两个点和另外两份文档。";
  await send(page,prompt,409);
  const pins=page.getByLabel("本轮文档引用");
  await pins.getByRole("button",{name:"核对新版引用 "+model.project.name}).click();
  const panel=page.getByRole("region",{name:"核对新版引用",exact:true});
  await expect(panel).toContainText("修订 1 → 2");
  await expect(panel.getByRole("listitem").nth(0)).toContainText("已匹配");
  await expect(panel.getByRole("listitem").nth(1)).toContainText("切除");
  await expect(page.locator(".viewport-marks span").filter({hasText:"面 1"})).toHaveCount(1);
  await expect(button(page,"发送")).toBeDisabled();
  async function replaceCutAway(){
    await panel.getByRole("button",{name:"重选第 2 项"}).click();
    await button(page,"俯视").click();
    const view=page.getByLabel("设计三维视口",{exact:true});
    await expect(view).toHaveAttribute("aria-busy","false");
    const box=(await view.boundingBox())!;
    await view.click({position:{x:box.width*.43,y:box.height/2}});
    await panel.getByRole("button",{name:"采用所选面替换第 2 项"}).click();
    await expect(panel.getByRole("listitem").nth(1)).toContainText("已重选");
    await expect(page.locator(".viewport-marks span").filter({hasText:"面 2"})).toHaveCount(1);
  }
  await replaceCutAway();
  await page.reload();
  await expect(panel.getByRole("listitem").nth(1)).toContainText("已重选");
  await expect(page.getByRole("textbox",{name:"设计要求"})).toHaveValue(prompt);
  await expect(pins).toContainText("左工位 / 动爪");
  await saveRevision(request,model.root,{...changed,features:[changed.features[0],{...changed.features[1],distance:16}]},2);
  await panel.getByRole("button",{name:"使用这组新版引用"}).click();
  await expect(page.getByRole("alert")).toContainText("修订 3");
  await expect(pins).toContainText("修订 1");
  await panel.getByRole("button",{name:"重新核对当前修订"}).click();
  await expect(panel).toContainText("修订 1 → 3");
  await replaceCutAway();
  await panel.getByRole("button",{name:"使用这组新版引用"}).click();
  await expect(pins).toContainText("修订 3");
  await expect(pins).toContainText("左工位 / 动爪");
  await expect(pins).toContainText("第 2 页 · length · 24");
  await expect(page.getByRole("textbox",{name:"设计要求"})).toHaveValue(prompt);
  const accepted=await send(page,prompt);
  expect(accepted.context.references).toHaveLength(3);
  const [first,second]=accepted.context.part.picks;
  expect(first.point[0]).toBeCloseTo(old.picks[0].point[0],4);
  expect(first.point[2]).toBeCloseTo(16,4);
  expect(second.point[2]).toBeCloseTo(16,4);
  expect(Math.abs(second.point[0]-x)).toBeGreaterThan(2);
  expect(accepted.context.assembly.revision).toBe(1);
  expect(accepted.context.drawing.revision).toBe(1);
  await page.reload();
  await expect(page.getByLabel("随消息发送的文档引用")).toContainText("修订 3");
});

test("E76E real dialogue reuses an older face after the plate gets thicker, drills the new top and reopens the original",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires a real planner");
  test.setTimeout(330_000);
  const model=await fixture(request);
  await enter(page);await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(model.project.id);
  await button(page,"设计对话").click();await button(page,"俯视").click();await button(page,"拾取面").click();
  const viewport=page.getByLabel("设计三维视口",{exact:true});
  await expect(viewport).toHaveAttribute("aria-busy","false");const box=(await viewport.boundingBox())!;
  await viewport.click({position:{x:box.width*.5,y:box.height*.5}});
  const first=await send(page,"请检查当前这个零件的外形尺寸和体积，保持原样。");
  expect(first.context.part.selections[0].reference.side).toBe("+Z");
  await expect.poll(async()=> (await data(request,"/api/design/threads/"+first.thread_id)).turns[0].state,{timeout:100_000}).toBe("ready");
  await saveRevision(request,model.root,{...model.plate,features:[model.plate.features[0],{...model.plate.features[1],distance:14}]},1);
  await page.reload();
  const historical=designTurns(page).first();
  await historical.getByRole("button",{name:"核对本轮选区的新版"}).click();
  const panel=page.getByRole("region",{name:"核对新版引用",exact:true});await expect(panel).toContainText("修订 1 → 2");
  await panel.getByRole("button",{name:"使用这组新版引用"}).click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("修订 2");
  const next=await send(page,"在本轮重新核对的这个顶面中心钻一个直径 6 mm 的通孔，保持 40 × 24 × 14 mm 板外形不变。先给我确认，再交付成品 STEP。");
  expect(next.thread_id).toBe(first.thread_id);expect(next.context.part.selections[0].point_mm[2]).toBeCloseTo(14,5);
  const last=designTurns(page).last();
  await last.getByRole("button",{name:"确认并保存"}).click({timeout:110_000});
  await expect(last).toContainText("已保存 · 修订 3");
  const part=await data(request,model.root+"/revisions/3");
  expect(part.measurements.volume).toBeCloseTo(40*24*14-Math.PI*9*14,4);
  expect(part.measurements.size).toEqual([40,24,14]);
  const step=await request.get(model.root+"/revisions/3/export/step",{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(step.ok()).toBeTruthy();expect(await step.text()).toMatch(/CYLINDRICAL_SURFACE/);
  await historical.getByRole("button",{name:"回看本轮选区"}).click();
  await expect(page.getByRole("heading",{name:/修订 1 · 引用回看/})).toBeVisible();
  const history=await data(request,"/api/design/threads/"+first.thread_id);
  expect(history.turns[0].context.part.selections[0].point_mm[2]).toBeCloseTo(8,5);
  expect(history.turns[1].context.part.revision).toBe(2);
});

test("E76F follows a picked NURBS material point after a pole moves and both UV intervals change",async({page,request})=>{
  test.setTimeout(160_000);
  const project=await data(request,"/api/projects",{name:"造型面 "+randomUUID().slice(0,8)});
  const root="/api/projects/"+project.id;
  const document=(lift:number,bounds:number[])=>({features:[
    {kind:"surface_control_net",id:"net",degrees:[2,2],poles:[0,5,10].map(x=>[0,5,10].map(y=>[x,y,x===5?2:0]))},
    {kind:"surface_pole_edit",id:"sculpt",surface:"net",u:2,v:2,displacement:[0,0,lift]},
    {kind:"surface_reparameterize",id:"skin",surface:"sculpt",bounds}],outputs:["skin"]});
  await saveRevision(request,root,document(1,[2,8,-3,7]));
  await enter(page);await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(project.id);
  await button(page,"设计对话").click();await page.getByText("引用项目文档",{exact:true}).click();
  await button(page,"俯视").click();await button(page,"拾取面").click();
  const view=page.getByLabel("设计三维视口",{exact:true});
  await expect(view).toHaveAttribute("aria-busy","false");const box=(await view.boundingBox())!;
  await view.click({position:{x:box.width*.54,y:box.height*.52}});
  const capture=page.waitForResponse(r=>r.url().endsWith("/references/preview"));
  await button(page,"将当前选区加入本轮").click();
  const [old]=await (await capture).json();
  const [x,y,z]=old.selections[0].point_mm;
  await saveRevision(request,root,document(9,[5,35,10,20]),1);
  const reply=page.waitForResponse(r=>r.url().endsWith("/references/repair"));
  await page.getByLabel("本轮文档引用").getByRole("button",{name:"核对新版引用 "+project.name}).click();
  const [row]=(await (await reply).json()).items;
  const u=x/10,v=y/10,expected=z+8*(2*u*(1-u))*(2*v*(1-v));
  expect(row.pick.point[0]).toBeCloseTo(x,5);expect(row.pick.point[1]).toBeCloseTo(y,5);
  expect(row.pick.point[2]).toBeCloseTo(expected,5);
  await page.getByRole("region",{name:"核对新版引用",exact:true}).getByRole("button",{name:"使用这组新版引用"}).click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("修订 2");
  const turn=await send(page,"检查这个调整后的自由曲面。");
  expect(turn.context.part.selections[0].surface.type).toBe("bspline");
  expect(turn.context.part.selections[0].point_mm[2]).toBeCloseTo(expected,5);
  expect(turn.context.part.revision).toBe(2);
});

test("E76G rejects a face-interior edge click before adding a chip and repairs a direct unsent selection after a concurrent save",async({page,request})=>{
  test.setTimeout(140_000);
  const model=await fixture(request);
  await enter(page);await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(model.project.id);
  await button(page,"设计对话").click();await button(page,"俯视").click();await button(page,"拾取边").click();
  const view=page.getByLabel("设计三维视口",{exact:true});await expect(view).toHaveAttribute("aria-busy","false");
  const box=(await view.boundingBox())!, center={x:box.width/2,y:box.height/2};
  await view.click({position:center});
  await expect(page.getByRole("alert")).toContainText("可见边");
  await expect(page.getByLabel("本轮参考几何")).toHaveCount(0);
  await button(page,"拾取面").click();await view.click({position:center});
  await expect(page.getByLabel("本轮参考几何")).toContainText("移除 面");
  await saveRevision(request,model.root,{...model.plate,features:[model.plate.features[0],{...model.plate.features[1],distance:11}]},1);
  const prompt="检查这个面的新版。";await send(page,prompt,409);
  await button(page,"核对刚才的选区").click();
  const panel=page.getByRole("region",{name:"核对新版引用",exact:true});
  await expect(panel).toContainText("修订 1 → 2");
  await panel.getByRole("button",{name:"使用这组新版引用"}).click();
  const turn=await send(page,prompt);
  expect(turn.context.part.selections[0].point_mm[2]).toBeCloseTo(11,5);
  expect((await data(request,"/api/design/threads/"+turn.thread_id)).turns).toHaveLength(1);
});

test("E76H snaps a near-silhouette edge click to the real top rim of the solid",async({page,request})=>{
  const model=await fixture(request);
  await enter(page);await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(model.project.id);
  await button(page,"设计对话").click();await button(page,"拾取边").click();
  const view=page.getByLabel("设计三维视口",{exact:true});
  await expect(view).toHaveAttribute("aria-busy","false");await button(page,"俯视").click();
  const box=(await view.boundingBox())!;
  const tangent=Math.tan(19*Math.PI/180);
  const distance=Math.hypot(40,24,8)*.5/Math.sin(Math.atan(tangent*Math.min(1,box.width/box.height)))*1.15;
  const rimX=box.width/2+20*box.height/(2*tangent*(distance-4));
  await view.click({position:{x:rimX+2,y:box.height/2}});
  await expect(page.getByLabel("本轮参考几何")).toContainText("移除 边");
  const turn=await send(page,"量这条边。");
  const edge=turn.context.part.selections[0];
  expect(edge.reference.adjacent.map((face:{side:string})=>face.side).sort()).toEqual(["+X","+Z"]);
  expect(edge.point_on_edge[0]).toBeCloseTo(20,5);
  expect(edge.point_on_edge[2]).toBeCloseTo(8,5);
  expect(turn.context.part.picks[0].point).toEqual(edge.point_on_edge);
});

test("E02A restores a private unsent three-document message on another browser session and resolves two-tab edits",async({page,browser,request})=>{
  test.setTimeout(210_000);
  const model=await fixture(request);
  await prepare(page,model);
  const text="请在核对后修改夹具的工位间隙，目标 15 mm。";
  await page.getByLabel("本轮编辑目标").selectOption("assembly/"+model.top.id);
  await page.getByLabel("设计要求",{exact:true}).fill(text);
  await page.getByRole("checkbox",{name:"校验通过后直接保存",exact:true}).check();
  const id=await page.evaluate(()=>sessionStorage.getItem("vibecatia-design-thread"));
  const path="/api/design/threads/"+id;
  await expect.poll(async()=>(await data(request,path+"/draft")).content?.saveWhenValid).toBe(true);
  expect((await data(request,path)).turns).toHaveLength(0);
  const context=await browser.newContext();const other=await context.newPage();
  try {
    await enter(other);
    await other.getByLabel("打开设计对话").selectOption(id!);
    await expect(other.getByLabel("设计要求",{exact:true})).toHaveValue(text);
    const pins=other.getByLabel("本轮文档引用");
    await expect(pins).toContainText("左工位 / 动爪");
    await expect(pins).toContainText("第 2 页 · length · 24");
    await expect(other.getByLabel("本轮编辑目标")).toHaveValue("assembly/"+model.top.id);
    await expect(other.getByRole("checkbox",{name:"校验通过后直接保存",exact:true})).toBeChecked();
    await other.getByLabel("设计要求",{exact:true}).fill("第二个窗口的要求");
    await expect.poll(async()=>(await data(request,path+"/draft")).content?.prompt).toBe("第二个窗口的要求");
    await page.getByLabel("设计要求",{exact:true}).fill("我在第一个窗口继续写");
    const conflicts=page.getByRole("group",{name:"对话草稿冲突"});
    await expect(conflicts).toContainText("第二个窗口的要求");
    await expect(button(page,"发送")).toBeDisabled();
    await conflicts.getByRole("button",{name:"保留此页草稿"}).click();
    await expect.poll(async()=>(await data(request,path+"/draft")).content?.prompt).toBe("我在第一个窗口继续写");
    await other.getByLabel("设计要求",{exact:true}).fill("第二个窗口尚未采用的修改");
    await other.getByRole("button",{name:"采用服务器草稿"}).click();
    await expect(other.getByLabel("设计要求",{exact:true})).toHaveValue("我在第一个窗口继续写");
    await button(other,"新对话").click();await expect(other.getByLabel("设计要求",{exact:true})).toHaveValue("");
    await other.getByLabel("打开设计对话").selectOption(id!);
    await expect(other.getByLabel("设计要求",{exact:true})).toHaveValue("我在第一个窗口继续写");
  } finally {await context.close();}
});

test("E02B recovers immediate reload before autosave and attributes the stored face to its original revision",async({page,request})=>{
  test.setTimeout(170_000);
  const model=await fixture(request);await enter(page);await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(model.project.id);await button(page,"设计对话").click();
  await button(page,"俯视").click();await button(page,"拾取面").click();
  const view=page.getByLabel("设计三维视口",{exact:true});await expect(view).toHaveAttribute("aria-busy","false");
  const box=(await view.boundingBox())!;await view.click({position:{x:box.width/2,y:box.height/2}});
  await expect(page.getByLabel("本轮参考几何")).toContainText("面");
  await page.getByLabel("设计要求",{exact:true}).fill("保留原选区并检查板厚");
  await page.reload();
  await expect(page.getByLabel("设计要求",{exact:true})).toHaveValue("保留原选区并检查板厚");
  await expect(page.getByLabel("本轮参考几何")).toContainText("面");
  const id=await page.evaluate(()=>sessionStorage.getItem("vibecatia-design-thread"));
  await expect.poll(async()=>(await data(request,"/api/design/threads/"+id+"/draft")).content?.loose?.picks?.length).toBe(1);
  await button(page,"打开零件工作台").click();
  await button(page,"设计对话").click();
  await expect(page.getByLabel("本轮参考几何")).toContainText("面");
  await saveRevision(request,model.root,{...model.plate,features:[model.plate.features[0],{...model.plate.features[1],distance:15}]},1);
  await page.reload();await expect(page.getByLabel("设计要求",{exact:true})).toHaveValue("保留原选区并检查板厚");
  await expect(button(page,"发送")).toBeDisabled();
  await button(page,"核对刚才的选区").click();
  const panel=page.getByRole("region",{name:"核对新版引用",exact:true});
  await expect(panel).toContainText("修订 1 → 2");
  await panel.getByRole("button",{name:"使用这组新版引用"}).click();
  const sent=await send(page,"检查这份已恢复的选区。");
  expect(sent.context.part.selections[0].point_mm[2]).toBeCloseTo(15,5);
  expect((await data(request,"/api/design/threads/"+id+"/draft")).content).toBeNull();
  await page.reload();await expect(page.getByLabel("设计要求",{exact:true})).toHaveValue("");
  expect((await data(request,"/api/design/threads/"+id)).turns).toHaveLength(1);
});

test("E02C journals offline edits and reconciles a lost send acknowledgement with a newer draft",async({page,request})=>{
  await enter(page);
  const input=page.getByRole("textbox",{name:"设计要求",exact:true});
  await input.fill("为轴套核对材料");
  await expect(page.getByText("草稿已同步",{exact:true})).toBeVisible();
  const id=await page.evaluate(()=>sessionStorage.getItem("vibecatia-design-thread"));
  const path="/api/design/threads/"+id;
  await expect.poll(async()=>(await data(request,path+"/draft")).content?.prompt).toBe("为轴套核对材料");
  const context=page.context();
  await context.setOffline(true);
  await input.fill("核对断网时写的轴套要求");
  await expect(page.getByRole("button",{name:"重试草稿同步"})).toBeVisible();
  await context.setOffline(false);
  await expect.poll(async()=>(await data(request,path+"/draft")).content?.prompt).toBe("核对断网时写的轴套要求");
  const later="继续核对第二个工位";
  let acceptedId="";
  await page.route("**/threads/*/turns",async route=>{
    const response=await route.fetch();
    expect(response.status(),await response.text()).toBe(202);
    acceptedId=(await response.json()).id;
    const next={schema:1,prompt:later,pins:[],editTarget:"",saveWhenValid:false,page:1,repair:null,stale:null};
    await data(request,path+"/draft",{base_version:acceptedId,version:randomUUID(),content:next});
    await route.abort("failed");
  });
  await button(page,"发送").click();
  await expect.poll(()=>acceptedId).not.toBe("");
  await expect(page.getByRole("alert").filter({hasText:/fetch|network|请求|连接/i}).first()).toBeVisible();
  await page.reload();
  await expect(input).toHaveValue(later);
  expect((await data(request,path)).turns.map((t:{id:string})=>t.id)).toEqual([acceptedId]);
  expect(await page.evaluate(()=>Object.keys(sessionStorage).filter(k=>k.startsWith("vibecatia-composer/")))).toEqual([]);
  await context.setOffline(true);await input.fill("当前窗口尚未同步的私有要求");
  await button(page,"断开连接").click();
  expect(await page.evaluate(()=>Object.keys(sessionStorage).filter(k=>k.startsWith("vibecatia-composer/")))).toEqual([]);
});

test("E02E removes a stale loose selection while retaining the prompt and the other pinned document",async({page,request})=>{
  const model=await fixture(request);
  const id=randomUUID();const path="/api/design/threads/"+id;
  await data(request,"/api/design/threads",{id,project_id:model.project.id});
  await data(request,path+"/draft",{base_version:null,version:randomUUID(),content:{
    schema:1,prompt:"请检查总装的工位",pins:[{kind:"assembly",id:model.top.id,name:model.top.name,revision:1,
      picks:[{kind:"component",source:"left",path:["left","slide"]}]}],editTarget:"assembly/"+model.top.id,
    loose:{kind:"part",id:model.project.id,name:model.project.name,revision:1,
      picks:[{kind:"face",source:"solid",point:[0,0,8],normal:[0,0,1]}]},
    saveWhenValid:false,page:1,stale:null,repair:null,
  }});
  await saveRevision(request,model.root,{...model.plate,features:[model.plate.features[0],{...model.plate.features[1],distance:14}]},1);
  await enter(page);await page.getByLabel("打开设计对话").selectOption(id);
  await expect(button(page,"发送")).toBeDisabled();
  await button(page,"移除刚才的选区").click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("左工位 / 动爪");
  await expect(page.getByLabel("设计要求",{exact:true})).toHaveValue("请检查总装的工位");
  const turn=await send(page,"请检查总装的工位");
  expect(turn.context.references.map((r:{id:string})=>r.id)).toEqual([model.top.id]);
  expect(turn.context.edit_target.id).toBe(model.top.id);
});

test("E02D real model edits only the restored nested clamp target and delivers its assembly",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const model=await fixture(request);await prepare(page,model);
  await page.getByLabel("本轮编辑目标").selectOption("assembly/"+model.top.id);
  const input=page.getByRole("textbox",{name:"设计要求",exact:true});
  const prompt="只修改总装中刚才所选滑块所在的左工位，把该实例的 opening 工作位间隙设成 17 mm，保持右工位、夹具源、零件和检验图原状。";
  await input.fill(prompt);await page.reload();
  await expect(input).toHaveValue(prompt);
  await expect(page.getByLabel("本轮编辑目标")).toHaveValue("assembly/"+model.top.id);
  const record=page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/turns"));
  await button(page,"发送").click();
  const response=await record;expect(response.status(),await response.text()).toBe(202);
  const turn=await response.json();
  expect(turn.context.references).toHaveLength(3);
  expect(turn.context.edit_target).toEqual({kind:"assembly",id:model.top.id});
  const last=designTurns(page).last();
  const confirm=last.getByRole("button",{name:"确认并保存"});
  await expect(confirm).toBeEnabled({timeout:95_000});await confirm.click();
  await expect(last).toContainText("已保存 · 修订 2");
  await page.reload();await expect(designTurns(page).last()).toContainText("已保存 · 修订 2");
  const leaves:{path:string[];translation:number[]}[]=await data(request,model.assembly+"/revisions/2/occurrences");
  for(const [station,expected] of [["left",17],["right",30]] as const){
    const at=(member:string)=>leaves.find(leaf=>leaf.path.join("/")===station+"/"+member)!.translation[0];
    expect(at("slide")-at("base")-40).toBeCloseTo(expected,5);
  }
  for(const path of [model.root,model.drawingPath,model.root+"/assemblies/"+model.clamp.id]){
    expect((await data(request,path)).current_revision).toBe(1);
  }
  const step=await request.get(model.assembly+"/revisions/2/export/step",{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(step.ok(),await step.statusText()).toBe(true);expect(await step.text()).toContain("ISO-10303-21");
});

test("E76B real model cuts the referenced face, sets one clamp gap and tolerances the selected second-page dimension", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires the isolated real model service");
  test.setTimeout(460_000);
  const model = await fixture(request);
  await prepare(page, model);
  const prompt = "在这个面中心打一个直径 6 mm 的通孔，保留外形尺寸和已有图纸、装配及其来源。只修改选中的零件。";
  await page.getByLabel("本轮编辑目标").selectOption("part/" + model.project.id);
  const turn = await send(page, prompt);
  const latest = designTurns(page).last();
  async function confirm() {
    const apply = latest.getByRole("button", { name: "确认并保存" });
    await expect(apply).toBeEnabled({ timeout: 95_000 });
    await apply.click();
    await expect(latest).toContainText("已保存 · 修订 2");
  }
  await confirm();
  const part = await data(request, model.root + "/revisions/2");
  expect(part.measurements.volume).toBeCloseTo(40 * 24 * 8 - Math.PI * 9 * 8, 4);
  expect((await data(request, model.assembly)).current_revision).toBe(1);
  expect((await data(request, model.drawingPath)).current_revision).toBe(1);
  const first = designTurns(page).first();
  await first.getByRole("button", { name: "再次引用 总装" }).click();
  await page.getByLabel("本轮编辑目标").selectOption("assembly/" + model.top.id);
  expect((await send(page, "把刚才选中的这个滑块的工位间隙改为 15 mm。在总装里用实例的 opening 工作位驱动，另一个工位和夹具源定义保持原值。")).thread_id).toBe(turn.thread_id);
  await confirm();
  const leaves: { path: string[]; translation: number[] }[] = await data(request, model.assembly + "/revisions/2/occurrences");
  function gap(station: string) {
    const x = (member: string) => leaves.find(leaf => leaf.path.join("/") === station + "/" + member)!.translation[0];
    return x("slide") - x("base") - 40;
  }
  expect(gap("left")).toBeCloseTo(15, 5);
  expect(gap("right")).toBeCloseTo(30, 5);
  expect((await data(request, model.root + "/assemblies/" + model.clamp.id)).current_revision).toBe(1);
  await first.getByRole("button", { name: "再次引用 检验图" }).click();
  await page.getByLabel("本轮编辑目标").selectOption("drawing/" + model.drawing.id);
  expect((await send(page, "把这条尺寸标注改为对称公差 ±0.2 mm，仅修改引用的图纸页中的这一条。保留两个页面并维持图纸固定源修订。")).thread_id).toBe(turn.thread_id);
  await confirm();
  const drawing = await data(request, model.drawingPath + "/revisions/2");
  expect(drawing.measurements.annotations[0].text).toBe("40");
  expect(drawing.measurements.additional_pages[0].annotations[0]).toMatchObject({ id: "length", value_mm: 24, text: "24 ±0.2" });
  expect((await data(request, model.assembly)).current_revision).toBe(2);
  expect((await data(request, model.root)).current_revision).toBe(2);
});
