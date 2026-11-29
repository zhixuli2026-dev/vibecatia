import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { button, designTurns, enter, newPart, requireTestDeployment, revision, save } from "./support";

const label = (page: Page, title: string) => page.getByLabel(title, { exact: true });
const option = (page: Page, title: string, value: string) => label(page, title).selectOption(value);
const fill = (page: Page, title: string, value: number) => label(page, title).fill(String(value));
type Point = [number, number, number];

function close(actual: number, expected: number, tolerance = 1e-5) {
  expect(Math.abs(actual - expected), `${actual} ≈ ${expected}`).toBeLessThan(tolerance);
}

async function part(page: Page, name: string) {
  return newPart(page, name + " " + randomUUID().slice(0, 8));
}

async function apply(page: Page) {
  await button(page, "应用曲面命令").click();
  return (await page.locator(".selection").filter({ hasText: /^选中 · / }).innerText()).split(" · ")[1];
}

async function command(page: Page, kind: string, settings?: () => Promise<void>, retain = false) {
  await button(page, "线框与曲面").click();
  await option(page, "线框或曲面命令", kind);
  await settings?.();
  if (retain) await page.getByRole("checkbox", { name: "保留源几何可见" }).check();
  return apply(page);
}

async function edit(page: Page, id: string, settings: () => Promise<void>) {
  await page.locator(".feature-list button").filter({ has: page.getByText(id, { exact: true }) }).click();
  await button(page, "编辑曲面特征").click();
  await settings();
  await apply(page);
}

async function curve(page: Page, points: Point[], settings: { closed?: boolean; spline?: boolean; bezier?: boolean } = {}) {
  return command(page, "curve", async () => {
    if (settings.spline) await option(page, "曲线类型", "spline");
    if (settings.bezier) await option(page, "曲线类型", "bezier");
    if (settings.closed) await page.getByRole("checkbox", { name: "闭合曲线" }).check();
    for (let index = 0; index < points.length; index++) {
      if (index >= 2) await button(page, "添加曲线点").click();
      for (const [axis, value] of points[index].entries()) {
        await fill(page, `点 ${index + 1} ${"XYZ"[axis]} mm`, value);
      }
    }
  });
}

async function floor(page: Page) {
  const border = await curve(page, [[0, 0, 0], [30, 0, 0], [30, 20, 0], [0, 20, 0]], { closed: true });
  return command(page, "surface_fill", async () => { await option(page, "闭合边界", border); });
}

async function extrude(page: Page, curveId: string, axis: string, distance: number) {
  return command(page, "surface_extrude", async () => {
    await option(page, "截面曲线", curveId);
    await option(page, "拉伸轴", axis);
    await fill(page, "曲面拉伸距离 mm", distance);
  });
}

async function cutter(page: Page) {
  const blade = await curve(page, [[15, -5, -5], [15, 25, -5]]);
  return extrude(page, blade, "Z", 10);
}

async function reopen(page: Page, id: string) {
  await page.reload();
  await button(page, "打开列表").click();
  await option(page, "打开项目", id);
  await expect(button(page, "线框与曲面")).toBeVisible();
}

async function rejectedSave(page: Page, pattern: RegExp) {
  await button(page, "保存修订").click();
  await expect(page.getByRole("alert").filter({ hasText: pattern })).toBeVisible({ timeout: 25_000 });
}

test("E33 creates editable spatial wires, projects, intersects and recovers from invalid projection", async ({ page }) => {
  await enter(page);
  let id = await part(page, "E33 四点空间样条");
  const folded = await curve(page, [[0, 0, 0], [10, 20, 0], [10, 20, 30]]);
  close((await save(page, id, 1)).measurements.curve_length, Math.sqrt(500) + 30);
  const points: Point[] = [[0, 0, 0], [12, 5, 4], [24, 0, 9], [32, 4, 6]];
  const spline = await curve(page, points, { spline: true });
  const data = await save(page, id, 2);
  close(data.measurements.curve_length, Math.sqrt(500) + 30 + 39.1400, 0.001);
  expect(data.document.features.find((item: { id: string }) => item.id === spline).points).toEqual(points);
  for (const point of points) {
    const projection = await page.request.post(`/api/projects/${id}/revisions/2/selection/edge`, {
      headers: { Authorization: "Bearer " + requireTestDeployment() },
      data: { point, source: spline, tolerance: 0.01 },
    });
    expect(projection.ok()).toBe(true);
    expect((await projection.json()).reference.source).toBe(spline);
  }
  await reopen(page, id);
  await expect(page.locator(".feature-list").getByText(folded, { exact: true })).toBeVisible();
  await edit(page, spline, async () => { await fill(page, "点 3 Z mm", 10); });
  const edited = await save(page, id, 3);
  expect(edited.measurements.curve_length).not.toBeCloseTo(data.measurements.curve_length, 2);

  id = await part(page, "E33 投影和目标");
  const panel = await floor(page);
  const guide = await curve(page, [[5, 10, 5], [25, 10, 5]]);
  await save(page, id, 1);
  const projection = await command(page, "curve_projection", async () => {
    await option(page, "源曲线", guide);
    await option(page, "投影目标", panel);
    await fill(page, "方向 Z", 0);
  });
  await rejectedSave(page, /投影.*方向|方向.*零|方向.*无效/);
  await edit(page, projection, async () => { await fill(page, "方向 Z", -1); });
  const projected = await save(page, id, 2);
  close(projected.measurements.curve_length, 20);
  expect(projected.document.features.at(-1).target).toBe(panel);

  id = await part(page, "E33 交线和端部延长");
  const base = await floor(page);
  const wall = await cutter(page);
  const intersection = await command(page, "surface_intersection", async () => {
    await option(page, "第一面", base);
    await option(page, "第二面", wall);
  });
  close((await save(page, id, 1)).measurements.curve_length, 20);
  await command(page, "curve_extend", async () => {
    await option(page, "源曲线", intersection);
    await option(page, "延伸端", "end");
    await fill(page, "延伸长度 mm", 5);
  });
  close((await save(page, id, 2)).measurements.curve_length, 25);
});

test("E34 rebuilds all four surface constructors from their upstream geometry", async ({ page }) => {
  await enter(page);
  let id = await part(page, "E34 拉伸");
  let profile = await curve(page, [[0, 0, 0], [20, 0, 0]]);
  await extrude(page, profile, "Z", 15);
  close((await save(page, id, 1)).measurements.surface_area, 300);
  await reopen(page, id);
  await edit(page, profile, async () => { await fill(page, "点 2 X mm", 24); });
  close((await save(page, id, 2)).measurements.surface_area, 360);
  close((await revision(page.request, id, 1)).measurements.surface_area, 300);

  id = await part(page, "E34 旋转");
  profile = await curve(page, [[10, 0, 0], [10, 0, 20]]);
  const tube = await command(page, "surface_revolve");
  close((await save(page, id, 1)).measurements.surface_area, 400 * Math.PI);
  await reopen(page, id);
  await edit(page, tube, async () => { await fill(page, "旋转角 °", 180); });
  close((await save(page, id, 2)).measurements.surface_area, 200 * Math.PI);
  close((await revision(page.request, id, 1)).measurements.surface_area, 400 * Math.PI);

  for (const kind of ["surface_loft", "surface_sweep"]) {
    id = await part(page, "E34 " + kind);
    profile = await curve(page, [[0, 0, 0], [20, 0, 0]]);
    const isLoft = kind === "surface_loft";
    const driver = await curve(page, isLoft ? [[0, 0, 15], [20, 0, 15]] : [[0, 0, 0], [0, 0, 15]]);
    await command(page, kind, async () => {
      if (!isLoft) {
        await option(page, "截面曲线", profile);
        await option(page, "路径曲线", driver);
      }
    });
    close((await save(page, id, 1)).measurements.surface_area, 300);
    await reopen(page, id);
    await edit(page, driver, async () => {
      if (isLoft) await fill(page, "点 1 Z mm", 18);
      await fill(page, "点 2 Z mm", 18);
    });
    close((await save(page, id, 2)).measurements.surface_area, 360);
    close((await revision(page.request, id, 1)).measurements.surface_area, 300);
  }
});

test("E35 extends analytic and spline surfaces and preserves the last valid revision", async ({ page }) => {
  await enter(page);
  let id = await part(page, "E35 圆柱片边界");
  await curve(page, [[10, 0, 0], [10, 0, 20]]);
  await command(page, "surface_revolve");
  const initial = await save(page, id, 1);
  const extended = await command(page, "surface_extend");
  await rejectedSave(page, /周期/);
  close((await revision(page.request, id, 1)).measurements.surface_area, initial.measurements.surface_area);
  await edit(page, extended, async () => { await option(page, "延伸边界", "v_max"); });
  close((await save(page, id, 2)).measurements.size[2], 25);

  id = await part(page, "E35 双向延伸样条覆面");
  const samples: Point[] = [[0, 0, 0], [5, 0, 1], [15, 0, 6], [20, 0, 10]];
  await curve(page, samples, { spline: true });
  await curve(page, samples.map(([x, , z]) => [x, 10, z]), { spline: true });
  await command(page, "surface_loft");
  const base = (await save(page, id, 1)).measurements;
  await command(page, "surface_extend", async () => {
    await option(page, "延伸边界", "u_max");
    await fill(page, "延伸长度 mm", 4);
  });
  const u = (await save(page, id, 2)).measurements;
  expect(u.surface_area).toBeGreaterThan(base.surface_area);
  await command(page, "surface_extend", async () => {
    await option(page, "延伸边界", "v_min");
    await fill(page, "延伸长度 mm", 2);
  });
  const v = (await save(page, id, 3)).measurements;
  expect(v.surface_area).toBeGreaterThan(u.surface_area);
  close((await revision(page.request, id, 1)).measurements.surface_area, base.surface_area);

  id = await part(page, "E35 平面偏置");
  await floor(page);
  await command(page, "surface_offset");
  const shifted = (await save(page, id, 1)).measurements;
  close(shifted.surface_area, 600);
  close(Math.abs(shifted.maximum[2]), 2);
});

async function download(page: Page, format: "iges" | "step", number: number) {
  await option(page, "导出格式", format);
  await button(page, "导出当前修订 " + format.toUpperCase()).click();
  const job = page.getByRole("region", { name: "导出任务" }).getByRole("listitem")
    .filter({ hasText: `修订 ${number} · ${format.toUpperCase()}` });
  const pending = page.waitForEvent("download");
  await job.getByRole("button", { name: "下载", exact: true }).click({ timeout: 30_000 });
  const file = await pending;
  return readFile((await file.path())!);
}

test("E40 corrects a rejected stitching tolerance, measures internal G2, and heals a gap without moving the reference", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E40 片体接缝");
  const left = await extrude(page, await curve(page, [[-10, 0, 0], [0, 0, 0]]), "Y", 20);
  const contact = await curve(page, [[0.0001, 0, 0], [10, 0, 0]]);
  const right = await extrude(page, contact, "Y", 20);
  await save(page, id, 1);
  const join = await command(page, "surface_join", async () => {
    await fill(page, "缝合容差 mm", 0.000001);
  });
  const rejected = page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith("/revisions"));
  await rejectedSave(page, /缝合容差/);
  const detail = (await (await rejected).json()).detail;
  expect(detail.guide_lines).toHaveLength(2);
  close(Math.abs(detail.guide_lines[0][0][0] - detail.guide_lines[1][0][0]), 0.0001);
  await edit(page, join, async () => { await fill(page, "缝合容差 mm", 0.001); });
  await save(page, id, 2);
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await option(page, "第一曲面", join);
  await page.getByRole("checkbox", { name: "检查壳内接缝与开边" }).check();
  await page.getByRole("checkbox", { name: "检查 G2 曲率" }).check();
  const inspection = page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith("/surface-continuity"));
  await button(page, "测量曲面连续性").click();
  const report = await (await inspection).json();
  expect(report.status).toBe("g2");
  expect(report.open_boundaries).toHaveLength(6);
  await expect(button(page, "定位开边")).toBeVisible();

  await button(page, "零件").click();
  await command(page, "surface_heal", async () => {
    await option(page, "固定边来源", left);
    await option(page, "固定边定位", "x_max");
    await option(page, "移动边来源", right);
    await option(page, "移动边定位", "x_min");
    await fill(page, "最大修复位移 mm", 0.01);
  });
  const repaired = await save(page, id, 3);
  expect(repaired.document.features.at(-1)).toMatchObject({ kind: "surface_heal", fixed: { source: left }, moving: { source: right } });
  expect((await revision(page.request, id, 1)).document.features.find(item => item.id === contact).points[0][0]).toBe(0.0001);
});

test("E41 bridges two boundaries picked in the viewport and proves G2 against both supports", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E41 空间过渡面");
  const a = await extrude(page, await curve(page, [[-10, 0, 0], [0, 0, 0]]), "Y", 20);
  const b = await extrude(page, await curve(page, [[10, 0, 3], [20, 0, 3]]), "Y", 20);
  const base = await save(page, id, 1);
  const bridge = await command(page, "surface_blend", async () => {
    const view = label(page, "曲面选取三维视口");
    await button(page, "拾取第一边").click();
    await expect(view).toBeVisible();
    await button(page, "俯视").click();
    async function pick(x: number, z: number) {
      const { width, height } = (await view.boundingBox())!;
      const tangent = Math.tan(19 * Math.PI / 180);
      const distance = Math.hypot(...base.measurements.size) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
      const pixels = height / (2 * tangent * (distance + 1.5 - z));
      await view.click({ position: { x: width / 2 + (x - 5) * pixels, y: height / 2 } });
    }
    await pick(-0.2, 0);
    await expect(label(page, "第一边定位")).toHaveValue("picked");
    await button(page, "拾取第二边").click();
    await pick(10.2, 3);
    await expect(label(page, "第二边定位")).toHaveValue("picked");
    await option(page, "第一边连续性", "g2");
    await option(page, "第二边连续性", "g2");
  }, true);
  const applied = await save(page, id, 2);
  expect(applied.document.features.at(-1)).toMatchObject({ first: { source: a, edge: { source: a } }, second: { source: b, edge: { source: b } } });
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await page.getByRole("checkbox", { name: "检查 G2 曲率" }).check();
  for (const support of [a, b]) {
    await option(page, "第一曲面", support);
    await option(page, "第二曲面", bridge);
    await button(page, "测量曲面连续性").click();
    await expect(page.getByRole("status").filter({ hasText: "G2 曲率连续" })).toBeVisible();
  }
  const view = label(page, "几何差异三维视口");
  await expect(button(page, "斑马纹")).toBeVisible();
  const original = await view.screenshot();
  await button(page, "斑马纹").click();
  await expect(button(page, "斑马纹")).toHaveAttribute("aria-pressed", "true");
  await expect.poll(async () => (await view.screenshot()).equals(original)).toBe(false);
  const striped = await view.screenshot();
  await button(page, "反射线").click();
  await expect.poll(async () => (await view.screenshot()).equals(striped)).toBe(false);
});

async function transitionSupports(page:Page) {
  await enter(page);
  const id=await part(page,"E74 双边过渡");
  const left=await extrude(page,await curve(page,[[-10,0,0],[0,0,0]]),"Y",20);
  const right=await extrude(page,await curve(page,[[10,0,3],[20,0,3]]),"Y",20);
  await save(page,id,1);
  return {id,left,right};
}

test("E74C sews a G2 transition with manual arc-length correspondence and different end tensions",async({page,request})=>{
  test.setTimeout(240_000);
  const {id,left,right}=await transitionSupports(page);
  const bridge=await command(page,"surface_blend",async()=>{
    await option(page,"第一边来源",left); await option(page,"第一边定位","x_max");
    await option(page,"第二边来源",right); await option(page,"第二边定位","x_min");
    await option(page,"第一边连续性","g2"); await option(page,"第二边连续性","g2");
    await fill(page,"第一边张力",.65); await option(page,"第一边张力规律","linear"); await fill(page,"第一边末端张力",1.2);
    await fill(page,"第二边张力",1.1); await option(page,"第二边张力规律","smoothstep"); await fill(page,"第二边末端张力",.75);
    for(const [i,a,b] of [[1,.28,.4],[2,.7,.62]]){
      await button(page,"添加对应点").click();
      await fill(page,`对应点 ${i} 第1边比例`,a); await fill(page,`对应点 ${i} 第2边比例`,b);
    }
  },true);
  const first=await save(page,id,2);
  const stations=first.measurements.coupled_blends[bridge].stations;
  expect(stations).toHaveLength(4);
  const yRatio=(p:number,start:number,end:number)=>(p-start)/(end-start);
  close(yRatio(stations[1].section_mm[16][1],stations[0].section_mm[16][1],stations[3].section_mm[16][1]),.4);
  close(stations[1].end_derivatives_mm[0],10*(.65+.55*.28));
  await button(page,"定位截面 28% → 40%").click();
  await edit(page,bridge,async()=>{await fill(page,"对应点 1 第2边比例",.75);});
  await button(page,"预览").click();
  await expect(page.getByRole("alert")).toContainText("对应点不能重合或交叉");
  await edit(page,bridge,async()=>{await fill(page,"对应点 1 第2边比例",.34);});
  await save(page,id,3);
  const join=await command(page,"surface_join",async()=>{
    await option(page,"曲面 1",left); await option(page,"曲面 2",bridge);
    await button(page,"添加曲面").click(); await option(page,"曲面 3",right);
    await fill(page,"缝合容差 mm",.001);
  });
  const joined=await save(page,id,4);
  expect(joined.document.outputs).toContain(join);
  const step=await request.get(`/api/projects/${id}/revisions/4/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(step.ok()).toBe(true); expect(await step.text()).toContain("OPEN_SHELL");
  expect((await revision(request,id,2)).measurements.coupled_blends[bridge].stations[1].second_ratio).toBe(.4);
});

test("E74D real conversation tunes one coupling station while preserving both G2 supports and the other law",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {id,left,right}=await transitionSupports(page);
  const bridge=await command(page,"surface_blend",async()=>{
    await option(page,"第一边来源",left); await option(page,"第一边定位","x_max");
    await option(page,"第二边来源",right); await option(page,"第二边定位","x_min");
    await option(page,"第一边连续性","g2"); await option(page,"第二边连续性","g2");
  },true);
  const original=await save(page,id,2);
  await page.locator(".feature-list").getByText(bridge,{exact:true}).click();
  await button(page,"设计对话").click();
  async function send(prompt:string,n:number) {
    await label(page,"校验通过后直接保存").check(); await label(page,"设计要求").fill(prompt);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:130_000});
    return revision(request,id,n);
  }
  const first=await send("调整我选中的桥接面。第一边弧长 28% 和 70% 分别对到第二边 40% 和 62%。第一边张力从 0.65 线性变到 1.2，第二边从 1.1 按 S 形变到 0.75。保留两个 G2 支撑和原来的可见面。",3);
  const second=await send("沿用刚才的桥接，仅将第一组对应点在第二边的位置改成 34%，其余对应、方向和张力保持。",4);
  const before=first.document.features.at(-1);
  expect(before.coupling_points).toEqual([{first:.28,second:.4},{first:.7,second:.62}]);
  expect(before.first_law).toEqual({kind:"linear",end:1.2});
  expect(before.second_law).toEqual({kind:"smoothstep",end:.75});
  expect(second.document.features.at(-1)).toEqual({...before,coupling_points:[{first:.28,second:.34},{first:.7,second:.62}]});
  expect(second.document.outputs).toEqual(original.document.outputs);
  expect(second.document.features.slice(0,-1)).toEqual(original.document.features.slice(0,-1));
  expect(second.measurements.coupled_blends[bridge].stations[1].section_mm[16][1]).not.toBeCloseTo(
    first.measurements.coupled_blends[bridge].stations[1].section_mm[16][1],2);
});

async function eccentricCollars(page:Page) {
  await enter(page);
  const id=await part(page,"E74 偏心接管");
  const a=await curve(page,[[10,0,0],[10,0,5]]);
  const lower=await command(page,"surface_revolve",async()=>{await option(page,"截面曲线",a);});
  const b=await curve(page,[[10,0,15],[10,0,20]]);
  const upper=await command(page,"surface_revolve",async()=>{
    await option(page,"截面曲线",b); await fill(page,"轴原点 X mm",2);
  });
  const saved=await save(page,id,1);
  return {id,lower,upper,saved};
}

async function collarBoundaries(page:Page,lower:string,upper:string) {
  await option(page,"第一边来源",lower);await option(page,"第一边定位","z_max");
  await option(page,"第二边来源",upper);await option(page,"第二边定位","z_min");
  await option(page,"第一边连续性","g2");await option(page,"第二边连续性","g2");
}

async function pickCollarRim(page:Page,viewport:string,size:number[],x:number,z:number,radius:number) {
  const view=label(page,viewport);
  await expect(view).toHaveAttribute("aria-busy","false");
  const {width,height}=(await view.boundingBox())!;
  const tangent=Math.tan(19*Math.PI/180);
  const distance=Math.hypot(...size)/2/Math.sin(Math.atan(tangent*Math.min(1,width/height)))*1.15;
  const scale=height/(2*tangent*(distance-radius));
  // Click the visible collar just inside its silhouette so the ray hits the rendered face.
  const inside=z===5 ? z-.16 : z+.16;
  await view.click({position:{x:width/2+x*scale,y:height/2-(inside-10)*scale}});
}

test("E74E picks closing points on both 3D rims, diagnoses a misplaced point and delivers a sewn periodic collar",async({page,request})=>{
  test.setTimeout(300_000);
  const {id,lower,upper,saved}=await eccentricCollars(page);
  const bridge=await command(page,"surface_blend",async()=>{
    await collarBoundaries(page,lower,upper);
    await label(page,"指定起缝点").check();
    for (const [title,x,z,r] of [["第一边",0,5,10],["第二边",2,15,8]] as const) {
      await button(page,"拾取"+title+"起缝点").click();
      await button(page,"前视").click();
      const selected=page.waitForResponse(r=>r.url().endsWith("/selection/edge"),{timeout:6000});
      await pickCollarRim(page,"曲面选取三维视口",saved.measurements.size,x,z,r);
      const reply=await selected; expect(reply.ok(),await reply.text()).toBe(true);
      await expect(label(page,title+"定位")).toHaveValue("picked");
      close(Number(await label(page,title+"起缝点 Z mm").inputValue()),z);
    }
    await option(page,"第一边张力规律","cosine_cycle"); await fill(page,"第一边半周张力",.7);
  },true);
  const first=await save(page,id,2);
  const value=first.document.features.at(-1);
  expect(value.first.edge.source).toBe(lower);expect(value.second.edge.source).toBe(upper);
  const report=first.measurements.coupled_blends[bridge];
  expect(report.periodic).toBe(true);expect(report.stations).toHaveLength(1);
  expect(Math.hypot(...value.closing_points.first.slice(0,2))).toBeCloseTo(10,5);
  await button(page,"定位截面 起缝").click();
  await edit(page,bridge,async()=>{await fill(page,"第二边起缝点 Z mm",17);});
  await button(page,"预览").click();
  await expect(page.getByRole("alert")).toContainText("不在所选闭合边",{timeout:85_000});
  expect((await revision(request,id,2)).document).toEqual(first.document);
  await edit(page,bridge,async()=>{await fill(page,"第二边起缝点 Z mm",15);});
  await command(page,"surface_join",async()=>{
    await option(page,"曲面 1",lower); await option(page,"曲面 2",bridge);
    await button(page,"添加曲面").click(); await option(page,"曲面 3",upper);
    await fill(page,"缝合容差 mm",.001);
  });
  await save(page,id,3);
  const step=await request.get(`/api/projects/${id}/revisions/3/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(step.ok()).toBe(true);expect(await step.text()).toContain("OPEN_SHELL");
});

test("E74F real conversation moves one closing point of an eccentric G2 collar and preserves the other point",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const {id,lower,upper}=await eccentricCollars(page);
  const bridge=await command(page,"surface_blend",async()=>{await collarBoundaries(page,lower,upper);},true);
  const baseline=await save(page,id,2);
  await page.locator(".feature-list").getByText(bridge,{exact:true}).click();
  await button(page,"设计对话").click();
  async function say(prompt:string,n:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(prompt); await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:130_000});
    return revision(request,id,n);
  }
  const first=await say("在选中的闭合接管桥接上指定起缝。第一边在 (0,10,5) mm，第二边在 (2,8,15) mm，把这两个点对齐。保留两端的 G2 支撑和可见输出。",3);
  const second=await say("沿用刚才的接管，只把第二边起缝点移到 (10,0,15) mm。其余设置保持。",4);
  const feature=first.document.features.at(-1);
  expect(feature.closing_points).toEqual({first:[0,10,5],second:[2,8,15]});
  expect(second.document.features.at(-1)).toEqual({...feature,closing_points:{first:[0,10,5],second:[10,0,15]}});
  expect(second.document.outputs).toEqual(baseline.document.outputs);
  expect(second.document.features.slice(0,-1)).toEqual(baseline.document.features.slice(0,-1));
  const seam=second.measurements.coupled_blends[bridge].stations[0].section_mm;
  for (const [i,p] of [[0,[0,10,5]],[16,[10,0,15]]] as const) p.forEach((v,k)=>close(seam[i][k],v));
});

test("E74G creates a closed G2 bridge in conversation using both snapped 3D picks as its seam",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(240_000);
  const {id,lower,upper,saved}=await eccentricCollars(page);
  await button(page,"设计对话").click();
  await button(page,"前视").click();await button(page,"拾取边").click();
  const chips=label(page,"本轮参考几何").getByRole("button",{name:/^移除 边/});
  await pickCollarRim(page,"设计三维视口",saved.measurements.size,0,5,10);
  await expect(chips).toHaveCount(1);
  await pickCollarRim(page,"设计三维视口",saved.measurements.size,2,15,8);
  await expect(chips).toHaveCount(2);
  await label(page,"校验通过后直接保存").check();
  const submitted=page.waitForResponse(r=>r.request().method()==="POST" && /\/api\/design\/threads\/[a-f0-9-]+\/turns$/.test(r.url()));
  await label(page,"设计要求").fill("在我点的两条圆边之间新建一个 G2 闭合桥接，命名为 collar。两个实际点击的位置就是两端的起缝点。保留两张支撑面可见。");
  await button(page,"发送").click();
  const turn=await (await submitted).json();
  const picks=turn.context.part.selections;
  expect(picks.map((p:{reference:{source:string}})=>p.reference.source)).toEqual([lower,upper]);
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2",{timeout:130_000});
  const built=await revision(request,id,2);
  const feature=built.document.features.at(-1);
  expect(feature).toMatchObject({kind:"surface_blend",id:"collar",first:{edge:picks[0].reference,continuity:"g2"},
    second:{edge:picks[1].reference,continuity:"g2"}});
  expect(built.document.outputs.sort()).toEqual([lower,upper,"collar"].sort());
  const section=built.measurements.coupled_blends.collar.stations[0].section_mm;
  for (const [i,end] of ["first","second"].entries()){
    const p=picks[i].point_on_edge;
    expect(Math.abs(picks[i].point_mm[2]-p[2])).toBeGreaterThan(.04);
    for (let k=0;k<3;k++) {
      expect(feature.closing_points[end][k]).toBeCloseTo(p[k],5);
      expect(section[i*16][k]).toBeCloseTo(p[k],5);
    }
  }
});

async function spineRails(page:Page) {
  await enter(page);
  const id=await part(page,"E74 脊线连接带");
  const fixtures=[
    {id:"left",points:[[0,0,0],[0,10,0],[0,20,8]]},
    {id:"right",points:[[10,0,3],[10,20/3,3],[10,40/3,3],[10,20,9]]},
    {id:"straight",points:[[4,0,2],[4,20,2]]},
    {id:"bowed",points:[[4,0,2],[4,5,2],[7,10,2],[4,15,2],[4,20,2]]},
    {id:"shortguide",points:[[4,2,2],[4,18,2]]},
  ].map(c=>({...c,kind:"curve",curve_type:c.points.length>2?"bezier":"polyline"}));
  const response=await page.request.post(`/api/projects/${id}/revisions`,{
    headers:{Authorization:"Bearer "+requireTestDeployment()},
    data:{base_revision:0,command_id:randomUUID(),document:{features:fixtures,outputs:["left","right","straight"]}},
  });
  expect(response.ok(),await response.text()).toBe(true);
  await reopen(page,id);
  return id;
}

async function openSegmentedSpinePart(page:Page) {
  await enter(page);
  const id=await part(page,"脊线驱动的分段侧板");
  const rails:Record<string,number[][]>={
    left1:[[0,0,0],[0,7,5]], left2:[[0,20,5],[0,7,5]],
    right1:[[10,12,3],[10,0,3]], right2:[[10,12,3],[10,20,9]],
    straight:[[4,0,2],[4,20,2]], bowed:[[4,0,2],[4,5,2],[7,10,2],[4,15,2],[4,20,2]]
  };
  const features=Object.entries(rails).map(([name,points])=>({
    id:name,kind:"curve",curve_type:points.length===2?"polyline":"bezier",points
  }));
  const response=await page.request.post(`/api/projects/${id}/revisions`,{
    headers:{Authorization:"Bearer "+requireTestDeployment()},
    data:{base_revision:0,command_id:randomUUID(),document:{features,outputs:Object.keys(rails)}}
  });
  expect(response.ok(),await response.text()).toBe(true);
  await reopen(page,id);
  return id;
}

function checkPanelSpine(data:{patch_ranges:number[][];stations:{spine_ratio:number;section_mm:number[][];plane_error_mm:number}[]},straight:boolean) {
  expect(data.patch_ranges).toHaveLength(3);
  for(const s of data.stations) {
    expect(s.plane_error_mm).toBeLessThan(.001);
    const [left,right]=[s.section_mm[0],s.section_mm.at(-1)!];
    expect(left[0]).toBeCloseTo(0,4);expect(right[0]).toBeCloseTo(10,4);
    expect(left[2]).toBeCloseTo(Math.min(left[1]*5/7,5),3);
    expect(right[2]).toBeCloseTo(3+Math.max(0,right[1]-12)*.75,3);
    if(straight) for(const p of s.section_mm) expect(p[1]).toBeCloseTo(20*s.spine_ratio,4);
  }
  if(straight) {
    expect(data.patch_ranges[0][1]).toBeCloseTo(.35,6);
    expect(data.patch_ranges[1][1]).toBeCloseTo(.6,6);
  } else {
    expect(Math.abs(data.patch_ranges[0][1]-.35)).toBeGreaterThan(.001);
  }
}

test("E74Z builds a ruled bridge on two segmented rails, locates a junction and replaces the external spine",async({page,request})=>{
  test.setTimeout(245_000);
  const id=await openSegmentedSpinePart(page);
  const strip=await command(page,"surface_blend",async()=>{
    for(const [title,side] of [["第一边","left"],["第二边","right"]]) {
      await option(page,title+"来源",side+"1");await option(page,title+"定位","all");await option(page,title+"连续性","g0");
      await button(page,"添加"+title+"续段").click();
      await option(page,title+"续段 1来源",side+"2");await option(page,title+"续段 1定位","all");
      await option(page,title+"续段 1连续性","g0");
    }
    await option(page,"截面配对","spine");await option(page,"脊线取自","curve");await option(page,"脊线曲线","straight");
  },true);
  const first=await save(page,id,2);
  checkPanelSpine(first.measurements.coupled_blends[strip],true);
  await button(page,"定位截面 脊线 35%").click();
  await edit(page,strip,async()=>{await option(page,"脊线取自","first")});
  await button(page,"预览").click();
  await expect(page.getByRole("alert")).toContainText("同一切向",{timeout:75_000});
  await edit(page,strip,async()=>{await option(page,"脊线取自","curve");await option(page,"脊线曲线","bowed")});
  const second=await save(page,id,3);
  checkPanelSpine(second.measurements.coupled_blends[strip],false);
  const file=await request.get(`/api/projects/${id}/revisions/3/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(file.ok(),await file.text()).toBe(true);expect(await file.text()).toContain("ADVANCED_FACE");
});

test("E74AA real dialogue keeps both segmented rails when changing the common guide",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(270_000);
  const id=await openSegmentedSpinePart(page);
  await button(page,"设计对话").click();
  async function ask(prompt:string,rev:number) {
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+rev,{timeout:125_000});
    return revision(request,id,rev);
  }
  const first=await ask("新建名为 skin 的直纹桥接面。第一侧按 left1、left2 组成边链，第二侧按 right1、right2 组成边链，各段 G0。用独立曲线 straight 作共同脊线，在脊线法平面内配对，保留并显示原有曲线和生成的曲面。",2);
  const feature=first.document.features.at(-1);
  expect(feature).toMatchObject({id:"skin",first:{source:"left1"},first_chain:[{source:"left2"}],second:{source:"right1"},second_chain:[{source:"right2"}],spine:{use:"curve",source:"straight"}});
  expect(first.document.outputs).toContain("skin");
  expect(first.document.outputs.filter((id:string)=>id!=="skin")).toEqual(["left1","left2","right1","right2","straight","bowed"]);
  checkPanelSpine(first.measurements.coupled_blends.skin,true);
  const next=await ask("沿用刚才的分段桥接，只把共同脊线改成 bowed。保留每段边、连续性和已有输出。",3);
  expect(next.document.features.at(-1)).toEqual({...feature,spine:{use:"curve",source:"bowed"}});
  expect(next.document.outputs).toEqual(first.document.outputs);
  checkPanelSpine(next.measurements.coupled_blends.skin,false);
});

async function addSpineStrip(page:Page) {
  return command(page,"surface_blend",async()=>{
    await option(page,"第一边来源","left"); await option(page,"第一边定位","all");
    await option(page,"第二边来源","right"); await option(page,"第二边定位","all");
    await option(page,"第一边连续性","g0"); await option(page,"第二边连续性","g0");
    await option(page,"截面配对","spine"); await option(page,"脊线取自","curve");
    await option(page,"脊线曲线","straight");
  },true);
}

test("E74H reconstructs ruled sections in spine-normal planes and recovers an incomplete guide",async({page,request})=>{
  test.setTimeout(260_000);
  const id=await spineRails(page);
  const strip=await addSpineStrip(page);
  const straight=await save(page,id,2);
  const station=straight.measurements.coupled_blends[strip].stations[1];
  expect(station.spine_ratio).toBe(.25);expect(station.plane_error_mm).toBeLessThan(1e-7);
  close(station.section_mm[0][2],.5);close(station.section_mm[16][2],3+6*.25**3);
  await button(page,"定位截面 脊线 25%").click();
  await edit(page,strip,async()=>{await option(page,"脊线曲线","shortguide");});
  await button(page,"预览").click();await expect(page.getByRole("alert")).toContainText("未覆盖整条边界",{timeout:85_000});
  await edit(page,strip,async()=>{await option(page,"脊线曲线","bowed");});
  const curved=await save(page,id,3);
  const next=curved.measurements.coupled_blends[strip].stations[1];
  expect(next.section_mm[0][1]).not.toBeCloseTo(station.section_mm[0][1],2);
  expect(next.plane_error_mm).toBeLessThan(.001);
  const step=await request.get(`/api/projects/${id}/revisions/3/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(step.ok()).toBe(true);expect(await step.text()).toContain("ADVANCED_FACE");
  expect((await revision(request,id,2)).document.features.at(-1).spine.source).toBe("straight");
});

test("E74I real conversation changes a selected ruled bridge to a bowed spine and restores just the guide",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const id=await spineRails(page);
  const strip=await addSpineStrip(page);
  const original=await save(page,id,2);
  await page.locator(".feature-list").getByText(strip,{exact:true}).click();
  await button(page,"设计对话").click();
  async function changeSpine(prompt:string,n:number) {
    await label(page,"校验通过后直接保存").check(); await label(page,"设计要求").fill(prompt);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:130_000});
    return revision(request,id,n);
  }
  const next=await changeSpine("选中这张按脊线法平面配对的直纹桥接面，把脊线从 straight 换成现有曲线 bowed，其余边界、条件和可见输出都保留。",3);
  expect(next.document.features.at(-1)).toEqual({...original.document.features.at(-1),spine:{use:"curve",source:"bowed"}});
  const restored=await changeSpine("仍用刚才那张桥接，只把脊线换回最初的 straight。",4);
  expect(restored.document).toEqual(original.document);
  expect(restored.measurements.coupled_blends[strip]).toEqual(original.measurements.coupled_blends[strip]);
  expect(next.measurements.coupled_blends[strip].stations[1].section_mm[0][1]).not.toBeCloseTo(
    restored.measurements.coupled_blends[strip].stations[1].section_mm[0][1],2);
});

async function cyclicDuct(page:Page) {
  const {id,lower,upper}=await eccentricCollars(page);
  const strip=await command(page,"surface_blend",async()=>{
    await collarBoundaries(page,lower,upper);
    await option(page,"第一边连续性","g0"); await option(page,"第二边连续性","g0");
    await option(page,"截面配对","spine"); await option(page,"脊线取自","first");
    await label(page,"指定起缝点").check();
    for (const [title,z] of [["第一边",5],["第二边",15]] as const) {
      await fill(page,title+"起缝点 X mm",10);await fill(page,title+"起缝点 Z mm",z);
    }
  },true);
  return {id,strip,lower,upper,original:await save(page,id,2)};
}

test("E74J follows the selected branch around two offset circular rims and diagnoses a seam outside its plane",async({page,request})=>{
  test.setTimeout(280_000);
  const {id,strip,lower,upper,original}=await cyclicDuct(page);
  const data=original.measurements.coupled_blends[strip];
  expect(data.periodic).toBe(true);expect(data.stations).toHaveLength(4);
  for (const [i,x] of [[0,-10],[16,-6]]) close(data.stations[2].section_mm[i][0],x);
  await button(page,"定位截面 起缝 · 脊线 0%").click();
  await edit(page,strip,async()=>{
    await fill(page,"第二边起缝点 X mm",2); await fill(page,"第二边起缝点 Y mm",8);
  });
  await button(page,"预览").click();
  await expect(page.getByRole("alert")).toContainText("同一截面",{timeout:85_000});
  await edit(page,strip,async()=>{
    await fill(page,"第一边起缝点 X mm",-10);
    await fill(page,"第二边起缝点 X mm",-6); await fill(page,"第二边起缝点 Y mm",0);
  });
  const shifted=await save(page,id,3);
  close(shifted.measurements.coupled_blends[strip].stations[0].section_mm[16][0],-6);
  await command(page,"surface_join",async()=>{
    await option(page,"曲面 1",lower);await option(page,"曲面 2",strip);
    await button(page,"添加曲面").click();await option(page,"曲面 3",upper);
    await fill(page,"缝合容差 mm",.001);
  });
  await save(page,id,4);
  const step=await request.get(`/api/projects/${id}/revisions/4/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(step.ok()).toBe(true);expect(await step.text()).toContain("OPEN_SHELL");
});

test("E74K shifts a periodic spine seam in real conversation and restores the original circuit",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(280_000);
  const {id,strip,original}=await cyclicDuct(page);
  await page.locator(".feature-list").getByText(strip,{exact:true}).click();await button(page,"设计对话").click();
  async function say(text:string,n:number) {
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(text);
    await button(page,"发送").click();await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:130_000});
    return revision(request,id,n);
  }
  const next=await say("将选中的闭合脊线直纹接管挪动起缝：第一边 (-10,0,5)，第二边 (-6,0,15) mm。继续沿第一条圆边作为脊线，只改这一对起缝点，保留支撑和可见输出。",3);
  const originalFeature=original.document.features.at(-1);
  expect(next.document.features.at(-1)).toEqual({...originalFeature,closing_points:{first:[-10,0,5],second:[-6,0,15]}});
  const back=await say("还用刚才这个闭合脊线接管，把起缝改回第一边 (10,0,5) 和第二边 (10,0,15) mm，其他保持。",4);
  expect(back.document).toEqual(original.document);
  expect(back.measurements.coupled_blends[strip]).toEqual(original.measurements.coupled_blends[strip]);
});

async function segmentedCollars(page:Page) {
  await enter(page);
  const id=await part(page,"分瓣接管");
  const features: Array<Record<string,unknown>>=[], outputs:string[]=[];
  for(const [prefix,r,x,z,angles] of [
    ["lower",10,0,0,[0,110,230,360]],["upper",12,1,12,[0,145,360]],
  ] as const){
    for(const [i,a] of angles.slice(0,-1).entries()){
      const name=prefix+i, rad=a*Math.PI/180, xx=x+r*Math.cos(rad), yy=r*Math.sin(rad);
      features.push({id:name+"rail",kind:"curve",points:[[xx,yy,z],[xx,yy,z+4]]},
        {id:name,kind:"surface_revolve",curve:name+"rail",axis:"Z",origin:[x,0,0],angle:angles[i+1]-a});
      outputs.push(name);
    }
  }
  const seeded=await page.request.post(`/api/projects/${id}/revisions`,{
    headers:{Authorization:"Bearer "+requireTestDeployment()},
    data:{base_revision:0,command_id:randomUUID(),document:{features,outputs}}});
  expect(seeded.ok(),await seeded.text()).toBe(true);
  await reopen(page,id);
  return {id,outputs,original:await revision(page.request,id,1)};
}

async function selectSegmentedRims(page:Page,level:"g0"|"g2") {
  for(const [title,prefix,count,side] of [["第一边","lower",3,"z_max"],["第二边","upper",2,"z_min"]] as const){
    for(let i=0;i<count;i++){
      if(i) await button(page,"添加"+title+"续段").click();
      const field=i ? title+"续段 "+i : title;
      await option(page,field+"来源",prefix+i);
      await option(page,field+"定位",side);await option(page,field+"连续性",level);
    }
  }
}

async function pickSegmentedRimSeams(page:Page,size:number[]) {
  const picks:number[][]=[];
  for(const [title,x,z,radius,segment] of [["第一边",0,4,10,"lower2"],["第二边",1,12,12,"upper1"]] as const){
    await button(page,"拾取"+title+"起缝点").click();
    await button(page,"前视").click();
    const view=label(page,"曲面选取三维视口");
    await expect(view).toHaveAttribute("aria-busy","false");
    const {width,height}=(await view.boundingBox())!,tan=Math.tan(19*Math.PI/180);
    const camera=Math.hypot(...size)/2/Math.sin(Math.atan(tan*Math.min(1,width/height)))*1.15;
    const px=height/(2*tan*(camera-radius));
    const result=page.waitForResponse(r=>r.url().endsWith("/selection/edge"));
    await view.click({position:{x:width/2+(x-1)*px,y:height/2-(z+(z===4?-.16:.16)-8)*px}});
    const response=await result;
    expect(response.ok(),await response.text()).toBe(true);
    const pick=await response.json();
    expect(pick.reference.source).toBe(segment);
    picks.push(pick.point_on_edge);
    close(Number(await label(page,title+"起缝点 Z mm").inputValue()),z);
  }
  return picks;
}

function checkPeriodicRulings(report:{
  periodic:boolean;patch_ranges:number[][];stations:{spine_ratio:number;plane_error_mm:number;section_mm:number[][]}[]
},angle:number) {
  expect(report.periodic).toBe(true);
  const topJoint=145*Math.PI/180;
  const joints=[0,110*Math.PI/180,230*Math.PI/180,Math.atan2(12*Math.sin(topJoint),1+12*Math.cos(topJoint))];
  const stops=[0,...joints.map(a=>((a-angle)/(2*Math.PI)%1+1)%1).filter(s=>s>1e-8&&s<1-1e-8),1].sort((a,b)=>a-b);
  expect(report.patch_ranges).toHaveLength(stops.length-1);
  for(const [i,[a,b]] of report.patch_ranges.entries()) {
    expect(a).toBeCloseTo(stops[i],5); expect(b).toBeCloseTo(stops[i+1],5);
  }
  for(const station of report.stations) {
    const t=angle+2*Math.PI*station.spine_ratio, c=Math.cos(t), s=Math.sin(t);
    const outer=c+Math.sqrt(144-s*s);
    expect(station.plane_error_mm).toBeLessThan(.001);
    for(const [i,p] of station.section_mm.entries()) {
      const u=i/(station.section_mm.length-1);
      expect(p[0]).toBeCloseTo((10*(1-u)+outer*u)*c,3);
      expect(p[1]).toBeCloseTo((10*(1-u)+outer*u)*s,3);
      expect(p[2]).toBeCloseTo(4+8*u,4);
    }
  }
}

test("E74AB picks both ends on segmented rims, aligns the near branch and sews the full collar",async({page,request})=>{
  test.setTimeout(260_000);
  const {id,original,outputs}=await segmentedCollars(page);
  let picks:number[][]=[];
  const strip=await command(page,"surface_blend",async()=>{
    await selectSegmentedRims(page,"g0");await option(page,"截面配对","spine");
    await label(page,"指定起缝点").check();await option(page,"起缝法平面定位","first");
    picks=await pickSegmentedRimSeams(page,original.measurements.size);
  },true);
  const first=await save(page,id,2),feature=first.document.features.at(-1);
  expect(feature.closing_points).toEqual({first:picks[0],second:picks[1],plane_anchor:"first"});
  const report=first.measurements.coupled_blends[strip];
  checkPeriodicRulings(report,Math.atan2(picks[0][1],picks[0][0]));
  expect(report.seam_offsets_mm[0]).toBeLessThan(.001);
  expect(report.seam_offsets_mm[1]).toBeGreaterThan(.4);
  await expect(page.getByText(/起缝拾取点到实际截面端点的距离/)).toBeVisible();
  await button(page,"定位截面 起缝 · 脊线 0%").click();
  await edit(page,strip,async()=>{await option(page,"起缝法平面定位","both");});
  await button(page,"预览").click();
  await expect(page.getByRole("alert")).toContainText("同一截面",{timeout:60_000});
  expect((await revision(request,id,2)).document).toEqual(first.document);
  await edit(page,strip,async()=>{await option(page,"起缝法平面定位","first");});
  await command(page,"surface_join",async()=>{
    for(const [i,name] of [...outputs,strip].entries()){
      if(i>=2) await button(page,"添加曲面").click();
      await option(page,"曲面 "+(i+1),name);
    }
    await fill(page,"缝合容差 mm",.001);
  });
  await save(page,id,3);
  const file=await request.get(`/api/projects/${id}/revisions/3/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(file.ok()).toBe(true);
  const bytes=await file.text();
  expect(bytes.match(/= OPEN_SHELL/g)).toHaveLength(1);
  expect(bytes.match(/= ADVANCED_FACE/g)).toHaveLength(outputs.length+report.patch_ranges.length);
});

test("E74AC real conversation moves both closing witnesses on one periodic segmented spine and restores the original revision geometry",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(330_000);
  const {id,outputs}=await segmentedCollars(page);
  await button(page,"设计对话").click();
  async function ask(prompt:string,n:number) {
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(prompt);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:135_000});
    return revision(request,id,n);
  }
  const first=await ask("用五张已有支撑面建整圈直纹接管 collar。下圈依次取 lower0、lower1、lower2 的 Z 最大边，上圈依次取 upper0、upper1 的 Z 最小边。各段 G0，以整条下圈边链为闭合脊线，截面按脊线法平面配对。精确起缝点是 (10,0,4) 和 (13,0,12) mm。保留五张支撑面和接管可见。",2);
  const f=first.document.features.at(-1);
  expect(f).toMatchObject({id:"collar",first:{source:"lower0"},first_chain:[{source:"lower1"},{source:"lower2"}],
    second:{source:"upper0"},second_chain:[{source:"upper1"}],spine:{use:"first"},closing_points:{first:[10,0,4],second:[13,0,12]}});
  expect(first.document.outputs.toSorted()).toEqual([...outputs,"collar"].toSorted());
  checkPeriodicRulings(first.measurements.coupled_blends.collar,0);
  const moved=await ask("沿用刚才的接管。只把精确起缝移到第一边 (-10,0,4)、第二边 (-11,0,12) mm，保留两圈每一段支撑、原脊线及输出。",3);
  expect(moved.document.features.at(-1)).toEqual({...f,closing_points:{first:[-10,0,4],second:[-11,0,12]}});
  checkPeriodicRulings(moved.measurements.coupled_blends.collar,Math.PI);
  const back=await ask("把这对起缝改回最初的 (10,0,4) 与 (13,0,12) mm，其他设置沿用。",4);
  expect(back.document).toEqual(first.document);
  expect(back.measurements.coupled_blends.collar).toEqual(first.measurements.coupled_blends.collar);
});

test("E74O picks a closing point on a continuation of each segmented rim and delivers one sewn duct",async({page,request})=>{
  test.setTimeout(360_000);
  const {id,outputs,original}=await segmentedCollars(page);
  const picks: number[][]=[];
  const strip=await command(page,"surface_blend",async()=>{
    await label(page,"指定起缝点").check();
    await selectSegmentedRims(page,"g2");
    picks.push(...await pickSegmentedRimSeams(page,original.measurements.size));
  },true);
  const first=await save(page,id,2);
  const feature=first.document.features.at(-1), report=first.measurements.coupled_blends[strip];
  expect(feature.first.source).toBe("lower0");expect(feature.second.source).toBe("upper0");
  expect(feature.first_chain.map((b:{source:string})=>b.source)).toEqual(["lower1","lower2"]);
  expect(feature.closing_points).toEqual({first:picks[0],second:picks[1]});
  expect(report.periodic).toBe(true);expect(report.patch_ranges.length).toBeGreaterThanOrEqual(5);
  await button(page,"定位截面 起缝").click();
  await edit(page,strip,async()=>{await fill(page,"第二边起缝点 Z mm",17);});
  await button(page,"预览").click();
  await expect(page.getByRole("alert")).toContainText("起缝点不在",{timeout:90_000});
  expect((await revision(request,id,2)).document).toEqual(first.document);
  await edit(page,strip,async()=>{await fill(page,"第二边起缝点 Z mm",12);});
  await command(page,"surface_join",async()=>{
    for(const [i,name] of [...outputs,strip].entries()){
      if(i>=2) await button(page,"添加曲面").click();
      await option(page,"曲面 "+(i+1),name);
    }
    await fill(page,"缝合容差 mm",.001);
  });
  await save(page,id,3);
  const file=await request.get(`/api/projects/${id}/revisions/3/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(file.ok()).toBe(true);
  const bytes=await file.text();
  expect(bytes.match(/= OPEN_SHELL/g)).toHaveLength(1);
  expect(bytes.match(/= ADVANCED_FACE/g)).toHaveLength(outputs.length+report.patch_ranges.length);
});

test("E74P real conversation builds a five-panel closed collar then moves just the upper seam",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model deployment");
  test.setTimeout(330_000);
  const {id,outputs}=await segmentedCollars(page);
  await button(page,"设计对话").click();
  async function ask(message:string,number:number){
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(message);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+number,{timeout:140_000});
    return revision(request,id,number);
  }
  const first=await ask("在已有的五张圆柱支撑面之间建一个名叫 ring 的整圈桥接。下圈依次取 lower0、lower1、lower2 的 Z 最大边，上圈依次取 upper0、upper1 的 Z 最小边。每段都要求 G2，按整圈弧长对应，起缝分别在 (0,10,4) 和 (1,12,12) mm。保留五张支撑面可见。",2);
  const ring=first.document.features.at(-1);
  expect(ring).toMatchObject({id:"ring",first:{source:"lower0",side:"z_max",continuity:"g2"},
    first_chain:[{source:"lower1",continuity:"g2"},{source:"lower2",continuity:"g2"}],
    second:{source:"upper0",side:"z_min",continuity:"g2"},second_chain:[{source:"upper1",continuity:"g2"}],
    closing_points:{first:[0,10,4],second:[1,12,12]}});
  expect(first.document.outputs.toSorted()).toEqual([...outputs,"ring"].toSorted());
  const next=await ask("还是刚才那圈桥接，只把上圈起缝换到 (13,0,12) mm，其他支撑、起缝、G2 和可见输出都沿用。",3);
  expect(next.document.features.at(-1)).toEqual({...ring,closing_points:{...ring.closing_points,second:[13,0,12]}});
  expect(next.document.outputs).toEqual(first.document.outputs);
  const row=next.measurements.coupled_blends.ring.stations[0];
  for(const [axis,value] of [13,0,12].entries()) close(row.section_mm[16][axis],value);
  expect((await revision(request,id,2)).document).toEqual(first.document);
});

async function sectorRails(page:Page) {
  await enter(page);
  const id=await part(page,"可展锥形板");
  function arc(id:string,r:number,z:number,start:number,end:number){
    const point=(degrees:number,radius:number)=>[radius*Math.cos(degrees*Math.PI/180),radius*Math.sin(degrees*Math.PI/180),z];
    const weight=Math.cos((end-start)*Math.PI/360);
    return {id,kind:"curve",curve_type:"nurbs",degree:2,weights:[1,weight,1],
      points:[point(start,r),point((start+end)/2,r/weight),point(end,r)]};
  }
  const features=[arc("lower",8,0,0,80),arc("upper",15,12,20,105),arc("shorter",15,12,35,105)];
  const response=await page.request.post(`/api/projects/${id}/revisions`,{
    headers:{Authorization:"Bearer "+requireTestDeployment()},
    data:{base_revision:0,command_id:randomUUID(),document:{features,outputs:["lower","upper","shorter"]}}});
  expect(response.ok(),await response.text()).toBe(true);
  await reopen(page,id);
  return id;
}

test("E74Q releases opposite ends of two arcs, checks the sheet curvature bound and delivers a trimmed STEP",async({page,request})=>{
  test.setTimeout(270_000);
  const id=await sectorRails(page);
  const sheet=await command(page,"surface_blend",async()=>{
    await option(page,"第一边来源","lower");await option(page,"第二边来源","upper");
    await option(page,"第一边连续性","g0");await option(page,"第二边连续性","g0");
    await option(page,"截面配对","developable");await fill(page,"允许的绝对高斯曲率 1/mm²",1e-9);
  });
  await button(page,"预览").click();
  await expect(page.getByRole("alert")).toContainText("固定端部",{timeout:65_000});
  expect((await revision(request,id,1)).document.features).toHaveLength(3);
  await edit(page,sheet,async()=>{
    await page.getByRole("combobox",{name:"可展起端",exact:true}).selectOption("free_first");
    await page.getByRole("combobox",{name:"可展终端",exact:true}).selectOption("free_second");
  });
  const result=await save(page,id,2), report=result.measurements.coupled_blends[sheet];
  expect(report.mode).toBe("developable");expect(report.gaussian_bound_per_mm2).toBeLessThanOrEqual(1e-9);
  close(report.stations[0].first_ratio,.25);close(report.stations.at(-1).second_ratio,60/85);
  await expect(label(page,"桥接对应截面")).toContainText("整面绝对高斯曲率上界");
  await label(page,"桥接对应截面").getByRole("button").nth(2).click();
  const step=await request.get(`/api/projects/${id}/revisions/2/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(step.ok()).toBe(true);expect(await step.text()).toContain("B_SPLINE_SURFACE");
});

test("E74R real conversation builds a developable blank and substitutes its upper trim while retaining both release conditions",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model deployment");
  test.setTimeout(290_000);
  const id=await sectorRails(page);
  await page.locator(".feature-list").getByText("lower",{exact:true}).click();
  await button(page,"设计对话").click();
  async function ask(message:string,number:number) {
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(message);
    await button(page,"发送").click();await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+number,{timeout:130_000});
    return revision(request,id,number);
  }
  const first=await ask("在选中的 lower 和第二条曲线 upper 之间做一张名为 blank 的可展直纹板，G0，起端释放第一条曲线，终端释放第二条曲线，整张板的绝对高斯曲率上界须在 1e-9 每平方毫米以内。保留已有可见曲线。",2);
  const sheet=first.document.features.at(-1);
  expect(sheet).toMatchObject({kind:"surface_blend",id:"blank",first:{source:"lower"},second:{source:"upper"},
    developable:{start:"free_first",end:"free_second",max_gaussian_per_mm2:1e-9}});
  const next=await ask("继续用刚才这张可展板，仅把第二条边界从 upper 换成 shorter。释放端、曲率要求、第一边及其他输出保持原样。",3);
  expect(next.document.features.at(-1)).toEqual({...sheet,second:{...sheet.second,source:"shorter"}});
  expect(next.document.outputs).toEqual(first.document.outputs);
  const quality=next.measurements.coupled_blends.blank;
  close(quality.stations[0].first_ratio,35/80);close(quality.stations.at(-1).second_ratio,45/70);
  expect(quality.gaussian_bound_per_mm2).toBeLessThanOrEqual(1e-9);
  close((await revision(request,id,2)).measurements.coupled_blends.blank.stations[0].first_ratio,.25);
});

async function openDuctSample(page: Page) {
  await enter(page);await page.getByText("项目包",{exact:true}).click();
  const importing=page.waitForResponse(r=>r.url().endsWith("/api/projects/import-package"));
  const bytes=await readFile(new URL("../../docs/guides/examples/duct-surfaces.vibecatia",import.meta.url));
  await label(page,"VibeCATIA 项目包").setInputFiles({name:"duct-surfaces.vibecatia",mimeType:"application/zip",buffer:bytes});
  const reply=await importing;
  expect(reply.status(),await reply.text()).toBe(201);
  const root=await reply.json();
  await expect(label(page,"打开项目")).toHaveValue(root.id);
  return root;
}

test("E74S opens both editable surface examples and rechecks their delivered sections after package import",async({page,request})=>{
  test.setTimeout(150_000);
  const root=await openDuctSample(page);
  await page.locator(".feature-list").getByText("ring",{exact:true}).click();
  await expect(label(page,"桥接对应截面")).toContainText("桥接分片 6 张");
  await button(page,"定位截面 起缝").click();
  expect((await revision(request,root.id,1)).document.features.some((f:{id:string})=>f.id==="ring")).toBe(false);
  await label(page,"零件文档").selectOption({label:"可展锥面板"});
  await page.locator(".feature-list").getByText("blank",{exact:true}).click();
  await expect(label(page,"桥接对应截面")).toContainText("整面绝对高斯曲率上界");
  const panelId=await label(page,"零件文档").inputValue();
  expect(panelId).not.toBe(root.id);
  const panel=await revision(request,panelId,2);
  close(panel.measurements.coupled_blends.blank.stations[0].first_ratio,.25);
  await edit(page,"blank",async()=>{await option(page,"第二边来源","shorter");});
  const changed=await save(page,panelId,3);
  close(changed.measurements.coupled_blends.blank.stations[0].first_ratio,35/80);
  expect((await revision(request,panelId,2)).document).toEqual(panel.document);
});

async function openSampleBlank(page: Page) {
  await openDuctSample(page);
  await label(page, "零件文档").selectOption({label:"可展锥面板"});
  await page.locator(".feature-list").getByText("blank", {exact:true}).click();
  return label(page, "零件文档").inputValue();
}

async function checkCutFile(page: Page, action: ReturnType<Page["getByRole"]>, rev: number, outline: number[][], feature="blank", inner?: number[][][]) {
  const pending = page.waitForEvent("download");
  await action.click();
  const download = await pending;
  expect(download.suggestedFilename()).toBe(feature+"-r"+rev+".dxf");
  const lines = (await readFile((await download.path())!, "utf8")).trim().split(/\r?\n/).map(s => s.trim());
  const pairs: [string,string][] = [];
  for (let i=0; i+1<lines.length; i+=2) pairs.push([lines[i],lines[i+1]]);
  const start=pairs.findIndex(([k,v]) => k==="2" && v==="ENTITIES");
  expect(start).toBeGreaterThan(0);
  const entities: [string,string][][]=[];
  for (const item of pairs.slice(start+1)) {
    if (item[0]==="0" && item[1]==="ENDSEC") break;
    if (item[0]==="0") entities.push([]);
    entities.at(-1)!.push(item);
  }
  const onLayer=(layer:string)=>entities.filter(e => e.some(([k,v])=>k==="8" && v===layer));
  expect(onLayer("RULINGS")).toHaveLength(inner === undefined ? 3 : 0);
  const cuts=onLayer("CUT"), contours=[outline, ...(inner ?? [])];
  expect(cuts).toHaveLength(contours.length);
  for (const [index, contour] of contours.entries()) {
    const cut=cuts[index];
    expect(cut[0][1]).toBe("LWPOLYLINE");
    expect(Number(cut.find(([k])=>k==="70")?.[1]) & 1).toBe(1);
    const values=(code:string)=>cut.filter(([k])=>k===code).map(([,v])=>Number(v));
    const xs=values("10"),ys=values("20");
    expect(xs.length).toBe(contour.length);expect(ys.length).toBe(contour.length);
    for (const [i,[x,y]] of contour.entries()) {
      expect(xs[i]).toBeCloseTo(x,7);expect(ys[i]).toBeCloseTo(y,7);
    }
  }
}

test("E74T unfolds an imported cone, downloads its cutting boundary and places it on a pinned drawing",async({page,request})=>{
  test.setTimeout(180_000);
  const id=await openSampleBlank(page);
  const headers={Authorization:"Bearer "+requireTestDeployment()};
  expect((await request.get(`/api/projects/${id}/revisions/2/developable/blank/flat.dxf`,{headers})).status()).toBe(404);
  await edit(page,"blank",async()=>{
    await label(page,"生成可展板展开图").check();
    await fill(page,"展开轮廓公差 mm",.005);
  });
  const saved=await save(page,id,3);
  const flat=saved.measurements.coupled_blends.blank.flat_pattern;
  expect(flat.rail_lengths_mm[0]).toBeCloseTo(8*Math.PI/3,4);
  expect(flat.max_rail_error_mm).toBeLessThanOrEqual(.005);
  await button(page,"查看可展板展开图").click();
  const drawing=page.getByRole("img",{name:"可展板展开图"});
  await expect(drawing.locator("line.RULINGS")).toHaveCount(3);
  await checkCutFile(page,button(page,"下载可展板展开 DXF"),3,flat.outline);
  await button(page,"工程图").click();
  await label(page,"新图纸名称").fill("可展锥板下料");
  await button(page,"新建图纸").click();
  await option(page,"图纸源模型","part:"+id);
  const views=page.getByRole("region",{name:"选用图纸视图"});
  await views.getByRole("checkbox",{name:"等轴测",exact:true}).uncheck();
  await views.getByRole("checkbox",{name:"展开视图",exact:true}).check();
  await expect(label(page,"展开特征")).toHaveValue("blank");
  const saving=page.waitForResponse(r=>/\/drawings\/[a-f0-9-]+\/revisions$/.test(r.url()) && r.request().method()==="POST");
  await button(page,"保存图纸修订").click();
  const response=await saving;
  expect(response.status(),await response.text()).toBe(201);
  expect((await response.json()).document.source).toMatchObject({project_id:id,revision:3});
  const sheet=await request.get(response.url()+"/1/sheet",{headers});
  expect(sheet.ok(),await sheet.text()).toBe(true);
  const geometry=await sheet.json();
  const view=geometry.views.find((item:{flat_feature?:string})=>item.flat_feature==="blank");
  expect(view.size[0]).toBeCloseTo(flat.length,5);expect(view.size[1]).toBeCloseTo(flat.width,5);
  expect(geometry.lines.filter((item:{layer:string})=>item.layer==="RULINGS")).toHaveLength(3);
});

test("E74U real conversation delivers two independently downloadable cutting patterns after changing the upper rail",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires an isolated real model deployment");
  test.setTimeout(300_000);
  const id=await openSampleBlank(page);
  await button(page,"设计对话").click();
  const clear=button(page,"清空选区");
  if (await clear.isVisible()) await clear.click();
  await button(page,"俯视").click();
  await button(page,"拾取面").click();
  const viewport=label(page,"设计三维视口");
  await expect(viewport).toHaveAttribute("aria-busy","false");
  const box=(await viewport.boundingBox())!;
  await viewport.click({position:{x:box.width/2,y:box.height/2}});
  await expect(label(page,"本轮参考几何")).toContainText("面");
  async function ask(message:string, rev:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(message);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+rev,{timeout:135_000});
    return revision(request,id,rev);
  }
  const first=await ask("给我选中的这个面生成二维下料展开图，导出可下载的展开 DXF。轮廓公差 0.01 mm，保留三维板上的释放端、边界和之前的输出。",3);
  await expect(designTurns(page).last().getByLabel("随消息发送的选区")).toContainText("面 blank");
  const flat=first.measurements.coupled_blends.blank.flat_pattern;
  expect(flat.tolerance_mm).toBe(.01);
  expect(flat.rail_lengths_mm[1]).toBeCloseTo(5*Math.PI,4);
  const next=await ask("接着改刚才的 blank，只将第二边从 upper 换成 shorter，原展开公差及所有其他设置保持不变。给我更新后的展开 DXF。",4);
  const changed=next.measurements.coupled_blends.blank.flat_pattern;
  expect(changed.tolerance_mm).toBe(flat.tolerance_mm);
  expect(changed.rail_lengths_mm[1]).toBeCloseTo(15*Math.PI/4,4);
  expect(next.document.outputs).toEqual(first.document.outputs);
  const files=page.getByRole("button",{name:"下载 blank 展开 DXF",exact:true});
  await expect(files).toHaveCount(2);
  await checkCutFile(page,files.nth(0),3,flat.outline);
  await checkCutFile(page,files.nth(1),4,changed.outline);
  await label(page,"设计要求").fill("直接下载当前已保存的 blank 展开 DXF，不更改零件或图纸。");
  await button(page,"发送").click();
  const latest=designTurns(page).last();
  const current=latest.getByRole("button",{name:"下载 blank 展开 DXF",exact:true});
  await expect(current).toBeVisible({timeout:95_000});
  await checkCutFile(page,current,4,changed.outline);
  expect((await request.get(`/api/projects/${id}/revisions/5`,{headers:{Authorization:"Bearer "+requireTestDeployment()}})).status()).toBe(404);
});

test("E76C hands a curved face from the part workbench to a continuing dialogue and produces the selected sheet's cutting DXF",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(245_000);
  const id=await openSampleBlank(page);
  await button(page,"俯视").click();await button(page,"拾取面").click();
  const viewport=label(page,"CAD 三维视口");
  await expect(viewport).toHaveAttribute("aria-busy","false");
  const box=(await viewport.boundingBox())!;
  const picked=page.waitForResponse(r=>r.url().endsWith("/revisions/2/selection/face"));
  await viewport.click({position:{x:box.width/2,y:box.height/2}});
  const reply=await picked;
  expect(reply.status(),await reply.text()).toBe(200);
  const hit=await reply.json();
  expect(hit.source).toBe("blank");expect(hit.triangles.length).toBeGreaterThan(1);
  expect(hit.surface.area_mm2).toBeCloseTo(167.3035315,3);
  await expect(label(page,"已拾取的面")).toContainText("B 样条曲面");
  await expect(page.getByRole("button",{name:/面绘制草图$/})).toHaveCount(0);
  await button(page,"将此面带入对话").click();
  await expect(label(page,"本轮参考几何")).toContainText("面 blank");
  await label(page,"设计要求").fill("这个面的面积是多少？本轮只回答。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("B 样条曲面，内核实测面积为 167.3035 mm²",{timeout:55_000});
  await expect(label(page,"随消息发送的选区")).toContainText("面 blank");
  await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("把上一轮选中并量过面积的面生成可下载的下料展开 DXF，公差 0.005 mm。保留其余特征。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 3",{timeout:130_000});
  const {measurements}=await revision(request,id,3);
  const flat=measurements.coupled_blends.blank.flat_pattern;
  expect(flat.tolerance_mm).toBe(.005);
  await checkCutFile(page,designTurns(page).last().getByRole("button",{name:"下载 blank 展开 DXF"}),3,flat.outline);
});


async function importPerforatedPanel(page: Page, filename="cross-drilled-panel.step") {
  await enter(page);
  const id = await part(page, "有孔卷板");
  await button(page, "零件").click();
  await label(page, "STEP 源文件").setInputFiles({ name: filename, mimeType: "application/octet-stream",
    buffer: await readFile(new URL("../../docs/guides/examples/"+filename, import.meta.url)) });
  const source = await save(page, id, 1);
  expect(source.document.outputs).toHaveLength(1);
  return { id, source: source.document.outputs[0] as string };
}

function checkDrilledBlank(flat: {length:number; width:number; cut_area_mm2:number; inner_contours:number[][][]}) {
  expect(flat.length).toBeCloseTo(55,4);
  expect(flat.width).toBeCloseTo(30,4);
  expect(flat.cut_area_mm2).toBeCloseTo(1609.0633,0);
  expect(flat.inner_contours).toHaveLength(2);
  const rings = [...flat.inner_contours].sort((a,b) => Math.min(...a.map(p=>p[1]))-Math.min(...b.map(p=>p[1])));
  for (const [i, ring] of rings.entries()) {
    const cy = [11,22][i], radius=[3,2][i];
    for (const [x,y] of ring) expect((20*Math.cos(.15+x/20))**2+(y-cy)**2).toBeCloseTo(radius**2,2);
  }
}

test("E74V unfolds both noncircular openings of an imported panel into the cutting DXF and its pinned drawing", async ({page,request}) => {
  test.setTimeout(185_000);
  const {id,source} = await importPerforatedPanel(page);
  const name = await command(page, "surface_develop", async () => {
    await option(page,"源曲面", source);
    await fill(page,"展开轮廓公差 mm",.005);
  });
  const saved = await save(page,id,2);
  expect(saved.document.outputs).toEqual([source]);
  const flat = saved.measurements.developed_faces[name];
  checkDrilledBlank(flat);
  await button(page,"查看可展板展开图").click();
  await expect(page.getByRole("img",{name:"可展板展开图"}).locator("polygon")).toHaveCount(3);
  await checkCutFile(page,button(page,"下载可展板展开 DXF"),2,flat.outline,name,flat.inner_contours);
  await button(page,"工程图").click();
  await label(page,"新图纸名称").fill("带孔卷板下料");
  await button(page,"新建图纸").click();
  await option(page,"图纸源模型","part:"+id);
  const views = page.getByRole("region",{name:"选用图纸视图"});
  await views.getByRole("checkbox",{name:"等轴测",exact:true}).uncheck();
  await views.getByRole("checkbox",{name:"展开视图",exact:true}).check();
  for (const name of ["主视图","俯视图","右视图"]) await views.getByRole("checkbox",{name,exact:true}).uncheck();
  await expect(label(page,"展开特征")).toHaveValue(name);
  const saving=page.waitForResponse(r=>/\/drawings\/[a-f0-9-]+\/revisions$/.test(r.url()) && r.request().method()==="POST");
  await button(page,"保存图纸修订").click();
  const response=await saving;
  expect(response.status(),await response.text()).toBe(201);
  expect((await response.json()).document.source).toMatchObject({project_id:id,revision:2});
  const sheet=await request.get(response.url()+"/1/sheet",{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(sheet.ok(),await sheet.text()).toBe(true);
  const data=await sheet.json();
  const view = data.views.find((item:{flat_feature?:string})=>item.flat_feature===name);
  expect(view.size[0]).toBeCloseTo(flat.length,5); expect(view.size[1]).toBeCloseTo(flat.width,5);
  const edgeCount=flat.outline.length+flat.inner_contours.reduce((n:number,ring:number[][])=>n+ring.length,0);
  expect(data.lines.filter((l:{layer:string})=>l.layer==="VISIBLE").length).toBeGreaterThanOrEqual(edgeCount);
});

test("E74W real conversation carries a picked drilled STEP face through two cutting-pattern revisions", async ({page,request}) => {
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1", "Requires the isolated real model service.");
  test.setTimeout(230_000);
  const {id,source}=await importPerforatedPanel(page);
  await button(page,"前视").click();
  await button(page,"拾取面").click();
  const viewport=label(page,"CAD 三维视口");
  await expect(viewport).toHaveAttribute("aria-busy","false");
  const bounds=(await viewport.boundingBox())!;
  const picking=page.waitForResponse(r=>r.url().endsWith("/revisions/1/selection/face"));
  await viewport.click({position:{x:bounds.width/2,y:bounds.height/2}});
  const picked=await picking;
  expect(picked.status(),await picked.text()).toBe(200);
  const hit=await picked.json();
  expect(hit.source).toBe(source);
  await button(page,"将此面带入对话").click();
  await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("把这个选中的卷板面按实际外边和两个内孔出展开下料 DXF，轮廓公差 0.02 mm，保留导入零件。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2",{timeout:135_000});
  const first=await revision(request,id,2), pattern=first.document.features.at(-1);
  expect(pattern).toMatchObject({kind:"surface_develop",surface:source,flat_tolerance_mm:.02});
  expect(first.document.outputs).toEqual([source]);
  expect(Math.hypot(...hit.point_mm.map((x:number,i:number)=>x-pattern.point[i]))).toBeLessThan(.001);
  const id2=pattern.id;
  await label(page,"设计要求").fill("沿用刚才有两个孔的那张展开下料图，只把轮廓公差收紧到 0.003 mm。");
  await button(page,"发送").click();
  await expect(designTurns(page).last().getByRole("button",{name:"确认并保存",exact:true})).toBeVisible({timeout:135_000});
  expect((await revision(request,id,2)).document.features.at(-1)).toEqual(pattern);
  await designTurns(page).last().getByRole("button",{name:"确认并保存",exact:true}).click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 3",{timeout:35_000});
  const next=await revision(request,id,3), a=first.measurements.developed_faces[id2], b=next.measurements.developed_faces[id2];
  expect(next.document.features.at(-1)).toEqual({...pattern,flat_tolerance_mm:.003});
  checkDrilledBlank(a); checkDrilledBlank(b);
  expect(b.inner_contours.flat().length).toBeGreaterThan(a.inner_contours.flat().length);
  const files=page.getByRole("button",{name:"下载 "+id2+" 展开 DXF",exact:true});
  await checkCutFile(page,files.nth(0),2,a.outline,id2,a.inner_contours);
  await checkCutFile(page,files.nth(1),3,b.outline,id2,b.inner_contours);
});


function checkTubeSeam(flat: {length:number;width:number;source_inner_loops:number;inner_contours:number[][][];outline:number[][]}, throughHoles:boolean) {
  expect(flat.source_inner_loops).toBe(2);
  expect(flat.length).toBeCloseTo(40*Math.PI,4);
  expect(flat.width).toBeCloseTo(30,4);
  expect(flat.inner_contours).toHaveLength(throughHoles ? 0 : 2);
  if (throughHoles) for (const x of [0,40*Math.PI]) for (const y of [8,14,20,24]) {
    expect(Math.min(...flat.outline.map(([px,py])=>Math.hypot(px-x,py-y)))).toBeLessThan(.0001);
  }
}

test("E74X cuts a closed sleeve at a picked generator, then moves its seam through two holes",async({page,request})=>{
  test.setTimeout(185_000);
  const {id,source}=await importPerforatedPanel(page,"perforated-sleeve.step");
  const name=await command(page,"surface_develop",async()=>{
    await option(page,"源曲面",source);
    await fill(page,"展开轮廓公差 mm",.005);
    await label(page,"指定卷板切缝").check();
    await button(page,"拾取切缝位置").click();
    await button(page,"右视").click();
    const viewport=label(page,"曲面选取三维视口");
    await expect(viewport).toHaveAttribute("aria-busy","false");
    const b=(await viewport.boundingBox())!;
    const response=page.waitForResponse(r=>r.url().endsWith("/revisions/1/selection/face"));
    await viewport.click({position:{x:b.width/2,y:b.height/2}});
    const hit=await response;
    expect(hit.status(),await hit.text()).toBe(200);
    await expect.poll(async()=>Math.abs(Number(await label(page,"切缝见证点 X mm").inputValue()))).toBeGreaterThan(19);
  });
  const first=await save(page,id,2), previous=first.measurements.developed_faces[name];
  checkTubeSeam(previous,false);
  await edit(page,name,async()=>{
    for(const [axis,value] of [["X",0],["Y",20],["Z",16]] as const) await fill(page,"切缝见证点 "+axis+" mm",value);
  });
  const next=await save(page,id,3),cut=next.measurements.developed_faces[name];
  expect(next.document.outputs).toEqual([source]);
  checkTubeSeam(cut,true);
  const total=(xs:number[])=>xs.reduce((a,b)=>a+b,0);
  expect(total(previous.contour_lengths_mm)-total(cut.contour_lengths_mm)).toBeCloseTo(20,3);
  await checkCutFile(page,button(page,"下载可展板展开 DXF"),3,cut.outline,name,cut.inner_contours);
  const old=await revision(request,id,2);
  checkTubeSeam(old.measurements.developed_faces[name],false);
});

test("E74Y real dialogue relocates a sleeve seam across two bores while preserving both revision DXFs",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service.");
  test.setTimeout(245_000);
  const {id,source}=await importPerforatedPanel(page,"perforated-sleeve.step");
  await button(page,"右视").click();await button(page,"拾取面").click();
  const viewport=label(page,"CAD 三维视口");
  await expect(viewport).toHaveAttribute("aria-busy","false");
  const b=(await viewport.boundingBox())!;
  await viewport.click({position:{x:b.width/2,y:b.height/2}});
  await button(page,"将此面带入对话").click();await label(page,"校验通过后直接保存").check();
  await label(page,"设计要求").fill("把这个圆筒面的实际边界出展开下料 DXF。以我刚才在视口点击的位置所在的母线作切缝，轮廓公差 0.005 mm。");
  await button(page,"发送").click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 2",{timeout:140_000});
  const first=await revision(request,id,2), definition=first.document.features.at(-1), name=definition.id;
  expect(definition).toMatchObject({kind:"surface_develop",surface:source,flat_tolerance_mm:.005});
  expect(definition.seam_point).toEqual(definition.point);
  const before=first.measurements.developed_faces[name];
  checkTubeSeam(before,false);
  await label(page,"设计要求").fill("沿用刚才的下料图，把切缝移动到经过点 (0,20,16) mm 的母线，其余保持不变。");
  await button(page,"发送").click();
  const confirm = designTurns(page).last().getByRole("button",{name:"确认并保存",exact:true});
  await expect(confirm).toBeVisible({timeout:140_000});
  await confirm.click();
  await expect(designTurns(page).last()).toContainText("已保存 · 修订 3",{timeout:35_000});
  const next=await revision(request,id,3),after=next.measurements.developed_faces[name];
  expect(next.document.features.at(-1)).toEqual({...definition,seam_point:[0,20,16]});
  checkTubeSeam(after,true);
  const files=page.getByRole("button",{name:"下载 "+name+" 展开 DXF",exact:true});
  await checkCutFile(page,files.nth(0),2,before.outline,name,before.inner_contours);
  await checkCutFile(page,files.nth(1),3,after.outline,name,after.inner_contours);
});

async function panelRails(page:Page) {
  await enter(page);
  const id=await part(page,"E74 分段面板");
  const panels=[
    ["left1",-8,0,0,7,0],["left2",-8,0,7,20,0],["right1",10,18,0,12,3],["right2",10,18,12,20,3],
    ["stray",-8,0,8,20,0],
  ] as const;
  const features=panels.map(([name,x0,x1,y0,y1,z])=>({id:name,kind:"surface_control_net",degrees:[1,1],
    poles:[[[x0,y0,z],[x0,y1,z]],[[x1,y0,z],[x1,y1,z]]]}));
  const response=await page.request.post(`/api/projects/${id}/revisions`,{
    headers:{Authorization:"Bearer "+requireTestDeployment()},
    data:{base_revision:0,command_id:randomUUID(),document:{features,outputs:["left1","left2","right1","right2"]}},
  });
  expect(response.ok(),await response.text()).toBe(true);
  await reopen(page,id);
  return id;
}

test("E74L bridges four independent G2 support panels, repairs a broken chain, aligns its joints and sews the assembly",async({page,request})=>{
  test.setTimeout(300_000);
  const id=await panelRails(page);
  const strip=await command(page,"surface_blend",async()=>{
    for(const [title,side,name] of [["第一边","x_max","left"],["第二边","x_min","right"]]) {
      await option(page,title+"来源",name+"1");await option(page,title+"定位",side);await option(page,title+"连续性","g2");
      await button(page,"添加"+title+"续段").click();
      await option(page,title+"续段 1来源",name+"2");await option(page,title+"续段 1定位",side);
      await option(page,title+"续段 1连续性","g2");
    }
  },true);
  const initial=await save(page,id,2);
  expect(initial.measurements.coupled_blends[strip].patch_ranges).toHaveLength(3);
  await expect(page.getByText("桥接分片 3 张",{exact:true})).toBeVisible();
  await button(page,"定位截面 35% → 35%").click();
  await edit(page,strip,async()=>{await option(page,"第一边续段 1来源","stray");await option(page,"第一边续段 1定位","x_max");});
  await button(page,"预览").click();await expect(page.getByRole("alert")).toContainText("left1 与 stray",{timeout:85_000});
  await edit(page,strip,async()=>{
    await option(page,"第一边续段 1来源","left2");await option(page,"第一边续段 1定位","x_max");
    await button(page,"添加对应点").click();await fill(page,"对应点 1 第1边比例",.35);await fill(page,"对应点 1 第2边比例",.6);
  });
  const aligned=await save(page,id,3);
  expect(aligned.measurements.coupled_blends[strip].patch_ranges).toHaveLength(2);
  await command(page,"surface_join",async()=>{
    const names=["left1","left2",strip,"right1","right2"];
    for(let i=0;i<names.length;i++){
      if(i>=2) await button(page,"添加曲面").click();
      await option(page,"曲面 "+(i+1),names[i]);
    }
    await fill(page,"缝合容差 mm",.001);
  });
  await save(page,id,4);
  const response=await request.get(`/api/projects/${id}/revisions/4/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(response.ok()).toBe(true);const step=await response.text();
  expect(step.match(/ADVANCED_FACE\(/g)).toHaveLength(6);expect(step).toContain("OPEN_SHELL");
});

test("E74M real conversation constructs two multi-support edge chains and changes only their joint pairing",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(300_000);
  const id=await panelRails(page);await button(page,"设计对话").click();
  async function say(text:string,n:number) {
    await label(page,"校验通过后直接保存").check();await label(page,"设计要求").fill(text);await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:130_000});
    return revision(request,id,n);
  }
  const first=await say("新建桥接面 strip，连接两条分段边链。第一侧按 left1、left2 顺序取各自的 X 最大边，第二侧按 right1、right2 顺序取各自的 X 最小边。四段都保持 G2，按整条边链的弧长比例配对。保留原先四块面可见。",2);
  const strip=first.document.features.at(-1);
  expect(strip).toMatchObject({id:"strip",first:{source:"left1",side:"x_max",continuity:"g2"},
    first_chain:[{source:"left2",side:"x_max",continuity:"g2"}],second:{source:"right1",side:"x_min",continuity:"g2"},
    second_chain:[{source:"right2",side:"x_min",continuity:"g2"}]});
  expect(first.measurements.coupled_blends.strip.patch_ranges).toHaveLength(3);
  const next=await say("沿用刚才那张分段桥接。把整条第一侧的 35% 对到第二侧的 60%，只加这一组对应点以便两侧接头对齐，保留四段 G2 和原有输出。",3);
  expect(next.document.features.at(-1)).toEqual({...strip,coupling_points:[{first:.35,second:.6}]});
  expect(next.document.outputs).toEqual(first.document.outputs);expect(next.measurements.coupled_blends.strip.patch_ranges).toHaveLength(2);
});

test("E74N preserves four individually picked support edges through a conversational multi-panel bridge and STEP delivery",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(260_000);
  const id=await panelRails(page);
  await button(page,"设计对话").click();await button(page,"俯视").click();await button(page,"拾取边").click();
  const viewport=label(page,"设计三维视口");
  await expect(viewport).toHaveAttribute("aria-busy","false");
  const {width,height}=(await viewport.boundingBox())!,tangent=Math.tan(19*Math.PI/180);
  const distance=Math.hypot(26,20,3)/2/Math.sin(Math.atan(tangent*Math.min(1,width/height)))*1.15;
  const targets=[[-.15,3.5,0],[-.15,13.5,0],[10.15,6,3],[10.15,16,3]] as const;
  for(const [i,[x,y,z]] of targets.entries()) {
    const px=height/(2*tangent*(distance+1.5-z));
    await viewport.click({position:{x:width/2+(x-5)*px,y:height/2-(y-10)*px}});
    await expect(label(page,"本轮参考几何").getByRole("button",{name:/^移除 边/})).toHaveCount(i+1);
  }
  await label(page,"校验通过后直接保存").check();
  const submitted=page.waitForResponse(r=>r.request().method()==="POST" && /\/api\/design\/threads\/[a-f0-9-]+\/turns$/.test(r.url()));
  await label(page,"设计要求").fill("用我点中的这四条精确边做分段桥接，命名 skin。前两条组成第一侧，后两条组成第二侧，保持选中次序，四段都要 G2。保留四张支撑面可见，保存后交付 STEP。");
  await button(page,"发送").click();const turn=await (await submitted).json();
  const picks=turn.context.part.selections;
  expect(picks.map((p:{reference:{source:string}})=>p.reference.source)).toEqual(["left1","left2","right1","right2"]);
  const message=designTurns(page).last();await expect(message).toContainText("已保存 · 修订 2",{timeout:130_000});
  const built=await revision(request,id,2), f=built.document.features.at(-1);
  const bounds=[f.first,...f.first_chain,f.second,...f.second_chain];
  bounds.forEach((b,i)=>{expect(b.edge).toEqual(picks[i].reference);expect(b.continuity).toBe("g2");});
  expect(built.measurements.coupled_blends.skin.patch_ranges).toHaveLength(3);
  const download=page.waitForEvent("download",{timeout:45_000});
  await message.getByRole("button",{name:"下载 STEP",exact:true}).click();
  expect((await download).suggestedFilename()).toBe("revision-2.step");
});

test("E53 distinguishes G2 from G3 and constructs a measured G3 bridge to two exact edges", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E53 曲率变化率");
  const flat = await extrude(page, await curve(page, [[-10, 0, 0], [0, 0, 0]]), "Y", 20);
  async function cubic(x: number, z: number) {
    const profile = await curve(page, [[x, 0, z], [x + 10 / 3, 0, z], [x + 20 / 3, 0, z], [x + 10, 0, z + 1]], { bezier: true });
    return extrude(page, profile, "Y", 20);
  }
  const touch = await cubic(0, 0);
  const raised = await cubic(10, 3);
  const original = await save(page, id, 1);
  const bridge = await command(page, "surface_blend", async () => {
    await button(page, "拾取第一边").click();
    await button(page, "俯视").click();
    const view = label(page, "曲面选取三维视口");
    await expect(view).toHaveAttribute("aria-busy", "false");
    const { width, height } = (await view.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const distance = Math.hypot(...original.measurements.size) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const centerZ = (original.measurements.minimum[2] + original.measurements.maximum[2]) / 2;
    async function pick(x: number, z: number) {
      const pixels = height / (2 * tangent * (distance + centerZ - z));
      await view.click({ position: { x: width / 2 + (x - 5) * pixels, y: height / 2 } });
    }
    await pick(-0.2, 0);
    await expect(label(page, "第一边定位")).toHaveValue("picked");
    await button(page, "拾取第二边").click();
    await pick(10.2, 3);
    await expect(label(page, "第二边定位")).toHaveValue("picked");
    await option(page, "第一边连续性", "g3");
    await option(page, "第二边连续性", "g3");
    await fill(page, "桥接曲率变化率容差 1/mm²", 0.000001);
  }, true);
  const saved = await save(page, id, 2);
  expect(saved.document.features.at(-1)).toMatchObject({ curvature_gradient_tolerance: 0.000001,
    first: { source: flat, continuity: "g3", edge: { source: flat } },
    second: { source: raised, continuity: "g3", edge: { source: raised } } });
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await page.getByRole("checkbox", { name: "检查 G3 曲率变化率" }).check();
  await label(page, "曲率变化率差容差 1/mm²").fill("0.000001");
  async function measure(first: string, second: string, level: string) {
    await option(page, "第一曲面", first);
    await option(page, "第二曲面", second);
    const response = page.waitForResponse(item => item.request().method() === "POST" && item.url().endsWith("/surface-continuity"));
    await button(page, "测量曲面连续性").click();
    const report = await (await response).json();
    await expect(page.getByRole("status").filter({ hasText: level })).toBeVisible();
    return report;
  }
  const jump = await measure(flat, touch, "G2 曲率连续");
  close(jump.maximum_curvature_gradient_difference_per_mm2, 0.006, 1e-8);
  close(jump.boundaries[0].curvature_gradient_at[0], 0);
  for (const source of [flat, raised]) {
    const measured = await measure(source, bridge, "G3 曲率变化率连续");
    expect(measured.maximum_curvature_gradient_difference_per_mm2).toBeLessThan(1e-6);
  }
  await reopen(page, id);
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await expect(page.getByRole("checkbox", { name: "检查 G3 曲率变化率" })).toBeChecked();
  await expect(label(page, "曲率变化率差容差 1/mm²")).toHaveValue("0.000001");
  await expect(page.getByRole("status").filter({ hasText: "G3 曲率变化率连续" })).toBeVisible();
  await button(page, "定位接合边").click();
  await expect(button(page, "斑马纹")).toBeVisible();
});

test("E42A repairs one diagnosed opening, rebuilds after increasing wall height, then closes and rereads the solid",async({page})=>{
  test.setTimeout(210_000);
  await enter(page);
  const id=await part(page,"E42A 双口框体");
  const rim=await curve(page,[[0,0,0],[20,0,0],[20,15,0],[0,15,0]],{closed:true});
  const walls=await extrude(page,rim,"Z",10);
  await save(page,id,1);
  async function openings(surface:string){
    await button(page,"模型检查").click();
    await page.getByText("曲面连续性",{exact:true}).click();
    await option(page,"第一曲面",surface);
    const inside=page.getByRole("checkbox",{name:"检查壳内接缝与开边"});
    if(!await inside.isChecked())await inside.check();
    const reply=page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/surface-continuity"));
    await button(page,"测量曲面连续性").click();
    const response=await reply;
    expect(response.ok(),await response.text()).toBe(true);
    return response.json() as Promise<{openings:{edges:number[];seed_index:number;closed:boolean;length_mm:number}[];
      open_boundaries:{points:Point[]}[]}>;
  }
  const original=await openings(walls);
  expect(original.openings.map(o=>[o.closed,o.length_mm,o.edges.length])).toEqual([[true,70,4],[true,70,4]]);
  const bottom=original.openings.findIndex(o=>Math.abs(original.open_boundaries[o.seed_index].points[4][2])<1e-5)+1;
  expect(bottom).toBeGreaterThan(0);
  await button(page,"定位开口 "+bottom).click();
  await button(page,"修补开口 "+bottom).click();
  const first=await apply(page);
  const restored=await save(page,id,2);
  expect(restored.document.outputs).toEqual([first]);
  close(restored.measurements.surface_area,1000);
  await edit(page,walls,()=>fill(page,"曲面拉伸距离 mm",14));
  await save(page,id,3);
  const current=await openings(first);
  expect(current.openings).toHaveLength(1);
  for(const boundary of current.open_boundaries)for(const point of boundary.points)close(point[2],14);
  await option(page,"检查零件修订","1");
  await page.getByText("曲面连续性",{exact:true}).click();
  await expect(button(page,"定位开口 "+bottom)).toBeVisible();
  await expect(page.getByRole("button",{name:/^修补开口 /})).toHaveCount(0);
  await option(page,"检查零件修订","3");
  await page.getByText("曲面连续性",{exact:true}).click();await button(page,"修补开口 1").click();
  const last=await apply(page);
  await command(page,"surface_close",()=>option(page,"源曲面",last));
  const solid=await save(page,id,4);
  expect(solid.measurements.solid_count).toBe(1);close(solid.measurements.volume,4200);
  const bytes=await download(page,"step",4);
  const copy=await part(page,"E42A 交付回读");
  await label(page,"STEP 源文件").setInputFiles({name:"case.step",mimeType:"application/octet-stream",buffer:bytes});
  const reread=await save(page,copy,1);
  expect(reread.measurements.solid_count).toBe(1);close(reread.measurements.volume,4200);
});

test("E42 locates an open shell, restores the missing face, closes a solid and round-trips its machined STEP", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E42 基于片体封闭的座体");
  const rims: Point[][] = [
    [[0,0,0],[20,0,0],[20,15,0],[0,15,0]],
    [[0,0,0],[0,15,0],[0,15,10],[0,0,10]],
    [[20,0,0],[20,0,10],[20,15,10],[20,15,0]],
    [[0,0,0],[0,0,10],[20,0,10],[20,0,0]],
    [[0,15,0],[20,15,0],[20,15,10],[0,15,10]],
    [[0,0,10],[0,15,10],[20,15,10],[20,0,10]],
  ];
  const panels = [];
  for (const points of rims.slice(0, 5)) {
    const rim = await curve(page, points, { closed: true });
    panels.push(await command(page, "surface_fill", async () => { await option(page, "闭合边界", rim); }));
  }
  const shell = await command(page, "surface_join", async () => {
    for (let count = 2; count < panels.length; count++) await button(page, "添加曲面").click();
  });
  await save(page, id, 1);
  await command(page, "surface_close", async () => { await option(page, "源曲面", shell); });
  await rejectedSave(page, /封闭曲面需要没有开边/);
  await button(page, "撤销").click();
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await option(page, "第一曲面", shell);
  await page.getByRole("checkbox", { name: "检查壳内接缝与开边" }).check();
  const inspection = page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith("/surface-continuity"));
  await button(page, "测量曲面连续性").click();
  expect((await (await inspection).json()).open_boundaries).toHaveLength(4);
  await button(page, "定位开边").click();

  await button(page, "零件").click();
  const rim = await curve(page, rims[5], { closed: true });
  const cap = await command(page, "surface_fill", async () => { await option(page, "闭合边界", rim); });
  const closed = await command(page, "surface_join", async () => {
    await option(page, "曲面 1", shell);
    await option(page, "曲面 2", cap);
  });
  await command(page, "surface_close", async () => { await option(page, "源曲面", closed); });
  const solid = await save(page, id, 2);
  expect(solid.measurements.solid_count).toBe(1);
  close(solid.measurements.volume, 3000);
  await button(page, "俯视").click();
  await button(page, "拾取面").click();
  const view = label(page, "CAD 三维视口");
  const { width, height } = (await view.boundingBox())!;
  await view.click({ position: { x: width / 2, y: height / 2 } });
  await expect(button(page, "拾取面")).toHaveAttribute("aria-pressed", "false");
  await button(page, "更多特征").click();
  await option(page, "特征类型", "holes");
  await fill(page, "孔径 mm", 6);
  await fill(page, "中心 X mm", 10);
  await fill(page, "中心 Y mm", 7.5);
  await button(page, "应用特征").click();
  const expectedVolume = 3000 - 90 * Math.PI;
  close((await save(page, id, 3)).measurements.volume, expectedVolume);
  const bytes = await download(page, "step", 3);
  const imported = await part(page, "E42 STEP 实体回读");
  await label(page, "STEP 源文件").setInputFiles({ name: "closed-shell.step", mimeType: "application/octet-stream", buffer: bytes });
  const reread = await save(page, imported, 1);
  expect(reread.measurements.solid_count).toBe(1);
  close(reread.measurements.volume, expectedVolume);
});

test("E43 follows two guides through three sections and diagnoses a broken upstream endpoint", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E43 双导轨外罩");
  const left = await curve(page, [[0,0,0],[0,10,2],[0,20,0]], { spline: true });
  const right = await curve(page, [[20,0,0],[20,10,2],[20,20,0]], { spline: true });
  const sections = [];
  for (const [y,z] of [[0,0],[10,2],[20,0]]) sections.push(await curve(page, [[0,y,z],[10,y,z+3],[20,y,z]], { spline: true }));
  await command(page, "surface_loft", async () => {
    await option(page, "截面曲线 1", sections[0]);
    await button(page, "添加截面曲线").click();
    await option(page, "截面曲线 2", sections[1]);
    await option(page, "截面曲线 3", sections[2]);
    await page.getByRole("checkbox", { name: "使用双导轨" }).check();
    await option(page, "导轨 1", left);
    await option(page, "导轨 2", right);
  });
  const initial = await save(page, id, 1);
  close(initial.measurements.size[2], 5);
  await edit(page, sections[1], async () => { await fill(page, "点 1 X mm", 0.5); });
  await rejectedSave(page, /交点/);
  expect((await revision(page.request, id, 1)).measurements.size[2]).toBeCloseTo(5, 5);
  await edit(page, sections[1], async () => {
    await fill(page, "点 1 X mm", 0);
    await fill(page, "点 2 Z mm", 7);
  });
  close((await save(page, id, 2)).measurements.size[2], 7);
});

test("E44 edits a control-point surface and executes a scale-driven sweep in the browser", async ({ page }) => {
  await enter(page);
  let id = await part(page, "E44 控制网");
  const net = await command(page, "surface_control_net");
  const original = await save(page, id, 1);
  close(original.measurements.surface_area, 900);
  await command(page, "surface_pole_edit", async () => {
    await option(page, "源曲面", net);
    await fill(page, "控制点位移 Z mm", 9);
  });
  const shaped = await save(page, id, 2);
  expect(shaped.measurements.surface_area).toBeGreaterThan(900);
  close(shaped.measurements.size[2], 16 / 9, 1e-4);

  id = await part(page, "E44 变截面扫掠");
  const section = await curve(page, [[0,0,0],[10,0,0]]);
  const path = await curve(page, [[0,0,0],[0,0,20]]);
  await command(page, "surface_sweep", async () => {
    await option(page, "截面曲线", section);
    await option(page, "路径曲线", path);
    await page.getByRole("checkbox", { name: "线性缩放规律" }).check();
    await fill(page, "终点比例", 2);
  });
  close((await save(page, id, 1)).measurements.surface_area, 300);
});

test("E57D finds an off-grid interior curvature peak and relocates it to the true trimming boundary", async ({ page, request }) => {
  await enter(page);
  const id = await part(page, "E57D 外覆盖件曲率峰值");
  const root = `/api/projects/${id}`;
  const x = 11.3, y = 8.7, width = 32, height = 24, a = 0.035, b = 0.015;
  // The Bézier control net exactly represents z = a(x - 11.3)² + b(y - 8.7)².
  const bernstein = (origin: number, span: number) => [origin ** 2, origin ** 2 - span * origin, (span - origin) ** 2];
  const poles = bernstein(x, width).map((cx, u) => bernstein(y, height).map((cy, v) =>
    [width * u / 2, height * v / 2, a * cx + b * cy]));
  const features = [{ kind: "surface_control_net", id: "panel", poles, degrees: [2, 2] }];
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const insert = async (base: number, document: object) => {
    const response = await request.post(root + "/revisions", { headers,
      data: { base_revision: base, command_id: randomUUID(), document } });
    expect(response.status(), await response.text()).toBe(201);
  };
  await insert(0, { features, outputs: ["panel"] });
  await insert(1, { features: [...features, { kind: "surface_trim", id: "trimmed", surface: "panel", plane: "YZ", offset: 15 }],
    outputs: ["trimmed"] });
  await reopen(page, id);
  await button(page, "模型检查").click();
  const measure = async (revision: string, feature: string) => {
    await label(page, "检查零件修订").selectOption(revision);
    await page.getByText("曲面内部曲率", { exact: true }).click();
    await option(page, "曲率检查曲面", feature);
    const result = page.waitForResponse(response => response.url().endsWith(`/revisions/${revision}/surface-curvature`));
    await button(page, "分析曲面曲率").click();
    const response = await result;
    expect(response.status(), await response.text()).toBe(200);
    await expect(page.getByRole("region", { name: "曲率分析结果" })).toBeVisible();
    return response.json();
  };
  const trimmed = await measure("2", "trimmed");
  expect(trimmed.peak.boundary).toBe(true);
  close(trimmed.peak.point_mm[0], 15, 1e-6);
  close(trimmed.peak.point_mm[1], y, 1e-5);
  close(trimmed.peak.abs_principal_per_mm, 2 * a / (1 + (2 * a * (15 - x)) ** 2) ** 1.5, 1e-8);
  expect(trimmed.samples.every((point: { point_mm: number[] }) => point.point_mm[0] >= 15 - 1e-6)).toBe(true);
  await button(page, "定位面 1 峰值").click();
  await expect(label(page, "几何差异三维视口")).toHaveAttribute("aria-busy", "false");
  const saved = page.waitForEvent("download");
  await button(page, "下载曲率样点 CSV").click();
  const csv = (await readFile((await (await saved).path())!)).toString();
  expect(csv).toContain("gaussian_per_mm2,boundary");
  expect(csv).toContain("2,trimmed,1,");

  const initial = await measure("1", "panel");
  expect(initial.peak.boundary).toBe(false);
  close(initial.peak.point_mm[0], x, 1e-5);
  close(initial.peak.point_mm[1], y, 1e-5);
  close(initial.peak.abs_principal_per_mm, 2 * a, 1e-8);
  close(initial.peak.gaussian_per_mm2, 4 * a * b, 1e-8);
});

test("E57E finds a seam normal peak between uniform samples and reports the failed tangency location", async ({ page, request }) => {
  await enter(page);
  const id = await part(page, "E57E 接缝局部法向峰值");
  const u = 0.349, height = 2, curvature = 3;
  const coefficients = [height - curvature * u ** 2, height - curvature * u ** 2 + curvature * u,
    height - curvature * (1 - u) ** 2];
  const features = [{ id: "base", kind: "surface_control_net", degrees: [1, 1], poles: [
    [[0, -10, 0], [0, 0, 0]], [[30, -10, 0], [30, 0, 0]],
  ] }, { id: "panel", kind: "surface_control_net", degrees: [2, 1],
    poles: coefficients.map((coefficient, i) => [[i * 15, 0, 0], [i * 15, 10, coefficient]]) }];
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const saved = await request.post(`/api/projects/${id}/revisions`, { headers,
    data: { base_revision: 0, command_id: randomUUID(), document: { features, outputs: ["base", "panel"] } } });
  expect(saved.status(), await saved.text()).toBe(201);
  await reopen(page, id);
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await option(page, "第一曲面", "base");
  await option(page, "第二曲面", "panel");
  const analytical = Math.atan(height / 10) * 180 / Math.PI;
  await fill(page, "法向角公差 °", analytical - 0.0002);
  const pending = page.waitForResponse(item => item.url().endsWith("/surface-continuity") && item.request().method() === "POST");
  await button(page, "测量曲面连续性").click();
  const response = await pending;
  expect(response.ok(), await response.text()).toBe(true);
  const report = await response.json();
  expect(report.status).toBe("g0");
  close(report.maximum_normal_angle_deg, analytical, 1e-7);
  close(report.boundaries[0].angle_at[0], 30 * u, 1e-5);
  expect(report.boundaries[0].sample_count).toBeGreaterThan(33);
  await button(page, "定位最大法向夹角").click();
  await expect(label(page, "几何差异三维视口")).toHaveAttribute("aria-busy", "false");
  await expect(page.getByText("最大法向夹角位置 X / Y / Z", { exact: true })).toBeVisible();
});

test("E57F repairs two seams with one rigid transform and stitches the restored patch", async ({ page, request }) => {
  test.setTimeout(210_000);
  await enter(page);
  const id = await part(page, "E57F 双边刚性修复");
  const angle = 2 * Math.PI / 180;
  const outlines = {
    left: [[-5, 0, 0], [0, 0, 0], [0, 10, 0], [-5, 10, 0]],
    front: [[0, -5, 0], [10, -5, 0], [10, 0, 0], [0, 0, 0]],
    tilted: [[0, 0], [10, 0], [10, 10], [0, 10]].map(([x, y]) =>
      [x + 0.04, y * Math.cos(angle) + 0.02, y * Math.sin(angle) + 0.01]),
  };
  const features = Object.entries(outlines).flatMap(([name, points]) => [
    { id: name + "Loop", kind: "curve", points, closed: true },
    { id: name, kind: "surface_fill", curve: name + "Loop" },
  ]);
  const response = await request.post(`/api/projects/${id}/revisions`, {
    headers: { Authorization: "Bearer " + requireTestDeployment() },
    data: { base_revision: 0, command_id: randomUUID(), document: { features, outputs: Object.keys(outlines) } },
  });
  expect(response.status(), await response.text()).toBe(201);
  const original = await response.json();
  await reopen(page, id);
  const healed = await command(page, "surface_heal", async () => {
    await option(page, "固定边来源", "left");
    await option(page, "固定边定位", "x_max");
    await option(page, "移动边来源", "tilted");
    await option(page, "移动边定位", "x_min");
    await page.getByRole("checkbox", { name: "双边刚性对齐" }).check();
    await option(page, "辅助固定边来源", "front");
    await option(page, "辅助固定边定位", "y_max");
    await option(page, "辅助移动边定位", "y_min");
    await fill(page, "最大修复位移 mm", 0.15);
  });
  await rejectedSave(page, /修复位移上界/);
  expect((await revision(request, id, 1)).document).toEqual(original.document);
  await edit(page, healed, async () => { await fill(page, "最大修复位移 mm", 0.45); });
  const repaired = await save(page, id, 2);
  expect(repaired.document.features.at(-1)).toMatchObject({ rigid_reference: {
    fixed: { source: "front", side: "y_max" }, moving: { source: "tilted", side: "y_min" },
  } });
  await command(page, "surface_join", async () => {
    const sources = page.getByLabel(/^曲面 \d$/);
    await sources.nth(0).selectOption("left");
    await sources.nth(1).selectOption("front");
    await button(page, "添加曲面").click();
    await sources.nth(2).selectOption(healed);
  });
  const stitched = await save(page, id, 3);
  close(stitched.measurements.surface_area, 200);
  close(stitched.measurements.maximum[2], 0);
  const step = await download(page, "step", 3);
  expect(step.toString()).toContain("OPEN_SHELL");
  expect(step.toString().match(/ADVANCED_FACE\(/g)).toHaveLength(3);
});

test("E57G fills a four-sided opening against trimmed supports and protects the saved panel when corner jets conflict", async ({ page, request }) => {
  test.setTimeout(230_000);
  await enter(page);
  const id = await part(page, "E57G 四边高阶补片");
  const choose = (n: number, k: number): number =>
    k > n ? 0 : k === 0 ? 1 : choose(n - 1, k - 1) * n / k;
  function net(id: string, x: number[], y: number[], alongX: boolean, at: number, power: number, factor: number) {
    const terms = [[0, 0, 0.7], [2, 0, 0.002], [0, 2, 0.004], [1, 1, 0.001], [3, 0, 0.0002], [1, 2, 0.0001]];
    for (let degree = 0; degree <= power; degree++) {
      terms.push([alongX ? degree : 0, alongX ? 0 : degree, factor * choose(power, degree) * (-at) ** (power - degree)]);
    }
    function bernstein(index: number, exponent: number, [low, high]: number[]) {
      return Array.from({ length: Math.min(index, exponent) + 1 }, (_, digit) =>
        choose(exponent, digit) * low ** (exponent - digit) * (high - low) ** digit * choose(index, digit) / choose(4, digit))
        .reduce((total, term) => total + term, 0);
    }
    const poles = Array.from({ length: 5 }, (_, i) => Array.from({ length: 5 }, (_, j) =>
      [x[0] + (x[1] - x[0]) * i / 4, y[0] + (y[1] - y[0]) * j / 4,
        terms.reduce((total, [px, py, coefficient]) => total + coefficient * bernstein(i, px, x) * bernstein(j, py, y), 0)]));
    return { id, poles, degrees: [4, 4], kind: "surface_control_net" };
  }
  const features = [
    net("westBacking", [-4, 1], [0, 8], true, 0, 3, 0.004),
    net("east", [10, 14], [0, 8], true, 10, 4, 0.0002),
    net("south", [0, 10], [-4, 0], false, 0, 4, -0.0003),
    net("north", [0, 10], [8, 13], false, 8, 4, 0.00035),
    { id: "west", kind: "surface_trim", surface: "westBacking", plane: "YZ", offset: 0, keep: "bottom" },
  ];
  const supports = ["west", "east", "south", "north"];
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const created = await request.post(`/api/projects/${id}/revisions`, { headers,
    data: { base_revision: 0, command_id: randomUUID(), document: { features, outputs: supports } } });
  expect(created.status(), await created.text()).toBe(201);
  const original = await created.json();
  await reopen(page, id);
  const replacement = await command(page, "surface_corner_patch", async () => {
    for (const [index, side] of ["U 最小侧边", "U 最大侧边", "V 最小侧边", "V 最大侧边"].entries()) {
      await option(page, side + "来源", supports[index]);
      await option(page, side + "定位", ["x_max", "x_min", "y_max", "y_min"][index]);
      await option(page, side + "连续性", "g3");
    }
    await button(page, "拾取U 最小侧边").click();
    const viewport = label(page, "曲面选取三维视口");
    await button(page, "俯视").click();
    await expect(viewport).toHaveAttribute("aria-busy", "false");
    const { width, height } = (await viewport.boundingBox())!;
    const { size, minimum } = original.measurements;
    const center = minimum.map((component: number, axis: number) => component + size[axis] / 2);
    const tangent = Math.tan(19 * Math.PI / 180);
    const distance = Math.hypot(...size) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const pixels = height / (2 * tangent * (distance + center[2] - 0.764));
    await viewport.click({ position: { x: width / 2 + (-0.09 - center[0]) * pixels, y: height / 2 - (4 - center[1]) * pixels } });
    await expect(label(page, "U 最小侧边定位")).toHaveValue("picked");
    await fill(page, "补片位置容差 mm", 0.0001);
    await fill(page, "补片曲率变化率容差 1/mm²", 0.00001);
  });
  const fail = page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith(`/projects/${id}/revisions`));
  await rejectedSave(page, /U 最小侧接缝.*未达到 G3/);
  const failed = await fail;
  expect(failed.status()).toBe(422);
  expect((await failed.json()).detail.guide_lines.length).toBeGreaterThanOrEqual(1);
  expect((await revision(request, id, 1)).document).toEqual(original.document);

  await edit(page, replacement, async () => { await option(page, "U 最小侧边连续性", "g2"); });
  const saved = await save(page, id, 2);
  expect(saved.document.features.slice(0, -1)).toEqual(original.document.features);
  expect(saved.document.features.at(-1)).toMatchObject({ u_min: { source: "west", edge: { source: "west" }, continuity: "g2" } });
  expect(saved.document.outputs).toEqual([...supports, replacement]);
  close(saved.measurements.surface_area - original.measurements.surface_area, 80.2051958419957, 0.00001);
  for (const [index, support] of supports.entries()) {
    const measured = await request.post(`/api/projects/${id}/revisions/2/surface-continuity`, { headers,
      data: { first: replacement, second: support, position_tolerance: 0.0001, curvature_tolerance: 0.00001,
        curvature_gradient_tolerance: 0.00001 } });
    expect(measured.ok(), await measured.text()).toBe(true);
    const report = await measured.json();
    expect(report.status).toBe(index === 0 ? "g2" : "g3");
    expect(report.boundaries).toHaveLength(1);
    expect(report.boundaries[0].gap_mm).toBeLessThan(0.0001);
    expect(report.maximum_curvature_difference_per_mm).toBeLessThan(0.00001);
  }
  await command(page, "surface_join", async () => {
    const sources = page.getByLabel(/^曲面 \d$/);
    await sources.nth(0).selectOption("west");
    await sources.nth(1).selectOption("east");
    for (const source of ["south", "north", replacement]) {
      await button(page, "添加曲面").click();
      await sources.last().selectOption(source);
    }
  });
  const stitched = await save(page, id, 3);
  close(stitched.measurements.surface_area, saved.measurements.surface_area, 0.00005);
  const step = (await download(page, "step", 3)).toString();
  expect(step).toContain("OPEN_SHELL");
  expect(step.match(/ADVANCED_FACE\(/g)).toHaveLength(5);
});

test("E57J fills two curved projection boundaries with four B-rep panels and measures their G3 seams", async ({ page, request }) => {
  test.setTimeout(230_000);
  await enter(page);
  const id = await part(page, "E57J 曲边开口与四片接缝");
  const c = 0.15, a = 8 * c;
  const terms = [[0, 0, 0.7], [2, 0, 0.002], [1, 1, 0.004*a + 0.001],
    [1, 2, -0.004*c + 0.0001], [0, 2, 0.002*a*a + 0.004 + 0.001*a],
    [0, 3, -0.004*a*c - 0.001*c + 0.0001*a], [0, 4, 0.002*c*c - 0.0001*c]];
  const choose = (n: number, k: number): number => k > n ? 0 : k === 0 ? 1 : choose(n - 1, k - 1) * n / k;
  const pole = (index: number, exponent: number, interval: number[]) => {
    const [low, high] = interval;
    return Array.from({ length: 1 + Math.min(index, exponent) }, (_, j) =>
      choose(exponent, j) * low ** (exponent - j) * (high - low) ** j * choose(index, j) / choose(4, j))
      .reduce((sum, item) => sum + item, 0);
  };
  const supports = ["west", "east", "south", "north"];
  const frames = [[[-4, 0], [0, 8]], [[10, 14], [0, 8]], [[0, 10], [-4, 0]], [[0, 10], [8, 13]]];
  const features = frames.map(([x, y], index) => ({ id: supports[index], kind: "surface_control_net", degrees: [4, 4],
    poles: Array.from({ length: 5 }, (_, u) => Array.from({ length: 5 }, (_, v) =>
      [pole(u, 1, x) + a * pole(v, 1, y) - c * pole(v, 2, y), pole(v, 1, y),
        terms.reduce((sum, [px, py, coefficient]) => sum + coefficient * pole(u, px, x) * pole(v, py, y), 0)])) }));
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const response = await request.post(`/api/projects/${id}/revisions`, { headers,
    data: { base_revision: 0, command_id: randomUUID(), document: { features, outputs: supports } } });
  expect(response.status(), await response.text()).toBe(201);
  const original = await response.json();
  await reopen(page, id);
  const sides = ["U 最小侧边", "U 最大侧边", "V 最小侧边", "V 最大侧边"];
  const replacement = await command(page, "surface_corner_patch", async () => {
    for (const [index, side] of sides.entries()) {
      await option(page, side + "来源", supports[index]);
      await option(page, side + "连续性", "g3");
    }
    await option(page, sides[2] + "定位", "y_max");
    await option(page, sides[3] + "定位", "y_min");
    for (const [index, x] of [[0, 2.4], [1, 12.4]]) {
      await button(page, "拾取" + sides[index]).click();
      const viewport = label(page, "曲面选取三维视口");
      await button(page, "俯视").click();
      await expect(viewport).toHaveAttribute("aria-busy", "false");
      const { width, height } = (await viewport.boundingBox())!;
      const { size, minimum } = original.measurements;
      const center = minimum.map((component: number, axis: number) => component + size[axis] / 2);
      const tangent = Math.tan(19 * Math.PI / 180);
      const distance = Math.hypot(...size) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
      const z = 0.7 + 0.002*x*x + 0.004*16 + 0.001*x*4 + 0.0001*x*16;
      const pixels = height / (2 * tangent * (distance + center[2] - z));
      const contact = x + (index === 0 ? -0.075 : 0.22);
      const picked = page.waitForResponse(item => item.url().endsWith("/selection/edge"), { timeout: 6000 });
      await viewport.click({ position: { x: width / 2 + (contact - center[0]) * pixels, y: height / 2 - (4 - center[1]) * pixels } });
      const geometry = await picked;
      expect(geometry.ok(), await geometry.text()).toBe(true);
      expect((await geometry.json()).reference.source).toBe(supports[index]);
      await expect(label(page, sides[index] + "定位")).toHaveValue("picked");
    }
    await fill(page, "补片位置容差 mm", 0.0001);
    await fill(page, "补片曲率变化率容差 1/mm²", 0.00001);
  });
  await rejectedSave(page, /轴向的开口边/);
  expect((await revision(request, id, 1)).document).toEqual(original.document);
  await edit(page, replacement, async () => {
    await option(page, "开口投影", "curved");
    await fill(page, "U 向补片数量", 2);
    await fill(page, "V 向补片数量", 2);
  });
  const saved = await save(page, id, 2);
  expect(saved.document.features.slice(0, -1)).toEqual(original.document.features);
  expect(saved.document.features.at(-1)).toMatchObject({ projection_mode: "curved", panels: [2, 2] });
  let expected = 0;
  const samples = 150;
  for (let i = 0; i < samples; i++) for (let j = 0; j < samples; j++) {
    const y = (j + 0.5) * 8 / samples;
    const x = (i + 0.5) * 10 / samples + c*y*(8-y);
    expected += Math.hypot(1, 0.004*x + 0.001*y + 0.0001*y*y, 0.008*y + 0.001*x + 0.0002*x*y);
  }
  close(saved.measurements.surface_area - original.measurements.surface_area, expected * 80 / samples**2, 0.00008);
  const measured = await request.post(`/api/projects/${id}/revisions/2/surface-continuity`, { headers,
    data: { first: replacement, position_tolerance: 0.0001, curvature_tolerance: 0.00001, curvature_gradient_tolerance: 0.00001 } });
  expect(measured.ok(), await measured.text()).toBe(true);
  const report = await measured.json();
  expect(report.status).toBe("g3");
  expect(report.boundaries).toHaveLength(4);
  expect(report.open_boundaries).toHaveLength(8);
  expect(report.maximum_curvature_gradient_difference_per_mm2).toBeLessThan(0.00001);

  await command(page, "surface_join", async () => {
    const sources = page.getByLabel(/^曲面 \d$/);
    await sources.nth(0).selectOption("west");
    await sources.nth(1).selectOption("east");
    for (const name of ["south", "north", replacement]) {
      await button(page, "添加曲面").click();
      await sources.last().selectOption(name);
    }
    await fill(page, "缝合容差 mm", 0.0001);
  });
  const stitched = await save(page, id, 3);
  close(stitched.measurements.surface_area, saved.measurements.surface_area, 0.00005);
  const step = (await download(page, "step", 3)).toString();
  expect(step.match(/OPEN_SHELL\(/g)).toHaveLength(1);
  expect(step.match(/ADVANCED_FACE\(/g)).toHaveLength(8);
});

test("E57L deforms a trimmed STEP region with overlapping layers, two seams, and two holes", async ({ page, request }) => {
  test.setTimeout(165_000);
  await enter(page);
  const source = await part(page, "E57L 多层裁剪原面");
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const rectangle = (id: string, x0: number, x1: number, y0: number, y1: number, z = 0) =>
    ({ id, kind: "curve", curve_type: "polyline", closed: true, points: [[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]] });
  const features = [rectangle("leftBorder", -15, -5, -6, 6), rectangle("leftHole", -12, -8, -2, 2),
    rectangle("centerBorder", -5, 5, -6, 6), rectangle("rightBorder", 5, 15, -6, 6),
    rectangle("upperBorder", -15, -5, -6, 6, 4), rectangle("upperHole", -12, -8, -2, 2, 4),
    { kind: "surface_fill", id: "left", curve: "leftBorder", inner_curves: ["leftHole"] },
    { kind: "surface_fill", id: "center", curve: "centerBorder" },
    { kind: "surface_fill", id: "right", curve: "rightBorder" },
    { kind: "surface_fill", id: "upper", curve: "upperBorder", inner_curves: ["upperHole"] },
    { kind: "surface_join", id: "shell", surfaces: ["left", "center", "right"], tolerance: 0.00001 }];
  const assembled = await request.post(`/api/projects/${source}/revisions`, { headers,
    data: { base_revision: 0, command_id: randomUUID(), document: { features, outputs: ["shell", "upper"] } } });
  expect(assembled.status(), await assembled.text()).toBe(201);
  const exported = await request.get(`/api/projects/${source}/revisions/1/export/step`, { headers });
  expect(exported.ok(), await exported.text()).toBe(true);
  const id = await part(page, "E57L 联动变形");
  await label(page, "STEP 源文件").setInputFiles({ name: "trimmed-layers.step", mimeType: "application/octet-stream", buffer: await exported.body() });
  const original = await save(page, id, 1);
  const input = original.document.outputs[0];
  const warp = await command(page, "surface_region_deform", async () => {
    await option(page, "联动变形源曲面", input);
    await fill(page, "变形幅值 mm", 0.8);
    await fill(page, "全域允许位移 mm", 0.7);
    await option(page, "共享接缝校验", "g3");
  });
  await button(page, "保存修订").click();
  await expect(page.getByText(/全域位移上界 0.8 mm 超过 0.7 mm.*最大偏差位于/)).toBeVisible();
  expect((await revision(request, id, 1)).document.outputs).toEqual([input]);
  await edit(page, warp, async () => { await fill(page, "全域允许位移 mm", 0.9); });
  const committed = await save(page, id, 2);
  const report = committed.measurements.region_deformations[warp];
  expect(report).toMatchObject({ maximum_upper_bound_mm: 0.8, face_count: 4, inner_loops: 2, shared_edges: 2, continuity: "g3" });
  close(report.maximum_at[0], 0);
  close(report.maximum_at[2], 0.8);
  const measures = page.getByRole("region", { name: "曲面区域位移" });
  await expect(measures).toContainText("0.8 mm");
  await expect(measures).toContainText("2 · G3");
  const step = (await download(page, "step", 2)).toString();
  const loops = [...step.matchAll(/ADVANCED_FACE\(\s*'[^']*',\s*\(([^)]*)\)/g)]
    .map(face => [...face[1].matchAll(/#\d+/g)].length).sort();
  expect(loops).toEqual([1, 1, 2, 2]);
  expect(step).toContain("B_SPLINE_SURFACE_WITH_KNOTS");
  expect((await revision(request, id, 1)).measurements.region_deformations).toBeUndefined();
});

test("E57K adjusts two original panels together and blocks exceeding the displacement limit", async ({ page, request }) => {
  test.setTimeout(160_000);
  await enter(page);
  const id = await part(page, "E57K 双片联动与偏差上限");
  const records: [string, [number, number, number, number], number][] = [
    ["west", [-4, 0, 0, 8], 0.62], ["east", [10, 14, 0, 8], 0.62],
    ["south", [0, 10, -4, 0], 0.62], ["north", [0, 10, 8, 13], 0.62],
    ["firstPanel", [0, 5, 0, 8], 0.6], ["secondPanel", [5, 10, 0, 8], 0.6],
  ];
  const features = records.map(([id, [x1, x2, y1, y2], height]) => ({ id, kind: "surface_control_net", degrees: [1, 1],
    poles: [x1, x2].map(x => [y1, y2].map(y => [x, y, height])) }));
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const response = await request.post(`/api/projects/${id}/revisions`, { headers,
    data: { base_revision: 0, command_id: randomUUID(), document: { features, outputs: records.map(([name]) => name) } } });
  expect(response.status(), await response.text()).toBe(201);
  const original = await response.json();
  await reopen(page, id);
  const updated = await command(page, "surface_corner_patch", async () => {
    for (const [index, label] of ["U 最小侧边", "U 最大侧边", "V 最小侧边", "V 最大侧边"].entries()) {
      await option(page, label + "来源", records[index][0]);
      await option(page, label + "定位", ["x_max", "x_min", "y_max", "y_min"][index]);
      await option(page, label + "连续性", "g3");
    }
    await fill(page, "U 向补片数量", 2);
    await page.getByRole("checkbox", { name: "参考原面", exact: true }).check();
    for (const name of ["firstPanel", "secondPanel"]) await page.getByRole("checkbox", { name, exact: true }).check();
    await fill(page, "联动最大允许偏差 mm", 0.01);
  });
  await rejectedSave(page, /曲面偏差 .*超过 0.01 mm/);
  expect((await revision(request, id, 1)).document).toEqual(original.document);
  await edit(page, updated, async () => { await fill(page, "联动最大允许偏差 mm", 0.025); });
  const saved = await save(page, id, 2);
  const report = saved.measurements.panel_retention[updated];
  close(report.maximum_deviation_mm, 0.02, 1e-8);
  expect(report.rms_deviation_mm).toBeLessThan(0.015);
  expect(report.sample_count).toBe(441);
  expect(saved.document.features.slice(0, -1)).toEqual(original.document.features);
  expect(saved.document.outputs).toEqual(["west", "east", "south", "north", updated]);
  await expect(page.getByRole("region", { name: "联动曲面偏差" })).toContainText("0.02 mm");
  const measured = await request.post(`/api/projects/${id}/revisions/2/surface-continuity`, { headers,
    data: { first: updated, position_tolerance: 0.0001, curvature_tolerance: 0.00001, curvature_gradient_tolerance: 0.00001 } });
  expect(measured.ok(), await measured.text()).toBe(true);
  const continuity = await measured.json();
  expect(continuity.status).toBe("g3");
  expect(continuity.boundaries).toHaveLength(1);
  const step = (await download(page, "step", 2)).toString();
  expect(step).toContain("OPEN_SHELL");
  expect(step.match(/ADVANCED_FACE\(/g)).toHaveLength(6);
});

test("E57A refines a picked trimmed spline without moving the panel and delivers its new parametrization", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E57A 裁剪覆盖件的精确细化");
  const net = await command(page, "surface_control_net", async () => {
    await page.getByText("控制网 U3", { exact: true }).click();
    await fill(page, "控制点 3-3 Z mm", 5);
    await page.getByText("控制网 U4", { exact: true }).click();
    await fill(page, "控制点 4-4 Z mm", 7);
  });
  const trimmed = await command(page, "surface_trim", async () => {
    await option(page, "源曲面", net);
    await fill(page, "分割偏移 mm", 11);
  });
  const original = await save(page, id, 1);
  expect(original.measurements.surface_area).toBeGreaterThan(570);
  const refined = await command(page, "surface_reparameterize", async () => {
    await button(page, "拾取源曲面").click();
    await button(page, "俯视").click();
    const view = label(page, "曲面选取三维视口");
    await expect(view).toHaveAttribute("aria-busy", "false");
    const { width, height } = (await view.boundingBox())!;
    await view.click({ position: { x: width / 2, y: height / 2 } });
    await expect(label(page, "面内点 X mm")).toBeVisible();
    await page.getByRole("checkbox", { name: "指定 U 次数" }).check();
    await page.getByRole("checkbox", { name: "指定 V 次数" }).check();
    await fill(page, "U 目标次数", 5);
    await fill(page, "V 目标次数", 4);
    await fill(page, "U 节点 1 比例", 0.25);
    await button(page, "添加 U 节点").click();
    await fill(page, "U 节点 2 比例", 0.74);
    await page.getByRole("checkbox", { name: "设置 UV 参数范围" }).check();
    for (const [name, value] of [["U 下界", -2], ["U 上界", 3], ["V 下界", 4], ["V 上界", 8]] as const) {
      await fill(page, name, value);
    }
  });
  const saved = await save(page, id, 2);
  expect(saved.document.features.find((feature: { id: string }) => feature.id === refined)).toMatchObject({
    kind: "surface_reparameterize", surface: trimmed, point: expect.any(Array), u_degree: 5, v_degree: 4,
    u_knots: [0.25, 0.74], bounds: [-2, 3, 4, 8],
  });
  close(saved.measurements.surface_area, original.measurements.surface_area, 1e-4);
  close(saved.measurements.minimum[0], 11, 1e-5);
  expect(saved.measurements.solid_count).toBe(0);
  await option(page, "导出格式", "step");
  await button(page, "导出当前修订 STEP").click();
  const pending = page.waitForEvent("download");
  await page.getByRole("region", { name: "导出任务" }).getByRole("listitem").filter({ hasText: "修订 2 · STEP" })
    .getByRole("button", { name: "下载", exact: true }).click();
  const step = (await readFile((await (await pending).path())!)).toString();
  expect(step).toMatch(/B_SPLINE_SURFACE_WITH_KNOTS\('',\s*5,\s*4,/);
  expect(step).toContain("ADVANCED_FACE");
});

test("E57B locally matches a trimmed panel, rejects excess deviation and checks both G3 joins", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E57B 覆盖件局部匹配");
  const fixed = await extrude(page, await curve(page, [[-20, 0, 0], [0, 0, 0]]), "Y", 25);
  const floating = await extrude(page, await curve(page, [[-1, 0, 0.2], [29, 0, 0.2]]), "Y", 25);
  const trimmed = await command(page, "surface_trim", async () => {
    await option(page, "源曲面", floating);
    await fill(page, "分割偏移 mm", 0);
  });
  await save(page, id, 1);
  const matched = await command(page, "surface_match", async () => {
    await option(page, "固定边来源", fixed);
    await option(page, "待匹配边来源", trimmed);
    await option(page, "固定边定位", "x_max");
    await option(page, "待匹配边定位", "x_min");
    await option(page, "固定边连续性", "g3");
    await option(page, "待匹配边连续性", "g3");
    await fill(page, "匹配带切割偏移 mm", 7);
    await fill(page, "匹配带最大允许偏差 mm", 0.19);
  });
  await rejectedSave(page, /最大采样偏差/);
  expect((await revision(page.request, id, 1)).document.outputs).toContain(trimmed);
  await edit(page, matched, async () => { await fill(page, "匹配带最大允许偏差 mm", 0.3); });
  const saved = await save(page, id, 2);
  expect(saved.document.outputs).toEqual(expect.arrayContaining([fixed, matched]));
  expect(saved.document.outputs).not.toContain(trimmed);
  close(saved.measurements.maximum[2], 0.2, 1e-5);
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await page.getByRole("checkbox", { name: "检查 G3 曲率变化率" }).check();
  await fill(page, "曲率变化率差容差 1/mm²", 0.000001);
  await option(page, "第一曲面", matched);
  await option(page, "第二曲面", fixed);
  async function measure() {
    const response = page.waitForResponse(item => item.request().method() === "POST" && item.url().endsWith("/surface-continuity"));
    await button(page, "测量曲面连续性").click();
    const report = await (await response).json();
    expect(report.status).toBe("g3");
    expect(report.maximum_curvature_gradient_difference_per_mm2).toBeLessThan(1e-6);
  }
  await measure();
  await page.getByRole("checkbox", { name: "检查壳内接缝与开边" }).check();
  await measure();
});

test("E57C resolves a selected shared vertex and builds a tangent three-face corner", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E57C 三向角点");
  const right = await extrude(page, await curve(page, [[20, 0, 0], [20, 25, 0]]), "Z", 30);
  const rear = await extrude(page, await curve(page, [[20, 25, 0], [0, 25, 0]]), "Z", 30);
  const top = await extrude(page, await curve(page, [[0, 0, 30], [20, 0, 30]]), "Y", 25);
  const shell = await command(page, "surface_join", async () => {
    await option(page, "曲面 1", right);
    await option(page, "曲面 2", rear);
    await button(page, "添加曲面").click();
    await option(page, "曲面 3", top);
  });
  await save(page, id, 1);
  const rounded = await command(page, "surface_corner", async () => {
    await button(page, "拾取共用角点").click();
    await button(page, "俯视").click();
    const view = label(page, "曲面选取三维视口");
    await expect(view).toHaveAttribute("aria-busy", "false");
    const { width, height } = (await view.boundingBox())!;
    const tangent = Math.tan(19 * Math.PI / 180);
    const distance = Math.hypot(20, 25, 30) / 2 / Math.sin(Math.atan(tangent * Math.min(1, width / height))) * 1.15;
    const scale = height / (2 * tangent * (distance - 15));
    const selected = page.waitForResponse(item => item.url().endsWith("/selection/vertex"), { timeout: 12_000 });
    await view.click({ position: { x: width / 2 + 9.9 * scale, y: height / 2 - 12.4 * scale } });
    expect(await (await selected).json()).toMatchObject({ kind: "vertex", source: shell, coordinates: [20, 25, 30] });
    await fill(page, "三面角半径 mm", 2);
  });
  const saved = await save(page, id, 2);
  expect(saved.document.features.at(-1)).toMatchObject({ kind: "surface_corner", surface: shell, point: [20, 25, 30], radius: 2 });
  const delivered = (await download(page, "step", 2)).toString();
  expect(delivered).toMatch(/SPHERICAL_SURFACE\('',#[0-9]+,2\.\)/);
  await button(page, "模型检查").click();
  await page.getByText("曲面连续性", { exact: true }).click();
  await option(page, "第一曲面", rounded);
  await page.getByRole("checkbox", { name: "检查壳内接缝与开边" }).check();
  const response = page.waitForResponse(item => item.request().method() === "POST" && item.url().endsWith("/surface-continuity"));
  await button(page, "测量曲面连续性").click();
  const report = await (await response).json();
  expect(report.status).toBe("g1");
  expect(report.maximum_normal_angle_deg).toBeLessThan(0.00001);
});

test("E64A builds a zoned cylindrical laminate and updates flat plies and boundary checks with its support", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E64A 圆柱覆层");
  const profile = await curve(page, [[20, 0, 0], [20, 0, 30]]);
  const support = await command(page, "surface_revolve", async () => {
    await option(page, "截面曲线", profile);
    await fill(page, "旋转角 °", 90);
  });
  const laminate = await command(page, "composite_laminate", async () => {
    await option(page, "铺层支撑面", support);
    await fill(page, "铺层区 1 U 上界", 0.5);
    await button(page, "给铺层区 1添加一层").click();
    await fill(page, "铺层区 1 第 2 层 铺设角 °", 45);
    await button(page, "添加铺层区").click();
    await fill(page, "铺层区 2 第 1 层 铺设角 °", 12);
    await fill(page, "跨区厚度变化限值 mm", 0.3);
  });
  const first = await save(page, id, 1);
  const original = first.measurements.laminates[laminate];
  expect(first.measurements.solid_count).toBe(3);
  close(original.zones[0].plies[0].width_mm, 20.125 * Math.PI / 4);
  const massAt = (radius: number) => Math.PI / 8 * 30 * ((radius + 0.5)**2 + (radius + 0.25)**2 - 2 * radius**2) * 1550e-9;
  close(original.mass_kg, massAt(20), 1e-9);
  expect(original.transitions[0]).toMatchObject({ angle_step_deg: 12, thickness_step_mm: 0.25, within_limits: false });
  await expect(page.getByRole("region", { name: "复材铺层结果" })).toContainText("跨区超限");
  await button(page, "定位铺层分区边界").click();
  await expect(page.locator(".viewport-marks")).toContainText("zone1 / zone2");
  await edit(page, profile, async () => {
    await fill(page, "点 1 X mm", 25);
    await fill(page, "点 2 X mm", 25);
  });
  await edit(page, laminate, async () => { await fill(page, "铺层区 2 第 1 层 铺设角 °", 2); });
  const revised = await save(page, id, 2);
  const report = revised.measurements.laminates[laminate];
  close(report.zones[0].plies[0].width_mm, 25.125 * Math.PI / 4);
  close(report.mass_kg, massAt(25), 1e-9);
  expect(report.transitions[0]).toMatchObject({ angle_step_deg: 2, thickness_step_mm: 0.25, within_limits: true });
  expect((await revision(page.request, id, 1)).measurements.laminates[laminate]).toEqual(original);
  const request = page.waitForEvent("download");
  await button(page, "下载铺层展开 DXF").click();
  const download = await request;
  expect(download.suggestedFilename()).toContain("-r2-plies.dxf");
  const bytes = (await readFile((await download.path())!)).toString();
  expect(bytes).toContain("PLY_CUT");
  expect(bytes).toContain("FIBER");
  expect(bytes).toContain("CFRP");
});

test("E64B builds staggered ply drops and updates their exact developed patterns with radius", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E64B 弧面错位减层");
  const profile = await curve(page, [[20, 0, 0], [20, 0, 30]]);
  const support = await command(page, "surface_revolve", async () => {
    await option(page, "截面曲线", profile);
    await fill(page, "旋转角 °", 90);
  });
  const laminate = await command(page, "composite_laminate", async () => {
    await option(page, "铺层支撑面", support);
    await fill(page, "跨区厚度变化限值 mm", 0.3);
    await fill(page, "同区最小减层间距 mm", 8);
    for (const [layer, end] of [[2, 0.75], [3, 0.5]]) {
      await button(page, "给铺层区 1添加一层").click();
      await page.getByRole("checkbox", { name: `铺层区 1 第 ${layer} 层 局部覆盖`, exact: true }).check();
      await fill(page, `铺层区 1 第 ${layer} 层 覆盖 U 上界`, end);
    }
  });
  const first = await save(page, id, 1);
  const initial = first.measurements.laminates[laminate].zones[0];
  expect(initial.drops).toHaveLength(2);
  const volume = (radius: number) => [1, 0.75, 0.5].reduce((sum, share, index) =>
    sum + (Math.PI / 4) * 30 * share * ((radius + (index + 1) * 0.25) ** 2 - (radius + index * 0.25) ** 2), 0);
  close(first.measurements.volume, volume(20), 1e-6);
  close(first.measurements.laminates[laminate].mass_kg, volume(20) * 1550e-9, 1e-9);
  initial.drops.forEach((drop: { station: number; spacing_mm: number; within_limits: boolean; thickness_step_mm: number }, index: number) => {
    close(drop.station, [0.5, 0.75][index]);
    close(drop.spacing_mm, 20 * Math.PI / 8);
    close(drop.thickness_step_mm, 0.25);
    expect(drop.within_limits).toBe(false);
  });
  const report = page.getByRole("region", { name: "复材铺层结果" });
  await report.getByText("zone1 · 0.75 mm", { exact: true }).click();
  await expect(report.getByText("减层 1 · 超限", { exact: false })).toBeVisible();
  await button(page, "定位减层 1").click();
  await expect(page.locator(".viewport-marks")).toContainText("减层 1");
  await edit(page, profile, async () => {
    await fill(page, "点 1 X mm", 25);
    await fill(page, "点 2 X mm", 25);
  });
  const revised = await save(page, id, 2);
  close(revised.measurements.volume, volume(25), 1e-6);
  const settled = revised.measurements.laminates[laminate].zones[0];
  close(settled.drops[0].spacing_mm, 25 * Math.PI / 8);
  expect(settled.drops.map((drop: { within_limits: boolean }) => drop.within_limits)).toEqual([true, true]);
  await page.locator(".feature-list button").filter({ has: page.getByText(laminate, { exact: true }) }).click();
  const download = page.waitForEvent("download");
  await button(page, "下载铺层展开 DXF").click();
  const dxf = (await readFile((await (await download).path())!)).toString();
  expect(dxf).toContain("UV=0,0.5,0,1");
  expect(dxf).toContain("UV=0,0.75,0,1");
});

test("E36 recovers a surface trim and round-trips delivered IGES and STEP", async ({ page }) => {
  test.setTimeout(210_000);
  await enter(page);
  let id = await part(page, "E36 基准平面剪切");
  let panel = await floor(page);
  await command(page, "surface_trim");
  close((await save(page, id, 1)).measurements.surface_area, 300);

  id = await part(page, "E36 曲面剪切错误恢复");
  panel = await floor(page);
  const blade = await cutter(page);
  await save(page, id, 1);
  const clipped = await command(page, "surface_trim", async () => {
    await option(page, "源曲面", panel);
    await option(page, "分割方式", "surface");
    await option(page, "切割对象", blade);
    await fill(page, "保留点 X mm", 15);
    await fill(page, "保留点 Y mm", 10);
  });
  await rejectedSave(page, /多个候选区域/);
  await edit(page, clipped, async () => { await fill(page, "保留点 X mm", 3); });
  const corrected = await save(page, id, 2);
  expect(corrected.document.features.at(-1).witness).toEqual([3, 10, 0]);
  close(corrected.measurements.surface_area, 300);

  id = await part(page, "E36 缝合并加厚");
  await floor(page);
  const edge = await curve(page, [[30, 0, 0], [50, 0, 0]]);
  await extrude(page, edge, "Y", 20);
  const seam = await command(page, "surface_join");
  close((await save(page, id, 1)).measurements.surface_area, 1000);
  const iges = await download(page, "iges", 1);
  await command(page, "surface_thicken", async () => { await option(page, "源曲面", seam); });
  const solid = (await save(page, id, 2)).measurements;
  close(solid.volume, 3000);
  expect(solid.solid_count).toBe(1);
  const step = await download(page, "step", 2);

  for (const [format, bytes] of [["iges", iges], ["step", step]] as const) {
    id = await part(page, "E36 回读 " + format);
    await label(page, format.toUpperCase() + " 源文件").setInputFiles({
      name: "cover." + (format === "iges" ? "igs" : "step"), mimeType: "application/octet-stream", buffer: bytes,
    });
    const expected = format === "iges" ? [0, 1000] : [1, 3000];
    const result = await save(page, id, 1);
    expect(result.measurements.solid_count).toBe(expected[0]);
    close(format === "iges" ? result.measurements.surface_area : result.measurements.volume, expected[1]);
  }
});

test("E37 locates G1, G0 and separated boundaries on the correct saved revision", async ({ page }) => {
  await enter(page);
  const id = await part(page, "E37 同边、转角和分离");
  const left = await floor(page);
  const rightBorder = await curve(page, [[30, 0, 0], [40, 0, 0], [40, 20, 0], [30, 20, 0]], { closed: true });
  const right = await command(page, "surface_fill");
  await save(page, id, 1);
  await edit(page, rightBorder, async () => {
    await fill(page, "点 2 Z mm", 10 / Math.sqrt(3));
    await fill(page, "点 3 Z mm", 10 / Math.sqrt(3));
  });
  await save(page, id, 2);
  await edit(page, rightBorder, async () => {
    for (const [index, x] of [32, 42, 42, 32].entries()) await fill(page, `点 ${index + 1} X mm`, x);
  });
  await save(page, id, 3);
  await button(page, "模型检查").click();
  for (const [number, status, description] of [
    [1, "g1", "G1 切向连续"], [2, "g0", "G0 位置连续"], [3, "disconnected", "未找到匹配的完整边界"],
  ] as const) {
    await option(page, "检查零件修订", String(number));
    await page.getByText("曲面连续性", { exact: true }).click();
    await option(page, "第一曲面", left);
    await option(page, "第二曲面", right);
    const response = page.waitForResponse(item => item.request().method() === "POST" &&
      item.url().endsWith(`/revisions/${number}/surface-continuity`));
    await button(page, "测量曲面连续性").click();
    const report = await (await response).json();
    expect(report.status).toBe(status);
    close(report.minimum_boundary_distance_mm, number === 3 ? 2 : 0);
    if (number < 3) {
      close(report.maximum_normal_angle_deg, number === 2 ? 30 : 0);
      expect(report.boundaries).toHaveLength(1);
      const points: Point[] = report.boundaries[0].points;
      expect(points.every(point => Math.abs(point[0] - 30) < 1e-6)).toBe(true);
      close(Math.abs(points[0][1] - points.at(-1)![1]), 20);
    }
    await expect(page.getByText(description, { exact: true })).toBeVisible();
    await expect(page.getByLabel("几何差异三维视口", { exact: true })).toBeVisible();
  }
  await reopen(page, id);
  await button(page, "模型检查").click();
  await option(page, "检查零件修订", "2");
  await page.getByText("曲面连续性", { exact: true }).click();
  await expect(page.getByText("G0 位置连续", { exact: true })).toBeVisible();
  const mesh = page.waitForResponse(item => item.url().endsWith("/revisions/2/surface-continuity/mesh"));
  await button(page, "定位接合边").click();
  expect((await mesh).ok()).toBe(true);
});
