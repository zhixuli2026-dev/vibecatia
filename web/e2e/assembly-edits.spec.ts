import { expect, test, type APIRequestContext } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, enter, requireTestDeployment } from "./support";

async function requestJson(request: APIRequestContext, path: string, data?: unknown, status = 201) {
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const response = data === undefined ? await request.get(path, { headers, maxRetries: 2 })
    : await request.post(path, { headers, data });
  expect(response.status(), await response.text()).toBe(data === undefined ? 200 : status);
  return response.json();
}

test("E10 copies a subassembly and swaps a source while preserving its named mate", async ({ page, request }) => {
  test.setTimeout(240_000);
  const uid = randomUUID().slice(0, 8);
  const create = (name: string) => requestJson(request, "/api/projects", { name: name + " " + uid });
  const project = await create("E10 总装");
  const source = await create("E10 接口零件");
  const root = "/api/projects/" + project.id;
  const parts = "/api/projects/" + source.id;
  const shape = (distance: number, keepAxis: boolean) => ({
    features: [
      { id: "outline", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 10 }] },
      { id: "body", kind: "extrude", sketch: "outline", distance },
    ],
    outputs: ["body"],
    publications: keepAxis ? { 安装轴: { kind: "axis", direction: "Z" } } : {},
  });
  const save = (path: string, base_revision: number, document: unknown) =>
    requestJson(request, path + "/revisions", { base_revision, command_id: randomUUID(), document });
  await save(parts, 0, shape(6, true));
  const original = { kind: "part", project_id: source.id, revision: 1 };
  const sub = await requestJson(request, root + "/assemblies", { name: "子装配" });
  await save(root + "/assemblies/" + sub.id, 0, { instances: [{ id: "leaf", name: "零件", source: original, fixed: true }] });
  const top = await requestJson(request, root + "/assemblies", { name: "总装" });
  const path = root + "/assemblies/" + top.id;
  const axis = (instance: string) => ({ instance, publication: "安装轴" });
  const first = await save(path, 0, {
    instances: [
      { id: "base", name: "底座", source: original, fixed: true },
      { id: "cap", name: "带接口件", source: original, translation: [0, 0, 6] },
      { id: "sub", name: "子装配实例", source: { kind: "assembly", assembly_id: sub.id, revision: 1 },
        fixed: true, translation: [40, 0, 0] },
    ], mates: [{ kind: "coaxial", id: "connect", first: axis("base"), second: axis("cap") }],
  });
  expect(first.measurements.instance_count).toBe(3);

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(project.id);
  await button(page, "装配").click();
  await page.getByLabel("打开装配", { exact: true }).selectOption(top.id);
  const tree = page.locator(".assembly-explorer .feature-list");
  const location = page.getByRole("region", { name: "组件位置" });
  const saved = number => expect(page.getByText("已保存 · 装配修订 " + number, { exact: true })).toBeVisible({ timeout: 25_000 });
  await saved(1);
  await tree.getByRole("button", { name: /子装配实例 sub/ }).click();
  await button(page, "复制选中组件").click();
  await location.getByLabel("位移 X mm", { exact: true }).fill("80");
  await button(page, "保存装配修订").click();
  await saved(2);
  const copied = await requestJson(request, path + "/revisions/2");
  expect(copied.measurements.instance_count).toBe(4);
  const sameSource = copied.document.instances.filter(item => item.source.kind === "assembly");
  expect(sameSource).toHaveLength(2);
  expect(sameSource[0].source).toEqual(sameSource[1].source);
  expect(sameSource.map(item => item.translation[0]).sort((a, b) => a - b)).toEqual([40, 80]);

  const choose = page.getByLabel("组件来源", { exact: true });
  const version = page.getByLabel("组件来源修订", { exact: true });
  await tree.getByRole("button", { name: /cap/ }).click();
  await save(parts, 1, shape(10, true));
  await button(page, "刷新来源").click();
  await choose.selectOption("part:" + source.id);
  await version.selectOption("2");
  await button(page, "替换选中组件").click();
  await button(page, "保存装配修订").click();
  await saved(3);
  const replaced = await requestJson(request, path + "/revisions/3");
  expect(replaced.document.instances.find(item => item.id === "cap").source.revision).toBe(2);
  expect(replaced.document.instances.find(item => item.id === "base").source.revision).toBe(1);
  expect(replaced.document.mates).toEqual(first.document.mates);

  await save(parts, 2, shape(12, false));
  await button(page, "刷新来源").click();
  await tree.getByRole("button", { name: /cap/ }).click();
  await choose.selectOption("part:" + source.id);
  await version.selectOption("3");
  await button(page, "替换选中组件").click();
  const submission = page.waitForResponse(response => response.request().method() === "POST" &&
    (response.url().endsWith(root + "/preview-jobs") || response.url().endsWith(path + "/preview")));
  await button(page, "预览装配").click();
  const response = await submission;
  if (response.status() === 202) {
    const job = await response.json();
    await expect.poll(async () => (await requestJson(request, root + "/preview-jobs/" + job.id)).status,
      {timeout: 120_000, intervals: [800, 1500]}).toBe("failed");
  }
  await expect(page.getByRole("alert").filter({ hasText: /connect/ })).toBeVisible();
  expect((await requestJson(request, path)).current_revision).toBe(3);
  expect((await requestJson(request, path + "/revisions/1")).document.instances[1].source.revision).toBe(1);
});
