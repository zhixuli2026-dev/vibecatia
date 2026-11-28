import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, enter, requireTestDeployment } from "./support";

test("E29 locates and isolates a repeated leaf in a three-level assembly with 120 leaves", async ({ page, request }) => {
  test.setTimeout(200_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const key = randomUUID().slice(0, 8);
  async function post(path: string, data: unknown) {
    const result = await request.post(path, { headers, data });
    expect(result.status(), await result.text()).toBe(201);
    return result.json();
  }
  const p = await post("/api/projects", { name: "E29 三级总装 " + key });
  const root = "/api/projects/" + p.id;
  await post(root + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    features: [
      { kind: "sketch", id: "outline", profiles: [{ kind: "rectangle", width: 6, height: 4 }] },
      { kind: "extrude", id: "block", sketch: "outline", distance: 3 },
    ], outputs: ["block"],
  } });
  type Source = { kind: "part"; project_id: string; revision: number } | { kind: "assembly"; assembly_id: string; revision: number };
  type Instance = { id: string; name: string; source: Source; fixed: boolean; translation: [number, number, number] };
  const leaf: Source = { kind: "part", project_id: p.id, revision: 1 };
  async function group(name: string, instances: Instance[]) {
    const created = await post(root + "/assemblies", { name });
    const saved = await post(root + "/assemblies/" + created.id + "/revisions", {
      base_revision: 0, command_id: randomUUID(), document: { instances },
    });
    return { id: created.id, saved };
  }
  const block = await group("小组", Array.from({ length: 20 }, (_, i) => ({
    id: "block" + String(i).padStart(2, "0"), name: "重复定位块", source: leaf, fixed: true, translation: [i * 8, 0, 0],
  })));
  const rack = await group("分架", Array.from({ length: 3 }, (_, i) => ({
    id: "pod" + i, name: "小组", source: { kind: "assembly", assembly_id: block.id, revision: 1 },
    fixed: true, translation: [0, i * 12, 0],
  })));
  const top = await group("120 个叶实例", Array.from({ length: 2 }, (_, i) => ({
    id: "rack" + i, name: "分架", source: { kind: "assembly", assembly_id: rack.id, revision: 1 },
    fixed: true, translation: [0, 42 * i, 0],
  })));
  expect(top.saved.measurements.instance_count).toBe(120);
  expect(top.saved.measurements.bom[0].quantity).toBe(120);

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "装配").click();
  const assemblies = page.getByLabel("打开装配", { exact: true });
  await assemblies.selectOption(top.id);
  await page.getByText("装配层级", { exact: true }).click();
  await expect(page.getByText("120 个叶实例", { exact: true }).filter({ visible: true }).last()).toBeVisible();
  const filter = page.getByLabel("搜索装配层级", { exact: true });
  await filter.fill("block07");
  await expect(page.getByText("6 个叶实例", { exact: true })).toBeVisible();
  const mesh = page.waitForResponse(response => response.url().endsWith("/occurrence/mesh"));
  await button(page, "隔离 rack1 / pod2 / block07").click();
  const isolated = await mesh;
  expect(isolated.ok()).toBe(true);
  expect((await isolated.body()).subarray(0, 4).toString()).toBe("glTF");
  await expect(page.getByText("rack1 / pod2 / block07", { exact: true })).toBeVisible();
  await expect(page.getByText(/源修订 1/)).toBeVisible();
  await button(page, "返回总装").click();
  await expect(page.getByRole("region", { name: "装配测量与明细" }).getByText("120", { exact: true }).first()).toBeVisible();

  const component = page.locator(".assembly-explorer .feature-list").getByRole("button", { name: /rack1/ });
  await component.click();
  const duplicate = button(page, "复制选中组件");
  // Each rack expands to one rack, three pods and sixty leaves.
  for (let racks = 2; racks < 33; racks++) await duplicate.click();
  await button(page, "预览装配").click();
  await expect(page.getByRole("alert").filter({ hasText: /2048/ })).toBeVisible({ timeout: 40_000 });
  const original = await request.get(root + "/assemblies/" + top.id + "/revisions/1", { headers, maxRetries: 2 });
  expect((await original.json()).measurements.instance_count).toBe(120);
});
