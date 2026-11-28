import { useEffect, useState } from "react";
import type { AnalysisRun, FieldDisplay, ShellResult } from "./analysis";
import type { Api, Point3 } from "./api";

const number = new Intl.NumberFormat("zh-CN",{maximumSignificantDigits:6});

export function ShellRunCard({api,part,runId,active}:{api:Api;part:string;runId:string;active:boolean}) {
  const [run,setRun]=useState<AnalysisRun>();
  const [error,setError]=useState("");
  const path="/projects/"+part+"/analysis-runs/"+runId;
  useEffect(()=>{
    if(!active) return;
    const abort=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    async function refresh() {
      try{
        const response=await api.request(path,{signal:abort.signal});
        const next=await response.json() as AnalysisRun;
        if(abort.signal.aborted) return;
        setRun(next);setError("");
        if(next.status==="queued" || next.status==="running") timer=setTimeout(refresh,1400);
      }catch(e){if(!abort.signal.aborted) setError(e instanceof Error?e.message:String(e));}
    }
    void refresh();
    return ()=>{abort.abort();clearTimeout(timer);};
  },[api,path,active]);
  const m=run?.measurements;
  return <section aria-label="对话壳动力学报告">
    {error && <p role="alert">{error}</p>}
    {run?.error && <p role="alert">{run.error}</p>}
    {run && <p>{({queued:"已排队",running:"求解中",succeeded:"求解完成",failed:"求解失败",cancelled:"已取消"})[run.status]} · 源修订 {run.analysis.part_revision}</p>}
    {m && "kind" in m && <>
      <p>前两阶弯曲频率 {m.flexural_modes.map(n=>number.format(m.modes[n-1].frequency_hz)+" Hz").join(" / ")}</p>
      {m.resonances.map(p=><p key={p.hz}>响应峰 {number.format(p.hz)} Hz · {number.format(p.amplitude_mm)} mm</p>)}
      <button type="button" onClick={()=>void api.download(path+"/result","shell-r"+run?.analysis.part_revision+".json")
        .catch(e=>setError(e instanceof Error?e.message:String(e)))}>下载本轮求解结果</button>
    </>}
  </section>;
}

export function modeField(result:ShellResult, mode:number):FieldDisplay | null {
  const vectors=result.mode_displacements[mode-1];
  if(!vectors) return null;
  const maximum=vectors.reduce((previous,v)=>Math.max(previous,Math.hypot(...v)),0);
  if(!maximum) return null;
  const displacements=vectors.map(v=>v.map(n=>n/maximum) as Point3);
  // Divide the S8R boundary into six triangles, retaining all four midside nodes.
  const faces=[[0,4,7],[4,1,5],[5,2,6],[6,3,7],[4,5,6],[4,6,7]];
  const triangles=result.mesh.elements.flatMap(element=>faces.map(f=>f.map(j=>element[j]-1) as [number,number,number]));
  return {data:{positions:result.mesh.positions,displacements,triangles,stress_mpa:[]},quantity:"displacement",
    maximum:1, scale:result.measurements.span_mm*.07};
}

export function ShellResponse({result,mode,select}:{result:ShellResult;mode:number;select:(n:number)=>void}) {
  const [sample,setSample]=useState(0);
  const {measurements:m,sweep}=result;
  const selected=sweep[Math.min(sample,sweep.length-1)];
  const x=(hz:number)=>48+420*(hz-sweep[0].hz)/(sweep.at(-1)!.hz-sweep[0].hz);
  const ymax=Math.max(...sweep.map(p=>p.amplitude_mm));
  const y=(amplitude:number)=>132-115*amplitude/(ymax || 1);
  function downloadDeck(){
    const url=URL.createObjectURL(new Blob([result.deck],{type:"text/plain"}));
    const a=document.createElement("a"); a.href=url; a.download="shell-r"+result.input.analysis.part_revision+".inp";
    a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return <section aria-label="壳模态与扫频结果">
    <p>{m.span_mm} × {m.width_mm} × {m.thickness_mm} mm · {m.nodes} 节点 · {m.elements} 个 S8R 单元</p>
    <label>三维振型<select aria-label="三维振型" value={mode} onChange={e=>select(Number(e.target.value))}>
      {m.modes.map(v=><option key={v.number} value={v.number}>第 {v.number} 阶 · {number.format(v.frequency_hz)} Hz</option>)}
    </select></label>
    <table><caption>前两阶法向弯曲频率</caption><thead><tr><th>振型</th><th>壳单元 Hz</th><th>梁解析解 Hz</th></tr></thead>
      <tbody>{m.flexural_modes.map((n,i)=><tr key={n}><td>第 {n} 阶</td><td>{number.format(m.modes[n-1].frequency_hz)}</td>
        <td>{number.format(m.beam_reference_hz[i])}</td></tr>)}</tbody></table>
    <svg viewBox="0 0 480 159" width="100%" role="img" aria-label="端部法向频率响应，横轴频率 Hz，纵轴位移幅值 mm">
      <path d="M 48 12 V 132 H 469" fill="none" stroke="currentColor"/>
      <polyline points={sweep.map(p=>x(p.hz)+","+y(p.amplitude_mm)).join(" ")} fill="none" stroke="#16777c" strokeWidth="2"/>
      <circle cx={x(selected.hz)} cy={y(selected.amplitude_mm)} r="3.5" fill="#b34d20"/>
      <g fill="currentColor" fontSize="10"><text x="2" y="18">{number.format(ymax)} mm</text><text x="48" y="148">{sweep[0].hz} Hz</text>
        <text x="468" y="148" textAnchor="end">{sweep.at(-1)!.hz} Hz</text></g>
    </svg>
    <label>扫频采样点<input aria-label="扫频采样点" type="range" min={0} max={sweep.length-1} value={sample} onChange={e=>setSample(Number(e.target.value))}/></label>
    <p>{number.format(selected.hz)} Hz · {number.format(selected.amplitude_mm)} mm · 相位 {number.format(selected.phase_deg)}°</p>
    {m.resonances.map(p=><p key={p.hz}>响应峰 {number.format(p.hz)} Hz · {number.format(p.amplitude_mm)} mm</p>)}
    <button type="button" onClick={downloadDeck}>下载壳网格和求解输入 INP</button>
  </section>;
}
