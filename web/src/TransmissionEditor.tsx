import type { Point3 } from "./api";
import { VectorFields, type Component } from "./MechanismClosure";

type Gear = {kind:"external_gear"|"internal_gear"; driver:string; component:string; driver_teeth:number; follower_teeth:number; module_mm:number; origin:Point3};
type Rack = {kind:"rack"; driver:string; component:string; driver_teeth:number; module_mm:number; positive_direction:Point3};
type Screw = {kind:"screw"; driver:string; component:string; lead_mm:number};
export type Transmission = Gear | Rack | Screw;

export function newPair(driver:string, component:string, kind:Transmission["kind"]="external_gear"):Transmission {
  if (kind==="screw") return {kind,driver,component,lead_mm:4};
  if (kind==="rack") return {kind,driver,component,driver_teeth:20,module_mm:1,positive_direction:[0,1,0]};
  return {kind,driver,component,driver_teeth:20,follower_teeth:40,module_mm:1,origin:[kind==="external_gear"?30:10,0,0]};
}

export function TransmissionEditor({pairs, components, drivers, reserved, change}: {
  pairs:Transmission[]; components:Component[]; drivers:string[]; reserved:string[]; change:(items:Transmission[])=>void;
}) {
  const used = new Set([...reserved,...pairs.map(p=>p.component)]);
  const next = components.find(c=>!used.has(c.id));
  return <fieldset><legend>传动关系</legend>
    {pairs.map((p,i)=>{
      const update = (value:Transmission) => change(pairs.map((old,k)=>k===i ? value :
        old.driver === p.component && i<k ? {...old,driver:value.component} : old));
      const sources = [...drivers, ...pairs.slice(0,i).filter(x=>x.kind.endsWith("_gear")).map(x=>x.component)];
      const scalar = (label:string, value:number, set:(n:number)=>void, step="any")=><label>{label}<input
        type="number" aria-label={label} step={step} value={value} required onChange={e=>{
          if(Number.isFinite(e.target.valueAsNumber)) set(e.target.valueAsNumber);
        }}/></label>;
      const title="传动副 "+(i+1);
      return <fieldset key={i}><legend>{title}</legend>
        <label>类型<select aria-label={title+" 类型"} value={p.kind}
          onChange={e=>update(newPair(p.driver,p.component,e.target.value as Transmission["kind"]))}>
          <option value="external_gear">外啮合齿轮</option><option value="internal_gear">内啮合齿轮</option>
          <option value="rack">齿轮齿条</option><option value="screw">螺旋副</option></select></label>
        <label>主动组件<select aria-label={title+" 主动组件"} value={p.driver} onChange={e=>update({...p,driver:e.target.value})}>
          {components.filter(c=>sources.includes(c.id)).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label>从动组件<select aria-label={title+" 从动组件"} value={p.component} onChange={e=>update({...p,component:e.target.value})}>
          {components.filter(c=>c.id===p.component || !used.has(c.id)).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        {p.kind==="screw" ? scalar(title+" 每转导程 mm",p.lead_mm,n=>update({...p,lead_mm:n})) :
          <>{scalar(title+" 主动齿数",p.driver_teeth,n=>update({...p,driver_teeth:n}),"1")}
            {scalar(title+" 模数 mm",p.module_mm,n=>update({...p,module_mm:n}))}
            {p.kind==="rack" ? <VectorFields title={title+" 正行程方向"} value={p.positive_direction} change={positive_direction=>update({...p,positive_direction})}/> :
              <>{scalar(title+" 从动齿数",p.follower_teeth,n=>update({...p,follower_teeth:n}),"1")}
                <VectorFields title={title+" 从动轴原点"} value={p.origin} unit=" mm" change={origin=>update({...p,origin})}/></>}
          </>}
        {i>0 && i===pairs.length-1 && <button type="button" onClick={()=>change(pairs.slice(0,-1))}>移除末级传动</button>}
      </fieldset>;
    })}
    <button type="button" disabled={!next || pairs.length>=12} onClick={()=>{
      if(next) change([...pairs,newPair(pairs.filter(p=>p.kind.endsWith("_gear")).at(-1)?.component ?? drivers[0],next.id)]);
    }}>添加从动组件</button>
  </fieldset>;
}
