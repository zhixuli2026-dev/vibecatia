import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { unzipSync } from "three/addons/libs/fflate.module.js";
import { button, designTurns, enter, newPart, requireTestDeployment, save } from "./support";

const label = (page: Page, title: string) => page.getByLabel(title, { exact: true });

async function data(request: APIRequestContext, path: string, payload?: unknown) {
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const response = payload === undefined ? await request.get(path, { headers, maxRetries: 2 }) : await request.post(path, { headers, data: payload });
  expect(response.ok(), await response.text()).toBe(true);
  return response.json();
}

function dxfEntities(file: string) {
  const lines = file.trimEnd().split(/\r?\n/).map(line => line.trim());
  const pairs = Array.from({ length: Math.floor(lines.length / 2) }, (_, i) => [lines[2 * i], lines[2 * i + 1]]);
  const start = pairs.findIndex(([code, name]) => code === "2" && name === "ENTITIES");
  const end = pairs.findIndex(([code, name], index) => index > start && code === "0" && name === "ENDSEC");
  expect(start).toBeGreaterThan(0);
  expect(end).toBeGreaterThan(start);
  const output: { type: string; attrs: Record<string, string[]> }[] = [];
  for (const [code, value] of pairs.slice(start + 1, end)) {
    if (code === "0") output.push({ type: value, attrs: {} });
    else (output.at(-1)!.attrs[code] ??= []).push(value);
  }
  return output;
}

function plate(width = 40, height = 20, distance = 6) {
  return { features: [{ id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width, height }] },
    { id: "solid", kind: "extrude", sketch: "profile", distance }], outputs: ["solid"] };
}

function moldPartingNet(id: string, extent: number) {
  return { id, kind: "surface_control_net", degrees: [2, 1],
    poles: [[-25, 4.25], [0, 1.75], [25, 4.25]].map(([x, z]) => [-extent, extent].map(y => [x, y, z])) };
}

async function seed(request: APIRequestContext, name: string, document: unknown) {
  const project = await data(request, "/api/projects", { name: name + " " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + project.id;
  await data(request, root + "/revisions", { base_revision: 0, command_id: randomUUID(), document });
  return { project, root };
}

async function open(page: Page, id: string, workspace: string) {
  await enter(page);
  await button(page, "打开列表").click();
  await label(page, "打开项目").selectOption(id);
  if (workspace !== "零件") await button(page, workspace).click();
}

test("E87B real conversation solves the selected beam and changes only damping on a follow-up",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {project,root}=await seed(request,"E87 对话薄梁",plate(120,16,2));
  await open(page,project.id,"零件");
  await page.locator(".feature-list").getByText("solid",{exact:true}).click();
  await button(page,"设计对话").click();
  async function ask(prompt:string){
    await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    const turn=designTurns(page).last();
    await expect(turn).toContainText(prompt);
    await expect(turn.getByRole("region",{name:"对话壳动力学报告"})).toContainText("求解完成",{timeout:125_000});
    const runs=await data(request,root+"/analysis-runs");
    return data(request,root+"/analysis-runs/"+runs[0].id+"/result");
  }
  const first=await ask("请对当前零件的 solid 薄梁做壳模态和扫频求解。固定 -X 端面，取 +Z 板面，材料弹性模量 70000 MPa、泊松比 0.3、密度 2700 kg/m³。网格 7 mm，法向合力 1 N，模态阻尼比 0.02，2 到 850 Hz，160 个采样点，保留 8 阶。");
  const second=await ask("把刚才那次计算的阻尼比改成 0.04，其余输入原样再算一次。");
  expect(second.input.analysis).toEqual({...first.input.analysis,damping_ratio:.04});
  expect(second.deck).toBe(first.deck);
  expect(second.measurements.resonances[0].amplitude_mm/first.measurements.resonances[0].amplitude_mm).toBeCloseTo(.5,2);
  expect((await data(request,root)).current_revision).toBe(1);
});

for (const shape of ["slot", "ellipse"] as const) {
  test(`E68 ${shape} builds an inclined profile, dimensions it and preserves its analytic size after editing`, async ({ page, request }) => {
    const stock = plate(10, 10, 2);
    const { project } = await seed(request, "E68 定位量规", { ...stock, features: [...stock.features,
      { id: "slope", kind: "datum_plane", tilt: 30, about: "X" }] });
    await open(page, project.id, "零件");
    await button(page, "约束草图").click();
    await label(page, "草图基准").selectOption("slope/XY");
    await label(page, "平面偏移 mm").fill("4");
    await button(page, "添加轮廓点").click();
    await button(page, "添加轮廓点").click();
    await page.getByText("点坐标（mm）", { exact: true }).click();
    await label(page, "p1 X").fill("2");
    await label(page, "p1 Y").fill("3");
    await label(page, "p2 X").fill(shape === "slot" ? "32" : "12");
    await label(page, "p2 Y").fill("3");
    await page.getByText("曲线与构造几何", { exact: true }).click();
    await label(page, "图元类型").selectOption(shape);
    await label(page, shape === "slot" ? "初始半径 mm" : "初始短半轴 mm").fill(shape === "slot" ? "5" : "4");
    await button(page, "添加图元").click();
    await page.getByText("草图编辑工具", { exact: true }).click();
    await label(page, "草图操作").selectOption("auto_dimension");
    await label(page, "操作图元").selectOption(shape + "1");
    await button(page, "执行草图操作").click();
    await expect(page.getByText(/完全约束 · 自由度 0 · 轮廓闭合/)).toBeVisible();
    await button(page, "应用草图").click();
    await button(page, "拉伸").click();
    const first = await save(page, project.id, 2);
    const sketch = first.document.features.find((item: {kind: string}) => item.kind === "constrained_sketch");
    const expectedArea = (axis: number) => shape === "slot" ? 10 * axis + 25 * Math.PI : axis * 4 * Math.PI;
    expect(first.measurements.volume).toBeCloseTo(200 + 6 * expectedArea(shape === "slot" ? 30 : 10), 4);
    expect(sketch).toMatchObject({ offset: 4, support: { kind: "datum_plane", source: "slope" } });
    await page.locator(".feature-list").getByText(sketch.id, { exact: true }).click();
    await button(page, "编辑约束草图").click();
    if (shape === "ellipse") {
      await page.getByText("曲线与构造几何", { exact: true }).click();
      await label(page, "图元约束").selectOption("semi_minor");
      await button(page, "添加图元约束").click();
      await button(page, "求解草图").click();
      await expect(page.getByText(/存在冗余约束 · 自由度 0/)).toBeVisible();
      await button(page, "删除约束 c1").click();
    }
    const active = sketch.constraints.find((item: {kind: string}) => item.kind === (shape === "slot" ? "distance" : "semi_major"));
    await label(page, active.id + " 尺寸 mm").fill(shape === "slot" ? "42" : "12");
    await button(page, "求解草图").click();
    await expect(page.getByText(/完全约束 · 自由度 0 · 轮廓闭合/)).toBeVisible();
    await button(page, "应用草图").click();
    const second = await save(page, project.id, 3);
    expect(second.measurements.volume).toBeCloseTo(200 + 6 * expectedArea(shape === "slot" ? 42 : 12), 4);
    expect(second.measurements.sketches[sketch.id]).toMatchObject({ degrees_of_freedom: 0, conflicts: [], redundant: [] });
  });
}

test("E74A builds a pitched wire and drives its swept section with editable arc-length stations", async ({ page, request }) => {
  const { project, root } = await seed(request, "E74 螺旋导向带", {
    features: [{ kind: "curve", id: "section", points: [[8, 0, 0], [12, 0, 0]] }], outputs: ["section"] });
  await open(page, project.id, "零件");
  await button(page, "线框与曲面").click();
  await label(page, "曲线类型").selectOption("helix");
  await label(page, "螺旋半径 mm").fill("10");
  await label(page, "每圈节距 mm").fill("5");
  await label(page, "螺旋圈数").fill("4");
  await button(page, "应用曲面命令").click();
  const paths = await save(page, project.id, 2);
  const path = paths.document.features.at(-1).id;
  expect(paths.measurements.curve_length - 4).toBeCloseTo(4 * Math.hypot(20 * Math.PI, 5), 4);
  expect(paths.measurements.size[2]).toBeCloseTo(20, 4);
  await button(page, "线框与曲面").click();
  await label(page, "线框或曲面命令").selectOption("surface_sweep");
  await label(page, "截面曲线").selectOption("section");
  await label(page, "路径曲线").selectOption(path);
  await label(page, "截面定向").selectOption("frenet");
  await label(page, "分站缩放规律").check();
  await label(page, "站 2 截面比例").fill("1.6");
  await label(page, "站 3 截面比例").fill("0.75");
  await button(page, "应用曲面命令").click();
  const ribbon = await save(page, project.id, 3);
  const swept = ribbon.document.features.at(-1).id;
  expect(ribbon.measurements.surface_area).toBeGreaterThan(900);
  async function edit(id: string) {
    await page.locator(".feature-list").getByText(id, { exact: true }).click();
    await button(page, "编辑曲面特征").click();
  }
  await edit(path);
  await label(page, "每圈节距 mm").fill("7.5");
  await button(page, "应用曲面命令").click();
  await edit(swept);
  await label(page, "站 2 弧长比例").fill("1");
  await button(page, "应用曲面命令").click();
  await button(page, "保存修订").click();
  await expect(page.getByText(/按弧长递增/).first()).toBeVisible();
  expect((await data(request, root)).current_revision).toBe(3);
  await edit(swept);
  await label(page, "站 2 弧长比例").fill("0.5");
  await label(page, "站 2 截面比例").fill("0.8");
  await button(page, "应用曲面命令").click();
  const revised = await save(page, project.id, 4);
  expect(revised.measurements.size[2]).toBeCloseTo(30, 3);
  expect(revised.measurements.surface_area).toBeLessThan(ribbon.measurements.surface_area);
});

test("E74B deforms a perforated periodic sleeve locally, gates excessive displacement and preserves its seam", async ({ page, request }) => {
  test.setTimeout(180_000);
  await enter(page);
  const id = await newPart(page, "E74 带窗套筒 " + randomUUID().slice(0, 8));
  await button(page, "零件").click();
  const step = await readFile(new URL("./fixtures/periodic-sleeve.step", import.meta.url));
  await label(page, "STEP 源文件").setInputFiles({ name: "periodic-sleeve.step", mimeType: "application/octet-stream", buffer: step });
  const original = await save(page, id, 1);
  expect(original.document.features.at(-1)).toMatchObject({ kind: "step_import", name: "periodic-sleeve.step" });
  await button(page, "线框与曲面").click();
  await label(page, "线框或曲面命令").selectOption("surface_region_deform");
  await label(page, "周期面局部控制点改形").check();
  await label(page, "周期控制点 U").fill("2");
  await label(page, "周期控制点 V").fill("2");
  await label(page, "位移方向轴").selectOption("X");
  await label(page, "变形幅值 mm").fill("1.5");
  await label(page, "全域允许位移 mm").fill("1");
  await label(page, "共享接缝校验").selectOption("g2");
  await button(page, "应用曲面命令").click();
  await button(page, "保存修订").click();
  await expect(page.getByText(/位移上界 1.5 mm 超过 1 mm/).first()).toBeVisible();
  expect((await data(request, "/api/projects/" + id)).current_revision).toBe(1);
  await button(page, "编辑曲面特征").click();
  await label(page, "全域允许位移 mm").fill("1.5");
  await button(page, "应用曲面命令").click();
  const altered = await save(page, id, 2);
  const feature = altered.document.features.at(-1).id;
  const proof = altered.measurements.region_deformations[feature];
  expect(proof).toMatchObject({ periodic_pole: [2, 2], inner_loops: 1, continuity: "g2" });
  expect(Math.max(...proof.periodic_seams.U.derivative_gaps)).toBeLessThan(1e-6);
  expect(Math.abs(altered.measurements.surface_area - original.measurements.surface_area)).toBeGreaterThan(.01);
  await page.locator(".feature-list").getByText(feature, { exact: true }).click();
  const measures = page.getByRole("region", { name: "曲面区域位移" });
  await expect(measures).toContainText("U 周期接缝");
  await expect(measures).toContainText("G2");
  await button(page, "编辑曲面特征").click();
  await label(page, "变形幅值 mm").fill("0.75");
  await button(page, "应用曲面命令").click();
  const revised = await save(page, id, 3);
  expect(revised.measurements.region_deformations[feature]).toMatchObject({ maximum_upper_bound_mm: .75, inner_loops: 1 });
});

for (const overlap of [false, true]) {
  test(`E70 recognizes imported ${overlap ? "intersecting" : "separate"} hole and pocket as editable native cuts`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await enter(page);
    const id = await newPart(page, "E70 外部板件 " + randomUUID().slice(0, 8));
    await button(page, "零件").click();
    const name = overlap ? "recognized-intersection.step" : "recognized-plate.step";
    const file = await readFile(new URL("./fixtures/" + name, import.meta.url));
    await label(page, "STEP 源文件").setInputFiles({ name, mimeType: "application/octet-stream", buffer: file });
    const original = await save(page, id, 1);
    await page.locator(".feature-list").getByText("import1", { exact: true }).click();
    await button(page, "识别孔和型腔").click();
    const recognition = page.getByRole("region", { name: "STEP 特征识别" });
    await expect(recognition).toContainText("Ø6 mm 通孔");
    await expect(recognition).toContainText("18 × 12 mm 矩形盲腔");
    if (overlap) {
      await expect(button(page, "采用识别特征")).toBeDisabled();
      await button(page, "取消识别").click();
      expect((await data(request, "/api/projects/" + id)).current_revision).toBe(1);
      await button(page, "识别孔和型腔").click();
      await label(page, "确认相交切除的重建顺序").check();
    }
    await button(page, "采用识别特征").click();
    const native = await save(page, id, 2);
    expect(native.measurements.volume).toBeCloseTo(original.measurements.volume, 5);
    await button(page, "重新打开").click();
    await page.locator(".feature-list").getByText("recognizedHole1", { exact: true }).click();
    await button(page, "编辑特征").click();
    await label(page, "孔径 mm").fill("8");
    await button(page, "应用特征").click();
    const edited = await save(page, id, 3);
    const pocket = edited.document.features.find((item: {id: string}) => item.id === "recognizedPocket1");
    expect(pocket).toMatchObject({ kind: "pocket", depth: 4 });
    expect(edited.measurements.volume).toBeLessThan(native.measurements.volume);
    if (!overlap) expect(native.measurements.volume - edited.measurements.volume).toBeCloseTo(70 * Math.PI, 5);
    await page.locator(".feature-list").getByText(pocket.id, { exact: true }).click();
    await button(page, "编辑特征").click();
    await label(page, "切除深度 mm").fill("3");
    await button(page, "应用特征").click();
    const shallow = await save(page, id, 4);
    expect(shallow.measurements.volume).toBeGreaterThan(edited.measurements.volume);
    if (!overlap) expect(shallow.measurements.volume - edited.measurements.volume).toBeCloseTo(18 * 12, 5);
    const restore = page.waitForResponse(response => response.url().endsWith("/revisions/1/restore"));
    await page.locator(".revision-list li").filter({ hasText: "修订 1" }).getByRole("button", { name: "恢复" }).click();
    const restored = await (await restore).json();
    expect(restored.document.outputs).toEqual(["import1"]);
    expect(restored.measurements.volume).toBeCloseTo(original.measurements.volume, 5);
  });
}

test("E70B real conversation recognizes intersecting STEP cuts, waits for approval and edits the recovered pocket", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires the isolated real model service");
  test.setTimeout(360_000);
  await enter(page);
  const id = await newPart(page, "E70 对话识别 " + randomUUID().slice(0, 8));
  await button(page, "零件").click();
  const name = "recognized-intersection.step";
  const file = await readFile(new URL("./fixtures/" + name, import.meta.url));
  await label(page, "STEP 源文件").setInputFiles({ name, mimeType: "application/octet-stream", buffer: file });
  const original = await save(page, id, 1);
  await page.locator(".feature-list").getByText("import1", { exact: true }).click();
  await button(page, "设计对话").click();
  await label(page, "校验通过后直接保存").check();
  const latest = designTurns(page).last();
  await label(page, "设计要求").fill("识别刚导入的这块板中已有的孔和矩形盲腔，转为可编辑特征。把已有的 Ø6 通孔改到 Ø8 mm，保留腔深和孔中心。");
  await button(page, "发送").click();
  await expect(latest).toContainText("请核对重建顺序后确认保存", { timeout: 120_000 });
  expect((await data(request, "/api/projects/" + id)).current_revision).toBe(1);
  await latest.getByRole("button", { name: "确认并保存" }).click();
  await expect(latest).toContainText("已保存 · 修订 2");
  const first = await data(request, "/api/projects/" + id + "/revisions/2");
  const hole = first.document.features.find((item: {kind: string}) => item.kind === "holes");
  const pocket = first.document.features.find((item: {kind: string}) => item.kind === "pocket");
  expect(hole.diameter).toBe(8);
  expect(pocket.depth).toBe(4);
  expect(first.measurements.volume).toBeLessThan(original.measurements.volume);
  await label(page, "校验通过后直接保存").check();
  await label(page, "设计要求").fill("继续改刚才识别出的矩形盲腔，只把它的深度从 4 mm 改为 3 mm，通孔保持 Ø8 mm。");
  await button(page, "发送").click();
  await expect(designTurns(page)).toHaveCount(2);
  await expect(latest).toContainText("已保存 · 修订 3", { timeout: 120_000 });
  const next = await data(request, "/api/projects/" + id + "/revisions/3");
  expect(next.document.features.find((item: {id: string}) => item.id === pocket.id).depth).toBe(3);
  expect(next.document.features.find((item: {id: string}) => item.id === hole.id)).toEqual(hole);
  expect(next.measurements.volume).toBeGreaterThan(first.measurements.volume);
});

test("E69A picks a face, edits a metric tapped hole and restores both the hole and its drawing", async ({ page, request }) => {
  const { project, root } = await seed(request, "E69 螺纹底板", plate(40, 30, 24));
  await open(page, project.id, "零件");
  const view = label(page, "CAD 三维视口");
  await expect(view).toHaveAttribute("aria-busy", "false");
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const pick = page.waitForResponse(response => response.url().endsWith("/selection/face"));
  const { width, height } = (await view.boundingBox())!;
  await view.click({ position: { x: width / 2, y: height / 2 } });
  expect((await (await pick).json()).reference).toMatchObject({ source: "solid", side: "+Z" });
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("holes");
  await label(page, "孔径 mm").fill("6.8");
  await label(page, "盲孔").check();
  await label(page, "孔深 mm").fill("18");
  await label(page, "公制内螺纹").check();
  await label(page, "有效螺纹深 mm").fill("12");
  await button(page, "应用特征").click();
  const original = await save(page, project.id, 2);
  const hole = original.document.features.at(-1).id;
  expect(original.measurements.volume).toBeCloseTo(40 * 30 * 24 - Math.PI * 3.4 ** 2 * 18, 5);
  expect(original.measurements.threads[0]).toMatchObject({ bore_diameter: 6.8, bore_depth: 18, nominal_diameter: 8, pitch: 1.25, depth: 12 });

  await button(page, "工程图").click();
  await label(page, "新图纸名称").fill("底板加工图");
  await button(page, "新建图纸").click();
  await label(page, "图纸源模型").selectOption("part:" + project.id);
  await label(page, "俯视图孔径标注").check();
  await button(page, "保存图纸修订").click();
  await expect(page.getByRole("img", { name: "工程图纸预览" })).toContainText("M8×1.25 ↧12");
  const drawingId = await label(page, "打开图纸").inputValue();

  await button(page, "零件").click();
  async function changeDepth(depth: number) {
    await page.locator(".feature-list").getByText(hole, { exact: true }).click();
    await button(page, "编辑特征").click();
    await label(page, "有效螺纹深 mm").fill(String(depth));
    await button(page, "应用特征").click();
  }
  await changeDepth(19);
  await button(page, "保存修订").click();
  await expect(page.getByRole("alert").filter({ hasText: "超过底孔深度" })).toBeVisible();
  expect((await data(request, root + "/revisions/2")).measurements.threads[0].depth).toBe(12);
  await changeDepth(14);
  await save(page, project.id, 3);
  await button(page, "工程图").click();
  await label(page, "打开图纸").selectOption(drawingId);
  await label(page, "图纸源修订").selectOption("3");
  await button(page, "保存图纸修订").click();
  await expect(page.getByRole("img", { name: "工程图纸预览" })).toContainText("M8×1.25 ↧14");
  await button(page, "零件").click();
  await page.getByText("项目包", { exact: true }).click();
  const download = page.waitForEvent("download");
  await button(page, "下载已保存项目包").click();
  const upload = page.waitForResponse(response => response.url().endsWith("/api/projects/import-package"));
  await label(page, "VibeCATIA 项目包").setInputFiles({ name: "tapped-plate.vibecatia", mimeType: "application/zip",
    buffer: await readFile((await (await download).path())!) });
  const imported = await upload;
  expect(imported.status(), await imported.text()).toBe(201);
  const restored = "/api/projects/" + (await imported.json()).id;
  const restoredDrawing = (await data(request, restored + "/drawings"))[0].id;
  for (const [drawingRev, partRev, depth] of [[1, 2, 12], [2, 3, 14]]) {
    const part = await data(request, restored + "/revisions/" + partRev);
    expect(part.document.features.at(-1)).toMatchObject({ diameter: 6.8, depth: 18,
      thread: { nominal_diameter: 8, pitch: 1.25, depth } });
    const sheet = await data(request, restored + "/drawings/" + restoredDrawing + "/revisions/" + drawingRev);
    expect(sheet.measurements.views.find((v: {kind: string}) => v.kind === "top").holes[0].thread).toBe(`M8×1.25 ↧${depth}`);
  }
});

test("E69B selects the solid edge and varies its radius at a middle station", async ({ page, request }) => {
  const { project } = await seed(request, "E69 变半径圆角", plate(32, 26, 24));
  await open(page, project.id, "零件");
  const view = label(page, "CAD 三维视口");
  await expect(view).toHaveAttribute("aria-busy", "false");
  await button(page, "前视").click();
  await button(page, "拾取边").click();
  const { width, height } = (await view.boundingBox())!;
  const tangent = Math.tan(19 * Math.PI / 180);
  const distance = Math.hypot(32, 26, 24) / (2 * Math.sin(Math.atan(tangent * Math.min(1, width / height)))) * 1.15;
  const picked = page.waitForResponse(response => response.url().endsWith("/selection/edge"));
  await view.click({ position: { x: width / 2 + 15.88 * height / (2 * tangent * (distance - 13)), y: height / 2 } });
  expect((await (await picked).json()).reference).toMatchObject({ source: "solid", adjacent: expect.any(Array) });
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("fillet");
  await label(page, "变半径圆角").check();
  await label(page, "终点半径 mm").fill("3");
  await button(page, "添加半径控制点").click();
  await label(page, "控制半径 1 mm").fill("2.25");
  await button(page, "应用特征").click();
  const changed = await save(page, project.id, 2);
  expect(changed.document.features.at(-1)).toMatchObject({ size: 1, end_radius: 3, stations: [{ at: 0.5, radius: 2.25 }] });
  expect(changed.measurements.solid_count).toBe(1);
  expect(changed.measurements.volume).toBeLessThan(32 * 26 * 24);
});

test("E71 drives two occurrences of one saved clamp and restores their distinct working positions", async ({ page, request }) => {
  const { project, root } = await seed(request, "E71 双工位", plate(20, 10, 6));
  const jaw = { kind: "part", project_id: project.id, revision: 1 };
  const clamp = await data(request, root + "/assemblies", { name: "双爪夹具" });
  const gap = { kind: "plane", id: "opening", first: { instance: "base", side: "+X" },
    second: { instance: "slide", side: "-X" }, gap: 2 };
  await data(request, root + "/assemblies/" + clamp.id + "/revisions", { base_revision: 0, command_id: randomUUID(),
    document: { instances: [{ id: "base", name: "定爪", source: jaw, fixed: true },
      { id: "slide", name: "动爪", source: jaw, translation: [22, 0, 0] }], mates: [gap] } });
  await open(page, project.id, "装配");
  await label(page, "新装配名称").fill("两工位钻模");
  await button(page, "新建装配").click();
  await expect(page.getByRole("heading", { name: "两工位钻模" })).toBeVisible();
  const top = await label(page, "打开装配").inputValue();
  const path = root + "/assemblies/" + top;
  await label(page, "组件来源").selectOption("assembly:" + clamp.id);
  for (const [name, travel, shift] of [["左工位", 10, 0], ["右工位", 30, 100]] as const) {
    await button(page, "插入组件").click();
    await label(page, "组件名称").fill(name);
    if (shift) await label(page, "位移 X mm").fill(String(shift));
    await label(page, "固定组件").check();
    await page.getByText("实例工作位", { exact: true }).click();
    await label(page, "驱动 opening").check();
    await label(page, "opening 间隙 mm").fill(String(travel));
  }
  const saved = async (n: number) => {
    await button(page, "保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 " + n, { exact: true })).toBeVisible();
  };
  await saved(1);
  const check = async (path: string, rev: number, left: number) => {
    const row = await data(request, path + "/revisions/" + rev);
    const [a, b] = row.document.instances;
    expect(a.source).toEqual(b.source);
    expect(row.measurements.subassembly_bom).toMatchObject([{ quantity: 2, name: "双爪夹具" }]);
    const leaves: { path: string[]; translation: number[] }[] = await data(request, path + "/revisions/" + rev + "/occurrences");
    const location = (id: string, member: string) => leaves.find(x => x.path.join("/") === id + "/" + member)!.translation[0];
    expect(location(a.id, "slide") - location(a.id, "base") - 20).toBeCloseTo(left, 5);
    expect(location(b.id, "slide") - location(b.id, "base") - 20).toBeCloseTo(30, 5);
  };
  await check(path, 1, 10);
  await page.locator(".assembly-explorer .feature-list").getByRole("button", { name: /左工位/ }).click();
  await page.getByText("实例工作位", { exact: true }).click();
  await label(page, "opening 间隙 mm").fill("15");
  await saved(2);
  await check(path, 2, 15);
  expect((await data(request, root + "/assemblies/" + clamp.id)).current_revision).toBe(1);
  const master = await data(request, root + "/assemblies/" + clamp.id + "/revisions/1");
  expect(master.document.mates[0].gap).toBe(2);
  await button(page, "零件").click();
  await page.getByText("项目包", { exact: true }).click();
  const download = page.waitForEvent("download");
  await button(page, "下载已保存项目包").click();
  const upload = page.waitForResponse(response => response.url().endsWith("/api/projects/import-package"));
  await label(page, "VibeCATIA 项目包").setInputFiles({ name: "clamps.vibecatia", mimeType: "application/zip",
    buffer: await readFile((await (await download).path())!) });
  const imported = await upload;
  expect(imported.status(), await imported.text()).toBe(201);
  const restored = "/api/projects/" + (await imported.json()).id;
  const groups: { id: string; name: string }[] = await data(request, restored + "/assemblies");
  const restoredPath = restored + "/assemblies/" + groups.find(g => g.name === "两工位钻模")!.id;
  await check(restoredPath, 1, 10);
  await check(restoredPath, 2, 15);
});

test("E71G moves a parent stop and resolves the selected clamp against its published face", async ({ page, request }) => {
  test.setTimeout(180_000);
  const { project, root } = await seed(request, "E71 外部止挡", { ...plate(20, 10, 6),
    publications: { "止挡面": { kind: "plane", reference: { source: "solid", side: "-X" } } } });
  const jaw = { kind: "part", project_id: project.id, revision: 1 };
  const clamp = await data(request, root + "/assemblies", { name: "定位夹具" });
  const clampPath = root + "/assemblies/" + clamp.id;
  await data(request, clampPath + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    instances: [{ id: "base", name: "定爪", source: jaw, fixed: true }, { id: "slide", name: "动爪", source: jaw, translation: [22,0,0] }],
    mates: [{ kind: "plane", id: "opening", gap: 2, first: { instance: "base", side: "+X" }, second: { instance: "slide", side: "-X" } }] } });
  const top = await data(request, root + "/assemblies", { name: "双止挡检具" });
  const path = root + "/assemblies/" + top.id;
  const shared = { kind: "assembly", assembly_id: clamp.id, revision: 1 };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "left", name: "左夹具", source: shared, fixed: true },
    { id: "right", name: "右夹具", source: shared, fixed: true, translation: [100,0,0],
      mate_drives: { opening: { kind: "external_plane", target: { instance: "rstop", side: "-X" } } } },
    { id: "lstop", name: "左止挡", source: jaw, fixed: true, translation: [32,0,0] },
    { id: "rstop", name: "右止挡", source: jaw, fixed: true, translation: [150,0,0] },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(top.id);
  const component = (name: string) => page.locator(".assembly-explorer .feature-list").getByRole("button", { name: new RegExp(name) });
  await component("左夹具").click();
  await page.getByText("实例工作位", { exact: true }).click();
  await label(page, "驱动 opening").check();
  await label(page, "opening 驱动方式").selectOption("external");
  await label(page, "opening 外部组件").selectOption("lstop");
  await label(page, "opening 外部参考面").selectOption("named");
  await label(page, "opening 发布平面名称").fill("止挡面");
  await label(page, "opening 参考偏置 mm").fill("2");
  async function check(revision: number, left: number) {
    await button(page, "保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 " + revision, { exact: true })).toBeVisible({ timeout: 60_000 });
    await expect(page.getByLabel("装配测量与明细")).toContainText("left/opening · 求解间隙 " + left + " mm");
    const row = await data(request, path + "/revisions/" + revision);
    expect(row.measurements.external_drives["right/opening"].resolved_gap_mm).toBeCloseTo(30, 5);
    expect(Math.abs(row.measurements.external_drives["left/opening"].residual_mm)).toBeLessThan(1e-5);
    const leaves: { path: string[]; translation: number[] }[] = await data(request, path + "/revisions/" + revision + "/occurrences");
    for (const [station, center] of [["left", 20 + left], ["right", 150]] as const) {
      expect(leaves.find(leaf => leaf.path.join("/") === station + "/slide")!.translation[0]).toBeCloseTo(center, 5);
    }
    expect(row.measurements.subassembly_bom[0].quantity).toBe(2);
  }
  await check(2, 10);
  await component("左止挡").click();
  await label(page, "位移 X mm").fill("37");
  await check(3, 15);
  expect((await data(request, clampPath + "/revisions/1")).document.mates[0].gap).toBe(2);
  expect((await data(request, path + "/revisions/2")).measurements.external_drives["left/opening"].resolved_gap_mm).toBeCloseTo(10, 5);
});

test("E72 scopes counterbored, through and tapped assembly holes to one three-plate fixture", async ({ page, request }) => {
  const { project, root } = await seed(request, "E72 三层板", plate(50, 30, 12));
  const part = { kind: "part", project_id: project.id, revision: 1 };
  const nested = await data(request, root + "/assemblies", { name: "三层夹具" });
  const fixture = { kind: "assembly", assembly_id: nested.id, revision: 1 };
  const component = (id: string, name: string, source: typeof part | typeof fixture, x: number, z: number) =>
    ({ id, name, fixed: true, source, translation: [x, 0, z] });
  const instances = [component("top", "上板", part, 0, 26), component("middle", "中板", part, 0, 13), component("bottom", "下板", part, 0, 0)];
  await data(request, root + "/assemblies/" + nested.id + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances } });
  const head = await data(request, root + "/assemblies", { name: "定位钻模" });
  const path = root + "/assemblies/" + head.id;
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    component("left", "左工位", fixture, 0, 0), component("right", "右工位", fixture, 70, 0), component("guide", "定位板", part, 0, 42)] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(head.id);
  await expect(page.getByText("已保存 · 装配修订 1", { exact: true })).toBeVisible();
  await page.getByText("装配孔加工", { exact: true }).click();
  await button(page, "新建装配孔").click();
  const leafSelect = page.getByRole("combobox", { name: "叶实例", exact: true });
  await leafSelect.selectOption("guide");
  await button(page, "拾取装配孔定位面").click();
  const view = label(page, "装配孔定位三维视口");
  await expect(view).toHaveAttribute("aria-busy", "false");
  await page.locator("details").filter({ has: view }).getByRole("button", { name: "俯视", exact: true }).click();
  const picked = page.waitForResponse(response => response.url().endsWith("/preview/manufacturing/pick"));
  const { width, height } = (await view.boundingBox())!;
  await view.click({ position: { x: width / 2, y: height / 2 } });
  expect(await (await picked).json()).toMatchObject({ path: ["guide"], geometry: { side: "+Z", source: "solid" } });
  await label(page, "孔心 1 U mm").fill("-8");
  await button(page, "添加孔心").click();
  await label(page, "孔心 2 U mm").fill("8");
  for (const id of ["top", "middle", "bottom"]) {
    await leafSelect.selectOption("left/" + id);
    await button(page, "添加加工目标").click();
  }
  const upper = page.getByRole("group", { name: "左工位 / 上板", exact: true });
  await upper.getByRole("combobox", { name: "孔座", exact: true }).selectOption("counterbore");
  const lower = page.getByRole("group", { name: "左工位 / 下板", exact: true });
  await lower.getByLabel("底孔直径 mm").fill("5");
  await lower.getByLabel("盲孔").check();
  await lower.getByLabel("钻深 mm").fill("13");
  await lower.getByLabel("公制内螺纹").check();
  await button(page, "应用装配孔").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByText(/无法保留孔底材料/).first()).toBeVisible();
  expect((await data(request, path)).current_revision).toBe(1);
  await button(page, "编辑 drill-1").click();
  await lower.getByLabel("钻深 mm").fill("9");
  await button(page, "应用装配孔").click();
  const saveRevision = async (n: number) => {
    await button(page, "保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 " + n, { exact: true })).toBeVisible();
  };
  await saveRevision(2);
  const check = async (path: string, n: number, shift: number) => {
    const row = await data(request, path + "/revisions/" + n);
    const targets = row.measurements.drilling["drill-1"].targets;
    expect(targets.map((t: { path: string[] }) => t.path.join("/"))).toEqual(["left/top", "left/middle", "left/bottom"]);
    const removed = [Math.PI * 312, Math.PI * 216, Math.PI * 112.5];
    for (let i = 0; i < targets.length; i++) {
      expect(targets[i].volume_removed_mm3).toBeCloseTo(removed[i], 5);
      expect(targets[i].entries_mm.map((p: number[]) => p[0])).toEqual([shift - 8, shift + 8]);
    }
    expect(targets[2].threads[0].callout).toBe("M6×1 ↧7");
    expect(row.measurements.bom).toMatchObject([{ quantity: 7, revision: 1 }]);
    expect(row.measurements.volume).toBeCloseTo(7 * 50 * 30 * 12 - removed.reduce((a, b) => a + b), 4);
  };
  await check(path, 2, 0);
  await page.locator(".assembly-explorer .feature-list").getByRole("button", { name: /定位板/ }).click();
  await expect(button(page, "移除选中组件")).toBeDisabled();
  await expect(page.getByText(/装配孔 drill-1 引用了该组件/)).toBeVisible();
  await label(page, "位移 X mm").fill("2");
  await saveRevision(3);
  await check(path, 3, 2);
  const thread = randomUUID();
  await data(request, "/api/design/threads", { id: thread, title: "孔壁上下文", project_id: project.id });
  const turn = await data(request, "/api/design/threads/" + thread + "/turns", { id: randomUUID(), prompt: "查看这个孔壁",
    assembly: { id: head.id, revision: 3, selections: [{ kind: "face", source: "left", point: [15, 0, 37], normal: [-1, 0, 0] }] } });
  expect(turn.context.assembly.selections[0]).toMatchObject({ path: ["left", "top"], document: part, surface: { type: "cylinder" } });
  await button(page, "零件").click();
  await page.getByText("项目包", { exact: true }).click();
  const download = page.waitForEvent("download");
  await button(page, "下载已保存项目包").click();
  const upload = page.waitForResponse(response => response.url().endsWith("/api/projects/import-package"));
  await label(page, "VibeCATIA 项目包").setInputFiles({ name: "drilling.vibecatia", mimeType: "application/zip",
    buffer: await readFile((await (await download).path())!) });
  const response = await upload;
  expect(response.status(), await response.text()).toBe(201);
  const restored = "/api/projects/" + (await response.json()).id;
  const groups: { id: string; name: string }[] = await data(request, restored + "/assemblies");
  const imported = restored + "/assemblies/" + groups.find(g => g.name === "定位钻模")!.id;
  await check(imported, 2, 0);
  await check(imported, 3, 2);
});

test("E77 cuts a mitred hollow frame from a skeleton and reissues the drawing after a span changes", async ({ page, request }) => {
  const { project, root } = await seed(request, "E77 焊接机架", { features: [{ id: "rail", kind: "curve", curve_type: "polyline",
    closed: true, points: [[0,0,0],[100,0,0],[100,60,0],[0,60,0]] }], outputs: ["rail"] });
  await open(page, project.id, "零件");
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("structural_frame");
  await label(page, "型材材料").fill("S235");
  await button(page, "添加角焊缝").click();
  await label(page, "weld1 骨架顶点").selectOption("1");
  await button(page, "应用特征").click();
  const built = await save(page, project.id, 2);
  const frame = built.document.outputs[0];
  const mark = frame + "-01";
  expect(built.measurements.solid_count).toBe(5);
  expect(built.measurements.structural_frames[frame].members[0]).toMatchObject({ mark, cut_length_mm: 110 });
  await expect(page.getByLabel("型材下料清单")).toContainText("4 支");
  await button(page, "工程图").click();
  await label(page, "新图纸名称").fill("机架加工单");
  await button(page, "新建图纸").click();
  await label(page, "图纸源模型").selectOption("part:" + project.id);
  await label(page, "型材下料与焊缝表").check();
  await button(page, "保存图纸修订").click();
  const preview = page.getByRole("img", { name: "工程图纸预览" });
  for (const label of [mark, "110 mm", "70 mm", "45° / 45°", "6 mm", "z3"]) await expect(preview).toContainText(label);
  const drawing = root + "/drawings/" + await label(page, "打开图纸").inputValue();
  const old = await data(request, drawing + "/revisions/1");
  expect(old.document.source.revision).toBe(2);
  await button(page, "零件").click();
  await page.locator(".feature-list").getByText("rail", { exact: true }).click();
  await button(page, "编辑曲面特征").click();
  await label(page, "点 2 X mm").fill("125");
  await label(page, "点 3 X mm").fill("125");
  await button(page, "应用曲面命令").click();
  const revised = await save(page, project.id, 3);
  expect(revised.measurements.structural_frames[frame].total_cut_length_mm).toBeCloseTo(410, 5);
  await button(page, "工程图").click();
  await label(page, "图纸源修订").selectOption("3");
  await button(page, "保存图纸修订").click();
  await expect(preview).toContainText("135 mm");
  const next = await data(request, drawing + "/revisions/2");
  expect(next.measurements.frame_schedule[frame].welds[0]).toMatchObject({ members: [mark, frame+"-02"], length_mm: 6 });
  expect((await data(request, drawing + "/revisions/1")).measurements.frame_schedule[frame].members[0].cut_length_mm).toBe(110);
});

async function checkRollBlank(bytes:Buffer,length:number,width:number,seam:number) {
  const entities=dxfEntities(bytes.toString("utf8"));
  expect(entities.map(e=>e.type)).toEqual(["LWPOLYLINE"]);
  const attrs=entities[0].attrs;
  expect(attrs["8"][0]).toBe("CUT");expect(Number(attrs["70"][0])&1).toBe(1);
  for(const [axis,values] of [["10",[0,length,length,0]],["20",[0,0,width,width]]] as const){
    expect(attrs[axis]).toHaveLength(4);
    values.forEach((v,i)=>expect(Number(attrs[axis][i])).toBeCloseTo(v,6));
  }
  expect(attrs["1000"]).toContain("rolled_wall");
  expect(Number(attrs["1040"][3])).toBeCloseTo(seam,7);
}

test("E78A forms a rolled wall, verifies the revision-pinned cutting files and refolds a closed sleeve at a different seam",async({page,request})=>{
  test.setTimeout(240_000);
  await enter(page);const id=await newPart(page,"卷壁试制 "+randomUUID().slice(0,8));
  await button(page,"零件").click();await button(page,"更多特征").click();
  await label(page,"特征类型").selectOption("rolled_wall");
  await label(page,"卷壁内半径 mm").fill("20");
  await label(page,"卷壁圆心角 °").fill("270");await button(page,"应用特征").click();
  const first=await save(page,id,1),name=first.document.outputs[0];
  const volume=1.5*Math.PI*(22**2-20**2)*30/2;
  expect(first.measurements.volume).toBeCloseTo(volume,5);
  async function cutting(n:number,len:number,seam:number) {
    const download=page.waitForEvent("download");await button(page,"下载展开 DXF").click();const file=await download;
    expect(file.suggestedFilename()).toBe(name+"-r"+n+".dxf");
    await checkRollBlank(await readFile((await file.path())!),len,30,seam);
  }
  await cutting(1,1.5*Math.PI*20.8,0);
  await button(page,"定位展开起边").click();
  await button(page,"编辑特征").click();await label(page,"卷壁 K 因子").fill("0.5");
  await button(page,"应用特征").click();await button(page,"预览").click();
  await expect(label(page,"钣金展开")).toContainText("98.96");
  const previous=page.waitForEvent("download");await button(page,"下载修订 1 的展开 DXF").click();
  await checkRollBlank(await readFile((await (await previous).path())!),1.5*Math.PI*20.8,30,0);
  const changed=await save(page,id,2);
  expect(changed.measurements.volume).toBeCloseTo(volume,5);await cutting(2,1.5*Math.PI*21,0);
  await button(page,"编辑特征").click();await label(page,"卷壁圆心角 °").fill("360");await button(page,"应用特征").click();
  await button(page,"预览").click();await expect(page.getByRole("alert")).toContainText("指定展开起缝角");
  expect((await data(request,"/api/projects/"+id)).current_revision).toBe(2);
  await button(page,"编辑特征").click();await label(page,"指定整圈展开起缝").check();
  await label(page,"沿轮廓的起缝角 °").fill("90");await label(page,"展开为平板实体").check();
  await button(page,"应用特征").click();const opened=await save(page,id,3);
  expect(opened.measurements.size[0]).toBeCloseTo(2*Math.PI*21,5);expect(opened.measurements.size[1]).toBeCloseTo(2,5);
  await button(page,"编辑特征").click();await label(page,"展开为平板实体").uncheck();await label(page,"沿轮廓的起缝角 °").fill("180");
  await button(page,"应用特征").click();const closed=await save(page,id,4);
  expect(closed.measurements.volume).toBeCloseTo(Math.PI*(22**2-20**2)*30,5);
  expect(closed.measurements.sheet_metal[name].roll.seam_line_mm[0][0]).toBeCloseTo(-22,7);
  await cutting(4,2*Math.PI*21,180);
  await button(page,"工程图").click();await label(page,"新图纸名称").fill("整圈卷壁下料");
  await button(page,"新建图纸").click();await label(page,"图纸源模型").selectOption("part:"+id);
  const views=page.getByRole("region",{name:"选用图纸视图"});
  await views.getByRole("checkbox",{name:"等轴测",exact:true}).uncheck();
  await views.getByRole("checkbox",{name:"钣金展开",exact:true}).check();
  await expect(label(page,"展开特征")).toHaveValue(name);
  const saving=page.waitForResponse(r=>/\/drawings\/[a-f0-9-]+\/revisions$/.test(r.url()) && r.request().method()==="POST");
  await button(page,"保存图纸修订").click();const drawing=await saving;expect(drawing.status()).toBe(201);
  expect((await drawing.json()).document.source).toMatchObject({project_id:id,revision:4});
  const geometry=await data(request,drawing.url()+"/1/sheet");
  const flatView=geometry.views.find((v:{flat_feature?:string})=>v.flat_feature===name);
  expect(flatView.size[0]).toBeCloseTo(2*Math.PI*21,5);expect(flatView.size[1]).toBeCloseTo(30,6);
  await button(page,"零件").click();
  const headers={Authorization:"Bearer "+requireTestDeployment()},root="/api/projects/"+id+"/revisions/1";
  await checkRollBlank(await (await request.get(root+"/sheet-metal/"+name+"/flat.dxf",{headers})).body(),1.5*Math.PI*20.8,30,0);
  const step=await request.get(root+"/export/step",{headers});expect(step.ok()).toBe(true);
  const received=await newPart(page,"卷壁交付回读 "+randomUUID().slice(0,8));await button(page,"零件").click();
  await label(page,"STEP 源文件").setInputFiles({name:"formed.step",mimeType:"application/octet-stream",buffer:await step.body()});
  const imported=await save(page,received,1);expect(imported.measurements.solid_count).toBe(1);
  expect(imported.measurements.volume).toBeCloseTo(volume,4);
});

test("E78B real conversation keeps a rolled wall associative when changing only its neutral layer and delivers both revisions",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(230_000);await enter(page);const id=await newPart(page,"对话卷壁 "+randomUUID().slice(0,8));
  await button(page,"设计对话").click();
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:115_000});
    return data(request,"/api/projects/"+id+"/revisions/"+n);
  }
  const first=await ask("做一个钣金卷壁，特征名 sleeve。XY 面从 +X 逆时针卷 270°，内半径 20 mm，板厚 2 mm，轴向宽 30 mm，沿 +Z，K 因子 0.4。保留卷好的实体，并交付这一版的 STEP 和下料 DXF。",1);
  const changed=await ask("只把刚才卷壁的 K 因子改成 0.5，保留成形状态和原有输出。也交付这版的 STEP 和下料 DXF。",2);
  const wall=first.document.features.at(-1);
  expect(wall).toMatchObject({kind:"rolled_wall",id:"sleeve",k_factor:.4});
  expect(changed.document.features.at(-1)).toEqual({...wall,k_factor:.5});
  expect(changed.measurements.volume).toBeCloseTo(first.measurements.volume,6);
  for(const [index,k] of [.4,.5].entries()){
    const turn=designTurns(page).nth(index);
    const d=page.waitForEvent("download");await turn.getByRole("button",{name:"下载 sleeve 展开 DXF",exact:true}).click();
    const file=await d;expect(file.suggestedFilename()).toBe("sleeve-r"+(index+1)+".dxf");
    await checkRollBlank(await readFile((await file.path())!),1.5*Math.PI*(20+2*k),30,0);
    await expect(turn.getByRole("button",{name:"下载 STEP",exact:true})).toBeEnabled({timeout:60_000});
    const out=page.waitForEvent("download");await turn.getByRole("button",{name:"下载 STEP",exact:true}).click();
    const bytes=await readFile((await (await out).path())!,"utf8");
    expect(bytes.match(/= MANIFOLD_SOLID_BREP/g)).toHaveLength(1);expect(bytes.match(/= CYLINDRICAL_SURFACE/g)).toHaveLength(2);
  }
  await label(page,"设计要求").fill("保持零件原样，只下载当前修订 sleeve 的钣金下料 DXF。");
  await button(page,"发送").click();
  const repeat=designTurns(page).nth(2).getByRole("button",{name:"下载 sleeve 展开 DXF",exact:true});
  await expect(repeat).toBeEnabled({timeout:105_000});
  const d=page.waitForEvent("download");await repeat.click();
  const pinned=await d;expect(pinned.suggestedFilename()).toBe("sleeve-r2.dxf");
  await checkRollBlank(await readFile((await pinned.path())!),1.5*Math.PI*21,30,0);
  expect((await data(request,"/api/projects/"+id)).current_revision).toBe(2);
});

function verifyWindowCut(bytes:Buffer,seam:number) {
  const entities=dxfEntities(bytes.toString("utf8"));
  const loops=entities.map(({type,attrs})=>{
    expect(type).toBe("LWPOLYLINE");expect(attrs["8"][0]).toBe("CUT");expect(Number(attrs["70"][0])&1).toBe(1);
    return attrs["10"].map((x,i)=>[Number(x),Number(attrs["20"][i])]);
  });
  expect(loops.map(loop=>loop.length)).toEqual(seam===0?[12]:[4,4]);
  const net=loops.reduce((sum,loop,index)=>{
    const twice=loop.reduce((s,p,i)=>{const q=loop[(i+1)%loop.length];return s+p[0]*q[1]-q[0]*p[1];},0);
    return sum+(index===0?1:-1)*Math.abs(twice)/2;
  },0);
  expect(net).toBeCloseTo((2*Math.PI*30-Math.PI/9*8)*20.8,5);
  const all=loops.flat();
  for(const angle of [-10,10]){
    const x=((angle-seam+360)%360)*Math.PI/180*20.8;
    for(const y of [6,14]) expect(all.some(p=>Math.hypot(p[0]-x,p[1]-y)<1e-5)).toBe(true);
  }
  if(seam===0){
    for(const x of [0,2*Math.PI*20.8])for(const y of [6,14])
      expect(all.some(p=>Math.hypot(p[0]-x,p[1]-y)<1e-5)).toBe(true);
  }
  expect(Number(entities[0].attrs["1040"][3])).toBeCloseTo(seam,6);
}

function stepVertices(step:string){
  // Read only CARTESIAN_POINTs referenced by actual STEP vertex entities.
  const vertexRefs=new Set([...step.matchAll(/=\s*VERTEX_POINT\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*\)/g)].map(m=>m[1]));
  return [...step.matchAll(/#(\d+)\s*=\s*CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(([^)]*)\)/g)]
    .filter(m=>vertexRefs.has(m[1])).map(m=>m[2].split(",").map(Number));
}

function verifyFormedWindow(step:string){
  expect(step.match(/= MANIFOLD_SOLID_BREP/g)).toHaveLength(1);
  const points=stepVertices(step);
  for(const a of [-10,10])for(const r of [20,22])for(const z of [6,14]){
    const t=a*Math.PI/180;
    expect(points.some(p=>Math.hypot(p[0]-r*Math.cos(t),p[1]-r*Math.sin(t),p[2]-z)<1e-5)).toBe(true);
  }
}

test("E78D a seam-crossing window stays on the part when its developed cutting outline changes",async({page,request})=>{
  test.setTimeout(200_000);await enter(page);const id=await newPart(page,"跨缝开窗 "+randomUUID().slice(0,8));
  await button(page,"零件").click();await button(page,"更多特征").click();await label(page,"特征类型").selectOption("rolled_wall");
  await label(page,"卷壁圆心角 °").fill("360");await label(page,"指定整圈展开起缝").check();
  await button(page,"添加卷壁窗口").click();await label(page,"相对轮廓起点的起始角 °").fill("-10");
  await button(page,"应用特征").click();const first=await save(page,id,1);
  const name=first.document.outputs[0],root="/api/projects/"+id+"/revisions/";
  async function downloadCut(n:number,seam:number) {
    const waiting=page.waitForEvent("download");await button(page,"下载展开 DXF").click();
    const file=await waiting;expect(file.suggestedFilename()).toBe(name+"-r"+n+".dxf");
    verifyWindowCut(await readFile((await file.path())!),seam);
  }
  await expect(label(page,"钣金展开")).toContainText("0 个内轮廓");await downloadCut(1,0);
  await button(page,"查看展开图").click();await expect(label(page,"钣金展开图").locator("polygon")).toHaveCount(1);
  await button(page,"查看折叠模型").click();await button(page,"编辑特征").click();
  await label(page,"轴向终点 mm").fill("42");await button(page,"应用特征").click();await button(page,"预览").click();
  await expect(button(page,"预览")).toBeEnabled({timeout:90_000});
  await expect(page.getByRole("alert")).toContainText("轴向起止");expect((await data(request,"/api/projects/"+id)).current_revision).toBe(1);
  await button(page,"编辑特征").click();await label(page,"轴向终点 mm").fill("14");await label(page,"沿轮廓的起缝角 °").fill("90");
  await button(page,"应用特征").click();const changed=await save(page,id,2);
  expect(changed.measurements.volume).toBeCloseTo(first.measurements.volume,6);
  await expect(label(page,"钣金展开")).toContainText("1 个内轮廓");await downloadCut(2,90);
  await button(page,"查看展开图").click();await expect(label(page,"钣金展开图").locator("polygon")).toHaveCount(2);
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  for(const n of [1,2]){
    const step=await request.get(root+n+"/export/step",{headers});expect(step.ok()).toBe(true);verifyFormedWindow(await step.text());
  }
  const historical=await request.get(root+"1/sheet-metal/"+name+"/flat.dxf",{headers});expect(historical.ok()).toBe(true);
  verifyWindowCut(await historical.body(),0);
  await button(page,"查看折叠模型").click();await button(page,"编辑特征").click();
  await label(page,"展开为平板实体").check();await button(page,"应用特征").click();
  const opened=await save(page,id,3);
  expect(opened.measurements.volume).toBeCloseTo(2*(2*Math.PI*30-Math.PI/9*8)*20.8,5);
  await button(page,"工程图").click();await label(page,"新图纸名称").fill("窗口毛坯");
  await button(page,"新建图纸").click();await label(page,"图纸源模型").selectOption("part:"+id);
  const views=page.getByRole("region",{name:"选用图纸视图"});
  await views.getByRole("checkbox",{name:"等轴测",exact:true}).uncheck();
  await views.getByRole("checkbox",{name:"钣金展开",exact:true}).check();
  async function draw(source:number,rev:number,count:number){
    await label(page,"图纸源修订").selectOption(String(source));
    const saving=page.waitForResponse(r=>/\/drawings\/[a-f0-9-]+\/revisions$/.test(r.url()) && r.request().method()==="POST");
    await button(page,"保存图纸修订").click();const response=await saving;expect(response.status()).toBe(201);
    const geometry=await data(request,response.url()+"/"+rev+"/sheet");
    const v=geometry.views.find((v:{flat_feature?:string})=>v.flat_feature===name);
    expect(v.visible_edges).toBe(count);expect(v.size[0]).toBeCloseTo(2*Math.PI*20.8,5);
  }
  await draw(1,1,12);await draw(3,2,8);
});

test("E78E real conversation cuts a sleeve across its seam and keeps both formed and cutting revisions",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(270_000);await enter(page);const id=await newPart(page,"对话卷壁开窗 "+randomUUID().slice(0,8));
  await button(page,"设计对话").click();
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:115_000});
    return data(request,"/api/projects/"+id+"/revisions/"+n);
  }
  const first=await ask("做一个叫 sleeve 的整圈钣金卷壁，圆心在原点，XY 面从 +X 逆时针卷 360°，向 +Z 宽30毫米，内半径20，板厚2，K=0.4，起缝0°。在这个卷壁上切出一个贯穿板厚的矩形窗口，从原始轮廓的 −10° 到 +10°，轴向从6到14毫米。保留成形实体，交付 STEP 和下料 DXF。",1);
  const second=await ask("只把刚才卷壁的展开起缝移到90°，保留开窗的实际位置和成形状态，再交付这一版的 STEP 和下料 DXF。",2);
  expect(second.document.features).toEqual(first.document.features.map((f:{kind:string})=>f.kind==="rolled_wall"?{...f,seam_angle:90}:f));
  expect(second.measurements.volume).toBeCloseTo((2*Math.PI*30-Math.PI/9*8)*(22**2-20**2)/2,5);
  for(const [i,seam] of [0,90].entries()){
    const turn=designTurns(page).nth(i);
    const cut=page.waitForEvent("download");await turn.getByRole("button",{name:"下载 sleeve 展开 DXF",exact:true}).click();
    const dxf=await cut;expect(dxf.suggestedFilename()).toBe("sleeve-r"+(i+1)+".dxf");
    verifyWindowCut(await readFile((await dxf.path())!),seam);
    const step=turn.getByRole("button",{name:"下载 STEP",exact:true});await expect(step).toBeEnabled({timeout:65_000});
    const artifact=page.waitForEvent("download");await step.click();
    verifyFormedWindow(await readFile((await (await artifact).path())!,"utf8"));
  }
});

function checkHopperCut(bytes:Buffer,k:number,seam:number){
  const [entity,...rest]=dxfEntities(bytes.toString("utf8"));expect(rest).toHaveLength(0);
  const attrs=entity.attrs;expect(entity.type).toBe("LWPOLYLINE");expect(attrs["8"][0]).toBe("CUT");expect(Number(attrs["70"][0])&1).toBe(1);
  const points=attrs["10"].map((v,i)=>[Number(v),Number(attrs["20"][i])]);
  const chord=(i:number,j:number)=>Math.hypot(points[i][0]-points[j][0],points[i][1]-points[j][1]);
  expect(chord(0,1)).toBeCloseTo(50,5);expect(chord(2,3)).toBeCloseTo(50,5);
  const [outside,inside]=attrs["42"].map(Number);
  expect(4*Math.atan(outside)*180/Math.PI).toBeCloseTo(216,5);expect(inside).toBeCloseTo(-outside,7);
  expect(chord(1,2)*(1+outside**2)/(4*outside)).toBeCloseTo((50+1.6*k)/.6,6);
  expect(chord(3,0)*(1+inside**2)/(-4*inside)).toBeCloseTo((20+1.6*k)/.6,6);
  expect(attrs["1000"]).toContain("conical_hopper");expect(Number(attrs["1040"][3])).toBeCloseTo(seam,6);
}

function checkFormedHopper(bytes:string){
  expect(bytes.match(/= MANIFOLD_SOLID_BREP/g)).toHaveLength(1);
  expect(bytes.match(/= CONICAL_SURFACE/g)).toHaveLength(4);
  const points=stepVertices(bytes);
  for(const [r,z] of [[20,0],[50,40],[21.6,-1.2],[51.6,38.8]]){
    expect(points.some(p=>Math.abs(Math.hypot(p[0],p[1])-r)<1e-5 && Math.abs(p[2]-z)<1e-5)).toBe(true);
  }
}

test("E78F forms a conical hopper, unfolds its exact neutral arcs and changes the cutting seam",async({page,request})=>{
  test.setTimeout(230_000);await enter(page);const id=await newPart(page,"圆锥料斗 "+randomUUID().slice(0,8));
  await button(page,"零件").click();await button(page,"更多特征").click();await label(page,"特征类型").selectOption("conical_hopper");
  await label(page,"终止内半径 mm").fill("20");await button(page,"应用特征").click();await button(page,"预览").click();
  await expect(button(page,"预览")).toBeEnabled({timeout:90_000});
  await expect(page.getByRole("alert")).toContainText("半径相同");
  await button(page,"编辑特征").click();await label(page,"终止内半径 mm").fill("50");await button(page,"应用特征").click();
  const first=await save(page,id,1),name=first.document.outputs[0];await expect(label(page,"钣金展开")).toContainText("216°");
  await button(page,"查看展开图").click();await expect(label(page,"圆弧切割轮廓")).toHaveCount(1);await button(page,"查看折叠模型").click();
  async function cut(n:number,k:number,seam:number){
    const d=page.waitForEvent("download");await button(page,"下载展开 DXF").click();const file=await d;
    expect(file.suggestedFilename()).toBe(name+"-r"+n+".dxf");checkHopperCut(await readFile((await file.path())!),k,seam);
  }
  await cut(1,.4,0);await button(page,"编辑特征").click();await label(page,"料斗 K 因子").fill("0.5");
  await label(page,"料斗起缝角 °").fill("90");await label(page,"展开为扇形平板").check();await button(page,"应用特征").click();
  const flat=await save(page,id,2);
  expect(flat.measurements.volume).toBeCloseTo(2*Math.PI*(70+1.6)*50,4);await cut(2,.5,90);
  await button(page,"编辑特征").click();await label(page,"展开为扇形平板").uncheck();await button(page,"应用特征").click();
  const refold=await save(page,id,3);expect(refold.measurements.volume).toBeCloseTo(first.measurements.volume,5);
  const root="/api/projects/"+id+"/revisions/",headers={Authorization:"Bearer "+requireTestDeployment()};
  for(const rev of [1,3]){const step=await request.get(root+rev+"/export/step",{headers});expect(step.ok()).toBe(true);checkFormedHopper(await step.text());}
  const blank=await request.get(root+"2/export/step",{headers});expect(blank.ok()).toBe(true);
  expect((await blank.text()).match(/= CYLINDRICAL_SURFACE/g)).toHaveLength(2);
  await button(page,"工程图").click();await label(page,"新图纸名称").fill("圆锥料斗下料");
  await button(page,"新建图纸").click();await label(page,"图纸源模型").selectOption("part:"+id);
  const views=page.getByRole("region",{name:"选用图纸视图"});
  await views.getByRole("checkbox",{name:"等轴测",exact:true}).uncheck();await views.getByRole("checkbox",{name:"钣金展开",exact:true}).check();
  const saved=page.waitForResponse(r=>/\/drawings\/[a-f0-9-]+\/revisions$/.test(r.url()) && r.request().method()==="POST");
  await button(page,"保存图纸修订").click();const drawing=await saved;expect(drawing.status()).toBe(201);
  const geom=await data(request,drawing.url()+"/1/sheet");
  expect(geom.views.find((v:{flat_feature?:string})=>v.flat_feature===name).visible_edges).toBe(4);
});

test("E78G real design dialogue preserves both existing hopper rims and delivers the formed and cutting files",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires a live model");test.setTimeout(260_000);
  const doc={features:[{kind:"sketch",id:"inlet",profiles:[{kind:"circle",diameter:40}]},
    {kind:"sketch",id:"outlet",offset:40,profiles:[{kind:"circle",diameter:100}]}],outputs:["inlet","outlet"]};
  const {project,root}=await seed(request,"料口设计对话",doc);await open(page,project.id,"零件");await button(page,"设计对话").click();
  async function ask(prompt:string,revision:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+revision,{timeout:115_000});return data(request,root+"/revisions/"+revision);
  }
  const one=await ask("把已经有的 inlet 和 outlet 两个圆形草图作为内侧的起、终料口，关联它们，生成完整的光滑锥形钣金料斗 hopper。法向板厚2毫米，K因子0.4，起缝0度，保留成形实体且只输出料斗，交付 STEP 和下料 DXF。",2);
  const first=one.document.features.at(-1);expect(first).toMatchObject({kind:"conical_hopper",id:"hopper",profile:{kind:"rims",start:"inlet",end:"outlet"}});
  expect(one.document.outputs).toEqual(["hopper"]);
  const two=await ask("把这个料斗的 K 因子改成 0.5，起缝移到90度。保留原来的两个料口关联和成形状态，再给我这版的 STEP 和下料 DXF。",3);
  expect(two.document.features.at(-1)).toEqual({...first,k_factor:.5,seam_angle:90});
  for(const [i,k] of [.4,.5].entries()){
    const turn=designTurns(page).nth(i);
    await expect(turn.getByRole("region",{name:"hopper 展开下料"})).toContainText("扇形下料 216°");
    const d=page.waitForEvent("download");await turn.getByRole("button",{name:"下载 hopper 展开 DXF",exact:true}).click();
    const file=await d;expect(file.suggestedFilename()).toBe("hopper-r"+(i+2)+".dxf");checkHopperCut(await readFile((await file.path())!),k,i*90);
    const step=turn.getByRole("button",{name:"下载 STEP",exact:true});await expect(step).toBeEnabled({timeout:60000});
    const artifact=page.waitForEvent("download");await step.click();checkFormedHopper(await readFile((await (await artifact).path())!,"utf8"));
  }
});

test("E78H binds two separately picked circular edges of a shaft as the hopper rims",async({page,request})=>{
  test.setTimeout(140_000);const {project}=await seed(request,"参考阶梯轴料口",shaftBlank());await open(page,project.id,"零件");await button(page,"零件").click();
  await button(page,"更多特征").click();await label(page,"特征类型").selectOption("conical_hopper");
  await page.getByRole("combobox",{name:"料口定义",exact:true}).selectOption("rims",{timeout:12_000});await button(page,"在三维中选起始圆边").click();
  const first=await pickShaftRim(page,4,"料口圆边选取视口");await expect(page.getByRole("combobox",{name:"起始圆边",exact:true})).toHaveValue("@bound");
  await button(page,"在三维中选终止圆边").click();const last=await pickShaftRim(page,6,"料口圆边选取视口");
  await expect(page.getByRole("combobox",{name:"终止圆边",exact:true})).toHaveValue("@bound");await button(page,"应用特征").click();
  const result=await save(page,project.id,2), feature=result.document.features.at(-1);
  expect(feature.profile).toEqual({kind:"rims",start:first,end:last});expect(result.document.outputs).toContain("shaft");
  const report=result.measurements.sheet_metal[feature.id].hopper;
  expect(report.start_radius_mm).toBeCloseTo(4,6);expect(report.end_radius_mm).toBeCloseTo(6,6);
  expect(report.height_mm).toBeCloseTo(12,6);expect(report.slant_mm).toBeCloseTo(Math.hypot(2,12),6);
});

test("E78I real dialogue understands the order of two picked shaft rims and reseams their associated hopper",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires a live model");test.setTimeout(250_000);
  const {project,root}=await seed(request,"拾取两道料口",shaftBlank());await open(page,project.id,"零件");await button(page,"设计对话").click();
  const chips=label(page,"本轮参考几何").getByRole("button",{name:/^移除 边/});
  await pickShaftRim(page,4,"设计三维视口");await expect(chips).toHaveCount(1);
  await pickShaftRim(page,6,"设计三维视口");await expect(chips).toHaveCount(2);
  for(const n of [1,2]){
    await expect(chips.nth(n-1)).toContainText("第 "+n+" 项");
    await expect(page.locator(".viewport-marks").getByText("边 "+n,{exact:true})).toBeVisible();
  }
  async function ask(prompt:string,revision:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+revision,{timeout:115_000});
    return data(request,root+"/revisions/"+revision);
  }
  const submitted=page.waitForResponse(r=>r.request().method()==="POST" && /\/design\/threads\/[a-f0-9-]+\/turns$/.test(r.url()));
  const first=await ask("用我刚点的两条圆边做完整锥形钣金料斗，原生特征的 ID 请命名为 reducer。先选的小圆边是起口，第二条大圆边是终口，两条都要关联。法向厚0.5毫米，K因子0.4，从0度起缝。保留轴和料斗两件可见，保留成形状态，并给我下料 DXF。",2);
  const sent=await (await submitted).json(),[start,end]=sent.context.part.selections.map((s:{reference:unknown})=>s.reference);
  expect(start).toMatchObject({source:"shaft"});expect(end).toMatchObject({source:"shaft"});expect(start).not.toEqual(end);
  const feature=first.document.features.at(-1);
  expect(feature).toMatchObject({kind:"conical_hopper",id:"reducer",profile:{kind:"rims",start,end}});
  expect(first.document.outputs.toSorted()).toEqual(["reducer","shaft"]);
  const second=await ask("沿用刚才的两个圆边，把展开起缝改成90°；其它参数和可见零件保持原样，给我这一版下料 DXF。",3);
  expect(second.document.features.at(-1)).toEqual({...feature,seam_angle:90});expect(second.measurements.volume).toBeCloseTo(first.measurements.volume,6);
  const slant=Math.hypot(2,12),alpha=360*2/slant;
  for(const [i,seam] of [0,90].entries()){
    const turn=designTurns(page).nth(i), dl=page.waitForEvent("download");
    await turn.getByRole("button",{name:"下载 reducer 展开 DXF",exact:true}).click();
    const file=await dl;expect(file.suggestedFilename()).toBe("reducer-r"+(i+2)+".dxf");
    const [{attrs}]=dxfEntities(await readFile((await file.path())!,"utf8"));
    expect(Number(attrs["1040"][2])).toBeCloseTo(alpha,6);expect(Number(attrs["1040"][3])).toBeCloseTo(seam,6);
    const b=Number(attrs["42"][0]);expect(4*Math.atan(b)*180/Math.PI).toBeCloseTo(alpha,6);
    const length=Math.hypot(Number(attrs["10"][2])-Number(attrs["10"][1]),Number(attrs["20"][2])-Number(attrs["20"][1]));
    expect(length*(1+b*b)/(4*b)).toBeCloseTo((6+.2*12/slant)*slant/2,6);
  }
  await designTurns(page).first().getByRole("button",{name:"回看本轮选区",exact:true}).click();
  await expect(page.getByRole("heading",{name:/修订 1 · 引用回看/})).toBeVisible();
  for(const n of [1,2]) await expect(page.locator(".viewport-marks").getByText("边 "+n,{exact:true})).toBeVisible();
});

function circularFlangeStock(inside:boolean){
  const profiles=inside?[{kind:"rectangle",width:100,height:90}]:[{kind:"circle",diameter:60}];
  const tiny={kind:"circle",diameter:4,center:inside?[40,10]:[8,4]};
  const openings=inside?[{kind:"circle",diameter:60},tiny]:[tiny];
  return {features:[{kind:"sketch",id:"outline",profiles,openings},{kind:"extrude",id:"plate",sketch:"outline",distance:2}],outputs:["plate"]};
}

function flangeRadius(side:number,leg:number){
  const extra=30*8*Math.PI/2+side*98/3+2*leg*(30+side*4);
  return Math.sqrt(900+side*extra);
}

function checkFlangeFile(bytes:Buffer,inside:boolean,leg:number){
  const entities=dxfEntities(bytes.toString("utf8"));expect(entities).toHaveLength(inside?3:2);
  const radii:number[]=[];
  for(const {type,attrs} of entities){
    expect(type).toBe("LWPOLYLINE");expect(attrs["8"][0]).toBe("CUT");expect(Number(attrs["70"][0])&1).toBe(1);
    if(attrs["10"].length===2){
      expect(attrs["42"].map(n=>Math.abs(Number(n)))).toEqual([1,1]);
      radii.push(Math.hypot(Number(attrs["10"][0])-Number(attrs["10"][1]),Number(attrs["20"][0])-Number(attrs["20"][1]))/2);
    }
  }
  const stock=flangeRadius(inside?-1:1,leg);
  radii.sort((a,b)=>a-b);expect(radii[0]).toBeCloseTo(2,5);expect(radii[1]).toBeCloseTo(stock,5);
  expect(entities[0].attrs["1000"]).toEqual(["circular_flange","constant_thickness_volume",inside?"inner":"outer"]);
  const change=(inside?26:34)/stock-1;expect(Number(entities[0].attrs["1040"][1])).toBeCloseTo(change,6);
}

async function clickFlangeRim(page:Page,inside:boolean,viewTitle:string){
  const canvas=label(page,viewTitle);
  await expect(canvas).toHaveAttribute("aria-busy","false");await button(page,"俯视").click();
  if(viewTitle==="设计三维视口")await button(page,"拾取边").click();
  const {width,height}=(await canvas.boundingBox())!;
  const t=Math.tan(19*Math.PI/180), diagonal=Math.hypot(inside?100:60,inside?90:60,2);
  const camera=diagonal/2/Math.sin(Math.atan(t*Math.min(1,width/height)))*1.15;
  const pixels=(inside?30.12:29.88)*height/(2*t*(camera-1)*Math.SQRT2);
  await canvas.click({position:{x:width/2+pixels,y:height/2+pixels}});
}

test("E78J turns a picked outer rim through a toroidal bend and delivers the old and updated volume-equivalent blanks",async({page,request})=>{
  test.setTimeout(220_000);const {project,root}=await seed(request,"外圆翻边",circularFlangeStock(false));
  await open(page,project.id,"零件");await button(page,"零件").click();await button(page,"更多特征").click();
  await label(page,"特征类型").selectOption("circular_flange");await button(page,"在三维中选翻边圆边").click();
  const hit=page.waitForResponse(r=>r.url().endsWith("/selection/edge"));await clickFlangeRim(page,false,"翻边圆边选取视口");
  const ref=(await (await hit).json()).reference;await expect(page.getByText("已绑定实体圆边 · plate",{exact:true})).toBeVisible();
  await button(page,"应用特征").click();const first=await save(page,project.id,2),name=first.document.outputs[0];
  expect(first.document.features.at(-1).attachment.edge).toEqual(ref);expect(first.measurements.size[2]).toBeCloseTo(15,5);
  async function cut(leg:number,rev:number){
    const d=page.waitForEvent("download");await button(page,"下载展开 DXF").click();const file=await d;
    expect(file.suggestedFilename()).toBe(name+"-r"+rev+".dxf");checkFlangeFile(await readFile((await file.path())!),false,leg);
  }
  await cut(10,2);await button(page,"编辑特征").click();await label(page,"切点后直边长度 mm").fill("15");
  await button(page,"应用特征").click();const next=await save(page,project.id,3);
  expect(next.document.features.at(-1).attachment.edge).toEqual(ref);expect(next.measurements.size[2]).toBeCloseTo(20,5);await cut(15,3);
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  for(const rev of [2,3]){const step=await request.get(root+"/revisions/"+rev+"/export/step",{headers});expect(step.ok()).toBe(true);
    const bytes=await step.text();expect(bytes.match(/= TOROIDAL_SURFACE/g)).toHaveLength(2);
    const points=stepVertices(bytes);for(const r of [33,35])expect(points.some(p=>Math.abs(Math.hypot(p[0],p[1])-r)<1e-5 && Math.abs(p[2]-(rev===2?15:20))<1e-5)).toBe(true);
  }
  await button(page,"编辑特征").click();await label(page,"显示等体积平板毛坯").check();await button(page,"应用特征").click();
  const flat=await save(page,project.id,4);expect(flat.measurements.volume).toBeCloseTo(next.measurements.volume,4);expect(flat.measurements.size[2]).toBeCloseTo(2,6);
  const old=await request.get(root+"/revisions/2/sheet-metal/"+name+"/flat.dxf",{headers});checkFlangeFile(await old.body(),false,10);
});

test("E78K real conversation flanges the selected hole, preserves its companion hole and changes the straight length",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires a live model");test.setTimeout(250_000);
  const {project,root}=await seed(request,"内孔翻边",circularFlangeStock(true));await open(page,project.id,"零件");await button(page,"设计对话").click();
  await clickFlangeRim(page,true,"设计三维视口");await expect(label(page,"本轮参考几何")).toContainText("边");
  async function ask(prompt:string,rev:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+rev,{timeout:110_000});return data(request,root+"/revisions/"+rev);
  }
  const submitted=page.waitForResponse(r=>r.request().method()==="POST" && /\/design\/threads\/[a-f0-9-]+\/turns$/.test(r.url()));
  const first=await ask("沿我选中的这个整圈孔口向上翻边90度，用这条实际选边作关联，特征 ID 用 collar。内弯半径3毫米，切点后的直边长度4毫米，保留板上另一个小孔，最后只显示加工好的整块板。请交付成形 STEP 和按等厚体积估算的下料 DXF。",2);
  const edge=(await (await submitted).json()).context.part.selections[0].reference;
  const feature=first.document.features.at(-1);expect(feature).toMatchObject({id:"collar",kind:"circular_flange",attachment:{kind:"edge",edge}});
  expect(first.document.outputs).toEqual(["collar"]);
  const next=await ask("把刚才孔口翻边在切点后的直边长度改为6毫米，沿用原先选的孔口和内弯半径，保留另一小孔。交付这版成形 STEP 和下料 DXF。",3);
  expect(next.document.features.at(-1)).toEqual({...feature,straight_length:6});
  for(const [i,leg] of [4,6].entries()){
    const turn=designTurns(page).nth(i),d=page.waitForEvent("download");
    await turn.getByRole("button",{name:"下载 collar 展开 DXF",exact:true}).click();const file=await d;
    expect(file.suggestedFilename()).toBe("collar-r"+(i+2)+".dxf");checkFlangeFile(await readFile((await file.path())!),true,leg);
    const step=turn.getByRole("button",{name:"下载 STEP",exact:true});await expect(step).toBeEnabled({timeout:60_000});
    const deliver=page.waitForEvent("download");await step.click();const bytes=await readFile((await (await deliver).path())!,"utf8");
    const points=stepVertices(bytes);expect(bytes.match(/= TOROIDAL_SURFACE/g)).toHaveLength(2);
    for(const r of [25,27])expect(points.some(p=>Math.abs(Math.hypot(p[0],p[1])-r)<1e-5 && Math.abs(p[2]-5-leg)<1e-5)).toBe(true);
  }
});

test("E78L keeps a long formed collar when no positive constant-volume blank fits the hole",async({page,request})=>{
  test.setTimeout(160_000);const doc=circularFlangeStock(true);doc.features[0].openings!.pop();
  const {project,root}=await seed(request,"孔口毛坯极限",doc);await open(page,project.id,"零件");await button(page,"零件").click();
  await button(page,"更多特征").click();await label(page,"特征类型").selectOption("circular_flange");
  await page.getByRole("combobox",{name:"板面边界"}).selectOption("inner");await label(page,"切点后直边长度 mm").fill("18");
  await button(page,"应用特征").click();await button(page,"预览").click();await expect(button(page,"预览")).toBeEnabled({timeout:80_000});
  await expect(page.getByRole("alert")).toContainText("孔口材料不足");expect((await data(request,root)).current_revision).toBe(1);
  await button(page,"编辑特征").click();await label(page,"估算等体积毛坯").uncheck();await expect(label(page,"显示等体积平板毛坯")).toBeDisabled();
  await button(page,"应用特征").click();const formed=await save(page,project.id,2),name=formed.document.outputs[0];
  expect(formed.document.features.at(-1).omit_stock_estimate).toBe(true);expect(formed.measurements.sheet_metal?.[name]).toBeUndefined();
  expect(formed.measurements.size[2]).toBeCloseTo(23,5);
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  const step=await request.get(root+"/revisions/2/export/step",{headers});expect(step.ok()).toBe(true);
  expect((await step.text()).match(/= TOROIDAL_SURFACE/g)).toHaveLength(2);
  const noCut=await request.get(root+"/revisions/2/sheet-metal/"+name+"/flat.dxf",{headers});expect(noCut.ok()).toBe(false);
});

test("E78 recognizes a neutral three-wall sheet, opens one bend, drills a wall and refolds it", async ({ page }) => {
  await enter(page);
  async function upload(name: string) {
    const id = await newPart(page, "E78 压弯件 " + randomUUID().slice(0,8));
    await button(page, "零件").click();
    await label(page, "STEP 源文件").setInputFiles({ name, mimeType: "application/octet-stream",
      buffer: await readFile(new URL("./fixtures/" + name, import.meta.url)) });
    await save(page, id, 1);
    await button(page, "更多特征").click();
    await label(page, "特征类型").selectOption("recognized_sheet");
    await button(page, "应用特征").click();
    return id;
  }
  const id = await upload("pressed-channel.step");
  const found = await save(page, id, 2);
  const selected = found.document.outputs[0];
  expect(found.measurements.recognized_sheets[selected].difference_mm3).toBeCloseTo(0, 5);
  await expect(page.getByLabel("钣金展开", { exact: true })).toContainText("识别板段 3");
  await button(page, "编辑特征").click();
  await label(page, "展开折弯 wall1").check();
  await button(page, "添加板段通孔").click();
  await label(page, "板段").selectOption("wall2");
  await label(page, "沿板段 mm").fill("9");
  await label(page, "横向 mm").fill("14");
  await label(page, "孔径 mm").fill("4");
  await button(page, "应用特征").click();
  const opened = await save(page, id, 3);
  expect(opened.measurements.recognized_sheets[selected].open_bends).toEqual(["wall1"]);
  const pattern = opened.measurements.sheet_metal[selected];
  expect(pattern.length).toBeCloseTo(70 + Math.PI / 2 * (3.8 + 5.8), 5);
  expect(pattern.holes[0].x).toBeCloseTo(41 + 1.9*Math.PI, 5);
  await button(page, "编辑特征").click();
  await label(page, "展开折弯 wall1").uncheck();
  await button(page, "应用特征").click();
  const restored = await save(page, id, 4);
  expect(restored.measurements.recognized_sheets[selected].open_bends).toEqual([]);
  expect(found.measurements.volume - restored.measurements.volume).toBeCloseTo(8*Math.PI, 4);
  const downloading = page.waitForEvent("download");
  await button(page, "下载展开 DXF").click();
  expect((await downloading).suggestedFilename()).toMatch(/\.dxf$/i);
  await button(page, "设计对话").click();
  const invalid = await upload("channel-local-excess.step");
  await button(page, "保存修订").click();
  await expect(page.getByRole("alert").filter({ hasText: /截面变化|变厚/ }).first()).toContainText("mm");
  await expect(page.getByRole("banner")).toContainText("有未提交修改");
  const response = await page.request.get("/api/projects/" + invalid, { headers: { Authorization: "Bearer " + requireTestDeployment() } });
  expect((await response.json()).current_revision).toBe(1);
});

test("E79 registers two incomplete cylinder scans, locates a bad region and recovers its source history", async ({ page, request }) => {
  await enter(page);
  const id = await newPart(page, "E79 圆柱测量 " + randomUUID().slice(0,8));
  const root = "/api/projects/" + id;
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  await button(page, "零件").click();
  for (const [i, source] of ["left", "right"].entries()) {
    const name = "cylinder-" + source + ".xyz";
    await label(page, "XYZ 源文件").setInputFiles({ name, mimeType: "text/plain",
      buffer: await readFile(new URL("../../tests/fixtures/" + name, import.meta.url)) });
    const stored = await save(page, id, i+1);
    expect(stored.measurements.point_clouds["import" + (i+1)].count).toBeGreaterThan(400);
  }
  const glb = await request.get(root + "/revisions/2/export/glb", { headers });
  expect(glb.ok()).toBe(true);
  const bytes = await glb.body();
  const gltf = JSON.parse(bytes.toString("utf8", 20, 20+bytes.readUInt32LE(12)));
  expect(gltf.meshes.map((mesh: {primitives: {mode:number}[]}) => mesh.primitives[0].mode)).toEqual([0,0]);
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("scan_cylinder");
  for (const [coordinate, value] of [["X","20"], ["Y","-8"], ["Z","3"]]) {
    await label(page, "import2 平移 mm "+coordinate).fill(value);
  }
  await label(page, "import2 转角 ° Z").fill("27");
  await label(page, "清理孤立点").check();
  await label(page, "邻域半径 mm").fill("4");
  await button(page, "应用特征").click();
  const first = await save(page, id, 3);
  const feature = first.document.outputs[0];
  const inspected = first.measurements.scan_surfaces[feature];
  expect(inspected.within_tolerance).toBe(false);
  expect(inspected.scans.map((s: {isolated:number}) => s.isolated)).toEqual([6,6]);
  expect(inspected.maximum_mm).toBeGreaterThan(.74);
  expect(inspected.worst[0].source).toBe("import2");
  await expect(label(page, "扫描拟合偏差")).toContainText("保留点超出容差");
  await button(page, "定位最大偏差点").click();
  await expect(page.getByText("import2 #" + inspected.worst[0].point_number + " ·", {exact:false})).toBeVisible();
  await button(page, "编辑特征").click();
  await button(page, "在最大偏差处添加排除区").click();
  await label(page, "排除半径 1 mm").fill("5.5");
  await button(page, "应用特征").click();
  const fixed = await save(page, id, 4);
  const fit = fixed.measurements.scan_surfaces[feature];
  expect(fit.within_tolerance).toBe(true);
  expect(fit.radius_mm).toBeCloseTo(12.5,2);
  expect(fit.axis[1]).toBeCloseTo(.6,3);
  expect(fit.axis[2]).toBeCloseTo(.8,3);
  expect(fit.maximum_mm).toBeLessThan(.025);
  expect(fit.raw_maximum_mm).toBeGreaterThan(90);
  await expect(label(page, "扫描拟合偏差")).toContainText("保留点通过容差");
  const step = await request.get(root + "/revisions/4/export/step", { headers });
  expect(step.ok()).toBe(true);
  expect(await step.text()).toContain("CYLINDRICAL_SURFACE");
  await page.getByText("项目包", { exact: true }).click();
  const download = page.waitForEvent("download");
  await button(page, "下载已保存项目包").click();
  const upload = page.waitForResponse(r => r.url().endsWith("/api/projects/import-package"));
  await label(page, "VibeCATIA 项目包").setInputFiles({ name: "registered-scans.vibecatia", mimeType: "application/zip",
    buffer: await readFile((await (await download).path())!) });
  const restored = await upload;
  expect(restored.status(), await restored.text()).toBe(201);
  const imported = "/api/projects/" + (await restored.json()).id;
  for (const [revision, pass] of [[3,false],[4,true]] as const) {
    const row = await data(request, imported + "/revisions/" + revision);
    expect(row.document.features.slice(0,2).map((f: {name:string}) => f.name)).toEqual(["cylinder-left.xyz","cylinder-right.xyz"]);
    expect(row.measurements.scan_surfaces[feature].within_tolerance).toBe(pass);
  }
  const rebuilt = await request.get(imported + "/revisions/4/export/step", { headers });
  expect(await rebuilt.text()).toContain("CYLINDRICAL_SURFACE");
});

test("E79B real conversation fits the two scans and refits around the measured witness in the next turn", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires the isolated real model service");
  test.setTimeout(360_000);
  await enter(page);
  const id = await newPart(page, "E79 对话配准 " + randomUUID().slice(0,8));
  const root = "/api/projects/" + id;
  await button(page, "零件").click();
  for (const [i, source] of ["left", "right"].entries()) {
    const name = "cylinder-" + source + ".xyz";
    await label(page, "XYZ 源文件").setInputFiles({ name, mimeType: "text/plain",
      buffer: await readFile(new URL("../../tests/fixtures/" + name, import.meta.url)) });
    await save(page, id, i+1);
  }
  await button(page, "设计对话").click();
  async function send(prompt: string, revision: number) {
    await label(page, "校验通过后直接保存").check();
    await label(page, "设计要求").fill(prompt);
    await button(page, "发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 " + revision, { timeout: 145_000 });
    return data(request, root + "/revisions/" + revision);
  }
  const original = await send("把当前零件里左右两片扫描合起来拟合一个圆柱面。左测站是工程坐标，右测站先绕 Z 转 27 度再平移 (20,-8,3) mm。清理孤立点的邻域半径 4 mm，拟合容差 0.1 mm。输出这张曲面，保留源测点特征。", 3);
  const key = original.document.outputs[0];
  expect(original.document.outputs).toEqual([key]);
  const initial = original.measurements.scan_surfaces[key];
  expect(initial.within_tolerance).toBe(false);
  expect(initial.worst[0].source).toBe("import2");
  const repaired = await send("继续修改刚才那张圆柱面。以刚才保留核验点的最大偏差位置为中心，排除半径 5.5 mm 的坏区后重新拟合。保留测站位姿和之前的清理参数。", 4);
  const feature = repaired.document.features.find((f: {id:string}) => f.id === key);
  expect(feature.exclusions).toHaveLength(1);
  for (let i=0; i<3; i++) expect(feature.exclusions[0].center[i]).toBeCloseTo(initial.worst[0].position_mm[i],3);
  expect(repaired.measurements.scan_surfaces[key].within_tolerance).toBe(true);
  expect(repaired.measurements.scan_surfaces[key].maximum_mm).toBeLessThan(.025);
  expect(repaired.document.features.slice(0,2)).toEqual(original.document.features.slice(0,2));
  await expect(designTurns(page)).toHaveCount(2);
});

async function openScannedPanel(page: Page) {
  await enter(page);
  const part = await newPart(page, "鞍形面板 " + randomUUID().slice(0, 8));
  await button(page, "零件").click();
  for (const [i, name] of ["左侧", "右侧", "独立检测"].entries()) {
    const rows = [];
    for (let a = 0; a < (i === 2 ? 8 : 9); a++) {
      for (let b = 0; b < (i === 2 ? 8 : 9); b++) {
        const x = i === 2 ? -8.75 + 2.5 * a : -10 + i * 10 + a * 1.25;
        const y = i === 2 ? -7 + 2 * b : -8 + 2 * b;
        const noise = .001 * Math.sin(x + 2 * y);
        const defect = i === 0 && a === 4 && b === 4 ? 2 : 0;
        const z = .01*x*x - .018*y*y + .006*x*y + noise + defect;
        rows.push([x, y, z].join(" "));
      }
    }
    await label(page, "XYZ 源文件").setInputFiles({name: name + ".xyz", mimeType:"text/plain", buffer: Buffer.from(rows.join("\n"))});
    await save(page, part, i + 1);
  }
  return part;
}

test("E79C fits a doubly curved panel and checks a separate scan before and after repairing the fit", async ({page,request}) => {
  test.setTimeout(240_000);
  const id = await openScannedPanel(page);
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("scan_freeform");
  await expect(label(page, "import3 测站用途")).toHaveValue("check_scans");
  await label(page, "V 起点 mm").fill("-8");
  await label(page, "V 终点 mm").fill("8");
  await label(page, "拟合容差 mm").fill("0.02");
  await button(page, "应用特征").click();
  const first = await save(page, id, 4);
  const key = first.document.outputs[0];
  const report = first.measurements.scan_patches[key];
  expect(report.within_tolerance).toBe(false);
  expect(report.check_count).toBe(64);
  await expect(label(page, "独立测站偏差")).toContainText("检测点超出容差");
  await button(page, "定位独立检测点").click();
  await expect(page.getByText("import3 #" + report.worst[0].point_number + " ·", {exact:false})).toBeVisible();
  await button(page, "编辑特征").click();
  await button(page, "添加排除区").click();
  await label(page, "排除中心 1 X").fill("-5");
  await label(page, "排除中心 1 Z").fill("2.25");
  await label(page, "排除半径 1 mm").fill("0.2");
  await button(page, "应用特征").click();
  const fixed = await save(page, id, 5);
  const corrected = fixed.measurements.scan_patches[key];
  expect(corrected.within_tolerance).toBe(true);
  expect(corrected.scans[0].excluded).toBe(1);
  expect(corrected.check_count).toBe(report.check_count);
  expect(corrected.maximum_mm).toBeLessThan(.003);
  const headers = {Authorization: "Bearer " + requireTestDeployment()};
  const step = await request.get("/api/projects/" + id + "/revisions/5/export/step", {headers});
  expect(step.ok()).toBe(true);
  expect(await step.text()).toContain("B_SPLINE_SURFACE_WITH_KNOTS");
  await page.reload();
  const history = await data(request, "/api/projects/" + id + "/revisions/4");
  expect(history.measurements.scan_patches[key]).toEqual(report);
});

test("E79D real conversation reconstructs a scanned saddle and preserves the independent inspection station on refit", async ({page, request}) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires the isolated real model service");
  test.setTimeout(300_000);
  const id = await openScannedPanel(page);
  await page.locator(".feature-list").getByRole("button", {name: /独立检测|import3/}).first().click();
  await button(page, "设计对话").click();
  await expect(button(page, "移除 特征 import3")).toBeVisible();
  async function send(text: string, revision: number) {
    await label(page, "校验通过后直接保存").check();
    await label(page, "设计要求").fill(text);
    await button(page, "发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 " + revision, {timeout: 140_000});
    return data(request, "/api/projects/" + id + "/revisions/" + revision);
  }
  const first = await send("用左侧、右侧两片 XYZ 拟合一张双曲率外板，把我选中的测站只用于独立检测。三个测站都是工程坐标。XY 平面范围 X 从 -10 到 10，Y 从 -8 到 8 毫米，双三次 4×4 控制网，容差 0.02 mm。保留源测点，只输出拟合曲面。", 4);
  const key = first.document.outputs[0];
  expect(first.measurements.scan_patches[key].within_tolerance).toBe(false);
  const second = await send("继续修刚才这张外板，左侧测站有个飞点，在工程坐标 (-5,0,2.25) 毫米附近。只从拟合里排除以它为中心、半径 0.2 mm 的坏区，保持原来的独立测站和容差，重新拟合。", 5);
  const report = second.measurements.scan_patches[key];
  expect(report.scans[0].excluded).toBe(1);
  expect(report.check_scans[0].source).toBe("import3");
  expect(report.check_count).toBe(64);
  expect(report.maximum_mm).toBeLessThan(.003);
  expect(second.document.features.slice(0,3)).toEqual(first.document.features.slice(0,3));
  await expect(designTurns(page)).toHaveCount(2);
});

test("E80 edits a symmetric handle cage, refines its grip, creases an edge and restores the editable source", async ({ page, request }) => {
  await enter(page);
  const id = await newPart(page, "E80 对称手柄 " + randomUUID().slice(0,8));
  await button(page,"零件").click();
  await button(page,"更多特征").click();
  await label(page,"特征类型").selectOption("subdivision_cage");
  await expect(page.getByRole("img",{name:"对称控制笼截面"})).toBeVisible();
  await button(page,"应用特征").click();
  const initial = await save(page,id,1);
  const key = initial.document.outputs[0];
  expect(initial.measurements.subdivision_cages[key].cage_quads).toBe(50);
  await label(page,"显示三维控制笼").check();
  await button(page,"编辑特征").click();
  await page.getByRole("combobox",{name:"截面控制点",exact:true}).selectOption("1");
  await label(page,"沿此纵棱设置折痕").check();
  await page.getByRole("combobox",{name:"加密区段",exact:true}).selectOption("2");
  await page.getByRole("combobox",{name:"加密格列",exact:true}).selectOption("2");
  await button(page,"细分此格及镜像格").click();
  await button(page,"应用特征").click();
  const sharpened = await save(page,id,2);
  expect(sharpened.measurements.subdivision_cages[key].surface_patches).toBe(56);
  await button(page,"编辑特征").click();
  await page.getByRole("combobox",{name:"加密区段",exact:true}).selectOption("2");
  await page.getByRole("combobox",{name:"加密格列",exact:true}).selectOption("2");
  await label(page,"加密中心位移 Y mm").fill("1.5");
  await label(page,"加密中心位移 Z mm").fill("1");
  await button(page,"应用特征").click();
  const adjusted = await save(page,id,3);
  expect(adjusted.measurements.volume-sharpened.measurements.volume).toBeGreaterThan(20);
  const quality = adjusted.measurements.subdivision_cages[key];
  expect(quality.symmetry_gap_mm).toBeLessThan(.000001);
  expect(quality.smooth_angle_deg).toBeLessThan(.000001);
  expect(quality.crease_angle_range_deg[0]).toBeGreaterThan(50);
  await expect(label(page,"细分控制笼检查")).toContainText("已加密 2 格");
  const step = await request.get("/api/projects/" + id + "/revisions/3/export/step",
    {headers:{Authorization:"Bearer " + requireTestDeployment()}});
  expect(step.ok()).toBe(true);
  expect(await step.text()).toContain("CLOSED_SHELL");
  const restoring = page.waitForResponse(r=>r.url().endsWith("/revisions/1/restore"));
  await page.locator(".revision-list li").filter({hasText:"修订 1"}).getByRole("button",{name:"恢复"}).click();
  const restored = await (await restoring).json();
  expect(restored.document.features).toEqual(initial.document.features);
  await page.locator(".feature-list").getByText(key,{exact:true}).click();
  await button(page,"编辑特征").click();
  await button(page,"挤出末端截面").click();
  await label(page,"截面 X mm").fill("110");
  await button(page,"应用特征").click();
  const extended = await save(page,id,5);
  expect(extended.measurements.size[0]).toBeCloseTo(110,4);
  expect(extended.measurements.subdivision_cages[key].cage_quads).toBe(60);
  expect(extended.document.features.at(-1).crease_columns).toEqual([]);
});

test("E81 couples 20/40 gears and corrects a saved removal path with an obstruction between endpoints", async ({page,request})=>{
  test.setTimeout(240_000);
  function gear(teeth:number) {
    const points = Array.from({length:teeth},(_,i)=>[[.05,-.7],[.28,.55],[.52,.55],[.75,-.7]].map(([fraction,height])=>{
      const angle=2*Math.PI*(i+fraction)/teeth;
      const radius=teeth/2+height;
      return [radius*Math.cos(angle),radius*Math.sin(angle)];
    })).flat();
    return {features:[{id:"teeth",kind:"sketch",profiles:[{kind:"polygon",points}]},
      {id:"gear",kind:"extrude",sketch:"teeth",distance:3}],outputs:["gear"]};
  }
  const {project,root}=await seed(request,"E81 齿轮维修台",gear(20));
  async function part(name:string,document:unknown) {
    const p=await data(request,root+"/parts",{id:randomUUID(),name});
    await data(request,"/api/projects/"+p.id+"/revisions",{base_revision:0,command_id:randomUUID(),document});
    return p.id;
  }
  const wheel=await part("40 齿轮",gear(40));
  const cartridge=await part("维修滑块",plate(8,4,4));
  const stop=await part("维修挡销",plate(1,1,3));
  const assembly=await data(request,root+"/assemblies",{name:"传动与拆装试验台"});
  const path=root+"/assemblies/"+assembly.id;
  const components:[string,string,string,number[]][]=[
    ["pinion","20 齿主动轮",project.id,[0,0,0]],["wheel","40 齿从动轮",wheel,[30,0,0]],
    ["cartridge","维修滑块",cartridge,[6,60,0]],["post","固定挡销",stop,[14,64,0]]];
  await data(request,path+"/revisions",{base_revision:0,command_id:randomUUID(),document:{
    instances:components.map(([id,name,part,translation])=>({id,name,translation,fixed:true,source:{kind:"part",project_id:part,revision:1}}))}});
  await open(page,project.id,"装配");
  await label(page,"打开装配").selectOption(assembly.id);
  await label(page,"检查组件 1").selectOption("pinion");
  await label(page,"检查组件 2").selectOption("post");
  await page.getByText("多关节行程与连续干涉",{exact:true}).click();
  await label(page,"齿轮、齿条或螺旋传动").check();
  await label(page,"传动副 1 从动组件").selectOption("wheel");
  await label(page,"传动副 1 从动轴原点 X mm").fill("31");
  await button(page,"检查多关节行程").click();
  await expect(page.getByRole("alert").filter({hasText:"轴距"})).toContainText("30 mm");
  await label(page,"传动副 1 从动轴原点 X mm").fill("30");
  await button(page,"检查多关节行程").click();
  await expect(label(page,"传动终位")).toContainText("-45 °");
  await label(page,"机构名称").fill("减速齿轮副");
  await button(page,"将机构添加到修订草稿").click();
  async function saveAssembly(revision:number) {
    await button(page,"保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 "+revision,{exact:true})).toBeVisible({timeout:50_000});
    return data(request,path+"/revisions/"+revision);
  }
  await saveAssembly(2);
  await page.getByText("拆装轨迹与扫掠体",{exact:true}).click();
  await label(page,"拆装轨迹名称").fill("维修滑块先平移再转出");
  await label(page,"拆装运动件").selectOption("cartridge");
  await label(page,"障碍件 wheel").uncheck();
  await label(page,"障碍件 post").check();
  await button(page,"追加旋转段").click();
  await label(page,"第 2 段轴心 X mm").fill("10");
  await label(page,"第 2 段轴心 Y mm").fill("60");
  await button(page,"检查整条拆装轨迹").click();
  await expect(label(page,"拆装轨迹检查结果")).toContainText("存在干涉",{timeout:30_000});
  await button(page,"将拆装轨迹写入修订草稿").click();
  const bad=await saveAssembly(3);
  const key=bad.document.service_paths[0].id;
  expect(bad.measurements.service_paths[key].interfering_steps).toEqual([2]);
  await page.getByText("拆装轨迹与扫掠体",{exact:true}).click();
  const viewed=page.waitForResponse(r=>r.url().endsWith("/service-paths/"+key+"/export/glb"));
  await button(page,"查看三维扫掠体").click();
  expect((await (await viewed).body()).subarray(0,4).toString()).toBe("glTF");
  const download=page.waitForEvent("download");
  await button(page,"下载扫掠体 STEP").click();
  const oldBytes=await readFile((await (await download).path())!);
  expect(oldBytes.toString()).toContain("MANIFOLD_SOLID_BREP");
  await label(page,"第 2 段转角 °").fill("-90");
  await button(page,"检查整条拆装轨迹").click();
  await expect(label(page,"拆装轨迹检查结果")).toContainText("全程可通行",{timeout:30_000});
  await button(page,"将拆装轨迹写入修订草稿").click();
  const good=await saveAssembly(4);
  expect(good.measurements.service_paths[key].minimum_gap_mm).toBeGreaterThan(1);
  expect(good.document.mechanisms).toEqual(bad.document.mechanisms);
  const old=await data(request,path+"/revisions/3");
  expect(old.document.service_paths[0].steps[1].degrees).toBe(90);
  expect(old.measurements.service_paths[key].segments[1].checks[0].overlap_mm3).toBeGreaterThan(1);
  const latest=await request.get(path+"/revisions/4/service-paths/"+key+"/export/step",{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(latest.ok()).toBe(true);
  expect(await latest.text()).toContain("MANIFOLD_SOLID_BREP");
});

test("E81B real conversation inspects a removal collision and updates that path in the next turn",async ({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(330_000);
  const {project,root}=await seed(request,"E81 维修对话",plate(8,4,4));
  const post=await data(request,root+"/parts",{id:randomUUID(),name:"挡销"});
  await data(request,"/api/projects/"+post.id+"/revisions",{base_revision:0,command_id:randomUUID(),document:plate(1,1,3)});
  const doc=await data(request,root+"/assemblies",{name:"维修滑块装配"});
  const path=root+"/assemblies/"+doc.id;
  const service={id:"withdraw",name:"抽出滑块",moving:"cartridge",obstacles:["post"],
    steps:[{kind:"translate",by:[10,0,0]},{kind:"rotate",axis:[0,0,1],origin:[10,0,0],degrees:90}]};
  const instances=[{id:"cartridge",name:"滑块",part:project.id,translation:[6,0,0]},
    {id:"post",name:"挡销",part:post.id,translation:[14,4,0]}].map(({part,...p})=>({...p,fixed:true,source:{kind:"part",project_id:part,revision:1}}));
  await data(request,path+"/revisions",{base_revision:0,command_id:randomUUID(),document:{instances,service_paths:[service]}});
  await open(page,project.id,"装配");
  await label(page,"打开装配").selectOption(doc.id);
  await page.locator(".feature-list").getByRole("button",{name:/cartridge/}).click();
  await button(page,"设计对话").click();
  await expect(page.getByRole("heading",{name:/维修滑块装配 · 修订 1/})).toBeVisible();
  await label(page,"设计要求").fill("检查当前装配已经保存的“抽出滑块”拆装轨迹，哪一段碰到挡销？请用保存的轨迹做干涉检查。");
  await button(page,"发送").click();
  await expect(designTurns(page).last().getByRole("region",{name:"拆装轨迹检查结果"})).toContainText("存在干涉",{timeout:120_000});
  expect((await data(request,path)).current_revision).toBe(1);
  await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("修改刚才的同一条拆装轨迹，只把第二段的转角从正 90° 改为负 90°，轴心、第一段和挡销都保持，重新检查并保存。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2",{timeout:140_000});
  await expect(designTurns(page).last().getByRole("region",{name:"拆装轨迹检查结果"})).toContainText("全程可通行");
  const stored=await data(request,path+"/revisions/2");
  expect(stored.document.service_paths[0]).toEqual({...service,steps:[service.steps[0],{...service.steps[1],degrees:-90}]});
  expect(stored.measurements.service_paths.withdraw.minimum_gap_mm).toBeGreaterThan(1);
  await expect(designTurns(page)).toHaveCount(2);
});

async function serviceBench(request: APIRequestContext, withPath: boolean) {
  const {project,root} = await seed(request, "维修时间线", plate(1,1,1));
  const lid = await data(request,root+"/parts",{id:randomUUID(),name:"翻盖"});
  await data(request,"/api/projects/"+lid.id+"/revisions",{base_revision:0,command_id:randomUUID(),document:plate(6,1,2)});
  const doc = await data(request,root+"/assemblies",{name:"带抽屉和挡销的维修台"});
  const url = root+"/assemblies/"+doc.id;
  const instances = [
    {id:"drawer",name:"抽屉",part:project.id,translation:[-5,0,0]},
    {id:"pin",name:"导销",part:project.id,translation:[1,-5,0]},
    {id:"lid",name:"翻盖",part:lid.id,translation:[0,8,0]},
  ].map(({part,...item}) => ({...item,fixed:true,source:{kind:"part",project_id:part,revision:1}}));
  const service = {id:"maintenance",name:"同步抽出",moving:"drawer",obstacles:["lid","pin"],
    steps:[{kind:"coordinated",moves:[{component:"lid",motion:{kind:"rotate",origin:[-3,8,0],axis:[0,0,1],degrees:45}}]},
      {kind:"coordinated",moves:[{component:"drawer",motion:{kind:"translate",by:[10,0,0]}},
        {component:"pin",motion:{kind:"translate",by:[0,10,0]}}]}]};
  await data(request,url+"/revisions",{base_revision:0,command_id:randomUUID(),document:{instances,service_paths:withPath ? [service] : []}});
  return {project,doc,url,service};
}

test("E81C builds a three-component service sequence, locates the first collision and rechecks a corrected pin",async({page,request})=>{
  test.setTimeout(280_000);
  const {project,doc,url}=await serviceBench(request,false);
  await open(page,project.id,"装配");
  await label(page,"打开装配").selectOption(doc.id);
  await page.getByText("拆装轨迹与扫掠体",{exact:true}).click();
  await label(page,"拆装轨迹名称").fill("同步抽出");
  await label(page,"拆装运动件").selectOption("drawer");
  await label(page,"障碍件 lid").check();
  await label(page,"障碍件 pin").check();
  await button(page,"追加同步动作").click();
  await button(page,"删除第 1 段").click();
  await label(page,"第 1 段组件 1").selectOption("lid");
  await label(page,"第 1 段动作 1").selectOption("rotate");
  await label(page,"第 1 段 lid 轴心 X mm").fill("-3");
  await label(page,"第 1 段 lid 轴心 Y mm").fill("8");
  await button(page,"追加同步动作").click();
  const secondStage=page.getByRole("group",{name:"第 2 段 · 同步动作",exact:true});
  await secondStage.getByRole("button",{name:"添加同步组件"}).click();
  await label(page,"第 2 段组件 2").selectOption("pin");
  await label(page,"第 2 段 pin 位移 X mm").fill("0");
  await label(page,"第 2 段 pin 位移 Y mm").fill("10");
  async function checkAndSave(revision:number, status:string) {
    await button(page,"检查整条拆装轨迹").click();
    await expect(label(page,"拆装轨迹检查结果")).toContainText(status,{timeout:65_000});
    await button(page,"将拆装轨迹写入修订草稿").click();
    await button(page,"保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 "+revision,{exact:true})).toBeVisible({timeout:60_000});
    return data(request,url+"/revisions/"+revision);
  }
  const initial=await checkAndSave(2,"首次检出干涉");
  const key=initial.document.service_paths[0].id;
  const hit=initial.measurements.service_paths[key].first_impact;
  expect(hit.components).toEqual(["drawer","pin"]); expect(hit.step).toBe(2);
  expect(hit.fraction[0]).toBeLessThanOrEqual(.5);expect(hit.fraction[1]).toBeGreaterThanOrEqual(.5);
  expect(hit.fraction[1]-hit.fraction[0]).toBeLessThan(.005);
  expect(hit.unresolved_competitors).toHaveLength(0);
  await page.getByText("拆装轨迹与扫掠体",{exact:true}).click();
  await label(page,"第 2 段 pin 位移 Y mm").fill("-10");
  const fixed=await checkAndSave(3,"全程可通行");
  expect(fixed.measurements.service_paths[key].gap_lower_bound_mm).toBeGreaterThan(0);
  const old=await data(request,url+"/revisions/2");
  expect(old.measurements.service_paths[key].first_impact).toEqual(hit);
  const file=await request.get(url+"/revisions/3/service-paths/"+key+"/export/step",{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(file.ok()).toBe(true); expect(await file.text()).toContain("MANIFOLD_SOLID_BREP");
  await page.locator(".feature-list").getByRole("button",{name:/drawer/}).click();
  await page.locator(".feature-list").getByRole("button",{name:/pin/}).click({modifiers:["Shift"]});
  await button(page,"设计对话").click();
  await expect(button(page,"移除 组件 drawer")).toBeVisible();
  await expect(button(page,"移除 组件 pin")).toBeVisible();
  await label(page,"设计要求").fill("检查刚选中的两个组件在这条拆装轨迹中的间隙。");
  const accepted=page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/turns"));
  await button(page,"发送").click();
  const sent=await accepted;
  expect(sent.status()).toBe(202);
  expect((await sent.json()).context.assembly.selections.map((s:{source:string})=>s.source)).toEqual(["drawer","pin"]);
});

test("E81D real conversation inspects synchronized motion then reverses only the selected pin",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");test.setTimeout(320_000);
  const {project,doc,url,service}=await serviceBench(request,true);
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(doc.id);
  await page.locator(".feature-list").getByRole("button",{name:/pin/}).click();
  await button(page,"设计对话").click();
  await expect(button(page,"移除 组件 pin")).toBeVisible();
  await label(page,"设计要求").fill("检查当前装配已经保存的同步抽出轨迹，看看我选中的导销最早和哪个组件相撞，发生在第几段。保留原修订。");
  await button(page,"发送").click();
  await expect(designTurns(page).last().getByRole("region",{name:"拆装轨迹检查结果"})).toContainText("drawer / pin",{timeout:100_000});
  await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("继续修改刚才那条维修轨迹，只把刚才选的导销在第二个同步段的位移反向，改成沿 Y 负向 10 毫米。第一段的翻盖和第二段的抽屉都保持，重新检查并保存。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2",{timeout:145_000});
  const stored=await data(request,url+"/revisions/2");
  expect(stored.measurements.service_paths.maintenance.status).toBe("clearance");
  expect(stored.document.service_paths[0].steps[0]).toEqual(service.steps[0]);
  expect(stored.document.service_paths[0].steps[1].moves[0]).toEqual(service.steps[1].moves[0]);
  expect(stored.document.service_paths[0].steps[1].moves[1].motion.by).toEqual([0,-10,0]);
  await expect(designTurns(page)).toHaveCount(2);
});

async function valveAssembly(request: APIRequestContext) {
  const valve = {features: [
    {id:"profile", kind:"sketch", plane:"XZ", profiles:[
      {kind:"polygon", points:[[0,0],[4,0],[2,6],[0,6]]}]},
    {id:"valve", kind:"revolve", sketch:"profile", axis:"Z"}], outputs:["valve"]};
  const {project,root} = await seed(request,"锥阀维修",valve);
  const guard = await data(request,root+"/parts",{id:randomUUID(),name:"挡块"});
  await data(request,"/api/projects/"+guard.id+"/revisions",{
    base_revision:0,command_id:randomUUID(),document:plate(1,1,1)});
  const assembly = await data(request,root+"/assemblies",{name:"偏心阀芯摆臂"});
  const url = root+"/assemblies/"+assembly.id;
  const service = {id:"swing",name:"阀芯检修转出",moving:"valve",obstacles:["guard"],
    steps:[{kind:"rotate",origin:[0,0,0],axis:[0,0,1],degrees:90}]};
  const instances = [
    {id:"valve",name:"锥阀芯",part:project.id,translation:[12,0,0]},
    {id:"guard",name:"挡块",part:guard.id,translation:[12/Math.sqrt(2),12/Math.sqrt(2),2.5]},
  ].map(({part,...item})=>({...item,fixed:true,source:{kind:"part",project_id:part,revision:1}}));
  await data(request,url+"/revisions",{
    base_revision:0,command_id:randomUUID(),document:{instances,service_paths:[service]}});
  return {project,assembly,url,service};
}

test("E81E repairs the conical valve withdrawal axis and delivers the reverse sweep",async({page,request})=>{
  test.setTimeout(180_000);
  await enter(page);
  await page.getByText("项目包",{exact:true}).click();
  const uploaded=page.waitForResponse(r=>r.url().endsWith("/api/projects/import-package"));
  const sample=await readFile(new URL("../../docs/guides/examples/conical-valve.vibecatia",import.meta.url));
  await label(page,"VibeCATIA 项目包").setInputFiles({name:"conical-valve.vibecatia",mimeType:"application/zip",buffer:sample});
  const response=await uploaded;
  expect(response.status()).toBe(201);
  const project=await response.json();
  await expect(label(page,"打开项目")).toHaveValue(project.id);
  const [assembly]=await data(request,"/api/projects/"+project.id+"/assemblies");
  expect(assembly.name).toBe("偏心阀芯摆臂");
  const url="/api/projects/"+project.id+"/assemblies/"+assembly.id;
  const initial=await data(request,url+"/revisions/1");
  const original=initial.measurements.service_paths.swing;
  expect(original.swept_volume_mm3).toBeCloseTo(272*Math.PI,3);
  expect(original.segments[0].checks[0].overlap_mm3).toBeCloseTo(1,4);
  await button(page,"装配").click();
  await label(page,"打开装配").selectOption(assembly.id);
  await page.getByText("拆装轨迹与扫掠体",{exact:true}).click();
  await label(page,"已保存拆装轨迹").selectOption("swing");
  await label(page,"第 1 段转轴 X").fill("1");
  await button(page,"检查整条拆装轨迹").click();
  await expect(page.getByRole("alert").filter({hasText:"平行"})).toContainText("第 1 段");
  expect((await data(request,url)).current_revision).toBe(1);
  await label(page,"第 1 段转轴 X").fill("0");
  await label(page,"第 1 段转角 °").fill("-90");
  await button(page,"检查整条拆装轨迹").click();
  await expect(label(page,"拆装轨迹检查结果")).toContainText("全程可通行");
  await button(page,"将拆装轨迹写入修订草稿").click();
  await button(page,"保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2",{exact:true})).toBeVisible();
  const fixed=await data(request,url+"/revisions/2");
  expect(fixed.measurements.service_paths.swing.minimum_gap_mm).toBeGreaterThan(4);
  expect(fixed.measurements.service_paths.swing.swept_volume_mm3).toBeCloseTo(272*Math.PI,3);
  await page.getByText("拆装轨迹与扫掠体",{exact:true}).click();
  const viewing=page.waitForResponse(r=>r.url().endsWith("/service-paths/swing/export/glb"));
  await button(page,"查看三维扫掠体").click();
  expect((await (await viewing).body()).subarray(0,4).toString()).toBe("glTF");
  const download=page.waitForEvent("download");
  await button(page,"下载扫掠体 STEP").click();
  expect((await readFile((await (await download).path())!)).toString()).toContain("MANIFOLD_SOLID_BREP");
  expect((await data(request,url+"/revisions/1")).measurements.service_paths.swing).toEqual(original);
});

test("E81F real conversation inspects the selected conical valve and reverses its service swing",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {project,assembly,url,service}=await valveAssembly(request);
  await open(page,project.id,"装配");
  await label(page,"打开装配").selectOption(assembly.id);
  await page.locator(".feature-list").getByRole("button",{name:/valve/}).click();
  await button(page,"设计对话").click();
  await expect(button(page,"移除 组件 valve")).toBeVisible();
  await label(page,"设计要求").fill("检查这个阀芯已经保存的检修转出轨迹，转出途中是否会撞到挡块？先保留当前修订。");
  await button(page,"发送").click();
  await expect(designTurns(page).last().getByRole("region",{name:"拆装轨迹检查结果"})).toContainText("存在干涉",{timeout:110_000});
  expect((await data(request,url)).current_revision).toBe(1);
  await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("继续用刚才的阀芯和挡块，把同一段检修转出改为沿原轴转负 90 度，复查整条轨迹并保存。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2",{timeout:140_000});
  await expect(designTurns(page).last().getByRole("region",{name:"拆装轨迹检查结果"})).toContainText("全程可通行");
  const fixed=await data(request,url+"/revisions/2");
  expect(fixed.document.service_paths).toEqual([{...service,steps:[{...service.steps[0],degrees:-90}]}]);
  expect(fixed.measurements.service_paths.swing.minimum_gap_mm).toBeGreaterThan(4);
  expect(fixed.measurements.service_paths.swing.swept_volume_mm3).toBeCloseTo(272*Math.PI,3);
  await expect(designTurns(page)).toHaveCount(2);
});

function experimentBracket() {
  const mm = (value:number)=>({value,unit:"mm"});
  return {parameters:{breadth:mm(12),wall:mm(2)},configurations:{narrow:{},wide:{breadth:mm(24)}},
    features:[{kind:"sketch",id:"section",profiles:[{kind:"rectangle",width:{parameter:"breadth"},height:{parameter:"wall"}}]},
      {kind:"extrude",id:"bracket",sketch:"section",distance:60}],outputs:["bracket"],
    material:{name:"钢",density_kg_m3:7850,young_modulus_mpa:210000,poisson_ratio:.3}};
}

test("E82 compares six bracket designs, adopts the lightest feasible section and reruns a stricter rule",async({page,request})=>{
  const {project,root}=await seed(request,"E82 支架",experimentBracket());
  await open(page,project.id,"零件");
  const panel=page.locator("details").filter({has:page.locator("summary").filter({hasText:/^设计试验与质量优化$/})}).last();
  const showPanel=async()=>{if(await panel.getAttribute("open")===null) await panel.locator("summary").first().click();};
  await showPanel();
  await page.getByRole("combobox",{name:"因素 1 参数",exact:true}).selectOption("wall");
  await label(page,"因素 1 水平").fill("2, 4, 6");
  const configs=page.getByRole("group",{name:"参与试验的配置（留空使用基础配置）"});
  await configs.getByLabel("narrow").check();
  await configs.getByLabel("wide").check();
  await button(page,"将试验写入零件草稿").click();
  const first=await save(page,project.id,2);
  const key=first.document.experiments[0].id;
  const result=first.measurements.experiments[key];
  expect(result.winner).toBe(3);
  for(const [index,trial] of result.trials.entries()) {
    const width=index<3?12:24, height=[2,4,6][index%3];
    expect(trial.mass_kg).toBeCloseTo(width*height*60*7850e-9,9);
    const stress=6*30*60/(width*height*height);
    expect(trial.bending_stress_mpa).toBeCloseTo(stress,6);
    expect(trial.status).toBe(stress<=40?"feasible":"infeasible");
  }
  await showPanel();
  const table=label(page,"设计试验结果");
  await expect(table.getByRole("row")).toHaveCount(7);
  await expect(table).toContainText("最低质量可行组合 #3");
  await button(page,"将最优组合设为活动配置").click();
  const adopted=await save(page,project.id,3);
  expect(adopted.document.active_configuration).toBe(key+"-best");
  expect(adopted.measurements.size).toEqual([12,6,60]);
  expect(adopted.measurements.mass_properties.mass_kg).toBeCloseTo(result.trials[2].mass_kg,9);
  await showPanel();
  await label(page,"规则版次").fill("R2");
  await label(page,"许用应力 MPa").fill("20");
  await button(page,"将试验写入零件草稿").click();
  const later=(await save(page,project.id,4)).measurements.experiments[key];
  expect(later.trials.filter((row:{status:string})=>row.status==="feasible")).toHaveLength(1);
  expect(later.winner).toBe(6);
  expect(later.rule_sha256).not.toBe(result.rule_sha256);
  await showPanel();
  await button(page,"将最优组合设为活动配置").click();
  const second=await save(page,project.id,5);
  expect(second.measurements.size).toEqual([24,6,60]);
  expect(second.document.configurations[key+"-best"]).toEqual(adopted.document.configurations[key+"-best"]);
  expect((await data(request,root+"/revisions/2")).measurements.experiments[key]).toEqual(result);
});

test("E82B real conversation sets a bracket experiment then independently adopts its measured winner",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {project,root}=await seed(request,"E82 受力选型",experimentBracket());
  await open(page,project.id,"零件");
  await page.locator(".feature-list").getByText("bracket",{exact:true}).click();
  await button(page,"设计对话").click();
  await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("给当前支架建立并保存名为支架试验的设计试验。规则 R1。对 narrow 和 wide 两个截面配置，各试 wall 厚 2、4、6 mm。Z 方向等截面悬臂，末端沿 Y 加 30 N，许用弯曲应力 40 MPa，在可行组合中找质量最低的，列出六组结果。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2",{timeout:125_000});
  await expect(designTurns(page).last().getByRole("region",{name:"设计试验结果"})).toContainText("6 组");
  const first=await data(request,root+"/revisions/2");
  const id=first.document.experiments[0].id, report=first.measurements.experiments[id];
  expect(report.trials[report.winner-1].mass_kg).toBeCloseTo(12*6*60*7850e-9,9);
  await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("采用刚才这项试验实测的最低质量可行组合，设为独立的活动配置并保存，保留原有截面配置和六组试验。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 3",{timeout:125_000});
  const saved=await data(request,root+"/revisions/3");
  expect(saved.document.active_configuration).toMatch(/-best$/);
  expect(saved.measurements.size).toEqual([12,6,60]);
  expect(saved.document.configurations.wide).toEqual(first.document.configurations.wide);
  expect(saved.measurements.experiments[id]).toEqual(report);
});

function shaftBlank() {
  return {features:[{kind:"sketch",id:"base",profiles:[{kind:"circle",diameter:12}]},
    {kind:"extrude",id:"large",sketch:"base",distance:14},{kind:"sketch",id:"tip",profiles:[{kind:"circle",diameter:8}]},
    {kind:"extrude",id:"long",sketch:"tip",distance:26},{kind:"boolean",id:"shaft",base:"large",tool:"long",operation:"union"}],
    outputs:["shaft"]};
}

function turnedShaft(withPlan=false) {
  const features:Record<string,unknown>[]=[];
  let target="";
  const sections=[[0,22,20],[22,30,26],[30,33,20],[33,48,26]];
  sections.forEach(([a,b,diameter],i)=>{
    const sk="circle"+i,solid="portion"+i;
    features.push({id:sk,kind:"sketch",offset:48-b,profiles:[{kind:"circle",diameter}]},{id:solid,kind:"extrude",sketch:sk,distance:b-a});
    if(!target) target=solid;
    else {
      const next=i===3?"shaft":"joined"+i;features.push({kind:"boolean",id:next,base:target,tool:solid,operation:"union"});target=next;
    }
  });
  const operations=[["outer","outside",1,0,48,26],["nose","outside",1,0,22,20],["relief","groove",2,30,33,20],["release","partoff",2,48,50,0]]
    .map(([id,kind,tool,start_mm,end_mm,diameter_mm])=>({id,kind,tool,start_mm,end_mm,diameter_mm,radial_step_mm:2,spindle_rpm:600,feed_mm_min:120}));
  const plan={kind:"lathe",id:"lathe1",target,work_origin:[0,0,48],stock_diameter_mm:32,stock_length_mm:80,stickout_mm:62,
    chuck_outer_diameter_mm:64,approach_mm:3,tools:[1,2].map(number=>({number,width_mm:2,projection_mm:20,holder_width_mm:6})),operations};
  return {features,outputs:[target],...(withPlan?{machining_plans:[plan]}:{})};
}

test("E88 turns, grooves and parts off an exact shaft, then detects a jaw collision and restores the NC revision",async({page,request})=>{
  test.setTimeout(220_000);
  const {project,root}=await seed(request,"E88 阶梯轴",turnedShaft());
  await open(page,project.id,"零件");
  await page.getByText("车削与卡爪校核",{exact:true}).click();
  await button(page,"新建车削方案").click();
  await label(page,"棒料直径 mm").fill("32");await label(page,"卡爪外伸长 mm").fill("62");
  await label(page,"棒料总长 mm").fill("80");await label(page,"卡爪旋转外径 mm").fill("64");
  await button(page,"增加外圆工序").click();await label(page,"outside1 结束深度 mm").fill("22");await label(page,"outside1 终径 mm").fill("20");
  await button(page,"增加切槽工序").click();await label(page,"groove1 刀位").selectOption("2");
  await label(page,"groove1 起始深度 mm").fill("30");await label(page,"groove1 结束深度 mm").fill("33");await label(page,"groove1 终径 mm").fill("20");
  await button(page,"应用车削方案").click();
  const good=await save(page,project.id,2);
  expect(good.measurements.machining.lathe1.verified).toBe(true);
  expect(good.measurements.machining.lathe1.turning.sections.map((s:{diameter_mm:number})=>s.diameter_mm)).toEqual([20,26,20,26]);
  await button(page,"显示 XZ 车刀轨迹").click();
  await label(page,"模拟车刀位置").focus();await page.keyboard.press("Home");
  await expect(page.getByRole("region",{name:"车削方案 lathe1"})).toContainText("工序 outer · T1 · G0");
  await button(page,"编辑车削 lathe1").click();await label(page,"卡爪外伸长 mm").fill("49");
  await button(page,"应用车削方案").click();const bad=await save(page,project.id,3);
  expect(bad.measurements.machining.lathe1.verified).toBe(false);
  const region=page.getByRole("region",{name:"车削方案 lathe1"});
  await expect(region).toContainText("卡爪旋转包络");await region.getByRole("button",{name:/定位刀路问题/}).first().click();
  await expect(button(page,"下载车床程序 lathe1")).toBeDisabled();
  expect((await request.get(root+"/revisions/3/machining/lathe1.nc",{headers:{Authorization:"Bearer "+requireTestDeployment()}})).status()).toBe(409);
  await button(page,"编辑车削 lathe1").click();await label(page,"卡爪外伸长 mm").fill("62");
  await label(page,"校核双刀塔同步轨迹").check();await button(page,"应用车削方案").click();
  const fixed=await save(page,project.id,4);
  expect(fixed.measurements.machining.lathe1.turning.turrets.gap_mm).toBeCloseTo(50);
  const download=page.waitForEvent("download");await button(page,"下载车床程序 lathe1").click();
  const nc=await readFile((await (await download).path())!,"utf8");
  expect(nc).toMatch(/G18 G7/);expect(nc).toContain("revision 4");expect(nc).toContain("T2 M6");expect(nc).toContain("G1 X0.000000 Z-50.000000");
  expect((await data(request,root+"/revisions/2")).measurements.machining.lathe1).toEqual(good.measurements.machining.lathe1);
});

test("E88B real conversation locates the chuck clash and repairs the same lathe setup",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {project,root}=await seed(request,"E88 对话车床",turnedShaft(true));
  await open(page,project.id,"零件");await page.locator(".feature-list").getByText("shaft",{exact:true}).click();await button(page,"设计对话").click();
  async function say(prompt:string,n:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:120_000});
    return data(request,root+"/revisions/"+n);
  }
  const first=await say("对当前阶梯轴的现有车削方案 lathe1，只把棒料在卡爪前的伸出量由 62 mm 改为 49 mm，查看卡爪干涉，保留工序和成品并保存。",2);
  expect(first.measurements.machining.lathe1.turning.chuck_gap_mm).toBe(0);
  await expect(designTurns(page).last()).toContainText("卡爪旋转包络");
  const second=await say("把刚才导致干涉的那个外伸量恢复原来的 62 mm，其余保持，再校核并保存。",3);
  expect(second.measurements.machining.lathe1.verified).toBe(true);
  const saved=await data(request,root+"/revisions/1");
  expect(second.document.machining_plans).toEqual(saved.document.machining_plans);
});

test("E89 builds a standalone layout from a blank project, publishes a rotated hole and reopens its dimensioned DXF", async ({page,request}) => {
  test.setTimeout(180_000);
  await enter(page);
  const id = await newPart(page, "E89 定位布局 " + randomUUID().slice(0,8));
  await button(page,"零件").click();
  const heading = page.getByText("二维布局与定位孔",{exact:true});
  await heading.click();
  await button(page,"新建二维布局").click();
  await page.getByRole("combobox",{name:"布局平面",exact:true}).selectOption("XZ");
  await label(page,"布局偏置 mm").fill("4");
  await button(page,"定义复用细部").click();
  await button(page,"建立外框 detail1").click();
  await button(page,"增加定位孔 detail1").click();
  await label(page,"detail1/hole1 U mm").fill("2");
  await button(page,"放置细部实例").click();
  await button(page,"放置细部实例").click();
  await label(page,"instance2 定位 U mm").fill("48");
  await label(page,"instance2 旋转 °").fill("180");
  await button(page,"应用二维布局").click();
  const first = await save(page,id,1);
  expect(first.measurements.solid_count).toBe(0);
  expect(first.measurements.curve_length).toBeGreaterThan(100);
  const plot=page.getByRole("group",{name:"布局平面图 layout1"});
  await plot.getByRole("button",{name:"instance2/hole1",exact:true}).click();
  await expect(page.getByText("instance2/hole1 · XYZ 46 / -4 / 6 mm",{exact:true})).toBeVisible();
  await button(page,"发布为三维基准点").click();
  const published=await save(page,id,2);
  expect(published.measurements.publications.layoutPoint1.origin).toEqual([46,-4,6]);
  await button(page,"编辑布局 layout1").click();
  await label(page,"instance2 定位 U mm").fill("60");
  await label(page,"detail1/hole1 直径 mm").fill("6");
  await button(page,"应用二维布局").click();
  const updated=await save(page,id,3);
  expect(updated.measurements.publications.layoutPoint1.origin).toEqual([58,-4,6]);
  for(const i of ["instance1","instance2"]) expect(updated.measurements.layouts.layout1.instances[i].holes.hole1.diameter_mm).toBe(6);
  expect(updated.measurements.layouts.layout1.instances.instance1.origin).toEqual(first.measurements.layouts.layout1.instances.instance1.origin);
  await page.reload();
  await button(page,"打开列表").click();await label(page,"打开项目").selectOption(id);
  await heading.click();
  await expect(plot.getByRole("button",{name:"instance2/hole1",exact:true})).toBeVisible();
  const file=page.waitForEvent("download");
  await button(page,"下载布局 DXF layout1").click();
  const raw=await readFile((await (await file).path())!,"utf8");
  const tags=raw.split(/\r?\n/).map(l=>l.trim());
  let section="", block="", entity="";
  const records:{section:string;block:string;type:string}[]=[];
  for(let i=0;i+1<tags.length;i+=2){
    const [code,value]=[tags[i],tags[i+1]];
    if(code==="0"){
      entity=value;
      if(entity==="ENDSEC") section="";
      if(entity==="ENDBLK") block="";
      records.push({section,block,type:entity});
    } else if(code==="2" && entity==="SECTION") section=value;
    else if(code==="2" && entity==="BLOCK") block=value;
  }
  expect(records.filter(e=>e.section==="ENTITIES" && e.type==="INSERT")).toHaveLength(2);
  expect(records.filter(e=>e.section==="ENTITIES" && e.type==="DIMENSION")).toHaveLength(4);
  expect(records.filter(e=>e.section==="BLOCKS" && e.block.startsWith("DETAIL_") && e.type==="CIRCLE")).toHaveLength(2);
  const historical=await data(request,`/api/projects/${id}/revisions/2`);
  expect(historical.measurements.layouts).toEqual(published.measurements.layouts);
});

test("E89B real conversation moves the selected published hole's instance and resizes the shared detail",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const view={kind:"layout_view",id:"layout1",plane:"XZ",offset:4,
    details:[{id:"foot",holes:[{id:"pin",center:[2,0],diameter:4},{id:"bolt",center:[-3,0],diameter:2}]}],
    instances:[{id:"left",detail:"foot",origin:[12,6],angle:0},{id:"right",detail:"foot",origin:[48,6],angle:180}]};
  const {project,root}=await seed(request,"E89 对话布局",{features:[view,
    {kind:"datum_point",id:"mount",layout:{source:"layout1",instance:"right",hole:"pin"}}],
    publications:{mounting:{kind:"datum",source:"mount"}},outputs:["layout1"]});
  await open(page,project.id,"零件");
  await page.getByText("二维布局与定位孔",{exact:true}).click();
  await page.getByRole("group",{name:"布局平面图 layout1"}).getByRole("button",{name:"right/pin",exact:true}).click();
  await button(page,"选中基准 mount").click();await button(page,"设计对话").click();
  async function say(prompt:string, n:number){
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:120_000});
    return data(request,root+"/revisions/"+n);
  }
  const first=await say("选中的是由布局孔中心驱动的基准。把这个孔所属的放置实例在布局中的 U 定位尺寸从 48 改到 60 mm，保留它的共享细部、基准和发布，保存。",2);
  expect(first.measurements.publications.mounting.origin).toEqual([58,-4,6]);
  const second=await say("刚才那个基准对应的定位孔，把它在共享细部定义中的直径从 4 改为 6 mm，两处实例都要跟随，别改另一个螺栓孔或放置尺寸，直接保存。",3);
  expect(second.document.features[0].instances).toEqual(first.document.features[0].instances);
  expect(second.document.features[1]).toEqual(first.document.features[1]);
  for(const i of ["left","right"]){
    const holes=second.measurements.layouts.layout1.instances[i].holes;
    expect(holes.pin.diameter_mm).toBe(6);expect(holes.bolt.diameter_mm).toBe(2);
  }
  expect(second.measurements.publications.mounting.origin).toEqual([58,-4,6]);
});

async function reviewHousing(request:APIRequestContext,withScene=false){
  const document=plate(40,30,20);
  const {project,root}=await seed(request,"E90 壳体外观",{features:[...document.features,
    {id:"shell",kind:"shell",body:"solid",opening:"+Z",thickness:2}],outputs:["shell"]});
  const assembly=await data(request,root+"/assemblies",{name:"壳体外观评审"});
  const path=root+"/assemblies/"+assembly.id;
  const scene={id:"studio1",width:240,height:200,background:"#142233",ambient:0.4,
    camera:{eye:[45,-65,45],target:[0,0,9],up:[0,0,1],projection:"orthographic",height_mm:62,fov_deg:36},
    lights:[{direction:[1,-1,2],intensity:0.8,color:"#ffffff"}],
    materials:{body:{color:"#d92828",roughness:0.55,metallic:0},accent:{color:"#1833d6",roughness:0.25,metallic:0}},
    bindings:[{instance:"case",material:"body"},{instance:"case",material:"accent",face:{source:"case",side:"-Y"}}]};
  await data(request,path+"/revisions",{base_revision:0,command_id:randomUUID(),document:{
    instances:[{id:"case",name:"壳体",source:{kind:"part",project_id:project.id,revision:1},fixed:true}],
    ...(withScene ? {render_scenes:[scene]} : {})}});
  return {project,root,assembly,path,scene};
}

test("E90 renders two housing finishes from saved geometry, changes lighting and reopens the original photograph",async({page,request})=>{
  test.setTimeout(180_000);
  const {project,root,assembly,path}=await reviewHousing(request);
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(assembly.id);
  await page.getByText("产品外观与渲染",{exact:true}).click();
  await button(page,"新建外观场景").click();
  await label(page,"相机投影").selectOption("orthographic");
  await label(page,"取景高度 mm").fill("62");
  await label(page,"图像宽 px").fill("240");await label(page,"图像高 px").fill("200");
  await label(page,"颜色 body").fill("#d92828");await label(page,"颜色 accent").fill("#1833d6");
  await label(page,"金属度 body").fill("0");await label(page,"金属度 accent").fill("0");
  await label(page,"灯光强度 1").fill("0.8");
  await button(page,"应用场景").click();
  async function saveReview(n:number){
    await button(page,"保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 "+n,{exact:true})).toBeVisible();
    return data(request,path+"/revisions/"+n);
  }
  const authored=await saveReview(2);
  async function readPhoto(){
    await button(page,"渲染场景 studio1").click();
    const image=page.getByRole("img",{name:"产品渲染 studio1"});
    await expect(image).toBeVisible();
    return image.evaluate(async node=>{
      const img=node as HTMLImageElement;await img.decode();
      const canvas=document.createElement("canvas");canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;
      const ctx=canvas.getContext("2d")!;ctx.drawImage(img,0,0);
      const {data}=ctx.getImageData(0,0,canvas.width,canvas.height);
      let red=0,blue=0,brightness=0;
      for(let i=0;i<data.length;i+=4){
        const [r,g,b]=[data[i],data[i+1],data[i+2]];
        if(r>2*b)red++;if(b>2*r)blue++;if(b>2*r || r>2*b)brightness+=r+g+b;
      }
      return {width:canvas.width,height:canvas.height,red,blue,brightness,corner:[...data.slice(0,3)]};
    });
  }
  const original=await readPhoto();
  expect(original.width).toBe(240);expect(original.height).toBe(200);expect(original.red).toBeGreaterThan(1000);
  expect(original.blue).toBeGreaterThan(800);expect(original.corner).toEqual([232,237,242]);
  const download=page.waitForEvent("download");await button(page,"下载场景 PNG studio1").click();
  const originalPng=await readFile((await (await download).path())!);
  expect(originalPng.subarray(1,4).toString()).toBe("PNG");
  expect(originalPng.includes(Buffer.from(assembly.id))).toBe(true);
  await button(page,"编辑场景 studio1").click();await label(page,"灯光强度 1").fill("0.2");await button(page,"应用场景").click();
  const dimmed=await saveReview(3);
  expect(dimmed.document.render_scenes[0].bindings).toEqual(authored.document.render_scenes[0].bindings);
  expect(dimmed.document.render_scenes[0].camera).toEqual(authored.document.render_scenes[0].camera);
  expect((await readPhoto()).brightness).toBeLessThan(original.brightness);
  await page.reload();await button(page,"打开列表").click();await label(page,"打开项目").selectOption(project.id);
  await button(page,"装配").click();await label(page,"打开装配").selectOption(assembly.id);
  await page.getByText("产品外观与渲染",{exact:true}).click();
  await button(page,"编辑场景 studio1").click();await expect(label(page,"灯光强度 1")).toHaveValue("0.2");
  const oldFile=await request.get(path+"/revisions/2/scenes/studio1.png",{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect((await oldFile.body()).equals(originalPng)).toBe(true);
  expect((await data(request,root)).current_revision).toBe(1);
  expect(dimmed.measurements.volume).toBeCloseTo(40*30*20-36*26*18);
});

test("E90B real conversation changes the chosen housing face finish and then only its scene lighting",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {project,assembly,path}=await reviewHousing(request,true);
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(assembly.id);
  await page.locator(".feature-list").getByRole("button",{name:/case/}).click();await button(page,"设计对话").click();
  const first=await data(request,path+"/revisions/1");
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:130_000});
    return data(request,path+"/revisions/"+n);
  }
  const changed=await ask("选中壳体的现有外观场景 studio1，把它局部负 Y 外表面所用的 accent 材质颜色设为 #20aa49，其他材质、绑定、相机、灯光都原样保存。",2);
  const before=first.document.render_scenes[0], color=changed.document.render_scenes[0];
  expect(color).toEqual({...before,materials:{...before.materials,accent:{...before.materials.accent,color:"#20aa49"}}});
  const lit=await ask("继续修改刚才的同一个场景，把原来那盏平行光的强度调到 0.3，保留刚改的表面颜色和其他设置，直接保存。",3);
  expect(lit.document.render_scenes[0]).toEqual({...color,lights:[{...color.lights[0],intensity:0.3}]});
  expect(lit.measurements.volume).toBe(first.measurements.volume);
});

async function valveAccess(request:APIRequestContext,configured=false){
  const {project,root}=await seed(request,"E91 检修阀门",plate(20,24,20));
  const guard=await data(request,root+"/parts",{id:randomUUID(),name:"手臂挡板"});
  const screen=await data(request,root+"/parts",{id:randomUUID(),name:"视线遮板"});
  await data(request,"/api/projects/"+guard.id+"/revisions",{base_revision:0,command_id:randomUUID(),document:plate(22,50,55)});
  await data(request,"/api/projects/"+screen.id+"/revisions",{base_revision:0,command_id:randomUUID(),document:plate(12,65,36)});
  const instance=(id:string,name:string,part:string,translation:number[])=>({id,name,translation,fixed:true,source:{kind:"part",project_id:part,revision:1}});
  const assembly=await data(request,root+"/assemblies",{name:"阀门检修空间"});
  const path=root+"/assemblies/"+assembly.id;
  const long={id:"operator1",eye:[0,0,220],shoulder:[0,0,100],upper_mm:300,forearm_mm:260,radius_mm:12};
  const study={id:"reach1",target_instance:"valve",target_local:[-10,0,10],obstacles:["guard","screen"],
    operators:[long,{...long,id:"operator2",upper_mm:230,forearm_mm:210}]};
  await data(request,path+"/revisions",{base_revision:0,command_id:randomUUID(),document:{
    instances:[instance("valve","阀体",project.id,[510,0,90]),instance("guard","手臂挡板",guard.id,[400,0,17]),instance("screen","视线遮板",screen.id,[250,0,145])],
    ...(configured ? {reach_studies:[study]} : {})}});
  return {project,path,assembly};
}

test("E91 checks two operator profiles against actual arm and sight obstacles and preserves their original report",async({page,request})=>{
  test.setTimeout(220_000);
  const {project,path,assembly}=await valveAccess(request);
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(assembly.id);
  const tree=page.locator(".feature-list");
  await tree.getByRole("button",{name:/valve/}).click();
  await page.getByText("维修可达性与视线",{exact:true}).click();await button(page,"新建人因检查").click();
  await label(page,"目标局部坐标 mm X").fill("-10");await label(page,"目标局部坐标 mm Z").fill("10");
  await label(page,"operator1 肩点 mm X").fill("0");await label(page,"operator1 肩点 mm Z").fill("100");
  await label(page,"operator1 眼点 mm X").fill("0");await label(page,"operator1 眼点 mm Z").fill("220");
  await label(page,"障碍物 手臂挡板").check();await label(page,"障碍物 视线遮板").check();
  await button(page,"增加人体尺寸样件").click();
  await label(page,"operator2 上臂长 mm").fill("230");await label(page,"operator2 前臂长 mm").fill("210");
  await button(page,"应用人因检查").click();
  async function saveRun(n:number){
    await button(page,"保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 "+n,{exact:true})).toBeVisible({timeout:45_000});
    return data(request,path+"/revisions/"+n);
  }
  const blocked=await saveRun(2);
  const result=page.getByRole("region",{name:"人因结果 operator1",exact:true});
  await expect(result).toContainText("首次接触 guard");await expect(result).toContainText("视线被 screen 遮挡");
  await expect(page.getByRole("region",{name:"人因结果 operator2",exact:true})).toContainText("臂长不足");
  await button(page,"查看姿态与视线 operator1").click();
  const download=page.waitForEvent("download");await button(page,"下载人因报告 reach1").click();
  const old=JSON.parse(await readFile((await (await download).path())!,"utf8"));
  expect(old.revision).toBe(2);expect(old.assembly).toBe(assembly.id);
  expect(old.measurements.operators.operator1.first_collision.time_fraction).toBeGreaterThan(0);
  expect(old.measurements.operators.operator1.sight.first_obstruction.point_mm[0]).toBeCloseTo(244);
  await tree.getByRole("button",{name:/guard/}).click();await label(page,"位移 Y mm").fill("140");
  const clearArm=await saveRun(3);
  expect(clearArm.measurements.reach_studies.reach1.operators.operator1.status).toBe("reachable");
  expect(clearArm.measurements.reach_studies.reach1.operators.operator1.sight.visible).toBe(false);
  await tree.getByRole("button",{name:/screen/}).click();await label(page,"位移 Y mm").fill("140");
  const clear=await saveRun(4);expect(clear.measurements.reach_studies.reach1.operators.operator1.sight.visible).toBe(true);
  await page.reload();await button(page,"打开列表").click();await label(page,"打开项目").selectOption(project.id);
  await button(page,"装配").click();await label(page,"打开装配").selectOption(assembly.id);
  await page.getByText("维修可达性与视线",{exact:true}).click();await expect(result).toContainText("目标可见");
  expect((await data(request,path+"/revisions/2")).measurements.reach_studies).toEqual(blocked.measurements.reach_studies);
});

test("E91B real conversation removes the first arm obstruction then separately clears the operator's line of sight",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(320_000);
  const {project,path,assembly}=await valveAccess(request,true);
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(assembly.id);
  await page.locator(".feature-list").getByRole("button",{name:/valve/}).click();await button(page,"设计对话").click();
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:135_000});
    return data(request,path+"/revisions/"+n);
  }
  const before=await data(request,path+"/revisions/1");
  const arm=await ask("根据当前阀门人因检查 reach1，找出 operator1 手臂运动首次碰到的那个组件。只把该组件现有装配位置的 Y 改为 140 mm，保留其余坐标和两个人体样件，保存后重算。",2);
  expect(arm.measurements.reach_studies.reach1.operators.operator1.status).toBe("reachable");
  expect(arm.measurements.reach_studies.reach1.operators.operator1.sight.visible).toBe(false);
  const sight=await ask("刚才手臂已经能到，再把仍挡住 operator1 眼睛到阀门视线的另一块板的位置 Y 改成 140 mm，其余不动并保存。",3);
  expect(sight.measurements.reach_studies.reach1.operators.operator1.sight.visible).toBe(true);
  expect(sight.document.reach_studies).toEqual(before.document.reach_studies);
  expect(sight.measurements.reach_studies.reach1.operators.operator2.status).toBe("out_of_reach");
});

function fixtureCatalogue(){
  const first={id:"spec1",part_number:"CAB-624",category:"内六角螺钉",shank_mm:6,length_mm:24,head_mm:10,head_height_mm:6,
    socket_mm:5,socket_depth_mm:3,pitch_mm:1,bore_range_mm:[6.2,6.8],engagement_range_mm:[6,12]};
  return {name:"机柜紧固件",entries:[first,{...first,id:"spec2",length_mm:36,part_number:"CAB-636"},
    {...first,id:"spec3",shank_mm:8,bore_range_mm:[8.2,8.8],part_number:"CAB-824"}]};
}
async function catalogFrame(request:APIRequestContext){
  const {project,root}=await seed(request,"E92 机柜安装",{features:[{id:"outline",kind:"sketch",profiles:[{kind:"rectangle",width:40,height:30}],
    openings:[{kind:"circle",diameter:6.4}]},{id:"plate",kind:"extrude",sketch:"outline",distance:14}],outputs:["plate"]});
  const assembly=await data(request,root+"/assemblies",{name:"机柜安装装配"});
  const path=root+"/assemblies/"+assembly.id;
  await data(request,path+"/revisions",{base_revision:0,command_id:randomUUID(),document:{
    instances:[{id:"plate",name:"安装板",fixed:true,source:{kind:"part",project_id:project.id,revision:1}}]}});
  return {project,root,assembly,path};
}

test("E92 authors a three-size company catalog, measures a real bore, upgrades one occurrence and reads both BOM editions",async({page,request})=>{
  test.setTimeout(200_000);
  const {project,root,assembly,path}=await catalogFrame(request);
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(assembly.id);
  await page.locator(".feature-list").getByRole("button",{name:/plate/}).click();
  const panel=page.getByText("企业紧固件目录",{exact:true});
  await panel.click();await button(page,"新建企业目录").click();
  await label(page,"目录名称").fill("机柜紧固件");await label(page,"spec1 件号").fill("CAB-624");
  await button(page,"增加规格").click();await label(page,"spec2 件号").fill("CAB-636");await label(page,"spec2 杆长 mm").fill("36");
  await button(page,"增加规格").click();await label(page,"spec3 件号").fill("CAB-824");
  await label(page,"spec3 杆径 mm").fill("8");await label(page,"spec3 孔径下限 mm").fill("8.2");await label(page,"spec3 孔径上限 mm").fill("8.8");
  await button(page,"发布目录版次").click();
  await button(page,"读取选中组件的圆柱孔").click();await button(page,"采用孔段 1 · Ø6.4 × 14 mm").click();
  await button(page,"匹配安装规格").click();
  const fits=page.getByRole("region",{name:"适配规格"});
  await expect(fits.getByRole("button")).toHaveCount(1);await button(page,"插入 CAB-624").click();
  async function saveAssembly(n:number){
    await button(page,"保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 "+n,{exact:true})).toBeVisible();
    return data(request,path+"/revisions/"+n);
  }
  const initial=await saveAssembly(2);
  const oldFastener=initial.document.instances.find((i:{name:string})=>i.name==="CAB-624");
  const oldBom=initial.measurements.bom.find((i:{part_number:string})=>i.part_number==="CAB-624");
  expect(oldBom.catalog_origin.edition).toBe(1);expect(oldBom.quantity).toBe(1);
  await button(page,"编辑下一版目录").click();await label(page,"spec1 件号").fill("CAB-626-B");await label(page,"spec1 杆长 mm").fill("26");
  await button(page,"发布目录版次").click();await expect(page.getByRole("heading",{name:"机柜紧固件 · 版次 2"})).toBeVisible();
  expect((await data(request,path+"/revisions/2")).document).toEqual(initial.document);
  await button(page,"匹配安装规格").click();await button(page,"升级为 CAB-626-B").click();
  const updated=await saveAssembly(3), component=updated.document.instances.find((i:{id:string})=>i.id===oldFastener.id);
  expect(component.translation).toEqual(oldFastener.translation);expect(component.rotation).toEqual(oldFastener.rotation);
  expect(updated.measurements.bom.find((i:{part_number:string})=>i.part_number==="CAB-626-B").catalog_origin.edition).toBe(2);
  for(const [item,z] of [[oldFastener,30],[component,32]] as const){
    const rev=await data(request,"/api/projects/"+item.source.project_id+"/revisions/1");
    expect(rev.measurements.size).toEqual([10,10,z]);expect(rev.document.catalog_origin.part_number).toBe(item.name);
  }
  await page.reload();await button(page,"打开列表").click();await label(page,"打开项目").selectOption(project.id);
  await button(page,"装配").click();await label(page,"打开装配").selectOption(assembly.id);
  await expect(page.getByRole("cell",{name:/版 2 · 件号 CAB-626-B/})).toBeVisible();
  const catalog=await data(request,root+"/fastener-catalogs/fasteners/editions/1");
  expect(catalog.document.entries.map((e:{part_number:string})=>e.part_number)).toEqual(["CAB-624","CAB-636","CAB-824"]);
});

test("E92B real conversation installs the one matching company screw and upgrades its pinned source on a follow-up",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(350_000);
  const {project,root,assembly,path}=await catalogFrame(request),library=fixtureCatalogue();
  const editions=root+"/fastener-catalogs/fasteners/editions";
  await data(request,editions,{base_edition:0,command_id:randomUUID(),document:library});
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(assembly.id);
  await page.locator(".feature-list").getByRole("button",{name:/plate/}).click();await button(page,"设计对话").click();
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:145_000});return data(request,path+"/revisions/"+n);
  }
  const one=await ask("在当前装配使用当前项目的企业目录 fasteners 第 1 版，为安装孔径 6.4 mm、夹持长度 14 mm 选唯一合适的螺钉。将匹配件插入为实例 bolt，在原点，不改安装板，直接保存。",2);
  const fastener=one.document.instances.find((i:{id:string})=>i.id==="bolt");
  expect(one.measurements.bom.find((r:{part_number:string})=>r.part_number==="CAB-624").catalog_origin.entry).toBe("spec1");
  library.entries[0]={...library.entries[0],part_number:"CAB-626-B",length_mm:26};
  await data(request,editions,{base_edition:1,command_id:randomUUID(),document:library});
  const two=await ask("现在刚才那个企业目录已经发布第 2 版，把刚装的 bolt 主动升级到这版的同一规格，孔径与夹持长度沿用上轮。保留原实例 ID 和位姿，不要多插一个，直接保存。",3);
  expect(two.document.instances).toHaveLength(2);
  const next=two.document.instances.find((i:{id:string})=>i.id==="bolt");
  expect(next.translation).toEqual(fastener.translation);expect(next.source.project_id).not.toBe(fastener.source.project_id);
  expect(two.measurements.bom.find((r:{part_number:string})=>r.part_number==="CAB-626-B").catalog_origin.edition).toBe(2);
});

async function supplierFrame(request:APIRequestContext, configured=false) {
  const cover={parameters:{SECRET_WALL:2},features:[
    {id:"SECRET_PROFILE",kind:"sketch",profiles:[{kind:"rectangle",width:40,height:26}]},
    {id:"SECRET_OUTER",kind:"extrude",sketch:"SECRET_PROFILE",distance:18},
    {id:"SECRET_HOLLOW",kind:"shell",body:"SECRET_OUTER",opening:"+Z",thickness:{parameter:"SECRET_WALL"}}
  ],outputs:["SECRET_HOLLOW"],publications:{SECRET_TOP:{kind:"plane",reference:{source:"SECRET_OUTER",side:"-Z"}},
    SECRET_AXIS:{kind:"axis",origin:[3,4,2],direction:"X"}},manufacturing_marks:[
    {id:"SECRET_TOL",kind:"flatness",reference:{source:"SECRET_HOLLOW",side:"-Y"},value_mm:.06},
    {id:"SECRET_HIDDEN",kind:"flatness",reference:{source:"SECRET_HOLLOW",side:"+X"},value_mm:.02}]};
  const {project,root}=await seed(request,"E93 SECRET HOUSING",cover);
  const motor=await data(request,root+"/parts",{id:randomUUID(),name:"SECRET MOTOR"});
  await data(request,"/api/projects/"+motor.id+"/revisions",{base_revision:0,command_id:randomUUID(),document:plate(10,12,7)});
  const assembly=await data(request,root+"/assemblies",{name:"SECRET ASSEMBLY"}),path=root+"/assemblies/"+assembly.id;
  const components=[{path:["SECRET_COVER"],alias:"Housing",exterior:"SECRET_OUTER",publications:{Mount:"SECRET_TOP",Drive:"SECRET_AXIS"},marks:{FlatA:"SECRET_TOL"}}];
  await data(request,path+"/revisions",{base_revision:0,command_id:randomUUID(),document:{
    instances:[{id:"SECRET_COVER",name:"SECRET COVER",fixed:true,source:{kind:"part",project_id:project.id,revision:1},translation:[12,-6,4]},
    {id:"SECRET_MOTOR",name:"SECRET MOTOR",fixed:true,source:{kind:"part",project_id:motor.id,revision:1}}],
    supplier_releases:configured?[{id:"delivery1",title:"VendorAssembly",components}]:[]}});
  return {project,root,motor,assembly,path};
}

test("E93 exports two real project packages and verifies the independent supplier and editable internal recipients",async({page,request})=>{
  test.setTimeout(220_000);
  const {project,root,motor,assembly,path}=await supplierFrame(request);
  await open(page,project.id,"装配");await label(page,"打开装配").selectOption(assembly.id);
  await page.getByText("供应商交付",{exact:true}).click();
  await button(page,"新建交付清单").click();await label(page,"对外项目名称").fill("VendorAssembly");
  await label(page,"候选组件路径").selectOption("SECRET_COVER");await button(page,"纳入选中组件").click();
  await label(page,"SECRET_COVER 对外组件名").fill("Housing");await label(page,"SECRET_COVER 批准外形特征").selectOption("SECRET_OUTER");
  await label(page,"允许接口 SECRET_TOP").check();await label(page,"SECRET_TOP 公开接口名").fill("Mount");await label(page,"SECRET_TOP 公开接口名").press("Tab");
  await label(page,"允许标注 SECRET_TOL").check();await label(page,"SECRET_TOL 公开标注名").fill("FlatA");await label(page,"SECRET_TOL 公开标注名").press("Tab");
  await button(page,"应用交付清单").click();await button(page,"保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2",{exact:true})).toBeVisible();
  async function download(name:string){
    const event=page.waitForEvent("download");await button(page,name).click();
    return readFile((await (await event).path())!);
  }
  const supplier=await download("下载供应商包 delivery1"),internal=await download("下载内部完整工程包");
  const members=unzipSync(supplier),decoded=Object.values(members).map(bytes=>Buffer.from(bytes as Uint8Array).toString()).join("");
  expect(Object.keys(members)).toHaveLength(2);
  for(const secret of ["SECRET",project.id,motor.id,assembly.id,"delivery1"])expect(decoded).not.toContain(secret);
  expect(decoded).toContain("MANIFOLD_SOLID_BREP");expect(decoded).toContain("FlatA");
  async function receive(bytes:Buffer){
    const res=await request.post("/api/projects/import-package",{headers:{Authorization:"Bearer "+requireTestDeployment(),"Content-Type":"application/octet-stream"},data:bytes});
    expect(res.ok(),await res.text()).toBe(true);const project=await res.json(),root="/api/projects/"+project.id;
    const [assembly]=await data(request,root+"/assemblies");return {root,path:root+"/assemblies/"+assembly.id,assembly};
  }
  const vendor=await receive(supplier),inside=await receive(internal);
  const assemblyDoc=(await data(request,vendor.path+"/revisions/1")).document;
  expect(assemblyDoc.instances.map((i:{id:string})=>i.id)).toEqual(["Housing"]);
  const [housing]=assemblyDoc.instances,leaf=await data(request,"/api/projects/"+housing.source.project_id+"/revisions/1");
  expect(housing.translation).toEqual([12,-6,4]);expect(leaf.document.parameters).toEqual({});
  expect(Object.keys(leaf.document.publications)).toEqual(["Mount"]);expect(leaf.document.manufacturing_marks.map((m:{id:string})=>m.id)).toEqual(["FlatA"]);
  expect(leaf.measurements.volume).toBeCloseTo(18720);expect(leaf.measurements.manufacturing_marks[0].value_mm).toBeCloseTo(.06);
  const mate=await data(request,vendor.path+"/revisions",{base_revision:1,command_id:randomUUID(),document:{...assemblyDoc,
    instances:[housing,{...housing,id:"Peer",name:"Peer",fixed:false,translation:[12,-6,52]}],mates:[{id:"seat",kind:"plane",
      first:{instance:"Housing",publication:"Mount"},second:{instance:"Peer",publication:"Mount"},gap:30,opposite:false}]}});
  expect(Math.abs(mate.measurements.placements.Peer.translation[2]-4)).toBeCloseTo(30);
  const privateRev=await data(request,inside.root+"/revisions/1");
  expect(privateRev.document.parameters.SECRET_WALL).toBe(2);expect((await data(request,inside.path+"/revisions/2")).document.instances).toHaveLength(2);
  const revised=await data(request,inside.root+"/revisions",{base_revision:1,command_id:randomUUID(),document:{...privateRev.document,parameters:{SECRET_WALL:3}}});
  expect(revised.measurements.volume).toBeGreaterThan(privateRev.measurements.volume);
  expect((await data(request,root)).current_revision).toBe(1);expect((await data(request,path+"/revisions/2")).document.instances).toHaveLength(2);
});

test("E93B real conversation restricts an existing supplier release then renames its one approved mark",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");test.setTimeout(330_000);
  const {project,assembly,path}=await supplierFrame(request,true);
  const original=(await data(request,path+"/revisions/1")).document;
  await open(page,project.id,"装配");
  let releaseMetadata!:()=>void;
  const gate=new Promise<void>(resolve=>{releaseMetadata=resolve;});
  await page.route("**"+path,async route=>{await gate;await route.continue();},{times:1});
  const loading=page.waitForRequest(r=>new URL(r.url()).pathname===path);
  await label(page,"打开装配").selectOption(assembly.id);await loading;
  try {await expect(button(page,"设计对话")).toBeDisabled();} finally {releaseMetadata();}
  await button(page,"设计对话").click();
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:145_000});
    return (await data(request,path+"/revisions/"+n)).document;
  }
  const one=await ask("请编辑当前已保存的供应商交付清单 delivery1，移除公开接口 Drive。保留原来的 Housing 外形、Mount 接口和 FlatA 标注，内部装配不动，直接保存。",2);
  const two=await ask("把刚才那份清单里唯一保留的公开标注从 FlatA 改叫 FlatB。只改对外名称，仍取原制造标注；保持上轮的接口和组件设置，直接保存。",3);
  const base=original.supplier_releases[0].components[0],current=two.supplier_releases[0].components[0];
  expect(one.supplier_releases[0].components).toEqual([{...base,publications:{Mount:"SECRET_TOP"}}]);
  expect(current).toEqual({...base,publications:{Mount:"SECRET_TOP"},marks:{FlatB:"SECRET_TOL"}});
  expect(two.instances).toEqual(original.instances);
  for(const [rev,mark] of [[2,"FlatA"],[3,"FlatB"]] as const){
    const res=await request.get(path+"/revisions/"+rev+"/supplier/delivery1.vibecatia",{headers:{Authorization:"Bearer "+requireTestDeployment()}});
    expect(res.ok(),res.statusText()).toBe(true);const text=Buffer.from(unzipSync(await res.body())["manifest.json"]).toString();
    expect(text).toContain(mark);expect(text).not.toContain("SECRET");expect(text).not.toContain("Drive");
  }
});

function hybridPanel(withGroups=false) {
  return {features:[
    {id:"rail",kind:"curve",curve_type:"polyline",points:[[0,0,0],[30,0,0]]},
    {id:"main",kind:"surface_extrude",curve:"rail",axis:"Y",distance:20},
    {id:"wall",kind:"surface_extrude",curve:"rail",axis:"Z",distance:7},
    {id:"trim",kind:"surface_trim",surface:"main",plane:"YZ",offset:15},
    {id:"solid",kind:"surface_thicken",surface:"trim",thickness:3}
  ],outputs:["solid"],publications:{Mount:{kind:"plane",reference:{source:"solid",side:"+X"}}},
  geometry_sets:withGroups?[{id:"skeleton",name:"骨架",members:["rail"]},
    {id:"master",name:"主面",kind:"ordered",members:["main","wall"]},
    {id:"finish",name:"修边",kind:"ordered",parent:"master",members:["trim","solid"]}]:[]};
}

test("E94 organizes a hybrid panel, previews dependent faces, rejects a cycle and restores the nested tree from a package",async({request,page})=>{
  test.setTimeout(200_000);
  page.setDefaultTimeout(20_000);
  const {project,root}=await seed(request,"E94 曲面工程",hybridPanel());
  await open(page,project.id,"零件");await page.getByText("几何集与构建顺序",{exact:true}).click();
  async function define(id:string,name:string,kind:string,parent=""){
    await label(page,"集合标识").fill(id);await label(page,"集合名称").fill(name);
    await label(page,"集合类型").selectOption(kind);await label(page,"上级集合").selectOption(parent);
    await button(page,"预览集合定义").click();await button(page,"应用几何集变更").click();
  }
  async function preview(feature:string,to:string,before=""){
    await label(page,"待移动特征").selectOption(feature);await label(page,"目标几何集").selectOption(to);
    await label(page,"插入到成员之前").selectOption(before);await button(page,"预览移动影响").click();
  }
  await define("skeleton","骨架","geometrical");await define("master","主面","ordered");await define("finish","修边","ordered","master");
  for(const [feature,to] of [["rail","skeleton"],["main","master"],["wall","master"],["trim","finish"],["solid","finish"]]){
    await preview(feature,to);await button(page,"应用几何集变更").click();
  }
  const grouped=await save(page,project.id,2);
  expect(grouped.measurements.volume).toBeCloseTo(900);expect(grouped.document.geometry_sets[2].parent).toBe("master");
  const query=(path:string,revision:number,kind:string,payload:object)=>data(request,path+"/revisions/"+revision+"/selection/"+kind,payload);
  const z=grouped.measurements.minimum[2]+1.5;
  const face={point:[30,10,z],normal:[1,0,0],source:"solid"},edge={point:[30,20,z],tolerance:.1,source:"solid"};
  const originalFace=await query(root,2,"face",face),originalEdge=await query(root,2,"edge",edge);
  await preview("main","finish","trim");
  const impact=page.getByRole("region",{name:"几何集变更预览"});await expect(impact).toContainText("main、trim、solid");
  await expect(impact).toContainText("Mount");await button(page,"应用几何集变更").click();
  await preview("wall","finish","main");await button(page,"应用几何集变更").click();
  const changed=await save(page,project.id,3);
  expect(changed.document.features.map((f:{id:string})=>f.id)).toEqual(["rail","wall","main","trim","solid"]);
  expect(changed.measurements.volume).toBeCloseTo(900);expect(changed.measurements.publications).toEqual(grouped.measurements.publications);
  await preview("main","finish");await expect(page.getByRole("alert")).toContainText("循环");
  await expect(button(page,"应用几何集变更")).toHaveCount(0);expect((await data(request,root)).current_revision).toBe(3);
  await page.getByText("项目包",{exact:true}).click();const event=page.waitForEvent("download");await button(page,"下载已保存项目包").click();
  const upload=page.waitForResponse(r=>r.url().endsWith("/api/projects/import-package"));
  await label(page,"VibeCATIA 项目包").setInputFiles({name:"panel.vibecatia",mimeType:"application/zip",buffer:await readFile((await (await event).path())!)});
  const res=await upload;expect(res.status(),await res.text()).toBe(201);const restored="/api/projects/"+(await res.json()).id;
  expect((await data(request,restored+"/revisions/2")).document).toEqual(grouped.document);
  expect((await data(request,restored+"/revisions/3")).document).toEqual(changed.document);
  expect(await query(restored,3,"face",face)).toEqual(originalFace);expect(await query(restored,3,"edge",edge)).toEqual(originalEdge);
});

test("E94B real conversation organizes the selected surface then uses the previous destination to reorder a shared guide consumer",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");test.setTimeout(320_000);
  const {project,root}=await seed(request,"E94 对话混合集",hybridPanel(true));
  await open(page,project.id,"零件");await page.getByText("几何集与构建顺序",{exact:true}).click();
  await page.getByRole("navigation",{name:"几何集树"}).getByRole("button",{name:"main",exact:true}).click();
  await button(page,"设计对话").click();
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:130_000});
    return data(request,root+"/revisions/"+n);
  }
  const one=await ask("把我选中的曲面特征移到名为修边的有序几何集，放在 trim 成员之前。只调整分组，保留原几何和发布接口，直接保存。",2);
  expect(one.document.geometry_sets[2].members).toEqual(["main","trim","solid"]);
  const thread=await label(page,"打开设计对话").inputValue();
  const turn=(await data(request,"/api/design/threads/"+thread)).turns.at(-1);
  expect(turn.result.geometry_moves).toEqual([{kind:"move_geometry_member",feature:"main",destination:"finish",before:"trim"}]);
  const two=await ask("把同样复用骨架导线的另一个曲面 wall 也移进刚才那个有序集，排在刚移动的曲面前面。别改造型或发布接口，直接保存。",3);
  expect(two.document.geometry_sets[2].members).toEqual(["wall","main","trim","solid"]);
  expect(two.document.features.map((f:{id:string})=>f.id)).toEqual(["rail","wall","main","trim","solid"]);
  expect(two.measurements.publications.Mount).toEqual(one.measurements.publications.Mount);expect(two.measurements.volume).toBeCloseTo(900);
});

async function pickShaftRim(page:Page, radius:4|6, viewportTitle="CAD 三维视口") {
  const viewport=label(page,viewportTitle);
  await expect(viewport).toHaveAttribute("aria-busy","false");
  await button(page,"俯视").click();
  if(viewportTitle!=="料口圆边选取视口"){
    const mode=button(page,"拾取边");
    if(await mode.getAttribute("aria-pressed")!=="true") await mode.click();
  }
  const {width,height}=(await viewport.boundingBox())!;
  const tan=Math.tan(19*Math.PI/180);
  const camera=Math.hypot(12,12,26)/2 / Math.sin(Math.atan(tan*Math.min(1,width/height)))*1.15;
  const distance=camera-(radius===4?13:1);
  const pixels=radius*.99*height/(2*tan*distance*Math.SQRT2);
  const picked=viewportTitle!=="设计三维视口" ? page.waitForResponse(r=>r.url().endsWith("/selection/edge"),{timeout:12_000}) : null;
  await viewport.click({position:{x:width/2+pixels,y:height/2+pixels}});
  if(!picked) return;
  const response=await picked;
  expect(response.ok(),await response.text()).toBe(true);
  return (await response.json()).reference;
}

test("E78C real conversation uses the picked shaft rim as the sheet midsurface and keeps that exact edge across a seam move",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(230_000);const {project,root}=await seed(request,"轴端卷套",shaftBlank());
  await open(page,project.id,"零件");await button(page,"设计对话").click();
  await pickShaftRim(page,4,"设计三维视口");
  await expect(label(page,"本轮参考几何").getByRole("button",{name:/^移除 边/})).toHaveCount(1);
  async function ask(prompt:string,n:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:115_000});
    return data(request,root+"/revisions/"+n);
  }
  const submitted=page.waitForResponse(r=>r.request().method()==="POST" && /\/design\/threads\/[a-f0-9-]+\/turns$/.test(r.url()));
  const first=await ask("以我刚刚点选的这条圆边为板厚中面轮廓，新建一个独立的整圈钣金卷壁 collar，沿该圆的法向轴向宽 5 mm、板厚 1 mm、K 因子 0.4，起缝角为 0°。关联这条圆边，保留轴体和卷壁可见。",2);
  const turn=await (await submitted).json(), edge=turn.context.part.selections[0].reference;
  expect(edge).toMatchObject({source:"shaft"});
  const initial=first.document.features.at(-1);
  expect(initial).toMatchObject({id:"collar",kind:"rolled_wall",profile:{kind:"edge",source:edge,position:"middle"}});
  expect(first.document.outputs.toSorted()).toEqual(["collar","shaft"]);
  const next=await ask("只把这段卷壁的起缝沿轮廓移到 90°。沿用同一条选边和板厚中面位置，保持已有输出。",3);
  expect(next.document.features.at(-1)).toEqual({...initial,seam_angle:90});
  const a=first.measurements.sheet_metal.collar, b=next.measurements.sheet_metal.collar;
  for(const profile of [a,b]){
    expect(profile.length).toBeCloseTo(2*Math.PI*3.9,6);
    expect(profile.roll.inner_radius_mm).toBeCloseTo(3.5,6);expect(profile.roll.outer_radius_mm).toBeCloseTo(4.5,6);
    expect(profile.roll.center_mm[2]).toBeCloseTo(26,6);
  }
  const [from,to]=[a,b].map(row=>row.roll.seam_line_mm[0] as number[]);
  expect(Math.hypot(from[0]-to[0],from[1]-to[1],from[2]-to[2])).toBeCloseTo(4.5*Math.SQRT2,6);
  expect(next.measurements.volume).toBeCloseTo(first.measurements.volume,5);
});

test("E83 extracts shaft runout and cylindricity into associative drawing frames, rebinds a lost datum and exports AP242",async({page,request})=>{
  test.setTimeout(200_000);
  const {project,root}=await seed(request,"E83 阶梯轴",shaftBlank());
  await open(page,project.id,"零件");
  const marks=page.getByText("三维制造标注",{exact:true});
  const showMarks=async()=>{if(!await label(page,"制造标注类型").isVisible()) await marks.click();};
  async function datum(letter:string) {
    await label(page,"制造标注类型").selectOption("datum");
    await label(page,"基准几何").selectOption("axis");
    await label(page,"基准字母").selectOption(letter);
    const ref=await pickShaftRim(page,6);
    expect(ref.rim.concentric).toEqual([2,2]);
    await button(page,"添加三维标注").click();
  }
  await showMarks();
  await datum("A");
  for(const [type,value] of [["circular_runout",".016"],["total_runout",".025"],["cylindricity",".009"]]) {
    await label(page,"制造标注类型").selectOption(type);
    if(type!=="cylindricity") await label(page,"第一基准").selectOption("pmi1");
    await label(page,"制造公差 mm").fill(value);
    await pickShaftRim(page,4);
    await button(page,"添加三维标注").click();
  }
  const first=await save(page,project.id,2);
  expect(first.measurements.manufacturing_marks.map((m:{radius_mm:number})=>m.radius_mm)).toEqual([6,4,4,4]);
  await button(page,"工程图").click();
  await label(page,"新图纸名称").fill("阶梯轴检验图");
  await button(page,"新建图纸").click();
  await label(page,"图纸源模型").selectOption("part:"+project.id);
  const docId=await label(page,"打开图纸").inputValue();
  const target=root+"/drawings/"+docId;
  const annotations=page.getByRole("region",{name:"关联标注"});
  await annotations.getByRole("combobox",{name:"标注类型",exact:true}).selectOption("manufacturing_projection");
  for(let i=1;i<=4;i++) {
    await button(page,"添加标注").click();
    await expect(annotations.getByLabel("来源三维标注",{exact:true}).nth(i-1)).toHaveValue("pmi"+i);
  }
  async function saveDrawing(n:number) {
    await button(page,"保存图纸修订").click();
    await expect(page.getByText("已保存 · 图纸修订 "+n,{exact:true})).toBeVisible();
    return data(request,target+"/revisions/"+n+"/sheet");
  }
  const a=await saveDrawing(1);
  expect(a.annotations.map((m:{text:string})=>m.text)).toEqual(["A","0.016 · A","0.025 · A","0.009"]);
  await button(page,"零件").click();
  await showMarks();
  await page.locator("summary").filter({hasText:"被 pmi2、pmi3 引用"}).click();
  await button(page,"移除 pmi1 并保留待重绑公差").click();
  await button(page,"保存修订").click();
  await expect(page.getByText(/pmi2.*missing datum/).first()).toBeVisible();
  expect((await data(request,root)).current_revision).toBe(2);
  await datum("B");
  for(const item of ["pmi2","pmi3"]) await label(page,"修复 "+item+" 的基准 pmi1").selectOption("pmi5");
  await label(page,"pmi2 公差 mm").fill(".021");
  const rebound=await save(page,project.id,3);
  expect(rebound.document.manufacturing_marks.find((m:{id:string})=>m.id==="pmi5").reference)
    .toEqual(first.document.manufacturing_marks[0].reference);
  await label(page,"导出格式").selectOption("step");
  await button(page,"导出当前修订 STEP").click();
  const stepDownload=page.waitForEvent("download");
  await page.getByRole("region",{name:"导出任务"}).getByRole("listitem").filter({hasText:"修订 3 · STEP"})
    .getByRole("button",{name:"下载",exact:true}).click();
  const step=(await readFile((await (await stepDownload).path())!)).toString();
  for(const entity of ["AP242","CYLINDRICITY_TOLERANCE","CIRCULAR_RUNOUT_TOLERANCE","TOTAL_RUNOUT_TOLERANCE","DATUM_SYSTEM"])
    expect(step).toContain(entity);
  await button(page,"工程图").click();
  await label(page,"打开图纸").selectOption(docId);
  await button(page,"采用图纸来源新修订").click();
  await button(page,"保存图纸修订").click();
  await expect(page.getByText(/找不到三维标注 pmi1/).first()).toBeVisible();
  await annotations.getByLabel("来源三维标注",{exact:true}).first().selectOption("pmi5");
  const b=await saveDrawing(2);
  expect(b.annotations.map((m:{text:string})=>m.text)).toEqual(["B","0.021 · B","0.025 · B","0.009"]);
  expect(b.annotations[1].anchor_mm).toEqual(a.annotations[1].anchor_mm);
  expect((await data(request,target+"/revisions/1/sheet")).annotations).toEqual(a.annotations);
  const download=page.waitForEvent("download");
  await button(page,"下载图纸").click();
  expect((await readFile((await (await download).path())!)).subarray(0,5).toString()).toBe("%PDF-");
});

test("E83B real conversation applies and edits a tolerance on a viewport-selected shaft cylinder",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {project,root}=await seed(request,"E83 标注对话",{...shaftBlank(),manufacturing_marks:[
    {kind:"datum",id:"bearing",letter:"A",reference:{source:"shaft",rim:{plane:{source:"shaft",side:"-Z"},center:[0,0,0]}}}]});
  await open(page,project.id,"零件");
  const ref=await pickShaftRim(page,4);
  await button(page,"设计对话").click();
  async function message(text:string,revision:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(text);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+revision,{timeout:120_000});
    return data(request,root+"/revisions/"+revision);
  }
  const first=await message("在刚选的圆边所属的圆柱面上新增圆跳动公差 0.016 mm，相对于已有的基准轴 A，保存到当前零件。",2);
  const tolerance=first.document.manufacturing_marks.find((m:{kind:string})=>m.kind==="circular_runout");
  expect(tolerance).toMatchObject({reference:ref,value_mm:.016,datums:["bearing"]});
  const revised=await message("把刚才那项圆跳动改为 0.021 mm，保留原来的圆柱面和基准关系，保存。",3);
  expect(revised.document.manufacturing_marks.find((m:{id:string})=>m.id===tolerance.id)).toEqual({...tolerance,value_mm:.021});
  expect(revised.measurements.manufacturing_marks.find((m:{id:string})=>m.id===tolerance.id).radius_mm).toBeCloseTo(4);
});

test("E73A updates an offset section when a named hole moves and publishes its auxiliary view on page two", async ({ page, request }) => {
  const stock = plate(80, 26, 10);
  const { project, root } = await seed(request, "E73 剖视板", { ...stock, features: [...stock.features,
    { id: "machined", kind: "holes", body: "solid", diameter: 6, support: { source: "solid", side: "+Z" },
      centers: [{ id: "a", point: [-18, -4] }, { id: "b", point: [16, 6] }] },
    { id: "faceprofile", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 12 }] },
    { id: "blank", kind: "extrude", sketch: "faceprofile", distance: 3 },
    { id: "inclined", kind: "transform", source: "blank", axis: "X", angle: 30, translation: [55, 0, 0] }],
    outputs: ["machined", "inclined"], publications: { P1: { kind: "feature_hole", source: "machined", center: "a" },
      P2: { kind: "feature_hole", source: "machined", center: "b" },
      Slope: { kind: "plane", reference: { source: "inclined", normal: [0, -0.5, Math.sqrt(3) / 2] } } } });
  await open(page, project.id, "工程图");
  await label(page, "新图纸名称").fill("定位与安装面");
  await button(page, "新建图纸").click();
  await label(page, "图纸源模型").selectOption("part:" + project.id);
  const id = await label(page, "打开图纸").inputValue();
  await label(page, "图幅").selectOption("A3");
  await page.getByText("生产图纸视图", { exact: true }).click();
  await button(page, "添加生产视图").click();
  await label(page, "剖切站 1").selectOption("P1");
  await label(page, "剖切站 2").selectOption("P1");
  await button(page, "保存图纸修订").click();
  await expect(page.getByText(/各站点须沿指定方向递增/).first()).toBeVisible();
  await label(page, "剖切站 2").selectOption("P2");
  await button(page, "添加图纸页").click();
  await page.getByText("生产图纸视图", { exact: true }).click();
  await label(page, "生产视图类型").selectOption("auxiliary");
  await button(page, "添加生产视图").click();
  await expect(label(page, "辅助投影平面")).toHaveValue("Slope");
  await button(page, "保存图纸修订").click();
  await expect(page.getByText("已保存 · 图纸修订 1", { exact: true })).toBeVisible();
  const path = root + "/drawings/" + id;
  const check = async (rev: number, x: number) => {
    const row = await data(request, path + "/revisions/" + rev);
    const cut = row.measurements.views.find((v: { kind: string }) => v.kind === "stepped_section");
    expect(cut.station_centers_mm).toEqual([[-18, -4], [x, 6]]);
    const auxiliary = row.measurements.additional_pages[0].views.find((v: { kind: string }) => v.kind === "auxiliary");
    expect(auxiliary.plane.direction[1]).toBeCloseTo(-.5, 6);
    const lengths = auxiliary.edge_anchors.map(([[x1, y1], [x2, y2]]: number[][]) => Math.round(Math.hypot(x1 - x2, y1 - y2) * 100) / 100);
    expect(lengths).toEqual(expect.arrayContaining([20, 12]));
  };
  await check(1, 16);
  await button(page, "零件").click();
  await page.locator(".feature-list").getByText("machined", { exact: true }).click();
  await button(page, "编辑特征").click();
  await page.getByRole("group", { name: "孔中心 2 · b", exact: true }).getByLabel("中心 X mm", { exact: true }).fill("20");
  await button(page, "应用特征").click();
  await save(page, project.id, 2);
  await button(page, "工程图").click();
  await label(page, "打开图纸").selectOption(id);
  await button(page, "采用图纸来源新修订").click();
  await button(page, "保存图纸修订").click();
  await expect(page.getByText("已保存 · 图纸修订 2", { exact: true })).toBeVisible();
  await check(2, 20);
  await check(1, 16);
  const exportFile = page.waitForEvent("download");
  await button(page, "下载图纸").click();
  expect((await readFile((await (await exportFile).path())!)).toString("latin1")).toMatch(/\/Count\s+2\b/);
});

test("E73B retains true shaft length across a break and measures a bounded local cut", async ({ page, request }) => {
  const { project, root } = await seed(request, "E73 长轴", { features: [
    { id: "profile", kind: "sketch", plane: "YZ", profiles: [{ kind: "circle", diameter: 16 }] },
    { id: "shaft", kind: "extrude", sketch: "profile", distance: 120 }], outputs: ["shaft"] });
  await open(page, project.id, "工程图");
  await label(page, "新图纸名称").fill("长轴加工图");
  await button(page, "新建图纸").click();
  await label(page, "图纸源模型").selectOption("part:" + project.id);
  await label(page, "图幅").selectOption("A3");
  await page.getByText("生产图纸视图", { exact: true }).click();
  await label(page, "生产视图类型").selectOption("broken");
  await button(page, "添加生产视图").click();
  await label(page, "断裂起点 mm").fill("20");
  await label(page, "断裂终点 mm").fill("90");
  await label(page, "生产视图类型").selectOption("breakout");
  await button(page, "添加生产视图").click();
  for (const [i, x] of [8, 18, 18, 8].entries()) await label(page, "边界点 " + (i + 1) + " X mm").fill(String(x));
  await label(page, "局部剖深 mm").fill("30");
  await button(page, "保存图纸修订").click();
  await expect(page.getByText(/所设局部剖深/).first()).toBeVisible();
  await label(page, "局部剖深 mm").fill("4");
  await button(page, "保存图纸修订").click();
  await expect(page.getByText("已保存 · 图纸修订 1", { exact: true })).toBeVisible();
  const sheet = await data(request, root + "/drawings/" + await label(page, "打开图纸").inputValue() + "/revisions/1/sheet");
  const shortened = sheet.views.find((v: { kind: string }) => v.kind === "broken");
  expect(shortened.original_width_mm).toBeCloseTo(120, 5);
  expect(shortened.drawn_width_mm).toBeCloseTo(55, 5);
  expect(sheet.views.find((v: { kind: string }) => v.kind === "breakout").cut_area_mm2).toBeCloseTo(80, 5);
  expect(sheet.texts).toContainEqual(expect.objectContaining({ layer: "DIMENSION", view: "broken-1", text: "120" }));
  expect(sheet.lines.filter((line: { layer: string }) => line.layer === "BREAK")).toHaveLength(2);
});

test("E46 publishes multiple pages with independent sections and a fixed common source", async ({ page, request }) => {
  const { project, root } = await seed(request, "E46 模型", plate());
  const drawing = await data(request, root + "/drawings", { name: "多页加工图" });
  const path = root + "/drawings/" + drawing.id;
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    title: "总览", source: { kind: "part", project_id: project.id, revision: 1 }, views: [{ id: "front", kind: "front" }],
  } });
  await open(page, project.id, "工程图");
  await label(page, "打开图纸").selectOption(drawing.id);
  await expect(page.getByText("已保存 · 图纸修订 1", { exact: true })).toBeVisible();
  await button(page, "添加图纸页").click();
  await label(page, "图纸标题").fill("两个高度的剖面");
  await label(page, "图幅").selectOption("A3");
  await page.getByRole("checkbox", { name: "剖切截面", exact: true }).check();
  await label(page, "剖切 Z mm").fill("2");
  await button(page, "添加剖切视图").click();
  await label(page, "剖切 2 Z mm").fill("4");
  await button(page, "预览图纸").click();
  await expect(page.getByRole("img", { name: "工程图纸预览" })).toContainText("两个高度的剖面", { timeout: 75_000 });
  await button(page, "保存图纸修订").click();
  await expect(page.getByText("已保存 · 图纸修订 2", { exact: true })).toBeVisible();
  const installed = await data(request, path + "/revisions/2");
  expect(installed.document.source.revision).toBe(1);
  expect(installed.document.additional_pages[0]).toMatchObject({ paper: "A3", views: [
    { kind: "front" }, { kind: "section", section_height: 2 }, { kind: "section", section_height: 4 },
  ] });
  const preview = page.getByRole("img", { name: "工程图纸预览" });
  await label(page, "图纸页").selectOption("0");
  await expect(preview).toContainText("总览");
  await label(page, "图纸页").selectOption("1");
  await expect(preview).toContainText("Z=4 mm");
  const pending = page.waitForEvent("download");
  await button(page, "下载图纸").click();
  const bytes = await readFile((await (await pending).path())!);
  expect(bytes.toString("ascii")).toMatch(/\/Count\s+2\b/);
});

test("E47 detects an inter-sample collision in a child drive and opens its native GLB pose", async ({ page, request }) => {
  const { project, root } = await seed(request, "E47 两级运动机构", plate(2, 2, 2));
  const assembly = await data(request, root + "/assemblies", { name: "滑台和随动刀具" });
  const path = root + "/assemblies/" + assembly.id;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "carriage", name: "滑台", source, translation: [0, 0, 10] },
    { id: "tool", name: "刀具", source },
    { id: "stop", name: "挡块", source, fixed: true, translation: [14, 3.5, 0] },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await label(page, "检查组件 1").selectOption("tool");
  await label(page, "检查组件 2").selectOption("stop");
  await page.getByText("多关节行程与连续干涉", { exact: true }).click();
  await label(page, "驱动 2 父组件").selectOption("carriage");
  await label(page, "驱动 1 终值 mm").fill("40");
  await label(page, "驱动 2 轴向").selectOption("Y");
  const response = page.waitForResponse(item => item.url().endsWith("/mechanism") && item.request().method() === "POST");
  await button(page, "检查多关节行程").click();
  const report = await (await response).json();
  expect(report.status).toBe("interference");
  expect(report.collision.time).toBeGreaterThan(0.3);
  expect(report.collision.time).toBeLessThan(0.31);
  expect(report.collision.overlap_mm3).toBeGreaterThan(0);
  const mesh = page.waitForResponse(item => item.url().endsWith("/mechanism/mesh"));
  await button(page, "定位机构位姿").click();
  expect((await (await mesh).body()).subarray(0, 4).toString()).toBe("glTF");
  await expect(page.locator(".viewport-marks")).toContainText("干涉位置");
  expect((await data(request, path + "/revisions/1")).document.instances[1].translation).toEqual([0, 0, 0]);
});

test("E48 folds two adjacent tray flanges and exports horizontal and vertical bend lines", async ({ page }) => {
  await enter(page);
  const id = await newPart(page, "E48 邻边钣金 " + randomUUID().slice(0, 8));
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("sheet_tray");
  await button(page, "应用特征").click();
  const result = await save(page, id, 1);
  expect(result.measurements.solid_count).toBe(1);
  const key = result.document.outputs[0];
  const flat = result.measurements.sheet_metal[key];
  expect(flat.length).toBeCloseTo(90.969026, 5);
  expect(flat.width).toBeCloseTo(70.969026, 5);
  expect(flat.outline).toHaveLength(12);
  expect(flat.bends).toHaveLength(2);
  const file = page.waitForEvent("download");
  await button(page, "下载展开 DXF").click();
  const bytes = await readFile((await (await file).path())!);
  expect(bytes.toString()).toContain("BEND_UP");
});

test("E49 has browser-selected manufacturing marks and exports STEP AP242 semantic tolerances", async ({ page, request }) => {
  const { project } = await seed(request, "E49 制造标注板", plate());
  await open(page, project.id, "零件");
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const view = label(page, "CAD 三维视口");
  const { width, height } = (await view.boundingBox())!;
  await view.click({ position: { x: width / 2, y: height / 2 } });
  await page.getByText("三维制造标注", { exact: true }).click();
  await label(page, "制造公差 mm").fill("0.025");
  await button(page, "添加三维标注").click();
  const applied = await save(page, project.id, 2);
  expect(applied.measurements.manufacturing_marks).toMatchObject([{ kind: "flatness", source: "solid", value_mm: 0.025 }]);
  await expect(page.locator(".viewport-marks")).toContainText("平面度 0.025 mm");
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const pending = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 2 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await pending).path())!)).toString();
  expect(step).toContain("AP242");
  expect(step).toContain("FLATNESS_TOLERANCE");
});

test("E60A selects datum faces and a hole, saves MMC position and publishes semantic AP242", async ({ page, request }) => {
  const document = plate();
  const { project } = await seed(request, "E60A 孔位与基准", { ...document, outputs: ["ring"],
    features: [...document.features, { id: "ring", kind: "holes", body: "solid", diameter: 6, centers: [[0, 0]] }] });
  await open(page, project.id, "零件");
  await page.getByText("三维制造标注", { exact: true }).click();
  const view = label(page, "CAD 三维视口");
  await expect(view).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await view.boundingBox())!;
  const tangent = Math.tan(19 * Math.PI / 180);
  const distance = Math.hypot(40, 20, 6) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
  const offset = 6 * height / (2 * tangent * (distance - 3));
  await label(page, "制造标注类型").selectOption("datum");
  for (const [orientation, letter] of [["俯视", "A"], ["前视", "B"], ["右视", "C"]]) {
    await button(page, orientation).click();
    await button(page, "拾取面").click();
    const response = page.waitForResponse(item => item.url().endsWith("/selection/face"), { timeout: 12_000 });
    await view.click({ position: { x: width / 2 + (letter === "A" ? offset : 0), y: height / 2 } });
    expect((await response).ok()).toBe(true);
    await label(page, "基准字母").selectOption(letter);
    await button(page, "添加三维标注").click();
  }
  await label(page, "制造标注类型").selectOption("position");
  await label(page, "第一基准").selectOption({ label: "A" });
  await label(page, "第二基准").selectOption({ label: "B" });
  await label(page, "第三基准").selectOption({ label: "C" });
  await label(page, "材料条件").selectOption("MMC");
  await label(page, "制造公差 mm").fill("0.08");
  await button(page, "俯视").click();
  await button(page, "拾取边").click();
  const response = page.waitForResponse(item => item.url().endsWith("/selection/edge"), { timeout: 12_000 });
  const radialOffset = offset * 3.05 / (6 * Math.SQRT2);
  await view.click({ position: { x: width / 2 + radialOffset, y: height / 2 + radialOffset } });
  const selected = await (await response).json();
  expect(selected).toMatchObject({ reference: { source: "ring", rim: {} } });
  for (const [i, coordinate] of [0, 0, 6].entries()) expect(selected.reference.rim.center[i]).toBeCloseTo(coordinate, 6);
  await button(page, "添加三维标注").click();
  await expect(button(page, "移除 pmi1")).toBeDisabled();
  const revision = await save(page, project.id, 2);
  expect(revision.measurements.manufacturing_marks).toMatchObject([
    { kind: "datum", letter: "A" }, { kind: "datum", letter: "B" }, { kind: "datum", letter: "C" },
    { kind: "position", value_mm: 0.08, material: "MMC", datums: [{ letter: "A" }, { letter: "B" }, { letter: "C" }] },
  ]);
  await expect(page.locator(".viewport-marks")).toContainText("位置度 ⌀0.08 mm · MMC · A | B | C");
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const pending = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 2 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await pending).path())!)).toString();
  for (const entity of ["AP242", "DATUM_SYSTEM", "POSITION_TOLERANCE", ".MAXIMUM_MATERIAL_REQUIREMENT.", "TOLERANCE_ZONE"]) {
    expect(step).toContain(entity);
  }
  expect(step).not.toContain("RUNOUT_ZONE_DEFINITION");
});

test("E50 rebuilds round sheet embossing and distinguishes forming marks from cut circles", async ({ page }) => {
  await enter(page);
  const id = await newPart(page, "E50 钣金压凸 " + randomUUID().slice(0, 8));
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("sheet_tray");
  await button(page, "应用特征").click();
  const tray = await save(page, id, 1);
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("sheet_emboss");
  await label(page, "压凸高度 mm").fill("-2");
  await button(page, "应用特征").click();
  const formed = await save(page, id, 2);
  expect(formed.measurements.minimum[2]).toBeCloseTo(-3, 5);
  expect(formed.measurements.solid_count).toBe(1);
  const flat = formed.measurements.sheet_metal[formed.document.outputs[0]];
  expect(flat.length).toBeCloseTo(tray.measurements.sheet_metal[tray.document.outputs[0]].length, 5);
  expect(flat.holes).toEqual([]);
  expect(flat.forming_marks).toMatchObject([{ x: 30, y: 20, radius: 10, height: -2 }]);
  const file = page.waitForEvent("download");
  await button(page, "下载展开 DXF").click();
  const bytes = await readFile((await (await file).path())!);
  expect(bytes.toString()).toContain("FORM_DOWN");
});

test("E61A creates a corner relief, checks forming risk, and delivers the elliptical emboss and rolling direction", async ({ page }) => {
  await enter(page);
  const id = await newPart(page, "E61A 椭圆压凸与法兰角接 " + randomUUID().slice(0, 8));
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("sheet_tray");
  await label(page, "法兰 1 直段 mm").fill("20");
  await label(page, "法兰 2 直段 mm").fill("15");
  await label(page, "法兰 2 折弯角 °").fill("-90");
  await button(page, "添加角接").click();
  await label(page, "角接 1 基板角").selectOption("x_max_y_max");
  await label(page, "角接 1 要求最小间隙 mm").fill("4");
  await page.getByRole("checkbox", { name: "评估折弯开裂和回弹" }).check();
  await label(page, "板材名称").fill("Steel 250");
  await label(page, "轧制方向").selectOption("X");
  await button(page, "应用特征").click();
  const source = await save(page, id, 1);
  const original = source.measurements.sheet_metal[source.document.outputs[0]];
  expect(original.corner_joints[0].clearance_mm).toBeCloseTo(3 * Math.SQRT2, 8);
  expect(original.corner_joints[0].within_limit).toBe(true);
  expect(original.bends[0].forming).toMatchObject({ crack_risk: true, outer_strain: 0.25, strain_direction: "X" });
  expect(original.bends[1].forming).toMatchObject({ crack_risk: false, outer_strain: 0.25, strain_direction: "Y" });
  expect(original.bends[1].forming.springback_deg).toBeCloseTo(0.64285228, 7);
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("sheet_emboss");
  await label(page, "压凸外半径 mm").fill("12");
  await page.getByRole("checkbox", { name: "使用椭圆压凸" }).check();
  await label(page, "压凸 Y 向外半径 mm").fill("9");
  await button(page, "应用特征").click();
  const formed = await save(page, id, 2);
  const blank = formed.measurements.sheet_metal[formed.document.outputs[0]];
  expect(blank.outline).toEqual(original.outline);
  expect(blank.forming_marks[0]).toMatchObject({ radius: 12, radius_y: 9, thickness_samples: { count: 48 } });
  expect(blank.forming_marks[0].thickness_samples.minimum_mm).toBeCloseTo(1.74255, 4);
  expect(blank.forming_marks[0].thickness_samples.maximum_mm).toBeCloseTo(2, 6);
  expect(formed.measurements.solid_count).toBe(1);
  await button(page, "查看展开图").click();
  await expect(page.getByRole("img", { name: "钣金展开图" }).locator("ellipse.FORM_UP")).toHaveAttribute("ry", "9");
  await expect(page.getByRole("status").filter({ hasText: "轧制方向 X" })).toContainText("开裂风险");
  const file = page.waitForEvent("download");
  await button(page, "下载展开 DXF").click();
  const dxf = (await readFile((await (await file).path())!)).toString();
  for (const text of ["ELLIPSE", "FORM_UP", "BEND_UP", "BEND_DOWN", "GRAIN", "VIBECATIA", "Steel 250"]) expect(dxf).toContain(text);
});

test("E61B compares released and loaded sheet geometry and preserves the grain direction in DXF", async ({ page, request }) => {
  test.setTimeout(360_000);
  const blank = plate(30, 4, 0.6);
  const { project, root } = await seed(request, "E61B 拉伸成形毛坯", blank);
  await open(page, project.id, "结构分析");
  const title = page.getByText("板材拉伸成形", { exact: true });
  const panel = page.locator("details").filter({ has: title });
  const result = panel.locator('[aria-label="板材成形结果"]');
  const reference = JSON.parse(await readFile(new URL("./fixtures/sheet-forming-reference.json", import.meta.url), "utf8"));
  await title.click();

  async function solve(depth: number, roll: "X" | "Y") {
    await label(page, "成形深度 mm").fill(String(depth));
    await label(page, "成形轧制方向").selectOption(roll);
    const submitted = page.waitForResponse(item => item.url().endsWith("/document-export-jobs") && item.request().method() === "POST");
    await panel.getByRole("button", { name: "求解板材成形", exact: true }).click();
    const response = await submitted;
    expect(response.status(), await response.text()).toBe(202);
    const job = await response.json();
    await expect.poll(async () => (await data(request, root + "/export-jobs/" + job.id)).status,
      { timeout: 140_000, intervals: [2200] }).toMatch(/^(succeeded|failed)$/);
    const status = await data(request, root + "/export-jobs/" + job.id);
    expect(status.status, status.error).toBe("succeeded");
    await expect(result.getByRole("status")).toContainText(`修订 1 · 成形深度 ${depth} mm · 轧制 ${roll}`);
    await expect(result.getByRole("img", { name: "落模和卸载轮廓" })).toBeVisible();
    const packageEvent = page.waitForEvent("download");
    await result.getByRole("button", { name: "下载成形报告与毛坯", exact: true }).click();
    const files = unzipSync(await readFile((await (await packageEvent).path())!));
    const [report, exactDxf] = [JSON.parse(Buffer.from(files["forming.json"]).toString()), Buffer.from(files["blank.dxf"])];
    const fileEvent = page.waitForEvent("download");
    await result.getByRole("button", { name: "下载毛坯 DXF", exact: true }).click();
    const file = await fileEvent;
    expect(file.suggestedFilename()).toBe("blank-r1.dxf");
    expect(await readFile((await file.path())!)).toEqual(exactDxf);
    const entities = dxfEntities(exactDxf.toString());
    const perimeter = entities.find(item => item.type === "LWPOLYLINE" && item.attrs["8"][0] === "CUT")!;
    expect(perimeter.attrs["90"]).toEqual(["4"]);
    expect(Number(perimeter.attrs["70"][0]) & 1).toBe(1);
    expect(perimeter.attrs["10"].map(Number)).toEqual([0, 30, 30, 0]);
    expect(perimeter.attrs["20"].map(Number)).toEqual([0, 0, 4, 4]);
    expect(perimeter.attrs["1000"]).toContain(roll);
    expect(perimeter.attrs["1000"]).toContain("hill48_ratios");
    const grain = entities.find(item => item.type === "LINE" && item.attrs["8"][0] === "GRAIN")!.attrs;
    const dx = Number(grain["11"][0]) - Number(grain["10"][0]);
    const dy = Number(grain["21"][0]) - Number(grain["20"][0]);
    expect(roll === "X" ? dx : dy).toBeGreaterThan(0);
    expect(roll === "X" ? dy : dx).toBe(0);
    expect(report).toMatchObject({ project_id: project.id, revision: 1, input: { blank: "solid", tool: { stroke_mm: depth },
      material: { rolling_direction: roll, plastic_strain_ratios: [1.7, 1.1, 2.2] } } });
    expect(report.blank_size_mm).toEqual([30, 4, 0.6]);
    expect(report.maximum_tool_force_n).toBeGreaterThan(0);
    expect(report.released_tool_force_n).toBeLessThan(1e-6);
    expect(report.loaded.centerline_thickness_mm).not.toEqual(report.released.centerline_thickness_mm);
    expect(Math.abs(report.springback_mm)).toBeGreaterThan(0.02);
    const independent = reference[roll];
    expect(depth).toBe(independent.depth_mm);
    expect(Math.abs(Math.abs(report.springback_mm) - independent.springback_mm)).toBeLessThan(0.03);
    expect(Math.abs(report.loaded.min_thickness_mm - independent.minimum_thickness_mm)).toBeLessThan(0.008);
    const risk = report.loaded.forming_limit_exceeded.map((sample: { position_mm: number[] }) =>
      Math.abs(sample.position_mm[0] - report.origin_mm[0]));
    if (independent.risk_abs_x_mm.length) {
      expect(risk.length).toBeGreaterThan(0);
      expect(Math.min(...risk)).toBeGreaterThan(independent.risk_abs_x_mm[0] - 1.5);
      expect(Math.max(...risk)).toBeLessThan(independent.risk_abs_x_mm[1] + 1.5);
      expect(risk.some((x: number) => x >= independent.risk_abs_x_mm[0] && x <= independent.risk_abs_x_mm[1])).toBe(true);
    } else expect(risk).toEqual([]);
    return { report, job };
  }

  const deep = await solve(3, "X");
  expect(deep.report.loaded.maximum_thinning_fraction).toBeGreaterThan(0.025);
  expect(deep.report.loaded.forming_limit_exceeded.length).toBeGreaterThan(0);
  expect(deep.report.loaded.forming_limit_exceeded[0].ratio).toBeGreaterThan(1);
  await result.getByLabel("结果曲线").selectOption("thickness");
  await expect(result.getByRole("img", { name: "成形前后中心线厚度" })).toBeVisible();
  await result.getByLabel("结果曲线").selectOption("shape");
  const shallow = await solve(1.8, "Y");
  expect(shallow.report.loaded.min_thickness_mm).toBeGreaterThan(deep.report.loaded.min_thickness_mm);
  expect(shallow.report.maximum_tool_force_n).toBeLessThan(deep.report.maximum_tool_force_n);
  expect(shallow.report.loaded.forming_limit_exceeded).toHaveLength(0);
  const revised = { ...blank, features: blank.features.map(feature => feature.kind === "extrude" ? { ...feature, distance: 0.7 } : feature) };
  await data(request, root + "/revisions", { base_revision: 1, command_id: randomUUID(), document: revised });
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const oldFile = await request.get(root + "/export-jobs/" + deep.job.id + "/file", { headers });
  expect(oldFile.ok()).toBe(true);
  expect(JSON.parse(Buffer.from(unzipSync(await oldFile.body())["forming.json"]).toString()).blank_size_mm).toEqual([30, 4, 0.6]);
});

test("E51 solves a planar four-bar over its requested range and flags an unreachable motion range", async ({ page, request }) => {
  const { project, root } = await seed(request, "E51 四杆机构", plate(2, 2, 2));
  const assembly = await data(request, root + "/assemblies", { name: "平面四杆机构" });
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const positions = { crank: [2, 0, 0], coupler: [6, 1.5, 0], rocker: [10, 1.5, 0], stopper: [40, 0, 0] };
  await data(request, root + "/assemblies/" + assembly.id + "/revisions", { base_revision: 0, command_id: randomUUID(),
    document: { instances: Object.entries(positions).map(([id, translation]) => ({ id, name: id, source, translation, fixed: id === "stopper" })) } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await label(page, "检查组件 1").selectOption("coupler");
  await label(page, "检查组件 2").selectOption("stopper");
  await page.getByText("多关节行程与连续干涉", { exact: true }).click();
  await page.getByRole("checkbox", { name: "四杆闭环" }).check();
  await button(page, "检查多关节行程").click();
  await expect(page.getByText(/已核查整段行程/)).toBeVisible();
  const pose = page.waitForResponse(item => item.url().endsWith("/mechanism/mesh"));
  await button(page, "定位机构位姿").click();
  expect((await (await pose).body()).subarray(0, 4).toString()).toBe("glTF");
  await label(page, "驱动 1 终值 °").fill("180");
  await button(page, "检查多关节行程").click();
  await expect(page.getByRole("alert")).toContainText("跨过死点或超出闭环可达范围");
});

async function doubleSlider(request: APIRequestContext) {
  const { project, root } = await seed(request, "E55 双闭环滑块", plate(1, 1, 1));
  const assembly = await data(request, root + "/assemblies", { name: "双滑块机构" });
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const components = { crank: [0, 0, 0], rodA: [5.5, 2, 0], sliderA: [8, 0, 0],
    rodB: [0.5, 2, 0], sliderB: [-2, 0, 0], stop: [6, 0, 0] };
  await data(request, root + "/assemblies/" + assembly.id + "/revisions", { base_revision: 0, command_id: randomUUID(),
    document: { instances: Object.entries(components).map(([id, translation]) => ({ id, name: id, source, translation, fixed: id === "stop" })) } });
  return { project, assembly };
}

test("E55 solves two coupled closed chains, validates slider travel and shows the saved assembly pose", async ({ page, request }) => {
  const { project, assembly } = await doubleSlider(request);
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await label(page, "检查组件 1").selectOption("sliderA");
  await label(page, "检查组件 2").selectOption("stop");
  await page.getByText("多关节行程与连续干涉", { exact: true }).click();
  await page.getByRole("checkbox", { name: "通用多闭环" }).check();
  await label(page, "驱动 1 组件").selectOption("crank");
  await label(page, "驱动 1 关节").selectOption("revolute");
  await label(page, "驱动 1 轴向").selectOption("vector");
  await label(page, "驱动 1 方向 Z").fill("2");
  await label(page, "驱动 1 终值 °").fill("20");
  for (const [index, component] of ["rodA", "sliderA", "rodB", "sliderB"].entries()) {
    const name = `从动 ${index + 1}`;
    await button(page, "添加从动关节").click();
    await label(page, name + " 组件").selectOption(component);
    if (component.startsWith("rod")) {
      await label(page, name + " 父组件").selectOption("crank");
      await label(page, name + " 关节").selectOption("revolute");
      await label(page, name + " 轴向").selectOption("Z");
      await label(page, name + " 原点 X mm").fill("3");
      await label(page, name + " 原点 Y mm").fill("4");
    }
  }
  for (const [index, end] of [8, -2].entries()) {
    const name = `闭环接头 ${index + 1}`, suffix = index === 0 ? "A" : "B";
    await button(page, "添加闭环接头").click();
    await label(page, name + " 第一组件").selectOption("rod" + suffix);
    await label(page, name + " 第二组件").selectOption("slider" + suffix);
    if (!index) await label(page, name + " 类型").selectOption("revolute");
    await label(page, name + " 支点 X mm").fill(String(end));
  }
  await label(page, "行程细分阈值").fill("0.1");
  const calculation = page.waitForResponse(item => item.url().endsWith("/mechanism"));
  await button(page, "检查多关节行程").click();
  const report = await (await calculation).json();
  expect(report.status).toBe("interference");
  expect(report.certified_intervals).toBe(0);
  expect(report.samples).toHaveLength(11);
  for (const sample of report.samples) {
    const angle = Math.PI * sample.time / 9;
    const x = 3 * Math.cos(angle) - 4 * Math.sin(angle), y = 3 * Math.sin(angle) + 4 * Math.cos(angle);
    const distance = Math.sqrt(41 - y * y);
    expect(sample.follower_values.sliderA).toBeCloseTo(x + distance - 8, 5);
    expect(sample.follower_values.sliderB).toBeCloseTo(x - distance + 2, 5);
  }
  await expect(page.getByRole("status").filter({ hasText: "行程内发生干涉" })).toBeVisible();
  const pose = page.waitForResponse(item => item.url().endsWith("/mechanism/mesh"));
  await button(page, "定位机构位姿").click();
  expect((await (await pose).body()).subarray(0, 4).toString()).toBe("glTF");
  await label(page, "从动 2 下限 mm").fill("-0.5");
  await button(page, "检查多关节行程").click();
  await expect(page.getByRole("alert")).toContainText("无法闭合或从动关节超限");
});

test("E58A saves a spatial reversing mechanism and recomputes against the newer assembly revision", async ({ page, request }) => {
  const { project, root } = await seed(request, "E58A 正交外机构", plate(0.1, 0.1, 0.1));
  const assembly = await data(request, root + "/assemblies", { name: "空间反向试验台" });
  const path = root + "/assemblies/" + assembly.id;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const distance = 3.25 / Math.SQRT2;
  const components = { turn: [0, 0, 0], slide: [1, 0, 0], turnFollow: [2, 0, 0], slideFollow: [3, 0, 0], stop: [3, distance, distance] };
  const instances = Object.entries(components).map(([id, translation]) => ({ id, name: id, source, translation, fixed: id === "stop" }));
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await label(page, "检查组件 1").selectOption("slideFollow");
  await label(page, "检查组件 2").selectOption("stop");
  await page.getByText("多关节行程与连续干涉", { exact: true }).click();
  await page.getByRole("checkbox", { name: "通用多闭环" }).check();
  await button(page, "添加驱动").click();
  for (const title of ["驱动 1", "驱动 2", "从动 1", "从动 2"]) {
    if (title.startsWith("从动")) await button(page, "添加从动关节").click();
    const rotational = title.endsWith("1");
    await label(page, title + " 组件").selectOption((rotational ? "turn" : "slide") + (title.startsWith("从动") ? "Follow" : ""));
    await label(page, title + " 关节").selectOption(rotational ? "revolute" : "prismatic");
    await label(page, title + " 轴向").selectOption("vector");
    await label(page, title + " 方向 X").fill(rotational ? "1" : "0");
    await label(page, title + " 方向 Y").fill("1");
    await label(page, title + " 方向 Z").fill(rotational ? "0" : "1");
  }
  await label(page, "驱动 1 终值 °").fill("20");
  await label(page, "驱动 2 终值 mm").fill("0");
  await button(page, "添加驱动 2 关键点").click();
  await label(page, "驱动 2 关键点 1 行程比例").fill("0.35");
  await label(page, "驱动 2 关键点 1 位置 mm").fill("3.25");
  for (const [index, component] of ["turn", "slide"].entries()) {
    const title = "闭环接头 " + (index + 1);
    await button(page, "添加闭环接头").click();
    await label(page, title + " 第一组件").selectOption(component + "Follow");
    await label(page, title + " 第二组件").selectOption(component);
    await label(page, title + " 类型").selectOption("fixed");
  }
  await label(page, "行程细分阈值").fill("0.1");
  const calculate = async (revision: number) => {
    const response = page.waitForResponse(item => item.url().endsWith(`/revisions/${revision}/mechanism`));
    await button(page, "检查多关节行程").click();
    const result = await response;
    expect(result.ok(), await result.text()).toBe(true);
    return result.json();
  };
  const initial = await calculate(1);
  expect(initial.collision.time).toBeCloseTo(0.35, 8);
  expect(initial.samples.filter((sample: { overlap_mm3: number }) => sample.overlap_mm3 > 0)).toHaveLength(1);
  expect(initial.unresolved.length).toBeGreaterThan(0);
  for (const sample of initial.samples) {
    const time: number = sample.time;
    expect(sample.follower_values.turnFollow).toBeCloseTo(20 * time, 6);
    expect(sample.follower_values.slideFollow).toBeCloseTo(3.25 * (time <= 0.35 ? time / 0.35 : (1 - time) / 0.65), 6);
    expect(sample.closure_error_mm).toBeLessThan(1e-7);
  }
  await label(page, "机构名称").fill("35% 换向循环");
  await button(page, "将机构添加到修订草稿").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2", { exact: true })).toBeVisible();
  const saved = await data(request, path + "/revisions/2");
  expect(saved.document.mechanisms[0].motion.drives[1].knots).toEqual([{ time: 0.35, value: 3.25 }]);
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await label(page, "已保存机构").selectOption({ label: "35% 换向循环" });
  await expect(label(page, "驱动 2 关键点 1 行程比例")).toHaveValue("0.35");
  expect((await calculate(2)).collision.time).toBeCloseTo(0.35, 8);
  await page.locator(".feature-list").getByRole("button", { name: /stop/ }).click();
  await expect(button(page, "移除选中组件")).toBeDisabled();
  await label(page, "位移 X mm").fill("10");
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 3", { exact: true })).toBeVisible();
  const updated = await data(request, path + "/revisions/3");
  expect(updated.document.mechanisms).toEqual(saved.document.mechanisms);
  await label(page, "已保存机构").selectOption({ label: "35% 换向循环" });
  const rerun = await calculate(3);
  expect(rerun.collision).toBeNull();
  expect(rerun.status).toBe("indeterminate");
});

test("E58B switches a saved crank and slider mechanism to its alternate closed branch", async ({ page, request }) => {
  const { project, assembly } = await doubleSlider(request);
  const path = `/api/projects/${project.id}/assemblies/${assembly.id}/revisions`;
  const original = await data(request, path + "/1");
  const motion = { first: "sliderA", second: "stop", travel_resolution: 0.1, gap_tolerance: 0.001,
    drives: [{ component: "crank", joint: "revolute", axis: "Z", start: 0, stop: 20, origin: [0, 0, 0] }],
    followers: [
      { component: "rodA", parent: "crank", joint: "revolute", axis: "Z", origin: [3, 4, 0], minimum: -150, maximum: 60 },
      { component: "sliderA", joint: "prismatic", axis: "X", origin: [0, 0, 0], minimum: -60, maximum: 60 },
      { component: "rodB", parent: "crank", joint: "revolute", axis: "Z", origin: [3, 4, 0], minimum: -60, maximum: 60 },
      { component: "sliderB", joint: "prismatic", axis: "X", origin: [0, 0, 0], minimum: -60, maximum: 60 },
    ], closures: [
      { first: "rodA", second: "sliderA", joint: "revolute", anchor: [8, 0, 0], axis_direction: [0, 0, 1] },
      { first: "rodB", second: "sliderB", joint: "spherical", anchor: [-2, 0, 0], axis_direction: [0, 0, 1] },
    ] };
  await data(request, path, { base_revision: 1, command_id: randomUUID(),
    document: { ...original.document, mechanisms: [{ id: "crank", name: "滑块机构", motion }] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await label(page, "已保存机构").selectOption("crank");
  async function compute(revision: number) {
    const response = page.waitForResponse(item => item.url().endsWith(`/revisions/${revision}/mechanism`));
    await button(page, "检查多关节行程").click();
    const result = await response;
    expect(result.ok(), await result.text()).toBe(true);
    return result.json();
  }
  expect((await compute(2)).samples[0].follower_values.sliderA).toBeCloseTo(0, 7);
  await label(page, "从动 1 参考分支 °").fill("-100");
  await label(page, "从动 2 参考分支 mm").fill("-10");
  const alternate = await compute(2);
  expect(alternate.samples[0].follower_values.sliderA).toBeCloseTo(-10, 7);
  for (const sample of alternate.samples) {
    const angle = Math.PI * sample.time / 9, x = 3 * Math.cos(angle) - 4 * Math.sin(angle);
    const y = 3 * Math.sin(angle) + 4 * Math.cos(angle);
    expect(sample.follower_values.sliderA).toBeCloseTo(x - Math.sqrt(41 - y*y) - 8, 6);
    expect(sample.closure_error_mm).toBeLessThan(1e-7);
  }
  await button(page, "在修订草稿中更新机构").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 3", { exact: true })).toBeVisible();
  expect((await data(request, path + "/3")).document.mechanisms[0].motion.followers[0].reference).toBe(-100);
  expect((await data(request, path + "/2")).document.mechanisms[0].motion.followers[0].reference).toBeUndefined();
  expect((await compute(3)).samples[0].follower_values.sliderA).toBeCloseTo(-10, 7);
});

test("E58D certifies a spatial rotating branch, catches a between-pose hit, and locates a singular interval", async ({ page, request }) => {
  test.setTimeout(165_000);
  const { project, root } = await seed(request, "E58D 空间闭环", plate(0.015, 0.015, 0.015));
  const assembly = await data(request, root + "/assemblies", { name: "偏航俯仰球铰闭环" });
  const path = `${root}/assemblies/${assembly.id}/revisions`;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const angle = 55 * 0.327 * Math.PI / 180;
  const stop = [2 * Math.cos(angle), 2 * Math.sin(angle), -0.0075];
  const motion = { first: "azimuth", second: "stop", travel_resolution: 0.004, gap_tolerance: 0.0001,
    drives: [{ component: "yaw", joint: "revolute", axis: "Z", stop: 55 },
      { component: "pitch", joint: "revolute", axis: "Y", parent: "yaw", stop: 8, knots: [{ time: 0.4, value: 30 }] }],
    followers: [{ component: "azimuth", joint: "revolute", axis: "Z", minimum: -25, maximum: 250 },
      { component: "radius", joint: "prismatic", axis: "X", parent: "azimuth", minimum: -30, maximum: 3 },
      { component: "elevation", joint: "prismatic", axis: "Z", parent: "radius", minimum: -16, maximum: 6 }],
    closures: [{ first: "pitch", second: "elevation", joint: "spherical", anchor: [10, 0, 0] }],
  };
  await data(request, path, { base_revision: 0, command_id: randomUUID(), document: {
    instances: ["yaw", "pitch", "azimuth", "radius", "elevation", "stop"].map(id => ({ id, name: id, fixed: true, source,
      translation: id === "stop" ? stop : [id === "azimuth" ? 2 : 0, 0, -0.0075] })),
    mechanisms: [{ id: "spherical", name: "空间球铰与换向", motion }],
  } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await label(page, "已保存机构").selectOption("spherical");
  async function inspect(revision: number) {
    const pending = page.waitForResponse(response => response.url().endsWith(`/revisions/${revision}/mechanism`) && response.request().method() === "POST");
    await button(page, "检查多关节行程").click();
    const response = await pending;
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  }
  const initial = await inspect(1);
  expect(initial.method).toBe("interval_closure");
  expect(initial.status).toBe("interference");
  expect(initial.collision.time).toBeGreaterThan(0.31);
  expect(initial.collision.time).toBeLessThan(0.34);
  expect(initial.collision.overlap_mm3).toBeGreaterThan(0.000000001);
  for (const time of [0, 0.4, 1]) {
    const pose = initial.samples.find((sample: { time: number }) => Math.abs(sample.time - time) < 1e-9);
    if (pose) expect(pose.overlap_mm3).toBe(0);
    expect(Math.hypot(2 * Math.cos(55 * time * Math.PI / 180) - stop[0], 2 * Math.sin(55 * time * Math.PI / 180) - stop[1]))
      .toBeGreaterThan(0.03);
  }
  const contactPose = page.waitForResponse(response => response.url().endsWith("/mechanism/mesh"));
  await button(page, "定位机构位姿").click();
  expect((await (await contactPose).body()).subarray(0, 4).toString()).toBe("glTF");
  await expect(page.locator(".viewport-marks")).toContainText("干涉位置");
  await label(page, "从动 1 参考分支 °").fill("180");
  await label(page, "从动 2 参考分支 mm").fill("-20");
  const alternate = await inspect(1);
  expect(alternate.status).toBe("clearance");
  expect(alternate.unresolved).toHaveLength(0);
  expect(alternate.branch_evidence.length).toBe(alternate.certified_intervals);
  const ranges = alternate.branch_evidence.map((entry: { interval: number[] }) => entry.interval).sort((a: number[], b: number[]) => a[0] - b[0]);
  expect(ranges[0][0]).toBe(0);
  expect(ranges.at(-1)[1]).toBe(1);
  expect(ranges.slice(0, -1).map((item: number[]) => item[1])).toEqual(ranges.slice(1).map((item: number[]) => item[0]));
  for (const sample of alternate.samples) {
    const time = sample.time;
    const pitch = (time <= 0.4 ? 75 * time : 30 - 22 * (time - 0.4) / 0.6) * Math.PI / 180;
    expect(sample.follower_values.azimuth).toBeCloseTo(180 + 55 * time, 6);
    expect(sample.follower_values.radius).toBeCloseTo(-10 - 10 * Math.cos(pitch), 6);
    expect(sample.follower_values.elevation).toBeCloseTo(-10 * Math.sin(pitch), 6);
    expect(sample.closure_error_mm).toBeLessThan(1e-7);
  }
  await expect(page.getByText(/旋转闭环 · 已证明 \d+ 段沿同一分支保持间隙/)).toBeVisible();
  await button(page, "在修订草稿中更新机构").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2", { exact: true })).toBeVisible();
  expect((await data(request, path + "/1")).document.mechanisms[0].motion.followers[0].reference).toBeUndefined();
  expect((await data(request, path + "/2")).document.mechanisms[0].motion.followers[0].reference).toBe(180);
  await label(page, "已保存机构").selectOption("spherical");
  await label(page, "驱动 2 关键点 1 位置 °").fill("90");
  const singular = await inspect(2);
  expect(singular.status).toBe("indeterminate");
  expect(singular.unresolved.some(([left, right]: number[]) => left <= 0.4 && right >= 0.4)).toBe(true);
  await page.getByText("连续闭环证据", { exact: true }).click();
  await expect(page.getByText(/40% · .*奇异位形/)).toBeVisible();
});

test("E58C certifies two translational loops and finds a collision between coarse poses", async ({ page, request }) => {
  const { project, root } = await seed(request, "E58C 双平移闭环", plate(0.2, 0.2, 0.2));
  const assembly = await data(request, root + "/assemblies", { name: "具有窄碰撞区的机构" });
  const path = `${root}/assemblies/${assembly.id}`;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const offsets = { driveX: [0, 0, 0], driveY: [1, 0, 0], followerX: [2, 0, 0], followerY: [3, 0, 0], stop: [3, 13.37, 0] };
  const instances = Object.entries(offsets).map(([id, translation]) => ({ id, name: id, source, translation, fixed: id === "stop" }));
  const motion = {
    first: "followerY", second: "stop", travel_resolution: 0.001, gap_tolerance: 0.001,
    drives: [{ component: "driveX", joint: "prismatic", axis: "X", stop: 0, knots: [{ time: 0.35, value: 6 }] },
      { component: "driveY", joint: "prismatic", axis: "Y", stop: 60 }],
    followers: [{ component: "followerX", joint: "prismatic", axis: "X", minimum: -20, maximum: 20 },
      { component: "followerY", joint: "prismatic", axis: "Y", minimum: -10, maximum: 70 }],
    closures: [{ first: "followerX", second: "driveX", joint: "fixed", anchor: [0, 0, 0] },
      { first: "followerY", second: "driveY", joint: "fixed", anchor: [1, 2, 3] }],
  };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(),
    document: { instances, mechanisms: [{ id: "transverse", name: "双轴平移循环", motion }] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  const calculate = async (revision: number) => {
    await label(page, "已保存机构").selectOption({ label: "双轴平移循环" });
    if (!await button(page, "检查多关节行程").isVisible()) await page.getByText("多关节行程与连续干涉", { exact: true }).click();
    const result = page.waitForResponse(item => item.url().endsWith(`/revisions/${revision}/mechanism`));
    await button(page, "检查多关节行程").click();
    const response = await result;
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  };
  const collision = await calculate(1);
  expect(collision).toMatchObject({ status: "interference", method: "affine_translation" });
  expect(collision.collision.time).toBeGreaterThan((13.37 - 0.2) / 60);
  expect(collision.collision.time).toBeLessThan((13.37 + 0.2) / 60);
  expect(collision.certified_intervals).toBeGreaterThan(0);
  expect(collision.collision.overlap_mm3).toBeGreaterThan(0);
  for (const item of collision.samples) {
    expect(item.follower_values.followerY).toBeCloseTo(item.time * 60, 9);
    expect(item.closure_error_mm).toBeLessThan(1e-8);
  }
  const mesh = page.waitForResponse(item => item.url().endsWith("/mechanism/mesh"));
  await button(page, "定位机构位姿").click();
  expect((await (await mesh).body()).subarray(0, 4).toString()).toBe("glTF");
  await page.locator(".feature-list").getByRole("button", { name: /stop/ }).click();
  await label(page, "位移 X mm").fill("4");
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2", { exact: true })).toBeVisible();
  const cleared = await calculate(2);
  expect(cleared).toMatchObject({ status: "clearance", method: "affine_translation", unresolved: [], collision: null });
  expect(cleared.certified_intervals).toBeGreaterThan(1);
  await expect(page.getByText("已核查整段行程，未发现干涉", { exact: false })).toBeVisible();
});

test("E60B recomputes a worst-case stack from exact planes and repairs a lost published reference", async ({ page, request }) => {
  const fixture = { ...plate(), publications: { seat: { kind: "plane", reference: { source: "solid", side: "+Z" } } } };
  const { project, root } = await seed(request, "E60B 装配公差链", fixture);
  const insert = await seed(request, "E60B 垫块", plate(40, 20, 4));
  const assembly = await data(request, root + "/assemblies", { name: "配合间隙" });
  const path = root + "/assemblies/" + assembly.id + "/revisions";
  const source = { kind: "part", project_id: project.id, revision: 1 };
  await data(request, path, { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "base", name: "base", source, fixed: true },
    { id: "stop", name: "stop", source, fixed: true, translation: [0, 0, 12] },
    { id: "spacer", name: "spacer", source: { ...source, project_id: insert.project.id }, translation: [100, 0, 0] },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("装配尺寸与公差链", { exact: true }).click();
  await button(page, "新建公差链").click();
  await label(page, "公差链名称").fill("装配闭合间隙");
  await label(page, "尺寸 1 起点引用方式").selectOption("named");
  await label(page, "尺寸 1 起点发布平面名称").fill("seat");
  await label(page, "尺寸 1 终点组件").selectOption("stop");
  await label(page, "尺寸 1 终点外侧面").selectOption("-Z");
  await label(page, "尺寸 1 下偏差 mm").fill("-0.2");
  await label(page, "尺寸 1 上偏差 mm").fill("0.1");
  await button(page, "添加尺寸项").click();
  await label(page, "尺寸 2 起点组件").selectOption("spacer");
  await label(page, "尺寸 2 终点组件").selectOption("spacer");
  await label(page, "尺寸 2 贡献方向").selectOption("-1");
  await label(page, "尺寸 2 下偏差 mm").fill("-0.1");
  await label(page, "尺寸 2 上偏差 mm").fill("0.2");
  await label(page, "验收上限 mm").fill("2.3");
  await label(page, "验收下限 mm").fill("1.5");
  await button(page, "应用公差链").click();
  async function commit(revision: number) {
    await button(page, "保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 " + revision, { exact: true })).toBeVisible();
    return data(request, path + "/" + revision);
  }
  const first = await commit(2);
  const initial = first.measurements.tolerance_stacks.stack1;
  expect(initial.within_limits).toBe(true);
  expect(initial.nominal_mm).toBeCloseTo(2, 8);
  expect(initial.lower_mm).toBeCloseTo(1.6, 8);
  expect(initial.upper_mm).toBeCloseTo(2.2, 8);
  await expect(page.getByRole("region", { name: "装配闭合间隙" })).toContainText("符合公差要求");
  await page.locator(".feature-list").getByRole("button", { name: /stop/ }).click();
  await label(page, "位移 Z mm").fill("11.7");
  const moved = await commit(3);
  expect(moved.measurements.tolerance_stacks.stack1.lower_mm).toBeCloseTo(1.3, 8);
  await expect(page.getByRole("region", { name: "装配闭合间隙" })).toContainText("超出公差要求");
  await data(request, root + "/revisions", { base_revision: 1, command_id: randomUUID(), document: plate() });
  await button(page, "刷新来源").click();
  await page.locator(".feature-list").getByRole("button", { name: /base/ }).click();
  await button(page, "采用新来源修订").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByRole("alert")).toContainText("公差链 装配闭合间隙 · 尺寸 1");
  expect((await data(request, path + "/3")).document.instances[0].source.revision).toBe(1);
  await button(page, "编辑 装配闭合间隙").click();
  await label(page, "尺寸 1 起点引用方式").selectOption("side");
  await label(page, "尺寸 1 起点外侧面").selectOption("+Z");
  await button(page, "应用公差链").click();
  const rebound = await commit(4);
  expect(rebound.document.instances[0].source.revision).toBe(2);
  expect(rebound.measurements.tolerance_stacks.stack1).toEqual(moved.measurements.tolerance_stacks.stack1);
});

test("E60C propagates one shared rotation through angled datum dimensions and combines its correlated terms", async ({ page, request }) => {
  const { project, root } = await seed(request, "E60C 斜向公差链", plate(2, 2, 2));
  const assembly = await data(request, root + "/assemblies", { name: "斜置盖板与止挡" });
  const path = `${root}/assemblies/${assembly.id}/revisions`;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  await data(request, path, { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "base", name: "基座", source, fixed: true, rotation: [0, 0, 45] },
    { id: "stop", name: "止挡", source, fixed: true, rotation: [0, 0, 45], translation: [2 * Math.SQRT2, 2 * Math.SQRT2, 0] },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("装配尺寸与公差链", { exact: true }).click();
  await button(page, "新建公差链").click();
  await label(page, "公差链名称").fill("止挡枢轴与斜向尺寸");
  await label(page, "计算方向").selectOption("vector");
  await label(page, "投影方向 Y").fill("1");
  await label(page, "尺寸 1 起点外侧面").selectOption("+X");
  await label(page, "尺寸 1 终点组件").selectOption("stop");
  await label(page, "尺寸 1 终点外侧面").selectOption("-X");
  await button(page, "添加尺寸项").click();
  await label(page, "尺寸 2 起点组件").selectOption("stop");
  await label(page, "尺寸 2 起点外侧面").selectOption("-X");
  await label(page, "尺寸 2 终点组件").selectOption("stop");
  await label(page, "尺寸 2 终点外侧面").selectOption("+X");
  await label(page, "验收上限 mm").fill("4.6");
  await label(page, "验收下限 mm").fill("3.4");
  await button(page, "添加组件角度偏差").click();
  await label(page, "角度偏差 1 组件").selectOption("stop");
  await label(page, "角度偏差 1 局部枢轴点 Y mm").fill("-20");
  await label(page, "角度偏差 1 下限 °").fill("-2");
  await label(page, "角度偏差 1 上限 °").fill("2");
  await button(page, "应用公差链").click();
  const commit = async (revision: number) => {
    await button(page, "保存装配修订").click();
    await expect(page.getByText(`已保存 · 装配修订 ${revision}`, { exact: true })).toBeVisible();
    const row = await data(request, `${path}/${revision}`);
    return row.measurements.tolerance_stacks.stack1;
  };
  const initial = await commit(2);
  const radians = Math.PI / 90;
  const expected = (angle: number, pivot: number) => 3 + Math.cos(angle) - pivot * Math.sin(angle);
  expect(initial.nominal_mm).toBeCloseTo(4, 8);
  expect(initial.lower_mm).toBeCloseTo(expected(radians, 20), 8);
  expect(initial.upper_mm).toBeCloseTo(expected(-radians, 20), 8);
  expect(initial.angular_sources[0].coefficients_mm[0]).toBeCloseTo(1, 8);
  expect(initial.angular_sources[0].coefficients_mm[1]).toBeCloseTo(-20, 8);
  expect(initial.within_limits).toBe(false);
  const report = page.getByRole("region", { name: "止挡枢轴与斜向尺寸" });
  await expect(report).toContainText("超出公差要求");
  await expect(report).toContainText("同一组件角度偏差 · 止挡 · 合并贡献");

  await button(page, "编辑 止挡枢轴与斜向尺寸").click();
  await label(page, "角度偏差 1 局部枢轴点 Y mm").fill("-10");
  await button(page, "应用公差链").click();
  const current = await commit(3);
  expect(current.lower_mm).toBeCloseTo(expected(radians, 10), 8);
  expect(current.upper_mm).toBeCloseTo(expected(-radians, 10), 8);
  expect(current.within_limits).toBe(true);
  await expect(report).toContainText("符合公差要求");
});

test("E60D delivers shared part PMI in the AP242 assembly and preserves both occurrences", async ({ page, request }) => {
  const block = plate();
  const top = { source: "ring", side: "+Z" };
  const { project, root } = await seed(request, "E60D 总装语义标注", {
    features: [...block.features, { id: "ring", kind: "holes", body: "solid", diameter: 6, centers: [[0, 0]] }], outputs: ["ring"],
    manufacturing_marks: [
      { id: "primary", kind: "datum", letter: "A", reference: top },
      { id: "secondary", kind: "datum", letter: "B", reference: { source: "ring", side: "-Y" } },
      { id: "location", kind: "position", reference: { source: "ring", rim: { plane: top, center: [0, 0, 6] } },
        value_mm: 0.08, datums: ["primary", "secondary"], material: "MMC" },
    ],
  });
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const assembly = await data(request, root + "/assemblies", { name: "PMI fixture" });
  const path = `${root}/assemblies/${assembly.id}`;
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "left", name: "Left plate", source, fixed: true },
    { id: "right", name: "Right plate", source, fixed: true, translation: [45, 12, 0], rotation: [0, 0, 90] },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  const artifact = page.waitForEvent("download");
  await button(page, "下载装配").click();
  const output = (await readFile((await (await artifact).path())!)).toString();
  expect(output).toMatch(/AP242/);
  expect(output).toContain("Left plate");
  expect(output).toContain("Right plate");
  expect(output.match(/POSITION_TOLERANCE\(/g)).toHaveLength(1);
  expect(output).toContain("MAXIMUM_MATERIAL_REQUIREMENT");
  expect(output).toContain("cylindrical or circular");
  expect(output).toContain("DATUM_REFERENCE_COMPARTMENT");
});

test("E60E uses nested occurrences for assembly position tolerancing and requires a rebind after replacement", async ({ page, request }) => {
  test.setTimeout(250_000);
  const block = plate(20, 16, 5);
  const geometry = { features: [...block.features, { id: "bore", kind: "holes", body: "solid", diameter: 3, centers: [[0, 0]] }],
    outputs: ["bore"], manufacturing_marks: [{ id: "sameDatum", kind: "datum", letter: "A", reference: { source: "bore", side: "+Z" } }] };
  const { project, root } = await seed(request, "E60E original plate", geometry);
  const { project: alternative } = await seed(request, "E60E replacement plate", geometry);
  const source = (project_id: string) => ({ kind: "part", project_id, revision: 1 });
  const sub = await data(request, root + "/assemblies", { name: "E60E carrier" });
  const assembly = await data(request, root + "/assemblies", { name: "E60E interface" });
  const path = `${root}/assemblies/${assembly.id}`;
  for (const [index, projectId] of [project.id, alternative.id].entries()) {
    await data(request, `${root}/assemblies/${sub.id}/revisions`, { base_revision: index, command_id: randomUUID(), document: {
      instances: [{ id: "leaf", name: "Same datum seat", source: source(projectId), fixed: true, translation: [0, 5, 0] }],
    } });
  }
  const nested = { kind: "assembly", assembly_id: sub.id, revision: 1 };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "left", name: "Hole occurrence", source: nested, fixed: true },
    { id: "right", name: "Datum occurrence", source: nested, fixed: true, translation: [40, 0, 0] },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("总装三维标注", { exact: true }).click();
  const panel = page.getByRole("region", { name: "总装三维标注", exact: true });
  const select = panel.getByRole("combobox", { name: "总装标注实例", exact: true });
  await select.selectOption("right/leaf");

  async function pick(name: string, orientation: "俯视" | "右视", x: number) {
    await button(page, name).click();
    const area = panel.getByRole("region", { name: "总装标注拾取" });
    const viewport = area.getByLabel("总装标注三维视口", { exact: true });
    await expect(viewport).toHaveAttribute("aria-busy", "false");
    await area.getByRole("button", { name: orientation, exact: true }).click();
    const { width, height } = (await viewport.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const distance = Math.hypot(20, 16, 5) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const pixels = height / (2 * tangent * (distance - 2.5));
    const resolved = page.waitForResponse(response => response.url().endsWith("/preview/manufacturing/pick"));
    await viewport.click({ position: { x: width / 2 + x * pixels, y: height / 2 } });
    const response = await resolved;
    expect(response.status(), await response.text()).toBe(200);
    await expect(viewport).toHaveCount(0);
    return response.json();
  }

  const primary = await pick("拾取总装基准面", "俯视", 5);
  const secondary = await pick("拾取总装基准面", "右视", 0);
  expect(primary).toMatchObject({ path: ["right", "leaf"], part: source(project.id), geometry: { source: "bore" } });
  expect(secondary.geometry).not.toEqual(primary.geometry);
  await expect(panel.getByRole("list", { name: "总装标注列表" })).toContainText("基准 B");
  await select.selectOption("left/leaf", { timeout: 12_000 });
  await panel.getByRole("combobox", { name: "总装标注类型", exact: true }).selectOption("edge", { timeout: 12_000 });
  await panel.getByLabel("圆柱公差带直径 mm", { exact: true }).fill("0.075", { timeout: 12_000 });
  await panel.getByRole("combobox", { name: "总装位置度材料条件", exact: true }).selectOption("MMC", { timeout: 12_000 });
  for (const [index, letter] of [..."AB"].entries()) {
    const field = panel.getByRole("combobox", { name: "总装基准优先级 " + (index + 1), exact: true });
    const option = field.getByRole("option", { name: letter + " · right/leaf", exact: true });
    await expect(option).toHaveCount(1);
    await field.selectOption((await option.getAttribute("value"))!, { timeout: 12_000 });
  }
  expect(await pick("拾取总装孔圆边", "俯视", -1.57)).toMatchObject({ path: ["left", "leaf"], part: source(project.id) });
  async function saveAssembly(status: number) {
    const pending = page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith(path + "/revisions"));
    await button(page, "保存装配修订").click();
    const response = await pending;
    expect(response.status(), await response.text()).toBe(status);
    return response.json();
  }
  async function downloadAssembly() {
    const pending = page.waitForEvent("download");
    await button(page, "下载装配").click();
    return (await readFile((await (await pending).path())!)).toString();
  }
  function verifyStep(step: string, identifier: string, expectedDatumPart: string) {
    expect(step).toMatch(/AP242/);
    const entities = new Map([...step.matchAll(/^#(\d+)\s*=\s*([\s\S]*?);\r?$/gm)].map(row => [Number(row[1]), row[2]]));
    const refs = (row: string) => [...row.matchAll(/#(\d+)/g)].map(ref => Number(ref[1]));
    const read = (key: number) => {
      const entity = entities.get(key);
      expect(entity, `STEP #${key}`).toBeDefined();
      return entity!;
    };
    const tolerance = [...entities.values()].find(row => row.includes(`GEOMETRIC_TOLERANCE('${identifier}'`))!;
    expect(tolerance).toContain("POSITION_TOLERANCE");
    expect(tolerance).toContain("MAXIMUM_MATERIAL_REQUIREMENT");
    const [magnitude, targeted, datums] = refs(tolerance);
    expect(read(magnitude)).toContain("0.075");
    function occurrence(aspect: number, expectedName: string, expectedPart: string, surface: string) {
      const pathAspect = read(aspect);
      expect(pathAspect).toContain("COMPONENT_PATH_SHAPE_ASPECT");
      const [root, chain, geometric] = refs(pathAspect);
      const route = read(chain);
      expect(route).toContain("MULTI_LEVEL_REFERENCE_DESIGNATOR");
      const [branch, leaf] = refs(route);
      expect(read(branch)).toContain(`'${expectedName}'`);
      expect(read(leaf)).toContain("'Same datum seat'");
      expect(refs(read(branch))[0]).toBe(refs(read(root))[0]);
      expect(refs(read(branch))[1]).toBe(refs(read(leaf))[0]);
      expect(refs(read(geometric)).map(value => refs(read(value))[0])).toContain(refs(read(leaf))[1]);
      const property = read(refs(read(leaf))[1]);
      expect(property).toContain("PRODUCT_DEFINITION");
      const formation = read(refs(property)[0]);
      expect(read(refs(formation)[0])).toContain(expectedPart);
      const usage = [...entities.values()].find(row => row.startsWith("GEOMETRIC_ITEM_SPECIFIC_USAGE") && refs(row)[0] === geometric)!;
      const face = read(refs(usage).at(-1)!);
      expect(face).toContain("ADVANCED_FACE(");
      expect(read(refs(face).at(-1)!)).toContain(surface);
    }
    occurrence(targeted, "Hole occurrence", project.name, "CYLINDRICAL_SURFACE(");
    const compartments = refs(read(datums)).slice(1);
    expect(compartments).toHaveLength(2);
    for (const [index, compartment] of compartments.entries()) {
      const datum = refs(read(compartment))[1];
      expect(read(datum)).toContain(`,'${"AB"[index]}'`);
      const relation = [...entities.values()].find(row => row.startsWith("SHAPE_ASPECT_RELATIONSHIP") && refs(row)[1] === datum)!;
      const feature = refs(relation)[0];
      expect(read(feature)).toContain("DATUM_FEATURE");
      const link = [...entities.values()].find(row => row.startsWith("SHAPE_ASPECT_RELATIONSHIP") && refs(row)[0] === feature && refs(row)[1] !== datum)!;
      occurrence(refs(link)[1], "Datum occurrence", expectedDatumPart, "PLANE(");
    }
  }
  const saved = await saveAssembly(201);
  expect(saved.revision).toBe(2);
  expect(saved.measurements.manufacturing_marks.map((mark: { path: string[] }) => mark.path)).toEqual([
    ["right", "leaf"], ["right", "leaf"], ["left", "leaf"],
  ]);
  const annotations = saved.document.manufacturing_marks;
  verifyStep(await downloadAssembly(), annotations[2].id, project.name);
  await button(page, "定位总装孔位置度").click();
  await expect(page.getByRole("region", { name: "装配工作台", exact: true }).locator(".viewport-marks")
    .filter({ hasText: "总装标注" })).toBeVisible();

  await page.locator(".feature-list button").filter({ has: page.getByText("Datum occurrence", { exact: true }) }).click();
  await button(page, "采用新来源修订").click();
  const failure = await saveAssembly(422);
  expect(failure.detail.feature).toBe(annotations[0].id);
  await expect(panel.getByText("实例已更新，需重新绑定几何。", { exact: true })).toHaveCount(2);
  await pick("重绑总装基准 A", "俯视", 5);
  await pick("重绑总装基准 B", "右视", 0);
  const corrected = await saveAssembly(201);
  expect(corrected.revision).toBe(3);
  expect(corrected.document.manufacturing_marks[2]).toEqual(annotations[2]);
  expect(corrected.document.manufacturing_marks.slice(0, 2).map((mark: typeof annotations[0]) => [mark.id, mark.reference.part]))
    .toEqual(annotations.slice(0, 2).map((mark: typeof annotations[0]) => [mark.id, source(alternative.id)]));
  verifyStep(await downloadAssembly(), annotations[2].id, alternative.name);
  const previous = await request.get(path + "/revisions/2/export/step", { headers: { Authorization: "Bearer " + requireTestDeployment() } });
  expect(previous.ok()).toBe(true);
  verifyStep(await previous.text(), annotations[2].id, project.name);
});

test("E60H authors a three-row composite position frame across two nested hole occurrences", async ({ page, request }) => {
  test.setTimeout(165_000);
  const block = plate(20, 16, 5);
  const geometry = { features: [...block.features, { id: "bore", kind: "holes", body: "solid", diameter: 3, centers: [[0, 0]] }],
    outputs: ["bore"] };
  const { project, root } = await seed(request, "E60H 复合孔组", geometry);
  await data(request, root + "/revisions", { base_revision: 1, command_id: randomUUID(), document: { ...geometry, parameters: { series: 2 } } });
  const source = (revision: number) => ({ kind: "part", project_id: project.id, revision });
  const carrier = await data(request, root + "/assemblies", { name: "孔座子装配" });
  for (const number of [1, 2]) {
    await data(request, `${root}/assemblies/${carrier.id}/revisions`, { base_revision: number - 1, command_id: randomUUID(),
      document: { instances: [{ id: "seat", name: "Hole seat", fixed: true, source: source(number) }] } });
  }
  const assembly = await data(request, root + "/assemblies", { name: "跨支座孔组" });
  const path = `${root}/assemblies/${assembly.id}`;
  const nested = { kind: "assembly", assembly_id: carrier.id, revision: 1 };
  const top = { source: "bore", side: "+Z" };
  const binding = (side: string, geometry: object) => ({ path: [side, "seat"], part: source(1), geometry });
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    instances: [{ id: "left", name: "Left carrier", source: nested, fixed: true },
      { id: "right", name: "Right carrier", source: nested, fixed: true, translation: [40, 0, 0] }],
    manufacturing_marks: [
      { id: "datumA", kind: "datum", letter: "A", reference: binding("left", top) },
      { id: "datumB", kind: "datum", letter: "B", reference: binding("left", { source: "bore", side: "+X" }) },
      { id: "interface", kind: "position", reference: binding("left", { source: "bore", rim: { plane: top, center: [0, 0, 5] } }),
        value_mm: 0.075, material: "MMC", datums: ["datumA", "datumB"] },
    ],
  } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  const bench = page.getByRole("region", { name: "装配工作台", exact: true });
  await expect(bench.locator(".saved-state")).toHaveText("已保存 · 装配修订 1");
  await page.getByText("总装三维标注", { exact: true }).click();
  const panel = page.getByRole("region", { name: "总装三维标注", exact: true });
  await panel.getByRole("combobox", { name: "总装标注实例" }).selectOption("right/seat");
  await panel.getByText("孔组与复合公差框", { exact: true }).click();
  async function pick(message: string) {
    await button(page, message).click();
    const area = panel.getByRole("region", { name: "总装标注拾取" });
    const view = area.getByLabel("总装标注三维视口", { exact: true });
    await expect(view).toHaveAttribute("aria-busy", "false");
    await area.getByRole("button", { name: "俯视", exact: true }).click();
    const { width, height } = (await view.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const distance = Math.hypot(20, 16, 5) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const pixels = height / (2 * tangent * (distance - 2.5));
    const pending = page.waitForResponse(response => response.url().endsWith("/preview/manufacturing/pick"));
    await view.click({ position: { x: width / 2 - 1.57 * pixels, y: height / 2 } });
    const result = await pending;
    expect(result.ok(), await result.text()).toBe(true);
    await expect(view).toHaveCount(0);
    return result.json();
  }
  expect(await pick("拾取追加孔组目标")).toMatchObject({ path: ["right", "seat"], part: source(1) });
  await button(page, "添加细化行").click();
  await label(page, "细化行 1 公差带直径 mm").fill("0.045");
  await panel.getByRole("combobox", { name: "细化行 1 材料条件", exact: true }).selectOption("LMC");
  await panel.getByRole("combobox", { name: "细化行 1 基准优先级 1", exact: true }).selectOption("datumA");
  await button(page, "添加细化行").click();
  await label(page, "细化行 2 公差带直径 mm").fill("0.015");
  async function saveAssembly(status: number, revision?: number) {
    const pending = page.waitForResponse(response => response.url().endsWith(path + "/revisions") && response.request().method() === "POST");
    await button(page, "保存装配修订").click();
    const response = await pending;
    expect(response.status(), await response.text()).toBe(status);
    if (revision) await expect(bench.locator(".saved-state")).toHaveText(`已保存 · 装配修订 ${revision}`);
    return response.json();
  }
  const first = await saveAssembly(201, 2);
  const report = first.measurements.manufacturing_marks[2];
  expect(report.other_targets[0].position_mm[0] - report.position_mm[0]).toBeCloseTo(40, 6);
  expect(report.refinements.map((row: { value_mm: number }) => row.value_mm)).toEqual([0.045, 0.015]);
  await button(page, "定位孔组目标 2").click();
  await expect(bench.locator(".viewport-marks")).toContainText("总装标注");
  const pending = page.waitForEvent("download");
  await button(page, "下载装配").click();
  const step = (await readFile((await (await pending).path())!)).toString();
  const entities = new Map([...step.matchAll(/^#(\d+)\s*=\s*([\s\S]*?);\r?$/gm)].map(row => [Number(row[1]), row[2]]));
  const numbers = (text: string) => [...text.matchAll(/#(\d+)/g)].map(item => Number(item[1]));
  const find = (text: string) => [...entities].find(([, value]) => value.includes(text))!;
  const [group] = find("COMPOSITE_GROUP_SHAPE_ASPECT");
  const members = [...entities.values()].filter(row => row.startsWith("SHAPE_ASPECT_RELATIONSHIP") && numbers(row)[0] === group);
  expect(members).toHaveLength(2);
  expect(members.map(row => {
    const occurrence = entities.get(numbers(row)[1])!;
    expect(occurrence).toContain("COMPONENT_PATH_SHAPE_ASPECT");
    const chain = entities.get(numbers(occurrence)[1])!;
    expect(chain).toContain("MULTI_LEVEL_REFERENCE_DESIGNATOR");
    return entities.get(numbers(chain)[0]);
  }).join(" ")).toMatch(/Left carrier.*Right carrier/);
  const [upper, middle, lower] = ["GEOMETRIC_TOLERANCE('interface',", "GEOMETRIC_TOLERANCE('interface frame 2',",
    "POSITION_TOLERANCE('interface frame 3',"].map(find);
  expect(numbers(upper[1])[1]).toBe(group);
  expect(numbers(middle[1])[1]).toBe(group);
  expect(numbers(lower[1])[1]).toBe(group);
  expect(middle[1]).toContain("LEAST_MATERIAL_REQUIREMENT");
  expect([...entities.values()].filter(row => row.startsWith("GEOMETRIC_TOLERANCE_RELATIONSHIP")).map(numbers))
    .toEqual([[upper[0], middle[0]], [middle[0], lower[0]]]);
  await page.locator(".feature-list button").filter({ has: page.getByText("Right carrier", { exact: true }) }).click();
  await button(page, "采用新来源修订").click();
  expect((await saveAssembly(422)).detail.message).toContain("right/seat 的实例已换用");
  expect(await pick("重绑孔组目标 2")).toMatchObject({ path: ["right", "seat"], part: source(2) });
  const second = await saveAssembly(201, 3);
  expect(second.document.manufacturing_marks[2].other_targets[0].part).toEqual(source(2));
  expect((await data(request, path + "/revisions/2")).document.manufacturing_marks[2].other_targets[0].part).toEqual(source(1));
});

test("E60I binds a several-face datum, cylindrical material boundary, and planar tolerances", async ({ page, request }) => {
  test.setTimeout(165_000);
  const block = plate(20, 16, 5);
  const geometry = { features: [...block.features, { id: "bore", kind: "holes", body: "solid", diameter: 3, centers: [[0, 0]] }],
    outputs: ["bore"] };
  const { project, root } = await seed(request, "E60I 共面基准", geometry);
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const assembly = await data(request, root + "/assemblies", { name: "共面定位座" });
  const revisions = `${root}/assemblies/${assembly.id}/revisions`;
  await data(request, revisions, { base_revision: 0, command_id: randomUUID(), document: {
    instances: [{ id: "left", name: "Left seat", source, fixed: true },
      { id: "right", name: "Right seat", source, fixed: true, translation: [40, 0, 0] }],
    manufacturing_marks: [{ id: "shared", kind: "datum", letter: "A",
      reference: { path: ["left"], part: source, geometry: { source: "bore", side: "+Z" } } }],
  } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("总装三维标注", { exact: true }).click();
  const panel = page.getByRole("region", { name: "总装三维标注", exact: true });
  const kind = panel.getByRole("combobox", { name: "总装标注类型", exact: true });
  const instance = panel.getByRole("combobox", { name: "总装标注实例", exact: true });
  async function pick(action: string, x: number) {
    await button(page, action).click();
    const area = panel.getByRole("region", { name: "总装标注拾取", exact: true });
    const view = area.getByLabel("总装标注三维视口", { exact: true });
    await expect(view).toHaveAttribute("aria-busy", "false");
    await area.getByRole("button", { name: "俯视", exact: true }).click();
    const { width, height } = (await view.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const distance = Math.hypot(20, 16, 5) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const pixels = height / (2 * tangent * (distance - 2.5));
    const next = page.waitForResponse(response => response.url().endsWith("/preview/manufacturing/pick"));
    await view.click({ position: { x: width / 2 + x * pixels, y: height / 2 } });
    const result = await next;
    expect(result.ok(), await result.text()).toBe(true);
    await expect(view).toHaveCount(0);
    return result.json();
  }
  await instance.selectOption("right");
  await panel.getByText("共面基准几何", { exact: true }).click();
  expect(await pick("拾取追加共面基准面", 5)).toMatchObject({ path: ["right"], geometry: { side: "+Z" } });
  await instance.selectOption("left");
  await kind.selectOption("cylinder");
  await label(page, "总装基准字母").fill("B");
  expect(await pick("拾取圆柱基准圆边", -1.57)).toMatchObject({ path: ["left"], geometry: { rim: {} } });
  const cylindrical = await panel.getByRole("listitem").filter({ has: page.getByText("基准 B", { exact: true }) }).textContent();
  expect(cylindrical).toContain("圆柱基准");
  await instance.selectOption("right");
  await kind.selectOption("edge");
  await label(page, "圆柱公差带直径 mm").fill("0.08");
  await panel.getByRole("combobox", { name: "总装基准优先级 1", exact: true }).selectOption("shared");
  const second = panel.getByRole("combobox", { name: "总装基准优先级 2", exact: true });
  await second.selectOption({ label: "B · left" });
  await panel.getByRole("combobox", { name: "总装基准 B 材料边界", exact: true }).selectOption("MMB");
  await pick("拾取总装孔圆边", -1.57);
  await kind.selectOption("flatness");
  await label(page, "平面公差带宽度 mm").fill("0.02");
  await pick("拾取平面度目标面", 5);
  await kind.selectOption("parallelism");
  await label(page, "平面公差带宽度 mm").fill("0.03");
  await panel.getByRole("combobox", { name: "总装基准优先级 1", exact: true }).selectOption("shared");
  await pick("拾取平行度目标面", 5);
  const saved = page.waitForResponse(response => response.url().endsWith(revisions) && response.request().method() === "POST");
  await button(page, "保存装配修订").click();
  const response = await saved;
  expect(response.status(), await response.text()).toBe(201);
  const { document, measurements } = await response.json();
  const [common, datum, position, flat, parallel] = measurements.manufacturing_marks;
  expect(common.other_targets[0].position_mm[0] - common.position_mm[0]).toBeCloseTo(40, 7);
  expect(datum.datum_geometry).toBe("cylinder");
  expect(position.datums[1]).toMatchObject({ letter: "B", boundary: "MMB" });
  expect([flat.value_mm, parallel.value_mm]).toEqual([0.02, 0.03]);
  await button(page, "定位总装平面度").click();
  await expect(page.locator(".viewport-marks")).toContainText("总装标注");
  const download = page.waitForEvent("download");
  await button(page, "下载装配").click();
  const step = (await readFile((await (await download).path())!)).toString();
  expect(step).toContain("SIMPLE_DATUM_REFERENCE_MODIFIER(.MAXIMUM_MATERIAL_REQUIREMENT.)");
  expect(step).toContain(`FLATNESS_TOLERANCE('${flat.id}'`);
  expect(step).toContain("PARALLELISM_TOLERANCE()");
  expect(step).toContain("two parallel planes");
  document.instances[1].translation[2] = 1;
  const denied = await request.post(revisions, {
    headers: { Authorization: "Bearer " + requireTestDeployment() },
    data: { base_revision: 2, command_id: randomUUID(), document },
  });
  expect(denied.status(), await denied.text()).toBe(422);
  expect((await denied.json()).detail).toMatchObject({ feature: "shared", message: expect.stringContaining("共面") });
  expect((await data(request, revisions + "/2")).document.instances[1].translation).toEqual([40, 0, 0]);
});

test("E60J saves named 3D annotation visibility and camera views and exports both revision states", async ({ page, request }) => {
  test.setTimeout(135_000);
  const { project, root } = await seed(request, "E60J 标注视图", plate(30, 18, 7));
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const assembly = await data(request, root + "/assemblies", { name: "检具视图" });
  const revisions = `${root}/assemblies/${assembly.id}/revisions`;
  const binding = (side: string) => ({ path: ["base"], part: source, geometry: { source: "solid", side } });
  await data(request, revisions, { base_revision: 0, command_id: randomUUID(), document: {
    instances: [{ id: "base", name: "Base", source, fixed: true }],
    manufacturing_marks: [
      { id: "datum", kind: "datum", letter: "A", reference: binding("+Z") },
      { id: "flat", kind: "flatness", value_mm: 0.02, reference: binding("+Z") },
      { id: "square", kind: "perpendicularity", value_mm: 0.03, reference: binding("-Y"), datums: ["datum"] },
    ],
  } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  const bench = page.getByRole("region", { name: "装配工作台", exact: true });
  const canvas = bench.getByLabel("CAD 三维视口", { exact: true });
  await expect(canvas).toHaveAttribute("aria-busy", "false");
  await page.getByText("总装标注视图", { exact: true }).click();
  const panel = page.getByRole("region", { name: "总装标注视图", exact: true });
  const check = (name: string) => panel.getByRole("checkbox", { name });
  async function view(name: string, orientation: string, visible: string[]) {
    await button(page, "新建标注视图").click();
    await label(page, "视图名称").fill(name);
    await panel.getByRole("combobox", { name: "视图方向", exact: true }).selectOption(orientation);
    for (const item of visible) await check(item).check();
    await button(page, "应用标注视图设置").click();
  }
  await view("Setup top", "top", ["基准 A · base", "平面度 0.02 mm · base"]);
  await view("Square front", "front", ["垂直度 0.03 mm · base"]);
  await button(page, "保存装配修订").click();
  await expect(bench.locator(".saved-state")).toHaveText("已保存 · 装配修订 2");
  await expect(canvas).toHaveAttribute("aria-busy", "false");
  const overlays = bench.locator(".viewport-marks span");
  await button(page, "查看 Setup top").click();
  await expect(overlays).toHaveText(["基准 A", "平面度 0.02 mm"]);
  await expect(button(page, "查看 Setup top")).toHaveAttribute("aria-pressed", "true");
  const top = await canvas.screenshot();
  await button(page, "查看 Square front").click();
  await expect(overlays).toHaveText(["垂直度 0.03 mm"]);
  expect((await canvas.screenshot()).equals(top)).toBe(false);
  await button(page, "退出标注视图").click();
  await expect(overlays).toHaveCount(0);
  await button(page, "编辑 Setup top").click();
  await label(page, "视图名称").fill("检具右视");
  await panel.getByRole("combobox", { name: "视图方向", exact: true }).selectOption("right");
  await check("平面度 0.02 mm · base").uncheck();
  await button(page, "应用标注视图设置").click();
  await button(page, "保存装配修订").click();
  await expect(bench.locator(".saved-state")).toHaveText("已保存 · 装配修订 3");
  await page.reload();
  await button(page, "打开列表").click();
  await label(page, "打开项目").selectOption(project.id);
  await button(page, "装配").click();
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("总装标注视图", { exact: true }).click();
  await button(page, "查看 检具右视").click();
  await expect(overlays).toHaveText(["基准 A"]);
  const pending = page.waitForEvent("download");
  await button(page, "下载装配").click();
  const current = (await readFile((await (await pending).path())!)).toString();
  expect(current).toContain("CAMERA_MODEL_D3('\\X2\\68C0517753F389C6\\X0\\'");
  expect(current).not.toContain("CAMERA_MODEL_D3('Setup top'");
  const prior = await request.get(revisions + "/2/export/step", { headers: { Authorization: "Bearer " + requireTestDeployment() } });
  expect(prior.ok()).toBe(true);
  const old = (await prior.body()).toString();
  function marksIn(step: string, name: string) {
    const rows = new Map([...step.matchAll(/^#(\d+)\s*=\s*([\s\S]*?);\r?$/gm)].map(row => [row[1], row[2]]));
    const group = [...rows.values()].find(row => row.startsWith(`DRAUGHTING_MODEL('${name}',`));
    expect(group).toBeDefined();
    return [...group!.matchAll(/#(\d+)/g)].map(match => rows.get(match[1]) ?? "")
      .filter(item => item.startsWith("DRAUGHTING_CALLOUT")).map(item => item.split("'")[1]);
  }
  expect(marksIn(old, "Setup top")).toEqual(["datum", "flat"]);
  expect(marksIn(old, "Square front")).toEqual(["square"]);
  expect(marksIn(current, "\\X2\\68C0517753F389C6\\X0\\")).toEqual(["datum"]);
});

test("E59A solves elastic impact and contact heat on pinned assembly revisions", async ({ page, request }) => {
  const { project, root } = await seed(request, "E59A 滑块碰撞", plate(10, 10, 6));
  const assembly = await data(request, root + "/assemblies", { name: "弹性滑块与止挡" });
  const path = root + "/assemblies/" + assembly.id + "/revisions";
  const source = { kind: "part", project_id: project.id, revision: 1 };
  await data(request, path, { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "slider", name: "slider", source }, { id: "stop", name: "stop", source, fixed: true, translation: [0, 0, 8] },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  const toggle = page.getByText("滑块接触动力与温升", { exact: true });
  await toggle.click();
  for (const component of ["滑块", "止挡"]) {
    await label(page, component + " 弹性模量 MPa").fill("20");
    await label(page, component + " 热容 J/K").fill("1");
  }
  await label(page, "采样间隔 s").fill("0.0001");
  async function simulate(expectedRevision: number) {
    const response = page.waitForResponse(item => item.url().endsWith(`/revisions/${expectedRevision}/contact`));
    await button(page, "计算接触响应").click();
    const result = await response;
    expect(result.ok(), await result.text()).toBe(true);
    const report = await result.json();
    expect(report.assembly_id).toBe(assembly.id);
    expect(report.revision).toBe(expectedRevision);
    return report;
  }
  const elastic = await simulate(1);
  expect(elastic.gap_mm).toBeCloseTo(2, 8);
  expect(elastic.area_mm2).toBeCloseTo(100, 8);
  expect(elastic.impact_times_s[0]).toBeCloseTo(0.02, 7);
  expect(elastic.sampled_peak_reaction_n).toBeCloseTo(Math.sqrt(1000), 1);
  expect(elastic.samples.at(-1).speed_mm_s).toBeCloseTo(-100, 4);
  await label(page, "止挡 初始温度 °C").fill("30");
  await label(page, "接触热导 W/K").fill("8");
  await label(page, "接触阻尼 N·s/mm²").fill("0.2");
  await label(page, "导轨摩擦系数").fill("0.2");
  await label(page, "导轨预紧力 N").fill("1");
  const thermal = await simulate(1);
  const final = thermal.samples.at(-1);
  expect(final.moving_temperature_c).toBeGreaterThan(20);
  expect(final.stop_temperature_c).toBeLessThan(30);
  expect(final.contact_heat_j).toBeGreaterThan(0);
  for (const sample of thermal.samples) {
    expect(Math.abs(sample.energy_residual_j)).toBeLessThan(1e-8);
    expect(Math.abs(sample.momentum_residual_ns)).toBeLessThan(1e-10);
    expect(Math.abs(sample.thermal_residual_j)).toBeLessThan(1e-9);
  }
  await label(page, "采样间隔 s").fill("0.0002");
  const coarser = await simulate(1);
  expect(Math.abs(coarser.sampled_peak_reaction_n / thermal.sampled_peak_reaction_n - 1)).toBeLessThan(0.002);
  await label(page, "显示曲线").selectOption("moving_temperature_c");
  await expect(page.getByRole("img", { name: "滑块温度 °C时间曲线" })).toBeVisible();
  const pending = page.waitForEvent("download");
  await button(page, "下载接触结果 CSV").click();
  const download = await pending;
  expect(download.suggestedFilename()).toBe("contact-r1.csv");
  const csv = (await readFile((await download.path())!)).toString();
  expect(csv).toContain(assembly.id + ",1,");
  expect(csv).toContain("thermal_residual_j");

  await page.locator(".feature-list").getByRole("button", { name: /stop/ }).click();
  await label(page, "位移 Z mm").fill("9");
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2", { exact: true })).toBeVisible();
  await toggle.click();
  const shifted = await simulate(2);
  expect(shifted.gap_mm).toBeCloseTo(3, 8);
  expect(shifted.impact_times_s[0]).toBeCloseTo(0.03, 7);
});

test("E59B measures the contact surface and depth temperatures with spatial refinement", async ({ page, request }) => {
  const { project, root } = await seed(request, "E59B 接触厚度热梯度", plate(10, 10, 10));
  const assembly = await data(request, root + "/assemblies", { name: "两块接触材料" });
  const path = `${root}/assemblies/${assembly.id}`;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "slider", name: "冷滑块", source }, { id: "stop", name: "热止挡", source, translation: [0, 0, 10], fixed: true },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("滑块接触动力与温升", { exact: true }).click();
  for (const role of ["滑块", "止挡"]) {
    await label(page, `${role} 弹性模量 MPa`).fill("20");
    await label(page, `${role} 热容 J/K`).fill("2");
  }
  await label(page, "止挡 初始温度 °C").fill("40");
  for (const [name, value] of [["运动质量 kg", "1000"], ["初始速度 mm/s", "0"], ["轴向外力 N", "10"],
    ["接触热导 W/K", "1"], ["模拟时长 s", "0.2"], ["采样间隔 s", "0.005"]]) await label(page, name).fill(value);
  const measure = async (number: number) => {
    for (const role of ["滑块", "止挡"]) {
      await label(page, `${role} 厚度方向热网格数`).fill(String(number));
      await label(page, `${role} 热导率 W/(m·K)`).fill("50");
    }
    const response = page.waitForResponse(item => item.url().endsWith("/revisions/1/contact"));
    await button(page, "计算接触响应").click();
    const result = await response;
    expect(result.status(), await result.text()).toBe(200);
    const report = await result.json();
    expect(report.revision).toBe(1);
    expect(report.impact_times_s).toEqual([0]);
    expect(report.thermal_depths_mm.moving).toHaveLength(number);
    for (const sample of report.samples) expect(Math.abs(sample.thermal_residual_j)).toBeLessThan(1e-7);
    return report.samples.at(-1);
  };
  const two = await measure(2);
  // Symmetric 2-cell system on each side. Deviations from 30°C have matrix [-2,1;1,-1].
  const a = (-3 + Math.sqrt(5)) / 2, b = (-3 - Math.sqrt(5)) / 2;
  const coefficient = (10 + 10 * b) / (a - b), other = -10 - coefficient;
  const faceCell = coefficient * Math.exp(0.2 * a) + other * Math.exp(0.2 * b);
  const faceDerivative = a * coefficient * Math.exp(0.2 * a) + b * other * Math.exp(0.2 * b);
  expect(two.moving_cells_c[0]).toBeCloseTo(30 + faceCell, 6);
  expect(two.moving_cells_c[1]).toBeCloseTo(30 + faceDerivative + 2 * faceCell, 6);
  expect(two.moving_surface_c).toBeCloseTo(30 + 0.5 * faceCell, 6);
  expect(two.moving_surface_c + two.stop_surface_c).toBeCloseTo(60, 7);
  const four = await measure(4), eight = await measure(8), sixteen = await measure(16);
  expect(Math.abs(eight.moving_surface_c - sixteen.moving_surface_c)).toBeLessThan(0.0011);
  expect(Math.abs(eight.moving_surface_c - sixteen.moving_surface_c)).toBeLessThan(
    Math.abs(four.moving_surface_c - eight.moving_surface_c) / 10);
  await label(page, "显示曲线").selectOption("moving_surface_c");
  await expect(page.getByRole("img", { name: "滑块接触面温度 °C时间曲线", exact: true })).toBeVisible();
  await page.getByText("按深度查看温度", { exact: true }).click();
  await expect(page.getByRole("table", { name: "厚度方向温度" }).locator("tbody tr")).toHaveCount(32);
  const saved = page.waitForEvent("download");
  await button(page, "下载接触结果 CSV").click();
  const csv = (await readFile((await (await saved).path())!)).toString();
  expect(csv).toContain("moving_surface_c,stop_surface_c,moving_cells_c,stop_cells_c");
  expect(csv).toContain(`"${JSON.stringify(sixteen.moving_cells_c)}"`);
});

test("E59C reruns a pinned contact study in a real design conversation and exports the original revision", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(325_000);
  const { project, root } = await seed(request, "E59C 对话复算滑块接触", plate(10, 10, 6));
  const assembly = await data(request, root + "/assemblies", { name: "弹性滑块与止挡" });
  const path = root + "/assemblies/" + assembly.id;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const document = { instances: [
    { id: "slider", name: "slider", source }, { id: "stop", name: "stop", source, fixed: true, translation: [0, 0, 8] },
  ] };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await button(page, "设计对话").click();
  async function ask(prompt: string) {
    await page.getByRole("textbox", { name: "设计要求" }).fill(prompt);
    const offered = page.waitForResponse(item => item.request().method() === "POST" && /\/threads\/[^/]+\/turns$/.test(item.url()));
    await button(page, "发送").click();
    const turn = await (await offered).json();
    const threadPath = `/api/design/threads/${turn.thread_id}`;
    await expect.poll(async () => (await data(request, threadPath)).turns.at(-1).state,
      { timeout: 110_000 }).toMatch(/^(ready|failed)$/);
    const last = (await data(request, threadPath)).turns.at(-1);
    expect(last.result?.action, JSON.stringify(last.result?.diagnostic ?? last.result?.message)).toBe("inspect");
    expect(last.result.destination.id).toBe(assembly.id);
    expect(last.result.base_revision).toBe(1);
    await expect(designTurns(page).last().getByRole("region", { name: "滑块接触分析" })).toContainText("100 mm²");
    return last.result.measurements.contact;
  }
  const baseline = await ask("在当前已保存的弹性滑块与止挡装配上计算单轴接触动力和温升。运动面为 slider 的局部 +Z 外侧面，止挡面为 stop 的局部 -Z 外侧面。"
    + "滑块质量 1 kg，初始速度 100 mm/s。两件弹性模量都是 20 MPa，有效受压深度各 10 mm，热容各 1 J/K，初温分别为 20°C 和 30°C。"
    + "两件均使用集中热容，接触热导 8 W/K，耗散热均分。外力、阻尼、导轨摩擦和预紧力均为 0。总时长 0.05 s，每 0.0001 s 输出一个样点。只检查，不修改装配。");
  expect(baseline.gap_mm).toBeCloseTo(2, 8);
  expect(baseline.impact_times_s[0]).toBeCloseTo(0.02, 7);
  expect(baseline.sampled_peak_reaction_n).toBeCloseTo(Math.sqrt(1000), 1);
  expect(baseline.moving_surface_c).toBeGreaterThan(20);
  const faster = await ask("按刚才同一个滑块接触算例，只把初始速度提高到 125 mm/s。沿用之前选定的面、材料、热设置和其余所有输入，重新计算一次。");
  expect(faster.input).toEqual({ ...baseline.input, initial_speed_mm_s: 125 });
  expect(faster.impact_times_s[0]).toBeCloseTo(0.016, 7);
  expect(faster.sampled_peak_reaction_n / baseline.sampled_peak_reaction_n).toBeCloseTo(1.25, 2);
  expect((await data(request, path)).current_revision).toBe(1);
  await data(request, path + "/revisions", { base_revision: 1, command_id: randomUUID(), document: {
    instances: [document.instances[0], { ...document.instances[1], translation: [0, 0, 9] }],
  } });
  await page.reload();
  const old = designTurns(page).first().getByRole("region", { name: "滑块接触分析" });
  await expect(old).toContainText("装配修订 1");
  const pending = page.waitForEvent("download");
  await old.getByRole("button", { name: "下载接触结果 CSV" }).click();
  const file = await pending;
  expect(file.suggestedFilename()).toBe("contact-r1.csv");
  const csv = (await readFile((await file.path())!)).toString();
  expect(csv).toContain(assembly.id + ",1,");
  expect(csv).toContain('""initial_speed_mm_s"":100');
  expect(csv).toContain("moving_surface_c,stop_surface_c");
});

test("E59D binds a picked assembly face to the contact study in a real design conversation", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(210_000);
  const { project, root } = await seed(request, "E59D 三维接触面", plate(20, 10, 6));
  const slider = await seed(request, "E59D 窄滑块", plate(10, 10, 6));
  const assembly = await data(request, root + "/assemblies", { name: "偏置滑块与固定座" });
  const path = root + "/assemblies/" + assembly.id;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "slider", name: "窄滑块", source: { ...source, project_id: slider.project.id }, translation: [7.5, 0, 8] },
    { id: "base", name: "固定座", source, fixed: true },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await button(page, "设计对话").click();
  const view = page.getByRole("region", { name: "设计对话工作区" });
  await expect(view.getByRole("button", { name: "打开装配工作台" })).toBeVisible();
  await view.getByRole("button", { name: "拾取面", exact: true }).click();
  await view.getByRole("button", { name: "俯视", exact: true }).click();
  const canvas = view.getByLabel("设计三维视口", { exact: true });
  await expect(canvas).toHaveAttribute("aria-busy", "false");
  await canvas.click();
  await expect(view.getByRole("button", { name: /移除 面/ })).toHaveCount(1);
  await view.getByRole("textbox", { name: "设计要求" }).fill("把我选中的这个面作为单轴接触分析的止挡面，运动面是 slider 局部 -Z 外侧面。"
    + "滑块质量 1 kg，朝止挡初速度 100 mm/s。两件都是 20 MPa、有效受压深度 10 mm、热容 1 J/K、集中热容、初温 20°C。"
    + "外力、导轨摩擦、预紧、阻尼和接触热导均为 0，耗散热均分。计算 0.05 s，输出间隔 0.0001 s。只分析这个装配，不保存新修订。");
  const offered = page.waitForResponse(item => item.request().method() === "POST" && /\/threads\/[^/]+\/turns$/.test(item.url()));
  await button(page, "发送").click();
  const turn = await (await offered).json();
  const threadPath = `/api/design/threads/${turn.thread_id}`;
  await expect.poll(async () => (await data(request, threadPath)).turns.at(-1).state, { timeout: 110_000 }).toMatch(/^(ready|failed)$/);
  const saved = (await data(request, threadPath)).turns.at(-1);
  expect(saved.context.assembly.selections).toMatchObject([{ kind: "face", path: ["base"], reference: { source: "solid", side: "+Z" } }]);
  expect(saved.result?.action, JSON.stringify(saved.result?.diagnostic ?? saved.result?.message)).toBe("inspect");
  const contact = saved.result.measurements.contact;
  expect(contact.input.stop).toEqual({ instance: "base", side: "+Z" });
  expect(contact.gap_mm).toBeCloseTo(2, 8);
  expect(contact.area_mm2).toBeCloseTo(75, 8);
  expect(contact.sampled_peak_reaction_n).toBeCloseTo(Math.sqrt(750), 1);
  await expect(designTurns(page).last().getByRole("region", { name: "滑块接触分析" })).toContainText("slider -Z → base +Z");
  expect((await data(request, path)).current_revision).toBe(1);
});

test("E59E binds two finite contact meshes and a revised clamp load to exact assembly revisions", async ({ page, request }) => {
  test.setTimeout(340_000);
  const { project, root } = await seed(request, "E59E 三维接触支座", plate(4.5, 4.5, 2));
  const slider = await seed(request, "E59E 超弹滑块", plate(2, 2, 2));
  const assembly = await data(request, root + "/assemblies", { name: "有限形变夹紧和滑动" });
  const path = root + "/assemblies/" + assembly.id;
  const document = { instances: [
    { id: "slider", name: "滑块", source: { kind: "part", project_id: slider.project.id, revision: 1 },
      translation: [0, 0, 2.05] },
    { id: "base", name: "支座", source: { kind: "part", project_id: project.id, revision: 1 }, fixed: true },
  ] };
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  const summary = page.getByText("三维有限形变接触", { exact: true });
  const panel = page.locator("details").filter({ has: summary });
  const result = panel.locator('[aria-label="三维接触求解结果"]');
  const reference = JSON.parse(await readFile(new URL("./fixtures/contact-fe-reference.json", import.meta.url), "utf8"));
  await summary.click();
  await label(page, "绝对主对数应变限值").fill("0.3");

  async function solve(load: number) {
    await label(page, "夹紧力 N").fill(String(load));
    const offered = page.waitForResponse(item => item.url().endsWith("/document-export-jobs") && item.request().method() === "POST");
    await panel.getByRole("button", { name: "求解两级接触网格", exact: true }).click();
    const response = await offered;
    expect(response.status(), await response.text()).toBe(202);
    const job = await response.json();
    await expect.poll(async () => (await data(request, root + "/export-jobs/" + job.id)).status,
      { timeout: 140_000, intervals: [2000] }).toMatch(/^(succeeded|failed)$/);
    const status = await data(request, root + "/export-jobs/" + job.id);
    expect(status.status, status.error).toBe("succeeded");
    await expect(result.getByRole("status")).toContainText(`修订 1 · 夹紧力 ${load} N`);
    const download = page.waitForEvent("download");
    await result.getByRole("button", { name: "下载三维接触报告 JSON" }).click();
    const file = await download;
    expect(file.suggestedFilename()).toBe("contact-fe-1.json");
    return [job.id, JSON.parse(await readFile((await file.path())!, "utf8"))] as const;
  }

  function compareHistory(load: number, report: { runs: { samples: {
    time_s: number; platen_displacement_mm: number[]; normal_reaction_n: number; mean_contact_pressure_mpa: number;
    tangential_reaction_n: number; interface_heat_flow_w: number;
  }[] }[] }) {
    const referenceSeries = reference[String(load)] as number[][];
    const samples = report.runs[1].samples;
    const result = referenceSeries.map(([time]) => {
      const closest = samples.reduce((best, sample) => Math.abs(sample.time_s - time) < Math.abs(best.time_s - time) ? sample : best);
      expect(Math.abs(closest.time_s - time)).toBeLessThan(0.051);
      return [-closest.platen_displacement_mm[2], closest.normal_reaction_n, closest.mean_contact_pressure_mpa,
        closest.tangential_reaction_n, closest.interface_heat_flow_w];
    });
    [0.08, 0.03, 0.08, 0.30, 0.10].forEach((tolerance, column) => {
      const expected = referenceSeries.map(row => row[column + 1]);
      const difference = Math.hypot(...expected.map((value, index) => result[index][column] - value));
      expect(difference / Math.hypot(...expected), `${load} N ${reference.columns[column + 1]}`).toBeLessThan(tolerance);
    });
  }

  const [firstJob, baseline] = await solve(50);
  expect(baseline).toMatchObject({ assembly_id: assembly.id, revision: 1, input: {
    clamp_force_n: 50, mesh_sizes_mm: [1.25, 0.85], friction_coefficient: 0.22,
    moving: { instance: "slider", contact: "-Z", mooney_rivlin_c10_mpa: 10 },
    stop: { instance: "base", contact: "+Z", young_modulus_mpa: 3000 },
  } });
  compareHistory(50, baseline);
  expect(baseline.gap_mm).toBeCloseTo(0.05, 6);
  expect(baseline.runs[1].elements).toBeGreaterThan(baseline.runs[0].elements);
  expect(baseline.runs[1].mesh_sha256).not.toBe(baseline.runs[0].mesh_sha256);
  for (const run of baseline.runs) {
    const end = run.samples.at(-1);
    expect(new Set(run.samples.map((sample: { stage: string }) => sample.stage))).toEqual(new Set(["seating", "clamping", "sliding"]));
    expect(end.time_s).toBeCloseTo(3, 6);
    expect(end.platen_displacement_mm[0]).toBeCloseTo(0.35, 6);
    expect(end.normal_reaction_n).toBeCloseTo(50, 2);
    expect(end.tangential_reaction_n).toBeGreaterThan(6);
    expect(end.tangential_reaction_n).toBeLessThan(50 * 0.22 + 0.05);
    expect(end.mean_contact_pressure_mpa).toBeGreaterThan(10);
    expect(end.peak_contact_pressure_mpa).toBeGreaterThan(end.mean_contact_pressure_mpa);
    expect(end.interface_heat_flow_w).toBeGreaterThan(0.03);
    expect(end.friction_heat_j).toBeGreaterThan(0);
    expect(Math.abs(end.mechanical_balance_residual_j) / end.actuator_work_j).toBeLessThan(0.04);
    expect(Math.abs(end.thermal_balance_residual_j)).toBeLessThan(1e-10);
    expect(run.status).toBe("strain_limit");
    expect(run.critical.strain_position_mm[2]).toBeGreaterThan(2);
  }
  for (const difference of Object.values(baseline.refinement_relative_rms) as number[]) expect(difference).toBeLessThan(0.07);
  await expect(result).toContainText("应变超限");
  await result.getByLabel("计算网格").selectOption("0");
  await expect(result).toContainText(`${baseline.runs[0].elements} 个单元`);

  const [secondJob, repeat] = await solve(65);
  compareHistory(65, repeat);
  expect(secondJob).not.toBe(firstJob);
  expect(repeat.input.clamp_force_n).toBe(65);
  expect(repeat.runs[1].mesh_sha256).toBe(baseline.runs[1].mesh_sha256);
  const next = repeat.runs[1].samples.at(-1);
  expect(next.normal_reaction_n).toBeCloseTo(65, 2);
  expect(next.platen_displacement_mm[2]).toBeLessThan(baseline.runs[1].samples.at(-1).platen_displacement_mm[2]);
  expect(next.mean_contact_pressure_mpa).toBeGreaterThan(baseline.runs[1].samples.at(-1).mean_contact_pressure_mpa);

  await data(request, path + "/revisions", { base_revision: 1, command_id: randomUUID(), document: { instances: [
    { ...document.instances[0], translation: [0, 0, 2.10] }, document.instances[1],
  ] } });
  const still = await data(request, root + "/export-jobs/" + firstJob + "/file");
  expect(still.revision).toBe(1);
  expect(still.input.clamp_force_n).toBe(50);
  expect(still.gap_mm).toBe(baseline.gap_mm);
  expect(still.runs[1].mesh_sha256).toBe(baseline.runs[1].mesh_sha256);
});

test("E63A routes a pipe and harness around an obstacle, then updates the connector and deliveries", async ({ page, request }) => {
  test.setTimeout(210_000);
  const endpoint = { ...plate(10, 10, 8), publications: {
    fluid: { kind: "axis", origin: [0, 0, 4], direction: "X" },
    signal: { kind: "axis", origin: [0, 0, 34], direction: "X" },
  } };
  const { project, root } = await seed(request, "E63A 端口布线", endpoint);
  const blocker = await seed(request, "E63A 避让箱体", plate(20, 20, 20));
  const assembly = await data(request, root + "/assemblies", { name: "气路与传感器" });
  const prefix = root + "/assemblies/" + assembly.id;
  const path = prefix + "/revisions";
  const source = { kind: "part", project_id: project.id, revision: 1 };
  await data(request, path, { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "inlet", name: "inlet", source, translation: [0, 0, -4], fixed: true },
    { id: "outlet", name: "outlet", source, translation: [100, 0, -4], fixed: true },
    { id: "blocker", name: "blocker", source: { ...source, project_id: blocker.project.id }, translation: [50, 0, -10], fixed: true },
  ] } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("管路与线束", { exact: true }).click();
  await button(page, "添加管路或线束").click();
  await label(page, "路线名称").fill("Air tube");
  await label(page, "起点发布轴名称").fill("fluid");
  await label(page, "终点发布轴名称").fill("fluid");
  await page.getByRole("checkbox", { name: "避让 blocker" }).check();
  await button(page, "应用路线").click();
  await button(page, "添加管路或线束").click();
  await label(page, "路线类型").selectOption("harness");
  await label(page, "路线名称").fill("Sensor lead");
  await label(page, "起点发布轴名称").fill("signal");
  await label(page, "终点发布轴名称").fill("signal");
  await label(page, "线芯 1 终点针脚").fill("B3");
  await label(page, "线芯 1 单端余量 mm").fill("6");
  await page.getByRole("checkbox", { name: "避让 blocker" }).check();
  await button(page, "应用路线").click();
  async function commit(revision: number) {
    await button(page, "保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 " + revision, { exact: true })).toBeVisible({ timeout: 75_000 });
    return data(request, path + "/" + revision);
  }
  const draft = await commit(2);
  const expected = 150 - 4 * (20 - 5 * Math.PI);
  const pipe = draft.measurements.routes.route1, wire = draft.measurements.routes.route2;
  expect(pipe.length_mm).toBeCloseTo(expected, 6);
  expect(pipe.minimum_clearance_mm).toBeCloseTo(13, 6);
  expect(pipe.minimum_bend_radius_mm).toBe(10);
  expect(pipe.bore_mm).toBe(3);
  expect(wire.wires[0]).toMatchObject({ first_pin: "A1", second_pin: "B3", length_mm: 112 });
  await expect(page.getByRole("region", { name: "Sensor lead" })).toContainText("A1 → B3");
  await page.locator(".feature-list").getByRole("button", { name: /outlet/ }).click();
  await label(page, "位移 X mm").fill("115");
  const updated = await commit(3);
  expect(updated.document.routes).toEqual(draft.document.routes);
  expect(updated.measurements.routes.route1.length_mm).toBeCloseTo(expected + 15, 6);
  expect(updated.measurements.routes.route2.wires[0].length_mm).toBeCloseTo(127, 7);
  const manifest = page.waitForEvent("download");
  await button(page, "下载连接清单").click();
  const exported = JSON.parse((await readFile((await (await manifest).path())!)).toString());
  expect(exported).toMatchObject({ assembly_id: assembly.id, revision: 3, routes: draft.document.routes });
  await label(page, "装配导出格式").selectOption("step");
  const pending = page.waitForEvent("download");
  await button(page, "下载装配").click();
  const step = (await readFile((await (await pending).path())!)).toString();
  expect(step).toContain("Air tube");
  expect(step).toContain("Sensor lead");
});

test("E63B checks a three-leg harness at a common pin and updates its revision-bound wiring list", async ({ page, request }) => {
  const part = { ...plate(2, 2, 2), publications: { axis_x: { kind: "axis", origin: [0, 0, 1], direction: "X" },
    axis_y: { kind: "axis", origin: [0, 0, 1], direction: "Y" } } };
  const { project, root } = await seed(request, "E63B 接线分支", part);
  const assembly = await data(request, root + "/assemblies", { name: "三端接线单元" });
  const path = `${root}/assemblies/${assembly.id}`;
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const offsets = { left: [0, 0, 0], hub: [40, 0, 0], right: [80, 0, 0], top: [40, 50, 0] };
  const instances = Object.entries(offsets).map(([id, translation]) => ({ id, name: id, source, translation, fixed: true }));
  const route = (id: string, name: string, first: string, second: string, publication: string, first_pin: string, second_pin: string) => ({
    id, name, kind: "harness", first: { instance: first, publication }, second: { instance: second, publication, reversed: true },
    diameter_mm: 2, bend_radius_mm: 4, lead_mm: 5,
    wires: [{ id: "core", first_pin, second_pin, area_mm2: 0.25, termination_extra_mm: 2 }],
  });
  const routes = [route("incoming", "入线", "left", "hub", "axis_x", "P", "Common"),
    route("rightLeg", "主线", "hub", "right", "axis_x", "Common", "R"),
    route("topLeg", "支线", "hub", "top", "axis_y", "Common", "T")];
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances, routes } });
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await page.getByText("管路与线束", { exact: true }).click();
  await button(page, "添加接线回路").click();
  await label(page, "回路名称").fill("分支供电");
  for (const name of ["入线", "主线", "支线"]) await page.getByRole("checkbox", { name: `${name} · core`, exact: true }).check();
  await button(page, "采用接线回路").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2", { exact: true })).toBeVisible();
  const circuit = page.getByRole("region", { name: "分支供电" });
  await expect(circuit).toContainText("1 处分支 · 总切长 142 mm");
  await expect(circuit).toContainText("hub/Common · 3 段");
  await expect(button(page, "删除 支线")).toBeDisabled();

  await button(page, "编辑 支线").click();
  await label(page, "线芯 1 起点针脚").fill("Spare");
  await button(page, "应用路线").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByRole("alert")).toContainText("未连接针脚");
  const current = await data(request, path + "/revisions/2");
  expect(current.measurements.harness_circuits.circuit1).toMatchObject({ branch_count: 1, cut_length_mm: 142 });
  await button(page, "编辑 支线").click();
  await label(page, "线芯 1 起点针脚").fill("Common");
  await button(page, "应用路线").click();
  await page.locator(".feature-list").getByRole("button", { name: "top top", exact: true }).click();
  await label(page, "位移 Y mm").fill("60");
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 3", { exact: true })).toBeVisible();
  await expect(circuit).toContainText("总切长 152 mm");
  const download = page.waitForEvent("download");
  await button(page, "下载连接清单").click();
  const json = JSON.parse((await readFile((await (await download).path())!)).toString());
  expect(json).toMatchObject({ revision: 3, circuit_measurements: { circuit1: { branch_count: 1, cut_length_mm: 152,
    segments: [{ cut_length_mm: 44 }, { cut_length_mm: 44 }, { cut_length_mm: 64 }] } } });
});

test("E63D reconciles a pipe line and three harness legs with a saved schematic and exports both revisions", async ({ page, request }) => {
  test.setTimeout(180_000);
  const fixture = { ...plate(2, 2, 2), publications: {
    water: { kind: "axis", direction: "X", origin: [0, 0, 1], connector: { kind: "pipe", standard: "Flange-4", nominal_mm: 4 } },
    water_alt: { kind: "axis", direction: "X", origin: [0, 0, 1], connector: { kind: "pipe", standard: "Earlier-thread", nominal_mm: 4 } },
    wire_x: { kind: "axis", direction: "X", origin: [0, 0, 1], connector: { kind: "electrical", standard: "JST-XH", pins: ["COM", "PIN1", "PIN2"] } },
    wire_y: { kind: "axis", direction: "Y", origin: [0, 0, 1], connector: { kind: "electrical", standard: "JST-XH", pins: ["COM", "PIN1"] } },
  } };
  const { project, root } = await seed(request, "E63D 管线原理图", fixture);
  await open(page, project.id, "零件");
  await expect(page.getByRole("banner").getByText("已保存 · 修订 1", { exact: true })).toBeVisible();
  await page.getByText("发布几何", { exact: true }).click();
  await button(page, "配置接头 water_alt").click();
  await label(page, "接头标准").fill("Thread-4");
  await button(page, "应用接头规格").click();
  const configured = await save(page, project.id, 2);
  expect(configured.measurements.publications.water_alt.connector).toMatchObject({ standard: "Thread-4", nominal_mm: 4 });
  expect((await data(request, root + "/revisions/1")).measurements.publications.water_alt.connector.standard).toBe("Earlier-thread");
  const assembly = await data(request, root + "/assemblies", { name: "冷却回路与三支线" });
  const path = root + "/assemblies/" + assembly.id;
  const source = { kind: "part", project_id: project.id, revision: 2 };
  const instances = [["pump", "水泵", [0, 60, 0]], ["valve", "阀", [50, 60, 0]], ["block", "避让箱体", [25, 64, 0]],
    ["hub", "分线端子", [0, 0, 0]], ["left", "左端", [-30, 0, 0]], ["right", "右端", [30, 0, 0]], ["upper", "上端", [0, 30, 0]]]
    .map(([id, name, translation]) => ({ id, name, source, translation, fixed: true }));
  const port = (instance: string, publication: string, reversed = false) => ({ instance, publication, reversed });
  const common = { diameter_mm: 4, lead_mm: 6, bend_radius_mm: 3, clearance_mm: 2 };
  const pipe = { ...common, id: "cool", name: "冷却主线", kind: "pipe", wall_mm: 0.5,
    first: port("pump", "water"), second: port("valve", "water", true), obstacles: ["block"] };
  const legs = [["east", "右分支", "right", "wire_x", false], ["west", "左分支", "left", "wire_x", true],
    ["north", "上分支", "upper", "wire_y", false]] as const;
  const routes = [pipe, ...legs.map(([id, name, target, publication, reverse]) => ({ ...common, id, name, kind: "harness",
    first: port("hub", publication, reverse), second: port(target, publication, !reverse),
    wires: [{ id: "wire1", first_pin: "COM", second_pin: "PIN1", area_mm2: 0.5, termination_extra_mm: 5 }],
  }))];
  await data(request, path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances, routes,
    harness_circuits: [{ id: "distribution", name: "公共端子三支线", segments: legs.map(([route]) => ({ route, wire: "wire1" })) }],
  } });
  await button(page, "装配").click();
  await label(page, "打开装配").selectOption(assembly.id);
  const bench = page.getByRole("region", { name: "装配工作台" });
  await expect(bench.locator(".saved-state")).toHaveText("已保存 · 装配修订 1");
  await page.getByText("连接示意图", { exact: true }).click();
  const schematic = page.getByRole("region", { name: "连接示意图" });
  await button(page, "新建连接示意图").click();
  const title = "冷却与控制原理图";
  await label(page, "示意图名称").fill(title);
  for (const [index, id] of ["P-100", "E-101", "E-102", "E-103"].entries()) {
    const name = "线路 " + (index + 1);
    const specification = index === 0 ? "Flange-4" : "JST-XH";
    await button(page, "添加示意线路").click();
    await label(page, name + " 线号").fill(id);
    await label(page, name + " 起点接头").fill(specification);
    await label(page, name + " 终点接头").fill(specification);
  }
  async function saveAssembly(revision: number) {
    await button(page, "保存装配修订").click();
    await expect(bench.locator(".saved-state")).toHaveText(`已保存 · 装配修订 ${revision}`, { timeout: 40_000 });
    return data(request, path + "/revisions/" + revision);
  }
  await button(page, "应用连接示意图").click();
  const initial = await saveAssembly(2);
  expect(initial.measurements.schematics.diagram1.lines.map((line: { id: string }) => line.id)).toEqual(["P-100", "E-101", "E-102", "E-103"]);
  expect(initial.measurements.harness_circuits.distribution.branch_count).toBe(1);
  const firstPipe = initial.measurements.schematics.diagram1.lines[0];
  expect(firstPipe.clearance_mm).toBeGreaterThanOrEqual(2 - 0.000001);
  expect(firstPipe.bend_radius_mm).toBeCloseTo(3, 6);
  expect(firstPipe).toMatchObject({ first: { point_mm: [0, 60, 1], source }, second: { point_mm: [50, 60, 1], source }, bore_mm: 3 });
  expect(initial.measurements.schematics.diagram1.lines[1]).toMatchObject({ cut_length_mm: 40,
    first: { pin: "COM", point_mm: [0, 0, 1] }, second: { pin: "PIN1", point_mm: [30, 0, 1] } });
  await schematic.getByText(title, { exact: true }).click();
  await expect(schematic.getByRole("img", { name: title + " 接线图" })).toBeVisible();
  await button(page, "定位线号 E-101").click();
  await expect(bench.locator(".viewport-marks")).toContainText("E-101 终点");
  async function download(format: "JSON" | "SVG") {
    const result = page.waitForEvent("download");
    await button(page, "下载示意图 " + format).click();
    return (await readFile((await (await result).path())!)).toString();
  }
  const oldSvg = await download("SVG"), oldJson = await download("JSON");
  expect(oldSvg).toContain('data-line="P-100"');
  expect(oldSvg).toContain("hub/wire_x/COM");
  expect(JSON.parse(oldJson)).toMatchObject({ assembly_id: assembly.id, revision: 2, measurements: { name: title } });

  await page.getByText("管路与线束", { exact: true }).click();
  await button(page, "编辑 冷却主线").click();
  await label(page, "终点发布轴名称").fill("water_alt");
  await label(page, "避让净距 mm").fill("0.5");
  await button(page, "应用路线").click();
  await button(page, "保存装配修订").click();
  await expect(bench.getByRole("alert").filter({ hasText: "P-100" })).toContainText("终点端口已变更");
  await button(page, "编辑示意图 " + title).click();
  await button(page, "按当前路线重绑 线路 1").click();
  await label(page, "线路 1 终点接头").fill("Thread-4");
  await button(page, "应用连接示意图").click();
  await button(page, "保存装配修订").click();
  await expect(bench.getByRole("alert").filter({ hasText: "P-100" })).toContainText("净距小于 2 mm");
  await button(page, "编辑 冷却主线").click();
  await label(page, "避让净距 mm").fill("3");
  await button(page, "应用路线").click();
  await button(page, "编辑 右分支").click();
  await label(page, "线芯 1 终点针脚").fill("PIN2");
  await button(page, "应用路线").click();
  await button(page, "保存装配修订").click();
  await expect(bench.getByRole("alert").filter({ hasText: "E-101" })).toContainText("针脚走向已断开或改变");
  await button(page, "编辑示意图 " + title).click();
  await button(page, "按当前路线重绑 线路 2").click();
  await button(page, "应用连接示意图").click();
  const next = await saveAssembly(3);
  expect(next.measurements.schematics.diagram1.lines[0].clearance_mm).toBeGreaterThanOrEqual(3 - 0.000001);
  expect(next.measurements.schematics.diagram1.lines[0].second.connector_data.standard).toBe("Thread-4");
  expect(next.measurements.schematics.diagram1.lines[1].second.pin).toBe("PIN2");
  expect(JSON.parse(await download("JSON")).revision).toBe(3);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const historical = await request.get(path + "/revisions/2/schematics/diagram1/export/json", { headers });
  expect(await historical.text()).toEqual(oldJson);
});

test("E64C checks spherical ply shear and exports four revision-bound curved cut profiles", async ({ page, request }) => {
  test.setTimeout(200_000);
  const radius = 40, latitude = 0.2;
  const x = radius * Math.cos(latitude), z = radius * Math.sin(latitude);
  const { project, root } = await seed(request, "E64C 双曲率铺层", { outputs: ["dome"], features: [
    { id: "meridian", kind: "constrained_sketch", plane: "XZ", points: { center: [0, 0], low: [x, -z], high: [x, z] },
      entities: [{ id: "arc", kind: "arc", center: "center", points: ["low", "high"] },
        { id: "chord", kind: "line", points: ["high", "low"] }] },
    { id: "shell", kind: "surface_revolve", curve: "meridian", axis: "Z", angle: 60 },
    { id: "dome", kind: "surface_extract", surface: "shell",
      point: [radius * Math.cos(Math.PI / 6), radius * Math.sin(Math.PI / 6), 0] },
  ] });
  await open(page, project.id, "零件");
  await button(page, "线框与曲面").click();
  await label(page, "线框或曲面命令").selectOption("composite_laminate");
  await label(page, "铺层支撑面").selectOption("dome");
  await page.getByRole("checkbox", { name: "启用球面铺放" }).check();
  await label(page, "最大铺放剪切角 °").fill("3.5");
  await label(page, "最大纱线应变 %").fill("4");
  await label(page, "铺层区 1 U 上界").fill("0.5");
  await button(page, "添加铺层区").click();
  for (const row of [1, 2]) {
    await button(page, `给铺层区 ${row}添加一层`).click();
    await label(page, `铺层区 ${row} 第 2 层 厚度 mm`).fill("0.4");
    await label(page, `铺层区 ${row} 第 2 层 铺设角 °`).fill("45");
  }
  await button(page, "应用曲面命令").click();
  const failed = await save(page, project.id, 2);
  const id = failed.document.outputs[0];
  const report = failed.measurements.laminates[id];
  const k = Math.cos(Math.PI / 12);
  const analytic = Math.asin((k ** -2 - k ** 2) / (k ** -2 + k ** 2)) * 180 / Math.PI;
  expect(report.drape).toMatchObject({ status: "exceeds_limits", failed: [
    { zone: "zone1", ply: "ply2" }, { zone: "zone2", ply: "ply2" },
  ] });
  for (const zone of report.zones) expect(zone.plies[1].drape.maximum_shear.value).toBeCloseTo(analytic, 6);
  expect(failed.measurements.solid_count).toBe(4);
  await expect(button(page, "下载铺层展开 DXF")).toBeDisabled();
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const pattern = (revision: number) => `${root}/revisions/${revision}/laminates/${id}/flat.dxf`;
  expect((await request.get(pattern(2), { headers: auth })).status()).toBe(409);
  await page.getByText(/zone1 · 0.65 mm/).click();
  await button(page, "定位 zone1/ply2 剪切峰值").click();
  await expect(page.locator(".viewport-marks").filter({ hasText: "铺放剪切峰值" })).toBeVisible();

  await button(page, "编辑曲面特征").click();
  for (const row of [1, 2]) await label(page, `铺层区 ${row} 第 2 层 铺设角 °`).fill("0");
  await button(page, "应用曲面命令").click();
  const passed = await save(page, project.id, 3);
  expect(passed.measurements.laminates[id].drape.status).toBe("within_limits");
  const nativeVolume = (Math.PI / 3) * 2 * Math.sin(latitude) * (40.65 ** 3 - 40 ** 3) / 3;
  expect(passed.measurements.volume).toBeCloseTo(nativeVolume, 6);
  expect(passed.measurements.laminates[id].mass_kg).toBeCloseTo(nativeVolume * 1550 * 1e-9, 9);
  const pending = page.waitForEvent("download");
  await button(page, "下载铺层展开 DXF").click();
  const file = await pending;
  expect(file.suggestedFilename()).toBe(`${id}-r3-plies.dxf`);
  const dxf = (await readFile((await file.path())!)).toString();
  expect(dxf.match(/LAMBERT_EQUAL_AREA/g)).toHaveLength(4);
  expect(dxf).toContain("PLY_CUT");
  expect(dxf).toContain("zone2");
  expect((await request.get(pattern(2), { headers: auth })).status()).toBe(409);
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const stepPending = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 3 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await stepPending).path())!)).toString();
  expect(step.match(/MANIFOLD_SOLID_BREP/g)).toHaveLength(4);
});

test("E64D drapes a saddle spline along a guide and verifies a cut and one continuous overlap", async ({ page, request }) => {
  test.setTimeout(190_000);
  const reference = JSON.parse(await readFile(new URL("./fixtures/woven-drape-reference.json", import.meta.url), "utf8"));
  function checkMaterial(report: any, state: "locked" | "released") {
    const pieces = report.zones.flatMap((zone: { plies: unknown[] }) => zone.plies);
    expect(pieces).toHaveLength(reference[state].length);
    for (const [index, piece] of pieces.entries()) {
      const expected = reference[state][index];
      expect(Math.abs(piece.drape.maximum_fiber_deviation.value - expected.fiber_deg)).toBeLessThan(.12);
      expect(Math.abs(piece.drape.maximum_slip.value - expected.slip_mm)).toBeLessThan(.0025);
      expect(Math.abs(piece.drape.wrinkle_amplitude.value - expected.wrinkle_mm)).toBeLessThan(state === "locked" ? .018 : .001);
    }
  }
  const poles = [-8, 0, 8].map(x => [-8, 0, 8].map(y => [x, y, 0.021 * (x*x - 32) - 0.025 * (y*y - 32) + 0.009*x*y]));
  const { project, root } = await seed(request, "E64D 织物模面", { outputs: ["mold"], features: [
    { id: "mold", kind: "surface_control_net", degrees: [2, 2], poles },
    { id: "rail", kind: "curve", curve_type: "polyline", points: [[-7, 0, 0], [0, 0, 0], [7, 0, 0]] },
  ] });
  await open(page, project.id, "零件");
  await button(page, "线框与曲面").click();
  await label(page, "线框或曲面命令").selectOption("composite_laminate");
  await label(page, "铺层支撑面").selectOption("mold");
  await page.getByRole("checkbox", { name: "启用能量铺放", exact: true }).check();
  await label(page, "铺放导轨").selectOption("rail");
  await label(page, "剪切锁定角 °").fill("0.1");
  await label(page, "铺层区 1 U 上界").fill("0.5");
  await button(page, "添加铺层区").click();
  await button(page, "添加裁片切口").click();
  await button(page, "添加跨区搭接").click();
  await label(page, "搭接 1 单侧宽 mm").fill("1.2");
  await page.getByText("织物材料", { exact: true }).click();
  await label(page, "弯曲刚度 N·mm").fill("0.0001");
  await button(page, "应用曲面命令").click();
  const locked = await save(page, project.id, 2);
  const id = locked.document.outputs[0];
  const previous = locked.measurements.laminates[id];
  expect(previous.drape).toMatchObject({ status: "exceeds_limits", method: "orthotropic_energy", guide: "rail" });
  checkMaterial(previous, "locked");
  expect(locked.measurements.solid_count).toBe(4);
  expect(previous.zones.flatMap((zone: { plies: { drape: { wrinkle_amplitude: { value: number } } }[] }) => zone.plies)
    .some((part: { drape: { wrinkle_amplitude: { value: number } } }) => part.drape.wrinkle_amplitude.value > 0)).toBe(true);
  await expect(button(page, "下载铺层展开 DXF")).toBeDisabled();
  await page.getByText(/zone1 · 0.25 mm/).click();
  await button(page, "定位 zone1/ply1-cut-1 剪切峰值").click();
  await expect(page.locator(".viewport-marks").filter({ hasText: "铺放剪切峰值" })).toBeVisible();

  await button(page, "编辑曲面特征").click();
  await label(page, "剪切锁定角 °").fill("8");
  await page.getByText("织物材料", { exact: true }).click();
  await label(page, "弯曲刚度 N·mm").fill("1");
  await button(page, "应用曲面命令").click();
  const computed = await save(page, project.id, 3);
  const report = computed.measurements.laminates[id];
  expect(report.drape).toMatchObject({ status: "within_limits", failed: [] });
  checkMaterial(report, "released");
  expect(report.zones.map((zone: { plies: unknown[] }) => zone.plies.length)).toEqual([2, 1, 1]);
  expect(report.overlaps[0]).toMatchObject({ id: "lap1", target_each_side_mm: 1.2, continuous_solid: true });
  const band = report.overlaps[0];

  function laminatePoint(x: number, y: number, offset: number) {
    const z = 0.0105 * x*x - 0.0125 * y*y + 0.009*x*y;
    const zx = 0.021*x + 0.009*y, zy = -0.025*y + 0.009*x;
    const scale = offset / Math.hypot(zx, zy, 1);
    return [x - zx*scale, y - zy*scale, z + scale];
  }
  const distance = (a: number[], b: number[]) => Math.hypot(...a.map((value, i) => value - b[i]));
  for (let i = 0; i < 13; i++) {
    const y = 16*i/12 - 8;
    for (const [side, boundary] of band.bounds.slice(0, 2).entries()) {
      const x = 16*boundary - 8;
      let length = 0, a = laminatePoint(0, y, 0.375);
      for (let step = 1; step <= 180; step++) {
        const b = laminatePoint(x * step/180, y, 0.375);
        length += distance(a, b); a = b;
      }
      expect(band.width_samples_mm[i][side]).toBeCloseTo(length, 5);
    }
  }

  for (const zone of report.zones) for (const piece of zone.plies) {
    const drape = piece.drape, n = drape.grid_size;
    expect(drape.final_energy).toBeLessThan(drape.initial_energy);
    const slip = Math.max(...drape.pattern_nodes_mm.map((point: number[], i: number) => distance(point, drape.seed_nodes_mm[i])));
    expect(drape.maximum_slip.value).toBeCloseTo(slip, 7);
    let largestShear = 0;
    for (let u = 0; u < n - 1; u++) for (let v = 0; v < n - 1; v++) {
      const a = u*n + v, b = (u+1)*n + v, c = b+1, d = a+1;
      for (const j of [[a, b, c], [a, c, d]]) {
        const [p, q, r] = j.map(k => drape.pattern_nodes_mm[k] as number[]);
        const [P, Q, R] = j.map(k => drape.surface_nodes_mm[k] as number[]);
        const dx1 = q[0] - p[0], dy1 = q[1] - p[1], dx2 = r[0] - p[0], dy2 = r[1] - p[1];
        const det = dx1*dy2 - dx2*dy1;
        expect(det).toBeGreaterThan(0);
        const warp = Q.map((value, axis) => ((value - P[axis])*dy2 - (R[axis] - P[axis])*dy1)/det);
        const weft = Q.map((value, axis) => (-(value - P[axis])*dx2 + (R[axis] - P[axis])*dx1)/det);
        const shear = Math.asin(warp.reduce((sum, value, axis) => sum + value*weft[axis], 0) /
          (Math.hypot(...warp) * Math.hypot(...weft)));
        largestShear = Math.max(largestShear, Math.abs(shear)*180/Math.PI);
      }
    }
    expect(drape.maximum_shear.value).toBeCloseTo(largestShear, 6);
  }
  const pending = page.waitForEvent("download");
  await button(page, "下载铺层展开 DXF").click();
  const cutter = (await readFile((await (await pending).path())!)).toString();
  expect(cutter.match(/ORTHOTROPIC_ENERGY/g)).toHaveLength(4);
  expect(cutter).toContain("PLY_CUT");
  expect(cutter).toContain("lap1");
  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const original = await request.get(`${root}/revisions/2/laminates/${id}/flat.dxf`, { headers: auth });
  expect(original.status()).toBe(409);
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const deliver = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 3 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await deliver).path())!)).toString();
  expect(step.match(/MANIFOLD_SOLID_BREP/g)).toHaveLength(4);
});

test("E65A makes two mold halves, checks opening travel, and finds reversed draft after a source edit", async ({ page, request }) => {
  const source = plate(40, 20, 8);
  const { project } = await seed(request, "E65A 凸模凹模", { ...source, features: [source.features[0], { ...source.features[1], taper: 5 }] });
  await open(page, project.id, "零件");
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("mold_tooling");
  await label(page, "待制模零件").selectOption("solid");
  await button(page, "应用特征").click();
  const first = await save(page, project.id, 2);
  const id = first.document.outputs[0], good = first.measurements.molds[id];
  expect(first.measurements.solid_count).toBe(2);
  expect(good.parting_loops).toBe(1);
  expect(good.parting_length_mm).toBeCloseTo(120, 7);
  expect(good.parting_area_mm2).toBeCloseTo(800, 7);
  expect(good.core_volume_mm3 + good.cavity_volume_mm3 + good.product_volume_mm3).toBeCloseTo(48 * 28 * 16, 6);
  expect(good.minimum_sampled_draft_deg).toBeCloseTo(5, 7);
  expect(good.maximum_overlap_mm3).toBe(0);
  await button(page, "定位分型线").click();
  await expect(page.locator(".viewport-marks")).toContainText("分型线");
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const pending = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 2 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await pending).path())!)).toString();
  expect((step.match(/MANIFOLD_SOLID_BREP/g) ?? [])).toHaveLength(2);

  await page.locator(".feature-list button").filter({ has: page.getByText("solid", { exact: true }) }).click();
  await button(page, "编辑特征").click();
  await label(page, "拔模角 °").fill("-5");
  await button(page, "应用特征").click();
  const altered = await save(page, project.id, 3);
  const bad = altered.measurements.molds[id];
  expect(bad.minimum_sampled_draft_deg).toBeCloseTo(-5, 7);
  expect(bad.draft_risks).toHaveLength(4);
  expect(bad.maximum_overlap_mm3).toBeGreaterThan(100);
  await page.locator(".feature-list button").filter({ has: page.getByText(id, { exact: true }) }).click();
  await button(page, "定位拔模风险 1 · -5°").click();
  await expect(page.locator(".viewport-marks")).toContainText("拔模风险 -5°");
});

async function harnessAssembly(request:APIRequestContext,board=false) {
  const plug={...plate(2,2,2),publications:{ax:{kind:"axis",origin:[0,0,1],direction:"X"},ay:{kind:"axis",origin:[0,0,1],direction:"Y"}}};
  const {project,root}=await seed(request,"E86 钉板工装",plug);
  const asm=await data(request,root+"/assemblies",{name:"三支路线束"});
  const path=root+"/assemblies/"+asm.id;
  const coordinates={left:[0,0,0],hub:[40,0,0],right:[80,0,0],top:[40,50,12]};
  const instances=Object.entries(coordinates).map(([id,translation])=>({id,name:id,fixed:true,translation,source:{kind:"part",revision:1,project_id:project.id}}));
  const routes=[["incoming","left","hub","ax","P","C"],["main","hub","right","ax","C","R"],["top","hub","top","ay","C","T"]]
    .map(([id,first,second,publication,first_pin,second_pin])=>({kind:"harness",id,name:id,first:{instance:first,publication},
      second:{instance:second,publication,reversed:true},diameter_mm:2,lead_mm:7,bend_radius_mm:4,wires:[{id:"core",first_pin,second_pin,area_mm2:.25,termination_extra_mm:2}]}));
  const circuit={id:"power",name:"供电",segments:routes.map(r=>({route:r.id,wire:"core"})),
    ...(board?{formboard:{root_instance:"hub",root_pin:"C",branches:[{route:"incoming",heading_deg:0},{route:"main",heading_deg:0}]}}:{})};
  await data(request,path+"/revisions",{base_revision:0,command_id:randomUUID(),document:{instances,routes,harness_circuits:[circuit]}});
  return {project,path,id:asm.id};
}

test("E86 unrolls a spatial harness onto a nailboard, pivots a crossing branch and resynchronizes a rotated connector",async({page,request})=>{
  test.setTimeout(160_000);
  const {project,path,id}=await harnessAssembly(request);
  await open(page,project.id,"装配");
  await label(page,"打开装配").selectOption(id);
  await page.getByText("管路与线束",{exact:true}).click();
  async function commit(revision:number) {
    await button(page,"保存装配修订").click();
    await expect(page.getByText("已保存 · 装配修订 "+revision,{exact:true})).toBeVisible({timeout:30_000});
    return (await data(request,path+"/revisions/"+revision)).measurements.harness_circuits.power;
  }
  await button(page,"编辑回路 供电").click();
  await label(page,"生成等长钉板").check();
  await label(page,"incoming 指定板上朝向").check();
  await label(page,"main 指定板上朝向").check();
  await button(page,"采用接线回路").click();
  const bad=await commit(2);
  expect(bad.formboard.status).toBe("overlap");
  const panel=page.getByRole("region",{name:"线束钉板",exact:true});
  await expect(panel.getByRole("img",{name:"等长钉板图"})).toBeVisible();
  await expect(panel).toContainText("incoming / main");
  await expect(button(page,"下载等长钉板 DXF")).toBeDisabled();
  await button(page,"编辑回路 供电").click();
  await label(page,"main 朝向 °").fill("120");
  await button(page,"采用接线回路").click();
  const clear=await commit(3);
  expect(clear.formboard.status).toBe("clear");
  const top=clear.formboard.branches.find((b:{route:string})=>b.route==="top");
  expect(top.minimum_bend_radius_mm).toBe(4);
  expect(top.curves.filter((c:{kind:string})=>c.kind==="arc")).toHaveLength(2);
  expect(top.cut_length_mm-top.centerline_mm).toBeCloseTo(4,7);
  expect(clear.formboard.pegs).toHaveLength(2);
  await page.locator(".feature-list").getByRole("button",{name:"top top",exact:true}).click();
  for(const [name,value] of Object.entries({"位移 X mm":46,"位移 Y mm":60,"位移 Z mm":14,"转角 Z °":20})) await label(page,name).fill(String(value));
  const fixed=await commit(4);
  const changed=fixed.formboard.branches.find((b:{route:string})=>b.route==="top");
  expect(changed.centerline_mm).toBeGreaterThan(top.centerline_mm+5);
  expect(changed.to).toEqual(["top","T"]);
  expect(changed.from).toEqual(["hub","C"]);
  expect(fixed.formboard.status).toBe("clear");
  const pending=page.waitForEvent("download");
  await button(page,"下载等长钉板 DXF").click();
  const content=await readFile((await (await pending).path())!,"utf8");
  expect(content).toContain("R4");
  expect(content).toContain("top/T");
  expect(content.match(/^ARC\r?$/gm)?.length).toBeGreaterThan(0);
  expect((await data(request,path+"/revisions/2")).measurements.harness_circuits.power.formboard).toEqual(bad.formboard);
});

test("E86B real conversation untangles the board without altering its 3D wire lengths",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {project,id,path}=await harnessAssembly(request,true);
  const initial=await data(request,path+"/revisions/1");
  await open(page,project.id,"装配");
  await label(page,"打开装配").selectOption(id);
  await page.locator(".feature-list").getByRole("button",{name:"hub hub",exact:true}).click();
  await button(page,"设计对话").click();
  async function say(message:string,n:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(message);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:120_000});
    return data(request,path+"/revisions/"+n);
  }
  const clear=await say("请修改本装配的供电回路 power 钉板，保持所有三维路线和针脚，把板上 main 分支朝向调到 120°，校核重叠并保存。",2);
  expect(clear.measurements.harness_circuits.power.formboard.status).toBe("clear");
  await expect(designTurns(page).last().getByRole("region",{name:"线束钉板"})).toContainText("钉板净距通过");
  const cross=await say("把刚才那条分支的板上朝向改回 0°，其余保持，保存并看它和入线是否重叠。",3);
  expect(cross.document.routes).toEqual(initial.document.routes);
  expect(cross.measurements.harness_circuits.power.cut_length_mm).toBeCloseTo(initial.measurements.harness_circuits.power.cut_length_mm);
  expect(cross.measurements.harness_circuits.power.formboard.status).toBe("overlap");
});

function quarterMold() {
  const marks=[[0,0,0],[32,0,0],[0,44,0]];
  return {features:[...marks.map((position,i)=>({id:"target"+(i+1),kind:"datum_point",position})),
    {id:"rail",kind:"curve",points:[[20,0,0],[20,0,30]]},
    {id:"skin",kind:"surface_revolve",curve:"rail",angle:90}],outputs:["skin"]};
}

test("E85 releases three curved plies, registers the fixture, and detects outdated shop-floor contours",async({page,request})=>{
  test.setTimeout(210_000);
  const {project,root}=await seed(request,"E85 三层铺贴",quarterMold());
  await open(page,project.id,"零件");
  await button(page,"线框与曲面").click();
  await label(page,"线框或曲面命令").selectOption("composite_laminate");
  await label(page,"铺层支撑面").selectOption("skin");
  await button(page,"给铺层区 1添加一层").click();
  await button(page,"给铺层区 1添加一层").click();
  for(const [index,angle,coverage] of [[2,45,[.15,.9,.1,.9]],[3,90,[.35,.7,.3,.7]]] as const) {
    const prefix="铺层区 1 第 "+index+" 层";
    await label(page,prefix+" 铺设角 °").fill(String(angle));
    await label(page,prefix+" 局部覆盖").check();
    for(const [i,axis] of ["U 下界","U 上界","V 下界","V 上界"].entries())
      await label(page,prefix+" 覆盖 "+axis).fill(String(coverage[i]));
  }
  await label(page,"设置铺贴工装").check();
  await label(page,"工装编号").fill("bench");
  const xyz=[[100,20,10],[100,52,10],[56,20,10]];
  for(const [i,p] of xyz.entries()) {
    await page.getByRole("combobox",{name:"靶标 "+(i+1)+" 名义来源",exact:true}).selectOption("target"+(i+1));
    for(const [j,axis] of ["X","Y","Z"].entries()) await label(page,"靶标 "+(i+1)+" 实测 "+axis+" mm").fill(String(p[j]));
  }
  await button(page,"应用曲面命令").click();
  const saved=await save(page,project.id,2), id=saved.document.outputs[0];
  const bench=page.getByRole("region",{name:"铺贴工装与交付"});
  await bench.getByRole("button",{name:"查看第 2 步投影"}).click();
  await expect(page.locator(".viewport-marks")).toContainText("zone1 / ply2");
  async function download(name:string) {
    const pending=page.waitForEvent("download");
    await button(page,name).click();
    return readFile((await (await pending).path())!);
  }
  const old=await download("下载投影数据 JSON");
  const manifest=JSON.parse(old.toString());
  expect(manifest.revision).toBe(2);
  expect(manifest.pieces.map((p:{angle_deg:number})=>p.angle_deg)).toEqual([0,45,90]);
  for(const [i,p] of manifest.pieces.entries())
    for(const [x,y] of p.outline_mm) expect(Math.hypot(y-20,100-x)).toBeCloseTo(20+.25*i,5);
  const pdf=await download("下载铺贴手册 PDF");
  expect(pdf.subarray(0,5).toString()).toBe("%PDF-");
  const dxf=await download("下载三维投影 DXF");
  expect(dxf.toString().match(/^POLYLINE\r?$/gm)).toHaveLength(3);
  await label(page,"核对车间投影数据").setInputFiles({name:"shop.json",mimeType:"application/json",buffer:old});
  await expect(bench.getByRole("status")).toContainText("当前有效");
  await button(page,"编辑曲面特征").click();
  for(const [i,p] of xyz.entries()) await label(page,"靶标 "+(i+1)+" 实测 X mm").fill(String(p[0]+5));
  await label(page,"铺层区 1 第 2 层 覆盖 U 下界").fill(".25");
  await button(page,"应用曲面命令").click();
  await save(page,project.id,3);
  await label(page,"核对车间投影数据").setInputFiles({name:"shop.json",mimeType:"application/json",buffer:old});
  await expect(bench.getByRole("status")).toContainText("文件已过期");
  await expect(bench.getByRole("status")).toContainText("工装配准已改变 · 改动裁片 zone1/ply2");
  const latest=JSON.parse((await download("下载投影数据 JSON")).toString());
  expect(latest.pieces[0].piece_sha256).toBe(manifest.pieces[0].piece_sha256);
  expect(latest.pieces[1].piece_sha256).not.toBe(manifest.pieces[1].piece_sha256);
  expect(latest.pieces[2].piece_sha256).toBe(manifest.pieces[2].piece_sha256);
  expect(await data(request,root+"/revisions/2/laminates/"+id+"/placement/placement.json")).toEqual(manifest);
});

test("E85B real conversation relocates the layup tool and edits only the named ply",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const measurements=[[100,20,10],[100,52,10],[56,20,10]];
  const plies=[0,45,90].map((angle,i)=>({id:"L"+(i+1),material:"CFRP",angle,thickness:.25,density_kg_m3:1550,
    coverage:[[0,1,0,1],[.15,.9,.1,.9],[.35,.7,.3,.7]][i]}));
  const {project,root}=await seed(request,"E85 铺贴对话",{features:[...quarterMold().features,
    {id:"cover",kind:"composite_laminate",surface:"skin",zones:[{id:"panel",bounds:[0,1,0,1],plies}],
      placement:{tool:"bench",targets:measurements.map((measured_mm,i)=>({id:"T"+(i+1),nominal:{kind:"datum_point",source:"target"+(i+1)},measured_mm}))}}],
    outputs:["cover"]});
  await open(page,project.id,"零件");
  await button(page,"设计对话").click();
  async function say(s:string,revision:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(s);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+revision,{timeout:120_000});
    return (await data(request,root+"/revisions/"+revision)).measurements.laminates.cover.placement;
  }
  const old=(await data(request,root+"/revisions/1")).measurements.laminates.cover.placement;
  const placed=await say("将当前铺层工装 bench 的三个靶标实测 X 坐标统一加 5 mm，保留模型基准与裁片，重新配准后保存。",2);
  expect(placed.registration.translation_mm[0]).toBeCloseTo(old.registration.translation_mm[0]+5);
  expect(placed.pieces.map((p:{piece_sha256:string})=>p.piece_sha256)).toEqual(old.pieces.map((p:{piece_sha256:string})=>p.piece_sha256));
  const next=await say("保持刚才的工装位置，只把第二层裁片的 U 覆盖下界从 0.15 改为 0.25；保存。",3);
  expect(next.registration).toEqual(placed.registration);
  for(const i of [0,2]) expect(next.pieces[i]).toEqual(placed.pieces[i]);
  expect(next.pieces[1].piece_sha256).not.toBe(placed.pieces[1].piece_sha256);
  await expect(designTurns(page).last().getByRole("region",{name:"铺贴工装与交付"})).toContainText("panel / L2");
});

function ribbedHousing() {
  return {features:[...plate(40,26,12).features,{id:"housing",kind:"shell",body:"solid",opening:"-Z",thickness:2},
    {id:"web",kind:"rib",body:"housing",plane:"XY",offset:6,points:[[-12,0],[12,0]],thickness:4,height:4}],outputs:["web"]};
}

test("E84 machines a ribbed housing mold, locates a cooling interference and reissues the mold bill of materials",async({page,request})=>{
  test.setTimeout(240_000);
  const housing=ribbedHousing();
  const {project,root}=await seed(request,"E84 壳体模架",{features:housing.features.slice(0,-1),outputs:["housing"]});
  await open(page,project.id,"零件");
  async function editFields(values:Record<string,number|string>) {
    for(const [name,value] of Object.entries(values)) await label(page,name).fill(String(value));
  }
  await button(page,"更多特征").click();
  await label(page,"特征类型").selectOption("rib");
  await label(page,"筋基准").selectOption("plane");
  await editFields({"基准偏移 mm":6,"端点 1 X mm":-12,"端点 2 X mm":12,"筋厚 mm":4,"筋高 mm":4});
  await button(page,"应用特征").click();
  await save(page,project.id,2);
  await button(page,"更多特征").click();
  await label(page,"特征类型").selectOption("mold_tooling");
  await editFields({"分型面坐标 mm":11,"模具毛坯余量 mm":6,"开模行程 mm":18});
  await label(page,"配置双板模架").check();
  await button(page,"添加顶针").click();
  await editFields({"顶针 1 件号":"left","顶针 1 中心 X mm":-6,"顶针 1 中心 Y mm":5,"顶针 1 直径 mm":3,
    "顶针 2 件号":"rib","顶针 2 中心 X mm":6,"顶针 2 中心 Y mm":0,"顶针 2 直径 mm":2});
  await button(page,"添加冷却水路").click();
  await button(page,"插入水路站点").click();
  await editFields({"水路 1 编号":"supply","水路 1 站点 1 X mm":-26,"水路 1 站点 1 Y mm":-8,"水路 1 站点 1 Z mm":-3,
    "水路 1 站点 2 X mm":8,"水路 1 站点 2 Y mm":-8,"水路 1 站点 2 Z mm":-3,
    "水路 1 站点 3 X mm":8,"水路 1 站点 3 Y mm":-19,"水路 1 站点 3 Z mm":-3});
  await label(page,"配置浇注通路").check();
  await editFields({"主浇道入口 X mm":-8,"主浇道入口 Y mm":-4,"浇口位置 X mm":0,"浇口位置 Y mm":-4});
  await button(page,"应用特征").click();
  const first=await save(page,project.id,3),id=first.document.outputs[0];
  const report=first.measurements.molds[id].equipment;
  expect(first.measurements.solid_count).toBe(13);
  expect(report.status).toBe("clear");
  expect([report.ejectors.pin_left.wall_mm,report.ejectors.pin_rib.wall_mm]).toEqual([2,6]);
  expect(report.circuits.water_supply.pin_checks[0].axis_distance_mm).toBeCloseTo(13);
  expect(report.circuits.water_supply.pin_checks[0].steel_web_mm).toBeCloseTo(9.95);
  expect(report.circuits.water_supply.connected && report.feed.connected).toBe(true);
  expect(report.min_opened_cavity_gap_mm).toBeGreaterThan(10);
  async function shift(y:number,revision:number) {
    await page.locator(".feature-list button").filter({has:page.getByText(id,{exact:true})}).click();
    await button(page,"编辑特征").click();
    await editFields({"水路 1 站点 1 Y mm":y,"水路 1 站点 2 Y mm":y});
    await button(page,"应用特征").click();
    return save(page,project.id,revision);
  }
  const bad=await shift(5,4);
  expect(bad.measurements.molds[id].equipment.status).toBe("conflict");
  await button(page,"定位 pin_left / water_supply").click();
  await expect(page.locator(".viewport-marks")).toContainText("pin_left / water_supply");
  await button(page,"工程图").click();
  await label(page,"新图纸名称").fill("模具总图");
  await button(page,"新建图纸").click();
  await label(page,"图纸源模型").selectOption("part:"+project.id);
  await label(page,"模架明细表").check();
  const target=root+"/drawings/"+await label(page,"打开图纸").inputValue();
  async function release(revision:number) {
    await button(page,"保存图纸修订").click();
    await expect(page.getByText("已保存 · 图纸修订 "+revision,{exact:true})).toBeVisible({timeout:40_000});
    return data(request,target+"/revisions/"+revision+"/sheet");
  }
  const a=await release(1);
  expect(a.tooling_bom).toHaveLength(13);
  expect(a.tooling_bom.every((row:{status:string;revision:number})=>row.status==="conflict" && row.revision===4)).toBe(true);
  await button(page,"零件").click();
  const fixed=await shift(-8,5);
  expect(fixed.measurements.molds[id].equipment).toEqual(report);
  await button(page,"工程图").click();
  await label(page,"打开图纸").selectOption(target.split("/").at(-1)!);
  await button(page,"采用图纸来源新修订").click();
  const b=await release(2);
  expect(b.tooling_bom.map((row:{id:string})=>row.id)).toEqual(report.bom.map((row:{id:string})=>row.id));
  expect(b.tooling_bom.every((row:{status:string;revision:number})=>row.status==="clear" && row.revision===5)).toBe(true);
  expect((await data(request,target+"/revisions/1/sheet")).tooling_bom).toEqual(a.tooling_bom);
  const download=page.waitForEvent("download");
  await button(page,"下载图纸").click();
  expect((await readFile((await (await download).path())!)).subarray(0,5).toString()).toBe("%PDF-");
});

test("E84B real conversation moves the interfering mold passage and preserves the other mold components",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const tool={id:"tool",kind:"mold_tooling",body:"web",stock_margin:6,parting_offset:11,opening_mm:18,
    equipment:{series:"M80-63",ejectors:[{id:"left",center:[-6,5],diameter_mm:3},{id:"rib",center:[6,0],diameter_mm:2}],
      circuits:[{id:"supply",half:"core",diameter_mm:3,points:[[-26,-8,-3],[8,-8,-3],[8,-19,-3]]}]}};
  const {project,root}=await seed(request,"E84 模架对话",{features:[...ribbedHousing().features,tool],outputs:["tool"]});
  await open(page,project.id,"零件");
  await button(page,"设计对话").click();
  async function message(s:string,n:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(s);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:120_000});
    return data(request,root+"/revisions/"+n);
  }
  const original=await data(request,root+"/revisions/1");
  const bad=await message("把当前模架供水回路 supply 的第一、二个站点 Y 改为 5 mm，末站保持，保存并测量它和顶针的干涉。",2);
  expect(bad.measurements.molds.tool.equipment.issues.some((issue:{first:string;second:string})=>issue.first==="pin_left" && issue.second==="water_supply")).toBe(true);
  await expect(designTurns(page).last().getByRole("region",{name:"模架校核"})).toContainText("模架有冲突");
  const fixed=await message("把刚才和顶针干涉的这段水路退回原来的 Y = -8 mm，保持另一端、顶针和模架规格，重新校核并保存。",3);
  expect(fixed.document.features).toEqual(original.document.features);
  await expect(designTurns(page).last().getByRole("region",{name:"模架校核"})).toContainText("模架校核通过");
});

test("E65E divides stock along a nonplanar parting surface and exports the two native halves", async ({ page, request }) => {
  test.setTimeout(150_000);
  const { project, root } = await seed(request, "E65E 自由曲面分型", {
    features: [...plate().features, moldPartingNet("tooShort", 11), moldPartingNet("parting", 15)], outputs: ["solid"],
  });
  await open(page, project.id, "零件");
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("mold_tooling");
  await label(page, "待制模零件").selectOption("solid");
  await label(page, "分型几何").selectOption("tooShort");
  await label(page, "开模行程 mm").fill("8");
  await label(page, "开模样点数").fill("3");
  await button(page, "应用特征").click();
  await button(page, "保存修订").click();
  await expect(page.getByRole("alert").filter({ hasText: "未将毛坯切分" })).toBeVisible({ timeout: 25_000 });
  expect((await data(request, root + "/revisions")).map((record: { revision: number }) => record.revision)).toEqual([1]);
  await button(page, "编辑特征").click();
  await label(page, "分型几何").selectOption("parting");
  await button(page, "应用特征").click();
  const saved = await save(page, project.id, 2);
  expect(saved.document.outputs).toHaveLength(1);
  const report = saved.measurements.molds[saved.document.outputs[0]];
  const arc = 20 * Math.sqrt(1 + 0.08**2) + Math.asinh(0.08) / 0.004;
  expect(report).toMatchObject({ parting_surface: "parting", parting_loops: 1, parting_faces: 1, maximum_overlap_mm3: 0 });
  expect(report.parting_area_mm2).toBeCloseTo(20 * arc, 5);
  expect(report.parting_length_mm).toBeCloseTo(2 * arc + 40, 5);
  expect(report.core_volume_mm3 + report.cavity_volume_mm3).toBeCloseTo(48 * 28 * 14 - 40 * 20 * 6, 5);
  await expect(page.getByRole("region", { name: "模具分型结果" })).toContainText("parting · 1 面");
  await button(page, "定位分型线").click();
  await expect(page.locator(".viewport-marks")).toContainText("分型线");
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const download = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 2 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await download).path())!)).toString();
  expect(step.match(/MANIFOLD_SOLID_BREP\(/g)).toHaveLength(2);
  expect(step).toContain("B_SPLINE_SURFACE_WITH_KNOTS");
});

test("E65F finds a collision between three opening samples and certifies the corrected freeform mold sequence", async ({ page, request }) => {
  test.setTimeout(170_000);
  const { project, root } = await seed(request, "E65F 双滑块自由曲面分型", {
    features: [...plate().features, moldPartingNet("parting", 15)], outputs: ["solid"],
  });
  await open(page, project.id, "零件");
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("mold_tooling");
  await label(page, "待制模零件").selectOption("solid");
  await label(page, "分型几何").selectOption("parting");
  await label(page, "开模行程 mm").fill("8");
  await label(page, "开模样点数").fill("3");
  for (const [index, side, values] of [[1, "+X", [10, 10.5, 1.5, 14, 3, 0.5, 18]], [2, "-Y", [-23, -14, -4, 3.5, 3, 14, 8]]] as const) {
    await button(page, "添加侧抽芯").click();
    await label(page, `侧抽芯 ${index} 退出方向`).selectOption(side);
    for (const [i, field] of ["选区起点 X", "选区起点 Y", "选区起点 Z", "选区尺寸 X", "选区尺寸 Y", "选区尺寸 Z", "退出行程"].entries()) {
      await label(page, `侧抽芯 ${index} ${field} mm`).fill(String(values[i]));
    }
  }
  await page.getByRole("checkbox", { name: "侧抽芯 1 设置斜退向量" }).check();
  await label(page, "侧抽芯 1 斜退向量 Z").fill("0.02");
  await page.getByText("开模顺序与互锁", { exact: true }).click();
  await page.getByRole("checkbox", { name: "检查整个开模行程", exact: true }).check();
  await button(page, "编辑开模顺序").click();
  await button(page, "添加阶段 1 联动部件").click();
  await button(page, "添加阶段 1 联动部件").click();
  await button(page, "移除阶段 3").click();
  await button(page, "移除阶段 2").click();
  await button(page, "应用特征").click();
  const original = await save(page, project.id, 2);
  const id = original.document.outputs[0];
  const bad = original.measurements.molds[id];
  expect(bad.side_pulls[0].direction[2]).toBeCloseTo(0.02 / Math.hypot(1, 0.02), 8);
  expect(bad.maximum_overlap_mm3).toBeCloseTo(0, 6);
  expect(bad.opening_program.status).toBe("interference");
  const unsafe = bad.opening_program.stages[0];
  expect(unsafe.co_moves.map((move: { component: string }) => move.component)).toEqual(["slide2", "halves"]);
  const interval = unsafe.continuous.intervals.find(({ moving, obstacle }: { moving: string; obstacle: string }) =>
    moving === "slide1" && obstacle === "core");
  expect(interval.progress[0]).toBe(0);
  expect(interval.progress[1]).toBeGreaterThan(0);
  expect(interval.progress[1]).toBeLessThan(0.002);
  expect(interval.witness.overlap_mm3).toBeGreaterThan(0);
  const program = page.getByRole("region", { name: "开模程序" });
  await expect(program).toContainText("干涉区间");
  await program.getByRole("button", { name: "定位区间内干涉", exact: true }).click();
  await expect(page.locator(".viewport-marks")).toContainText("开模干涉");
  await button(page, "编辑特征").click();
  await button(page, "移除联动部件 2").click();
  await button(page, "添加开模阶段").click();
  await button(page, "应用特征").click();
  const repaired = await save(page, project.id, 3);
  const report = repaired.measurements.molds[id];
  expect(report.opening_program.status).toBe("continuous_clear");
  expect(report.opening_program.stages).toHaveLength(2);
  expect(report.opening_program.stages.every((item: { continuous: { intervals: unknown[] } }) => item.continuous.intervals.length === 0)).toBe(true);
  expect((await data(request, root + "/revisions/2")).measurements.molds[id].opening_program).toEqual(bad.opening_program);
  await expect(program.getByText(/全程无干涉/)).toHaveCount(2);
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const pending = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 3 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await pending).path())!)).toString();
  expect(step.match(/MANIFOLD_SOLID_BREP\(/g)).toHaveLength(4);
});

test("E65B removes a side-hole undercut by retracting a real mold insert before opening", async ({ page, request }) => {
  const { project } = await seed(request, "E65B 带侧孔的模具", { features: [...plate(40, 20, 10).features,
    { id: "sideHole", kind: "sketch", plane: "YZ", offset: 20, profiles: [{ kind: "circle", diameter: 4, center: [0, 6] }] },
    { id: "part", kind: "pocket", body: "solid", sketch: "sideHole", depth: 8 }], outputs: ["part"] });
  await open(page, project.id, "零件");
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("mold_tooling");
  await label(page, "待制模零件").selectOption("part");
  await label(page, "开模行程 mm").fill("8");
  await label(page, "开模样点数").fill("9");
  await button(page, "应用特征").click();
  const blocked = await save(page, project.id, 2);
  const id = blocked.document.outputs[0];
  expect(blocked.measurements.molds[id].maximum_overlap_mm3).toBeGreaterThan(60);
  await page.locator(".feature-list button").filter({ has: page.getByText(id, { exact: true }) }).click();
  await button(page, "编辑特征").click();
  await button(page, "添加侧抽芯").click();
  for (const [name, value] of [["选区起点 X", "11"], ["选区起点 Y", "-4"], ["选区起点 Z", "2"],
    ["选区尺寸 X", "19"], ["选区尺寸 Y", "8"], ["选区尺寸 Z", "8"], ["退出行程", "12"]]) {
    await label(page, `侧抽芯 1 ${name} mm`).fill(value);
  }
  await button(page, "应用特征").click();
  const cleared = await save(page, project.id, 3);
  const report = cleared.measurements.molds[id], pull = report.side_pulls[0];
  expect(cleared.measurements.solid_count).toBe(3);
  expect(pull).toMatchObject({ side: "+X", stroke_mm: 12, maximum_overlap_mm3: 0 });
  expect(pull.volume_mm3).toBeCloseTo(4 * 8 * 8 + 32 * Math.PI, 6);
  expect(report.core_volume_mm3 + report.cavity_volume_mm3 + pull.volume_mm3 + report.product_volume_mm3).toBeCloseTo(48 * 28 * 18, 6);
  expect(report.maximum_overlap_mm3).toBe(0);
  await page.getByText("侧抽芯 1 · +X · 12 mm", { exact: true }).click();
  await button(page, "定位侧抽芯 1").click();
  await expect(page.locator(".viewport-marks")).toContainText("侧抽芯 1");
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const artifact = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 3 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await artifact).path())!)).toString();
  expect(step.match(/MANIFOLD_SOLID_BREP/g)).toHaveLength(3);

  await button(page, "编辑特征").click();
  await label(page, "侧抽芯 1 退出行程 mm").fill("1");
  await button(page, "应用特征").click();
  const short = await save(page, project.id, 4);
  expect(short.measurements.molds[id].maximum_overlap_mm3).toBeGreaterThan(0);
});

test("E65C moves a tilted slide in stages, blocks the wrong order and verifies the stroke by native collision checks", async ({ page, request }) => {
  test.setTimeout(230_000);
  const { project } = await seed(request, "E65C 斜向抽芯与互锁", { features: [...plate(40, 20, 10).features,
    { id: "bore", kind: "sketch", plane: "YZ", offset: 20, profiles: [{ kind: "circle", diameter: 4, center: [0, 6] }] },
    { id: "part", kind: "pocket", body: "solid", sketch: "bore", depth: 8 },
    { id: "tilted", kind: "transform", source: "part", axis: "Y", angle: 12, translation: [0, 0, 0] },
  ], outputs: ["tilted"] });
  const angle = Math.PI / 15, c = Math.cos(angle), s = Math.sin(angle);
  await open(page, project.id, "零件");
  await button(page, "更多特征").click();
  await label(page, "特征类型").selectOption("mold_tooling");
  await label(page, "待制模零件").selectOption("tilted");
  await page.getByRole("checkbox", { name: "使用斜向开模" }).check();
  for (const [name, value] of [["开模向量 X", s], ["开模向量 Z", c], ["分型面坐标 mm", 3],
    ["开模行程 mm", 8], ["开模样点数", 5]] as const) await label(page, name).fill(String(value));
  await button(page, "添加侧抽芯").click();
  await page.getByRole("checkbox", { name: "侧抽芯 1 设置斜退向量" }).check();
  for (const [name, value] of [["斜退向量 X", c], ["斜退向量 Z", -s], ["选区起点 X mm", 11], ["选区起点 Y mm", -4],
    ["选区起点 Z mm", 1.55], ["选区尺寸 X mm", 20], ["选区尺寸 Y mm", 8], ["选区尺寸 Z mm", 4.6], ["退出行程 mm", 12]] as const) {
    await label(page, "侧抽芯 1 " + name).fill(String(value));
  }
  await page.getByText("开模顺序与互锁", { exact: true }).click();
  await button(page, "编辑开模顺序").click();
  await button(page, "上移阶段 2").click();
  await button(page, "应用特征").click();
  const first = await save(page, project.id, 2);
  const id = first.document.outputs[0];
  const program = (saved: typeof first) => saved.measurements.molds[id].opening_program;
  expect(program(first).status).toBe("interference");
  expect(program(first).stages[0].worst).toMatchObject({ moving: "cavity", obstacle: "slide1", travel_mm: 2 });
  expect(program(first).stages[0].worst.overlap_mm3).toBeCloseTo(32.5554189951, 5);
  await page.getByRole("button", { name: /^定位阶段 1 干涉/ }).click();
  await expect(page.locator(".viewport-marks")).toContainText("开模干涉 阶段 1");

  await button(page, "编辑特征").click();
  await button(page, "添加开模互锁").click();
  await label(page, "互锁 1 最小行程 mm").fill("12");
  await button(page, "应用特征").click();
  const blocked = await save(page, project.id, 3);
  expect(program(blocked)).toMatchObject({ status: "blocked", positions_mm: { slide1: 0, halves: 0 },
    stages: [{ component: "halves", status: "blocked", blocking: [{ component: "slide1", actual_mm: 0, minimum_mm: 12 }] }] });
  await expect(page.getByRole("region", { name: "开模程序" })).toContainText("已被互锁阻止");

  await button(page, "编辑特征").click();
  await button(page, "上移阶段 2").click();
  await button(page, "应用特征").click();
  const short = await save(page, project.id, 4);
  expect(program(short).status).toBe("interference");
  expect(program(short).stages[1].worst.overlap_mm3).toBeCloseTo(4.5300544274, 5);

  await button(page, "编辑特征").click();
  for (const name of ["侧抽芯 1 退出行程 mm", "阶段 1 目标行程 mm", "互锁 1 最小行程 mm"]) {
    await label(page, name).fill("20");
  }
  await button(page, "应用特征").click();
  const cleared = await save(page, project.id, 5);
  const report = cleared.measurements.molds[id];
  expect(program(cleared)).toMatchObject({ status: "sampled_clear", positions_mm: { slide1: 20, halves: 8 } });
  expect(report.maximum_overlap_mm3).toBe(0);
  expect(report.parting_area_mm2).toBeCloseTo(800, 6);
  expect(report.parting_length_mm).toBeCloseTo(120, 6);
  expect(report.product_volume_mm3).toBeCloseTo(8000 - 32 * Math.PI, 5);
  expect(report.core_volume_mm3 + report.cavity_volume_mm3 + report.side_pulls[0].volume_mm3 + report.product_volume_mm3)
    .toBeCloseTo((40 * c + 10 * s + 8) * 28 * (40 * s + 10 * c + 8), 5);
  await label(page, "导出格式").selectOption("step");
  await button(page, "导出当前修订 STEP").click();
  const artifact = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 5 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await artifact).path())!)).toString();
  expect(step.match(/MANIFOLD_SOLID_BREP/g)).toHaveLength(3);
});

test("E66A verifies stock, drilling and fixture clearance before releasing revision-bound NC", async ({ page, request }) => {
  const raw = plate();
  const { project, root } = await seed(request, "E66A 台板加工", { features: [
    ...raw.features, { id: "finished", kind: "holes", body: "solid", diameter: 4, centers: [[-10, 0], [10, 0]] },
  ], outputs: ["finished"] });
  await open(page, project.id, "零件");
  await page.getByText("加工与刀路验证", { exact: true }).click();
  await button(page, "新建加工方案").click();
  await label(page, "成品输出").selectOption("finished");
  await label(page, "钻孔工序 1 孔 1 X mm").fill("-10");
  await button(page, "给钻孔工序 1添加孔位").click();
  await label(page, "钻孔工序 1 孔 2 X mm").fill("10");
  await button(page, "应用加工方案").click();
  const first = await save(page, project.id, 2);
  const report = first.measurements.machining.cam1;
  expect(report).toMatchObject({ postprocessor: "linuxcnc-drill-v1", verified: true, residual_mm3: 0, overcut_mm3: 0 });
  expect(report.removed_mm3).toBeCloseTo(48 * Math.PI, 6);
  expect(report.operations[0].positions_mm).toEqual([[10, 10, -6.5], [30, 10, -6.5]]);
  await button(page, "显示钻孔刀路").click();
  await expect(label(page, "CAD 三维视口")).toHaveAttribute("aria-busy", "false");
  const pending = page.waitForEvent("download");
  await button(page, "下载 cam1 NC").click();
  const file = await pending;
  expect(file.suggestedFilename()).toBe("cam1-r2.nc");
  const nc = (await readFile((await file.path())!)).toString();
  expect(nc).toContain("G21 G17 G90 G94 G54 G40 G49 G80");
  expect(nc).toContain("G0 X10 Y10\nG1 Z-6.5 F180\nG0 Z6\nG0 X30 Y10");
  expect(nc).toContain(project.id + " revision 2 plan cam1");
  await button(page, "编辑 cam1").click();
  await button(page, "添加夹具").click();
  await label(page, "夹具 1 起点 X mm").fill("-12");
  await label(page, "夹具 1 起点 Y mm").fill("-2");
  await button(page, "应用加工方案").click();
  const failed = await save(page, project.id, 3);
  expect(failed.measurements.machining.cam1).toMatchObject({ verified: false, issues: [{ fixture: 1 }] });
  await expect(button(page, "下载 cam1 NC")).toHaveCount(0);
  const denied = await request.get(root + "/revisions/3/machining/cam1.nc", {
    headers: { Authorization: "Bearer " + requireTestDeployment() },
  });
  expect(denied.status()).toBe(409);
});

test("E66B verifies two milling levels and rejects a toolpath outside the configured G54 travel", async ({ page, request }) => {
  const features: object[] = [...plate().features];
  let body = "solid";
  const profiles = { middle: { kind: "rectangle", width: 20, height: 4 },
    leftArc: { kind: "circle", diameter: 4, center: [-10, 0] }, rightArc: { kind: "circle", diameter: 4, center: [10, 0] } };
  for (const [id, profile] of Object.entries(profiles)) {
    const output = "cut" + id;
    features.push({ id, kind: "sketch", offset: 6, profiles: [profile] },
      { id: output, kind: "pocket", body, sketch: id, depth: 2 });
    body = output;
  }
  const { project, root } = await seed(request, "E66B 铣削圆头槽", { features, outputs: [body] });
  await open(page, project.id, "零件");
  await page.getByText("加工与刀路验证", { exact: true }).click();
  await button(page, "新建加工方案").click();
  await button(page, "添加铣削工序").click();
  await button(page, "移除钻孔工序 1").click();
  await label(page, "铣削工序 1 步深 mm").fill("1");
  await page.getByRole("checkbox", { name: "检查 G54 行程" }).check();
  await label(page, "G54 行程 尺寸 X mm").fill("39");
  await button(page, "应用加工方案").click();
  const failed = await save(page, project.id, 2);
  const region = page.getByRole("region", { name: "加工方案 cam1" });
  await expect(region).toContainText("刀尖越过 G54 设置的行程范围");
  expect(failed.measurements.machining.cam1.verified).toBe(false);
  const blocked = await request.get(root + "/revisions/2/machining/cam1.nc", { headers: { Authorization: "Bearer " + requireTestDeployment() } });
  expect(blocked.status()).toBe(409);

  await button(page, "编辑 cam1").click();
  await label(page, "G54 行程 尺寸 X mm").fill("41");
  await button(page, "应用加工方案").click();
  const saved = await save(page, project.id, 3);
  const report = saved.measurements.machining.cam1;
  expect(report).toMatchObject({ verified: true, residual_mm3: 0, overcut_mm3: 0, postprocessor: "linuxcnc-mill-v1",
    operations: [{ kind: "mill", depths_mm: [-1, -2], path_mm: [[10, 10], [30, 10]] }] });
  expect(report.removed_mm3).toBeCloseTo(160 + 8 * Math.PI, 5);
  await button(page, "显示铣削刀路").click();
  const pending = page.waitForEvent("download");
  await button(page, "下载 cam1 NC").click();
  const nc = (await readFile((await (await pending).path())!)).toString();
  expect(nc).toContain("G61\n");
  expect(nc).toContain(`Project ${project.id} revision 3 plan cam1`);
  expect([...nc.matchAll(/^G1 Z(-?\d+) F(\d+)$/gm)].map(match => [Number(match[1]), Number(match[2])])).toEqual([[-1, 120], [-2, 120]]);
  expect(nc.match(/^G1 X30 Y10 F300$/gm)).toHaveLength(2);
});

async function automaticPocketFixture(request: APIRequestContext, name: string) {
  const features = [...plate().features,
    { id: "ring", kind: "sketch", offset: 6, profiles: [{ kind: "circle", diameter: 16 }], openings: [{ kind: "circle", diameter: 4 }] },
    { id: "finished", kind: "pocket", body: "solid", sketch: "ring", depth: 2 },
  ];
  return seed(request, name, { features, outputs: ["finished"] });
}

function checkXyzacProgram(nc: string, report: any) {
  const matches = [...nc.matchAll(/^G1 X(\S+) Y(\S+) Z(\S+) A(\S+) C(\S+) F(\S+)$/gm)];
  const coordinates = matches.map(match => match.slice(1).map(Number));
  expect(coordinates).toHaveLength(report.machine.segments_checked);
  expect(nc).toContain("G61\nG93\n");
  expect(nc).toContain("G92.2\nG97\n");
  expect(nc).toContain("G43 H1\nM0");
  expect(nc).toContain("Setup SHA256 " + report.setup_sha256);
  expect(nc).toContain("(Operation surface1 rough)");
  expect(nc).toContain("(Operation surface1 finish)");
  expect(nc).toContain("(Operation axis1 multi_axis)");
  expect(coordinates.at(-1)?.slice(0, 5)).toEqual([-8, -5, 4, 0, 0]);
  let previous = [-8, -5, 4, 0, 0, 0];
  for (const row of coordinates) {
    expect(row[5]).toBeGreaterThan(0);
    expect(row[5] * Math.max(Math.abs(row[3] - previous[3]), Math.abs(row[4] - previous[4]))).toBeLessThanOrEqual(900.00001);
    for (const fraction of [0, .2, .4, .6, .8, 1]) {
      const [x, y, z, a, c] = row.map((value, i) => previous[i] + (value - previous[i]) * fraction);
      const [A, C] = [a * Math.PI / 180, c * Math.PI / 180];
      const [u, v] = [(x + .5) * Math.cos(C) - (y - 1.25) * Math.sin(C),
        (x + .5) * Math.sin(C) + (y - 1.25) * Math.cos(C) - .4];
      const w = z - 3;
      const joint = [u + .5, v * Math.cos(A) - w * Math.sin(A) - .35, v * Math.sin(A) + w * Math.cos(A) + 8];
      joint.forEach((value, index) => {
        const [low, high] = report.machine.certified_joint_ranges["XYZ"[index]];
        expect(value).toBeGreaterThanOrEqual(low - 1e-7);
        expect(value).toBeLessThanOrEqual(high + 1e-7);
      });
    }
    previous = row;
  }
}

test("E66C machines a curved pocket with an island, verifies XYZAC motion and gates the NC revision", async ({ page, request }) => {
  test.setTimeout(210_000);
  await enter(page);
  const project = await newPart(page, "E66C 曲面有岛 " + randomUUID().slice(0, 8));
  await button(page, "零件").click();
  const step = await readFile(new URL("./fixtures/curved-pocket-island.step", import.meta.url));
  await label(page, "STEP 源文件").setInputFiles({ name: "curved-pocket-island.step", mimeType: "application/octet-stream", buffer: step });
  const imported = await save(page, project, 1);
  expect(imported.measurements.solid_count).toBe(1);
  expect(imported.measurements.volume).toBeCloseTo(980 - 62.54960264715, 5);
  await page.getByText("加工与刀路验证", { exact: true }).click();
  await button(page, "新建五轴加工方案").click();
  const fill = (title: string, value: number) => label(page, title).fill(String(value));
  await fill("安全平面 Z mm", 9);
  await fill("工件零点 X mm", 1);
  await fill("工件零点 Y mm", -2);
  await fill("A 轴下限 °", -35);
  await fill("A 轴上限 °", 35);
  await fill("C 轴下限 °", -60);
  await fill("C 轴上限 °", 60);
  await page.getByText("转台标定与机床零点", { exact: true }).click();
  await fill("转台旋转枢轴 X mm", .5);
  await fill("转台旋转枢轴 Y mm", -.75);
  await fill("转台旋转枢轴 Z mm", 2);
  await fill("G54 机床原点 X mm", 1);
  await fill("G54 机床原点 Y mm", -2);
  await fill("转台 Y 偏置 mm", .4);
  await fill("转台 Z 偏置 mm", 1);
  await button(page, "俯视").click();
  await button(page, "拾取曲面底部").click();
  const viewport = label(page, "CAD 三维视口");
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await viewport.boundingBox())!;
  const fov = Math.tan(19 * Math.PI / 180);
  const distance = Math.hypot(14, 14, 5) / 2 / Math.sin(Math.atan(fov * Math.min(1, width / height))) * 1.15;
  await viewport.click({ position: { x: width / 2 + 2.1 * height / (2 * fov * (distance - .85)), y: height / 2 } });
  const selectedHeight = Number(await label(page, "曲面定位 Z mm").inputValue());
  expect(selectedHeight).toBeGreaterThan(3);
  expect(selectedHeight).toBeLessThan(4);
  await button(page, "添加多轴刀姿工序").click();
  await button(page, "添加刀姿").click();
  const poses = [[2.6, 0, 9, 8, 11], [2.6, 0, 4.1, 10, 14], [2.8, .27, 4.1, 15, 19], [2.8, .27, 9, 11, 13]];
  for (let index = 0; index < poses.length; index++) {
    const id = index + 1;
    const fields = ["X mm", "Y mm", "Z mm", "A °", "C °"];
    for (let i = 0; i < fields.length; i++) await fill("刀姿 " + id + " " + fields[i], poses[index][i]);
    if (index) await page.getByRole("checkbox", { name: "刀姿 " + id + " 切削", exact: true }).check();
  }
  await button(page, "应用加工方案").click();
  const verified = await save(page, project, 2);
  const report = verified.measurements.machining.cam1;
  expect(report).toMatchObject({ postprocessor: "linuxcnc-xyzac-v1", verified: true, overcut_mm3: 0 });
  expect(report.operations.filter((row: any) => row.phase === "rough")).toHaveLength(44);
  expect(report.operations.filter((row: any) => row.phase === "finish")).toHaveLength(32);
  expect(report.machine.certified_joint_ranges).toMatchObject({ A: [0, 15], C: [0, 19] });
  expect(report.machine.holder_clearance_mm).toBeGreaterThan(1);
  expect(report.target_removal_mm3).toBeCloseTo(62.54960264715, 5);
  expect(Math.abs(report.removed_mm3 - 56.004)).toBeLessThan(.45);
  expect(Math.abs(report.residual_mm3 - 6.54560264715)).toBeLessThan(.45);
  expect(Math.abs(report.simulation[0].removed_mm3 - report.simulation[1].removed_mm3)).toBeLessThan(.8);
  await button(page, "显示铣削刀路").click();
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  const pending = page.waitForEvent("download");
  await button(page, "下载 cam1 NC").click();
  const download = await pending;
  expect(download.suggestedFilename()).toBe("cam1-r2.nc");
  const nc = (await readFile((await download.path())!)).toString();
  expect(nc).toContain("Project " + project + " revision 2 plan cam1");
  checkXyzacProgram(nc, report);

  const api = "/api/projects/" + project + "/revisions/";
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const edit = () => button(page, "编辑 cam1").click();
  const apply = () => button(page, "应用加工方案").click();
  await edit();
  await fill("A 轴上限 °", 12);
  await apply();
  const rangeLimit = (await save(page, project, 3)).measurements.machining.cam1;
  expect(rangeLimit.issues).toMatchObject([{ code: "rotary_limit", axis: "A", operation: "axis1" }]);
  await expect(button(page, "下载 cam1 NC")).toHaveCount(0);
  expect((await request.get(api + "3/machining/cam1.nc", { headers })).status()).toBe(409);

  await edit();
  await fill("A 轴上限 °", 35);
  await fill("T1 刀尖至刀柄 mm", 1.1);
  await apply();
  const collision = (await save(page, project, 4)).measurements.machining.cam1;
  expect(collision.issues).toMatchObject([{ code: "holder", point_mm: [expect.any(Number), expect.any(Number), expect.any(Number)] }]);
  await button(page, "定位刀路问题 1").click();
  await expect(page.locator(".viewport-marks")).toContainText("刀柄触及毛坯包络");
  expect((await request.get(api + "4/machining/cam1.nc", { headers })).status()).toBe(409);

  await edit();
  await fill("T1 刀尖至刀柄 mm", 5);
  await fill("余料和过切体积容差 mm³", .2);
  await fill("刀姿 2 X mm", .3);
  await fill("刀姿 2 Z mm", 3.4);
  await fill("刀姿 3 X mm", .3);
  await fill("刀姿 3 Z mm", 3.4);
  await apply();
  const overcut = (await save(page, project, 5)).measurements.machining.cam1;
  expect(overcut.issues).toEqual(expect.arrayContaining([expect.objectContaining({ code: "overcut_mm3" })]));
  expect((await request.get(api + "5/machining/cam1.nc", { headers })).status()).toBe(409);
  expect(await (await request.get(api + "2/machining/cam1.nc", { headers })).text()).toBe(nc);
});

async function pickPocketFloor(page: Page) {
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const view = label(page, "CAD 三维视口");
  await expect(view).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await view.boundingBox())!;
  const fov = Math.tan(19 * Math.PI / 180);
  const cameraDistance = Math.hypot(40, 20, 6) / 2 / Math.sin(Math.atan(fov * Math.min(1, width / height))) * 1.15;
  const reference = page.waitForResponse(response => response.url().endsWith("/selection/face"));
  await view.click({ position: { x: width / 2 + 5 * height / (2 * fov * (cameraDistance - 1)), y: height / 2 } });
  expect((await (await reference).json()).reference).toMatchObject({ source: "finished", normal: [0, 0, 1], plane_distance: 4 });
}

test("E66D picks a pocket floor, plans rough and finish arcs around an island, and delivers verified NC", async ({ page, request }) => {
  test.setTimeout(210_000);
  const { project, root } = await automaticPocketFixture(request, "E66D 有岛型腔");
  await open(page, project.id, "零件");
  await pickPocketFloor(page);
  await page.getByText("加工与刀路验证", { exact: true }).click();
  await button(page, "新建加工方案").click();
  await label(page, "T1 直径 mm").fill("2");
  await button(page, "从选中底面添加自动型腔").click();
  await button(page, "移除钻孔工序 1").click();
  await label(page, "自动型腔工序 1 粗加工步距 mm").fill("0.9");
  await page.getByRole("checkbox", { name: "检查 G54 行程" }).check();
  // G54 X max is 26.9. Only the outer finishing pass reaches X=27.
  await label(page, "G54 行程 尺寸 X mm").fill("36.9");
  await button(page, "应用加工方案").click();
  const failed = await save(page, project.id, 2);
  const blocked = failed.measurements.machining.cam1;
  expect(blocked.verified).toBe(false);
  expect(blocked.issues).toHaveLength(1);
  expect(blocked.issues[0].description).toContain("越过 G54");
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  expect((await request.get(root + "/revisions/2/machining/cam1.nc", { headers })).status()).toBe(409);

  await button(page, "编辑 cam1").click();
  await label(page, "G54 行程 尺寸 X mm").fill("37.1");
  await button(page, "应用加工方案").click();
  const saved = await save(page, project.id, 3);
  const report = saved.measurements.machining.cam1;
  expect(report).toMatchObject({ verified: true, postprocessor: "linuxcnc-pocket-v1", residual_mm3: 0, overcut_mm3: 0 });
  expect(report.removed_mm3).toBeCloseTo(120 * Math.PI, 6);
  expect(report.operations.map((operation: { phase: string }) => operation.phase)).toEqual([
    "rough", "rough", "rough", "rough", "finish", "finish",
  ]);
  expect(saved.document.machining_plans[0].operations[0].floor).toMatchObject({ source: "finished", plane_distance: 4 });
  await expect(page.getByRole("region", { name: "加工方案 cam1" })).toContainText("粗加工轮廓 4 · 精加工轮廓 2");
  await button(page, "显示铣削刀路").click();
  const pending = page.waitForEvent("download");
  await button(page, "下载 cam1 NC").click();
  const artifact = await pending;
  expect(artifact.suggestedFilename()).toBe("cam1-r3.nc");
  const nc = (await readFile((await artifact.path())!)).toString();
  expect(nc).toContain(`Project ${project.id} revision 3 plan cam1`);
  expect(nc).toContain("G91.1\nG61\n");
  const [rough, finish] = nc.split("(Pocket finish)\n");
  expect([...rough.matchAll(/^G1 Z(-?[\d.]+) F120$/gm)].map(item => Number(item[1])))
    .toEqual([-1, -1, -1, -1, -2, -2, -2, -2]);
  let previous = [0, 0];
  const radii = [];
  for (const line of finish.split("\n")) {
    const rapid = line.match(/^G0 X(-?[\d.]+) Y(-?[\d.]+)$/);
    if (rapid) previous = rapid.slice(1).map(Number);
    const arc = line.match(/^G[23] X(-?[\d.]+) Y(-?[\d.]+) I(-?[\d.]+) J(-?[\d.]+) F180$/);
    if (arc) {
      const [x, y, i, j] = arc.slice(1).map(Number);
      expect(previous[0] + i).toBeCloseTo(20, 7);
      expect(previous[1] + j).toBeCloseTo(10, 7);
      const radius = Math.hypot(x - 20, y - 10);
      expect(Math.hypot(i, j)).toBeCloseTo(radius, 7);
      radii.push(radius);
      previous = [x, y];
    }
  }
  expect(radii.filter(radius => Math.abs(radius - 3) < 1e-6)).toHaveLength(8);
  expect(radii.filter(radius => Math.abs(radius - 7) < 1e-6)).toHaveLength(8);
  expect(finish.match(/^G1 Z-2 F120$/gm)).toHaveLength(2);
});

test("E66E uses the selected floor in a real design conversation and saves two NC revisions", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(360_000);
  const { project, root } = await automaticPocketFixture(request, "E66E 对话生成型腔刀路");
  await open(page, project.id, "零件");
  await pickPocketFloor(page);
  await button(page, "设计对话").click();
  const turns = designTurns(page);

  async function ask(prompt: string, number: number) {
    await page.getByRole("textbox", { name: "设计要求" }).fill(prompt);
    const offered = page.waitForResponse(item => item.request().method() === "POST" && /\/threads\/[^/]+\/turns$/.test(item.url()));
    await button(page, "发送").click();
    const queued = await (await offered).json();
    const path = `/api/design/threads/${queued.thread_id}`;
    await expect.poll(async () => (await data(request, path)).turns.at(-1).state,
      { timeout: 105_000 }).toMatch(/^(ready|failed)$/);
    const result = (await data(request, path)).turns.at(-1).result;
    expect(result.action, JSON.stringify(result.diagnostic ?? result.message)).toBe("change");
    await expect(turns.last().getByRole("region", { name: "刀路验证 cam1" })).toContainText("刀路验证通过");
    expect(result.measurements.machining.cam1.removed_mm3).toBeCloseTo(120 * Math.PI, 6);
    await expect(turns.last().getByRole("button", { name: "下载 cam1 NC" })).toHaveCount(0);
    const confirm = turns.last().getByRole("button", { name: "确认并保存" });
    await expect(confirm).toBeEnabled({ timeout: 75_000 });
    await confirm.click();
    await expect(turns.last()).toContainText(`已保存 · 修订 ${number}`, { timeout: 50_000 });
    return (await data(request, root + `/revisions/${number}`)).document.machining_plans[0];
  }

  const before = await ask("只为当前成品 finished 新增加工方案 cam1。把这个选中的水平面用作自动型腔底面，保留内岛和成品原始特征。"
    + "毛坯起点 (-20,-10,0) mm，尺寸 (40,20,6) mm，没有夹具。G54 工件零点 (-20,-10,6) mm，安全平面 Z=12 mm。"
    + "使用 T1 平底铣刀，直径 2 mm，从刀尖到刀柄 12 mm，刀柄直径 12 mm，长度 20 mm。"
    + "只生成一个名为 pocket1 的自动型腔粗精加工工序。步深 1 mm，粗加工步距 0.9 mm，侧壁余量 0.2 mm，"
    + "下刀进给 120 mm/min，粗加工进给 300 mm/min，精加工进给 180 mm/min，转速 3600 rpm，余料和过切容差 0.00001 mm³。", 2);
  const after = await ask("在同一个 cam1 加工方案中，只把自动型腔的步深从 1 mm 改成 0.5 mm，保留其余工序、刀具、毛坯和底面引用，重新验证。", 3);
  expect(after).toEqual({ ...before, operations: [{ ...before.operations[0], step_down_mm: 0.5 }] });

  const oldReport = turns.first().getByRole("region", { name: "刀路验证 cam1" });
  const download = page.waitForEvent("download");
  await oldReport.getByRole("button", { name: "下载 cam1 NC" }).click();
  const artifact = await download;
  expect(artifact.suggestedFilename()).toBe("cam1-r2.nc");
  const program = (await readFile((await artifact.path())!)).toString();
  expect(program).toContain("revision 2 plan cam1");
  expect(program.match(/^G1 Z-1 F120$/gm)).toHaveLength(6);
  expect(program).not.toContain("G1 Z-0.5 F120");
  const updated = page.waitForEvent("download");
  await turns.last().getByRole("button", { name: "下载 cam1 NC" }).click();
  const newArtifact = await updated;
  expect(newArtifact.suggestedFilename()).toBe("cam1-r3.nc");
  const newProgram = (await readFile((await newArtifact.path())!)).toString();
  expect(newProgram).toContain("revision 3 plan cam1");
  expect(newProgram.match(/^G1 Z-0.5 F120$/gm)).toHaveLength(6);
});

test("E62A E62B restores editable part, assembly and drawing history and checks updated projections", async ({ page, request }) => {
  test.setTimeout(180_000);
  const project = await data(request, "/api/projects", { name: "E62 自有项目包 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + project.id;
  const part = await data(request, root + "/parts", { id: randomUUID(), name: "参数板" });
  const positions = { a: [-20, -10], b: [20, -10], c: [20, 10], d: [-20, 10] };
  await data(request, "/api/projects/" + part.id + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    parameters: { stock: { value: .125, unit: "inch" }, thickness: { expression: "stock * 2" } },
    features: [
      { kind: "constrained_sketch", id: "outline", points: positions, outline: Object.keys(positions),
        constraints: Object.entries(positions).map(([point, position]) =>
          ({ kind: "fixed", id: "fix_" + point, point, position })) },
      { kind: "extrude", id: "plate", sketch: "outline", distance: { parameter: "thickness" } },
    ], outputs: ["plate"],
  } });
  const assembly = await data(request, root + "/assemblies", { name: "双板总装" });
  const source = { kind: "part", project_id: part.id, revision: 1 };
  await data(request, root + "/assemblies/" + assembly.id + "/revisions", { base_revision: 0, command_id: randomUUID(),
    document: {
      instances: [
        { id: "base", name: "固定板", source, fixed: true },
        { id: "top", name: "上板", source, translation: [5, 0, 7.35], rotation: [0, 0, 30] },
      ],
      mates: [{ id: "spacing", kind: "plane", gap: 1, opposite: true,
        first: { instance: "base", side: "+Z" }, second: { instance: "top", side: "-Z" } }],
    },
  });
  const drawing = await data(request, root + "/drawings", { name: "双板图纸" });
  await data(request, root + "/drawings/" + drawing.id + "/revisions", { base_revision: 0, command_id: randomUUID(),
    document: { title: "双板工装总览", paper: "A3", source: { kind: "assembly", assembly_id: assembly.id, revision: 1 },
      views: [{ id: "front", kind: "front" }, { id: "top", kind: "top" }], include_bom: true },
  });

  await open(page, project.id, "零件");
  await page.getByText("项目包", { exact: true }).click();
  const exported = page.waitForEvent("download");
  await button(page, "下载已保存项目包").click();
  const bytes = await readFile((await (await exported).path())!);
  const imported = page.waitForResponse(response => response.url().endsWith("/api/projects/import-package"));
  await label(page, "VibeCATIA 项目包").setInputFiles({
    name: "plate-fixture.vibecatia", mimeType: "application/zip", buffer: bytes,
  });
  const incoming = await imported;
  expect(incoming.status(), await incoming.text()).toBe(201);
  const restored = await incoming.json();
  expect(restored.id).not.toBe(project.id);
  const restoredRoot = "/api/projects/" + restored.id;
  const restoredPart = (await data(request, restoredRoot + "/parts")).find((row: { name: string }) => row.name === "参数板");
  const restoredAssembly = (await data(request, restoredRoot + "/assemblies"))[0];
  const restoredDrawing = (await data(request, restoredRoot + "/drawings"))[0];
  expect(restoredPart.id).not.toBe(part.id);
  expect(restoredAssembly.id).not.toBe(assembly.id);
  expect(restoredDrawing.id).not.toBe(drawing.id);
  expect(restoredDrawing.name).toBe("双板图纸");
  const partPath = "/api/projects/" + restoredPart.id;
  const assemblyPath = restoredRoot + "/assemblies/" + restoredAssembly.id;
  const drawingPath = restoredRoot + "/drawings/" + restoredDrawing.id;

  // Orthographic dimensions from the union of two analytic rectangles, one rotated by 30 degrees.
  const projectedWidth = 25 + 20 * Math.cos(Math.PI / 6) + 10 * Math.sin(Math.PI / 6);
  const projectedDepth = 2 * (20 * Math.sin(Math.PI / 6) + 10 * Math.cos(Math.PI / 6));
  const checkDrawing = async (revision: number, totalHeight: number) => {
    const sheet = await data(request, drawingPath + "/revisions/" + revision);
    expect(sheet.document).toMatchObject({ title: "双板工装总览", source: { assembly_id: restoredAssembly.id, revision } });
    expect(sheet.measurements.views.map((view: { id: string }) => view.id)).toEqual(["front", "top"]);
    expect(sheet.measurements.views[0].size[0]).toBeCloseTo(projectedWidth, 5);
    expect(sheet.measurements.views[0].size[1]).toBeCloseTo(totalHeight, 5);
    expect(sheet.measurements.views[1].size[1]).toBeCloseTo(projectedDepth, 5);
    expect(sheet.measurements.bom.reduce((sum: number, row: { quantity: number }) => sum + row.quantity, 0)).toBe(2);
  };
  const checkAssembly = async (revision: number, baseThickness: number) => {
    const solved = await data(request, assemblyPath + "/revisions/" + revision);
    expect(solved.document.mates).toMatchObject([{ id: "spacing", kind: "plane", gap: 1 }]);
    expect(solved.document.instances[0]).toMatchObject({ fixed: true, source: { project_id: restoredPart.id, revision } });
    expect(solved.document.instances[1]).toMatchObject({ source: { project_id: restoredPart.id, revision: 1 } });
    const top = solved.measurements.placements.top;
    expect(top.translation[0]).toBeCloseTo(5, 6);
    expect(top.translation[1]).toBeCloseTo(0, 6);
    expect(top.translation[2]).toBeCloseTo(baseThickness + 1, 6);
    expect(top.rotation[2]).toBeCloseTo(30, 6);
  };
  const before = await data(request, partPath + "/revisions/1");
  expect(before.measurements.volume).toBeCloseTo(40 * 20 * 6.35, 4);
  expect(before.measurements.sketches.outline.status).toBe("fully_constrained");
  await checkAssembly(1, 6.35);
  await checkDrawing(1, 13.7);

  await button(page, "打开导入项目").click();
  await label(page, "零件文档").selectOption(restoredPart.id);
  await label(page, "stock 数值").fill("0.25");
  const revised = await save(page, restoredPart.id, 2);
  expect(revised.document.parameters.stock).toEqual({ value: .25, unit: "inch" });
  expect(revised.document.parameters.thickness.expression).toBe("stock * 2");
  expect(revised.measurements.size[2]).toBeCloseTo(12.7, 6);
  expect(revised.measurements.volume).toBeCloseTo(40 * 20 * 12.7, 4);
  await button(page, "装配").click();
  await label(page, "打开装配").selectOption(restoredAssembly.id);
  await button(page, "固定板 base").click();
  await button(page, "采用新来源修订").click();
  await button(page, "保存装配修订").click();
  await expect(page.getByText("已保存 · 装配修订 2", { exact: true })).toBeVisible();
  await checkAssembly(2, 12.7);
  await checkAssembly(1, 6.35);

  await button(page, "工程图").click();
  await label(page, "打开图纸").selectOption(restoredDrawing.id);
  await button(page, "采用图纸来源新修订").click();
  await button(page, "保存图纸修订").click();
  await expect(page.getByText("已保存 · 图纸修订 2", { exact: true })).toBeVisible();
  await checkDrawing(2, 20.05);
  await checkDrawing(1, 13.7);
  const delivery = page.waitForEvent("download");
  await button(page, "下载图纸").click();
  const pdf = await delivery;
  expect((await readFile((await pdf.path())!)).subarray(0, 5).toString()).toBe("%PDF-");

  expect((await data(request, "/api/projects/" + part.id + "/revisions/1")).measurements.volume).toBeCloseTo(5080, 4);
  expect((await data(request, root + "/drawings/" + drawing.id)).current_revision).toBe(1);
});

test("E56 carries a general closed mechanism inspection through a real design conversation", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated deployment configured with a real model.");
  test.setTimeout(210_000);
  const { project, assembly } = await doubleSlider(request);
  await open(page, project.id, "装配");
  await label(page, "打开装配").selectOption(assembly.id);
  await button(page, "设计对话").click();
  await page.getByRole("textbox", { name: "设计要求" }).fill([
    "只检查当前已保存的双滑块机构，不修改装配。做通用多闭环机构求解和干涉检查。",
    "crank 绕原点 (0,0,0) 的 Z 轴，从 0° 驱动到 20°。",
    "两个从动连杆 rodA 和 rodB 各以 crank 为父组件，各绕参考位姿的共用原点 (3,4,0) 的 Z 轴旋转，允许 -60° 到 60°。",
    "从动 sliderA 和 sliderB 各自相对基座沿 X 滑动，行程限制 -60 到 60 mm。",
    "闭环接头一为 rodA 和 sliderA 在 (8,0,0) 的转动副，轴向 +Z。二为 rodB 和 sliderB 在 (-2,0,0) 的球铰。",
    "干涉检查对为 sliderA 和 stop。归一化行程细分阈值 0.1。显示实测位姿和干涉位置。",
  ].join("\n"));
  const offered = page.waitForResponse(item => item.request().method() === "POST" && /\/threads\/[^/]+\/turns$/.test(item.url()));
  await button(page, "发送").click();
  const turn = await (await offered).json();
  const threadPath = `/api/design/threads/${turn.thread_id}`;
  await expect.poll(async () => (await data(request, threadPath)).turns.at(-1).state,
    { timeout: 110_000 }).toMatch(/^(ready|failed)$/);
  const thread = await data(request, threadPath);
  const report = thread.turns.at(-1).result;
  expect(report.action, JSON.stringify(report.diagnostic ?? report.message)).toBe("inspect");
  const result = designTurns(page).last().getByLabel("机构行程测量");
  await expect(result).toContainText("行程内发生干涉");
  expect(report.base_revision).toBe(1);
  expect(report.destination.id).toBe(assembly.id);
  expect(report.measurements.mechanism.evaluated_poses).toBe(11);
  expect(report.measurements.mechanism.collision.overlap_mm3).toBeGreaterThan(0);
  expect((await data(request, `/api/projects/${project.id}/assemblies/${assembly.id}`)).current_revision).toBe(1);
  const pose = page.waitForResponse(item => item.url().endsWith("/revisions/1/mechanism/mesh"));
  await button(page, "定位机构测量位姿").click();
  expect((await (await pose).body()).subarray(0, 4).toString()).toBe("glTF");
  await page.reload();
  await expect(result).toContainText("11 个实测位姿");
});

test("E52 measures an exact circular edge and plots its curvature comb", async ({ page, request }) => {
  const { project } = await seed(request, "E52 圆边曲率梳", { features: [
    { id: "profile", kind: "sketch", profiles: [{ kind: "circle", diameter: 20 }] },
    { id: "body", kind: "extrude", sketch: "profile", distance: 6 },
  ], outputs: ["body"] });
  await open(page, project.id, "模型检查");
  await page.getByText("测量几何", { exact: true }).click();
  await label(page, "测量类型").selectOption("curvature_comb");
  await button(page, "拾取几何 1").click();
  await button(page, "俯视").click();
  const view = label(page, "几何差异三维视口");
  await expect(view).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await view.boundingBox())!;
  const tangent = Math.tan(19 * Math.PI / 180);
  const distance = Math.hypot(20, 20, 6) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
  const offset = (9.8 / Math.SQRT2) * height / (2 * tangent * (distance - 3));
  const edge = page.waitForResponse(item => item.url().endsWith("/selection/edge"));
  await view.click({ position: { x: width / 2 + offset, y: height / 2 + offset } });
  expect((await edge).ok()).toBe(true);
  await expect(button(page, "计算测量")).toBeEnabled();
  const incoming = page.waitForResponse(item => item.url().endsWith("/measure") && item.request().method() === "POST");
  await button(page, "计算测量").click();
  const result = await (await incoming).json();
  expect(result.value).toBeCloseTo(0.1, 7);
  expect(result.samples).toHaveLength(33);
  for (const sample of result.samples) expect(sample.curvature_per_mm).toBeCloseTo(0.1, 7);
  expect(result.segments).toHaveLength(35);
  await expect(page.getByRole("status").filter({ hasText: /0\.1\s+1\/mm/ })).toBeVisible();
});

test("E52 picks a standalone rational curve in the model inspection viewport", async ({ page, request }) => {
  const { project } = await seed(request, "E52 独立空间线", { features: [{ id: "quarter", kind: "curve", curve_type: "bezier",
    points: [[10, 0, 0], [10, 10, 0], [0, 10, 0]], weights: [1, Math.SQRT1_2, 1] }], outputs: ["quarter"] });
  await open(page, project.id, "模型检查");
  await page.getByText("测量几何", { exact: true }).click();
  await label(page, "测量类型").selectOption("curvature_comb");
  await button(page, "拾取几何 1").click();
  await button(page, "俯视").click();
  const view = label(page, "几何差异三维视口");
  await expect(view).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await view.boundingBox())!;
  const tangent = Math.tan(19 * Math.PI / 180);
  const distance = Math.hypot(10, 10) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
  const offset = (10 / Math.SQRT2 - 5) * height / (2 * tangent * distance);
  const edge = page.waitForResponse(item => item.url().endsWith("/selection/edge"), { timeout: 12_000 });
  await view.click({ position: { x: width / 2 + offset, y: height / 2 - offset } });
  expect((await (await edge).json()).reference.source).toBe("quarter");
  await button(page, "计算测量").click();
  await expect(page.getByRole("status").filter({ hasText: /0\.1\s+1\/mm/ })).toBeVisible();
});
