import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, designTurns, enter, requireTestDeployment } from "./support";

async function data(api: APIRequestContext, path: string, body?: unknown) {
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const reply = body === undefined ? await api.get(path, { headers }) : await api.post(path, { headers, data: body });
  expect(reply.ok(), await reply.text()).toBe(true);
  return reply.json();
}

async function saveRevision(api: APIRequestContext, path: string, document: unknown, base = 0) {
  return data(api, path + "/revisions", { base_revision: base, command_id: randomUUID(), document });
}

async function fixture(api: APIRequestContext) {
  const project = await data(api, "/api/projects", { name: "量规 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + project.id;
  const plate = { features: [{ id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: 40, height: 24 }] },
    { id: "solid", kind: "extrude", sketch: "profile", distance: 8 }], outputs: ["solid"] };
  await saveRevision(api, root, plate);
  const source = { kind: "part", project_id: project.id, revision: 1 };
  const clamp = await data(api, root + "/assemblies", { name: "夹具" });
  await saveRevision(api, root + "/assemblies/" + clamp.id, { instances: [
    { id: "base", name: "定爪", source, fixed: true }, { id: "slide", name: "动爪", source, translation: [42, 0, 0] }],
    mates: [{ id: "opening", kind: "plane", first: { instance: "base", side: "+X" },
      second: { instance: "slide", side: "-X" }, gap: 2 }] });
  const top = await data(api, root + "/assemblies", { name: "总装" });
  const assembly = root + "/assemblies/" + top.id;
  const clampSource = { kind: "assembly", assembly_id: clamp.id, revision: 1 };
  await saveRevision(api, assembly, { instances: [
    { id: "left", name: "左工位", source: clampSource, fixed: true, mate_drives: { opening: 10 } },
    { id: "right", name: "右工位", source: clampSource, translation: [120, 0, 0], fixed: true, mate_drives: { opening: 30 } }] });
  const drawing = await data(api, root + "/drawings", { name: "检验图" });
  const drawingPath = root + "/drawings/" + drawing.id;
  const sheet = { title: "零件", views: [{ id: "top", kind: "top" }], dimension_extents: false,
    annotations: [{ id: "length", kind: "dimension", view: "top", measure: "width" }] };
  await saveRevision(api, drawingPath, { ...sheet, source, additional_pages: [{ ...sheet, title: "检验",
    annotations: [{ id: "length", kind: "dimension", view: "top", measure: "height" }] }] });
  return { project, root, top, assembly, clamp, drawing, drawingPath, plate };
}

async function prepare(page: Page, model: Awaited<ReturnType<typeof fixture>>) {
  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(model.project.id);
  await button(page, "设计对话").click();
  await page.getByText("引用项目文档", { exact: true }).click();
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const viewport = page.getByLabel("设计三维视口", { exact: true });
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await viewport.boundingBox())!;
  await viewport.click({ position: { x: width / 2, y: height / 2 } });
  await button(page, "将当前选区加入本轮").click();
  const pins = page.getByLabel("本轮文档引用");
  await expect(pins).toContainText("+Z");
  const selector = page.getByLabel("参考文档", { exact: true });
  await selector.selectOption("assembly/" + model.top.id);
  await page.getByLabel("装配实例路径").selectOption("left/slide");
  await button(page, "将当前选区加入本轮").click();
  await expect(pins).toContainText("左工位 / 动爪");
  await selector.selectOption("drawing/" + model.drawing.id);
  await page.getByLabel("对话图纸页").selectOption("2");
  await button(page, "拾取尺寸 length").click();
  await button(page, "将当前选区加入本轮").click();
  await expect(pins).toContainText("第 2 页 · length · 24");
}

async function send(page: Page, prompt: string, status = 202) {
  const record = page.waitForResponse(response => response.request().method() === "POST" && /\/api\/design\/threads\/[\w-]+\/turns$/.test(response.url()));
  await page.getByRole("textbox", { name: "设计要求" }).fill(prompt);
  await button(page, "发送").click();
  const response = await record;
  expect(response.status(), await response.text()).toBe(status);
  return response.json();
}

test("E76A retains the three exact references, rejects a stale face and restores the drawing selection on reopen", async ({ page, request }) => {
  const model = await fixture(request);
  await prepare(page, model);
  await saveRevision(request, model.root, model.plate, 1);
  await send(page, "检查这三个参考。", 409);
  await expect(page.getByRole("alert")).toContainText("修订 2");
  await button(page, "移除引用 " + model.project.name).click();
  await page.getByLabel("参考文档", { exact: true }).selectOption("part/" + model.project.id);
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const viewport = page.getByLabel("设计三维视口", { exact: true });
  await expect(viewport).toHaveAttribute("aria-busy", "false");
  const { width, height } = (await viewport.boundingBox())!;
  await viewport.click({ position: { x: width / 2, y: height / 2 } });
  await button(page, "将当前选区加入本轮").click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("修订 2");
  const turn = await send(page, "检查这三个参考。");
  expect(turn.context.references).toHaveLength(3);
  expect(turn.context.part).toMatchObject({ revision: 2, selections: [{ kind: "face", reference: { source: "solid", side: "+Z" } }] });
  expect(turn.context.assembly.selections[0]).toMatchObject({ path: ["left", "slide"], document: { project_id: model.project.id, revision: 1 } });
  expect(turn.context.drawing.selections[0]).toMatchObject({ page: 2, annotation: "length", measured: { value_mm: 24 } });
  await page.reload();
  const history = page.getByLabel("随消息发送的文档引用");
  await expect(history).toContainText("左工位 / 动爪");
  await history.getByRole("button", { name: "回看 检验图" }).click();
  await expect(page.getByLabel("对话图纸页")).toHaveValue("2");
  await expect(page.locator("text.picked-dimension")).toHaveText("24");
  await history.getByRole("button", { name: "再次引用 检验图" }).click();
  await expect(page.getByLabel("本轮文档引用")).toContainText("第 2 页 · length · 24");
});

test("E76B real model cuts the referenced face, sets one clamp gap and tolerances the selected second-page dimension", async ({ page, request }) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL !== "1", "Requires the isolated real model service");
  test.setTimeout(460_000);
  const model = await fixture(request);
  await prepare(page, model);
  const prompt = "在这个面中心打一个直径 6 mm 的通孔，保留外形尺寸和已有图纸、装配及其来源。只修改选中的零件。";
  await page.getByLabel("本轮编辑目标").selectOption("part/" + model.project.id);
  const turn = await send(page, prompt);
  const latest = designTurns(page).last();
  async function confirm() {
    const apply = latest.getByRole("button", { name: "确认并保存" });
    await expect(apply).toBeEnabled({ timeout: 95_000 });
    await apply.click();
    await expect(latest).toContainText("已保存 · 修订 2");
  }
  await confirm();
  const part = await data(request, model.root + "/revisions/2");
  expect(part.measurements.volume).toBeCloseTo(40 * 24 * 8 - Math.PI * 9 * 8, 4);
  expect((await data(request, model.assembly)).current_revision).toBe(1);
  expect((await data(request, model.drawingPath)).current_revision).toBe(1);
  const first = designTurns(page).first();
  await first.getByRole("button", { name: "再次引用 总装" }).click();
  await page.getByLabel("本轮编辑目标").selectOption("assembly/" + model.top.id);
  expect((await send(page, "把刚才选中的这个滑块的工位间隙改为 15 mm。在总装里用实例的 opening 工作位驱动，另一个工位和夹具源定义保持原值。")).thread_id).toBe(turn.thread_id);
  await confirm();
  const leaves: { path: string[]; translation: number[] }[] = await data(request, model.assembly + "/revisions/2/occurrences");
  function gap(station: string) {
    const x = (member: string) => leaves.find(leaf => leaf.path.join("/") === station + "/" + member)!.translation[0];
    return x("slide") - x("base") - 40;
  }
  expect(gap("left")).toBeCloseTo(15, 5);
  expect(gap("right")).toBeCloseTo(30, 5);
  expect((await data(request, model.root + "/assemblies/" + model.clamp.id)).current_revision).toBe(1);
  await first.getByRole("button", { name: "再次引用 检验图" }).click();
  await page.getByLabel("本轮编辑目标").selectOption("drawing/" + model.drawing.id);
  expect((await send(page, "把这条尺寸标注改为对称公差 ±0.2 mm，仅修改引用的图纸页中的这一条。保留两个页面并维持图纸固定源修订。")).thread_id).toBe(turn.thread_id);
  await confirm();
  const drawing = await data(request, model.drawingPath + "/revisions/2");
  expect(drawing.measurements.annotations[0].text).toBe("40");
  expect(drawing.measurements.additional_pages[0].annotations[0]).toMatchObject({ id: "length", value_mm: 24, text: "24 ±0.2" });
  expect((await data(request, model.assembly)).current_revision).toBe(2);
  expect((await data(request, model.root)).current_revision).toBe(2);
});
