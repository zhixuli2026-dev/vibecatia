import { expect, test, type APIRequestContext } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, enter, requireTestDeployment, revision, save } from "./support";

function publishedPlate(depth: number, name = "安装面", support?: object) {
  return {
    features: [
      { id: "profile", kind: "sketch", profiles: [{ kind: "rectangle", width: 20, height: 10 }],
        ...(support ? { support, offset: 2 } : {}) },
      { id: "pad", kind: "extrude", sketch: "profile", distance: depth },
    ],
    outputs: ["pad"],
    publications: { [name]: { kind: "plane", reference: { source: "pad", side: "+Z" } } },
  };
}

async function post(request: APIRequestContext, path: string, data: unknown, status = 201) {
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const reply = await request.post(path, { headers, data });
  expect(reply.status(), await reply.text()).toBe(status);
  return reply.json();
}

test("E12 rebinds a missing publication, rejects a loop, and detaches a fixed geometric reference", async ({ page, request }) => {
  const root = await post(request, "/api/projects", { name: "E12 同项目基准 " + randomUUID().slice(0, 8) });
  const eq = "/api/projects/" + root.id;
  const consumer = await post(request, eq + "/parts", { id: randomUUID(), name: "派生零件" });
  const child = "/api/projects/" + consumer.id;
  const bound = (number: number, publication: string) => ({ kind: "publication", project_id: root.id, revision: number, publication });
  const commit = (path: string, base_revision: number, document: object, status = 201) =>
    post(request, path + "/revisions", { command_id: randomUUID(), base_revision, document }, status);

  await commit(eq, 0, publishedPlate(6));
  const first = await commit(child, 0, publishedPlate(3, "派生面", bound(1, "安装面")));
  expect(first.measurements.publications.派生面.origin[2]).toBeCloseTo(11, 6);
  await commit(eq, 1, publishedPlate(12, "备用安装面"));
  await commit(child, 1, publishedPlate(3, "派生面", bound(2, "安装面")), 422);
  expect((await revision(request, consumer.id, 1)).document.features[0].support.publication).toBe("安装面");

  await enter(page);
  await button(page, "打开列表").click();
  await page.getByLabel("打开项目", { exact: true }).selectOption(root.id);
  await page.getByLabel("零件文档", { exact: true }).selectOption(consumer.id);
  await expect(page.locator(".project-heading")).toHaveText("派生零件");
  await page.getByText("关联基准", { exact: true }).click();
  await button(page, "检查源修订").click();
  await expect(page.getByText(/新修订需要重绑/)).toBeVisible();
  await button(page, "重绑 profile").click();
  await page.getByLabel("关联源修订", { exact: true }).selectOption("2");
  await page.getByLabel("关联发布平面", { exact: true }).selectOption("备用安装面");
  await button(page, "应用关联基准").click();
  const fixed = await save(page, consumer.id, 2);
  expect(fixed.measurements.publications.派生面.origin[2]).toBeCloseTo(17, 6);

  const cyclic = await commit(eq, 2, publishedPlate(12, "备用安装面", { kind: "publication",
    project_id: consumer.id, revision: 2, publication: "派生面" }), 422);
  expect(cyclic.detail.message).toContain("循环");
  await button(page, "断开并保留基准 profile").click();
  const isolated = await save(page, consumer.id, 3);
  expect(isolated.document.features[0].support.kind).toBe("fixed_plane");
  expect(isolated.measurements.publications.派生面.origin[2]).toBeCloseTo(17, 6);
});
