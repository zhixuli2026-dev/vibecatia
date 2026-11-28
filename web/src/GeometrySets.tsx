import {useState} from "react";
import type {Api,Document,GeometrySet} from "./api";

type Impact = {document:Document;features:string[];publications:string[];marks:string[]};
type Props = {api:Api;project:string;draft:Document;selected:string[];editable:boolean;busy:boolean;
  select:(id:string,additive:boolean)=>void;change:(document:Document)=>void;run:(task:()=>Promise<void>)=>void};

export function GeometrySets({api,project,draft,selected,editable,busy,select,change,run}:Props){
  const groups=draft.geometry_sets ?? [];
  const [definition,setDefinition]=useState(""),[id,setId]=useState(""),[name,setName]=useState("");
  const [kind,setKind]=useState<GeometrySet["kind"]>("geometrical"),[parent,setParent]=useState("");
  const [member,setMember]=useState(""),[destination,setDestination]=useState(""),[before,setBefore]=useState("");
  const [preview,setPreview]=useState<{base:Document;impact:Impact}>();
  const feature=member || selected[0] || draft.features[0]?.id || "";
  const group=groups.find(g=>g.id===destination);
  function tree(parentId:string|null){
    const entries=groups.filter(g=>g.parent===parentId);
    if(!entries.length)return null;
    return <ul>{entries.map(g=><li key={g.id}><strong>{g.name}</strong> <small>{g.kind==="ordered"?"有序几何集":"几何集"}</small>
      {g.members.length>0 && <ol>{g.members.map(key=><li key={key}><button type="button" disabled={busy}
        aria-pressed={selected.includes(key)} onClick={e=>select(key,e.shiftKey)}>{key}</button></li>)}</ol>}
      {tree(g.id)}</li>)}</ul>;
  }
  function load(value:string){
    setPreview(undefined);setDefinition(value);
    const source=groups.find(g=>g.id===value);
    setId(source?.id ?? "");setName(source?.name ?? "");setKind(source?.kind ?? "geometrical");setParent(source?.parent ?? "");
  }
  function check(edit:object){
    setPreview(undefined);run(async()=>{
      const impact=await api.json<Impact>("/projects/"+project+"/geometry-sets/preview",{document:draft,edit});
      setPreview({base:draft,impact});
    });
  }
  const checked=preview?.base===draft?preview.impact:undefined;
  return <details className="feature-fields"><summary>几何集与构建顺序</summary>
    {!!groups.length && <nav aria-label="几何集树">{tree(null)}</nav>}
    {editable && <div onChange={()=>setPreview(undefined)}>
      <fieldset disabled={busy}><legend>集合定义</legend>
        <label>编辑几何集<select aria-label="编辑几何集" value={definition} onChange={e=>load(e.target.value)}><option value="">新建集合</option>
          {groups.map(g=><option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
        <label>集合标识<input aria-label="集合标识" disabled={!!definition} value={id} onChange={e=>setId(e.target.value)}/></label>
        <label>集合名称<input aria-label="集合名称" value={name} onChange={e=>setName(e.target.value)}/></label>
        <label>集合类型<select aria-label="集合类型" value={kind} onChange={e=>setKind(e.target.value as GeometrySet["kind"])}>
          <option value="geometrical">几何集</option><option value="ordered">有序几何集</option></select></label>
        <label>上级集合<select aria-label="上级集合" value={parent} onChange={e=>setParent(e.target.value)}><option value="">零件根节点</option>
          {groups.filter(g=>g.id!==id).map(g=><option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
        <button type="button" disabled={!draft.outputs.length || !id || !name || (!definition && groups.some(g=>g.id===id))}
          onClick={()=>check({kind:"define_geometry_set",id,name,set_type:kind,parent:parent||null})}>预览集合定义</button>
      </fieldset>
      {!!groups.length && <fieldset disabled={busy}><legend>移动特征</legend>
        <label>待移动特征<select aria-label="待移动特征" value={feature} onChange={e=>{setMember(e.target.value);setBefore("");}}>
          {draft.features.map(f=><option key={f.id}>{f.id}</option>)}</select></label>
        <label>目标几何集<select aria-label="目标几何集" value={destination} onChange={e=>{setDestination(e.target.value);setBefore("");}}>
          <option value="">零件根节点</option>{groups.map(g=><option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
        <label>插入到成员之前<select aria-label="插入到成员之前" value={before} onChange={e=>setBefore(e.target.value)}>
          <option value="">末尾</option>{group?.members.filter(k=>k!==feature).map(k=><option key={k}>{k}</option>)}</select></label>
        <button type="button" disabled={!feature} onClick={()=>check({kind:"move_geometry_member",feature,destination:destination||null,before:before||null})}>预览移动影响</button>
      </fieldset>}
    </div>}
    {checked && <section aria-label="几何集变更预览">
      <p>受影响特征 · {checked.features.join("、")||"无"}</p><p>发布接口 · {checked.publications.join("、")||"无"}</p>
      {!!checked.marks.length && <p>制造标注 · {checked.marks.join("、")}</p>}
      <button type="button" disabled={!editable || busy} onClick={()=>{change(checked.document);setPreview(undefined);load("");}}>应用几何集变更</button>
    </section>}
  </details>;
}
