import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { button, designTurns, enter, newPart, requireTestDeployment, revision, save } from "./support";

const label = (page:Page, name:string) => page.getByLabel(name, {exact:true});

type Bounds = { minimum:number[]; maximum:number[]; size:number[] };

async function pickCrown(page:Page, name:string, bounds:Bounds) {
  const canvas = label(page,name);
  await expect(canvas).toHaveAttribute("aria-busy","false");
  await button(page,"俯视").click();
  const {width,height} = (await canvas.boundingBox())!;
  const tan = Math.tan(19*Math.PI/180);
  const center = bounds.minimum.map((v,i)=>(v+bounds.maximum[i])/2);
  const camera = Math.hypot(...bounds.size)*.5 / Math.sin(Math.atan(tan*Math.min(1,width/height)))*1.15;
  const pixels = height / (2*tan*(camera - (3-center[2])));
  await canvas.click({position:{x:width/2-center[0]*pixels, y:height/2-(-5-center[1])*pixels}});
}

test("E80C selects one control edge in 3D, sculpts a three-ended handle and restores its original cage", async ({page,request})=>{
  test.setTimeout(180_000);
  await enter(page);
  const id=await newPart(page,"E80 三叉手柄 "+randomUUID().slice(0,8));
  await button(page,"零件").click();
  await button(page,"更多特征").click();
  await label(page,"特征类型").selectOption("branched_cage");
  await button(page,"应用特征").click();
  const first=await save(page,id,1);
  const key=first.document.outputs[0];
  const ports=first.measurements.branched_cages[key].interfaces;
  expect(Object.keys(ports).sort()).toEqual(["left","right","stem"]);
  for (const port of Object.values(ports) as {area_mm2:number}[]) expect(port.area_mm2).toBeCloseTo(60,5);
  await label(page,"显示三维分支控制笼").check();
  await pickCrown(page,"CAD 三维视口",first.measurements);
  await expect(label(page,"待引用控制棱").locator("option:checked")).toHaveText("5–13");
  await button(page,"编辑特征").click();
  await expect(label(page,"控制棱")).toHaveValue("5-13");
  await label(page,"折痕类型").selectOption("hard");
  await button(page,"应用特征").click();
  const second=await save(page,id,2);
  expect(second.document.features.at(-1).crease_edges).toEqual([[5,13]]);
  expect(second.measurements.branched_cages[key].crease_angle_deg["5-13"]).toBeGreaterThan(1);
  await button(page,"编辑特征").click();
  await label(page,"控制棱").selectOption("5-13");
  await label(page,"折痕类型").selectOption("semi");
  await label(page,"半锐折痕级数").fill("1.5");
  await label(page,"笼顶点").selectOption("0");
  await expect(label(page,"顶点 Z mm")).toBeDisabled();
  await label(page,"笼顶点").selectOption("5");
  await label(page,"顶点 Z mm").fill("4");
  await button(page,"应用特征").click();
  const third=await save(page,id,3);
  const changed=third.document.features.at(-1);
  expect(changed.semi_sharp_edges).toEqual([{edge:[5,13],sharpness:1.5}]);
  expect(changed.crease_edges).toEqual([]);
  expect(changed.vertices[5]).toEqual([-5,-5,4]);
  expect(third.measurements.branched_cages[key].interfaces).toEqual(ports);
  expect(third.measurements.branched_cages[key].max_smooth_angle_deg).toBeLessThan(.001);
  const response=await request.get(`/api/projects/${id}/revisions/3/export/step`,{headers:{Authorization:"Bearer "+requireTestDeployment()}});
  expect(response.ok()).toBe(true);
  expect(await response.text()).toContain("CLOSED_SHELL");
  const restoring=page.waitForResponse(r=>r.url().endsWith("/revisions/1/restore"));
  await page.locator(".revision-list li").filter({hasText:"修订 1"}).getByRole("button",{name:"恢复"}).click();
  const restored=await (await restoring).json();
  expect(restored.document).toEqual(first.document);
  expect(restored.measurements.volume).toBeCloseTo(first.measurements.volume,5);
  await page.locator(".feature-list").getByText(key,{exact:true}).click();
  await button(page,"编辑特征").click();
  await label(page,"起始笼面").selectOption("12");
  await label(page,"向外挤出 mm").fill("16");
  await label(page,"新端口名称（可选）").fill("rear");
  await button(page,"从笼面挤出分支").click();
  await expect(page.getByText("固定接口 left / stem / right / rear",{exact:true})).toBeVisible();
  await button(page,"应用特征").click();
  const fourth=await save(page,id,5);
  const cage=fourth.measurements.branched_cages[key];
  expect(cage.cage_quads).toBe(22);
  expect(cage.interfaces.rear.center_mm[1]).toBeCloseTo(21,5);
  expect(cage.interfaces.rear.area_mm2).toBeCloseTo(60,5);
  expect(fourth.document.features.at(-1).vertices.slice(0,20)).toEqual(first.document.features.at(-1).vertices);
  async function reference(number:number,vertices=[21,20]) {
    return request.post("/api/design/threads/references/preview",{headers:{Authorization:"Bearer "+requireTestDeployment()},
      data:{project_id:id,references:[{kind:"part",project_id:id,revision:number,
        selections:[{kind:"cage_edge",source:key,vertices}]}]}});
  }
  expect((await reference(1)).status()).toBe(409);
  expect((await reference(5,[0,19])).status()).toBe(422);
  const resolved=await reference(5);
  expect(resolved.ok()).toBe(true);
  expect((await resolved.json())[0].selections[0]).toMatchObject({kind:"cage_edge",source:key,vertices:[20,21],point_mm:[-5,21,0]});
  await label(page,"显示三维分支控制笼").check();
  await pickCrown(page,"CAD 三维视口",fourth.measurements);
  await button(page,"设计对话").click();
  await expect(button(page,"移除 控制棱 "+key+" 5–13")).toBeVisible();
});

test("E80D real conversation creates a branched handle and remembers the selected control edge across revisions",async({page,request})=>{
  test.skip(process.env.VIBE_E2E_REAL_MODEL!=="1","Requires the isolated real model service");
  test.setTimeout(360_000);
  await enter(page);
  const id=await newPart(page,"E80 对话手柄 "+randomUUID().slice(0,8));
  await button(page,"设计对话").click();
  async function send(prompt:string,n:number) {
    await label(page,"校验通过后直接保存").check();
    await label(page,"设计要求").fill(prompt);
    await button(page,"发送").click();
    await expect(designTurns(page).last()).toContainText("已保存 · 修订 "+n,{timeout:140_000});
    return revision(request,id,n);
  }
  const first=await send("在当前空零件内做一个三叉手柄，使用分支细分控制笼，左右两端和下方柄端各保留一个固定平接口，每个截面 10 × 6 mm。先让握持区各段光滑。",1);
  const key=first.document.outputs[0];
  expect(first.measurements.branched_cages[key].cage_quads).toBe(18);
  await button(page,"拾取控制棱").click();
  await pickCrown(page,"设计三维视口",first.measurements);
  await expect(button(page,"移除 控制棱 "+key+" 5–13")).toBeVisible();
  const second=await send("只把我选中的这条控制棱改成硬折痕，保留三个接口和其余笼边。",2);
  expect(second.document.features.at(-1).crease_edges).toEqual([[5,13]]);
  expect(second.measurements.branched_cages[key].crease_angle_deg["5-13"]).toBeGreaterThan(1);
  await expect(button(page,"移除 控制棱 "+key+" 5–13")).toHaveCount(0);
  const third=await send("把刚才那一条改成 1.5 级半锐折痕，其他尺寸和顶点都保留。",3);
  expect(third.document.features.at(-1)).toEqual({...first.document.features.at(-1),
    semi_sharp_edges:[{edge:[5,13],sharpness:1.5}]});
  expect(third.measurements.branched_cages[key].interfaces).toEqual(first.measurements.branched_cages[key].interfaces);
  expect(third.measurements.volume).toBeGreaterThan(second.measurements.volume);
  expect(third.measurements.volume).toBeLessThan(first.measurements.volume);
  expect((await revision(request,id,1)).document).toEqual(first.document);
  await expect(designTurns(page)).toHaveCount(3);
  const fourth=await send("再从手柄后方正 Y 方向的中央侧面向外挤出 16 mm，形成第四个分支。把新平接口命名为 rear。保留刚才的半锐折痕。",4);
  expect(fourth.document.features.at(-1).semi_sharp_edges).toEqual([{edge:[5,13],sharpness:1.5}]);
  const ports=fourth.measurements.branched_cages[key].interfaces;
  expect(Object.keys(ports).sort()).toEqual(["left","rear","right","stem"]);
  expect(ports.rear.center_mm[1]).toBeCloseTo(21,5);
  expect(ports.rear.area_mm2).toBeCloseTo(60,5);
});
