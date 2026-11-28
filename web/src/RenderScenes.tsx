import { useEffect, useState } from "react";
import type { Api, FaceSide, PlanarFaceReference, Point3 } from "./api";

type Camera = {eye:Point3;target:Point3;up:Point3;projection:"perspective"|"orthographic";fov_deg:number;height_mm:number};
type Finish = {color:string;roughness:number;metallic:number};
type Light = {color:string;direction:Point3;intensity:number};
type Binding = {instance:string;material:string;face?:PlanarFaceReference};
export type RenderScene = {id:string;camera:Camera;materials:Record<string,Finish>;bindings:Binding[];
  lights:Light[];background:string;ambient:number;width:number;height:number};
const axes = ["X","Y","Z"] as const;
const sides:FaceSide[] = ["+X","-X","+Y","-Y","+Z","-Z"];

function NumberField({name,value,change,min,max,step="any"}:{
  name:string;value:number;change:(v:number)=>void;min?:number;max?:number;step?:string;
}) {
  return <label>{name}<input aria-label={name} type="number" required step={step} min={min} max={max}
    value={Number.isFinite(value) ? value : ""} onChange={e=>change(e.target.valueAsNumber)}/></label>;
}

function VectorField({name,vector,change}:{name:string;vector:Point3;change:(v:Point3)=>void}) {
  return <fieldset><legend>{name}</legend>{axes.map((axis,i)=><NumberField key={axis} name={name+" "+axis} value={vector[i]}
    change={v=>{const copy:Point3=[...vector];copy[i]=v;change(copy);}}/>)}</fieldset>;
}

function Photo({api,file,id,run}:{api:Api;file:string;id:string;run:(op:()=>Promise<void>)=>void}) {
  const [url,setUrl]=useState("");
  const [requested,setRequested]=useState(false);
  useEffect(()=>{
    if(!requested) return;
    let alive=true, temporary="";
    run(async()=>{
      try {
        const bytes=await api.mesh(file);
        if(alive) {temporary=URL.createObjectURL(new Blob([bytes],{type:"image/png"}));setUrl(temporary);}
      } catch(error){if(alive)setRequested(false);throw error;}
    });
    return ()=>{alive=false;if(temporary)URL.revokeObjectURL(temporary);};
  },[api,file,requested]);
  return <>{url ? <a href={url} download={file.split("/").at(-1)}><img src={url} alt={"产品渲染 "+id}
      style={{maxWidth:"100%",height:"auto"}}/></a> : <button disabled={requested} onClick={()=>setRequested(true)}>渲染场景 {id}</button>}
    <button onClick={()=>run(()=>api.download(file,id+".png"))}>下载场景 PNG {id}</button></>;
}

export function RenderScenes({api,path,revision,scenes,instances,selected,size,minimum,saved,editable,run,change}:{
  api:Api;path:string;revision:number;scenes:RenderScene[];instances:{id:string;name:string}[];selected:string;
  size?:Point3;minimum?:Point3;saved:boolean;editable:boolean;run:(op:()=>Promise<void>)=>void;change:(s:RenderScene[])=>void;
}) {
  const [edit,setEdit]=useState<RenderScene>();
  function patch(delta:Partial<RenderScene>){if(edit)setEdit({...edit,...delta});}
  function camera(delta:Partial<Camera>){if(edit)patch({camera:{...edit.camera,...delta}});}
  function material(id:string,delta:Partial<Finish>){if(edit)patch({materials:{...edit.materials,[id]:{...edit.materials[id],...delta}}});}
  function bind(i:number,delta:Partial<Binding>){if(edit)patch({bindings:edit.bindings.map((b,j)=>i===j ? {...b,...delta} : b)});}
  function light(i:number,delta:Partial<Light>){if(edit)patch({lights:edit.lights.map((l,j)=>i===j ? {...l,...delta} : l)});}
  function start(){
    const instance=instances.find(i=>i.id===selected)?.id ?? instances[0].id;
    let n=1;while(scenes.some(s=>s.id==="studio"+n))n++;
    const target=(size && minimum ? minimum.map((p,i)=>p+size[i]/2) : [0,0,0]) as Point3;
    const span=Math.max(1,...(size ?? [60]));
    setEdit({id:"studio"+n,camera:{eye:[target[0]+span*1.1,target[1]-span*1.6,target[2]+span],target,
      up:[0,0,1],projection:"perspective",fov_deg:36,height_mm:span*1.6},background:"#e8edf2",ambient:0.22,
      materials:{body:{color:"#9cabb8",roughness:0.55,metallic:0.15},accent:{color:"#a54e28",roughness:0.32,metallic:0.35}},
      bindings:[{instance,material:"body"},{instance,material:"accent",face:{source:instance,side:"-Y"}}],
      lights:[{direction:[1,-1,2],intensity:1,color:"#ffffff"}],width:640,height:480});
  }
  return <details className="assembly-inspector-section"><summary>产品外观与渲染</summary>
    <button disabled={!editable || !instances.length || !!edit} onClick={start}>新建外观场景</button>
    {edit && <form className="feature-fields" aria-label="外观场景编辑器" onSubmit={e=>{
      e.preventDefault();change([...scenes.filter(s=>s.id!==edit.id),edit]);setEdit(undefined);
    }}><fieldset disabled={!editable}><legend>{edit.id}</legend>
      <label>相机投影<select aria-label="相机投影" value={edit.camera.projection}
        onChange={e=>camera({projection:e.target.value as Camera["projection"]})}>
        <option value="perspective">透视</option><option value="orthographic">正交</option></select></label>
      <VectorField name="相机位置" vector={edit.camera.eye} change={eye=>camera({eye})}/>
      <VectorField name="观察目标" vector={edit.camera.target} change={target=>camera({target})}/>
      <VectorField name="相机上方向" vector={edit.camera.up} change={up=>camera({up})}/>
      {edit.camera.projection==="perspective" ? <NumberField name="垂直视场角 °" value={edit.camera.fov_deg} min={4} max={120} change={fov_deg=>camera({fov_deg})}/>
        : <NumberField name="取景高度 mm" value={edit.camera.height_mm} min={0.001} change={height_mm=>camera({height_mm})}/>}
      <label>背景颜色<input type="color" value={edit.background} onChange={e=>patch({background:e.target.value})}/></label>
      <NumberField name="环境光强度" value={edit.ambient} min={0} max={1} change={ambient=>patch({ambient})}/>
      {edit.lights.map((l,i)=><fieldset key={i}><legend>平行光 {i+1}</legend>
        <VectorField name={"灯光方向 "+(i+1)} vector={l.direction} change={direction=>light(i,{direction})}/>
        <label>光色 {i+1}<input type="color" value={l.color} onChange={e=>light(i,{color:e.target.value})}/></label>
        <NumberField name={"灯光强度 "+(i+1)} value={l.intensity} min={0.001} max={8} change={intensity=>light(i,{intensity})}/>
        {edit.lights.length>1 && <button type="button" onClick={()=>patch({lights:edit.lights.filter((_,j)=>j!==i)})}>移除灯光 {i+1}</button>}
      </fieldset>)}
      <button type="button" disabled={edit.lights.length>=8} onClick={()=>patch({lights:[...edit.lights,
        {direction:[-1,1,1],intensity:0.4,color:"#ffffff"}]})}>添加平行光</button>
      {Object.entries(edit.materials).map(([id,m])=><fieldset key={id}><legend>材质 {id}</legend>
        <label>颜色 {id}<input aria-label={"颜色 "+id} type="color" value={m.color} onChange={e=>material(id,{color:e.target.value})}/></label>
        <NumberField name={"粗糙度 "+id} value={m.roughness} min={0.02} max={1} change={roughness=>material(id,{roughness})}/>
        <NumberField name={"金属度 "+id} value={m.metallic} min={0} max={1} change={metallic=>material(id,{metallic})}/>
      </fieldset>)}
      <button type="button" disabled={Object.keys(edit.materials).length>=32} onClick={()=>{
        let i=1;while(edit.materials["finish"+i])i++;patch({materials:{...edit.materials,["finish"+i]:{color:"#516d86",roughness:0.5,metallic:0}}});
      }}>添加表面材质</button>
      {edit.bindings.map((b,i)=><fieldset key={i}><legend>外观绑定 {i+1}</legend>
        <label>绑定实例 {i+1}<select aria-label={"绑定实例 "+(i+1)} value={b.instance}
          onChange={e=>bind(i,{instance:e.target.value,face:b.face ? {...b.face,source:e.target.value} : undefined})}>
          {instances.map(v=><option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <label>适用表面 {i+1}<select aria-label={"适用表面 "+(i+1)} value={b.face?.side ?? (b.face ? "picked" : "")}
          onChange={e=>bind(i,{face:e.target.value ? {source:b.instance,side:e.target.value as FaceSide} : undefined})}>
          <option value="">整个实例</option>{sides.map(s=><option key={s}>{s}</option>)}{b.face && !b.face.side && <option value="picked">指定平面区域</option>}</select></label>
        <label>绑定材质 {i+1}<select aria-label={"绑定材质 "+(i+1)} value={b.material} onChange={e=>bind(i,{material:e.target.value})}>
          {Object.keys(edit.materials).map(id=><option key={id}>{id}</option>)}</select></label>
        {edit.bindings.length>1 && <button type="button" onClick={()=>patch({bindings:edit.bindings.filter((_,j)=>j!==i)})}>移除绑定 {i+1}</button>}
      </fieldset>)}
      <button type="button" onClick={()=>patch({bindings:[...edit.bindings,{instance:instances[0].id,material:Object.keys(edit.materials)[0]}]})}>增加外观绑定</button>
      <NumberField name="图像宽 px" min={80} max={1600} step="1" value={edit.width} change={width=>patch({width})}/>
      <NumberField name="图像高 px" min={80} max={1200} step="1" value={edit.height} change={height=>patch({height})}/>
      <button className="primary">应用场景</button><button type="button" onClick={()=>setEdit(undefined)}>取消场景编辑</button>
    </fieldset></form>}
    {scenes.map(s=><section key={s.id} aria-label={"外观场景 "+s.id}><h3>{s.id}</h3>
      <p>{s.width} × {s.height} px · {s.lights.length} 盏平行光 · {s.bindings.length} 个外观绑定</p>
      <button disabled={!editable || !!edit} onClick={()=>setEdit(s)}>编辑场景 {s.id}</button>
      {saved && <Photo key={revision} id={s.id} api={api} file={path+"/revisions/"+revision+"/scenes/"+s.id+".png"} run={run}/>}
    </section>)}
  </details>;
}
