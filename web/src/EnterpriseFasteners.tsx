import {useState} from "react";
import type {Api,Project} from "./api";

type Pair=[number,number];
type Screw={id:string;part_number:string;category:string;shank_mm:number;length_mm:number;head_mm:number;head_height_mm:number;
  socket_mm:number;socket_depth_mm:number;pitch_mm:number;bore_range_mm:Pair;engagement_range_mm:Pair};
type Edition={name:string;entries:Screw[]};
type Head={key:string;name:string;edition:number};
type Fit={entry:string;part_number:string;category:string;length_mm:number;diametral_clearance_mm:number;engagement_mm:number};
export type EnterprisePart=Project & {source_revision:number;catalog_origin:{entry:string;catalog:string;edition:number;part_number:string;library_project:string}};
const sizes = [["shank_mm","杆径"],["length_mm","杆长"],["head_mm","头径"],["head_height_mm","头高"],
  ["socket_mm","内六角对边"],["socket_depth_mm","槽深"],["pitch_mm","螺距"]] as const;
function entry(id:string):Screw {
  return {id,part_number:id,category:"内六角螺钉",shank_mm:6,length_mm:24,head_mm:10,head_height_mm:6,
    socket_mm:5,socket_depth_mm:3,pitch_mm:1,bore_range_mm:[6.2,6.8],engagement_range_mm:[6,12]};
}
function metric(label:string,value:number,update:(v:number)=>void){
  return <label key={label}>{label}<input aria-label={label} type="number" step="any" min="0.001" required
    value={Number.isFinite(value)?value:""} onChange={e=>update(e.target.valueAsNumber)}/></label>;
}

export function EnterpriseFasteners({api,project,disabled,selectedOrigin,selectedPart,apply}:{
  api:Api;project:string;disabled:boolean;selectedOrigin?:EnterprisePart["catalog_origin"];
  selectedPart?:{project_id:string;revision:number};
  apply:(part:EnterprisePart,replace:boolean)=>void;
}){
  const [libraries,setLibraries]=useState<Project[]>([]),[library,setLibrary]=useState(project);
  const [heads,setHeads]=useState<Head[]>([]),[key,setKey]=useState("fasteners"),[edition,setEdition]=useState(0);
  const [record,setRecord]=useState<Edition>(),[edit,setEdit]=useState<Edition>();
  const [bore,setBore]=useState(6.4),[grip,setGrip]=useState(14),[category,setCategory]=useState("");
  const [results,setResults]=useState<Fit[]>(),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const [bores,setBores]=useState<{source:string;rows:{output:string;diameter_mm:number;span_mm:number}[]}>();
  const source=selectedPart ? selectedPart.project_id+"/revisions/"+selectedPart.revision : "";
  const base=(id=library)=>"/projects/"+id+"/fastener-catalogs";
  async function run(op:()=>Promise<void>){setBusy(true);setError("");try{await op();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function read(id:string,k:string,n:number){
    const doc=await api.json<{document:Edition}>(base(id)+"/"+k+"/editions/"+n);
    setKey(k);setEdition(n);setRecord(doc.document);setEdit(undefined);setResults(undefined);
  }
  async function list(id:string){
    const rows=await api.json<Head[]>(base(id));
    setLibrary(id);setHeads(rows);setResults(undefined);setRecord(undefined);setEdit(undefined);
    if(rows.length)await read(id,rows[0].key,rows[0].edition);
    else {setEdition(0);setKey("fasteners");}
  }
  function patch(id:string,delta:Partial<Screw>){if(edit)setEdit({...edit,entries:edit.entries.map(e=>e.id===id?{...e,...delta}:e)});}
  function materialize(row:Fit,replace:boolean){void run(async()=>{
    const part=await api.json<EnterprisePart>(base()+"/"+key+"/editions/"+edition+"/parts",
      {entry:row.entry,bore_mm:bore,grip_mm:grip,category:category||undefined,target_project:project});
    apply(part,replace);
  });}
  const head=heads.find(h=>h.key===key);
  return <details className="assembly-inspector-section" onToggle={e=>{
    if(e.currentTarget.open && !libraries.length && !busy)void run(async()=>{
      setLibraries(await api.json<Project[]>("/projects"));await list(project);
    });
  }}><summary>企业紧固件目录</summary>
    {error && <p role="alert">{error}</p>}
    <fieldset disabled={busy}><label>目录所属工程<select aria-label="目录所属工程" value={library}
      onChange={e=>void run(()=>list(e.target.value))}>{libraries.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      {!!heads.length && <label>企业目录<select aria-label="企业目录" value={head?.key ?? ""} onChange={e=>{
        const h=heads.find(x=>x.key===e.target.value);if(h)void run(()=>read(library,h.key,h.edition));
      }}><option value="" disabled>选择目录</option>{heads.map(h=><option key={h.key} value={h.key}>{h.name}</option>)}</select></label>}
      {head && !edit && <label>查看目录版次<select aria-label="查看目录版次" value={edition} onChange={e=>void run(()=>read(library,key,Number(e.target.value)))}>
        {Array.from({length:head.edition},(_,i)=><option key={i+1}>{i+1}</option>)}</select></label>}
      <button disabled={disabled || !!edit} onClick={()=>{let k="fasteners",n=1;while(heads.some(h=>h.key===k))k="fasteners"+n++;
        setKey(k);setRecord(undefined);setResults(undefined);setEdition(0);setEdit({name:"企业紧固件",entries:[entry("spec1")]});}}>新建企业目录</button>
      {record && !edit && <button disabled={disabled || edition!==head?.edition}
        onClick={()=>{setEdit(record);setResults(undefined);}}>编辑下一版目录</button>}
    </fieldset>
    {edit && <form className="feature-fields" aria-label="企业目录编辑器" onSubmit={e=>{
      e.preventDefault();void run(async()=>{
        const result=await api.json<{edition:number;document:Edition}>(base()+"/"+key+"/editions",
          {base_edition:edition,command_id:crypto.randomUUID(),document:edit});
        const rows=await api.json<Head[]>(base());setHeads(rows);setEdition(result.edition);setRecord(result.document);setEdit(undefined);
      });
    }}><fieldset disabled={busy || disabled}><legend>目录 {key}</legend>
      <label>目录名称<input aria-label="目录名称" required value={edit.name} onChange={e=>setEdit({...edit,name:e.target.value})}/></label>
      {edit.entries.map(s=><fieldset key={s.id}><legend>规格 {s.id}</legend>
        <label>{s.id} 件号<input required value={s.part_number} onChange={e=>patch(s.id,{part_number:e.target.value})}/></label>
        <label>{s.id} 分类<input required value={s.category} onChange={e=>patch(s.id,{category:e.target.value})}/></label>
        {sizes.map(([k,name])=>metric(s.id+" "+name+" mm",s[k],v=>patch(s.id,{[k]:v})))}
        {([["bore_range_mm","孔径"],["engagement_range_mm","啮合"]] as const).map(([k,name])=>
          <div key={k}>{metric(s.id+" "+name+"下限 mm",s[k][0],v=>patch(s.id,{[k]:[v,s[k][1]]}))}
          {metric(s.id+" "+name+"上限 mm",s[k][1],v=>patch(s.id,{[k]:[s[k][0],v]}))}</div>)}
        {edit.entries.length>1 && <button type="button" onClick={()=>setEdit({...edit,entries:edit.entries.filter(e=>e.id!==s.id)})}>移除规格 {s.id}</button>}
      </fieldset>)}
      <button type="button" onClick={()=>{let i=1;while(edit.entries.some(e=>e.id==="spec"+i))i++;
        setEdit({...edit,entries:[...edit.entries,entry("spec"+i)]});}}>增加规格</button>
      <button className="primary">发布目录版次</button><button type="button" onClick={()=>void run(()=>{
        const h=heads.find(s=>s.key===key) ?? heads[0];if(h)return read(library,h.key,h.edition);setEdit(undefined);return Promise.resolve();
      })}>取消目录编辑</button>
    </fieldset></form>}
    {record && !edit && <section aria-label="目录选型"><h3>{record.name} · 版次 {edition}</h3>
      {source && <button disabled={busy} onClick={()=>void run(async()=>setBores({source,
        rows:await api.json("/projects/"+source+"/installation-bores")}))}>读取选中组件的圆柱孔</button>}
      {source && source===bores?.source && <div>{bores.rows.length===0 && <p>此组件没有完整圆柱孔段。</p>}
        {bores.rows.map((r,i)=><button key={i} onClick={()=>{setBore(r.diameter_mm);setGrip(r.span_mm);setResults(undefined);}}>
          采用孔段 {i+1} · Ø{+r.diameter_mm.toFixed(3)} × {+r.span_mm.toFixed(3)} mm</button>)}</div>}
      <form onSubmit={e=>{e.preventDefault();void run(async()=>setResults(await api.json<Fit[]>(base()+"/"+key+"/editions/"+edition+"/fit",
        {bore_mm:bore,grip_mm:grip,category:category||undefined})) );}}>
        {metric("安装孔径 mm",bore,v=>{setBore(v);setResults(undefined);})}
        {metric("夹持长度 mm",grip,v=>{setGrip(v);setResults(undefined);})}
        <label>规格分类<select aria-label="规格分类" value={category} onChange={e=>{setCategory(e.target.value);setResults(undefined);}}>
          <option value="">全部分类</option>{[...new Set(record.entries.map(e=>e.category))].map(c=><option key={c}>{c}</option>)}</select></label>
        <button disabled={busy}>匹配安装规格</button>
      </form>
      {results && <div role="region" aria-label="适配规格">
        {!results.length && <p>当前目录版次没有同时满足孔径和啮合长度的规格。</p>}
        {results.map(r=><div key={r.entry}><strong>{r.part_number}</strong> · 啮合 {r.engagement_mm} mm · 直径间隙 {+r.diametral_clearance_mm.toFixed(3)} mm
          <button disabled={busy || disabled} onClick={()=>materialize(r,false)}>插入 {r.part_number}</button>
          {selectedOrigin?.library_project===library && selectedOrigin.catalog===key && selectedOrigin.entry===r.entry &&
            edition>selectedOrigin.edition && <button disabled={busy || disabled} onClick={()=>materialize(r,true)}>升级为 {r.part_number}</button>}
        </div>)}</div>}
    </section>}
  </details>;
}
