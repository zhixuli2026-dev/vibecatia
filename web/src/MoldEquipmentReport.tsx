import type { MoldEquipmentReport as Report, Point3 } from "./api";

const decimal = new Intl.NumberFormat("zh-CN",{maximumFractionDigits:3});
const mm = (value:number)=>decimal.format(value)+" mm";

export function MoldEquipmentReport({report,locate,revision}:{
  report:Report;locate?:(p:Point3,label:string)=>void;revision?:number;
}) {
  return <section className="measurements" aria-label="模架校核">
    <h3>{report.series} · {report.status==="clear"?"模架校核通过":"模架有冲突"}</h3>
    <p>开模 {mm(report.opening_mm)}，顶出 {mm(report.ejection_stroke_mm)}。顶针与打开的凹模最小净距 {mm(report.min_opened_cavity_gap_mm)}。</p>
    {report.issues.map((issue,i)=><p key={i}><strong>{issue.first} / {issue.second}</strong> · {issue.reason}
      {issue.gap_mm!==undefined && " 净距 "+mm(issue.gap_mm)}
      {!!issue.overlap_mm3 && "，重叠 "+decimal.format(issue.overlap_mm3)+" mm³"}
      {locate && issue.world_point_mm && <button type="button" onClick={()=>locate(issue.world_point_mm!,issue.first+" / "+issue.second)}>定位 {issue.first} / {issue.second}</button>}
    </p>)}
    <dl>{Object.entries(report.ejectors).map(([id,pin])=><div key={id}><dt>{id}</dt><dd>
      接触处厚度 {mm(pin.wall_mm)} · 开模净距 {mm(pin.opened_cavity.gap_mm)}
      {locate && <button type="button" onClick={()=>locate(pin.tip_mm,id)}>定位 {id}</button>}</dd></div>)}</dl>
    {Object.entries(report.circuits).map(([id,circuit])=><details key={id}><summary>
      {id} · {circuit.half==="core"?"凸模":"凹模"} · {circuit.connected?"已连通":"未连通"} · {mm(circuit.length_mm)}</summary>
      <dl>{circuit.pin_checks.map(check=><div key={check.first}><dt>{check.first}</dt><dd>
        轴距 {mm(check.axis_distance_mm)} · 顶出净距 {mm(check.gap_mm)} · 闭模孔间钢壁 {mm(check.steel_web_mm)}
      </dd></div>)}</dl></details>)}
    {report.feed && <p>主浇道至浇口{report.feed.connected?"已连通":"未连通"}</p>}
    <details><summary>模架明细 · {report.bom.length} 件{revision ? " · 修订 "+revision : ""}</summary>
      <table><thead><tr><th>件号</th><th>数量</th><th>外形 mm</th></tr></thead>
        <tbody>{report.bom.map(row=><tr key={row.id}><td>{row.id}</td><td>{row.quantity}</td><td>
          {row.size_mm.map(value=>decimal.format(value)).join(" × ")}</td></tr>)}</tbody></table>
    </details>
  </section>;
}
