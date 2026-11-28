import type { Point3 } from "./api";
import { Vector3 } from "three";

type XY = [number, number];
type Pin = {id:string;center:XY;diameter_mm:number};
type Circuit = {id:string;half:"core"|"cavity";diameter_mm:number;points:Point3[]};
type Feed = {inlet_xy:XY;gate_xy:XY;sprue_diameter_mm:number;runner_diameter_mm:number;gate_diameter_mm:number};
export type MoldEquipment = {series:string;custom_size_mm?:XY|null;plate_mm:number;guide_diameter_mm:number;
  running_clearance_mm:number;eject_stroke_mm:number;minimum_web_mm:number;ejectors:Pin[];circuits:Circuit[];feed?:Feed|null};
type Bounds = [Point3,Point3];
const sizes = {"M80-63":[80,63],"M100-80":[100,80],"M125-100":[125,100]} as const;
const axes = ["X","Y","Z"];

export function toolingBounds(minimum:Point3, size:Point3, margin:number, direction:Point3): Bounds | undefined {
  const z=new Vector3(...direction).normalize();
  if (!z.lengthSq() || !Number.isFinite(margin)) return;
  const x=Math.abs(z.x)<.99 ? new Vector3(1,0,0) : new Vector3(0,1,0);
  x.addScaledVector(z,-x.dot(z)).normalize();
  const basis=[x,z.clone().cross(x),z];
  const low:Point3=[Infinity,Infinity,Infinity], high:Point3=[-Infinity,-Infinity,-Infinity];
  for(let corner=0;corner<8;corner++) {
    const coordinates=minimum.map((value,i)=>value+((corner>>i)&1 ? size[i] : 0)) as Point3;
    const p=new Vector3(...coordinates);
    basis.forEach((axis,i)=>{low[i]=Math.min(low[i],p.dot(axis)-margin);high[i]=Math.max(high[i],p.dot(axis)+margin);});
  }
  return [low,high];
}

function numberField(name:string, value:number, update:(n:number)=>void, positive=false) {
  return <label key={name}>{name}<input type="number" step="any" required min={positive ? 0.000001 : undefined}
    value={Number.isFinite(value) ? value : ""} onChange={event=>update(event.target.valueAsNumber)}/></label>;
}
function coordinates<T extends XY|Point3>(name:string, point:T, update:(p:T)=>void) {
  return <div className="feature-grid">{point.map((value,i)=>numberField(name+" "+axes[i]+" mm",value,n=>{
    const next = [...point] as T; next[i]=n; update(next);
  }))}</div>;
}
function fresh(items:{id:string}[], prefix:string) {
  let next = 1;
  while(items.some(item=>item.id===prefix+next)) next++;
  return prefix+next;
}
function replace<T>(items:T[], index:number, value:T) {
  return items.map((old,i)=>i===index ? value : old);
}
function partId(name:string, value:string, update:(v:string)=>void) {
  return <label>{name}<input required value={value} onChange={event=>update(event.target.value)}/></label>;
}

export function MoldEquipmentEditor({equipment, bounds, change}:{
  equipment?:MoldEquipment;bounds?:Bounds;change:(equipment?:MoldEquipment)=>void;
}) {
  const [low,high]=bounds ?? [[-20,-15,-4],[20,15,16]];
  const middle:XY=[(low[0]+high[0])/2,(low[1]+high[1])/2];
  const width=high[0]-low[0],depth=high[1]-low[1];
  const names=equipment ? [...equipment.ejectors,...equipment.circuits] : [];
  const toggle=<label className="feature-check"><input type="checkbox" checked={!!equipment} onChange={event=>{
    if(!event.target.checked) { change(); return; }
    const series=Object.entries(sizes).find(([,size])=>size[0]>=width && size[1]>=depth)?.[0] ?? "custom";
    change({series,...(series==="custom"?{custom_size_mm:[Math.ceil(width)+10,Math.ceil(depth)+10] as XY}:{}),
      plate_mm:6,guide_diameter_mm:3,running_clearance_mm:.05,eject_stroke_mm:6,minimum_web_mm:1,
      ejectors:[{id:"e1",center:middle,diameter_mm:2}],circuits:[]});
  }}/>配置双板模架</label>;
  if(!equipment) return toggle;
  const update=(patch:Partial<MoldEquipment>)=>change({...equipment,...patch});
  return <fieldset><legend>模架与孔系</legend>{toggle}
    <p>坐标以开模方向为局部 Z，单位 mm。固定凸模，凹模打开后顶针沿正 Z 顶出。</p>
    {bounds && <p>毛坯范围 {axes.map((axis,i)=>axis+" "+Number(low[i].toFixed(3))+" 至 "+Number(high[i].toFixed(3))).join("，")}</p>}
    <label>模架规格<select value={equipment.series} onChange={event=>update({series:event.target.value,
      custom_size_mm:event.target.value==="custom"?[Math.ceil(width)+10,Math.ceil(depth)+10]:undefined})}>
      {Object.entries(sizes).map(([key,s])=><option key={key} value={key}>{key} · {s.join(" × ")} mm</option>)}
      <option value="custom">自定义夹板尺寸</option></select></label>
    {equipment.custom_size_mm && coordinates("自定义夹板",equipment.custom_size_mm,custom_size_mm=>update({custom_size_mm}))}
    <div className="feature-grid">{([["plate_mm","夹板厚度 mm"],["guide_diameter_mm","导柱直径 mm"],
      ["running_clearance_mm","径向配合间隙 mm"],["eject_stroke_mm","顶针行程 mm"],["minimum_web_mm","最小钢壁 mm"]] as const)
      .map(([key,name])=>numberField(name,equipment[key],n=>update({[key]:n}),true))}</div>
    {equipment.ejectors.map((pin,index)=>{
      const title="顶针 "+(index+1);
      const edit=(patch:Partial<Pin>)=>update({ejectors:replace(equipment.ejectors,index,{...pin,...patch})});
      return <fieldset key={index}><legend>{title}</legend>
        {partId(title+" 件号",pin.id,id=>edit({id}))}
        {coordinates(title+" 中心",pin.center,center=>edit({center}))}
        {numberField(title+" 直径 mm",pin.diameter_mm,diameter_mm=>edit({diameter_mm}),true)}
        <button type="button" disabled={equipment.ejectors.length===1} onClick={()=>update({ejectors:equipment.ejectors.filter((_,i)=>i!==index)})}>移除{title}</button>
      </fieldset>;
    })}
    <button type="button" disabled={equipment.ejectors.length>=16} onClick={()=>update({
      ejectors:[...equipment.ejectors,{id:fresh(names,"e"),center:[middle[0]+width/6,middle[1]],diameter_mm:2}]})}>添加顶针</button>
    {equipment.circuits.map((circuit,index)=>{
      const title="水路 "+(index+1);
      const edit=(patch:Partial<Circuit>)=>update({circuits:replace(equipment.circuits,index,{...circuit,...patch})});
      const points=circuit.points;
      return <fieldset key={index}><legend>{title}</legend>{partId(title+" 编号",circuit.id,id=>edit({id}))}
        <label>{title} 模仁<select value={circuit.half} onChange={event=>edit({half:event.target.value as Circuit["half"]})}>
          <option value="core">凸模</option><option value="cavity">凹模</option></select></label>
        {numberField(title+" 孔径 mm",circuit.diameter_mm,diameter_mm=>edit({diameter_mm}),true)}
        <p>首末站点为毛坯外表面的进出口。</p>
        {points.map((point,i)=><div key={i}>{coordinates(title+" 站点 "+(i+1),point,p=>edit({points:replace(points,i,p)}))}
          {i>0 && i<points.length-1 && <button type="button" onClick={()=>edit({points:points.filter((_,j)=>i!==j)})}>移除站点 {i+1}</button>}</div>)}
        <button type="button" disabled={points.length>=12} onClick={()=>{
          const end=points.at(-1)!, before=points.at(-2)!;
          const midpoint=before.map((n,i)=>(n+end[i])/2) as Point3;
          edit({points:[...points.slice(0,-1),midpoint,end]});
        }}>插入水路站点</button>
        <button type="button" onClick={()=>update({circuits:equipment.circuits.filter((_,i)=>i!==index)})}>移除{title}</button>
      </fieldset>;
    })}
    <button type="button" disabled={equipment.circuits.length>=8} onClick={()=>{
      const y=middle[1]-depth/4,z=low[2]+(high[2]-low[2])/8;
      update({circuits:[...equipment.circuits,{id:fresh(names,"c"),half:"core",diameter_mm:3,points:[[low[0],y,z],[high[0],y,z]]}]});
    }}>添加冷却水路</button>
    <label className="feature-check"><input type="checkbox" checked={!!equipment.feed} onChange={event=>update({
      feed:event.target.checked?{inlet_xy:[middle[0]-width/6,middle[1]],gate_xy:middle,sprue_diameter_mm:5,runner_diameter_mm:3,gate_diameter_mm:1.5}:undefined
    })}/>配置浇注通路</label>
    {equipment.feed && <fieldset><legend>主浇道、流道与浇口</legend>
      {coordinates("主浇道入口",equipment.feed.inlet_xy,inlet_xy=>update({feed:{...equipment.feed!,inlet_xy}}))}
      {coordinates("浇口位置",equipment.feed.gate_xy,gate_xy=>update({feed:{...equipment.feed!,gate_xy}}))}
      <div className="feature-grid">{([["sprue_diameter_mm","主浇道直径 mm"],["runner_diameter_mm","流道直径 mm"],["gate_diameter_mm","浇口直径 mm"]] as const)
        .map(([key,label])=>numberField(label,equipment.feed![key],n=>update({feed:{...equipment.feed!,[key]:n}}),true))}</div>
    </fieldset>}
  </fieldset>;
}
