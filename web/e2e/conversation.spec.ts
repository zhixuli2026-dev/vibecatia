import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { createHash, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { unzipSync } from "three/addons/libs/fflate.module.js";
import { button, designTurns, enter, requireTestDeployment, revision, save } from "./support";

async function send(page: Page, prompt: string) {
  const composer = page.getByRole("textbox", { name: "设计要求" });
  await composer.fill(prompt);
  await expect(button(page, "发送")).toBeEnabled({ timeout: 25_000 });
  const submitted = page.waitForResponse(response => response.request().method() === "POST" &&
    /\/api\/design\/threads\/[a-f0-9-]+\/turns$/.test(response.url()), { timeout: 25_000 });
  await composer.press("Enter");
  const result = await submitted;
  expect(result.status()).toBe(202);
  return result.json();
}

const lastTurn = (page: Page) => designTurns(page).last();
const auth = () => ({ Authorization: "Bearer " + requireTestDeployment() });
const isFixture = () => process.env.VIBE_E2E_FIXTURE_MODEL === "1";

async function login(page: Page) {
  await page.goto("/");
  await page.getByLabel("访问令牌", { exact: true }).fill(requireTestDeployment());
  await button(page, "进入项目").click();
  await expect(page.getByRole("textbox", { name: "设计要求" })).toBeVisible();
}

async function read(request: APIRequestContext, path: string) {
  const response = await request.get(path, { headers: auth(), maxRetries: 2 });
  expect(response.ok()).toBe(true);
  return response.json();
}

async function post(request: APIRequestContext, path: string, data: unknown, status = 201) {
  const response = await request.post(path, { headers: auth(), data });
  expect(response.status(), await response.text()).toBe(status);
  return response.json();
}

const plate = (width: number) => ({
  features: [
    { kind: "sketch", id: "outline", profiles: [{ kind: "rectangle", width, height: 50 }] },
    { kind: "extrude", id: "body", sketch: "outline", distance: 6 },
  ],
  outputs: ["body"],
});

test("E01 E02 E20 resumes the original clarification and candidate across browsers and saves once", async ({ page, browser, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  await login(page);
  const first = await send(page, "做一套能滑动的导轨工装");
  await expect(lastTurn(page)).toContainText("请确认导轨行程和长度单位");
  await expect(lastTurn(page).getByLabel("几何和工艺依据")).toContainText("待核对 导轨行程和长度单位");
  await page.reload();
  await expect(lastTurn(page)).toContainText("底座多大？");
  const second = await send(page, "底座 80 × 50 × 6 mm，导轨行程 24 mm。从空白开始先做底座。");
  expect(second.thread_id).toBe(first.thread_id);
  const threadPath = "/api/design/threads/" + first.thread_id;
  await expect(lastTurn(page).getByRole("button", { name: "确认并保存" })).toBeEnabled();
  const before = await read(request, threadPath);
  const id = before.project_id;
  expect((await read(request, "/api/projects/" + id)).current_revision).toBe(0);

  await page.context().setOffline(true);
  await expect(lastTurn(page)).toContainText("先建底座");
  await page.context().setOffline(false);
  const otherContext = await browser.newContext({ baseURL: process.env.VIBE_TEST_URL });
  try {
    const other = await otherContext.newPage();
    await login(other);
    await other.getByLabel("打开设计对话", { exact: true }).selectOption(first.thread_id);
    await expect(lastTurn(other).getByRole("button", { name: "确认并保存" })).toBeEnabled();
    const duplicate = await post(request, threadPath + "/turns", { id: second.id, prompt: second.prompt }, 202);
    expect(duplicate.id).toBe(second.id);
    await lastTurn(other).getByRole("button", { name: "确认并保存" }).click();
    await expect(lastTurn(other)).toContainText("已保存 · 修订 1");
    const saved = await read(request, threadPath);
    const candidate = saved.turns[1].result.commit.candidate;
    await post(request, threadPath + "/turns/" + second.id + "/confirm", { candidate }, 200);
    expect((await read(request, "/api/projects/" + id + "/revisions")).length).toBe(1);
    expect((await revision(request, id, 1)).measurements.size).toEqual([80, 50, 6]);
  } finally {
    await otherContext.close();
  }
});

test("E20 discards a preview and saves exactly one validated revision on explicit request", async ({ page, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  const p = await post(request, "/api/projects", { name: "E20 确认方式 " + randomUUID().slice(0, 8) });
  const base = "/api/projects/" + p.id;
  await post(request, base + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  const prompt = "E18 把当前底座宽度改为 85 mm";
  const first = await send(page, prompt);
  await lastTurn(page).getByRole("button", { name: "舍弃方案", exact: true }).click();
  await expect(lastTurn(page)).toContainText("已舍弃方案");
  expect((await read(request, base)).current_revision).toBe(1);

  const direct = page.getByRole("checkbox", { name: "校验通过后直接保存" });
  await direct.check();
  const deliveryPrompt = prompt + "。保存后导出 STEP 和 IGES。";
  const second = await send(page, deliveryPrompt);
  await expect(lastTurn(page)).toContainText("已保存 · 修订 2");
  await expect(lastTurn(page).getByRole("button", { name: "下载 STEP", exact: true })).toBeVisible();
  await expect(lastTurn(page).getByRole("button", { name: "下载 IGES", exact: true })).toBeVisible();
  await expect(direct).not.toBeChecked();
  expect(second.thread_id).toBe(first.thread_id);
  expect(second.context.save_when_valid).toBe(true);
  const path = "/api/design/threads/" + second.thread_id;
  await post(request, path + "/turns", { id: second.id, prompt: deliveryPrompt, part: second.context.part, save_when_valid: true }, 202);
  const result = await read(request, path);
  expect(result.turns[0].state).toBe("cancelled");
  expect(result.turns[1].result.commit.revision).toBe(2);
  expect(await read(request, base + "/revisions")).toHaveLength(2);
  expect((await revision(request, p.id, 2)).measurements.size).toEqual([85, 50, 6]);
});

test("E05 publishes a part and drawing group atomically when the second document is stale", async ({ page, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  const p = await post(request, "/api/projects", { name: "E05 双文档 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + p.id;
  await post(request, root + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  const drawing = await post(request, root + "/drawings", { name: "E05 工程图" });
  const drawingPath = root + "/drawings/" + drawing.id;
  const sheet = { title: "初始图纸", source: { kind: "part", project_id: p.id, revision: 1 }, paper: "A3",
    views: [{ id: "top", kind: "top" }, { id: "front", kind: "front" }] };
  await post(request, drawingPath + "/revisions", { command_id: randomUUID(), base_revision: 0, document: sheet });

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  const planned = await send(page, "E05 同时把零件改宽并更新图纸标题");
  const group = lastTurn(page).getByRole("button", { name: "应用全部" });
  const drawingPreview = lastTurn(page).getByRole("button", { name: "查看E05 工程图" });
  await expect(group).toBeEnabled();
  await drawingPreview.click();
  await expect(page.getByRole("img", { name: "工程图纸预览" })).toBeVisible();

  const stalePart = p.id.localeCompare(drawing.id) > 0;
  const conflictPath = stalePart ? root : drawingPath;
  const unaffectedPath = stalePart ? drawingPath : root;
  const unchanged = await read(request, unaffectedPath + "/revisions/1");
  await post(request, conflictPath + "/revisions", { command_id: randomUUID(), base_revision: 1,
    document: stalePart ? plate(85) : { ...sheet, title: "另一会话已更新" } });
  await group.click();
  await expect(page.getByRole("alert")).toContainText("已更新到修订 2");
  expect((await read(request, unaffectedPath)).current_revision).toBe(1);
  expect((await read(request, unaffectedPath + "/revisions/1")).document).toEqual(unchanged.document);
  const result = await read(request, "/api/design/threads/" + planned.thread_id);
  expect(result.turns[0].result.commit).toBeUndefined();

  await send(page, "E05 同时把零件改宽并更新图纸标题");
  await group.click();
  await expect(lastTurn(page)).toContainText("已保存 E05 工程图");
  const partNumber = stalePart ? 3 : 2;
  const drawingNumber = stalePart ? 2 : 3;
  expect((await revision(request, p.id, partNumber)).measurements.size).toEqual([90, 50, 6]);
  expect((await read(request, drawingPath + "/revisions/" + drawingNumber)).document.title).toBe("已审图纸");
});

test("E18 persists an invalid-plan diagnosis and recovers in the same dialogue", async ({ page, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  const p = await post(request, "/api/projects", { name: "E18 错误恢复 " + randomUUID().slice(0, 8) });
  await post(request, "/api/projects/" + p.id + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  await send(page, "E18 无效几何");
  await expect(lastTurn(page)).toContainText("模型方案未通过几何或命令校验");
  expect((await read(request, "/api/projects/" + p.id)).current_revision).toBe(1);
  await lastTurn(page).getByRole("button", { name: "编辑后重试" }).click();
  await expect(page.getByRole("textbox", { name: "设计要求" })).toHaveValue("E18 无效几何");
  await send(page, "E18 把当前底座宽度改为 85 mm");
  await confirmChange(page, 2);
  expect((await revision(request, p.id, 2)).measurements.size).toEqual([85, 50, 6]);
});

test("E18 retains selected geometry and permits manual work after a model timeout or missing configuration", async ({ page, request }) => {
  const configured = isFixture();
  test.skip(!configured && process.env.VIBE_E2E_NO_MODEL !== "1", "Requires controlled model timeout or an isolated deployment with no model configured.");
  // The fixture intentionally consumes a full model deadline before recovery and the manual edit.
  test.setTimeout(configured ? 210_000 : 145_000);
  const p = await post(request, "/api/projects", { name: "E18 手工续接 " + randomUUID().slice(0, 8) });
  const path = "/api/projects/" + p.id;
  await post(request, path + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await page.locator(".feature-list").getByText("body", { exact: true }).click();
  await button(page, "设计对话").click();
  await expect(button(page, "移除 特征 body")).toBeVisible();
  const prompt = configured ? "E18 请求超时" : "把选中的拉伸厚度改为 8 mm";
  const submitted = await send(page, prompt);
  expect(submitted.context.part).toMatchObject({ revision: 1, selections: [{ kind: "feature", source: "body" }] });
  await expect(lastTurn(page)).toContainText(configured ? "模型服务响应超时" : "模型服务尚未配置", { timeout: 78_000 });
  await lastTurn(page).getByRole("button", { name: "编辑后重试" }).click();
  await expect(page.getByRole("textbox", { name: "设计要求" })).toHaveValue(prompt);
  expect((await read(request, path)).current_revision).toBe(1);
  if (configured) {
    await send(page, "E18 把当前底座宽度改为 85 mm");
    await confirmChange(page, 2);
  }
  await button(page, "打开零件工作台").click();
  await page.locator(".feature-list").getByText("body", { exact: true }).click();
  await button(page, "编辑特征").click();
  await page.getByLabel("拉伸距离 mm", { exact: true }).fill("8");
  await button(page, "应用特征").click();
  const manual = await save(page, p.id, configured ? 3 : 2);
  expect(manual.measurements.size).toEqual([configured ? 85 : 80, 50, 8]);
  await button(page, "设计对话").click();
  const messages = await read(request, "/api/design/threads/" + submitted.thread_id);
  expect(messages.turns[0]).toMatchObject({ state: "failed", prompt, context: { part: submitted.context.part } });
});

test("E18 a real model clarifies an invalid unit and resumes the selected feature once corrected", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires a real model service.");
  test.setTimeout(210_000);
  const p = await post(request, "/api/projects", { name: "E18 单位核对 " + randomUUID().slice(0, 8) });
  const path = "/api/projects/" + p.id;
  await post(request, path + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await page.locator(".feature-list").getByText("body", { exact: true }).click();
  await button(page, "设计对话").click();
  const blocked = await send(page, "把选中的拉伸厚度设为 8°。如果厚度单位不对，请先向我确认单位，无需生成模型。");
  const thread = "/api/design/threads/" + blocked.thread_id;
  await expect(lastTurn(page).locator(".conversation-response")).toContainText(/单位|毫米|mm|角度/, { timeout: 85_000 });
  const before = await read(request, thread);
  expect(before.turns[0]).toMatchObject({ state: "ready", result: { action: "clarify" },
    context: { part: { revision: 1, selections: [{ kind: "feature", source: "body" }] } } });
  expect((await read(request, path)).current_revision).toBe(1);
  await send(page, "更正，刚才说的厚度是 8 mm。编辑原来的拉伸特征，不改变草图和外轮廓，其它参数保持原值。");
  await confirmChange(page, 2);
  expect((await revision(request, p.id, 2)).measurements.size).toEqual([80, 50, 8]);
});

test("E16 compares measured alternatives and reopens the unchosen geometry", async ({ page, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  const p = await post(request, "/api/projects", { name: "E16 孔径对比 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + p.id;
  const initial = plate(80);
  await post(request, root + "/revisions", { command_id: randomUUID(), base_revision: 0,
    document: { parameters: { hole_diameter: 6 }, features: [...initial.features, {
      id: "four_holes", kind: "holes", body: "body", diameter: { parameter: "hole_diameter" },
      centers: [[-30, -15], [30, -15], [-30, 15], [30, 15]],
    }], outputs: ["four_holes"] } });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  const turn = await send(page, "E16 比较四孔的 Ø8 mm 和 Ø10 mm 方案");
  const first = lastTurn(page).getByRole("region", { name: "孔径 Ø8" });
  const second = lastTurn(page).getByRole("region", { name: "孔径 Ø10" });
  await expect(first.getByText("体积")).toBeVisible();
  await expect(second.getByText("体积")).toBeVisible();
  const path = "/api/design/threads/" + turn.thread_id;
  const stored = await read(request, path);
  const [small, large] = stored.turns[0].result.candidates;
  expect(small.id).not.toBe(large.id);
  expect(small.measurements.volume - large.measurements.volume).toBeCloseTo(216 * Math.PI, 5);
  await first.getByRole("button", { name: "查看孔径 Ø8" }).click();
  await first.getByRole("button", { name: "确认并保存" }).click();
  await expect(lastTurn(page)).toContainText("已保存 · 修订 2");
  expect((await revision(request, p.id, 2)).document.parameters.hole_diameter).toBe(8);
  await second.getByRole("button", { name: "查看孔径 Ø10" }).click();
  await expect(page.getByRole("heading", { name: /孔径 Ø10 · 方案回看$/ })).toBeVisible();
  await expect(lastTurn(page).getByRole("button", { name: "确认并保存" })).toHaveCount(0);
  const after = await read(request, root + "/revisions");
  expect(after).toHaveLength(2);
});

test("E30 a superseded assembly turn cannot replace the newer measured result", async ({ page, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  const p = await post(request, "/api/projects", { name: "E30 临时装配 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + p.id;
  await post(request, root + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  const assembly = await post(request, root + "/assemblies", { name: "E30 总装" });
  const assemblyPath = root + "/assemblies/" + assembly.id;
  const source = { kind: "part", project_id: p.id, revision: 1 };
  await post(request, assemblyPath + "/revisions", { command_id: randomUUID(), base_revision: 0, document: { instances: [
    { id: "base", name: "底座", source, translation: [0, 0, 0], fixed: true },
    { id: "stop", name: "挡块", source, translation: [83, 0, 0], fixed: true },
  ] } });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  const first = await send(page, "E30 把挡块挪开");
  await expect(lastTurn(page)).toContainText("正在规划设计");
  await send(page, "E30 先别改，检查已保存总装的间隙");
  await expect(lastTurn(page)).toContainText("间隙 3 mm");
  await expect(page.getByText("已由更新的要求接替", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "确认并保存", exact: true })).toHaveCount(0);
  // The model fixture sends the superseded proposal after 4.2 seconds.
  await page.waitForTimeout(4500);
  expect(await read(request, assemblyPath + "/agent/proposals")).toHaveLength(1);
  const record = await read(request, "/api/design/threads/" + first.thread_id);
  expect(record.turns[0].state).toBe("superseded");
  expect(record.turns[0].result).toBeNull();
  expect(record.turns[1].result.base_revision).toBe(1);
  expect(record.turns[1].result.measurements.proximity.gap_mm).toBeCloseTo(3, 6);
  expect((await read(request, assemblyPath)).current_revision).toBe(1);
});

test("E26 keeps keyboard and Chinese composition usable at 390 pixels through cancel and delivery", async ({ page }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page);
  const composer = page.getByRole("textbox", { name: "设计要求" });
  await composer.fill("正在组字");
  await composer.evaluate(element => {
    element.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
    element.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", isComposing: true, bubbles: true }));
    element.dispatchEvent(new CompositionEvent("compositionend", { data: "正在组字", bubbles: true }));
  });
  await expect(composer).toHaveValue("正在组字");
  await expect(page.getByRole("list", { name: "设计消息" }).getByText("正在组字", { exact: true })).toHaveCount(0);
  await composer.press("Tab");
  await expect(button(page, "添加几何文件")).toBeFocused();
  expect(await button(page, "添加几何文件").evaluate(element => getComputedStyle(element).outlineStyle)).not.toBe("none");
  await composer.fill("");
  await send(page, "E26 取消这个等待中的要求");
  const cancel = lastTurn(page).getByRole("button", { name: "停止规划" });
  await cancel.press("Enter");
  await expect(lastTurn(page)).toContainText("已取消");
  await send(page, "E26 创建 80 mm 安装板");
  await confirmChange(page, 1);
  await expect(page.getByLabel("设计三维视口", { exact: true })).toBeVisible();
  await send(page, "E26 交付已保存的 STEP");
  const file = await fileFromTurn(page, "step");
  expect(file.subarray(0, 13).toString()).toBe("ISO-10303-21;");
  const repeated = await fileFromTurn(page, "step");
  expect(repeated.equals(file)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

test("E03 distinguishes identical assembly names by the occurrence picked in the viewport", async ({ page, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  const p = await post(request, "/api/projects", { name: "E03 同名导轨 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + p.id;
  await post(request, root + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  const a = await post(request, root + "/assemblies", { name: "同名导轨总装" });
  const path = root + "/assemblies/" + a.id;
  const base = await post(request, path + "/revisions", { command_id: randomUUID(), base_revision: 0, document: {
    instances: ["rail_left", "rail_right"].map((id, index) => ({ id, name: "导轨", fixed: true,
      translation: [index ? 60 : -60, 0, 0], source: { kind: "part", project_id: p.id, revision: 1 } })),
  } });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  await send(page, "E03 查看同名导轨总装");
  const view = page.getByLabel("设计三维视口", { exact: true });
  const mode = button(page, "拾取组件");

  async function pick(x: number) {
    await mode.click();
    await button(page, "俯视").click();
    const { width, height } = (await view.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const radius = Math.hypot(...base.measurements.size) / 2;
    const distance = radius / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const pixel = x * height / (2 * tangent * (distance - 3));
    await view.click({ position: { x: width / 2 + pixel, y: height / 2 } });
  }

  await expect(mode).toBeEnabled();
  await pick(-60);
  await expect(button(page, "移除 组件 rail_left")).toBeVisible();
  const first = await send(page, "E03 移动这个");
  expect(first.context.assembly).toMatchObject({ revision: 1, selections: [{ kind: "component", path: ["rail_left"] }] });
  await confirmChange(page, 2);
  const moved = await read(request, path + "/revisions/2");
  expect(moved.measurements.placements.rail_left.translation[0]).toBe(-58);
  expect(moved.measurements.placements.rail_right.translation[0]).toBe(60);
  await send(page, "E03 移动导轨");
  await expect(lastTurn(page)).toContainText("rail_left 或 rail_right");
  await pick(59);
  await expect(button(page, "移除 组件 rail_right")).toBeVisible();
  const chosen = await send(page, "E03 移动这个");
  expect(chosen.context.assembly.selections[0].path).toEqual(["rail_right"]);
  await confirmChange(page, 3);
  const after = await read(request, path + "/revisions/3");
  expect(after.measurements.placements.rail_left.translation[0]).toBe(-58);
  expect(after.measurements.placements.rail_right.translation[0]).toBe(62);
});

test("E21 keeps a private draft recoverable when another editor advances the model", async ({ page, browser, request }) => {
  const editorToken = process.env.VIBE_TEST_EDITOR;
  test.skip(!isFixture() || !editorToken, "Requires the isolated deterministic model and editor identity.");
  const p = await post(request, "/api/projects", { name: "E21 并行草稿 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + p.id;
  await post(request, root + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  await post(request, root + "/members", { member: process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor", role: "editor" }, 200);
  const editorAuth = { Authorization: "Bearer " + editorToken };
  const editor = await browser.newContext({ baseURL: process.env.VIBE_TEST_URL });
  try {
    await editor.addInitScript(value => sessionStorage.setItem("vibecatia-token", value), editorToken!);
    const other = await editor.newPage();
    await other.goto("/");
    await button(other, "打开列表").click();
    await other.getByLabel("打开项目", { exact: true }).selectOption(p.id);
    await button(other, "设计对话").click();
    const proposal = await send(other, "E18 把当前底座宽度改为 85 mm");
    await expect(lastTurn(other).getByRole("button", { name: "确认并保存" })).toBeEnabled();
    const editorThread = "/api/design/threads/" + proposal.thread_id;
    expect((await request.get(editorThread, { headers: auth() })).status()).toBe(404);
    await button(other, "打开零件工作台").click();
    await other.locator(".feature-list").getByText("body", { exact: true }).click();
    await button(other, "编辑特征").click();
    await other.getByLabel("拉伸距离 mm", { exact: true }).fill("9");
    await button(other, "应用特征").click();
    await expect(other.getByText("草稿已自动保存", { exact: true })).toBeVisible();
    expect(await (await request.get(root + "/draft", { headers: auth() })).json()).toBeNull();
    expect((await (await request.get(root + "/draft", { headers: editorAuth })).json()).base_revision).toBe(1);

    await enter(page);
    await button(page, "打开列表").click();
    await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
    await page.locator(".feature-list").getByText("body", { exact: true }).click();
    await button(page, "编辑特征").click();
    await page.getByLabel("拉伸距离 mm", { exact: true }).fill("7");
    await button(page, "应用特征").click();
    await button(page, "保存修订").click();
    await expect(page.getByRole("banner").getByText("已保存 · 修订 2", { exact: true })).toBeVisible();

    await button(other, "设计对话").click();
    const candidate = lastTurn(other).getByRole("button", { name: "确认并保存" });
    await lastTurn(other).getByRole("button", { name: "查看当前方案" }).click();
    await candidate.click();
    await expect(other.getByRole("alert")).toContainText("服务器已更新到修订 2");
    await other.reload();
    await button(other, "打开列表").click();
    await other.getByLabel("打开项目", { exact: true }).selectOption(p.id);
    await expect(other.getByText("可恢复的草稿 · 基于修订 1", { exact: true })).toBeVisible();
    await button(other, "恢复个人草稿").click();
    await button(other, "预览").click();
    await expect(other.getByText("80 × 50 × 9 mm", { exact: true })).toBeVisible({ timeout: 75_000 });
    expect((await revision(request, p.id, 2)).measurements.size).toEqual([80, 50, 7]);
  } finally {
    await editor.close();
  }
});

test("E08 validates assembly mates, rejects a conflicting gap and drags along the actual free axis", async ({ page, request }) => {
  test.skip(!isFixture(), "Requires the deterministic model service fixture.");
  const p = await post(request, "/api/projects", { name: "E08 配合样件 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + p.id;
  await post(request, root + "/revisions", { command_id: randomUUID(), base_revision: 0, document: plate(80) });
  const created = await post(request, root + "/assemblies", { name: "配合验证" });
  const path = root + "/assemblies/" + created.id;
  const source = { kind: "part", project_id: p.id, revision: 1 };
  await post(request, path + "/revisions", { command_id: randomUUID(), base_revision: 0, document: { instances: [
    { id: "base", name: "固定底座", source, fixed: true },
    { id: "cap", name: "活动部件", source, translation: [20, 0, 8] },
  ] } });
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(p.id);
  await button(page, "设计对话").click();
  await send(page, "E08 添加接触");
  await confirmChange(page, 2);
  const check = await post(request, path + "/revisions/2/proximity", { first: "base", second: "cap" }, 200);
  expect(check.status).toBe("contact");
  await send(page, "E08 添加平移约束");
  await confirmChange(page, 3);
  const valid = await read(request, path + "/revisions/3");
  expect(valid.measurements.constraints.degrees_of_freedom).toBe(1);
  expect(valid.measurements.placements.cap.translation[2]).toBeCloseTo(9, 6);

  await send(page, "E08 加入矛盾间距");
  await expect(lastTurn(page)).toContainText("blocked");
  expect((await read(request, path)).current_revision).toBe(3);
  await button(page, "打开装配工作台").click();
  await page.locator(".assembly-explorer .feature-list").getByRole("button", { name: /cap/ }).click();
  const workbench = page.getByRole("region", { name: "装配工作台" });
  const canvas = workbench.getByLabel("CAD 三维视口", { exact: true });
  const direction = workbench.getByLabel("拖动方向", { exact: true });
  async function drag(axis: "X" | "Y", dx: number, dy: number) {
    await button(page, "俯视").click();
    await direction.selectOption(axis);
    await button(page, "拖动组件").click();
    const box = (await canvas.boundingBox())!;
    const x = box.x + box.width / 2;
    const y = box.y + box.height / 2;
    const observed = page.waitForResponse(reply => reply.url().endsWith("/preview/drag"), { timeout: 25_000 });
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + dx, y + dy, { steps: 5 });
    await page.mouse.up();
    const issued = await observed;
    expect(issued.ok()).toBe(true);
    await expect(button(page, "拖动组件")).toBeEnabled();
    return issued.json();
  }
  const free = await drag("X", 60, 0);
  expect(Math.abs(free.drag.solved[0] - 20)).toBeGreaterThan(1);
  expect(free.drag.solved[1]).toBeCloseTo(0, 5);
  const limited = await drag("Y", 0, 60);
  expect(Math.abs(limited.drag.requested[1])).toBeGreaterThan(1);
  expect(limited.drag.solved[1]).toBeCloseTo(0, 5);
  expect(limited.drag.solved[2]).toBeCloseTo(9, 5);
  expect((await read(request, path)).current_revision).toBe(3);
});

async function confirmChange(page: Page, number: number) {
  const control = lastTurn(page).getByRole("button", { name: "确认并保存", exact: true });
  await expect(control).toBeEnabled({ timeout: 90_000 });
  await control.click();
  await expect(lastTurn(page)).toContainText("已保存 · 修订 " + number);
}

async function fileFromTurn(page: Page, format: string) {
  const pending = page.waitForEvent("download", { timeout: 95_000 });
  await lastTurn(page).getByRole("button", { name: "下载 " + format.toUpperCase(), exact: true }).click();
  const file = await pending;
  return readFile((await file.path())!);
}

test("E07 E09 E13 creates a moving nested guide assembly and delivers pinned CAD files", async ({ page, request }) => {
  test.skip(!isFixture() && process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires an isolated configured model service.");
  test.setTimeout(420_000);
  await login(page);
  const first = await send(page, "做一套能滑动的导轨工装");
  await expect(lastTurn(page).locator(".conversation-response")).toContainText(/尺寸|底座|行程/, { timeout: 80_000 });
  const taskPath = "/api/design/threads/" + first.thread_id;
  const clarification = await read(request, taskPath);
  expect(clarification.turns[0].result.action).toBe("clarify");
  async function requestResult(prompt: string, action: string, timeout = 85_000) {
    const sent = await send(page, prompt);
    let current: { state: string; result?: { action?: string; diagnostic?: unknown; message?: string } } | undefined;
    await expect.poll(async () => {
      const task = await read(request, taskPath);
      current = task.turns.find(turn => turn.id === sent.id);
      return current?.state;
    }, { timeout, intervals: [500, 1000, 1500] }).toMatch(/^(ready|failed|cancelled|superseded)$/);
    const result = current?.result;
    expect(result?.action, result?.diagnostic ? JSON.stringify(result.diagnostic) : result?.message).toBe(action);
  }
  const requirements = [
    "底座 160 × 100 × 10 mm，中心 XY 在原点，底面 Z=0，四个 Ø6.5 mm 通孔中心 (±60,±32) mm。",
    "导轨 120 × 12 × 10 mm，滑台板 42 × 68 × 8 mm，四个 Ø6.5 mm 通孔中心 (±12,±28) mm。",
    "限位挡块 12 × 20 × 10 mm。以上是各零件的最终 X、Y、Z 外形。局部 XY 居中，底面 Z=0，沿正 Z 单侧拉伸。行程 X 向 24 mm。",
    "从空白开始，在同一项目中创建四个独立零件，名称分别为安装底座、导轨、滑台板、限位挡块。先一起预览零件，后面再装配。",
  ].join("\n");
  await requestResult(requirements, "change", 125_000);
  const group = lastTurn(page).getByRole("button", { name: "应用全部" });
  await expect(group).toBeVisible({ timeout: 130_000 });
  const proposed = await read(request, taskPath);
  const pending = proposed.turns.at(-1).result.candidates;
  expect(pending.map(candidate => candidate.label).sort()).toEqual(["安装底座", "导轨", "滑台板", "限位挡块"].sort());
  const unsaved = await read(request, "/api/projects/" + proposed.project_id + "/parts");
  expect(unsaved.find(part => part.id === proposed.project_id).current_revision).toBe(0);
  expect(unsaved.every(part => part.current_revision === 0)).toBe(true);
  const confirmPath = taskPath + "/turns/" + proposed.turns.at(-1).id + "/confirm";
  const saved = page.waitForResponse(reply => reply.request().method() === "POST" &&
    new URL(reply.url()).pathname === confirmPath, { timeout: 90_000 });
  await group.click();
  const confirmed = await saved;
  expect(confirmed.ok(), await confirmed.text()).toBe(true);
  await expect(lastTurn(page)).toContainText("已保存 安装底座 · 修订 1");
  const task = await read(request, taskPath);
  const id = task.project_id;
  const root = "/api/projects/" + id;
  const parts = await read(request, root + "/parts");
  for (const [name, sizes, holeOffsets] of [
    ["安装底座", [160, 100, 10], [60, 32]], ["导轨", [120, 12, 10], null],
    ["滑台板", [42, 68, 8], [12, 28]], ["限位挡块", [12, 20, 10], null],
  ] as const) {
    const p = parts.find((part: { name: string }) => part.name === name);
    expect(p).toBeTruthy();
    const report = (await revision(request, p.id, 1)).measurements;
    expect(report.size).toEqual(sizes);
    const [width, length, height] = sizes;
    expect(report.minimum).toEqual([-width / 2, -length / 2, 0]);
    const holeCount = holeOffsets ? 4 : 0;
    expect(report.volume).toBeCloseTo((width * length - holeCount * Math.PI * 3.25 ** 2) * height, 4);
    if (holeOffsets) {
      const [dx, dy] = holeOffsets;
      const rimOffset = 3.25 / Math.SQRT2;
      for (const x of [-dx, dx]) {
        for (const y of [-dy, dy]) {
          const edge = await post(request, `/api/projects/${p.id}/revisions/1/selection/edge`,
            { point: [x + rimOffset, y + rimOffset, height], tolerance: 0.01 }, 200);
          expect(edge.reference.rim.center).toEqual([x, y, height]);
        }
      }
    }
  }

  await requestResult("用滑台板和四枚 ISO 4762 M6×10 mm 紧固件创建名为滑台子装配的子装配。"
    + "滑台板实例 plate 固定在局部原点，四个螺钉都固定且共享目录源，位于局部 (±12,±28,-2) mm。", "change");
  await expect(lastTurn(page).getByLabel("标准件来源")).toContainText(/ISO 4762 M6/, { timeout: 90_000 });
  await confirmChange(page, 1);
  const sub = (await read(request, root + "/assemblies")).find((row: { name: string }) => row.name === "滑台子装配");
  expect(sub.current_revision).toBe(1);
  const subassembly = await read(request, root + "/assemblies/" + sub.id + "/revisions/1");
  expect(subassembly.document.instances.some(item => item.id === "plate")).toBe(true);
  await button(page, "打开装配工作台").click();
  await expect(page.getByLabel("打开装配", { exact: true })).toHaveValue(sub.id);
  await button(page, "设计对话").click();

  await requestResult([
    "创建导轨滑台总装，命名为导轨滑台总装。使用已保存修订。",
    "安装底座实例 base 固定在 (0,0,0)，两个来源均为导轨的实例 rail_left 与 rail_right 固定在 (0,-28,10) 与 (0,28,10)。",
    "滑台子装配实例 slider 放在 (0,0,20)，限位挡块实例 stop 固定在 (48,0,20)，均无初始旋转。",
    "约束 travel 用同轴配合 base 的 X 轴原点 (0,0,20) 与 slider 的局部 X 轴原点 (0,0,0)。",
    "orientation 用 base 和 slider 的 Z 轴夹角 0°。仅保留沿 X 的一个平移自由度。",
  ].join("\n"), "change");
  await confirmChange(page, 1);
  const total = (await read(request, root + "/assemblies")).find((row: { name: string }) => row.name === "导轨滑台总装");
  const assemblyPath = root + "/assemblies/" + total.id;
  const original = await read(request, assemblyPath + "/revisions/1");
  expect(original.document.instances).toHaveLength(5);
  expect(original.document.instances.map(item => item.id).sort()).toEqual(["base", "rail_left", "rail_right", "slider", "stop"]);
  expect(original.measurements.instance_count).toBe(9);
  expect(original.measurements.constraints.degrees_of_freedom).toBe(1);
  const counts = Object.fromEntries(original.measurements.bom.map((row: { name: string; quantity: number }) => [row.name, row.quantity]));
  expect(counts).toMatchObject({ "安装底座": 1, "导轨": 2, "滑台板": 1, "限位挡块": 1 });
  expect(Object.entries(counts).find(([name]) => name.startsWith("ISO 4762 M6"))?.[1]).toBe(4);

  const motion = "检查总装的滑台板和挡块。移动叶实例路径 slider / plate，障碍物路径 stop。"
    + "使用当前已保存的总装修订，挡块保持该修订的固定位置。以滑台在该修订的保存位姿为零位，"
    + "沿装配全局 +X 分别位移 18、21、24 mm，逐点报告间隙与干涉体积。";
  await expect(button(page, "拾取组件")).toBeVisible();
  await requestResult(motion, "inspect");
  const measured = lastTurn(page).getByRole("region", { name: "装配行程测量" });
  await expect(measured).toContainText("间隙 3 mm", { timeout: 85_000 });
  await expect(measured).toContainText("接触");
  await expect(measured).toContainText("干涉 480 mm³");
  const pose = page.waitForResponse(reply => reply.url().endsWith("/revisions/1/motion/mesh"));
  await measured.getByRole("button", { name: "定位 X 24 mm" }).click();
  const posed = await pose;
  expect(posed.status()).toBe(200);
  expect((await posed.body()).subarray(0, 4).toString()).toBe("glTF");
  await expect(page.getByRole("heading", { name: "导轨滑台总装 · 修订 1 · X 24 mm" })).toBeVisible();
  await requestResult("把总装的限位挡块 stop 在当前已保存坐标上沿 +X 平移 6 mm。其它实例、来源和约束保持不变。", "change");
  await confirmChange(page, 2);
  const updated = await read(request, assemblyPath + "/revisions/2");
  expect(updated.measurements.placements.stop.translation[0]).toBeCloseTo(54, 6);
  expect(updated.document.mates).toEqual(original.document.mates);
  await expect(button(page, "拾取组件")).toBeVisible();
  await requestResult(motion, "inspect");
  await expect(measured).toContainText("间隙 3 mm", { timeout: 85_000 });
  await measured.getByRole("button", { name: "定位 X 24 mm" }).click();
  await expect(page.getByRole("heading", { name: "导轨滑台总装 · 修订 2 · X 24 mm" })).toBeVisible();
  const continued = await read(request, taskPath);
  const reports = continued.turns.filter((turn: { result?: { measurements?: { motion?: unknown } } }) => turn.result?.measurements?.motion);
  expect(reports[0].result.base_revision).toBe(1);
  expect(reports[0].result.measurements.motion.samples[2].overlap_mm3).toBeCloseTo(480, 5);
  expect(reports[1].result.base_revision).toBe(2);
  expect(reports[1].result.measurements.motion.samples[2].gap_mm).toBeCloseTo(3, 6);

  await requestResult("从已保存的导轨滑台总装生成 A3 图纸，命名滑台总装图。保留俯视、前视、右视，"
    + "第一页用 Z=24 mm 的水平 XY 全剖替代等轴，包括带件号的物料明细。"
    + "追加一张 A3，标题为剖切对照，只放 Z=21 mm 和 Z=24 mm 两张水平 XY 全剖视图。保存后交付两页 PDF。", "change");
  await expect(page.getByRole("img", { name: "工程图纸预览" })).toBeVisible({ timeout: 80_000 });
  await confirmChange(page, 1);
  const pdf = await fileFromTurn(page, "pdf");
  expect(pdf.subarray(0, 5).toString()).toBe("%PDF-");
  expect(pdf.toString()).toMatch(/\/Count\s+2\b/);
  const drawing = (await read(request, root + "/drawings")).find((row: { name: string }) => row.name === "滑台总装图");
  const drawingPath = root + "/drawings/" + drawing.id;
  const pinned = await read(request, drawingPath + "/revisions/1");
  expect(pinned.document.source).toEqual({ kind: "assembly", assembly_id: total.id, revision: 2 });
  expect(pinned.document.paper).toBe("A3");
  expect(pinned.document.include_bom).toBe(true);
  expect(Object.fromEntries(pinned.measurements.bom.map((item: { name: string; quantity: number }) =>
    [item.name, item.quantity]))).toEqual(counts);
  expect(pinned.document.views.map(view => view.kind).sort()).toEqual(["front", "right", "section", "top"]);
  expect(pinned.document.views.find(view => view.kind === "section").section_height).toBe(24);
  expect(pinned.document.additional_pages).toHaveLength(1);
  expect(pinned.document.additional_pages[0].include_bom).not.toBe(true);
  expect(pinned.document.additional_pages[0].views.map(view => [view.kind, view.section_height]).sort())
    .toEqual([["section", 21], ["section", 24]]);
  await button(page, "打开工程图工作台").click();
  await expect(page.getByRole("img", { name: "工程图纸预览" })).toBeVisible({ timeout: 80_000 });
  await button(page, "设计对话").click();
  await requestResult("下载滑台总装图的 DXF。", "deliver");
  const dxf = await fileFromTurn(page, "dxf");
  expect(dxf.toString().includes("ENTITIES")).toBe(true);
  await requestResult("下载总装的 STEP。", "deliver");
  const step = await fileFromTurn(page, "step");
  expect(step.subarray(0, 13).toString()).toBe("ISO-10303-21;");

  await page.reload();
  await expect(designTurns(page)).toHaveCount(10);
  expect((await fileFromTurn(page, "step")).equals(step)).toBe(true);
  await requestResult("用滑台总装图修订 1 统一交付对应总装 STEP、PDF、DXF、BOM、原生项目包和版本清单，打包成一个 ZIP。", "release");
  await expect(lastTurn(page).getByLabel("交付修订")).toContainText("总装修订 2 · 图纸修订 1", { timeout: 85_000 });
  // A later save must not change the already specified package or delivered STEP.
  await post(request, assemblyPath + "/revisions", { base_revision: 2, command_id: randomUUID(),
    document: { ...updated.document, instances: updated.document.instances.map(item => item.id === "stop" ?
      { ...item, translation: [55, 0, 20] } : item) } });
  const release = await fileFromTurn(page, "zip");
  const content = unzipSync(release);
  const readJson = (name: string, items = content) => JSON.parse(Buffer.from(items[name]).toString("utf8"));
  const manifest = readJson("manifest.json");
  expect(manifest).toMatchObject({ format: "vibecatia-delivery-1", project_id: id,
    assembly: { id: total.id, revision: 2 }, drawing: { id: drawing.id, revision: 1 } });
  expect(Object.keys(manifest.files).sort()).toEqual(["assembly.step", "bom.json", "drawing.dxf", "drawing.pdf", "project.vibecatia"]);
  for (const [filename, item] of Object.entries(manifest.files)) {
    const file = content[filename];
    expect(item).toEqual({ sha256: createHash("sha256").update(file).digest("hex"), size: file.length });
  }
  const bom = readJson("bom.json");
  expect(bom.rows.reduce((count: number, row: { quantity: number }) => count + row.quantity, 0)).toBe(9);
  expect(bom.rows.find(row => row.name.startsWith("ISO 4762 M6")).quantity).toBe(4);
  const native = readJson("manifest.json", unzipSync(content["project.vibecatia"]));
  expect(Object.keys(native.assemblies[total.id].revisions)).toEqual(["1", "2"]);
  expect(Buffer.from(content["drawing.pdf"]).subarray(0, 5).toString()).toBe("%PDF-");
  expect(Buffer.from(content["drawing.dxf"]).toString().includes("ENTITIES")).toBe(true);
  const importing = page.waitForResponse(response => response.url().includes("/api/projects/import-step-assembly?"));
  await page.getByLabel("STEP 装配文件", { exact: true }).setInputFiles({
    name: "s1.step", mimeType: "application/octet-stream", buffer: Buffer.from(content["assembly.step"]),
  });
  const result = await importing;
  expect(result.ok()).toBe(true);
  const recreated = await result.json();
  const importedRoot = "/api/projects/" + recreated.id + "/assemblies/" + recreated.assembly_id;
  const imported = await read(request, importedRoot + "/revisions/1");
  expect(imported.document.instances).toHaveLength(5);
  expect(imported.measurements.instance_count).toBe(9);
  expect(Object.values(imported.measurements.placements).some((row: any) =>
    Math.abs(row.translation[0] - 54) < 0.01 && Math.abs(row.translation[2] - 20) < 0.01)).toBe(true);
});
