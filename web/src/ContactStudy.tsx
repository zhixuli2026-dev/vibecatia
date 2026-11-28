import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import type { Api } from "./api";

type Plane = { instance: string; side: string };
type Material = { modulus_mpa: number; depth_mm: number; heat_capacity_j_k: number; temperature_c: number;
  thermal_cells?: number; conductivity_w_m_k?: number };
type Input = { moving: Plane; stop: Plane; moving_material: Material; stop_material: Material;
  mass_kg: number; initial_speed_mm_s: number; force_n: number; damping_ns_mm2: number; guide_friction: number;
  guide_preload_n: number; conductance_w_k: number; duration_s: number; sample_step_s: number; heat_share_moving: number };
type Sample = { time_s: number; travel_mm: number; speed_mm_s: number; reaction_n: number; pressure_mpa: number;
  moving_temperature_c: number; stop_temperature_c: number; energy_residual_j: number; momentum_residual_ns: number;
  moving_surface_c: number; stop_surface_c: number; moving_cells_c: number[]; stop_cells_c: number[];
  thermal_residual_j: number; contact_heat_j: number; guide_heat_j: number; external_work_j: number };
export type ContactSummary = { revision: number; input: Input; gap_mm: number; area_mm2: number; stiffness_n_mm: number;
  impact_times_s: number[]; sampled_peak_reaction_n: number; moving_surface_c: number; stop_surface_c: number };
type Report = Omit<ContactSummary, "moving_surface_c" | "stop_surface_c"> & { assembly_id: string; samples: Sample[];
  thermal_depths_mm: { moving: number[]; stop: number[] } };

const sides = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"];
const material = { modulus_mpa: 2000, depth_mm: 10, heat_capacity_j_k: 760, temperature_c: 20 };
const materialFields = [["modulus_mpa", "弹性模量 MPa", 0.01, 1000000], ["depth_mm", "有效受压深度 mm", 0.01, 10000],
  ["heat_capacity_j_k", "热容 J/K", 0.001, 10000000], ["temperature_c", "初始温度 °C", -273.15, 2000]] as const;
const fields = [["mass_kg", "运动质量 kg", 0.001, 100000], ["initial_speed_mm_s", "初始速度 mm/s", -100000, 100000],
  ["force_n", "轴向外力 N", -1000000, 1000000], ["damping_ns_mm2", "接触阻尼 N·s/mm²", 0, 1000],
  ["guide_friction", "导轨摩擦系数", 0, 2], ["guide_preload_n", "导轨预紧力 N", 0, 1000000],
  ["conductance_w_k", "接触热导 W/K", 0, 100000], ["heat_share_moving", "滑块吸收耗散热比例", 0, 1],
  ["duration_s", "模拟时长 s", 0.00001, 30], ["sample_step_s", "采样间隔 s", 0.000001, 10]] as const;
const metrics = { reaction_n: "接触反力 N", travel_mm: "滑块位移 mm", speed_mm_s: "滑块速度 mm/s",
  moving_temperature_c: "滑块温度 °C", stop_temperature_c: "止挡温度 °C",
  moving_surface_c: "滑块接触面温度 °C", stop_surface_c: "止挡接触面温度 °C" };
type Metric = keyof typeof metrics;
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 6 });

function NumberField({ label, value, change, min, max, step = "any" }: {
  label: string; value: number; change: (value: number) => void; min: number; max: number; step?: "any" | 1;
}) {
  return <label>{label}<input aria-label={label} required type="number" value={value} step={step} min={min} max={max}
    onChange={event => change(event.target.valueAsNumber || 0)} /></label>;
}

function SeriesPlot({ samples, metric, index }: { samples: Sample[]; metric: Metric; index: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const node = canvas.current;
    const ctx = node?.getContext("2d");
    if (!node || !ctx) return;
    const { width, height } = node;
    const values = samples.map(sample => sample[metric]), low = Math.min(...values), high = Math.max(...values);
    const top = 20, left = 68, bottom = height - 28, right = width - 18;
    const x = (i: number) => left + (right - left) * i / (samples.length - 1);
    const y = (value: number) => high > low ? bottom - (value - low) * (bottom - top) / (high - low) : (bottom + top) / 2;
    const color = getComputedStyle(node);
    ctx.clearRect(0, 0, width, height);
    ctx.strokeStyle = color.color;
    ctx.fillStyle = color.color;
    ctx.font = "12px sans-serif";
    ctx.strokeRect(left, top, right - left, bottom - top);
    ctx.fillText(number.format(high), 5, top + 4);
    if (high > low) ctx.fillText(number.format(low), 5, bottom);
    ctx.fillText("0", left, height - 7);
    ctx.fillText(number.format(samples.at(-1)!.time_s) + " s", right - 45, height - 7);
    ctx.strokeStyle = color.getPropertyValue("--accent").trim() || "#146475";
    ctx.beginPath();
    ctx.moveTo(x(0), y(values[0]));
    for (let i = 1; i < values.length; i += 1) ctx.lineTo(x(i), y(values[i]));
    ctx.stroke();
    ctx.fillStyle = ctx.strokeStyle;
    ctx.beginPath();
    ctx.arc(x(index), y(values[index]), 4, 0, Math.PI * 2);
    ctx.fill();
  }, [samples, metric, index]);
  return <canvas ref={canvas} width={520} height={175} className="section-plot" role="img" aria-label={metrics[metric] + "时间曲线"} />;
}

function saveReport(report: Report) {
  const fields = Object.keys(report.samples[0]) as (keyof Sample)[];
  const input = JSON.stringify(report.input).replaceAll('"', '""');
  const csv = ["assembly_id,revision,input", `${report.assembly_id},${report.revision},"${input}"`,
    fields.join(","), ...report.samples.map(sample => fields.map(key => Array.isArray(sample[key])
      ? `"${JSON.stringify(sample[key])}"` : sample[key]).join(","))].join("\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `contact-r${report.revision}.csv`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ContactResult({ result, api, endpoint }: { result: ContactSummary; api: Api; endpoint: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const impact = result.impact_times_s[0];
  async function download() {
    setBusy(true); setError("");
    try {
      saveReport(await api.json<Report>(endpoint + `/revisions/${result.revision}/contact`, result.input));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }
  return <section className="conversation-measurements" aria-label="滑块接触分析">
    <h2>{result.input.moving.instance} {result.input.moving.side} → {result.input.stop.instance} {result.input.stop.side}</h2>
    <p>装配修订 {result.revision}</p>
    <dl>
      <div><dt>初始间隙</dt><dd>{number.format(result.gap_mm)} mm</dd></div>
      <div><dt>接触面积</dt><dd>{number.format(result.area_mm2)} mm²</dd></div>
      <div><dt>首撞</dt><dd>{impact === undefined ? "时段内无碰撞" : `${number.format(impact)} s`}</dd></div>
      <div><dt>反力样点峰值</dt><dd>{number.format(result.sampled_peak_reaction_n)} N</dd></div>
      <div><dt>末时刻两侧接触面温度</dt><dd>{number.format(result.moving_surface_c)} / {number.format(result.stop_surface_c)} °C</dd></div>
    </dl>
    <button type="button" disabled={busy} onClick={() => void download()}>{busy ? "正在重算接触结果" : "下载接触结果 CSV"}</button>
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}

export function ContactStudy({ components, api, endpoint, disabled }: {
  components: { id: string; name: string }[]; api: Api; endpoint: string; disabled: boolean;
}) {
  const [input, setInput] = useState<Input>(() => ({ moving: { instance: components[0].id, side: "+Z" },
    stop: { instance: components[1].id, side: "-Z" }, moving_material: material, stop_material: material,
    mass_kg: 1, initial_speed_mm_s: 100, force_n: 0, damping_ns_mm2: 0, guide_friction: 0,
    guide_preload_n: 0, conductance_w_k: 0, heat_share_moving: 0.5, duration_s: 0.05, sample_step_s: 0.0005 }));
  const [report, setReport] = useState<Report | null>(null);
  const [metric, setMetric] = useState<Metric>("reaction_n");
  const [index, setIndex] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function change(patch: Partial<Input>) {
    setInput(previous => ({ ...previous, ...patch }));
    setReport(null); setError("");
  }

  async function run(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setReport(null); setError("");
    try {
      setReport(await api.json<Report>(endpoint + "/contact", input));
      setIndex(0);
    } catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  const sample = report?.samples[index];
  return <details className="inspection-card">
    <summary>滑块接触动力与温升</summary>
    <form className="inspection-form" onSubmit={run}>
      <fieldset disabled={disabled || busy}>
        {(["moving", "stop"] as const).map(position => {
          const label = position === "moving" ? "滑块" : "止挡";
          const plane = input[position], key = position === "moving" ? "moving_material" : "stop_material";
          return <fieldset className="drawing-note" key={position}><legend>{label}</legend>
            <label>组件<select aria-label={label + "组件"} value={plane.instance}
              onChange={event => change({ [position]: { ...plane, instance: event.target.value } })}>
              {components.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <label>局部接触面<select aria-label={label + "局部接触面"} value={plane.side}
              onChange={event => change({ [position]: { ...plane, side: event.target.value } })}>
              {sides.map(side => <option key={side}>{side}</option>)}</select></label>
            {materialFields.map(([field, title, min, max]) => <NumberField key={field} label={label + " " + title}
              min={min} max={max} value={input[key][field]} change={value => change({ [key]: { ...input[key], [field]: value } })} />)}
            <NumberField label={label + " 厚度方向热网格数"} min={1} max={24} step={1} value={input[key].thermal_cells ?? 1}
              change={thermal_cells => change({ [key]: { ...input[key], thermal_cells,
                conductivity_w_m_k: thermal_cells > 1 ? input[key].conductivity_w_m_k ?? 50 : undefined } })} />
            {(input[key].thermal_cells ?? 1) > 1 && <NumberField label={label + " 热导率 W/(m·K)"}
              min={0.001} max={10000} value={input[key].conductivity_w_m_k ?? 50}
              change={conductivity_w_m_k => change({ [key]: { ...input[key], conductivity_w_m_k } })} />}
          </fieldset>;
        })}
        {fields.map(([field, label, min, max]) => <NumberField key={field} label={label} min={min} max={max} value={input[field]}
          change={value => change({ [field]: value })} />)}
        <button disabled={input.moving.instance === input.stop.instance}>{busy ? "求解中" : "计算接触响应"}</button>
      </fieldset>
    </form>
    {error && <p role="alert">{error}</p>}
    {report && sample && <div className="inspection-form">
      <div role="status">
        <p>装配修订 {report.revision} · 初始间隙 {number.format(report.gap_mm)} mm · 接触面积 {number.format(report.area_mm2)} mm²</p>
        <p>{report.impact_times_s.length ? "首次接触 " + number.format(report.impact_times_s[0]) + " s" : "记录时长内无接触"} · 峰值采样反力 {number.format(report.sampled_peak_reaction_n)} N</p>
      </div>
      <label>显示曲线<select aria-label="显示曲线" value={metric} onChange={event => setMetric(event.target.value as Metric)}>
        {Object.entries(metrics).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <SeriesPlot samples={report.samples} metric={metric} index={index} />
      <label>采样位置<input type="range" aria-label="接触采样位置" min={0} max={report.samples.length - 1} step={1}
        value={index} onChange={event => setIndex(event.target.valueAsNumber)} /></label>
      <p>{number.format(sample.time_s)} s · {metrics[metric]} · {number.format(sample[metric])}</p>
      {sample.moving_cells_c.length + sample.stop_cells_c.length > 2 && <details>
        <summary>按深度查看温度</summary>
        <table aria-label="厚度方向温度"><thead><tr><th>组件</th><th>距接触面 mm</th><th>单元温度 °C</th></tr></thead>
          <tbody>{(["moving", "stop"] as const).flatMap(position => report.thermal_depths_mm[position].map((depth, i) =>
            <tr key={`${position}-${i}`}><td>{position === "moving" ? "滑块" : "止挡"}</td>
              <td>{number.format(depth)}</td><td>{number.format(sample[`${position}_cells_c`][i])}</td></tr>))}</tbody>
        </table>
      </details>}
      <button type="button" onClick={() => saveReport(report)}>下载接触结果 CSV</button>
    </div>}
  </details>;
}
