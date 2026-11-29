import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, designTurns, enter, newPart, requireTestDeployment, revision, save } from "./support";

const area=240-4*Math.PI;
const headers=()=>({Authorization:"Bearer "+requireTestDeployment()});
async function freezeTop(page:Page) {
  await enter(page);
  const id=await newPart(page,"供应商双短边板 "+randomUUID().slice(0,8));
  await page.getByLabel("STEP 源文件",{exact:true}).setInputFiles({name:"supplier.step",mimeType:"application/octet-stream",
    buffer:await readFile(new URL("./fixtures/short-edge-panel.step",import.meta.url))});
  const raw=await save(page,id,1);
  expect(raw.measurements.surface_area).toBeCloseTo(area,6);
  const source=raw.document.outputs[0];
  await button(page,"线框与曲面").click();
  await page.getByLabel("线框或曲面命令",{exact:true}).selectOption("surface_simplify");
  await page.getByLabel("简化方式",{exact:true}).selectOption("edges");
  await button(page,"列出短边").click();
  await expect(page.getByText("阈值内共 2 条边",{exact:true})).toBeVisible();
  const top=page.getByRole("listitem").filter({hasText:"9.975, 12, 0"});
  await top.getByRole("button",{name:/冻结短边/}).click();
  await expect(top.getByRole("button",{name:/已冻结/})).toBeDisabled();
  await button(page,"应用曲面命令").click();
  const tidy=await save(page,id,2);
  const feature=tidy.document.outputs[0];
  expect(tidy.measurements.short_edge_repairs[feature]).toMatchObject({
    original_edges:9,result_edges:7,protected_edges:1,original_short_edges:2,remaining_short_edges:1});
  expect(tidy.measurements.surface_area).toBeCloseTo(area,6);
  const report=page.getByRole("region",{name:"短边处理结果"});
  await expect(report).toContainText("9 → 7");
  return {id,source,feature,original:tidy.document.features.at(-1)};
}

test("E42E freezes a short registration edge on imported STEP and retains it through cleanup and delivery",async({page,request})=>{
  test.setTimeout(150_000);
  const {id,feature}=await freezeTop(page);
  const path="/api/projects/"+id+"/revisions/2";
  const artifact=await request.get(path+"/export/step",{headers:headers()});
  expect(artifact.ok()).toBe(true);
  const bytes=await artifact.body();
  expect(bytes.toString().match(/EDGE_CURVE\(/g)).toHaveLength(7);
  const imported=await newPart(page,"交付短边复检 "+randomUUID().slice(0,8));
  await page.getByLabel("STEP 源文件",{exact:true}).setInputFiles({name:"repaired.step",mimeType:"application/octet-stream",buffer:bytes});
  const delivery=await save(page,imported,1);
  expect(delivery.measurements.surface_area).toBeCloseTo(area,6);
  const check=await request.post("/api/projects/"+imported+"/revisions/1/short-edges",{headers:headers(),
    data:{surface:delivery.document.outputs[0], maximum_length_mm:.1}});
  expect(check.ok(),await check.text()).toBe(true);
  const result=await check.json();
  expect(result.total).toBe(1);
  expect(result.items[0].length_mm).toBeCloseTo(.05,7);
  expect(result.items[0].point_mm[0]).toBeCloseTo(9.975,7);
  expect(result.items[0].point_mm[1]).toBeCloseTo(12,7);
  expect((await revision(request,id,2)).document.outputs).toEqual([feature]);
});

test("E42F changes the short-edge threshold in a real conversation while preserving the registered boundary",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model");
  test.setTimeout(240_000);
  const {id,feature,original}=await freezeTop(page);
  await button(page,"设计对话").click();
  await page.getByRole("textbox",{name:"设计要求",exact:true}).fill(
    "编辑当前短边处理特征 "+feature+"，把短边最大长度从 0.1 mm 改成 0.02 mm。原来冻结的那条定位边、已有的孔和源曲面都保持原状。只显示编辑后的片体，先让我确认，然后交付 STEP。");
  await button(page,"发送").click();
  const turn=designTurns(page).last();
  const confirm=turn.getByRole("button",{name:"确认并保存"});
  await expect(confirm).toBeEnabled({timeout:95_000});await confirm.click();
  await expect(turn).toContainText("已保存 · 修订 3");
  const changed=await revision(request,id,3);
  const updated=changed.document.features.find((f:{id:string})=>f.id===feature);
  expect(updated.short_edge_length).toEqual(.02);
  expect(updated.protected_edges).toEqual(original.protected_edges);
  expect(changed.measurements.short_edge_repairs[feature]).toMatchObject({result_edges:9,remaining_short_edges:0});
  await page.reload();
  const pending=page.waitForEvent("download");
  await designTurns(page).last().getByRole("button",{name:"下载 STEP",exact:true}).click();
  const file=await pending;
  expect((await readFile((await file.path())!,"utf8")).match(/EDGE_CURVE\(/g)).toHaveLength(9);
});
