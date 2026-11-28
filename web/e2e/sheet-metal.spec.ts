import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, enter, newPart, requireTestDeployment, save } from "./support";

test("E14 folds and flattens a punched flange using both K factor and process allowance", async ({ page, request }) => {
  await enter(page);
  const id = await newPart(page, "E14 翻边外罩 " + randomUUID().slice(0, 8));
  const initial = {
    parameters: {},
    features: [{ kind: "sheet_metal", id: "sheet", width: 40, thickness: 2, k_factor: 0.4,
      panels: [{ id: "base", length: 60, bend: { radius: 3, angle: 90 } }, { id: "flange", length: 25 }],
      holes: [{ id: "mount", panel: "flange", along: 10, across: 20, diameter: 6 }],
      cuts: [
        { id: "slot", kind: "slot", panel: "flange", along: 17, across: 30, length: 12, width: 4, direction: "across" },
        { id: "bend_relief", kind: "bend_relief", panel: "base", side: "far", before: 3, after: 4, depth: 4 },
      ],
    }], outputs: ["sheet"],
  };
  await page.getByText("模型定义", { exact: true }).click();
  await page.getByLabel("模型定义 JSON", { exact: true }).fill(JSON.stringify(initial));
  await button(page, "应用到草稿").click();
  const generated = await save(page, id, 1);
  const k = generated.measurements.sheet_metal.sheet;
  expect(k.length).toBeCloseTo(85 + Math.PI / 2 * (3 + 0.4 * 2), 5);
  expect(k.bends[0].direction).toBe("up");
  expect(k.cutouts[0].direction).toBe("across");
  const relief = k.bends[0];
  expect(relief.end_y).toBeCloseTo(36, 5);
  await page.locator(".feature-list").getByText("sheet", { exact: true }).click();
  await button(page, "编辑特征").click();
  await page.getByLabel("折弯角 °", { exact: true }).fill("-90");
  await button(page, "添加工艺记录").click();
  await page.getByLabel("折弯余量 mm", { exact: true }).fill("7");
  await button(page, "应用特征").click();
  const formed = await save(page, id, 2);
  const table = formed.measurements.sheet_metal.sheet;
  expect(table.length).toBeCloseTo(92, 6);
  expect(table.bends[0].direction).toBe("down");
  expect(table.holes[0].x).toBeCloseTo(77, 6);
  expect(formed.measurements.solid_count).toBe(1);

  await button(page, "查看展开图").click();
  await expect(page.getByRole("img", { name: "钣金展开图" })).toBeVisible();
  const pending = page.waitForEvent("download");
  await button(page, "下载展开 DXF").click();
  const downloaded = await pending;
  const dxf = (await readFile((await downloaded.path())!)).toString();
  expect(dxf).toContain("BEND_DOWN");
  const values = dxf.split(/\r?\n/).map(line => line.trim());
  const entities = values.findIndex((line, index) => line === "ENTITIES" && values[index - 1] === "2");
  expect(entities).toBeGreaterThan(0);
  const lines = values.slice(entities + 1, values.indexOf("ENDSEC", entities));
  const x = lines.filter((line, index) => index % 2 === 1 && lines[index - 1] === "10").map(Number);
  expect(Math.max(...x.filter(Number.isFinite))).toBeCloseTo(92, 6);

  await button(page, "工程图").click();
  await page.getByRole("textbox", { name: "新图纸名称" }).fill("圆孔和翻边展开");
  await button(page, "新建图纸").click();
  await page.getByLabel("图纸源模型", { exact: true }).selectOption("part:" + id);
  const views = page.getByRole("region", { name: "选用图纸视图" });
  await views.getByRole("checkbox", { name: "等轴测", exact: true }).uncheck();
  await views.getByRole("checkbox", { name: "钣金展开", exact: true }).check();
  const response = page.waitForResponse(reply => /\/drawings\/[a-f0-9-]+\/revisions$/.test(reply.url()) && reply.request().method() === "POST");
  await button(page, "保存图纸修订").click();
  const committed = await response;
  expect(committed.status(), await committed.text()).toBe(201);
  const row = await committed.json();
  expect(row.document.source.revision).toBe(2);
  const revisions = "/api/projects/" + id + "/drawings";
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const drawing = (await (await request.get(revisions, { headers })).json())[0];
  const sheet = await request.get(revisions + "/" + drawing.id + "/revisions/1/sheet", { headers });
  const flat = (await sheet.json()).views.find(item => item.flat_feature === "sheet");
  expect(flat.size[0]).toBeCloseTo(92, 6);
});
