import { expect, test } from "@playwright/test";
import { createHash, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, enter, newPart, requireTestDeployment, save } from "./support";

test("E87 solves two shell meshes, plots the damped response and reopens the earlier beam after a length change",async({page,request})=>{
  test.setTimeout(260_000);
  await enter(page);
  const id=await newPart(page,"E87 薄梁 "+randomUUID().slice(0,8));
  async function setLength(length:number,revision:number) {
    const editor=page.getByLabel("模型定义 JSON",{exact:true});
    if(!await editor.isVisible()) await page.getByText("模型定义",{exact:true}).click();
    await editor.fill(JSON.stringify({parameters:{},features:[
      {id:"outline",kind:"sketch",profiles:[{kind:"rectangle",width:length,height:16}]},
      {id:"beam",kind:"extrude",sketch:"outline",distance:2}],outputs:["beam"]}));
    await button(page,"应用到草稿").click();await save(page,id,revision);
  }
  await setLength(120,1);
  await button(page,"结构分析").click();
  const label=(name:string)=>page.getByLabel(name,{exact:true});
  const endpoint="/api/projects/"+id+"/analysis-runs";
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  const result=page.getByRole("region",{name:"壳模态与扫频结果"});
  async function solve(name:string,size:number,rev:number) {
    await label("分析类型").selectOption("shell_frequency");
    await label("分析名称").fill(name);await label("源零件修订").selectOption(String(rev));
    await label("分析实体").selectOption("beam");await label("网格尺寸 mm").fill(String(size));
    await label("弹性模量 MPa").fill("70000");await label("密度 kg/m³").fill("2700");
    const posted=page.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith(endpoint));
    await button(page,"运行壳模态与扫频").click();const resp=await posted;expect(resp.status()).toBe(202);
    const job=await resp.json();
    await expect(page.getByRole("region",{name:"分析结果"}).getByRole("heading",{name})).toBeVisible();
    await expect(result.getByRole("table",{name:"前两阶法向弯曲频率"})).toBeVisible({timeout:95_000});
    const raw=await request.get(endpoint+"/"+job.id+"/result",{headers});expect(raw.ok()).toBe(true);
    return {id:job.id,...await raw.json()};
  }
  const rough=await solve("粗网格壳",14,1),fine=await solve("细网格壳",7,1);
  const measured=fine.measurements.modes[0].frequency_hz,ref=1.8751041**2/(2*Math.PI*.12**2)*Math.sqrt(70e9*.002**2/(12*2700));
  expect(Math.abs(measured-ref)).toBeLessThan(Math.abs(rough.measurements.modes[0].frequency_hz-ref));
  expect(Math.abs(measured/ref-1)).toBeLessThan(.025);
  expect(fine.measurements.resonances).toHaveLength(2);
  await label("三维振型").selectOption("2");
  await expect(result.getByRole("img",{name:/端部法向频率响应/})).toBeVisible();
  await label("扫频采样点").focus();await page.keyboard.press("End");await expect(result).toContainText("850 Hz ·");
  const download=page.waitForEvent("download");await button(page,"下载壳网格和求解输入 INP").click();
  const bytes=await readFile((await (await download).path())!);expect(createHash("sha256").update(bytes).digest("hex")).toBe(fine.measurements.deck_sha256);
  await button(page,"零件").click();await setLength(150,2);await button(page,"结构分析").click();
  const next=await solve("加长壳梁",7,2);
  expect(next.measurements.modes[0].frequency_hz/measured).toBeCloseTo((120/150)**2,2);
  await page.reload();await button(page,"打开列表").click();
  await label("打开项目").selectOption(id);await button(page,"结构分析").click();
  await page.getByRole("button",{name:/细网格壳 修订 1/}).click();await expect(result).toContainText("120 × 16 × 2");
  const original=await (await request.get(endpoint+"/"+fine.id+"/result",{headers})).json();
  expect(original.deck).toBe(fine.deck);expect(original.sweep).toEqual(fine.sweep);
});

test("E15 compares two real cantilever meshes and retains the source revision for each run", async ({ page, request }) => {
  test.setTimeout(240_000);
  await enter(page);
  const id = await newPart(page, "E15 悬臂梁 " + randomUUID().slice(0, 8));
  await page.getByText("模型定义", { exact: true }).click();
  await page.getByLabel("模型定义 JSON", { exact: true }).fill(JSON.stringify({
    parameters: {},
    features: [
      { id: "beam_section", kind: "sketch", profiles: [{ kind: "rectangle", width: 100, height: 10 }] },
      { id: "beam", kind: "extrude", sketch: "beam_section", distance: 10 },
    ], outputs: ["beam"],
  }));
  await button(page, "应用到草稿").click();
  await save(page, id, 1);
  await button(page, "结构分析").click();
  const analysis = page.getByRole("region", { name: "静力分析工作台" });
  const result = analysis.getByRole("region", { name: "分析结果" });
  const runs = "/api/projects/" + id + "/analysis-runs";
  const headers = { Authorization: "Bearer " + requireTestDeployment() };

  async function solve(name: string, size: number, revision: number) {
    await analysis.getByLabel("分析名称", { exact: true }).fill(name);
    await analysis.getByLabel("源零件修订", { exact: true }).selectOption(String(revision));
    await analysis.getByLabel("分析实体", { exact: true }).selectOption("beam");
    await analysis.getByLabel("网格尺寸 mm", { exact: true }).fill(String(size));
    await analysis.getByLabel("弹性模量 MPa", { exact: true }).fill("210000");
    const reply = page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith(runs));
    await button(page, "运行静力分析").click();
    const queued = await reply;
    expect(queued.status()).toBe(202);
    const run = await queued.json();
    await expect(result).toContainText(`已完成 · 源修订 ${revision}`, { timeout: 95_000 });
    const stored = await request.get(runs + "/" + run.id, { headers, maxRetries: 2 });
    const actual = await stored.json();
    expect(actual.analysis.part_revision).toBe(revision);
    expect(actual.analysis.mesh_size_mm).toBe(size);
    expect(actual.measurements.max_von_mises_mpa).toBeGreaterThan(0);
    for (const [index, force] of [0, 0, -20].entries()) {
      expect(actual.measurements.applied_force_n[index]).toBeCloseTo(force, 8);
    }
    return actual;
  }

  const coarse = await solve("粗网格", 8, 1);
  const fine = await solve("细网格", 5, 1);
  expect(fine.measurements.nodes).toBeGreaterThan(coarse.measurements.nodes);
  const theoretical = 20 * 100 ** 3 / (3 * 210000 * (10 * 10 ** 3 / 12));
  expect(Math.abs(fine.measurements.max_displacement_mm - theoretical) / theoretical).toBeLessThan(0.035);
  const download = page.waitForEvent("download");
  await button(page, "下载分析结果").click();
  const downloaded = await download;
  const report = JSON.parse((await readFile((await downloaded.path())!)).toString());
  expect(JSON.stringify(report)).toContain("gmsh");
  expect(JSON.stringify(report)).toContain("calculix");
  expect(report.measurements.max_displacement_mm).toBeCloseTo(fine.measurements.max_displacement_mm, 8);

  await button(page, "零件").click();
  await page.locator(".feature-list").getByText("beam", { exact: true }).click();
  await button(page, "编辑特征").click();
  await page.getByLabel("拉伸距离 mm", { exact: true }).fill("12");
  await button(page, "应用特征").click();
  await save(page, id, 2);
  await button(page, "结构分析").click();
  await page.getByRole("button", { name: /细网格 修订 1/ }).click();
  await expect(result).toContainText("本结果来自修订 1");
  await button(page, "采用本次输入").click();
  const newRun = await solve("加厚梁", 5, 2);
  expect(newRun.id).not.toBe(fine.id);
  expect(newRun.measurements.max_displacement_mm).toBeLessThan(fine.measurements.max_displacement_mm);
});
