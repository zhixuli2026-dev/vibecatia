import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, enter, newPart, requireTestDeployment, revision, save } from "./support";

test("E06 preserves a legacy part and adds an independent part to its project", async ({ page, request }) => {
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const name = "E06 旧项目 " + randomUUID().slice(0, 8);
  const initial = await request.post("/api/projects", { headers, data: { name } });
  expect(initial.status()).toBe(201);
  const root = (await initial.json()).id;
  for (const [index, width] of [80, 90].entries()) {
    const write = await request.post(`/api/projects/${root}/revisions`, {
      headers,
      data: { command_id: randomUUID(), base_revision: index, document: {
        features: [
          { id: "legacy_outline", kind: "sketch", profiles: [{ kind: "rectangle", width, height: 50 }] },
          { id: "legacy_part", kind: "extrude", sketch: "legacy_outline", distance: 6 },
        ],
        outputs: ["legacy_part"],
      } },
    });
    expect(write.status()).toBe(201);
  }

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(root);
  await expect(page.getByText("已保存 · 修订 2", { exact: true })).toBeVisible();
  const parts = page.getByLabel("零件文档", { exact: true });
  await expect(parts).toHaveValue(root);
  const secondName = "独立安装件";
  await page.getByRole("textbox", { name: "新零件名称" }).fill(secondName);
  await button(page, "添加零件").click();
  await expect(page.locator(".project-heading")).toHaveText(secondName);
  const second = await parts.inputValue();
  expect(second).not.toBe(root);
  await button(page, "安装板模板").click();
  const saved = await save(page, second, 1);
  expect(saved.measurements.size).toEqual([80, 50, 6]);
  expect((await revision(request, root, 2)).measurements.size).toEqual([90, 50, 6]);
  expect((await revision(request, root, 1)).measurements.size).toEqual([80, 50, 6]);
  await page.reload();
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(root);
  await parts.selectOption(second);
  await expect(page.getByText("已保存 · 修订 1", { exact: true })).toBeVisible();
  await expect(page.locator(".feature-list").getByText("mounting_holes", { exact: true })).toBeVisible();
  await parts.selectOption(root);
  await expect(page.locator(".feature-list").getByText("legacy_part", { exact: true })).toBeVisible();
});

function bearer(token: string) {
  return { Authorization: "Bearer " + token };
}

async function createMember(request: APIRequestContext, project: string, member: string, role: string | null) {
  const changed = await request.post(`/api/projects/${project}/members`, {
    headers: bearer(requireTestDeployment()), data: { member, role },
  });
  expect(changed.status(), await changed.text()).toBe(200);
}

async function secondPart(page: Page, name: string) {
  await page.getByRole("textbox", { name: "新零件名称" }).fill(name);
  await button(page, "添加零件").click();
  await expect(page.locator(".project-heading")).toHaveText(name);
  return page.getByLabel("零件文档", { exact: true }).inputValue();
}

test("E22 shares child geometry and blocks old links after access is revoked", async ({ page, browser, request }) => {
  const viewer = process.env.VIBE_TEST_VIEWER;
  const editor = process.env.VIBE_TEST_EDITOR;
  test.skip(!viewer || !editor, "Requires the isolated editor and viewer identities.");
  await enter(page);
  const root = await newPart(page, "E22 访问权限 " + randomUUID().slice(0, 8));
  const part = await secondPart(page, "共享安装板");
  await button(page, "安装板模板").click();
  await save(page, part, 1);
  const path = "/api/projects/" + part;
  const snapshot = await revision(request, part, 1);
  expect((await request.get(path, { headers: bearer(editor!) })).status()).toBe(404);
  await createMember(request, root, process.env.VIBE_TEST_VIEWER_NAME ?? "qa_viewer", "viewer");
  await createMember(request, root, process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor", "editor");

  const viewerContext = await browser.newContext({ baseURL: process.env.VIBE_TEST_URL });
  try {
    await viewerContext.addInitScript(value => sessionStorage.setItem("vibecatia-token", value), viewer!);
    const viewerPage = await viewerContext.newPage();
    await viewerPage.goto("/");
    await button(viewerPage, "打开列表").click();
    await viewerPage.getByLabel("打开项目", { exact: true }).selectOption(root);
    await viewerPage.getByLabel("零件文档", { exact: true }).selectOption(part);
    await expect(viewerPage.getByRole("region", { name: "只读零件" })).toBeVisible();
    await expect(button(viewerPage, "保存修订")).toHaveCount(0);
    const downloaded = viewerPage.waitForEvent("download");
    await button(viewerPage, "下载只读修订").click();
    const file = await downloaded;
    expect((await readFile((await file.path())!)).subarray(0, 13).toString()).toBe("ISO-10303-21;");
    expect((await request.post(path + "/revisions", { headers: bearer(viewer!), data: {
      command_id: randomUUID(), base_revision: 1, document: snapshot.document,
    } })).status()).toBe(403);

    const threadId = randomUUID();
    const created = await request.post("/api/design/threads", { headers: bearer(editor!),
      data: { id: threadId, title: "编辑者私有对话", project_id: root } });
    expect(created.status()).toBe(201);
    expect((await request.get("/api/design/threads/" + threadId, { headers: bearer(requireTestDeployment()) })).status()).toBe(404);

    await createMember(request, root, process.env.VIBE_TEST_VIEWER_NAME ?? "qa_viewer", null);
    await button(viewerPage, "下载只读修订").click();
    await expect(viewerPage.getByRole("alert")).toBeVisible();
    expect((await request.get(path + "/revisions/1/export/step", { headers: bearer(viewer!) })).status()).toBe(404);
    await createMember(request, root, process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor", null);
    expect((await request.get("/api/design/threads/" + threadId, { headers: bearer(editor!) })).status()).toBe(404);
  } finally {
    await viewerContext.close();
  }
});

test("E24 round-trips all grouped native parts in a project package and recovers from an invalid archive", async ({ page, browser, request }) => {
  const editor = process.env.VIBE_TEST_EDITOR;
  test.skip(!editor, "Requires an isolated second identity.");
  await enter(page);
  const title = "E24 双零件归档 " + randomUUID().slice(0, 8);
  const original = await newPart(page, title);
  await button(page, "安装板模板").click();
  await save(page, original, 1);
  const child = await secondPart(page, "附属零件");
  await button(page, "安装板模板").click();
  await save(page, child, 1);
  await page.getByText("项目包", { exact: true }).click();
  const pending = page.waitForEvent("download");
  await button(page, "下载已保存项目包").click();
  const exported = await pending;
  const bytes = await readFile((await exported.path())!);
  expect(bytes.subarray(0, 2).toString()).toBe("PK");

  const importContext = await browser.newContext({ baseURL: process.env.VIBE_TEST_URL });
  try {
    await importContext.addInitScript(value => sessionStorage.setItem("vibecatia-token", value), editor!);
    const target = await importContext.newPage();
    await target.goto("/");
    const input = target.getByLabel("VibeCATIA 项目包", { exact: true });
    await input.setInputFiles({ name: "invalid.vibecatia", mimeType: "application/octet-stream", buffer: Buffer.from("invalid") });
    await expect(target.getByRole("alert")).toContainText(/项目包|压缩|归档/);
    const importing = target.waitForResponse(response => response.url().endsWith("/api/projects/import-package"));
    await input.setInputFiles({ name: "valid.vibecatia", mimeType: "application/octet-stream", buffer: bytes });
    const imported = await importing;
    expect(imported.status(), await imported.text()).toBe(201);
    const newRoot = await imported.json();
    expect(newRoot.id).not.toBe(original);
    await expect(target.locator(".project-heading")).toHaveText(newRoot.name);
    const list = await request.get(`/api/projects/${newRoot.id}/parts`, { headers: bearer(editor!) });
    const reopened = await list.json();
    expect(reopened).toHaveLength(2);
    const newPart = reopened.find((part: { name: string }) => part.name === "附属零件");
    expect(newPart.id).not.toBe(child);
    await target.getByLabel("零件文档", { exact: true }).selectOption(newPart.id);
    await expect(target.locator(".feature-list").getByText("mounting_holes", { exact: true })).toBeVisible();
    const copied = await request.get(`/api/projects/${newPart.id}/revisions/1`, { headers: bearer(editor!) });
    expect((await copied.json()).measurements.size).toEqual([80, 50, 6]);
  } finally {
    await importContext.close();
  }
});
