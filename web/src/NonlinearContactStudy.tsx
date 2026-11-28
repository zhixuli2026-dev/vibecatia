import { useEffect, useState } from "react";
import type { Api, ExportJob, FaceSide, Point3 } from "./api";

type Body = { instance: string; contact: FaceSide; platen: FaceSide; conductivity_w_m_k: number;
  density_kg_m3: number; specific_heat_j_kg_k: number; platen_temperature_c: number };
type Study = { moving: Body & { mooney_rivlin_c10_mpa: number; compressibility_mpa_inv: number };
  stop: Body & { young_modulus_mpa: number; poisson_ratio: number }; clamp_force_n: number; slide_mm: [number, number];
  mesh_sizes_mm: [number, number]; friction_coefficient: number; normal_penalty_mpa_mm: number;
  tangential_penalty_mpa_mm: number; interface_conductance_w_m2_k: number; max_principal_log_strain: number };
type Sample = { time_s: number; stage: "seating" | "clamping" | "sliding"; platen_displacement_mm: Point3;
  normal_reaction_n: number; tangential_reaction_n: number; mean_contact_pressure_mpa: number;
  peak_contact_pressure_mpa: number; interface_heat_flow_w: number; thermal_balance_residual_j: number;
  mechanical_balance_residual_j: number; friction_heat_j: number; maximum_absolute_log_strain: number; strain_position_mm: Point3 };
type MeshReport = { size_mm: number; elements: number; nodes: number; status: "completed" | "strain_limit";
  samples: Sample[]; critical: Pick<Sample, "time_s" | "maximum_absolute_log_strain" | "strain_position_mm"> };
type Report = { revision: number; gap_mm: number; input: Study; runs: [MeshReport, MeshReport];
  refinement_relative_rms: Record<string, number> };
type Job = Omit<ExportJob, "format"> & { document_kind?: string };

const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 5 });
const sides: FaceSide[] = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"];
const stageNames = { seating: "就位", clamping: "夹紧", sliding: "滑动" };
const jobStates = { queued: "排队中", running: "求解中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
const thermal = { conductivity_w_m_k: 1, density_kg_m3: 1000, specific_heat_j_kg_k: 1000 };
const convergenceNames: Record<string, string> = { normal_approach_mm: "法向位移", normal_reaction_n: "法向反力",
  mean_contact_pressure_mpa: "平均压力", tangential_reaction_n: "切向反力", interface_heat_flow_w: "界面热流" };

function Field({ label, value, change, min = 0, max }: {
  label: string; value: number; change: (value: number) => void; min?: number; max?: number;
}) {
  return <label>{label}<input aria-label={label} type="number" required step="any" min={min} max={max}
    value={value} onChange={event => change(event.target.valueAsNumber)} /></label>;
}

function BodyFields({ title, value, change, components }: {
  title: string; value: Body; change: (patch: Partial<Body>) => void; components: { id: string; name: string }[];
}) {
  return <>
    <label>{title}组件<select aria-label={title + "组件"} value={value.instance}
      onChange={event => change({ instance: event.target.value })}>
      {components.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label>
    {([ ["contact", "接触面"], ["platen", "加载面"] ] as const).map(([field, label]) =>
      <label key={field}>{title}{label}<select aria-label={title + label} value={value[field]}
        onChange={event => change({ [field]: event.target.value as FaceSide })}>
        {sides.map(side => <option key={side}>{side}</option>)}
      </select></label>)}
    {([ ["platen_temperature_c", "加载面温度 °C", -273.15], ["conductivity_w_m_k", "热导率 W/(m·K)", 1e-7],
      ["density_kg_m3", "密度 kg/m³", 1e-7], ["specific_heat_j_kg_k", "比热 J/(kg·K)", 1e-7] ] as const)
      .map(([field, label, min]) => <Field key={field} label={`${title} ${label}`} min={min} value={value[field]}
        change={next => change({ [field]: next })} />)}
  </>;
}

export function NonlinearContactStudy({ api, project, assembly, revision, components, editable }: {
  api: Api; project: string; assembly: string; revision: number; components: { id: string; name: string }[]; editable: boolean;
}) {
  const [input, setInput] = useState<Study>(() => ({
    moving: { instance: components[0].id, contact: "-Z", platen: "+Z", platen_temperature_c: 70,
      mooney_rivlin_c10_mpa: 10, compressibility_mpa_inv: 0.02, ...thermal },
    stop: { instance: components[1].id, contact: "+Z", platen: "-Z", platen_temperature_c: 20,
      young_modulus_mpa: 3000, poisson_ratio: 0.3, ...thermal },
    clamp_force_n: 50, slide_mm: [0.35, 0], mesh_sizes_mm: [1.25, 0.85], friction_coefficient: 0.22,
    normal_penalty_mpa_mm: 1000, tangential_penalty_mpa_mm: 200, interface_conductance_w_m2_k: 500,
    max_principal_log_strain: 0.5,
  }));
  const [open, setOpen] = useState(false);
  const [sent, setSent] = useState(0);
  const [selected, setSelected] = useState("");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [grid, setGrid] = useState<0 | 1>(1);
  const [step, setStep] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const root = `/projects/${project}`;
  const endpoint = `${root}/export-jobs`;

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    let timeout: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const response = await api.request(endpoint, { signal: controller.signal });
        const list = (await response.json() as Job[]).filter(job => job.document_kind === "contact-fe" &&
          job.document_id === assembly && job.revision === revision);
        setJobs(list);
        if (list.some(job => job.status === "queued" || job.status === "running")) timeout = setTimeout(refresh, 1250);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure));
      }
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timeout); };
  }, [api, endpoint, assembly, revision, open, sent]);

  const job = jobs.find(item => item.id === selected);
  const finished = job?.status === "succeeded";
  useEffect(() => {
    if (!finished) return;
    const controller = new AbortController();
    api.request(`${endpoint}/${selected}/file`, { signal: controller.signal }).then(response => response.json())
      .then(next => { if (!controller.signal.aborted) { setReport(next); setStep(null); } })
      .catch(failure => { if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure)); });
    return () => controller.abort();
  }, [api, endpoint, selected, finished]);

  async function start() {
    setBusy(true); setReport(null); setError("");
    try {
      const job = await api.json<Job>(`${root}/document-export-jobs`, { command_id: crypto.randomUUID(),
        delivery: { kind: "contact-fe", format: "json", document_id: assembly, revision, study: input } });
      setJobs(previous => [job, ...previous]); setSelected(job.id); setSent(value => value + 1);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally { setBusy(false); }
  }

  async function cancel() {
    try {
      await api.json(`${endpoint}/${selected}/cancel`, {});
      setSent(value => value + 1);
    } catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
  }

  const valid = input.moving.instance !== input.stop.instance && input.moving.contact !== input.moving.platen &&
    input.stop.contact !== input.stop.platen && input.mesh_sizes_mm[0] > input.mesh_sizes_mm[1] && input.slide_mm.some(Boolean);
  const running = job?.status === "queued" || job?.status === "running";
  const fine = report?.runs[grid];
  const sample = fine ? fine.samples[step ?? fine.samples.length - 1] : null;

  return <details className="inspection-card" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>三维有限形变接触</summary>
    <form className="inspection-form" onSubmit={event => { event.preventDefault(); void start(); }}>
      <fieldset disabled={!editable || busy || running}>
        <fieldset className="drawing-note"><legend>滑块 · Neo-Hooke</legend>
          <BodyFields title="滑块" value={input.moving} components={components}
            change={patch => setInput(current => ({ ...current, moving: { ...current.moving, ...patch } }))} />
          <Field label="滑块 C10 MPa" min={1e-6} value={input.moving.mooney_rivlin_c10_mpa}
            change={mooney_rivlin_c10_mpa => setInput(current => ({ ...current, moving: { ...current.moving, mooney_rivlin_c10_mpa } }))} />
          <Field label="滑块 D1 1/MPa" min={1e-6} value={input.moving.compressibility_mpa_inv}
            change={compressibility_mpa_inv => setInput(current => ({ ...current, moving: { ...current.moving, compressibility_mpa_inv } }))} />
        </fieldset>
        <fieldset className="drawing-note"><legend>支座 · 弹性</legend>
          <BodyFields title="支座" value={input.stop} components={components}
            change={patch => setInput(current => ({ ...current, stop: { ...current.stop, ...patch } }))} />
          <Field label="支座弹性模量 MPa" min={1e-6} value={input.stop.young_modulus_mpa}
            change={young_modulus_mpa => setInput(current => ({ ...current, stop: { ...current.stop, young_modulus_mpa } }))} />
          <Field label="支座泊松比" max={0.498} value={input.stop.poisson_ratio}
            change={poisson_ratio => setInput(current => ({ ...current, stop: { ...current.stop, poisson_ratio } }))} />
        </fieldset>
        {([ ["clamp_force_n", "夹紧力 N", 1e-6], ["friction_coefficient", "接触摩擦系数", 0],
          ["normal_penalty_mpa_mm", "法向罚刚度 MPa/mm", 1e-6], ["tangential_penalty_mpa_mm", "切向罚刚度 MPa/mm", 1e-6],
          ["interface_conductance_w_m2_k", "界面热导 W/(m²·K)", 0],
          ["max_principal_log_strain", "绝对主对数应变限值", 1e-6] ] as const).map(([field, label, min]) =>
          <Field key={field} label={label} min={min} value={input[field]}
            change={value => setInput(current => ({ ...current, [field]: value }))} />)}
        {([ ["slide_mm", 0, "接触系 X 滑动 mm", -1000], ["slide_mm", 1, "接触系 Y 滑动 mm", -1000],
          ["mesh_sizes_mm", 0, "粗网格 mm", 0.01], ["mesh_sizes_mm", 1, "细网格 mm", 0.01] ] as const)
          .map(([field, axis, label, min]) => <Field key={label} label={label} min={min} value={input[field][axis]}
            change={value => setInput(current => ({ ...current,
              [field]: axis === 0 ? [value, current[field][1]] : [current[field][0], value] }))} />)}
        <button disabled={!valid || busy}>求解两级接触网格</button>
      </fieldset>
    </form>
    {jobs.length > 0 && <label>求解历史<select aria-label="三维接触求解历史" value={selected} onChange={event => {
      setSelected(event.target.value); setReport(null); setError("");
    }}><option value="">选择求解任务</option>{jobs.map(item => <option key={item.id} value={item.id}>
      {jobStates[item.status]} · {item.id.slice(0, 8)}
    </option>)}</select></label>}
    {running && <p role="status">{jobStates[job.status]} · 修订 {revision}</p>}
    {running && editable && <button type="button" onClick={() => void cancel()}>取消接触求解</button>}
    {(error || job?.error) && <p role="alert">{error || job?.error}</p>}
    {report && fine && sample && <div className="inspection-form" aria-label="三维接触求解结果">
      <p role="status">修订 {report.revision} · 夹紧力 {number.format(report.input.clamp_force_n)} N · 初始间隙 {number.format(report.gap_mm)} mm</p>
      <label>计算网格<select value={grid} onChange={event => { setGrid(event.target.value === "0" ? 0 : 1); setStep(null); }}>
        <option value={0}>粗网格</option><option value={1}>细网格</option>
      </select></label>
      <p>{fine.elements} 个单元 · {fine.nodes} 个节点 · {fine.status === "strain_limit" ? "应变超限" : "应变在限值内"}</p>
      <p>最大主对数应变 {number.format(fine.critical.maximum_absolute_log_strain)} · {number.format(fine.critical.time_s)} s ·
        {fine.critical.strain_position_mm.map(value => number.format(value)).join(" / ")} mm</p>
      <label>时间增量<input type="range" aria-label="三维接触时间增量" min={0} max={fine.samples.length - 1} step={1}
        value={step ?? fine.samples.length - 1} onChange={event => setStep(event.target.valueAsNumber)} /></label>
      <p>{stageNames[sample.stage]} · {number.format(sample.time_s)} s</p>
      <dl>
        <div><dt>加载板位移 mm</dt><dd>{sample.platen_displacement_mm.map(value => number.format(value)).join(" / ")}</dd></div>
        <div><dt>法向 / 切向反力 N</dt><dd>{number.format(sample.normal_reaction_n)} / {number.format(sample.tangential_reaction_n)}</dd></div>
        <div><dt>平均 / 峰值压力 MPa</dt><dd>{number.format(sample.mean_contact_pressure_mpa)} / {number.format(sample.peak_contact_pressure_mpa)}</dd></div>
        <div><dt>界面热流 W</dt><dd>{number.format(sample.interface_heat_flow_w)}</dd></div>
        <div><dt>累积摩擦热 J</dt><dd>{number.format(sample.friction_heat_j)}</dd></div>
        <div><dt>热量平衡残差 J</dt><dd>{sample.thermal_balance_residual_j.toExponential(3)}</dd></div>
        <div><dt>机械功平衡残差 J</dt><dd>{sample.mechanical_balance_residual_j.toExponential(3)}</dd></div>
      </dl>
      <details><summary>网格细化差异</summary><dl>
        {Object.entries(report.refinement_relative_rms).map(([key, value]) =>
          <div key={key}><dt>{convergenceNames[key]}</dt><dd>{number.format(value * 100)}%</dd></div>)}
      </dl></details>
      <button type="button" onClick={() => void api.download(`${endpoint}/${selected}/file`, `contact-fe-${revision}.json`)
        .catch(failure => setError(String(failure)))}>下载三维接触报告 JSON</button>
    </div>}
  </details>;
}
