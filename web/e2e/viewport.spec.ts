import { expect, test } from "@playwright/test";
import { button, enter, requireTestDeployment, revision } from "./support";

test("E39 opens a real 3D viewport and changes rendered geometry with the camera", async ({ page }) => {
  await enter(page);
  const view = page.getByLabel("设计三维视口", { exact: true });
  await expect(view).toBeVisible();
  expect(await view.evaluate(element => !!(element as HTMLCanvasElement).getContext("webgl2"))).toBe(true);

  const mesh = page.waitForResponse(response => response.url().endsWith("/api/design/sample/mesh"));
  await button(page, "查看安装板样件").click();
  const result = await mesh;
  expect(result.ok()).toBe(true);
  const bytes = await result.body();
  expect(bytes.subarray(0, 4).toString()).toBe("glTF");
  const json = JSON.parse(bytes.subarray(20, 20 + bytes.readUInt32LE(12)).toString());
  expect(json.meshes.some((item: { primitives: { mode?: number }[] }) =>
    item.primitives.some(primitive => primitive.mode === 4 || primitive.mode === undefined))).toBe(true);
  await expect(page.getByRole("heading", { name: "安装板样件 · 80 × 50 × 6 mm" })).toBeVisible();
  const iso = await view.screenshot();
  await button(page, "俯视").click();
  await expect.poll(async () => (await view.screenshot()).equals(iso)).toBe(false);
  const top = await view.screenshot();
  await button(page, "右视").click();
  await expect.poll(async () => (await view.screenshot()).equals(top)).toBe(false);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(view).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);

  const copied = page.waitForResponse(response => response.url().endsWith("/api/design/sample") && response.request().method() === "POST");
  await button(page, "从样件新建项目").click();
  const created = await copied;
  expect(created.status()).toBe(201);
  const project = await created.json();
  await expect(page.locator(".project-heading")).toHaveText("安装板样件");
  const saved = await revision(page.request, project.id, 1);
  expect(saved.measurements.size).toEqual([80, 50, 6]);
  expect(saved.document.features.find(item => item.id === "mounting_holes").centers).toHaveLength(4);
});

test("E39 reports unavailable WebGL while the conversation remains operable", async ({ page }) => {
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (kind: string, options?: unknown) {
      if (kind === "webgl2") return null;
      return Reflect.apply(original, this, [kind, options]);
    } as typeof original;
  });
  await enter(page);
  await expect(page.getByRole("alert")).toContainText("无法启动三维视图");
  await expect(button(page, "重试三维视图")).toBeVisible();
  await page.getByRole("textbox", { name: "设计要求" }).fill("设计一块安装板");
  await expect(button(page, "发送")).toBeEnabled();

  const auth = { Authorization: "Bearer " + requireTestDeployment() };
  const sample = await page.request.get("/api/design/sample/mesh", { headers: auth });
  expect(sample.ok()).toBe(true);
});
