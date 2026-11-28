import { useState } from "react";
import type { Api, Point3 } from "./api";
import { VectorFields, type Component } from "./MechanismClosure";

type Motion = {kind:"translate"; by:Point3} | {kind:"rotate"; axis:Point3; origin:Point3; degrees:number};
type ComponentMove = {component:string; motion:Motion};
type Step = Motion | {kind:"coordinated"; moves:ComponentMove[]};
export type ServicePath = {id:string; name:string; moving:string; obstacles:string[]; steps:Step[]};
type Check = {obstacle:string; components?:string[]; status:"clearance"|"contact"|"interference"|"indeterminate"; gap_mm:number; overlap_mm3:number; points:Point3[]};
export type ServiceReport = {status:Check["status"]; swept_volume_mm3:number; minimum_gap_mm:number;
  gap_lower_bound_mm?:number; first_impact?:{step:number; components:string[]; fraction:[number,number]; position_mm:Point3; unresolved_competitors:unknown[]} | null;
  interfering_steps:number[]; segments:{step:number; kind:Step["kind"]; volume_mm3:number; checks:Check[]}[]};
const status = {clearance:"全程可通行",contact:"存在接触",interference:"存在干涉",indeterminate:"存在尚未排除接触的时段"};
const stepNames = {translate:"平移",rotate:"旋转",coordinated:"同步动作"};
const number = new Intl.NumberFormat("zh-CN",{maximumFractionDigits:4});

export function ServicePathReport({report}: {report:ServiceReport}) {
  return <section aria-label="拆装轨迹检查结果">
    <p>{status[report.status]} · 扫掠体积 {number.format(report.swept_volume_mm3)} mm³ · {report.gap_lower_bound_mm === undefined ? "最小间隙" : "已测姿态最小间隙"} {number.format(report.minimum_gap_mm)} mm</p>
    {report.gap_lower_bound_mm !== undefined && <p>全程间隙下界 {number.format(report.gap_lower_bound_mm)} mm</p>}
    {report.first_impact && <p>首次检出干涉 · 第 {report.first_impact.step} 段 · {report.first_impact.components.join(" / ")} ·
      段内进度 {report.first_impact.fraction.map(t=>number.format(t*100)+"%").join(" 至 ")}
      {report.first_impact.unresolved_competitors.length > 0 && " · 较早时段还有待确定的组件对"}</p>}
    {report.segments.map(s=><div key={s.step}><strong>第 {s.step} 段 · {stepNames[s.kind]}</strong>
      {s.checks.map(c=><p key={c.components?.join("/") ?? c.obstacle}>{report.gap_lower_bound_mm === undefined ? c.obstacle : c.components?.join(" / ")} · {c.status==="interference" ?
        "干涉 "+number.format(c.overlap_mm3)+" mm³" : c.status==="indeterminate" ? "间隙待确认" : c.status==="contact"?"接触":"间隙 "+number.format(c.gap_mm)+" mm"}
        {c.status!=="clearance" && c.points[0] && " · 位置 "+c.points[0].map(n=>number.format(n)).join(", ")+" mm"}</p>)}
    </div>)}
  </section>;
}

function MotionFields({title, motion, change}: {title:string; motion:Motion; change:(value:Motion)=>void}) {
  if (motion.kind === "translate") return <VectorFields title={title+"位移"} unit=" mm" value={motion.by} change={by=>change({...motion,by})}/>;
  return <><VectorFields title={title+"转轴"} value={motion.axis} change={axis=>change({...motion,axis})}/>
    <VectorFields title={title+"轴心"} unit=" mm" value={motion.origin} change={origin=>change({...motion,origin})}/>
    <label>转角 °<input aria-label={title+"转角 °"} type="number" step="any" value={motion.degrees}
      onChange={e=>change({...motion,degrees:e.target.valueAsNumber || 0})}/></label></>;
}

function GroupFields({title, moves, watched, change}: {title:string; moves:ComponentMove[]; watched:Component[]; change:(list:ComponentMove[])=>void}) {
  const available = watched.filter(c => !moves.some(m => m.component === c.id));
  const update = (i:number, patch:Partial<ComponentMove>) => change(moves.map((m,j)=>j === i ? {...m,...patch} : m));
  return <>{moves.map((m,i) => <fieldset key={i}><legend>同步组件 {i+1}</legend>
    <label>组件<select aria-label={title+"组件 "+(i+1)} value={m.component} onChange={e=>update(i,{component:e.target.value})}>
      {watched.filter(c=>c.id === m.component || available.includes(c)).map(c=><option key={c.id} value={c.id}>{c.name} · {c.id}</option>)}</select></label>
    <label>动作<select aria-label={title+"动作 "+(i+1)} value={m.motion.kind}
      onChange={e=>update(i,{motion:e.target.value === "rotate" ? {kind:"rotate",origin:[0,0,0],axis:[0,0,1],degrees:45} : {kind:"translate",by:[10,0,0]}})}>
      <option value="translate">平移</option><option value="rotate">旋转</option></select></label>
    <MotionFields title={title+" "+m.component+" "} motion={m.motion} change={motion=>update(i,{motion})}/>
    {moves.length>1 && <button type="button" onClick={()=>change(moves.filter((_,j)=>j!==i))}>移除同步组件 {m.component}</button>}
  </fieldset>)}<button type="button" disabled={!available.length || moves.length>=8}
    onClick={()=>change([...moves,{component:available[0].id,motion:{kind:"translate",by:[10,0,0]}}])}>添加同步组件</button></>;
}

export function ServicePathPanel({api,endpoint,components,paths,reports,editable,save,remove,show}: {
  api:Api;endpoint:string; components:Component[];paths:ServicePath[];reports?:Record<string,ServiceReport>;editable:boolean;
  save:(path:ServicePath)=>void;remove:(id:string)=>void;show:(mesh:ArrayBuffer|null,points:Point3[])=>void;
}) {
  const fresh = ():ServicePath=>({id:"path-"+crypto.randomUUID(),name:"",moving:components[0].id,
    obstacles:[components[1].id],steps:[{kind:"translate",by:[10,0,0]}]});
  const [path,setPath] = useState<ServicePath>(()=>paths.at(-1) ?? fresh());
  const stored = paths.find(p=>p.id===path.id);
  const [report,setReport] = useState<ServiceReport|undefined>(()=>reports?.[path.id]);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const saved = stored===path;
  const participating = new Set(path.steps.flatMap(s=>s.kind === "coordinated" ? s.moves.map(m=>m.component) : []));
  const watched = components.filter(c=>c.id === path.moving || path.obstacles.includes(c.id));
  const files = endpoint+"/service-paths/"+path.id+"/export/";
  function update(patch:Partial<ServicePath>) {
    setPath({...path,...patch});setReport(undefined);setError("");show(null,[]);
  }
  function step(i:number,value:Step) {update({steps:path.steps.map((s,j)=>i===j ? value : s)});}
  async function run(action:()=>Promise<void>) {
    setBusy(true);setError("");
    try {await action();} catch(e){setError(e instanceof Error ? e.message : String(e));}
    finally {setBusy(false);}
  }
  return <details className="inspection-card"><summary>拆装轨迹与扫掠体</summary>
    <fieldset className="inspection-form" disabled={busy}>
      <label>已保存轨迹<select aria-label="已保存拆装轨迹" value={stored?.id ?? ""} onChange={e=>{
        const next=paths.find(p=>p.id===e.target.value) ?? fresh();
        setPath(next);setReport(reports?.[next.id]);setError("");show(null,[]);
      }}><option value="">新轨迹</option>{paths.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <fieldset disabled={!editable}><label>轨迹名称<input aria-label="拆装轨迹名称" value={path.name} maxLength={120}
        onChange={e=>update({name:e.target.value})}/></label>
        <label>运动件<select aria-label="拆装运动件" value={path.moving} onChange={e=>{
          const moving=e.target.value;
          const others = participating.has(path.moving) ? [...path.obstacles,path.moving] : path.obstacles;
          update({moving,obstacles:others.filter(id=>id!==moving)});
        }}>{components.map(c=><option key={c.id} value={c.id}>{c.name} · {c.id}</option>)}</select></label>
        <fieldset><legend>障碍件</legend>{components.filter(c=>c.id!==path.moving).map(c=><label key={c.id}>
          <input type="checkbox" aria-label={"障碍件 "+c.id} checked={path.obstacles.includes(c.id)} disabled={participating.has(c.id)}
            onChange={e=>update({obstacles:e.target.checked ? [...path.obstacles,c.id] : path.obstacles.filter(id=>id!==c.id)})}/>{c.name} · {c.id}</label>)}</fieldset>
        {path.steps.map((s,i)=><fieldset key={i}><legend>第 {i+1} 段 · {stepNames[s.kind]}</legend>
          {s.kind==="coordinated" ? <GroupFields title={"第 "+(i+1)+" 段"} moves={s.moves} watched={watched} change={moves=>step(i,{...s,moves})}/> :
            <MotionFields title={"第 "+(i+1)+" 段"} motion={s} change={value=>step(i,value)}/>}
          {i>0 && <button type="button" onClick={()=>{
            const order=[...path.steps];[order[i-1],order[i]]=[order[i],order[i-1]];update({steps:order});
          }}>上移第 {i+1} 段</button>}
          {path.steps.length>1 && <button type="button" onClick={()=>update({steps:path.steps.filter((_,j)=>j!==i)})}>删除第 {i+1} 段</button>}
        </fieldset>)}
        <button type="button" disabled={path.steps.length>=24} onClick={()=>update({steps:[...path.steps,{kind:"translate",by:[10,0,0]}]})}>追加平移段</button>
        <button type="button" disabled={path.steps.length>=24} onClick={()=>update({steps:[...path.steps,{kind:"rotate",origin:[0,0,0],axis:[0,0,1],degrees:90}]})}>追加旋转段</button>
        <button type="button" disabled={path.steps.length>=24} onClick={()=>update({steps:[...path.steps,
          {kind:"coordinated",moves:[{component:path.moving,motion:{kind:"translate",by:[10,0,0]}}]}]})}>追加同步动作</button>
      </fieldset>
      <button type="button" disabled={!path.name.trim() || !path.obstacles.length} onClick={()=>void run(async ()=>{
        setReport(await api.json<ServiceReport>(endpoint+"/service-paths/check",path));
      })}>检查整条拆装轨迹</button>
      {error && <p role="alert">{error}</p>}
      {report && <ServicePathReport report={report}/>}
      {editable && report && !saved && <button type="button" onClick={()=>save(path)}>将拆装轨迹写入修订草稿</button>}
      {saved && <><button type="button" onClick={()=>void run(async()=>{
        const witness=report?.first_impact ? [report.first_impact.position_mm] :
          report?.segments.flatMap(s=>s.checks).find(c=>c.status!=="clearance")?.points ?? [];
        show(await api.mesh(files+"glb"),witness);
      })}>查看三维扫掠体</button>
        <button type="button" onClick={()=>show(null,[])}>返回装配模型</button>
        <button type="button" onClick={()=>void run(()=>api.download(files+"step",path.id+"-sweep.step"))}>下载扫掠体 STEP</button>
        {editable && <button type="button" onClick={()=>remove(path.id)}>移除拆装轨迹</button>}</>}
    </fieldset>
  </details>;
}
