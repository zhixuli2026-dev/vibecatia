import { useState } from "react";
import type { Dimension, Document, LayoutAnchor, LayoutDetail, LayoutInstance, LayoutPair, LayoutReport, LayoutView } from "./api";
import { DatumPlaneSelect } from "./DatumSelection";
import { QuantityField } from "./FeatureEditor";
import { nextFeatureId } from "./model";

function nextId(entries: {id: string}[], prefix: string) {
  let n = 1;
  while (entries.some(entry => entry.id === prefix + n)) n++;
  return prefix + n;
}

function Plot({view, report, selected, select}: {
  view: string; report: LayoutReport; selected?: LayoutAnchor; select: (a: LayoutAnchor) => void;
}) {
  const instances = Object.entries(report.instances);
  const corners = instances.flatMap(([,i]) => [...i.outline, ...Object.values(i.holes).flatMap(h => {
    const [x,y] = h.uv, r = h.diameter_mm / 2;
    return [[x-r,y-r], [x+r,y+r]];
  })]);
  if (!corners.length) return null;
  const xs = corners.map(p=>p[0]), ys = corners.map(p=>p[1]);
  const x = Math.min(...xs), xmax = Math.max(...xs), y = Math.min(...ys), ymax = Math.max(...ys);
  const pad = Math.max(1, (xmax-x)*0.05, (ymax-y)*0.05);
  return <svg aria-label={"布局平面图 " + view} role="group" width="100%" height="160"
    viewBox={[x-pad,-ymax-pad,xmax-x+2*pad,ymax-y+2*pad].join(" ")}><g transform="scale(1,-1)">
    {instances.map(([id,i])=><g key={id}>
      {i.outline.length > 0 && <polygon points={i.outline.map(p=>p.join(",")).join(" ")} fill="none"
        stroke="currentColor" strokeWidth="1" vectorEffect="non-scaling-stroke"/>}
      {Object.entries(i.holes).map(([hole,h])=>{
        const chosen = selected?.source === view && selected.instance === id && selected.hole === hole;
        const pick = () => select({source:view,instance:id,hole});
        return <circle key={hole} role="button" tabIndex={0} aria-label={id + "/" + hole} aria-pressed={chosen}
          cx={h.uv[0]} cy={h.uv[1]} r={h.diameter_mm/2} stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke"
          fill={chosen ? "currentColor" : "transparent"} onClick={pick}
          onKeyDown={e=>{if (e.key === "Enter" || e.key === " ") {e.preventDefault(); pick();}}}><title>{id}/{hole} · Ø{h.diameter_mm} mm</title></circle>;
      })}
    </g>)}
  </g></svg>;
}

export function LayoutPanel({document, reports, disabled, saved, change, download, choose}: {
  document: Document; reports?: Record<string,LayoutReport>; disabled: boolean; saved: boolean;
  change: (value: Document) => void; download: (id: string) => void; choose: (id: string) => void;
}) {
  const views = document.features.filter((f): f is LayoutView => f.kind === "layout_view");
  const [editing,setEditing] = useState<LayoutView>();
  const [selection,setSelection] = useState<LayoutAnchor>();
  const parameters = Object.keys(document.parameters);
  const datum = document.features.find(f => {
    const a = f.layout as LayoutAnchor | undefined;
    return selection && a && a.source === selection.source && a.instance === selection.instance && a.hole === selection.hole;
  });
  function updateView(delta: Partial<LayoutView>) { if (editing) setEditing({...editing,...delta}); }
  function updateDetail(id: string, delta: Partial<LayoutDetail>) {
    if (editing) updateView({details:editing.details.map(d=>d.id === id ? {...d,...delta} : d)});
  }
  function updateInstance(id: string, delta: Partial<LayoutInstance>) {
    if (editing) updateView({instances:editing.instances.map(i=>i.id === id ? {...i,...delta} : i)});
  }
  function pair(label: string, value: LayoutPair, update: (v: LayoutPair)=>void) {
    return (["U","V"] as const).map((axis,i)=><QuantityField key={axis} label={label+" "+axis+" mm"} value={value[i]}
      parameters={parameters} update={v=>update(i===0 ? [v,value[1]] : [value[0],v])}/>);
  }
  function bindDatum() {
    if (!selection || datum) return;
    const id = nextFeatureId(document,"layoutPoint");
    let publication = id;
    while (document.publications?.[publication]) publication += "_p";
    change({...document,features:[...document.features,{kind:"datum_point",id,layout:selection}],
      publications:{...document.publications,[publication]:{kind:"datum",source:id}}});
  }
  return <details className="inspector-card"><summary>二维布局与定位孔</summary>
    <button disabled={disabled || !!editing} onClick={() => setEditing({kind:"layout_view", id:nextFeatureId(document,"layout"),
      plane:"XY",details:[],instances:[]})}>新建二维布局</button>
    {editing && <form className="feature-fields" aria-label="布局编辑器" onSubmit={e=>{
      e.preventDefault();
      const exists = views.some(v=>v.id === editing.id);
      change({...document,features:exists ? document.features.map(f=>f.id === editing.id ? editing : f) : [...document.features,editing],
        outputs:exists ? document.outputs : [...document.outputs,editing.id]});
      setEditing(undefined);
    }}><fieldset disabled={disabled}><legend>{editing.id}</legend>
      <label>布局平面<select value={editing.plane ?? "XY"} onChange={e=>updateView({plane:e.target.value as LayoutView["plane"]})}>
        <option>XY</option><option>XZ</option><option>YZ</option></select></label>
      <DatumPlaneSelect label="布局支撑基准" features={document.features.slice(0, document.features.some(f=>f.id===editing.id)
        ? document.features.findIndex(f=>f.id===editing.id) : document.features.length)} value={editing.support} onChange={support=>updateView({support})}/>
      <QuantityField label="布局偏置 mm" value={editing.offset ?? 0} parameters={parameters} update={offset=>updateView({offset})}/>
      {editing.details.map(d=><fieldset key={d.id}><legend>细部 {d.id}</legend>
        {d.holes.map(h=><div key={h.id}>{pair(d.id+"/"+h.id,h.center,center=>updateDetail(d.id,{holes:d.holes.map(q=>q.id===h.id ? {...h,center} : q)}))}
          <QuantityField label={d.id+"/"+h.id+" 直径 mm"} value={h.diameter} parameters={parameters}
            update={diameter=>updateDetail(d.id,{holes:d.holes.map(q=>q.id===h.id ? {...h,diameter} : q)})}/></div>)}
        <button type="button" onClick={()=>updateDetail(d.id,{holes:[...d.holes,{id:nextId(d.holes,"hole"),center:[d.holes.length*8,0],diameter:4}]})}>增加定位孔 {d.id}</button>
        {d.outline?.map((p,i)=><div key={i}>{pair(d.id+" 外框点 "+(i+1),p,v=>updateDetail(d.id,{outline:d.outline!.map((q,j)=>j===i ? v : q)}))}</div>)}
        <button type="button" onClick={()=>updateDetail(d.id,{outline:d.outline?.length ? [] : [[-5,-5],[12,-5],[12,5],[-5,5]]})}>
          {d.outline?.length ? "移除外框 " : "建立外框 "}{d.id}</button>
      </fieldset>)}
      <button type="button" onClick={()=>updateView({details:[...editing.details,
        {id:nextId(editing.details,"detail"), holes:[{id:"hole1",center:[0,0],diameter:4}]}]})}>定义复用细部</button>
      {editing.instances.map(i=><fieldset key={i.id}><legend>放置 {i.id}</legend>
        <label>{i.id} 引用细部<select value={i.detail} onChange={e=>updateInstance(i.id,{detail:e.target.value})}>
          {editing.details.map(d=><option key={d.id}>{d.id}</option>)}</select></label>
        {pair(i.id+" 定位",i.origin,origin=>updateInstance(i.id,{origin}))}
        <QuantityField label={i.id+" 旋转 °"} value={i.angle ?? 0} parameters={parameters} update={angle=>updateInstance(i.id,{angle})}/>
      </fieldset>)}
      <button type="button" disabled={!editing.details.length} onClick={()=>updateView({instances:[...editing.instances,
        {id:nextId(editing.instances,"instance"),detail:editing.details[0].id,origin:[12+editing.instances.length*28,6]}]})}>放置细部实例</button>
      <button className="primary" disabled={!editing.instances.length}>应用二维布局</button>
      <button type="button" onClick={()=>setEditing(undefined)}>取消布局编辑</button>
    </fieldset></form>}
    {views.map(view=>{
      const report=reports?.[view.id], chosen=selection?.source === view.id ? selection : undefined;
      const point=chosen && report?.instances[chosen.instance]?.holes[chosen.hole];
      return <section key={view.id} aria-label={"二维布局 "+view.id}><h3>{view.id}</h3>
        <button disabled={disabled || !!editing} onClick={()=>setEditing(view)}>编辑布局 {view.id}</button>
        <button disabled={!saved || disabled || !report} onClick={()=>download(view.id)}>下载布局 DXF {view.id}</button>
        {report && <Plot view={view.id} report={report} selected={chosen} select={setSelection}/>}
        {point && chosen && <div><p>{chosen.instance}/{chosen.hole} · XYZ {point.position_mm.map(v=>Number(v.toFixed(3))).join(" / ")} mm</p>
          {datum ? <button disabled={disabled} onClick={()=>choose(datum.id)}>选中基准 {datum.id}</button>
            : <button disabled={disabled} onClick={bindDatum}>发布为三维基准点</button>}</div>}
      </section>;
    })}
  </details>;
}
