import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, enter, requireTestDeployment, save } from "./support";

test("E75 switches 512 solved leaves between envelope and exact geometry and advances a single drilled occurrence", async ({ page, request }, info) => {
  test.setTimeout(480_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  async function post(path: string, data: unknown) {
    const result = await request.post(path, { headers, data, timeout: 160_000 });
    expect(result.ok(), await result.text()).toBeTruthy();
    return result.json();
  }
  async function get(path: string) {
    const result = await request.get(path, { headers, maxRetries: 2 });
    expect(result.ok(), await result.text()).toBeTruthy();
    return result.json();
  }
  const observations: Record<string, number> = {};
  const project = await post("/api/projects", { name: "E75 多层定位架 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + project.id;
  const part = await post(root + "/parts", { id: randomUUID(), name: "带孔定位板" });
  await post("/api/projects/" + part.id + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    features: [{ kind: "sketch", id: "outline", profiles: [{ kind: "rectangle", width: 12, height: 10 }] },
      { kind: "extrude", id: "stock", sketch: "outline", distance: 4 },
      { kind: "holes", id: "bore", body: "stock", diameter: 2, centers: [[0, 0]] }], outputs: ["bore"],
  } });
  const x = [0, 14, 28, 42, 60, 78, 96, 120], y = [0, 12, 24, 36, 54, 72, 90, 108];
  type Source = { kind: "part"; project_id: string; revision: number } | { kind: "assembly"; assembly_id: string; revision: number };
  async function assembly(name: string, prefix: string, offsets: number[], axis: number, source: Source) {
    const entry = await post(root + "/assemblies", { name });
    const path = root + "/assemblies/" + entry.id;
    const instances = offsets.map((value, i) => ({ id: prefix + i, name: prefix + " " + i, source, fixed: true,
      translation: [0, 1, 2].map(j => axis === j ? value : 0) }));
    const saved = await post(path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances } });
    return { path, saved, id: entry.id, source: { kind: "assembly" as const, assembly_id: entry.id, revision: 1 } };
  }
  const row = await assembly("一排八板", "plate", x, 0, { kind: "part", project_id: part.id, revision: 1 });
  const group = await assembly("一层八排", "row", y, 1, row.source);
  const start = Date.now();
  const top = await assembly("八层定位架", "layer", Array.from({ length: 8 }, (_, i) => 10 * i), 2, group.source);
  observations.publish_ms = Date.now() - start;
  const old = top.path + "/revisions/1";
  expect(top.saved.measurements.bom).toMatchObject([{ revision: 1, quantity: 512 }]);
  const calls: string[] = [];
  page.on("request", call => { if (call.url().includes(old)) calls.push(call.url()); });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(project.id);
  await button(page, "装配").click();
  const pageStart = Date.now();
  await page.getByLabel("打开装配", { exact: true }).selectOption(top.id);
  const viewport = page.locator(".assembly-workbench").getByLabel("CAD 三维视口", { exact: true });
  const mode = page.getByLabel("总装表示", { exact: true });
  await expect(mode).toHaveValue("envelope", { timeout: 60_000 });
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  expect(calls.some(url => url.endsWith("/envelope/glb"))).toBe(true);
  expect(calls.some(url => url.endsWith("/export/glb"))).toBe(false);
  observations.open_envelope_ms = Date.now() - pageStart;
  const report = await get(old + "/envelope");
  expect(report.leaf_count).toBe(512);
  expect(report.outward_minus_mm).toEqual([0, 0, 0]);
  expect(report.outward_plus_mm).toEqual([0, 0, 0]);
  expect(report.sum_excess_mm3).toBeCloseTo(512 * Math.PI * 4, 3);
  const target = ["layer7", "row4", "plate4"];
  expect(report.boxes.find((box: {path: string[]}) => box.path.join("/") === target.join("/")).center_mm).toEqual([60, 54, 72]);
  const delivery = page.waitForEvent("download");
  await button(page, "下载外包络 STEP").click();
  const file = await delivery;
  expect(file.suggestedFilename()).toBe("assembly-envelope-r1.step");
  const stream = await file.createReadStream();
  const pieces = [];
  for await (const piece of stream!) pieces.push(piece);
  expect(Buffer.concat(pieces).toString("utf8")).toContain("END-ISO-10303-21");
  await page.locator(".assembly-workbench").getByRole("button", { name: "俯视", exact: true }).click();
  const bounds = (await viewport.boundingBox())!;
  await viewport.click({ position: { x: bounds.width / 2, y: bounds.height / 2 } });
  const selection = page.locator(".occurrence-source");
  await expect(selection).toContainText(target.join(" / "));
  const exactStart = Date.now();
  await mode.selectOption("exact");
  await expect(mode).toBeEnabled({ timeout: 75_000 });
  observations.open_exact_ms = Date.now() - exactStart;
  await expect(selection).toContainText(target.join(" / "));
  const isolateStart = Date.now();
  const leafMesh = page.waitForResponse(response => response.url().endsWith("/occurrence/mesh"));
  await button(page, "精确查看所选实例").click();
  expect((await leafMesh).headers()["x-vibe-geometry-source"]).toBe("part-occurrence");
  await expect(button(page, "精确查看所选实例")).toHaveCount(0, { timeout: 65_000 });
  observations.isolate_ms = Date.now() - isolateStart;
  await button(page, "打开源零件 · 修订 1").click();
  await page.locator(".feature-list").getByText("bore", { exact: true }).click();
  await button(page, "编辑特征").click();
  await page.getByLabel("孔径 mm", { exact: true }).fill("4");
  await button(page, "应用特征").click();
  await save(page, part.id, 2);
  await button(page, "装配").click();
  await mode.selectOption("envelope");
  const advanceStart = Date.now();
  const change = page.waitForResponse(response => response.url().endsWith("/occurrence/advance"), { timeout: 160_000 });
  await button(page, "仅此实例采用修订 2").click();
  const advanced = await change;
  expect(advanced.status(), await advanced.text()).toBe(201);
  const next = await advanced.json();
  observations.advance_ms = Date.now() - advanceStart;
  expect(next.measurements.instance_count).toBe(512);
  expect(next.measurements.bom.map((r: {revision: number; quantity: number}) => [r.revision, r.quantity]).sort()).toEqual([[1,511],[2,1]]);
  expect(top.saved.measurements.volume - next.measurements.volume).toBeCloseTo(12 * Math.PI, 4);
  const leaves = await get(top.path + "/revisions/2/occurrences");
  expect(leaves.filter((r: {revision: number}) => r.revision === 2)).toMatchObject([{ path: target, translation: [60,54,70] }]);
  expect((await get(old)).measurements.bom[0].quantity).toBe(512);
  await expect(page.locator(".assembly-sheet .saved-state")).toHaveText("已保存 · 装配修订 2", { timeout: 60_000 });
  await button(page, "设计对话").click();
  await expect(page.getByLabel("本轮参考几何")).toContainText(target.join(" / "), { timeout: 90_000 });
  await page.getByText("引用项目文档", { exact: true }).click();
  await button(page, "将当前选区加入本轮").click({ timeout: 60_000 });
  await expect(page.getByLabel("本轮文档引用")).toContainText("layer 7 / row 4 / plate 4");
  // A retry must return the original group commit without allocating another revision at any level.
  const replay = await post(old + "/occurrence/advance", advanced.request().postDataJSON());
  expect(replay.revision).toBe(2);
  for (const item of [top, group, row]) expect((await get(item.path)).current_revision).toBe(2);
  const wrongReplay = await request.post(old + "/occurrence/advance", { headers, data: {
    ...advanced.request().postDataJSON(), path: ["layer0", "row0", "plate0"],
  } });
  expect(wrongReplay.status()).toBe(409);
  // This branch still pins both old shared subassemblies. Updating it must preserve the other 510 leaves.
  const branchPath = ["layer0", "row0", "plate0"];
  const second = { ...advanced.request().postDataJSON(), command_id: randomUUID(), path: branchPath };
  const editBranch = top.path + "/revisions/2/occurrence/advance";
  const branched = await Promise.all([post(editBranch, second), post(editBranch, second)]);
  expect(branched.map(entry => entry.revision)).toEqual([3, 3]);
  const revisedLeaves = await get(top.path + "/revisions/3/occurrences");
  expect(revisedLeaves.length).toBe(512);
  expect(revisedLeaves.filter((r: {revision: number}) => r.revision === 2).map((r: {path: string[]}) => r.path.join("/")).sort())
    .toEqual([branchPath.join("/"), target.join("/")]);
  for (const original of [group, row]) expect((await get(original.path)).current_revision).toBe(2);
  await button(page, "打开装配工作台").click();
  await expect(page.locator(".assembly-sheet .saved-state")).toHaveText("已保存 · 装配修订 3", { timeout: 60_000 });
  await page.getByLabel("默认打开表示", { exact: true }).selectOption("exact");
  await button(page, "保存装配修订").click();
  await expect(page.locator(".assembly-sheet .saved-state")).toHaveText("已保存 · 装配修订 4", { timeout: 90_000 });
  expect((await get(top.path + "/revisions/4")).document.default_representation).toBe("exact");
  await expect(mode).toHaveValue("exact");
  expect((await get(top.path + "/revisions/3")).document.default_representation).toBeUndefined();
  await info.attach("large-assembly-timings", { body: Buffer.from(JSON.stringify(observations)), contentType: "application/json" });
  console.log(info.project.name, "E75 (ms)", JSON.stringify(observations));
});
