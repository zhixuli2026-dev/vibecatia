import type { ComposerContent } from "./ConversationDraft";
import type { ReferencePick } from "./ConversationReferences";

const names={face:"面",edge:"边",vertex:"顶点",feature:"特征",component:"组件",dimension:"尺寸",cage_edge:"控制棱"};
function describe(p:ReferencePick){
  if(p.kind==="dimension")return `第 ${p.page} 页 · ${p.annotation}`;
  if(p.kind==="cage_edge")return `${p.source} · ${p.vertices.join("–")}`;
  return [p.path?.join("/")??p.source,p.point?.map(v=>Number(v.toFixed(3))).join(", ")].filter(Boolean).join(" · ");
}
export function DraftComparison({label,value}:{label:string;value:ComposerContent|null}){
  const pins=value?[...value.pins,...(value.loose?[value.loose]:[])]:[];
  return <details open><summary>{label}</summary>
    <p>{value?.prompt || (value?"尚未输入文字":"没有待发送内容")}</p>
    {pins.map((p,i)=><div key={i}><strong>{p.name} · 修订 {p.revision}</strong>
      {value?.editTarget===p.kind+"/"+p.id && " · 编辑目标"}
      <ol>{p.picks.map((pick,n)=><li key={n}>{names[pick.kind]} · {describe(pick)}</li>)}</ol></div>)}
    {value?.saveWhenValid && <small>校验通过后直接保存</small>}
    {value?.repair && <small>{value.repair.report.name} · 正在核对修订 {value.repair.report.revision}</small>}
  </details>;
}
