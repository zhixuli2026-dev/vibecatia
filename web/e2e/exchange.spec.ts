import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, enter, newPart, requireTestDeployment, save } from "./support";

function inchPanel(closed: boolean) {
  const pairs = [
    [0, "SECTION"], [2, "HEADER"], [9, "$ACADVER"], [1, "AC1015"], [9, "$INSUNITS"], [70, 1],
    [0, "ENDSEC"], [0, "SECTION"], [2, "ENTITIES"],
    [0, "LWPOLYLINE"], [5, "10"], [100, "AcDbEntity"], [8, "0"], [100, "AcDbPolyline"], [90, 4], [70, closed ? 1 : 0],
    [10, 0], [20, 0], [10, 2], [20, 0], [10, 2], [20, 1], [10, 0], [20, 1],
    [0, "CIRCLE"], [5, "11"], [100, "AcDbEntity"], [8, "0"], [100, "AcDbCircle"],
    [10, 1], [20, 0.5], [30, 0], [40, 0.125],
    [0, "ENDSEC"], [0, "EOF"],
  ];
  return Buffer.from(pairs.flat().join("\n") + "\n");
}

test("E23 exchanges nested colored STEP, mixed IGES and an inch DXF through the real workbench", async ({ page, request }) => {
  test.setTimeout(220_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  async function create(path: string, data: unknown) {
    const checked = await request.post(path, { headers, data });
    expect(checked.status(), await checked.text()).toBe(201);
    return checked.json();
  }
  async function json(path: string) {
    const reply = await request.get(path, { headers, maxRetries: 2 });
    expect(reply.ok()).toBe(true);
    return reply.json();
  }
  const seed = await create("/api/projects", { name: "E23 STEP 样件 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + seed.id;
  const part = { kind: "part", project_id: seed.id, revision: 1 };
  await create(root + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    features: [
      { kind: "sketch", id: "outline", profiles: [{ kind: "rectangle", width: 80, height: 50 }] },
      { kind: "extrude", id: "body", sketch: "outline", distance: 6 },
    ], outputs: ["body"],
  } });
  const blue = await create(root + "/assemblies", { name: "蓝色子装配" });
  await create(root + "/assemblies/" + blue.id + "/revisions", { base_revision: 0, command_id: randomUUID(),
    document: { instances: [{ id: "blue", name: "蓝色底板", source: part, fixed: true, color: [0, 0, 1, 1] }] } });
  const top = await create(root + "/assemblies", { name: "红蓝底板总装" });
  await create(root + "/assemblies/" + top.id + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    instances: [
      { id: "red", name: "红色底板", source: part, fixed: true, color: [1, 0, 0, 1] },
      { id: "nested", name: "蓝色子装配", source: { kind: "assembly", assembly_id: blue.id, revision: 1 },
        fixed: true, translation: [100, 0, 20] },
    ],
  } });
  const step = await (await request.get(root + "/assemblies/" + top.id + "/revisions/1/export/step", { headers })).body();
  await enter(page);
  const imported = page.waitForResponse(response => response.url().includes("/api/projects/import-step-assembly?"));
  await page.getByLabel("STEP 装配文件", { exact: true }).setInputFiles({
    name: "red-blue.step", mimeType: "application/octet-stream", buffer: step,
  });
  const response = await imported;
  expect(response.status(), await response.text()).toBe(201);
  const group = await response.json();
  const importedRoot = "/api/projects/" + group.id;
  const topPath = importedRoot + "/assemblies/" + group.assembly_id + "/revisions/1";
  const occurrences = await json(topPath + "/occurrences");
  expect(occurrences.map(item => item.path.length).sort()).toEqual([1, 2]);
  expect(occurrences[0].project_id).toBe(occurrences[1].project_id);
  const assembly = await json(topPath);
  const red = assembly.document.instances.find(item => item.name === "红色底板");
  const nested = assembly.document.instances.find(item => item.source.kind === "assembly");
  expect(red.color).toEqual([1, 0, 0, 1]);
  expect(nested.translation).toEqual([100, 0, 20]);
  const child = await json(importedRoot + "/assemblies/" + nested.source.assembly_id + "/revisions/1");
  expect(child.document.instances[0].color).toEqual([0, 0, 1, 1]);
  const whole = await json(importedRoot + "/revisions/1");
  const savedSource = await request.get(importedRoot + "/assets/" + whole.document.features[0].asset_id + "/file", { headers });
  expect((await savedSource.body()).equals(step)).toBe(true);
  await expect(page.locator(".project-heading")).toHaveText(group.name);
  const leaf = occurrences[0].project_id;
  const blank = await json("/api/projects/" + leaf + "/revisions/1");
  await page.getByLabel("打开项目", { exact: true }).selectOption(leaf);
  await button(page, "俯视").click();
  await button(page, "拾取平面").click();
  const view = page.getByLabel("CAD 三维视口", { exact: true }).filter({ visible: true });
  const { width, height } = (await view.boundingBox())!;
  await view.click({ position: { x: width / 2, y: height / 2 } });
  await expect(page.getByRole("button", { name: /面绘制草图/ })).toBeVisible();
  await button(page, "打孔").click();
  const drilled = await save(page, leaf, 2);
  expect(drilled.measurements.volume).toBeLessThan(blank.measurements.volume);
  expect(drilled.document.features.at(-1).support.source).toBe(blank.document.outputs[0]);

  const sample = await create("/api/projects", { name: "E23 IGES 线面 " + randomUUID().slice(0, 8) });
  const seedPath = "/api/projects/" + sample.id;
  await create(seedPath + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { features: [
    { id: "guide", kind: "curve", points: [[0, 0, 0], [30, 0, 0]] },
    { id: "panel", kind: "surface_extrude", curve: "guide", axis: "Y", distance: 20 },
    { id: "trim", kind: "surface_trim", surface: "panel", plane: "YZ", offset: 15 },
  ], outputs: ["guide", "trim"] } });
  const iges = await (await request.get(seedPath + "/revisions/1/export/iges", { headers })).body();
  const segment = await newPart(page, "E23 IGES 接收 " + randomUUID().slice(0, 8));
  await page.getByLabel("IGES 源文件", { exact: true }).setInputFiles({
    name: "mixed.igs", mimeType: "application/octet-stream", buffer: iges,
  });
  const surfaces = await save(page, segment, 1);
  expect(surfaces.measurements.surface_area).toBeCloseTo(300, 5);
  expect(surfaces.measurements.curve_length).toBeCloseTo(30, 5);

  const profile = await newPart(page, "E23 英制 DXF 接收 " + randomUUID().slice(0, 8));
  await page.getByLabel("DXF 源文件", { exact: true }).setInputFiles({
    name: "inch-panel.dxf", mimeType: "application/octet-stream", buffer: inchPanel(true),
  });
  await button(page, "拉伸").click();
  const solid = await save(page, profile, 1);
  expect(solid.measurements.size[0]).toBeCloseTo(50.8, 5);
  expect(solid.measurements.size[1]).toBeCloseTo(25.4, 5);
  const crossSection = solid.measurements.volume / solid.measurements.size[2];
  const diameter = 2 * Math.sqrt((50.8 * 25.4 - crossSection) / Math.PI);
  expect(diameter).toBeCloseTo(6.35, 5);
});

test("E28 copies an editable template and recovers from an open DXF contour", async ({ page }) => {
  test.setTimeout(210_000);
  await enter(page);
  const id = await newPart(page, "E28 安装板模板 " + randomUUID().slice(0, 8));
  await button(page, "安装板模板").click();
  await save(page, id, 1);
  await page.getByText("项目模板", { exact: true }).click();
  await button(page, "登记当前项目为模板").click();
  await page.getByLabel("源项目模板", { exact: true }).selectOption(id);
  const name = "E28 独立样件 " + randomUUID().slice(0, 8);
  await page.getByLabel("模板实例名称", { exact: true }).fill(name);
  const cloning = page.waitForResponse(response => response.url().endsWith(`/projects/${id}/from-template`) &&
    response.request().method() === "POST", { timeout: 75_000 });
  await button(page, "从模板新建项目").click();
  const created = await cloning;
  expect(created.status(), await created.text()).toBe(201);
  await expect(page.locator(".project-heading")).toHaveText(name, { timeout: 45_000 });
  const clone = await page.getByLabel("打开项目", { exact: true }).inputValue();
  expect(clone).not.toBe(id);
  const input = page.getByLabel("DXF 源文件", { exact: true });
  await expect(button(page, "导入 DXF")).toBeEnabled({ timeout: 45_000 });
  const invalidDxf = page.waitForResponse(response => response.url().includes(`/projects/${clone}/assets/dxf`) &&
    response.request().method() === "POST", { timeout: 75_000 });
  await input.setInputFiles({ name: "open.dxf", mimeType: "application/octet-stream", buffer: inchPanel(false) });
  expect((await invalidDxf).status()).toBe(422);
  await expect(page.getByRole("alert").filter({ hasText: /闭合轮廓/ })).toBeVisible();
  await input.setInputFiles({ name: "fixed.dxf", mimeType: "application/octet-stream", buffer: inchPanel(true) });
  const repaired = await save(page, clone, 2);
  expect(repaired.document.features.some(item => item.kind === "dxf_import")).toBe(true);
  expect(repaired.document.features.some(item => item.id === "mounting_holes")).toBe(true);
});
