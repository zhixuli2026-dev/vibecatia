import { useState } from "react";
import type { BeamAxis, DesignExperiment, Document, ExperimentReport, ParameterUnit, ParameterValue } from "./api";

const axes: BeamAxis[] = ["X", "Y", "Z"];
const units = ["mm", "cm", "m", "inch", "deg", "rad", "scalar"];

function valueText(value: ParameterValue) {
  if (typeof value === "number") return String(value);
  return "expression" in value ? "=" + value.expression : value.value + " " + value.unit;
}

function parseLevel(raw: string, basis: ParameterValue): ParameterValue {
  const text = raw.trim();
  if (text.startsWith("=") && text.length > 1) return {expression: text.slice(1)};
  const match = /^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)\s*([a-z]+)?$/i.exec(text);
  if (!match || !Number.isFinite(Number(match[1]))) throw Error("请输入数值、带单位的数值或以 = 开始的公式。");
  const unit = match[2] || (typeof basis === "object" && "unit" in basis ? basis.unit : undefined);
  if (unit && !units.includes(unit)) throw Error("不支持的试验水平单位 " + unit);
  return unit ? {value: Number(match[1]), unit: unit as ParameterUnit} : Number(match[1]);
}

export function TrialTable({report}: {report: ExperimentReport}) {
  const numeric = (value?: number) => value == null ? "—" : Number(value.toPrecision(6)).toString();
  return <section aria-label="设计试验结果">
    <p>规则 {report.rule_version} · {report.trials.length} 组 · {report.winner ? "最低质量可行组合 #" + report.winner : "没有可行组合"}</p>
    <div style={{overflowX:"auto"}}><table><thead><tr><th>组合</th><th>配置与水平</th><th>质量 kg</th>
      <th>应力 MPa</th><th>末端挠度 mm</th><th>校核</th></tr></thead>
      <tbody>{report.trials.map(row=><tr key={row.trial}><th scope="row">#{row.trial}</th>
        <td>{row.configuration || "基础"} · {Object.entries(row.levels).map(([key,v])=>key+"="+valueText(v)).join("，")}</td>
        <td>{numeric(row.mass_kg)}</td><td>{numeric(row.bending_stress_mpa)}</td><td>{numeric(row.tip_deflection_mm)}</td>
        <td>{row.status === "feasible" ? "可行" : row.reasons.join("、")}</td></tr>)}</tbody></table></div>
  </section>;
}

type Props = {document: Document; reports?: Record<string, ExperimentReport>; canAdopt: boolean; disabled: boolean;
  change: (items: DesignExperiment[])=>void; adopt: (id: string)=>void};

export function DesignExperiments(props: Props) {
  const studies = props.document.experiments ?? [];
  const [selected, select] = useState(studies[0]?.id ?? "");
  const study = studies.find(item => item.id === selected);
  return <details className="inspection-card"><summary>设计试验与质量优化</summary>
    <label>编辑试验<select aria-label="编辑试验" value={study?.id ?? ""} onChange={e=>select(e.target.value)}>
      <option value="">新建试验</option>{studies.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
    <ExperimentEditor key={JSON.stringify(study) ?? "new"} {...props} study={study}
      submit={item=>{props.change([...studies.filter(s=>s.id!==item.id), item]);select(item.id);}}/>
    {study && <button type="button" disabled={props.disabled} onClick={()=>{props.change(studies.filter(s=>s.id!==study.id));select("");}}>移除试验</button>}
    {study && props.reports?.[study.id] && <><TrialTable report={props.reports[study.id]}/>
      <button type="button" disabled={props.disabled || !props.canAdopt || !props.reports[study.id].winner}
        onClick={()=>props.adopt(study.id)}>将最优组合设为活动配置</button></>}
  </details>;
}

function ExperimentEditor({document, disabled, study, submit}: Props & {study?: DesignExperiment; submit: (study: DesignExperiment)=>void}) {
  const parameters = Object.keys(document.parameters);
  const [name, setName] = useState(study?.name ?? "支架质量优化");
  const [version, setVersion] = useState(study?.rule_version ?? "R1");
  const [factors, setFactors] = useState(study?.factors.map(f=>({key:f.parameter, levels:f.levels.map(valueText).join(", ")}))
    ?? [{key:parameters[0] ?? "", levels:""}]);
  const [configs,setConfigs] = useState(study?.configurations ?? []);
  const [rule,setRule] = useState<DesignExperiment["cantilever"]>(study?.cantilever ??
    {span_axis:"Z",load_axis:"Y",end_force_n:30,allowable_mpa:40});
  const [error,setError] = useState("");
  function save() {
    try {
      const definitions = factors.map(f=>{
        const levels = f.levels.split(/[,，]/).map(v=>parseLevel(v,document.parameters[f.key]));
        if (levels.length < 2) throw Error("每个试验因素至少需要两个水平。");
        return {parameter:f.key, levels};
      });
      if (definitions.some(f=>!f.parameter) || new Set(factors.map(f=>f.key)).size !== factors.length) throw Error("为每个因素选择独立的参数。");
      if (!name.trim() || !version.trim() || rule.load_axis === rule.span_axis || !(rule.end_force_n>0 && rule.allowable_mpa>0))
        throw Error("请填写试验名称、规则版次、正的载荷和应力限值，并选取相互垂直的轴。");
      submit({id:study?.id ?? "study-"+crypto.randomUUID().slice(0,8),name,rule_version:version,
        factors:definitions,configurations:configs,cantilever:rule});
      setError("");
    } catch (err) {setError(err instanceof Error ? err.message : String(err));}
  }
  return <fieldset disabled={disabled}><legend>等截面悬臂梁的端部横向载荷</legend>
    <label>试验名称<input value={name} onChange={e=>setName(e.target.value)}/></label>
    <label>规则版次<input value={version} onChange={e=>setVersion(e.target.value)}/></label>
    {factors.map((f,i)=><div key={i}>
      <label>因素 {i+1} 参数<select aria-label={`因素 ${i+1} 参数`} value={f.key} onChange={e=>setFactors(factors.map((v,j)=>i===j?{...v,key:e.target.value}:v))}>
        {parameters.map(p=><option key={p}>{p}</option>)}</select></label>
      <label>因素 {i+1} 水平<input value={f.levels} placeholder="2 mm, 4 mm, 6 mm" onChange={e=>setFactors(factors.map((v,j)=>i===j?{...v,levels:e.target.value}:v))}/></label>
      {factors.length>1 && <button type="button" onClick={()=>setFactors(factors.filter((_,j)=>j!==i))}>移除因素 {i+1}</button>}
    </div>)}
    {factors.length<Math.min(parameters.length,4) && <button type="button" onClick={()=>setFactors([...factors,
      {key:parameters.find(p=>!factors.some(f=>f.key===p)) ?? "",levels:""}])}>追加因素</button>}
    <fieldset><legend>参与试验的配置（留空使用基础配置）</legend>{Object.keys(document.configurations ?? {}).map(c=><label key={c}>
      <input type="checkbox" checked={configs.includes(c)} onChange={e=>setConfigs(e.target.checked?[...configs,c]:configs.filter(k=>k!==c))}/>{c}</label>)}</fieldset>
    {(["span_axis","load_axis"] as const).map((key,i)=><label key={key}>{i?"载荷方向":"梁轴方向"}
      <select aria-label={i?"载荷方向":"梁轴方向"} value={rule[key]} onChange={e=>setRule({...rule,[key]:e.target.value})}>{axes.map(a=><option key={a}>{a}</option>)}</select></label>)}
    <label>端部载荷 N<input type="number" min="0" value={rule.end_force_n} onChange={e=>setRule({...rule,end_force_n:Number(e.target.value)})}/></label>
    <label>许用应力 MPa<input type="number" min="0" value={rule.allowable_mpa} onChange={e=>setRule({...rule,allowable_mpa:Number(e.target.value)})}/></label>
    <label>挠度上限 mm（可选）<input type="number" min="0" value={rule.deflection_limit_mm ?? ""} onChange={e=>setRule({...rule,deflection_limit_mm:e.target.value?Number(e.target.value):null})}/></label>
    <button type="button" disabled={!parameters.length} onClick={save}>将试验写入零件草稿</button>
    {!parameters.length && <p>请先添加驱动零件尺寸的参数。</p>}{error && <p role="alert">{error}</p>}
  </fieldset>;
}
