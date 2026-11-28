import { expect, test, type APIRequestContext } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, enter, requireTestDeployment, revision, save } from "./support";

async function seed(request: APIRequestContext, name: string, document: object) {
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const result = await request.post("/api/projects", { headers, data: { name } });
  expect(result.status()).toBe(201);
  const { id } = await result.json();
  const saved = await request.post(`/api/projects/${id}/revisions`, {
    headers, data: { base_revision: 0, command_id: randomUUID(), document },
  });
  expect(saved.status(), await saved.text()).toBe(201);
  return { id, measurements: (await saved.json()).measurements };
}

test("E17 binds independent template instances to two real faces and evaluates configuration limits", async ({ page, request }) => {
  const nonce = randomUUID().slice(0, 8);
  const source = await seed(request, "E17 双孔模板 " + nonce, {
    parameters: { pitch: { value: 30, unit: "mm" }, half: { expression: "[pitch] / 2" }, left: { expression: "-[half]" } },
    features: [
      { kind: "sketch", id: "plate", profiles: [{ kind: "rectangle", width: 60, height: 20 }] },
      { kind: "extrude", id: "stock", sketch: "plate", distance: 6 },
      { kind: "holes", id: "boring", body: "stock", diameter: 4, centers: [[{ parameter: "left" }, 0], [{ parameter: "half" }, 0]] },
    ], outputs: ["boring"], templates: {
      bracket: { name: "双孔支座", outputs: ["boring"], parameters: { space: "pitch" }, planes: { mount: "plate" } },
    },
  });
  const layout = await seed(request, "E17 两个安装面 " + nonce, {
    parameters: { "target-pitch": { value: 38, unit: "mm" } },
    features: [
      { kind: "sketch", id: "outline", profiles: [{ kind: "rectangle", width: 80, height: 40 }] },
      { kind: "extrude", id: "base", sketch: "outline", distance: 5 },
      { kind: "transform", id: "other", source: "base", translation: [100, 0, 20] },
    ], outputs: ["base", "other"],
    configurations: { wide: { "target-pitch": { value: 42, unit: "mm" } } },
    design_checks: [{ id: "pitch_limit", left: "[target-pitch]", relation: "le", right: "55 * mm", severity: "error" }],
  });

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(layout.id);
  await page.getByText("特征模板", { exact: true }).click();
  await page.getByText("实例化模板", { exact: true }).click();
  await page.getByLabel("模板来源", { exact: true }).selectOption(source.id);
  await page.getByLabel("源模板", { exact: true }).selectOption("bracket");
  const viewport = page.getByLabel("CAD 三维视口", { exact: true });

  async function pick(x: number, z: number, expected: string) {
    await button(page, "俯视").click();
    await button(page, "拾取平面").click();
    const { width, height } = (await viewport.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const radius = Math.hypot(...layout.measurements.size) / 2;
    const distance = radius / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const pixel = (x - 50) * height / (2 * tangent * (distance - (z - 12.5)));
    await viewport.click({ position: { x: width / 2 + pixel, y: height / 2 } });
    await expect(page.getByText("选中 · " + expected, { exact: true })).toBeVisible();
    await expect(button(page, "在 +Z 面绘制草图")).toBeVisible();
  }

  async function apply(prefix: string, value: string) {
    await page.getByLabel("输入平面 · mount", { exact: true }).selectOption("selection");
    await page.getByLabel("实例前缀", { exact: true }).fill(prefix);
    await page.getByLabel("输入参数 · space", { exact: true }).fill(value);
    await button(page, "实例化至草稿").click();
  }
  await pick(0, 5, "base");
  await apply("low", "[target-pitch]");
  await save(page, layout.id, 2);
  await pick(100, 25, "other");
  await apply("high", "4.4 cm");
  const distinct = await save(page, layout.id, 3);
  expect(distinct.document.features.find(item => item.id === "low-plate").support.source).toBe("base");
  expect(distinct.document.features.find(item => item.id === "high-plate").support.source).toBe("other");
  expect(distinct.measurements.parameter_values["low-pitch"].value).toBeCloseTo(38);
  expect(distinct.measurements.parameter_values["high-pitch"].value).toBeCloseTo(44);

  await page.getByText("配置族", { exact: true }).click();
  await page.getByLabel("当前配置", { exact: true }).selectOption("wide");
  const selected = await save(page, layout.id, 4);
  expect(selected.measurements.parameter_values["low-pitch"].value).toBeCloseTo(42);
  expect(selected.measurements.parameter_values["high-pitch"].value).toBeCloseTo(44);
  await page.getByLabel("配置参数", { exact: true }).selectOption("target-pitch");
  await page.getByLabel("配置值", { exact: true }).fill("12 deg");
  await button(page, "保存到配置草稿").click();
  await button(page, "预览").click();
  await expect(page.getByRole("alert").filter({ hasText: /量纲|单位/ })).toBeVisible({ timeout: 25_000 });
  await page.getByLabel("配置值", { exact: true }).fill("80 mm");
  await button(page, "保存到配置草稿").click();
  await button(page, "预览").click();
  await expect(page.getByRole("alert").filter({ hasText: /pitch_limit/ })).toBeVisible({ timeout: 25_000 });
  expect((await revision(request, layout.id, 4)).measurements.parameter_values["low-pitch"].value).toBeCloseTo(42);
});
