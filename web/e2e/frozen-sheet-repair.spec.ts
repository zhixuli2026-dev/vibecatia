import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, designTurns, enter, newPart, requireTestDeployment, revision, save } from "./support";

const headers = () => ({Authorization: "Bearer " + requireTestDeployment()});
const label = (page: Page, name: string) => page.getByLabel(name, {exact: true});
const area = 250 - 4 * 20 / 19.9;

function outline(id: string, x0: number, x1: number, y0 = 0, y1 = 10) {
  return {kind:"curve", id, closed:true, points:[[x0,y0,0],[x1,y0,0],[x1,y1,0],[x0,y1,0]]};
}

async function panel(page: Page) {
  await enter(page);
  const id = await newPart(page, "带定位边的拼板 " + randomUUID().slice(0,8));
  const features = [
    outline("fixed_loop",-5,0), {kind:"surface_fill",id:"support",curve:"fixed_loop"},
    outline("near_loop",.1,10), {kind:"surface_fill",id:"near",curve:"near_loop"},
    outline("far_loop",10,20), outline("cutout",14,16,4,6),
    {kind:"surface_fill",id:"far",curve:"far_loop",inner_curves:["cutout"]},
    {kind:"surface_join",id:"panel",surfaces:["near","far"]},
  ];
  const r = await page.request.post("/api/projects/"+id+"/revisions",{headers:headers(),data:{
    command_id:randomUUID(),base_revision:0,document:{features,outputs:["support","panel"]}}});
  expect(r.status(),await r.text()).toBe(201);
  await page.reload();await button(page,"打开列表").click();
  await label(page,"打开项目").selectOption(id);
  return id;
}

async function repair(page: Page, limit: number, registrationX = 20) {
  await button(page,"线框与曲面").click();
  await label(page,"线框或曲面命令").selectOption("surface_heal");
  for (const [field,value] of [["固定边来源","support"],["固定边定位","x_max"],
                              ["移动边来源","panel"],["移动边定位","x_min"]]) {
    await label(page,field).selectOption(value);
  }
  await page.getByRole("checkbox",{name:"冻结移动片体上的边"}).check();
  await button(page,"拾取冻结边").click();await button(page,"俯视").click();
  const canvas=label(page,"曲面选取三维视口");
  await expect(canvas).toHaveAttribute("aria-busy","false");
  const {width,height}=(await canvas.boundingBox())!;
  const tangent=Math.tan(19*Math.PI/180);
  const distance=Math.hypot(25,10)/2/Math.sin(Math.atan(tangent*Math.min(1,width/height)))*1.15;
  const pixels=height/(2*tangent*distance);
  await canvas.click({position:{x:width/2+(registrationX-.01-7.5)*pixels,y:height/2}});
  await expect(label(page,"冻结边定位")).toHaveValue("picked");
  await label(page,"最大修复位移 mm").fill(String(limit));
  await button(page,"应用曲面命令").click();
  return (await page.locator(".selection").filter({hasText:/^选中 · /}).innerText()).split(" · ")[1];
}

test("E42H closes the gap with a picked frozen rail, handles an insufficient allowance and reads back the sewn panel",async({page,request})=>{
  test.setTimeout(160_000);
  const id=await panel(page);
  const healed=await repair(page,.05);
  await button(page,"保存修订").click();
  await expect(page.getByRole("alert").filter({hasText:/整个片体的修复位移上界/})).toBeVisible();
  expect((await revision(request,id,1)).document.outputs).toEqual(["support","panel"]);
  await page.locator(".feature-list button").filter({has:page.getByText(healed,{exact:true})}).click();
  await button(page,"编辑曲面特征").click();
  await label(page,"最大修复位移 mm").fill(".11");await button(page,"应用曲面命令").click();
  const saved=await save(page,id,2);
  const report=saved.measurements.frozen_boundary_repairs[healed];
  expect(report.face_count).toBe(2);expect(report.displacement_bound_mm).toBeCloseTo(.1,6);
  expect(report.frozen_deviation_mm).toBeLessThan(1e-6);
  expect(saved.document.features.at(-1).frozen_boundary.edge.source).toBe("panel");
  await expect(page.getByRole("region",{name:"冻结边修复结果"})).toContainText("0.1 mm");
  await button(page,"线框与曲面").click();await label(page,"线框或曲面命令").selectOption("surface_join");
  await label(page,"曲面 1").selectOption("support");
  await label(page,"曲面 2").selectOption(healed);
  await button(page,"应用曲面命令").click();
  const joined=await save(page,id,3);
  expect(joined.measurements.surface_area).toBeCloseTo(area,5);
  const step=await request.get("/api/projects/"+id+"/revisions/3/export/step",{headers:headers()});
  expect(step.ok()).toBe(true);
  const bytes=await step.body();
  const delivery=await newPart(page,"修复件回读 "+randomUUID().slice(0,8));
  await label(page,"STEP 源文件").setInputFiles({name:"panel.step",mimeType:"application/octet-stream",buffer:bytes});
  const back=await save(page,delivery,1);
  expect(back.measurements.surface_area).toBeCloseTo(area,5);
  expect(bytes.toString().match(/ADVANCED_FACE\(/g)).toHaveLength(3);
});

test("E42I edits a frozen multi-face repair in conversation and delivers its fixed revision",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model");
  test.setTimeout(220_000);
  const id=await panel(page);
  const healed=await repair(page,.2,10);
  const previous=await save(page,id,2);
  const original=previous.document.features.at(-1);
  await button(page,"设计对话").click();
  await label(page,"设计要求").fill("把刚才的拼板修复特征 "+healed+
    " 的最大允许位移从 0.2 mm 收紧到 0.11 mm。保持我在片体上冻结的定位边和原来的目标接缝。用修复后的片体与 support 缝合，只显示缝合结果。我确认后交付 STEP。");
  await button(page,"发送").click();
  const message=designTurns(page).last();
  const confirm=message.getByRole("button",{name:"确认并保存"});
  await expect(confirm).toBeEnabled({timeout:100_000});await confirm.click();
  await expect(message).toContainText("已保存 · 修订 3");
  const changed=await revision(request,id,3);
  const feature=changed.document.features.find((f:{id:string})=>f.id===healed);
  expect(feature).toMatchObject({maximum_displacement:.11,fixed:original.fixed,moving:original.moving,frozen_boundary:original.frozen_boundary});
  expect(changed.measurements.frozen_boundary_repairs[healed].displacement_bound_mm).toBeCloseTo(10*(10/9.9-1),5);
  expect(changed.measurements.surface_area).toBeCloseTo(50+(199-4)*10/9.9,5);
  await page.reload();
  const pending=page.waitForEvent("download");
  await designTurns(page).last().getByRole("button",{name:"下载 STEP",exact:true}).click();
  const file=await pending;
  expect((await readFile((await file.path())!,"utf8")).match(/ADVANCED_FACE\(/g)).toHaveLength(3);
  expect((await revision(request,id,2)).document.features.at(-1).maximum_displacement).toBe(.2);
});
