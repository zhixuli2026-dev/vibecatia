import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, designTurns, enter, newPart, requireTestDeployment, revision, save } from "./support";

const headers = () => ({Authorization:"Bearer "+requireTestDeployment()});
const full = 2*Math.PI*12*20;
const windowArea = 4*12*(Math.asin(4/12)-Math.asin(2/12));
type Inspection = {openings:{edges:number[];seed_index:number;length_mm:number}[];open_boundaries:{points:number[][]}[]};
function lowerWindow(check:Inspection) {
  return check.openings.findIndex(o=>o.edges.length === 4 && check.open_boundaries[o.seed_index].points[4][2] < 10) + 1;
}

async function barrel(page:Page,request:APIRequestContext) {
  await enter(page);
  const id = await newPart(page, "双窗口外皮 " + randomUUID().slice(0,8));
  const features:Record<string,unknown>[]=[
    {kind:"curve",id:"generator",points:[[12,0,0],[12,0,20]]},
    {kind:"surface_revolve",id:"barrel",curve:"generator",axis:"Z",angle:360},
  ];
  for (const [i,[x,z]] of [[-3,4],[3,12]].entries()) {
    features.push({kind:"curve",id:"outline"+i,closed:true,points:[[x-1,0,z],[x+1,0,z],[x+1,0,z+4],[x-1,0,z+4]]},
      {kind:"surface_extrude",id:"tool"+i,curve:"outline"+i,axis:"Y",distance:16},
      {kind:"surface_trim",id:"window"+i,surface:i?"window0":"barrel",tool:"tool"+i,witness:[0,-12,9]});
  }
  const path="/api/projects/"+id;
  const response=await request.post(path+"/revisions",{headers:headers(),data:{
    base_revision:0,command_id:randomUUID(),document:{features,outputs:["window1"]},
  }});
  expect(response.status(),await response.text()).toBe(201);
  expect((await response.json()).measurements.surface_area).toBeCloseTo(full-2*windowArea,7);
  await page.reload();await button(page,"打开列表").click();
  await page.getByLabel("打开项目",{exact:true}).selectOption(id);
  return {id,path};
}
async function checkRevision(request:APIRequestContext,path:string,n:number,first:string):Promise<Inspection> {
  const response=await request.post(path+"/revisions/"+n+"/surface-continuity",{headers:headers(),data:{first}});
  expect(response.ok(),await response.text()).toBe(true);
  return response.json();
}
function expectUpperWindow(check:Inspection) {
  expect(check.openings).toHaveLength(3);
  expect(check.openings.filter(o=>o.edges.length===1)).toHaveLength(2);
  const window=check.openings.find(o=>o.edges.length===4)!;
  const zs=window.edges.flatMap(i=>check.open_boundaries[i].points.map(pt=>pt[2]));
  expect(Math.min(...zs)).toBeCloseTo(12,6);
  expect(Math.max(...zs)).toBeCloseTo(16,6);
}

test("E42C restores one trimmed window on the exact cylindrical skin and checks the remaining window after STEP import",async({page,request})=>{
  test.setTimeout(150_000);
  const {id,path}=await barrel(page,request);
  await button(page,"模型检查").click();
  await page.getByText("曲面连续性",{exact:true}).click();
  await page.getByLabel("第一曲面",{exact:true}).selectOption("window1");
  await page.getByRole("checkbox",{name:"检查壳内接缝与开边"}).check();
  const reply=page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/surface-continuity"));
  await button(page,"测量曲面连续性").click();
  const check:Inspection=await (await reply).json();
  const n=lowerWindow(check);expect(n).toBeGreaterThan(0);
  await button(page,"定位开口 "+n).click();await button(page,"修补开口 "+n).click();
  await page.getByLabel("修补方式",{exact:true}).selectOption("support");
  await button(page,"应用曲面命令").click();
  const updated=await save(page,id,2);
  expect(updated.measurements.surface_area).toBeCloseTo(full-windowArea,7);
  expectUpperWindow(await checkRevision(request,path,2,updated.document.outputs[0]));
  const step=await request.get(path+"/revisions/2/export/step",{headers:headers()});
  expect(step.ok(),await step.statusText()).toBe(true);
  const bytes=await step.body();
  expect(bytes.toString().match(/ADVANCED_FACE\(/g)).toHaveLength(2);
  const imported=await newPart(page,"E42C 交付外皮 "+randomUUID().slice(0,8));
  await page.getByLabel("STEP 源文件",{exact:true}).setInputFiles({name:"barrel.step",mimeType:"application/octet-stream",buffer:bytes});
  const delivered=await save(page,imported,1);
  expect(delivered.measurements.surface_area).toBeCloseTo(full-windowArea,6);
  expectUpperWindow(await checkRevision(request,"/api/projects/"+imported,1,delivered.document.outputs[0]));
});

test("E42D real dialogue restores the selected lower window on its source cylinder and retains the upper one",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model");
  test.setTimeout(250_000);
  const {id,path}=await barrel(page,request);
  const n=lowerWindow(await checkRevision(request,path,1,"window1"));expect(n).toBeGreaterThan(0);
  await button(page,"设计对话").click();
  const input=page.getByRole("textbox",{name:"设计要求",exact:true});
  await input.fill("检查当前可见的 window1 曲面壳，测量它的全部开口和壳内接缝，暂时保持原状。");await button(page,"发送").click();
  const pick=designTurns(page).last().getByRole("button",{name:"引用开口 "+n,exact:true});
  await expect(pick).toBeVisible({timeout:90_000});await pick.click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("window1");
  const pending=page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/turns"));
  await input.fill("把我刚引用的这个窗口沿原来的圆柱支撑面精确补回并缝合。保留另一个窗口和两个筒口。只显示修好的圆筒外皮，确认后交付 STEP。");
  await button(page,"发送").click();
  const turn=await (await pending).json();
  const confirm=designTurns(page).last().getByRole("button",{name:"确认并保存"});
  await expect(confirm).toBeEnabled({timeout:95_000});await confirm.click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2");
  const updated=await revision(request,id,2);
  expect(updated.document.features.at(-1)).toMatchObject({kind:"surface_cap",construction:"support",
    edge:turn.context.part.selections[0].reference});
  expect(updated.measurements.surface_area).toBeCloseTo(full-windowArea,7);
  expectUpperWindow(await checkRevision(request,path,2,updated.document.outputs[0]));
  await page.reload();
  await expect(designTurns(page)).toHaveCount(2);
  const delivery=page.waitForEvent("download");
  await designTurns(page).last().getByRole("button",{name:"下载 STEP",exact:true}).click();
  const file=await delivery;
  expect(file.suggestedFilename()).toBe("revision-2.step");
  const exchange=await readFile((await file.path())!,"utf8");
  expect(exchange.match(/ADVANCED_FACE\(/g)).toHaveLength(2);
  expect(exchange).toContain("CYLINDRICAL_SURFACE");
  expect((await checkRevision(request,path,1,"window1")).openings).toHaveLength(4);
});
