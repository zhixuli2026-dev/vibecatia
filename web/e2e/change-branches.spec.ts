import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { unzipSync } from "three/addons/libs/fflate.module.js";
import { button, enter, requireTestDeployment, revision } from "./support";

test("E67G merges isolated cross-project changes after field and derived-reference decisions", async ({ page, request }) => {
  test.setTimeout(165_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const nonce = randomUUID().slice(0, 8);
  async function post(path: string, data: object, expectStatus = 201) {
    const response = await request.post(path, { headers, data });
    expect(response.status(), await response.text()).toBe(expectStatus);
    return response.json();
  }
  async function get(path: string) {
    const response = await request.get(path, { headers });
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  }
  const base = await post("/api/projects", { name: "E67G 母基准 " + nonce });
  const downstream = await post("/api/projects", { name: "E67G 派生压板 " + nonce });
  const model = (width: number, thickness: number, support?: object) => ({ parameters: { width, thickness },
    features: [{ id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: { parameter: "width" }, height: 10 }],
      ...(support ? { support, offset: 1 } : {}) },
    { id: "body", kind: "extrude", sketch: "profile", distance: { parameter: "thickness" } }],
    outputs: ["body"], publications: { Interface: { kind: "plane", reference: { source: "body", side: "+Z" } } },
  });
  for (const [project, document] of [[base, model(20, 4)], [downstream,
    model(12, 2, { kind: "publication", project_id: base.id, revision: 1, publication: "Interface" })]]) {
    await post(`/api/projects/${project.id}/revisions`, { base_revision: 0, command_id: randomUUID(), document });
  }
  const endpoint = `/api/projects/${base.id}/change-branches`;
  await enter(page);
  await button(page, "打开列表").click();
  const project = page.getByRole("combobox", { name: "打开项目", exact: true });
  await project.selectOption(base.id);
  const panel = page.getByRole("region", { name: "跨项目变更分支", exact: true });
  const banner = page.getByRole("banner").getByRole("status");
  async function showBranches() {
    if (!(await panel.isVisible())) await page.getByText("跨项目变更分支", { exact: true }).click();
  }
  await showBranches();
  await panel.getByText("新建变更分支", { exact: true }).click();
  await panel.getByRole("checkbox", { name: `${downstream.name} · 修订 1`, exact: true }).check();
  for (const title of ["机加工", "客户接口"]) {
    await panel.getByRole("textbox", { name: "分支名称", exact: true }).fill(title);
    await button(page, "建立分支").click();
    await expect(panel.getByText(`${title} · 版本 0`, { exact: true })).toBeVisible();
  }
  async function edit(branch: string, part: string, fields: Record<string, number>, expected: number) {
    await showBranches();
    await button(page, `编辑 ${branch} · ${part}`).click();
    await expect(button(page, "保存分支版本")).toBeVisible();
    for (const [field, value] of Object.entries(fields)) {
      const input = page.locator(".parameter").filter({ has: page.getByText(field, { exact: true }) }).getByRole("spinbutton");
      await input.fill(String(value));
    }
    await button(page, "保存分支版本").click();
    await expect(banner).toHaveText(`已保存 · 分支版本 ${expected}`);
  }
  await edit("机加工", base.name, { 厚度: 7 }, 1);
  await edit("机加工", downstream.name, { 厚度: 3 }, 2);
  await button(page, "返回零件主线").click();
  await expect(banner).toHaveText("已保存 · 修订 1");
  await project.selectOption(base.id);
  await expect(page.locator(".project-heading")).toHaveText(base.name);
  await expect(page.locator("summary").filter({hasText:"跨项目变更分支"})).toHaveCount(1);
  await edit("客户接口", base.name, { 厚度: 10, 宽度: 30 }, 1);
  await button(page, "返回零件主线").click();
  await expect(banner).toHaveText("已保存 · 修订 1");
  expect((await get(`/api/projects/${base.id}`)).current_revision).toBe(1);
  expect((await get(`/api/projects/${downstream.id}`)).current_revision).toBe(1);
  await showBranches();
  for (const title of ["机加工", "客户接口"]) {
    await panel.getByRole("checkbox", { name: "合并分支 " + title, exact: true }).check();
  }
  await button(page, "生成合并预览").click();
  const conflict = panel.getByRole("combobox", { name: `${base.name} · /parameters/thickness`, exact: true });
  await conflict.selectOption({ label: "机加工 · 7" });
  await button(page, "生成合并预览").click();
  const binding = panel.getByRole("combobox", { name: `${downstream.name} · profile · Interface`, exact: true });
  await expect(button(page, "确认合并到主线")).toHaveCount(0);
  await binding.selectOption("adopt");
  await button(page, "生成合并预览").click();
  await expect(panel.getByText(`${base.name} · 目标修订 2 · 30 × 10 × 7 mm`, { exact: true })).toBeVisible();
  const pending = page.waitForResponse(response => response.url().endsWith(endpoint + "/merge") && response.request().method() === "POST");
  await button(page, "确认合并到主线").click();
  const result = await pending;
  expect(result.status(), await result.text()).toBe(201);
  const merge = await result.json();
  await expect(panel.getByText("已合并到主线 · 2 个零件", { exact: true })).toBeVisible();
  const restored = await post(endpoint + "/merge", result.request().postDataJSON());
  expect(restored.id).toBe(merge.id);
  const pinned = await get(endpoint + "/merge/" + merge.id);
  expect(pinned.selection.links[downstream.id].profile).toBe("adopt");
  expect(pinned.selection.heads).toEqual({ [base.id]: 1, [downstream.id]: 1 });
  const source = await revision(request, base.id, 2), frame = await revision(request, downstream.id, 2);
  expect(source.document.parameters).toEqual({ width: 30, thickness: 7 });
  expect(frame.document.features[0].support).toMatchObject({ project_id: base.id, revision: 2 });
  expect(frame.measurements.minimum[2]).toBeCloseTo(8, 5);
  expect(frame.measurements.maximum[2]).toBeCloseTo(11, 5);
  expect((await revision(request, downstream.id, 1)).document.features[0].support.revision).toBe(1);
  const stage = pinned.selection.branches.find((item: { version: number }) => item.version === 2);
  expect((await get(endpoint + `/${stage.id}/parts/${downstream.id}?version=1`)).document.parameters.thickness).toBe(2);
  const stale = await post(endpoint + "/merge/preview", pinned.selection, 409);
  expect(stale.detail.message).toContain("主线已变为修订 2");
});

test("E67H resolves mutually exclusive assembly options and freezes the exact merged configuration", async ({ page, request }) => {
  test.setTimeout(195_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const reviewer = process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor";
  const checker = { Authorization: "Bearer " + process.env.VIBE_TEST_EDITOR };
  expect(process.env.VIBE_TEST_EDITOR).toBeTruthy();
  const nonce = randomUUID().slice(0, 8);
  async function post(path: string, data: object, status = 201, auth = headers) {
    const response = await request.post(path, { headers: auth, data });
    expect(response.status(), await response.text()).toBe(status);
    return response.json();
  }
  async function get(path: string) {
    const response = await request.get(path, { headers });
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  }
  const project = await post("/api/projects", { name: "E67H 配置总装 " + nonce });
  const cover = await post("/api/projects", { name: "E67H 选配盖板 " + nonce });
  const root = `/api/projects/${project.id}`;
  const document = (width: number, thickness: number) => ({ parameters: { width, thickness },
    features: [{ kind: "sketch", id: "profile", profiles: [{ kind: "rectangle", width: { parameter: "width" }, height: 10 }] },
      { kind: "extrude", id: "body", sketch: "profile", distance: { parameter: "thickness" } }], outputs: ["body"] });
  await post(root + "/revisions", { base_revision: 0, command_id: randomUUID(), document: document(20, 4) });
  await post(`/api/projects/${cover.id}/revisions`, { base_revision: 0, command_id: randomUUID(), document: document(8, 2) });
  const branches = await Promise.all(["强度改版", "接口加宽"].map(name =>
    post(root + "/change-branches", { name, parts: { [project.id]: 1 }, command_id: randomUUID() })));
  for (const [index, branch] of branches.entries()) {
    await post(`${root}/change-branches/${branch.id}/parts/${project.id}`, { version: 0, command_id: randomUUID(),
      document: index === 0 ? document(20, 7) : document(30, 4) });
  }
  const merged = await post(root + "/change-branches/merge", { command_id: randomUUID(),
    branches: branches.map(branch => ({ id: branch.id, version: 1 })), heads: { [project.id]: 1 } });
  const assembly = await post(root + "/assemblies", { name: "可选配置整机" });
  const path = root + "/assemblies/" + assembly.id;
  const part = (id: string, revision: number) => ({ kind: "part", project_id: id, revision });
  await post(path + "/revisions", { base_revision: 0, command_id: randomUUID(), document: { instances: [
    { id: "base", name: "底板", fixed: true, source: part(project.id, 1) },
    { id: "cover", name: "盖板", fixed: true, translation: [0, 0, 12], source: part(cover.id, 1) },
  ] } });
  const drawing = await post(root + "/drawings", { name: "可选配置工程图" });
  await post(root + "/members", { member: reviewer, role: "editor" }, 200);
  await post(`/api/projects/${cover.id}/members`, { member: reviewer, role: "viewer" }, 200);
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByRole("combobox", { name: "打开项目", exact: true }).selectOption(project.id);
  await button(page, "装配").click();
  await page.getByRole("combobox", { name: "打开装配", exact: true }).selectOption(assembly.id);
  const bench = page.getByRole("region", { name: "装配工作台", exact: true });
  await expect(bench.locator(".saved-state")).toHaveText("已保存 · 装配修订 1");
  await page.getByText("装配变体配置", { exact: true }).click();
  const variants = bench.getByRole("region", { name: "装配变体配置", exact: true });
  await variants.getByRole("textbox", { name: "配置编码", exact: true }).fill("Production");
  await variants.getByRole("combobox", { name: "采用分支合并", exact: true }).selectOption(merged.id);
  await button(page, "添加选项组").click();
  await button(page, "添加选项组").click();
  const design = variants.getByRole("group", { name: "选项组 1", exact: true });
  const delivery = variants.getByRole("group", { name: "选项组 2", exact: true });
  await design.getByRole("textbox", { name: "选项组名称", exact: true }).fill("设计");
  await design.locator("summary").filter({ hasText: /^选项 1$/ }).click();
  const production = design.getByRole("group", { name: "选项 1 定义", exact: true });
  await production.getByRole("textbox", { name: "选项名称", exact: true }).fill("量产");
  await production.getByRole("combobox", { name: "底板 组件处理", exact: true }).selectOption("replace");
  await production.getByRole("spinbutton", { name: "底板 替代修订", exact: true }).fill("2");
  await delivery.getByRole("textbox", { name: "选项组名称", exact: true }).fill("交付");
  await delivery.locator("summary").filter({ hasText: /^选项 1$/ }).click();
  const minimal = delivery.getByRole("group", { name: "选项 1 定义", exact: true });
  await minimal.getByRole("textbox", { name: "选项名称", exact: true }).fill("无盖");
  await minimal.getByRole("combobox", { name: "盖板 组件处理", exact: true }).selectOption("remove");
  await delivery.locator("summary").filter({ hasText: /^选项 2$/ }).click();
  await delivery.getByRole("group", { name: "选项 2 定义", exact: true }).getByRole("textbox", { name: "选项名称" }).fill("有盖");
  await button(page, "添加配置规则").click();
  await button(page, "添加配置规则").click();
  const exclusive = variants.getByRole("group", { name: "配置规则 2", exact: true });
  await exclusive.getByRole("combobox", { name: "规则关系", exact: true }).selectOption("excludes");
  await exclusive.getByRole("combobox", { name: "规则涉及的选项", exact: true }).selectOption({ label: "交付 / 有盖" });
  await design.getByRole("combobox", { name: "选定选项", exact: true }).selectOption({ label: "量产" });
  const finish = delivery.getByRole("combobox", { name: "选定选项", exact: true });
  await finish.selectOption({ label: "有盖" });
  await button(page, "预览解析配置").click();
  await expect(variants.getByRole("alert")).toContainText("必须搭配");
  expect((await get(path)).current_revision).toBe(1);
  await finish.selectOption("");
  await button(page, "预览解析配置").click();
  await expect(variants.getByText("1 个来源替换 · 1 个组件移除", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(variants.getByText("设计 / 量产、交付 / 无盖", { exact: true })).toBeVisible();
  await button(page, "保存解析配置").click();
  await expect(bench.locator(".saved-state")).toHaveText("已保存 · 装配修订 2");
  const configured = await get(path + "/revisions/2");
  expect(configured.document.instances).toHaveLength(1);
  expect(configured.document.instances[0].source).toEqual(part(project.id, 2));
  expect(configured.measurements.size[0]).toBeCloseTo(30, 5);
  const evidence = await get(path + "/revisions/2/configuration");
  expect(evidence.merged_parts).toEqual([part(project.id, 2)]);
  expect(evidence.merge_branches).toHaveLength(2);
  expect((await get(path + "/revisions/1")).document.instances).toHaveLength(2);
  const sheet = root + "/drawings/" + drawing.id;
  await post(sheet + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    title: "量产图纸", source: { kind: "assembly", assembly_id: assembly.id, revision: 2 }, views: [{ id: "top", kind: "top" }],
  } });
  const publication = root + "/engineering-releases";
  const invalid = await post(publication, { drawing_id: drawing.id, drawing_revision: 1, reviewers: [reviewer], command_id: randomUUID(),
    effectivity: { configuration: "Incorrect", starts_on: "2026-11-01", ends_on: "2026-12-31", first_serial: 1, last_serial: 50 } }, 409);
  expect(invalid.detail.message).toContain("Production");
  await button(page, "工程图").click();
  await page.getByRole("combobox", { name: "打开图纸", exact: true }).selectOption(drawing.id);
  await page.getByText("发布会签", { exact: true }).click();
  const reviews = page.getByRole("region", { name: "发布会签", exact: true });
  await expect(reviews.getByText("装配配置 Production", { exact: true })).toBeVisible();
  await reviews.getByRole("checkbox", { name: reviewer, exact: true }).check();
  await reviews.getByRole("checkbox", { name: "限定发布生效范围", exact: true }).check();
  await expect(reviews.getByRole("textbox", { name: "配置编码", exact: true })).toHaveValue("Production");
  await reviews.getByLabel("生效起日", { exact: true }).fill("2026-11-01");
  await reviews.getByLabel("生效止日", { exact: true }).fill("2026-12-31");
  await reviews.getByLabel("起始序列号", { exact: true }).fill("1");
  await reviews.getByLabel("终止序列号", { exact: true }).fill("50");
  const submitted = page.waitForResponse(response => response.url().endsWith(publication) && response.request().method() === "POST");
  await button(page, "提交会签").click();
  const sent = await submitted;
  expect(sent.status(), await sent.text()).toBe(201);
  const record = await sent.json();
  await post(`${publication}/${record.id}/vote`, { decision: "approve", note: "核对量产配置", command_id: randomUUID() }, 200, checker);
  await expect(reviews.getByRole("status", { name: "会签状态" })).toHaveText("会签通过");
  await button(page, "冻结并生成交付包").click();
  await expect(button(page, "下载冻结交付包")).toBeVisible({ timeout: 75_000 });
  const downloaded = page.waitForEvent("download");
  await button(page, "下载冻结交付包").click();
  const archive = unzipSync(await readFile((await (await downloaded).path())!));
  const manifest = JSON.parse(Buffer.from(archive["manifest.json"]).toString());
  expect(manifest.assembly.revision).toBe(2);
  expect(manifest.configuration).toEqual(evidence);
  expect(manifest.configuration.selection.merge.id).toBe(merged.id);
  expect(manifest.configuration.selection.rules.map((rule: { relation: string }) => rule.relation)).toEqual(["requires", "excludes"]);
  expect(Object.keys(archive).some(name => name.endsWith(".step"))).toBe(true);
  const [designGroup, deliveryGroup] = evidence.selection.groups;
  const alternate = await post(path + "/configuration", { base_revision: 2, command_id: randomUUID(), selection: {
    ...evidence.selection, code: "Prototype", merge: null,
    selected: { [designGroup.id]: designGroup.options[1].id, [deliveryGroup.id]: deliveryGroup.options[1].id },
  } });
  expect(alternate.revision).toBe(3);
  expect(alternate.document.instances.map((item: { source: { revision: number } }) => item.source.revision)).toEqual([1, 1]);
  expect(await get(path + "/revisions/2/configuration")).toEqual(evidence);
  expect((await get(`${publication}/effective?assembly=${assembly.id}&configuration=Production&on=2026-12-01&serial=25`)).id).toBe(record.id);
});
