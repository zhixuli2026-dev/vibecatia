import { useState } from "react";
import type { Api, Point3 } from "./api";
import { VectorFields, type Component } from "./MechanismClosure";

type Step = {kind:"translate"; by:Point3} | {kind:"rotate"; axis:Point3; origin:Point3; degrees:number};
export type ServicePath = {id:string; name:string; moving:string; obstacles:string[]; steps:Step[]};
type Check = {obstacle:string; status:"clearance"|"contact"|"interference"; gap_mm:number; overlap_mm3:number; points:Point3[]};
export type ServiceReport = {status:Check["status"]; swept_volume_mm3:number; minimum_gap_mm:number;
  interfering_steps:number[]; segments:{step:number; kind:Step["kind"]; volume_mm3:number; checks:Check[]}[]};
const status = {clearance:"全程可通行",contact:"存在接触",interference:"存在干涉"};
const number = new Intl.NumberFormat("zh-CN",{maximumFractionDigits:4});

export function ServicePathReport({report}: {report:ServiceReport}) {
  return <section aria-label="拆装轨迹检查结果">
    <p>{status[report.status]} · 扫掠体积 {number.format(report.swept_volume_mm3)} mm³ · 最小间隙 {number.format(report.minimum_gap_mm)} mm</p>
    {report.segments.map(s=><div key={s.step}><strong>第 {s.step} 段 · {s.kind==="rotate"?"旋转":"平移"}</strong>
      {s.checks.map(c=><p key={c.obstacle}>{c.obstacle} · {c.status==="interference" ?
        "干涉 "+number.format(c.overlap_mm3)+" mm³" : c.status==="contact"?"接触":"间隙 "+number.format(c.gap_mm)+" mm"}
        {c.status!=="clearance" && c.points[0] && " · 位置 "+c.points[0].map(n=>number.format(n)).join(", ")+" mm"}</p>)}
    </div>)}
  </section>;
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
          const moving=e.target.value; update({moving,obstacles:path.obstacles.filter(id=>id!==moving)});
        }}>{components.map(c=><option key={c.id} value={c.id}>{c.name} · {c.id}</option>)}</select></label>
        <fieldset><legend>障碍件</legend>{components.filter(c=>c.id!==path.moving).map(c=><label key={c.id}>
          <input type="checkbox" aria-label={"障碍件 "+c.id} checked={path.obstacles.includes(c.id)}
            onChange={e=>update({obstacles:e.target.checked ? [...path.obstacles,c.id] : path.obstacles.filter(id=>id!==c.id)})}/>{c.name} · {c.id}</label>)}</fieldset>
        {path.steps.map((s,i)=><fieldset key={i}><legend>第 {i+1} 段 · {s.kind==="rotate"?"旋转":"平移"}</legend>
          {s.kind==="translate" ? <VectorFields title={"第 "+(i+1)+" 段位移"} unit=" mm" value={s.by} change={by=>step(i,{...s,by})}/> :
            <><VectorFields title={"第 "+(i+1)+" 段转轴"} value={s.axis} change={axis=>step(i,{...s,axis})}/>
              <VectorFields title={"第 "+(i+1)+" 段轴心"} unit=" mm" value={s.origin} change={origin=>step(i,{...s,origin})}/>
              <label>转角 °<input aria-label={"第 "+(i+1)+" 段转角 °"} type="number" step="any" value={s.degrees}
                onChange={e=>step(i,{...s,degrees:e.target.valueAsNumber || 0})}/></label></>}
          {i>0 && <button type="button" onClick={()=>{
            const order=[...path.steps];[order[i-1],order[i]]=[order[i],order[i-1]];update({steps:order});
          }}>上移第 {i+1} 段</button>}
          {path.steps.length>1 && <button type="button" onClick={()=>update({steps:path.steps.filter((_,j)=>j!==i)})}>删除第 {i+1} 段</button>}
        </fieldset>)}
        <button type="button" disabled={path.steps.length>=24} onClick={()=>update({steps:[...path.steps,{kind:"translate",by:[10,0,0]}]})}>追加平移段</button>
        <button type="button" disabled={path.steps.length>=24} onClick={()=>update({steps:[...path.steps,{kind:"rotate",origin:[0,0,0],axis:[0,0,1],degrees:90}]})}>追加旋转段</button>
      </fieldset>
      <button type="button" disabled={!path.name.trim() || !path.obstacles.length} onClick={()=>void run(async ()=>{
        setReport(await api.json<ServiceReport>(endpoint+"/service-paths/check",path));
      })}>检查整条拆装轨迹</button>
      {error && <p role="alert">{error}</p>}
      {report && <ServicePathReport report={report}/>}
      {editable && report && !saved && <button type="button" onClick={()=>save(path)}>将拆装轨迹写入修订草稿</button>}
      {saved && <><button type="button" onClick={()=>void run(async()=>{
        const witness=report?.segments.flatMap(s=>s.checks).find(c=>c.status!=="clearance")?.points ?? [];
        show(await api.mesh(files+"glb"),witness);
      })}>查看三维扫掠体</button>
        <button type="button" onClick={()=>show(null,[])}>返回装配模型</button>
        <button type="button" onClick={()=>void run(()=>api.download(files+"step",path.id+"-sweep.step"))}>下载扫掠体 STEP</button>
        {editable && <button type="button" onClick={()=>remove(path.id)}>移除拆装轨迹</button>}</>}
    </fieldset>
  </details>;
}
