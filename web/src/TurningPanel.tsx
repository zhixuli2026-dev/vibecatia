import { useState } from "react";
import type { MachiningBox, MachiningReport, Point3, TurningPass, TurningPlan, TurretTrack } from "./api";
import { MachiningVerification } from "./MachiningPanel";

const operationNames={outside:"外圆",groove:"切槽",partoff:"切断"};
function numeric(title:string,value:number,onChange:(v:number)=>void,min?:number) {
  return <label key={title}>{title}<input aria-label={title} type="number" step="any" required min={min}
    value={Number.isFinite(value)?value:""} onChange={e=>onChange(e.target.valueAsNumber)}/></label>;
}
function track(name:string,x:number):TurretTrack {
  return {id:name,envelope_radius_mm:5,poses:[{time_s:0,center_mm:[x,0,0]},{time_s:10,center_mm:[x,0,-20]}]};
}
function LathePreview({plan,report,show}:{plan:TurningPlan;report:NonNullable<MachiningReport["turning"]>;show:(lines:Point3[][])=>void}) {
  const [step,setStep]=useState<number|null>(null);
  const moves=report.passes.flatMap(op=>op.moves.map(move=>({...move,tool:op.tool,operation:op.operation})));
  function display(index:number){
    const [x,y,z]=plan.work_origin;
    const front=z-plan.stickout_mm, back=z-plan.stock_length_mm;
    const inner=plan.stock_diameter_mm/2, outer=plan.chuck_outer_diameter_mm/2;
    const jaw:Point3[][]=[];
    for(const radius of [inner,outer]){
      for(const h of [front,back]){
        jaw.push(Array.from({length:65},(_,i)=>[x+radius*Math.cos(i*Math.PI/32),y+radius*Math.sin(i*Math.PI/32),h]));
      }
      for(const a of [0,2*Math.PI/3,4*Math.PI/3]){
        jaw.push([[x+radius*Math.cos(a),y+radius*Math.sin(a),front],[x+radius*Math.cos(a),y+radius*Math.sin(a),back]]);
      }
    }
    const path=moves.slice(0,index+1).map(m=>[x+m.xz_mm[0]/2,y,z+m.xz_mm[1]] as Point3);
    const point=path.at(-1)!, tool=plan.tools.find(t=>t.number===moves[index].tool)!;
    const [px,py,pz]=point, end=px+tool.projection_mm;
    const insert:Point3[]=[point,[end,py,pz],[end,py,pz+tool.width_mm],[px,py,pz+tool.width_mm],point];
    setStep(index);show([...jaw,path,insert]);
  }
  return <>
    <button type="button" onClick={()=>display(moves.length-1)}>显示 XZ 车刀轨迹</button>
    {step!==null && step<moves.length && <><label>模拟车刀位置<input aria-label="模拟车刀位置" type="range" min={0} max={moves.length-1}
      value={step} onChange={e=>display(Number(e.target.value))}/></label>
      <p>工序 {moves[step].operation} · T{moves[step].tool} · {moves[step].code} · X{moves[step].xz_mm[0]} Z{moves[step].xz_mm[1]}</p></>}
  </>;
}
export function TurningPanel({plans,outputs,bounds,reports,saved,change,disabled,show,locate,download}:{
  plans:TurningPlan[];outputs:string[];bounds?:MachiningBox;reports?:Record<string,MachiningReport>;saved?:Record<string,MachiningReport>;
  disabled:boolean;change:(plans:TurningPlan[])=>void;show:(lines:Point3[][])=>void;locate?:(p:Point3,s:string)=>void;download:(id:string)=>void;
}) {
  const [draft,setDraft]=useState<TurningPlan|null>(null);
  function begin(){
    if(!bounds || !outputs.length) return;
    const [w,h,length]=bounds.size;
    const d=Math.max(w,h),front:Point3=[bounds.origin[0]+w/2,bounds.origin[1]+h/2,bounds.origin[2]+length];
    let i=1;while(plans.some(p=>p.id==="lathe"+i)) i++;
    const cut:TurningPass={id:"outer",kind:"outside",tool:1,start_mm:0,end_mm:length,diameter_mm:d,feed_mm_min:100,spindle_rpm:600,radial_step_mm:1};
    setDraft({kind:"lathe",id:"lathe"+i,target:outputs[0],work_origin:front,stock_diameter_mm:d+4,stock_length_mm:length+30,
      stickout_mm:length+12,chuck_outer_diameter_mm:d+30,approach_mm:3,
      tools:[1,2].map(number=>({number,width_mm:2,projection_mm:d/2+6,holder_width_mm:6})),
      operations:[cut,{...cut,id:"release",kind:"partoff",tool:2,start_mm:length,end_mm:length+2,diameter_mm:0}]});
  }
  function changeOp(index:number,patch:Partial<TurningPass>){
    if(draft) setDraft({...draft,operations:draft.operations.map((op,i)=>i===index?{...op,...patch}:op)});
  }
  function changeTrack(index:number,value:TurretTrack){
    if(draft) setDraft({...draft,turrets:draft.turrets?.map((old,i)=>i===index?value:old)});
  }
  return <details className="feature-section"><summary>车削与卡爪校核</summary>
    {plans.map(plan=><section key={plan.id} aria-label={"车削方案 "+plan.id}><h4>{plan.id} · {plan.target}</h4>
      {reports?.[plan.id] && <MachiningVerification report={reports[plan.id]} locate={locate}/>}
      {reports?.[plan.id]?.turning && <LathePreview plan={plan} report={reports[plan.id].turning!} show={show}/>}
      <button type="button" disabled={disabled} onClick={()=>setDraft(plan)}>编辑车削 {plan.id}</button>
      <button type="button" disabled={!saved?.[plan.id]?.verified || disabled} onClick={()=>download(plan.id)}>下载车床程序 {plan.id}</button>
      <button type="button" disabled={disabled} onClick={()=>{change(plans.filter(p=>p.id!==plan.id));setDraft(null);}}>删除车削 {plan.id}</button>
    </section>)}
    {!draft && <button type="button" disabled={disabled||!outputs.length||!bounds} onClick={begin}>新建车削方案</button>}
    {draft && <form className="inspection-form" onSubmit={e=>{e.preventDefault();change([...plans.filter(p=>p.id!==draft.id),draft]);setDraft(null);}}>
      <fieldset disabled={disabled}><legend>棒料与卡盘</legend>
        <label>车削目标<select aria-label="车削目标" value={draft.target} onChange={e=>setDraft({...draft,target:e.target.value})}>
          {outputs.map(s=><option key={s}>{s}</option>)}</select></label>
        {([["stock_diameter_mm","棒料直径 mm"],["stock_length_mm","棒料总长 mm"],["stickout_mm","卡爪外伸长 mm"],
          ["chuck_outer_diameter_mm","卡爪旋转外径 mm"],["approach_mm","进退刀间距 mm"]] as const).map(([key,title])=>
          numeric(title,draft[key]??3,v=>setDraft({...draft,[key]:v}),.001))}
        {(["X","Y","Z"] as const).map((axis,j)=>numeric("棒料前端原点 "+axis,draft.work_origin[j],v=>{
          const p:Point3=[...draft.work_origin];p[j]=v;setDraft({...draft,work_origin:p});
        }))}
      </fieldset>
      {draft.tools.map((tool,j)=><fieldset key={tool.number}><legend>车刀 {tool.number}</legend>
        {([["width_mm","刀片宽"],["projection_mm","刀片悬伸"],["holder_width_mm","刀架轴向宽"]] as const).map(([key,title])=>
          numeric("T"+tool.number+" "+title+" mm",tool[key],v=>{
            setDraft({...draft,tools:draft.tools.map((t,i)=>i===j?{...t,[key]:v}:t)});
          },.001))}</fieldset>)}
      {draft.operations.map((op,j)=><fieldset key={op.id}><legend>{j+1}. {operationNames[op.kind]} · {op.id}</legend>
        <label>刀位<select aria-label={op.id+" 刀位"} value={op.tool} onChange={e=>changeOp(j,{tool:Number(e.target.value)})}>
          {draft.tools.map(t=><option key={t.number} value={t.number}>T{t.number}</option>)}</select></label>
        {([["start_mm","起始深度 mm"],["end_mm","结束深度 mm"],["diameter_mm","终径 mm"],["radial_step_mm","径向切深 mm"],
          ["feed_mm_min","进给 mm/min"],["spindle_rpm","主轴 rpm"]] as const).filter(([k])=>op.kind==="outside"||k!=="radial_step_mm").map(([k,title])=>
          numeric(op.id+" "+title,op[k]??2,v=>changeOp(j,{[k]:v}),0))}
        {op.kind!=="partoff" && <>
          <button type="button" disabled={!j} onClick={()=>{
            const items=[...draft.operations];[items[j-1],items[j]]=[items[j],items[j-1]];setDraft({...draft,operations:items});
          }}>上移工序 {op.id}</button>
          <button type="button" onClick={()=>setDraft({...draft,operations:draft.operations.filter((_,i)=>i!==j)})}>移除工序 {op.id}</button>
        </>}
      </fieldset>)}
      {(["outside","groove"] as const).map(kind=><button key={kind} type="button" onClick={()=>{
        let j=1;while(draft.operations.some(p=>p.id===kind+j)) j++;
        const end=draft.operations.at(-1)!;
        const start=kind==="groove"?Math.max(0,end.start_mm/2):0;
        const op:TurningPass={...end,id:kind+j,kind,tool:draft.tools[0].number,start_mm:start,
          end_mm:kind==="groove"?start+draft.tools[0].width_mm:end.start_mm/2,diameter_mm:draft.stock_diameter_mm*.7};
        setDraft({...draft,operations:[...draft.operations.slice(0,-1),op,end]});
      }}>增加{operationNames[kind]}工序</button>)}
      <label><input type="checkbox" checked={!!draft.turrets?.length} onChange={e=>setDraft({...draft,
        turrets:e.target.checked?[track("upper",30),track("lower",-30)]:undefined})}/>校核双刀塔同步轨迹</label>
      {draft.turrets?.map((t,i)=><fieldset key={t.id}><legend>刀塔 {t.id}</legend>
        {numeric(t.id+" 包络半径 mm",t.envelope_radius_mm,v=>changeTrack(i,{...t,envelope_radius_mm:v}),.001)}
        {t.poses.map((p,j)=><div key={j} className="feature-grid">
          {numeric(t.id+" 站 "+(j+1)+" 时刻 s",p.time_s,v=>changeTrack(i,{...t,poses:t.poses.map((v0,k)=>j===k?{...p,time_s:v}:v0)}),0)}
          {["X","Y","Z"].map((axis,k)=>numeric(t.id+" 站 "+(j+1)+" "+axis,p.center_mm[k],v=>{
            const pt:Point3=[...p.center_mm];pt[k]=v;changeTrack(i,{...t,poses:t.poses.map((v0,n)=>n===j?{...p,center_mm:pt}:v0)});
          }))}</div>)}
        <button type="button" onClick={()=>{const last=t.poses.at(-1)!;changeTrack(i,{...t,poses:[...t.poses,{...last,time_s:last.time_s+1}]});}}>添加 {t.id} 站点</button>
      </fieldset>)}
      <button type="submit" disabled={disabled}>应用车削方案</button><button type="button" onClick={()=>setDraft(null)}>取消车削编辑</button>
    </form>}
  </details>;
}
