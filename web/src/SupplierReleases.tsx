import {useState} from "react";
import type {Api,Document} from "./api";
import {canSupplySolid} from "./model";

type Rule={path:string[];alias:string;exterior:string;publications:Record<string,string>;marks:Record<string,string>};
export type SupplierRelease={id:string;title:string;components:Rule[]};
type Leaf={path:string[];names:string[];project_id:string;revision:number};
type Option={leaf:Leaf;doc:Document};

export function SupplierReleases({api,path,project,revision,plans,saved,editable,change,run}:{
  api:Api;path:string;project:string;revision:number;plans:SupplierRelease[];saved:boolean;editable:boolean;
  change:(s:SupplierRelease[])=>void;run:(op:()=>Promise<void>)=>void;
}){
  const [edit,setEdit]=useState<SupplierRelease>();
  const [leaves,setLeaves]=useState<Leaf[]>([]),[choice,setChoice]=useState("");
  const [parts,setParts]=useState<Record<string,Option>>({});
  async function start(plan?:SupplierRelease){
    const list=await api.json<Leaf[]>(path+"/revisions/"+revision+"/occurrences");
    setLeaves(list);setChoice(list[0]?.path.join("/") ?? "");
    const needed=new Set(plan?.components.map(c=>c.path.join("/")));
    const cache:Record<string,Option>={};
    for(const leaf of list.filter(l=>needed.has(l.path.join("/")))){
      const row=await api.json<{document:Document}>("/projects/"+leaf.project_id+"/revisions/"+leaf.revision);
      cache[leaf.path.join("/")]={leaf,doc:row.document};
    }
    setParts(cache);
    let i=1;while(plans.some(s=>s.id==="delivery"+i))i++;
    setEdit(plan ?? {id:"delivery"+i,title:"供应商交付",components:[]});
  }
  async function add(){
    const leaf=leaves.find(l=>l.path.join("/")===choice);
    if(!edit || !leaf)return;
    const {document:doc}=await api.json<{document:Document}>("/projects/"+leaf.project_id+"/revisions/"+leaf.revision);
    setParts(p=>({...p,[choice]:{leaf,doc}}));
    let i=1;while(edit.components.some(c=>c.alias==="Item"+i))i++;
    setEdit({...edit,components:[...edit.components,{path:leaf.path,alias:"Item"+i,exterior:"",publications:{},marks:{}}]});
  }
  function update(i:number,delta:Partial<Rule>){if(edit)setEdit({...edit,components:edit.components.map((c,j)=>j===i?{...c,...delta}:c)});}
  function mappings(i:number,rule:Rule,kind:"publications"|"marks",sources:string[]){
    const fields=rule[kind],label=kind==="publications"?"接口":"标注";
    return <fieldset><legend>允许交付的{label}</legend>{sources.map(id=>{
      const key=Object.keys(fields).find(k=>fields[k]===id);
      const proposed=kind==="publications"?"Interface":"Mark";
      return <div key={id}><label><input type="checkbox" checked={key!==undefined} onChange={e=>{
        const next={...fields};
        if(e.target.checked){let n=1;while(next[proposed+n])n++;next[proposed+n]=id;}
        else if(key!==undefined)delete next[key];update(i,{[kind]:next});
      }}/>允许{label} {id}</label>{key!==undefined && <label>{id} 公开{label}名<input
        aria-label={id+" 公开"+label+"名"} required defaultValue={key} onBlur={e=>{
          const value=e.target.value.trim();
          if(!value || (value!==key && value in fields)){e.target.value=key;return;}
          const next={...fields};delete next[key];next[value]=id;update(i,{[kind]:next});
        }}/></label>}</div>;
    })}</fieldset>;
  }
  return <details className="assembly-inspector-section"><summary>供应商交付</summary>
    <button disabled={!editable || !saved || !!edit} onClick={()=>run(()=>start())}>新建交付清单</button>
    {edit && <form className="feature-fields" aria-label="供应商清单编辑器" onSubmit={e=>{
      e.preventDefault();change([...plans.filter(p=>p.id!==edit.id),edit]);setEdit(undefined);
    }}><fieldset disabled={!editable}><legend>{edit.id}</legend>
      <label>对外项目名称<input aria-label="对外项目名称" value={edit.title} required onChange={e=>setEdit({...edit,title:e.target.value})}/></label>
      <label>候选组件路径<select aria-label="候选组件路径" value={choice} onChange={e=>setChoice(e.target.value)}>
        {leaves.map(l=><option key={l.path.join("/")} value={l.path.join("/")}>{l.names.join(" / ")} · {l.path.join("/")}</option>)}</select></label>
      <button type="button" disabled={!choice || edit.components.some(c=>c.path.join("/")===choice)} onClick={()=>run(add)}>纳入选中组件</button>
      {edit.components.map((r,i)=>{
        const key=r.path.join("/"),info=parts[key],features=info?.doc.features.filter(f=>canSupplySolid(f)) ?? [];
        const marks=info?.doc.manufacturing_marks?.filter(m=>["flatness","surface_profile","datum"].includes(m.kind) && "reference" in m &&
          ("side" in m.reference || "normal" in m.reference)) ?? [];
        return <fieldset key={key}><legend>{key}</legend>
          <label>对外组件名<input aria-label={key+" 对外组件名"} required pattern="[A-Za-z][A-Za-z0-9_\-]{0,63}"
            value={r.alias} onChange={e=>update(i,{alias:e.target.value})}/></label>
          <label>批准外形特征<select aria-label={key+" 批准外形特征"} required value={r.exterior} onChange={e=>update(i,{exterior:e.target.value})}>
            <option value="">选择用于交付的单实体特征</option>{features.map(f=><option key={f.id}>{f.id}</option>)}</select></label>
          {mappings(i,r,"publications",Object.keys(info?.doc.publications ?? {}))}
          {mappings(i,r,"marks",marks.map(m=>m.id))}
          <button type="button" onClick={()=>setEdit({...edit,components:edit.components.filter((_,j)=>i!==j)})}>移出 {key}</button>
        </fieldset>;
      })}
      <button className="primary" disabled={!edit.components.length || edit.components.some(c=>!c.exterior)}>应用交付清单</button>
      <button type="button" onClick={()=>setEdit(undefined)}>取消清单编辑</button>
    </fieldset></form>}
    {plans.map(p=><section key={p.id} aria-label={"供应商清单 "+p.id}><h3>{p.title}</h3>
      <ul>{p.components.map(c=><li key={c.alias}>{c.alias} · 接口 {Object.keys(c.publications).join("、")||"无"} · 标注 {Object.keys(c.marks).join("、")||"无"}</li>)}</ul>
      <button disabled={!editable || !saved || !!edit} onClick={()=>run(()=>start(p))}>编辑交付清单 {p.id}</button>
      <button disabled={!saved} onClick={()=>run(()=>api.download(path+"/revisions/"+revision+"/supplier/"+p.id+".vibecatia",p.title+".vibecatia"))}>下载供应商包 {p.id}</button>
    </section>)}
    {!!plans.length && <button disabled={!saved} onClick={()=>run(()=>api.download("/projects/"+project+"/package","内部工程全历史.vibecatia"))}>下载内部完整工程包</button>}
  </details>;
}
