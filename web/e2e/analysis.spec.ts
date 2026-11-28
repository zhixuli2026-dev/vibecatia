import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, enter, newPart, requireTestDeployment, save } from "./support";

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
