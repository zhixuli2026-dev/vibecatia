import { useState, type ReactNode } from "react";
import type { Dimension, EdgeReference, Feature, PlanarFaceReference } from "./api";

type Attachment={kind:"face";face:PlanarFaceReference;boundary?:"outer"|"inner"}|{kind:"edge";edge:EdgeReference};

export function CircularFlangeEditor({feature,bodies,picked,update,quantity,renderPicker}:{
  feature:Feature;bodies:string[];picked?:EdgeReference;update:(feature:Feature)=>void;
  quantity:(label:string,value:Dimension,change:(value:Dimension)=>void)=>ReactNode;
  renderPicker?:(accept:(edge:EdgeReference)=>void,title?:string)=>ReactNode;
}){
  const attachment=feature.attachment as Attachment;
  const [selecting,setSelecting]=useState(false);
  const bind=(edge:EdgeReference)=>{
    if(!bodies.includes(edge.source)) throw new Error("请选择上游薄板的圆边。");
    update({...feature,attachment:{kind:"edge",edge}});setSelecting(false);
  };
  const viaFace=(source:string,side="+Z")=>update({...feature,attachment:{kind:"face",face:{source,side},boundary:"outer"}});
  const side=attachment.kind==="face"?attachment.face.side:undefined;
  return <>
    {attachment.kind==="edge"?<>
      <p>已绑定实体圆边 · {attachment.edge.source}</p>
      <button type="button" onClick={()=>viaFace(attachment.edge.source)}>改用板面边界</button>
    </>:<>
      <label>源板实体<select value={attachment.face.source} onChange={e=>viaFace(e.target.value)}>
        {bodies.map(id=><option key={id}>{id}</option>)}</select></label>
      <label>翻边参考板面<select value={side??"@bound"} onChange={e=>viaFace(attachment.face.source,e.target.value)}>
        {!side&&<option value="@bound">已选板面</option>}
        {["+Z","-Z","+X","-X","+Y","-Y"].map(v=><option key={v}>{v}</option>)}</select></label>
      <label>板面边界<select value={attachment.boundary??"outer"} onChange={e=>update({...feature,attachment:{...attachment,boundary:e.target.value}})}>
        <option value="outer">外圆边</option><option value="inner">内圆边</option></select></label>
      {picked && bodies.includes(picked.source) && <button type="button" onClick={()=>bind(picked)}>采用已选圆边</button>}
    </>}
    {renderPicker && <button type="button" aria-pressed={selecting} onClick={()=>setSelecting(!selecting)}>在三维中选翻边圆边</button>}
    {selecting && renderPicker?.(bind,"翻边圆边选取视口")}
    <div className="feature-grid">
      {quantity("翻边内弯半径 mm",feature.inside_radius as Dimension,v=>update({...feature,inside_radius:v}))}
      {quantity("翻边角度 °",(feature.angle??90) as Dimension,v=>update({...feature,angle:v}))}
      {quantity("切点后直边长度 mm",feature.straight_length as Dimension,v=>update({...feature,straight_length:v}))}
    </div>
    <label className="feature-check"><input type="checkbox" checked={!feature.omit_stock_estimate}
      onChange={e=>update({...feature,omit_stock_estimate:!e.target.checked,unfolded:false})}/>估算等体积毛坯</label>
    <label className="feature-check"><input type="checkbox" disabled={!!feature.omit_stock_estimate} checked={!!feature.unfolded}
      onChange={e=>update({...feature,unfolded:e.target.checked})}/>显示等体积平板毛坯</label>
  </>;
}
