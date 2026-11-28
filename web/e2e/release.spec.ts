import { expect, test, type Page } from "@playwright/test";
import { createHash, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { unzipSync } from "three/addons/libs/fflate.module.js";
import { releaseFixtureConfigured, restoredRelease } from "./release-environment";
import { button, enter, newPart, requireTestDeployment, revision, save } from "./support";

function sha256(bytes: Buffer) {
  return createHash("sha256").update(bytes).digest("hex");
}

test("E67A rejects and replaces a release, enforces two current reviewers, and freezes matching files once", async ({ page, browser, request }) => {
  test.setTimeout(120_000);
  const editor = process.env.VIBE_TEST_EDITOR;
  const viewer = process.env.VIBE_TEST_VIEWER;
  expect(editor && viewer).toBeTruthy();
  const editorName = process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor";
  const viewerName = process.env.VIBE_TEST_VIEWER_NAME ?? "qa_viewer";
  const bearer = (token: string) => ({ Authorization: "Bearer " + token });
  const headers = bearer(requireTestDeployment());
  const create = async (path: string, payload: object) => {
    const response = await request.post(path, { headers, data: payload });
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  };
  const project = await create("/api/projects", { name: "E67 发布会签 " + randomUUID().slice(0, 8) });
  const root = "/api/projects/" + project.id;
  const plate = { features: [{ id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 10 }] },
    { id: "solid", kind: "extrude", sketch: "profile", distance: 2 }], outputs: ["solid"] };
  await create(root + "/revisions", { base_revision: 0, command_id: randomUUID(), document: plate });
  const assembly = await create(root + "/assemblies", { name: "加工总装" });
  const structure = { instances: [{ id: "plate", source: { kind: "part", project_id: project.id, revision: 1 },
    name: "板件", fixed: true }] };
  await create(`${root}/assemblies/${assembly.id}/revisions`, { base_revision: 0, command_id: randomUUID(), document: structure });
  const drawing = await create(root + "/drawings", { name: "量产工程图" });
  const drawingPath = `${root}/drawings/${drawing.id}/revisions`;
  const drawingDocument = { title: "初次送审", source: { kind: "assembly", assembly_id: assembly.id, revision: 1 },
    views: [{ id: "top", kind: "top" }], include_bom: true };
  await create(drawingPath, { base_revision: 0, command_id: randomUUID(), document: drawingDocument });
  await create(root + "/members", { member: viewerName, role: "viewer" });
  await create(root + "/members", { member: editorName, role: "editor" });
  const endpoint = `${root}/engineering-releases`;
  const open = async (actor: Page, token: string, initial = false) => {
    if (initial) await enter(actor);
    else {
      await actor.addInitScript(value => sessionStorage.setItem("vibecatia-token", value), token);
      await actor.goto(process.env.VIBE_TEST_URL!);
    }
    await button(actor, "打开列表").click();
    await actor.getByLabel("打开项目", { exact: true }).selectOption(project.id);
    await button(actor, "工程图").click();
    await actor.getByLabel("打开图纸", { exact: true }).selectOption(drawing.id);
    await actor.getByText("发布会签", { exact: true }).click();
    return actor.getByRole("region", { name: "发布会签" });
  };
  const submitted = async (selected: string[] = [viewerName, editorName], previous?: string) => {
    for (const member of selected) await page.getByRole("checkbox", { name: member, exact: true }).check();
    if (previous) await page.getByRole("combobox", { name: "接续发布单", exact: true }).selectOption(previous, { timeout: 10_000 });
    const sent = page.waitForResponse(response => response.url().endsWith("/engineering-releases") && response.request().method() === "POST");
    await button(page, "提交会签").click();
    const response = await sent;
    expect(response.status(), await response.text()).toBe(201);
    return { row: await response.json(), payload: response.request().postDataJSON() };
  };
  const editorContext = await browser.newContext({ acceptDownloads: true });
  const viewerContext = await browser.newContext();
  try {
    const ownerPane = await open(page, requireTestDeployment(), true);
    const first = await submitted();
    const ownerVote = await request.post(`${endpoint}/${first.row.id}/vote`, { headers,
      data: { command_id: randomUUID(), decision: "approve" } });
    expect(ownerVote.status()).toBe(403);
    expect((await request.post(`${endpoint}/${first.row.id}/freeze`, { headers })).status()).toBe(409);
    const reader = await viewerContext.newPage();
    const readerPane = await open(reader, viewer!);
    await expect(readerPane.getByRole("status", { name: "会签状态" })).toHaveText("会签中");
    await expect(button(reader, "提交会签")).toHaveCount(0);
    await readerPane.getByRole("textbox", { name: "审核意见", exact: true }).fill("板件需要注明加工面");
    await button(reader, "驳回会签").click();
    await expect(readerPane.getByRole("status", { name: "会签状态" })).toHaveText("已驳回");
    await expect(ownerPane.getByRole("status", { name: "会签状态" })).toHaveText("已驳回");
    await expect(ownerPane.getByText("板件需要注明加工面")).toBeVisible();

    await page.getByLabel("图纸标题", { exact: true }).fill("标明加工面的修订图");
    await button(page, "保存图纸修订").click();
    await expect(page.getByText("已保存 · 图纸修订 2", { exact: true })).toBeVisible();
    const second = await submitted([viewerName, editorName], first.row.id);
    expect(second.row).toMatchObject({ supersedes: first.row.id, drawing_revision: 2, assembly_revision: 1 });
    const acknowledgements = await Promise.all([1, 2].map(() => request.post(endpoint, { headers, data: second.payload })));
    for (const response of acknowledgements) expect((await response.json()).id).toBe(second.row.id);

    const checker = await editorContext.newPage();
    const checkerPane = await open(checker, editor!);
    const shortPdf = checker.waitForEvent("download");
    await button(checker, "下载提审图纸 PDF").click();
    expect((await readFile((await (await shortPdf).path())!)).subarray(0, 4).toString()).toBe("%PDF");
    const signature = checker.waitForRequest(call => call.url().endsWith(`/${second.row.id}/vote`));
    await button(checker, "通过会签").click();
    const vote = (await signature).postDataJSON();
    await expect(checkerPane.getByText(`${editorName} · 通过`, { exact: true })).toBeVisible();
    const votes = await Promise.all([1, 2].map(() => request.post(`${endpoint}/${second.row.id}/vote`, { headers: bearer(editor!), data: vote })));
    for (const response of votes) expect(await response.json()).toMatchObject({ reviews: [{ reviewer: editorName, decision: "approve" }] });
    await readerPane.getByRole("combobox", { name: "发布记录", exact: true }).selectOption(second.row.id, { timeout: 10_000 });
    await button(reader, "通过会签").click();
    await expect(ownerPane.getByRole("status", { name: "会签状态" })).toHaveText("会签通过");
    await expect(button(checker, "冻结并生成交付包")).toHaveCount(0);
    await create(root + "/members", { member: viewerName, role: null });
    const revoked = await request.post(`${endpoint}/${second.row.id}/vote`, { headers: bearer(viewer!),
      data: { command_id: randomUUID(), decision: "approve" } });
    expect(revoked.status()).toBe(404);
    await button(page, "冻结并生成交付包").click();
    await expect(ownerPane.getByRole("alert")).toContainText("权限已撤销");
    await button(page, "撤回会签").click();
    await expect(ownerPane.getByRole("status", { name: "会签状态" })).toHaveText("已撤回");
    const third = await submitted([editorName], second.row.id);
    await checkerPane.getByRole("combobox", { name: "发布记录", exact: true }).selectOption(third.row.id, { timeout: 10_000 });
    await button(checker, "通过会签").click();

    // Advance the working drawing to exercise the pinned package, while the approval still names revision 2.
    await create(drawingPath, { base_revision: 2, command_id: randomUUID(), document: { ...drawingDocument, title: "未送审的后续修改" } });
    await expect(ownerPane.getByRole("status", { name: "会签状态" })).toHaveText("会签通过");
    const frozen = page.waitForResponse(item => item.url().endsWith(`/${third.row.id}/freeze`) && item.request().method() === "POST");
    await button(page, "冻结并生成交付包").click();
    const publish = await frozen;
    expect(publish.status(), await publish.text()).toBe(202);
    const released = await publish.json();
    const repeats = await Promise.all([1, 2].map(() => request.post(`${endpoint}/${third.row.id}/freeze`, { headers })));
    for (const response of repeats) expect(await response.json()).toMatchObject({ state: "frozen", export_job: released.export_job });
    const frozenPath = `${root}/export-jobs/${released.export_job}`;
    expect((await request.post(frozenPath + "/cancel", { headers })).status()).toBe(409);
    const packageFile = page.waitForEvent("download", { timeout: 35_000 });
    await button(page, "下载冻结交付包").click({ timeout: 35_000 });
    const zip = await readFile((await (await packageFile).path())!);
    const files = unzipSync(zip);
    const manifest = JSON.parse(Buffer.from(files["manifest.json"]).toString());
    expect(manifest).toMatchObject({ drawing: { id: drawing.id, revision: 2 }, assembly: { id: assembly.id, revision: 1 },
      heads: { documents: { [drawing.id]: 2, [assembly.id]: 1 } }, approval: { id: third.row.id, supersedes: second.row.id,
        frozen_by: released.requester, reviews: [{ reviewer: editorName, decision: "approve" }] } });
    expect(Object.keys(manifest.files).sort()).toEqual(["assembly.step", "bom.json", "drawing.dxf", "drawing.pdf", "project.vibecatia"]);
    for (const [name, bytes] of Object.entries(files)) {
      if (name !== "manifest.json") expect(manifest.files[name]).toEqual({ size: bytes.length, sha256: sha256(Buffer.from(bytes)) });
    }
    const frozenAgain = await request.get(frozenPath + "/file", { headers });
    expect(sha256(await frozenAgain.body())).toBe(sha256(zip));
    expect((await request.get(frozenPath + "/file", { headers: bearer(viewer!) })).status()).toBe(404);
  } finally {
    await Promise.all([editorContext.close(), viewerContext.close()]);
  }
});

test("E67B enforces project release rules against the exact drawing source and rechecks policy version at freeze", async ({ page, request }) => {
  test.setTimeout(210_000);
  const editor = process.env.VIBE_TEST_EDITOR!;
  const viewer = process.env.VIBE_TEST_VIEWER!;
  expect(editor && viewer).toBeTruthy();
  const editorName = process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor";
  const viewerName = process.env.VIBE_TEST_VIEWER_NAME ?? "qa_viewer";
  const bearer = (token: string) => ({ Authorization: "Bearer " + token });
  const headers = bearer(requireTestDeployment());
  const send = (path: string, data: object, token?: string) => request.post(path, { headers: token ? bearer(token) : headers, data });
  const commit = async (path: string, data: object) => {
    const response = await send(path, data);
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  };
  const project = await commit("/api/projects", { name: "E67 发布规则 " + randomUUID().slice(0, 8) });
  const root = `/api/projects/${project.id}`;
  const endpoint = root + "/engineering-releases";
  await commit(root + "/revisions", { base_revision: 0, command_id: randomUUID(), document: {
    features: [{ id: "p", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 10 }] },
      { id: "solid", kind: "extrude", sketch: "p", distance: 2 }], outputs: ["solid"],
  } });
  const assembly = await commit(root + "/assemblies", { name: "待发布装配" });
  const drawing = await commit(root + "/drawings", { name: "待发布图纸" });
  const ap = `${root}/assemblies/${assembly.id}/revisions`, dp = `${root}/drawings/${drawing.id}/revisions`;
  const structure = { instances: [{ id: "base", name: "基板", fixed: true, source: { kind: "part", project_id: project.id, revision: 1 } }] };
  const drawingDoc = { title: "签发图", source: { kind: "assembly", assembly_id: assembly.id, revision: 1 }, views: [{ id: "top", kind: "top" }] };
  await commit(ap, { base_revision: 0, command_id: randomUUID(), document: structure });
  await commit(dp, { base_revision: 0, command_id: randomUUID(), document: drawingDoc });
  await commit(root + "/members", { member: editorName, role: "editor" });
  await commit(root + "/members", { member: viewerName, role: "viewer" });
  const workbench = async () => {
    await enter(page);
    await button(page, "打开列表").click();
    await page.getByLabel("打开项目", { exact: true }).selectOption(project.id);
    await button(page, "工程图").click();
    await page.getByLabel("打开图纸", { exact: true }).selectOption(drawing.id);
    await page.getByText("发布会签", { exact: true }).click();
  };
  await workbench();
  const pane = page.getByRole("region", { name: "发布会签" });
  await button(page, "编辑发布规则").click();
  await pane.getByRole("spinbutton", { name: "最少审核人数", exact: true }).fill("2");
  await pane.getByRole("spinbutton", { name: "最少编辑权限审核人数", exact: true }).fill("1");
  await pane.getByRole("checkbox", { name: "要求装配公差链通过", exact: true }).check();
  await button(page, "保存发布规则").click();
  await expect(pane.getByText(/发布规则 1 · 至少 2 位审核人/)).toBeVisible();
  const rules = { minimum_reviewers: 2, minimum_editing_reviewers: 1, require_passing_tolerance_stacks: true };
  expect((await send(root + "/release-policy", { base_version: 1, rules: { ...rules, minimum_reviewers: 1 } }, editor)).status()).toBe(403);
  const submit = { command_id: randomUUID(), drawing_id: drawing.id, drawing_revision: 1, reviewers: [editorName, viewerName] };
  expect((await send(endpoint, { ...submit, reviewers: [viewerName] })).status()).toBe(409);
  await pane.getByRole("checkbox", { name: viewerName, exact: true }).check();
  await expect(button(page, "提交会签")).toBeDisabled();
  await pane.getByRole("checkbox", { name: editorName, exact: true }).check();
  await button(page, "提交会签").click();
  await expect(pane.getByRole("alert")).toContainText("装配修订必须有公差链");

  const assemblyNext = await commit(ap, { base_revision: 1, command_id: randomUUID(), document: { ...structure, tolerance_stacks: [
    { id: "plateThickness", name: "板厚", axis: "Z", limits_mm: [1.9, 2.1], terms: [
      { first: { instance: "base", side: "-Z" }, second: { instance: "base", side: "+Z" } },
    ] },
  ] } });
  expect(assemblyNext.measurements.tolerance_stacks.plateThickness.within_limits).toBe(true);
  expect((await send(endpoint, submit)).status()).toBe(409);
  await commit(dp, { base_revision: 1, command_id: randomUUID(), document: { ...drawingDoc, source: { ...drawingDoc.source, revision: 2 } } });
  const valid = { ...submit, command_id: randomUUID(), drawing_revision: 2 };
  const staged = await commit(endpoint, valid);
  expect(staged).toMatchObject({ assembly_revision: 2, drawing_revision: 2, policy: { version: 1, rules } });
  async function vote(release: string, token: string) {
    const result = await send(`${endpoint}/${release}/vote`, { command_id: randomUUID(), decision: "approve" }, token);
    expect(result.ok(), await result.text()).toBe(true);
  }
  await vote(staged.id, editor);
  await vote(staged.id, viewer);
  await expect(pane.getByRole("status", { name: "会签状态" })).toHaveText("会签通过");
  await button(page, "编辑发布规则").click();
  await pane.getByRole("spinbutton", { name: "最少编辑权限审核人数", exact: true }).fill("2");
  await button(page, "保存发布规则").click();
  await expect(pane.getByText(/发布规则 2 · 至少 2 位审核人/)).toBeVisible();
  await button(page, "冻结并生成交付包").click();
  await expect(pane.getByRole("alert")).toContainText("提审后发布规则已变更");
  expect((await send(root + "/release-policy", { base_version: 1, rules })).status()).toBe(409);
  expect((await send(endpoint, { ...valid, command_id: randomUUID() })).status()).toBe(409);
  await button(page, "撤回会签").click();
  await expect(pane.getByRole("status", { name: "会签状态" })).toHaveText("已撤回");
  await commit(root + "/members", { member: viewerName, role: "editor" });
  const updated = await commit(endpoint, { ...valid, command_id: randomUUID(), supersedes: staged.id });
  await vote(updated.id, editor);
  await vote(updated.id, viewer);
  const frozen = await commit(`${endpoint}/${updated.id}/freeze`, {});
  expect(frozen).toMatchObject({ state: "frozen", policy: { version: 2, rules: { ...rules, minimum_editing_reviewers: 2 } } });
  const file = `${root}/export-jobs/${frozen.export_job}`;
  await expect.poll(async () => (await (await request.get(file, { headers })).json()).status, { timeout: 35_000 }).toBe("succeeded");
  const archive = unzipSync(await (await request.get(file + "/file", { headers })).body());
  const manifest = JSON.parse(Buffer.from(archive["manifest.json"]).toString());
  expect(manifest.approval.policy).toEqual(frozen.policy);
  expect(manifest.assembly.revision).toBe(2);
});

test("E67D resolves dated serial ranges, isolates linked projects, and rejects competing freezes", async ({ page, request }) => {
  test.setTimeout(270_000);
  const editor = process.env.VIBE_TEST_EDITOR!;
  const viewer = process.env.VIBE_TEST_VIEWER!;
  expect(editor && viewer).toBeTruthy();
  const member = process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor";
  const bearer = (token: string) => ({ Authorization: "Bearer " + token });
  const headers = bearer(requireTestDeployment());
  async function post(path: string, data: object, authorization = headers) {
    const response = await request.post(path, { headers: authorization, data });
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  }
  async function project(name: string) {
    const row = await post("/api/projects", { name: `${name} ${randomUUID().slice(0, 8)}` });
    return { id: row.id, root: `/api/projects/${row.id}` };
  }
  async function commit(path: string, base_revision: number, document: object) {
    await post(path + "/revisions", { base_revision, command_id: randomUUID(), document });
  }
  const shared = await project("E67D 共用件");
  for (const distance of [2, 3]) {
    await commit(shared.root, distance - 2, { features: [
      { id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 10 }] },
      { id: "solid", kind: "extrude", sketch: "profile", distance },
    ], outputs: ["solid"] });
  }
  const structure = (revision: number) => ({ instances: [{ id: "plate", name: "共用件", fixed: true,
    source: { kind: "part", project_id: shared.id, revision } }] });
  const drawingPlan = (assembly: string, revision: number) => ({ title: "批次发布图", views: [{ id: "top", kind: "top" }],
    source: { kind: "assembly", assembly_id: assembly, revision }, include_bom: true });
  async function setup(name: string, source: number) {
    const space = await project(name);
    const assembly = await post(space.root + "/assemblies", { name: "共用件总装" });
    const drawing = await post(space.root + "/drawings", { name: "批次发布图" });
    const assemblyPath = `${space.root}/assemblies/${assembly.id}`, drawingPath = `${space.root}/drawings/${drawing.id}`;
    await commit(assemblyPath, 0, structure(source));
    await commit(drawingPath, 0, drawingPlan(assembly.id, 1));
    await post(space.root + "/members", { member, role: "editor" });
    return { ...space, assembly: assembly.id, drawing: drawing.id, assemblyPath, drawingPath,
      endpoint: space.root + "/engineering-releases" };
  }
  const first = await setup("E67D 工厂一", 1);
  const second = await setup("E67D 工厂二", 2);
  const range = (first_serial: number, last_serial: number) => ({ configuration: "Standard", starts_on: "2026-12-01",
    ends_on: "2026-12-31", first_serial, last_serial });
  const select = (site: typeof first, serial: number, on = "2026-12-03", assembly = site.assembly) =>
    `${site.endpoint}/effective?${new URLSearchParams({ assembly, configuration: "Standard", on, serial: String(serial) })}`;
  const approve = (site: typeof first, row: { id: string }) => post(`${site.endpoint}/${row.id}/vote`,
    { command_id: randomUUID(), decision: "approve" }, bearer(editor));
  const freeze = (site: typeof first, row: { id: string }) => request.post(`${site.endpoint}/${row.id}/freeze`, { headers });
  async function waitForFile(site: typeof first, row: { id: string }) {
    let entry: { export_status: string; export_job: string } | undefined;
    await expect.poll(async () => {
      const response = await request.get(`${site.endpoint}?drawing=${site.drawing}`, { headers });
      entry = (await response.json()).releases.find((release: { id: string }) => release.id === row.id);
      return entry?.export_status;
    }, { timeout: 90_000 }).toBe("succeeded");
    const file = await request.get(site.root + `/export-jobs/${entry!.export_job}/file`, { headers });
    expect(file.ok(), await file.text()).toBe(true);
    return file.body();
  }
  function manifest(bytes: Buffer, revision: number, source: number, applicability: ReturnType<typeof range>) {
    const files = unzipSync(bytes);
    const release = JSON.parse(Buffer.from(files["manifest.json"]).toString());
    expect(release.effectivity).toEqual(applicability);
    expect(release.assembly.revision).toBe(revision);
    const list = JSON.parse(Buffer.from(files["bom.json"]).toString());
    expect(list.rows).toEqual([expect.objectContaining({ revision: source, quantity: 1 })]);
    for (const [name, proof] of Object.entries(release.files) as [string, { sha256: string }][])
      expect(sha256(Buffer.from(files[name]))).toBe(proof.sha256);
  }

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(first.id);
  await button(page, "工程图").click();
  await page.getByLabel("打开图纸", { exact: true }).selectOption(first.drawing);
  await page.getByText("发布会签", { exact: true }).click();
  await page.getByRole("checkbox", { name: member, exact: true }).check();
  await page.getByRole("checkbox", { name: "限定发布生效范围" }).check();
  await page.getByLabel("配置编码").fill("Standard");
  await page.getByLabel("生效起日").fill("2026-12-01");
  await page.getByLabel("生效止日").fill("2026-12-31");
  await page.getByLabel("起始序列号").fill("100");
  await page.getByLabel("终止序列号").fill("199");
  const submitted = page.waitForResponse(item => item.url().endsWith(first.endpoint) && item.request().method() === "POST");
  await button(page, "提交会签").click();
  const old = await (await submitted).json();
  expect(old.effectivity).toEqual(range(100, 199));
  expect((await request.get(select(first, 100), { headers })).status()).toBe(404);
  await approve(first, old);
  expect((await freeze(first, old)).status()).toBe(202);
  const original = await waitForFile(first, old);
  manifest(original, 1, 1, range(100, 199));
  expect((await request.get(select(first, 199, "2026-12-31"), { headers })).ok()).toBe(true);
  expect((await request.get(select(first, 100, "2027-01-01"), { headers })).status()).toBe(404);

  await commit(first.assemblyPath, 1, structure(2));
  await commit(first.drawingPath, 1, drawingPlan(first.assembly, 2));
  const newRelease = (site: typeof first, drawing_revision: number, effectivity: ReturnType<typeof range>) =>
    post(site.endpoint, { command_id: randomUUID(), drawing_id: site.drawing, drawing_revision, effectivity, reviewers: [member] });
  const newer = await newRelease(first, 2, range(200, 299));
  const competing = await newRelease(first, 2, range(250, 350));
  const independent = await newRelease(second, 1, range(100, 199));
  await approve(first, newer);
  await approve(first, competing);
  await approve(second, independent);
  const [a, b, c] = await Promise.all([freeze(first, newer), freeze(first, competing), freeze(second, independent)]);
  expect([a.status(), b.status()].sort()).toEqual([202, 409]);
  expect(c.status(), await c.text()).toBe(202);
  const winning = a.status() === 202 ? newer : competing;
  const denied = a.status() === 409 ? a : b;
  expect((await denied.json()).detail.message).toContain("重叠");
  expect((await (await request.get(select(first, 250), { headers })).json()).id).toBe(winning.id);
  expect((await (await request.get(select(second, 100), { headers })).json()).id).toBe(independent.id);
  expect((await request.get(select(first, 100, "2026-12-03", second.assembly), { headers })).status()).toBe(404);
  expect((await request.get(select(first, 100), { headers: bearer(viewer) })).status()).toBe(404);
  manifest(await waitForFile(first, winning), 2, 2, winning.effectivity);
  manifest(await waitForFile(second, independent), 1, 2, range(100, 199));

  await page.getByText("查找生效发布", { exact: true }).click();
  await page.getByLabel("查找配置").fill("Standard");
  await page.getByLabel("查找日期").fill("2026-12-01");
  await page.getByLabel("查找序列号").fill("100");
  await button(page, "查找发布").click();
  await expect(page.getByRole("region", { name: "生效发布结果" })).toContainText("图纸修订 1 · 装配修订 1");
  const download = page.waitForEvent("download");
  await button(page, "下载生效交付包").click();
  expect(sha256(await readFile((await (await download).path())!))).toBe(sha256(original));
});

test("E67C coordinates a shared part change across projects with atomic approvals and deliveries", async ({ page, browser, request }) => {
  test.setTimeout(310_000);
  const editor = process.env.VIBE_TEST_EDITOR!;
  const viewer = process.env.VIBE_TEST_VIEWER!;
  expect(editor && viewer).toBeTruthy();
  const firstReviewer = process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor";
  const secondReviewer = process.env.VIBE_TEST_VIEWER_NAME ?? "qa_viewer";
  const bearer = (token: string) => ({ Authorization: "Bearer " + token });
  const headers = bearer(requireTestDeployment());
  async function post(path: string, data: object) {
    const response = await request.post(path, { headers, data });
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  }
  async function createProject(title: string) {
    const row = await post("/api/projects", { name: title + " " + randomUUID().slice(0, 8) });
    return { id: row.id as string, name: row.name as string, root: `/api/projects/${row.id}` };
  }
  const shared = await createProject("E67C 共用安装板");
  const commit = (path: string, base_revision: number, document: object) =>
    post(path + "/revisions", { base_revision, command_id: randomUUID(), document });
  for (const distance of [2, 3]) {
    await commit(shared.root, distance - 2, { features: [
      { id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 10 }] },
      { id: "body", kind: "extrude", sketch: "profile", distance },
    ], outputs: ["body"] });
  }
  for (const name of [firstReviewer, secondReviewer]) await post(shared.root + "/members", { member: name, role: "viewer" });
  const structure = (revision: number) => ({ instances: [{ id: "plate", name: "安装板", fixed: true,
    source: { kind: "part", project_id: shared.id, revision } }] });
  const sheet = (assembly: string, revision: number, title = "安装板总装图") => ({ title, views: [{ id: "top", kind: "top" }],
    source: { kind: "assembly", assembly_id: assembly, revision }, include_bom: true });
  async function setup(title: string, reviewer: string, role: string) {
    const space = await createProject(title);
    const assembly = await post(space.root + "/assemblies", { name: "设备总装" });
    const drawing = await post(space.root + "/drawings", { name: "受控工程图" });
    const assemblyPath = `${space.root}/assemblies/${assembly.id}`, drawingPath = `${space.root}/drawings/${drawing.id}`;
    await commit(assemblyPath, 0, structure(1));
    await commit(drawingPath, 0, sheet(assembly.id, 1));
    await post(space.root + "/members", { member: reviewer, role });
    return { ...space, assembly: assembly.id as string, drawing: drawing.id as string, assemblyPath, drawingPath, reviewer };
  }
  const a = await setup("E67C 一厂", firstReviewer, "editor");
  const b = await setup("E67C 二厂", secondReviewer, "viewer");
  const endpoint = "/api/release-groups";
  const actorPanel = async (actor: Page, site: typeof a, token?: string) => {
    if (token) {
      await actor.addInitScript(value => sessionStorage.setItem("vibecatia-token", value), token);
      await actor.goto(process.env.VIBE_TEST_URL!);
    } else await enter(actor);
    await button(actor, "打开列表").click();
    await actor.getByLabel("打开项目", { exact: true }).selectOption(site.id);
    await button(actor, "工程图").click();
    await actor.getByLabel("打开图纸", { exact: true }).selectOption(site.drawing);
  };
  await actorPanel(page, a);
  await page.getByText("联合发布", { exact: true }).click();
  const panel = page.getByRole("region", { name: "联合发布" });
  await panel.getByLabel("共用零件").selectOption(shared.id);
  await button(page, "检查受影响项目").click();
  for (const site of [a, b]) {
    await expect(panel.getByRole("region", { name: site.name })).toContainText("共用件修订 1 · 等待更新基线");
    await commit(site.assemblyPath, 1, structure(2));
    await commit(site.drawingPath, 1, sheet(site.assembly, 2));
  }
  async function initiate(title: string) {
    await button(page, "检查受影响项目").click();
    await panel.getByLabel("变更名称").fill(title);
    for (const [index, site] of [a, b].entries()) {
      const scope = panel.getByRole("region", { name: site.name });
      await expect(scope).toContainText("共用件修订 2");
      await scope.getByLabel("联合发布图纸").selectOption(site.drawing);
      await scope.getByRole("checkbox", { name: site.reviewer, exact: true }).check();
      await scope.getByRole("checkbox", { name: "限定发布生效范围" }).check();
      await scope.getByLabel("配置编码").fill("Standard");
      await scope.getByLabel("生效起日").fill("2026-12-01");
      await scope.getByLabel("生效止日").fill("2026-12-31");
      await scope.getByLabel("起始序列号").fill(String(100 + index * 100));
      await scope.getByLabel("终止序列号").fill(String(199 + index * 100));
    }
    const sent = page.waitForResponse(response => response.url().endsWith(endpoint) && response.request().method() === "POST");
    await button(page, "发起联合会签").click();
    const response = await sent;
    expect(response.status(), await response.text()).toBe(201);
    return { group: await response.json(), body: response.request().postDataJSON() };
  }
  const freeze = (id: string) => request.post(`${endpoint}/${id}/freeze`, { headers });
  const status = panel.getByRole("status", { name: "联合发布状态" });
  const reviewerA = await browser.newContext();
  const reviewerB = await browser.newContext();
  try {
    const first = await initiate("升级共用安装板");
    expect(first.group.members).toHaveLength(2);
    expect((await post(endpoint, { ...first.body, members: [...first.body.members].reverse() })).id).toBe(first.group.id);
    expect((await request.get(`${a.root}/release-groups`, { headers: bearer(editor) })).ok()).toBe(true);
    expect(await (await request.get(`${a.root}/release-groups`, { headers: bearer(editor) })).json()).toEqual([]);
    expect((await request.get(`${endpoint}/${first.group.id}/manifest`, { headers: bearer(editor) })).status()).toBe(404);

    const left = await reviewerA.newPage(), right = await reviewerB.newPage();
    await actorPanel(left, a, editor);
    await actorPanel(right, b, viewer);
    for (const actor of [left, right]) await actor.getByText("发布会签", { exact: true }).click();
    const vote = async (actor: Page) => {
      await button(actor, "通过会签").click();
      await expect(actor.getByRole("status", { name: "会签状态" })).toHaveText("会签通过");
    };
    await vote(left);
    expect((await freeze(first.group.id)).status()).toBe(409);
    const memberA = first.group.members.find((row: { project_id: string }) => row.project_id === a.id);
    expect((await request.post(`${a.root}/engineering-releases/${memberA.id}/freeze`, { headers })).status()).toBe(409);
    await vote(right);
    await expect(status).toHaveText("会签通过");
    const moved = [a, b].sort((first, second) => first.id.localeCompare(second.id))[1];
    await commit(moved.drawingPath, 2, sheet(moved.assembly, 2, "生产签审图"));
    const stale = page.waitForResponse(response => response.url().endsWith(`${endpoint}/${first.group.id}/freeze`));
    await button(page, "冻结整组").click();
    expect((await stale).status()).toBe(409);
    await expect(panel.getByRole("alert")).toContainText("基线已推进");
    for (const site of [a, b]) {
      const jobs = await request.get(site.root + "/export-jobs", { headers });
      expect((await jobs.json()).filter((row: { document_kind?: string }) => row.document_kind === "release")).toHaveLength(0);
    }
    await button(page, "撤回整组").click();
    await expect(status).toHaveText("已撤回");

    const replacement = await initiate("按新基线联合发布");
    for (const actor of [left, right]) {
      await button(actor, "刷新会签记录").click();
      const site = actor === left ? a : b;
      const member = replacement.group.members.find((row: { project_id: string }) => row.project_id === site.id);
      await actor.getByRole("combobox", { name: "发布记录" }).selectOption(member.id);
      await vote(actor);
    }
    await expect(status).toHaveText("会签通过");
    const frozen = page.waitForResponse(response => response.url().endsWith(`${endpoint}/${replacement.group.id}/freeze`));
    await button(page, "冻结整组").click();
    const committed = await (await frozen).json();
    expect(committed.members.map((row: { frozen_at: string }) => row.frozen_at)).toEqual([committed.frozen_at, committed.frozen_at]);
    expect((await (await freeze(replacement.group.id)).json()).members.map((row: { export_job: string }) => row.export_job))
      .toEqual(committed.members.map((row: { export_job: string }) => row.export_job));
    const manifestDownload = page.waitForEvent("download", { timeout: 80_000 });
    await button(page, "下载联合清单").click({ timeout: 75_000 });
    const manifest = JSON.parse((await readFile((await (await manifestDownload).path())!)).toString());
    expect(manifest.part).toEqual({ kind: "part", project_id: shared.id, revision: 2 });
    expect(manifest.deliveries).toHaveLength(2);
    for (const [index, site] of [a, b].entries()) {
      const file = manifest.deliveries.find((row: { project_id: string }) => row.project_id === site.id);
      expect(file.assembly).toEqual({ id: site.assembly, revision: 2 });
      expect(file.drawing).toEqual({ id: site.drawing, revision: site.id === moved.id ? 3 : 2 });
      expect(file.effectivity.first_serial).toBe(100 + 100 * index);
      const response = await request.get(site.root + `/export-jobs/${file.file.job_id}/file`, { headers });
      expect(response.ok()).toBe(true);
      const bytes = await response.body();
      expect(sha256(bytes)).toBe(file.file.sha256);
      expect(bytes.length).toBe(file.file.size);
      const files = unzipSync(bytes);
      expect(JSON.parse(Buffer.from(files["manifest.json"]).toString()).approval.group_id).toBe(manifest.id);
      expect(JSON.parse(Buffer.from(files["bom.json"]).toString()).rows[0].revision).toBe(2);
    }
  } finally {
    await Promise.all([reviewerA.close(), reviewerB.close()]);
  }
});

test("E67F follows two levels of published geometry through assembly updates and freezes the exact dependency graph", async ({ page, request }) => {
  test.setTimeout(210_000);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const editorHeaders = { Authorization: "Bearer " + process.env.VIBE_TEST_EDITOR };
  const viewerHeaders = { Authorization: "Bearer " + process.env.VIBE_TEST_VIEWER };
  const reviewer = process.env.VIBE_TEST_EDITOR_NAME ?? "qa_editor";
  const viewer = process.env.VIBE_TEST_VIEWER_NAME ?? "qa_viewer";
  expect(process.env.VIBE_TEST_EDITOR && process.env.VIBE_TEST_VIEWER).toBeTruthy();
  async function post(path: string, data: object, status = 201, auth = headers) {
    const response = await request.post(path, { headers: auth, data });
    expect(response.status(), await response.text()).toBe(status);
    return response.json();
  }
  async function space(label: string) {
    const row = await post("/api/projects", { name: `E67F ${label} ${randomUUID().slice(0, 8)}` });
    return { id: row.id as string, name: row.name as string, path: `/api/projects/${row.id}` };
  }
  const commit = (path: string, base_revision: number, document: object) =>
    post(path + "/revisions", { base_revision, command_id: randomUUID(), document });
  const part = (project_id: string, revision: number) => ({ kind: "part", project_id, revision });
  const shared = await space("母基准"), intermediate = await space("一级派生"), leaf = await space("二级派生");
  const plate = (depth: number, name: string, support?: object) => ({
    features: [
      { kind: "sketch", id: "profile", profiles: [{ kind: "rectangle", width: 20, height: 10 }], ...(support && { support, offset: 1 }) },
      { kind: "extrude", id: "body", sketch: "profile", distance: depth },
    ],
    outputs: ["body"], publications: { [name]: { kind: "plane", reference: { source: "body", side: "+Z" } } },
  });
  const link = (project_id: string, publication: string) => ({ kind: "publication", project_id, revision: 1, publication });
  await commit(shared.path, 0, plate(2, "母基准面"));
  await commit(shared.path, 1, plate(4, "母基准面"));
  await commit(intermediate.path, 0, plate(2, "一级接口", link(shared.id, "母基准面")));
  await commit(leaf.path, 0, plate(2, "工作平面", link(intermediate.id, "一级接口")));
  for (const record of [shared, intermediate, leaf]) {
    await post(record.path + "/members", { member: reviewer, role: "viewer" }, 200);
    await post(record.path + "/members", { member: viewer, role: "viewer" }, 200);
  }
  async function site(label: string, mixed: boolean) {
    const root = await space(label);
    const assembly = await post(root.path + "/assemblies", { name: "整机总装" });
    const drawing = await post(root.path + "/drawings", { name: "整机总图" });
    await commit(root.path + "/assemblies/" + assembly.id, 0, { instances: [
      { id: "derived", name: "派生底板", fixed: true, source: part(leaf.id, 1) },
      ...(mixed ? [{ id: "direct", name: "直接安装板", fixed: true, translation: [50, 0, 0], source: part(shared.id, 2) }] : []),
    ] });
    await commit(root.path + "/drawings/" + drawing.id, 0, { title: "整机", include_bom: true,
      source: { kind: "assembly", assembly_id: assembly.id, revision: 1 }, views: [{ id: "top", kind: "top" }] });
    await post(root.path + "/members", { member: reviewer, role: "editor" }, 200);
    await post(root.path + "/members", { member: viewer, role: "viewer" }, 200);
    return { ...root, assembly: assembly.id as string, drawing: drawing.id as string };
  }
  const a = await site("一厂混合基线", true), b = await site("二厂间接引用", false);
  const endpoint = "/api/release-groups";
  const impactUrl = `${endpoint}/impact?part=${shared.id}&revision=2`;
  const candidates = { title: "升级两级派生基准", part: part(shared.id, 2),
    members: [a, b].map(site => ({ project_id: site.id, drawing_id: site.drawing, drawing_revision: 1, reviewers: [reviewer] })) };
  expect((await post(endpoint, { ...candidates, command_id: randomUUID() }, 409)).detail.message).toContain("衍生引用");
  await enter(page);
  await button(page, "打开列表").click();
  async function open(record: typeof shared) {
    await page.getByLabel("打开项目", { exact: true }).selectOption(record.id);
    await expect(page.locator(".project-heading")).toHaveText(record.name);
  }
  async function drawing(site: typeof a, number: number) {
    await button(page, "工程图").click();
    await page.getByLabel("打开图纸", { exact: true }).selectOption(site.drawing);
    await expect(page.getByRole("region", { name: "工程图工作台" }).locator(".saved-state"))
      .toHaveText(`已保存 · 图纸修订 ${number}`);
  }
  const panel = page.getByRole("region", { name: "联合发布" });
  async function inspect() {
    await page.getByText("联合发布", { exact: true }).click();
    await panel.getByLabel("共用零件").selectOption(shared.id);
    await button(page, "检查受影响项目").click();
  }
  await open(a);
  await drawing(a, 1);
  await inspect();
  const scope = panel.getByRole("region", { name: a.name });
  await expect(scope).toContainText("共用件修订 1、2 · 等待更新基线");
  await expect(panel.getByRole("region", { name: b.name })).toContainText("共用件修订 1 · 等待更新基线");
  await scope.getByText("查看衍生引用", { exact: true }).click();
  await expect(scope.getByText(`${leaf.name} 修订 1 引用 ${intermediate.name} 修订 1 · 一级接口 · 特征 profile`)).toBeVisible();
  await expect(scope.getByText(`${intermediate.name} 修订 1 引用 ${shared.name} 修订 1 · 母基准面 · 特征 profile`)).toBeVisible();
  for (const [record, publication, height] of [[intermediate, "一级接口", 7], [leaf, "工作平面", 10]] as const) {
    await open(record);
    await button(page, "零件").click();
    await page.getByText("关联基准", { exact: true }).click();
    await button(page, "检查源修订").click();
    await button(page, "采用源修订 2").click();
    const revised = await save(page, record.id, 2);
    expect(revised.measurements.publications[publication].origin[2]).toBeCloseTo(height, 6);
  }
  expect((await revision(request, leaf.id, 1)).measurements.publications.工作平面.origin[2]).toBeCloseTo(8, 6);
  for (const site of [b, a]) {
    await open(site);
    await button(page, "装配").click();
    await page.getByLabel("打开装配", { exact: true }).selectOption(site.assembly);
    await page.getByRole("button", { name: "派生底板 derived" }).click();
    await button(page, "采用新来源修订").click();
    await button(page, "保存装配修订").click();
    await expect(page.getByRole("region", { name: "装配工作台" }).locator(".saved-state")).toHaveText("已保存 · 装配修订 2");
    await drawing(site, 1);
    await button(page, "采用图纸来源新修订").click();
    await button(page, "保存图纸修订").click();
    await expect(page.getByRole("region", { name: "工程图工作台" }).locator(".saved-state")).toHaveText("已保存 · 图纸修订 2");
  }
  await page.getByText("联合发布", { exact: true }).click();
  await panel.getByLabel("共用零件").selectOption(shared.id);
  await button(page, "检查受影响项目").click();
  await panel.getByLabel("变更名称").fill(candidates.title);
  for (const site of [a, b]) {
    const area = panel.getByRole("region", { name: site.name });
    await expect(area).toContainText("共用件修订 2");
    await area.getByLabel("联合发布图纸").selectOption(site.drawing);
    await area.getByRole("checkbox", { name: reviewer, exact: true }).check();
  }
  const newRelease = page.waitForResponse(response => response.url().endsWith(endpoint) && response.request().method() === "POST");
  await button(page, "发起联合会签").click();
  const submitted = await newRelease;
  expect(submitted.status(), await submitted.text()).toBe(201);
  const group = await submitted.json();
  for (const member of group.members) {
    await post(`/api/projects/${member.project_id}/engineering-releases/${member.id}/vote`,
      { command_id: randomUUID(), decision: "approve", note: "核对冻结的派生引用" }, 200, editorHeaders);
  }
  await button(page, "冻结整组").click();
  const downloaded = page.waitForEvent("download", { timeout: 80_000 });
  await button(page, "下载联合清单").click({ timeout: 75_000 });
  const manifest = JSON.parse((await readFile((await (await downloaded).path())!)).toString());
  expect(manifest.part).toEqual(part(shared.id, 2));
  for (const entry of manifest.deliveries) {
    const expectedTrace = { target: part(shared.id, 2),
      roots: (entry.project_id === a.id ? [part(leaf.id, 2), part(shared.id, 2)] : [part(leaf.id, 2)])
        .sort((left, right) => left.project_id.localeCompare(right.project_id)),
      links: [
        { consumer: part(leaf.id, 2), source: part(intermediate.id, 2), feature: "profile", publication: "一级接口" },
        { consumer: part(intermediate.id, 2), source: part(shared.id, 2), feature: "profile", publication: "母基准面" },
      ].sort((left, right) => left.consumer.project_id.localeCompare(right.consumer.project_id)),
    };
    expect(entry.part_trace).toEqual(expectedTrace);
    const file = await request.get(`/api/projects/${entry.project_id}/export-jobs/${entry.file.job_id}/file`, { headers });
    expect(file.ok(), await file.status()).toBe(true);
    const bytes = await file.body();
    expect(sha256(bytes)).toBe(entry.file.sha256);
    const files = unzipSync(bytes);
    const metadata = JSON.parse(Buffer.from(files["manifest.json"]).toString());
    expect(metadata.part_trace).toEqual(expectedTrace);
    const archive = unzipSync(files["project.vibecatia"]);
    const native = JSON.parse(Buffer.from(archive["manifest.json"]).toString());
    for (const edge of expectedTrace.links) {
      expect(native.parts[edge.consumer.project_id].revisions["2"].features[0].support).toMatchObject({
        project_id: edge.source.project_id, revision: 2, publication: edge.publication,
      });
    }
  }
  const manifestUrl = `${endpoint}/${group.id}/manifest`;
  expect((await request.get(manifestUrl, { headers: viewerHeaders })).ok()).toBe(true);
  await post(intermediate.path + "/members", { member: viewer, role: null }, 200);
  expect((await request.get(manifestUrl, { headers: viewerHeaders })).status()).toBe(404);
  expect(await (await request.get(impactUrl, { headers: viewerHeaders })).json()).toEqual([]);
});

test("E27 restores a Linux release over HTTPS with both revisions, a draft, access, and immutable deliveries", async ({ page, browser }) => {
  test.skip(!releaseFixtureConfigured(), "Requires disposable Compose, PostgreSQL clients and an Nginx image.");
  test.setTimeout(240_000);
  const token = requireTestDeployment();
  const headers = { Authorization: "Bearer " + token };
  const viewerToken = process.env.VIBE_TEST_VIEWER;
  expect(viewerToken).toBeTruthy();
  const name = "E27 归档安装板 " + randomUUID().slice(0, 8);
  await enter(page);
  const id = await newPart(page, name);
  const path = "/api/projects/" + id;
  await button(page, "安装板模板").click();
  const initial = await save(page, id, 1);
  const source = await page.request.get(path + "/revisions/1/export/step", { headers, maxRetries: 2 });
  expect(source.ok()).toBe(true);
  const sourceBytes = await source.body();
  const upload = await page.request.post(path + "/assets/step?filename=original.step", { headers, data: sourceBytes });
  expect(upload.status()).toBe(201);
  const asset = await upload.json();
  const imported = { parameters: {}, features: [{ id: "source_shape", kind: "step_import", name: "original.step", asset_id: asset.id }], outputs: ["source_shape"] };
  const next = await page.request.post(path + "/revisions", {
    headers, data: { base_revision: 1, command_id: randomUUID(), document: imported },
  });
  expect(next.status()).toBe(201);
  const second = await next.json();
  const grant = await page.request.post(path + "/members", { headers, data: { member: "qa_viewer", role: "viewer" } });
  expect(grant.ok()).toBe(true);
  const draft = await page.request.post(path + "/draft", {
    headers, data: { draft_version: null, base_revision: 2, document: { ...imported, parameters: { test_clearance: 8 } } },
  });
  expect(draft.ok()).toBe(true);
  const frozen = await draft.json();
  const queued = await page.request.post(path + "/revisions/2/export-jobs", {
    headers, data: { command_id: randomUUID(), format: "step" },
  });
  expect(queued.status()).toBe(202);
  const job = await queued.json();
  const filePath = path + "/export-jobs/" + job.id + "/file";
  await expect.poll(async () => (await page.request.get(path + "/export-jobs/" + job.id, { headers, maxRetries: 2 })).json(),
    { timeout: 30_000 }).toMatchObject({ status: "succeeded", revision: 2 });
  const originalDelivery = await page.request.get(filePath, { headers, maxRetries: 2 });
  expect(originalDelivery.ok()).toBe(true);
  const originalDigest = sha256(await originalDelivery.body());
  expect(originalDelivery.headers()["x-content-sha256"]).toBe(originalDigest);

  await restoredRelease(async origin => {
    const open = async (key: string, actor: Page) => {
      await actor.addInitScript(value => sessionStorage.setItem("vibecatia-token", value), key);
      await actor.goto(origin);
      await expect(button(actor, "断开连接")).toBeEnabled();
      await button(actor, "打开列表").click();
      await actor.getByLabel("打开项目", { exact: true }).selectOption(id);
      await expect(actor.locator(".project-heading")).toHaveText(name);
    };
    const owner = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: true, acceptDownloads: true });
    const viewer = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: true });
    try {
      const ownerPage = await owner.newPage();
      const requests = new Set<string>();
      ownerPage.on("request", call => {
        const address = new URL(call.url());
        if (address.pathname.startsWith("/api/")) requests.add(address.origin);
      });
      await open(token, ownerPage);
      expect(new URL(ownerPage.url()).protocol).toBe("https:");
      expect(await ownerPage.evaluate(() => window.isSecureContext)).toBe(true);
      await expect(ownerPage.getByLabel("CAD 三维视口", { exact: true })).toBeVisible();
      await expect(button(ownerPage, "恢复个人草稿")).toBeVisible();
      expect([...requests]).toEqual([origin]);

      const firstAgain = await owner.request.get(path + "/revisions/1", { headers });
      const secondAgain = await owner.request.get(path + "/revisions/2", { headers });
      expect(await firstAgain.json()).toEqual(initial);
      expect(await secondAgain.json()).toEqual(second);
      const recoveredDraft = await owner.request.get(path + "/draft", { headers });
      expect(await recoveredDraft.json()).toEqual(frozen);
      const original = await owner.request.get(path + "/assets/" + asset.id + "/file", { headers });
      expect(original.headers()["x-content-sha256"]).toBe(sha256(sourceBytes));
      expect((await original.body()).equals(sourceBytes)).toBe(true);

      const exports = ownerPage.getByRole("region", { name: "导出任务" });
      const delivery = ownerPage.waitForEvent("download");
      await exports.getByRole("button", { name: "下载", exact: true }).click();
      expect(sha256(await readFile((await (await delivery).path())!))).toBe(originalDigest);
      await button(ownerPage, "导出当前修订 STEP").click();
      await expect(exports.getByRole("button", { name: "下载", exact: true })).toHaveCount(2, { timeout: 35_000 });

      const viewerPage = await viewer.newPage();
      await open(viewerToken!, viewerPage);
      const viewerHeader = { Authorization: "Bearer " + viewerToken };
      const access = await viewer.request.get(path, { headers: viewerHeader });
      expect(await access.json()).toMatchObject({ role: "viewer", current_revision: 2 });
      await expect(button(viewerPage, "恢复个人草稿")).toHaveCount(0);
      await expect(button(viewerPage, "保存修订")).toHaveCount(0);
      const privateDraft = await viewer.request.get(path + "/draft", { headers: viewerHeader });
      expect(privateDraft.status()).toBe(403);
    } finally {
      await Promise.all([owner.close(), viewer.close()]);
    }
  });
});
