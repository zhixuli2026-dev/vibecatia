import {useState} from "react";
import type {Point3} from "./api";

type Range=[number,number];
type Operator={id:string;eye:Point3;shoulder:Point3;upper_mm:number;forearm_mm:number;radius_mm:number;
  gaze:Point3;horizontal_fov_deg:number;vertical_fov_deg:number;yaw_limits:Range;elevation_limits:Range;flexion_limits:Range;
  rest:{yaw_deg:number;elevation_deg:number;flexion_deg:number};elbow_side:"down"|"up"};
export type ReachStudy={id:string;target_instance:string;target_local:Point3;obstacles:string[];operators:Operator[];forward:Point3;up:Point3};
type Contact={instance:string;time_fraction:number;point_mm:Point3;axis_point_mm:Point3;arm_mm:Point3[];segment:string};
type OpResult={status:"reachable"|"out_of_reach"|"joint_limit"|"collision";reachable:boolean;rest_mm:Point3[];arm_mm?:Point3[];
  outside_limits?:string[];distance_mm:number;range_mm:Range;first_collision?:Contact|null;
  sight:{visible:boolean;line_mm:Point3[];in_field:boolean;first_obstruction:null|{instance:string;point_mm:Point3;distance_mm:number}}};
export type ReachReport={target_mm:Point3;contact_tolerance_mm:number;operators:Record<string,OpResult>};
const status={reachable:"可达",out_of_reach:"臂长不足或无法收拢",joint_limit:"超出关节限位",collision:"运动中碰撞"};

function input(label:string,value:number,update:(v:number)=>void,min?:number,max?:number){
  return <label key={label}>{label}<input required type="number" step="any" aria-label={label} min={min} max={max}
    value={Number.isFinite(value)?value:""} onChange={e=>update(e.target.valueAsNumber)}/></label>;
}
function vector(label:string,value:Point3,update:(v:Point3)=>void){
  return <fieldset><legend>{label}</legend>{["X","Y","Z"].map((axis,i)=>input(label+" "+axis,value[i],
    v=>{const next:Point3=[...value];next[i]=v;update(next);}))}</fieldset>;
}
function profile(id:string,base:Point3):Operator{
  return {id,eye:[base[0]-500,base[1],base[2]+120],shoulder:[base[0]-500,base[1],base[2]],upper_mm:300,forearm_mm:260,radius_mm:12,
    gaze:[1,0,0],horizontal_fov_deg:120,vertical_fov_deg:100,yaw_limits:[-95,95],elevation_limits:[-100,135],flexion_limits:[0,145],
    rest:{yaw_deg:0,elevation_deg:-55,flexion_deg:80},elbow_side:"down"};
}

export function ReachStudies({studies,instances,selected,reports,editable,saved,change,download,show}:{
  studies:ReachStudy[];instances:{id:string;name:string;translation:Point3}[];selected:string;reports?:Record<string,ReachReport>;
  editable:boolean;saved:boolean;change:(s:ReachStudy[])=>void;download:(id:string)=>void;show:(lines:Point3[][])=>void;
}){
  const [edit,setEdit]=useState<ReachStudy>();
  function changeStudy(delta:Partial<ReachStudy>){if(edit)setEdit({...edit,...delta});}
  function changeOperator(id:string,delta:Partial<Operator>){
    if(edit)changeStudy({operators:edit.operators.map(p=>p.id===id?{...p,...delta}:p)});
  }
  function start(){
    const target=instances.find(s=>s.id===selected) ?? instances[0];
    let n=1;while(studies.some(s=>s.id==="reach"+n))n++;
    setEdit({id:"reach"+n,target_instance:target.id,target_local:[0,0,0],obstacles:[],forward:[1,0,0],up:[0,0,1],
      operators:[profile("operator1",target.translation)]});
  }
  return <details className="assembly-inspector-section"><summary>维修可达性与视线</summary>
    <button disabled={!editable || !!edit || !instances.length} onClick={start}>新建人因检查</button>
    {edit && <form className="feature-fields" aria-label="人因检查设置" onSubmit={e=>{
      e.preventDefault();change([...studies.filter(s=>s.id!==edit.id),edit]);setEdit(undefined);
    }}><fieldset disabled={!editable}><legend>{edit.id}</legend>
      <label>操作目标组件<select aria-label="操作目标组件" value={edit.target_instance} onChange={e=>changeStudy({
        target_instance:e.target.value,obstacles:edit.obstacles.filter(v=>v!==e.target.value)})}>
        {instances.map(i=><option key={i.id} value={i.id}>{i.name}</option>)}</select></label>
      {vector("目标局部坐标 mm",edit.target_local,target_local=>changeStudy({target_local}))}
      {vector("身体前向",edit.forward,forward=>changeStudy({forward}))}
      {vector("身体上向",edit.up,up=>changeStudy({up}))}
      <fieldset><legend>检查障碍物</legend>{instances.filter(i=>i.id!==edit.target_instance).map(i=><label key={i.id}>
        <input type="checkbox" checked={edit.obstacles.includes(i.id)} onChange={e=>changeStudy({obstacles:e.target.checked ?
          [...edit.obstacles,i.id] : edit.obstacles.filter(v=>v!==i.id)})}/>障碍物 {i.name}</label>)}</fieldset>
      {edit.operators.map(p=><fieldset key={p.id}><legend>人体尺寸 {p.id}</legend>
        {vector(p.id+" 肩点 mm",p.shoulder,shoulder=>changeOperator(p.id,{shoulder}))}
        {vector(p.id+" 眼点 mm",p.eye,eye=>changeOperator(p.id,{eye}))}
        {input(p.id+" 上臂长 mm",p.upper_mm,upper_mm=>changeOperator(p.id,{upper_mm}),0.1)}
        {input(p.id+" 前臂长 mm",p.forearm_mm,forearm_mm=>changeOperator(p.id,{forearm_mm}),0.1)}
        {input(p.id+" 手臂半径 mm",p.radius_mm,radius_mm=>changeOperator(p.id,{radius_mm}),0.1)}
        <label>肘部姿态 {p.id}<select aria-label={p.id+" 肘部姿态"} value={p.elbow_side}
          onChange={e=>changeOperator(p.id,{elbow_side:e.target.value as Operator["elbow_side"]})}>
          <option value="down">肘向下</option><option value="up">肘向上</option></select></label>
        <details><summary>关节起始角与限位 {p.id}</summary>
          {([["偏航","yaw_deg","yaw_limits"],["肩部仰角","elevation_deg","elevation_limits"],["肘部屈曲","flexion_deg","flexion_limits"]] as const)
            .map(([title,k,r])=><fieldset key={k}><legend>{title}</legend>
              {input(p.id+" "+title+" 起始 °",p.rest[k],v=>changeOperator(p.id,{rest:{...p.rest,[k]:v}}))}
              {input(p.id+" "+title+" 下限 °",p[r][0],v=>changeOperator(p.id,{[r]:[v,p[r][1]]}))}
              {input(p.id+" "+title+" 上限 °",p[r][1],v=>changeOperator(p.id,{[r]:[p[r][0],v]}))}
            </fieldset>)}
        </details>
        {vector(p.id+" 视向",p.gaze,gaze=>changeOperator(p.id,{gaze}))}
        {input(p.id+" 水平视场 °",p.horizontal_fov_deg,horizontal_fov_deg=>changeOperator(p.id,{horizontal_fov_deg}),0.1,180)}
        {input(p.id+" 垂直视场 °",p.vertical_fov_deg,vertical_fov_deg=>changeOperator(p.id,{vertical_fov_deg}),0.1,180)}
      </fieldset>)}
      <button type="button" disabled={edit.operators.length>=8} onClick={()=>{
        let i=1;while(edit.operators.some(p=>p.id==="operator"+i))i++;
        changeStudy({operators:[...edit.operators,{...edit.operators[edit.operators.length-1],id:"operator"+i}]});
      }}>增加人体尺寸样件</button>
      <button className="primary">应用人因检查</button><button type="button" onClick={()=>setEdit(undefined)}>取消人因编辑</button>
    </fieldset></form>}
    {studies.map(s=><section aria-label={"人因检查 "+s.id} key={s.id}><h3>{s.id}</h3>
      <button disabled={!editable || !!edit} onClick={()=>setEdit(s)}>编辑人因检查 {s.id}</button>
      <button disabled={!saved || !reports?.[s.id]} onClick={()=>download(s.id)}>下载人因报告 {s.id}</button>
      {Object.entries(reports?.[s.id]?.operators ?? {}).map(([id,r])=><section key={id} aria-label={"人因结果 "+id}><h4>{id}</h4>
        <p>{status[r.status]} · 目标距离 {r.distance_mm.toFixed(1)} mm · 可伸展范围 {r.range_mm.join("–")} mm</p>
        <p>{r.sight.visible?"目标可见":r.sight.first_obstruction?"视线被 "+r.sight.first_obstruction.instance+" 遮挡":"目标在视场外"}</p>
        {!!r.outside_limits?.length && <p>超限关节 {r.outside_limits.join(" / ")}</p>}
        {r.first_collision && <p>首次接触 {r.first_collision.instance} · 行程 {(100*r.first_collision.time_fraction).toFixed(2)}% ·
          {r.first_collision.segment==="upper"?"上臂":"前臂"}</p>}
        <button onClick={()=>show([r.first_collision?.arm_mm ?? r.arm_mm ?? r.rest_mm,r.sight.line_mm,
          ...(r.first_collision ? [[r.first_collision.axis_point_mm,r.first_collision.point_mm]] : [])])}>查看姿态与视线 {id}</button>
      </section>)}
    </section>)}
  </details>;
}
