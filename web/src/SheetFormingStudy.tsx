import { useEffect, useRef, useState } from "react";
import { strFromU8, unzipSync } from "three/addons/libs/fflate.module.js";
import type { Api, ExportJob, Point3 } from "./api";

type Material = { name: string; rolling_direction: "X" | "Y"; young_mpa: number; poisson: number; yield_mpa: number;
  hardening_mpa: number; plastic_strain_ratios: [number, number, number]; forming_limit: [number, number][] };
type Tool = { punch_width_mm: number; punch_radius_mm: number; die_opening_mm: number; die_radius_mm: number;
  stroke_mm: number; clamp_length_mm: number; friction: number };
type State = { min_thickness_mm: number; maximum_thinning_fraction: number; minimum_thickness_position_mm: Point3;
  forming_limit_exceeded: { position_mm: Point3; major_log_strain: number; ratio: number }[];
  outside_forming_limit_curve: unknown[]; centerline_mm: Point3[]; centerline_relative_height_mm: number[];
  centerline_thickness_mm: number[] };
type Report = { revision: number; blank_size_mm: Point3; input: { material: Material; tool: Tool };
  loaded: State; released: State; springback_mm: number; springback_position_mm: Point3; maximum_tool_force_n: number };
type Job = Omit<ExportJob, "format"> & { document_kind?: string };

const status = { queued: "排队中", running: "求解中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
const pending = (job: Job | undefined) => job?.status === "queued" || job?.status === "running";
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 5 });
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

function Field({ label, value, change, min, max, step = "any" }: {
  label: string; value: number; change: (value: number) => void; min?: number; max?: number; step?: number | "any";
}) {
  return <label>{label}<input aria-label={label} type="number" required step={step} min={min} max={max}
    value={Number.isFinite(value) ? value : ""} onChange={event => change(event.target.valueAsNumber)} /></label>;
}

function Profile({ report, thickness }: { report: Report; thickness: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const node = canvas.current, ctx = node?.getContext("2d");
    if (!node || !ctx) return;
    const key = thickness ? "centerline_thickness_mm" : "centerline_relative_height_mm";
    const series = [report.loaded[key], report.released[key]];
    const min = Math.min(...series.flat()), max = Math.max(...series.flat());
    const span = Math.max(max - min, 1e-6), { width, height } = node;
    const left = 75, top = 18, right = width - 12, bottom = height - 23;
    const style = getComputedStyle(node);
    ctx.clearRect(0, 0, width, height);
    ctx.strokeStyle = ctx.fillStyle = style.color;
    ctx.font = "12px sans-serif";
    ctx.strokeRect(left, top, right - left, bottom - top);
    ctx.fillText(number.format(max), 4, top + 4);
    ctx.fillText(number.format(min), 4, bottom);
    ctx.fillText("毛坯 X 方向", left, height - 5);
    series.forEach((samples, plot) => {
      ctx.setLineDash(plot ? [6, 4] : []);
      ctx.strokeStyle = plot ? style.color : style.getPropertyValue("--accent").trim() || "#146475";
      ctx.beginPath();
      for (let i = 0; i < samples.length; i++) {
        const x = left + (right - left) * i / (samples.length - 1);
        const y = bottom - (samples[i] - min) * (bottom - top) / span;
        if (!i) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    });
    ctx.setLineDash([]);
  }, [report, thickness]);
  return <canvas ref={canvas} width={492} height={160} className="section-plot" role="img"
    aria-label={thickness ? "成形前后中心线厚度" : "落模和卸载轮廓"} />;
}

export function SheetFormingStudy({ api, project, revision, body, enabled, editable }: {
  api: Api; project: string; revision: number; body: string; enabled: boolean; editable: boolean;
}) {
  const [material, setMaterial] = useState<Material>({ name: "轧制铝样件", rolling_direction: "X", young_mpa: 70000,
    poisson: 0.32, yield_mpa: 180, hardening_mpa: 2000, plastic_strain_ratios: [1.7, 1.1, 2.2],
    forming_limit: [[-0.25, 0.4], [0, 0.06], [0.25, 0.4]] });
  const [tool, setTool] = useState<Tool>({ punch_width_mm: 9, punch_radius_mm: 2, die_opening_mm: 12,
    die_radius_mm: 2, stroke_mm: 3, clamp_length_mm: 3, friction: 0.08 });
  const [size, setSize] = useState(1.3);
  const [layers, setLayers] = useState(3);
  const [open, setOpen] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selection, setSelection] = useState("");
  const [artifact, setArtifact] = useState<{ report: Report; dxf: Uint8Array }>();
  const [change, refresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [thickness, setThickness] = useState(false);
  const base = `/projects/${project}`;
  const endpoint = `${base}/export-jobs`;
  const job = jobs.find(item => item.id === selection);

  useEffect(() => {
    if (!open || !enabled) return;
    const stop = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function list() {
      try {
        const response = await api.request(endpoint, { signal: stop.signal });
        const rows = (await response.json() as Job[]).filter(item => item.document_kind === "sheet-forming");
        if (stop.signal.aborted) return;
        setJobs(rows);
        if (rows.some(pending)) timer = setTimeout(list, 1250);
      } catch (failure) { if (!stop.signal.aborted) setError(message(failure)); }
    }
    void list();
    return () => { stop.abort(); clearTimeout(timer); };
  }, [api, endpoint, open, enabled, change]);

  const ready = job?.status === "succeeded";
  useEffect(() => {
    if (!ready) return;
    const stop = new AbortController();
    api.request(`${endpoint}/${selection}/file`, { signal: stop.signal }).then(response => response.arrayBuffer())
      .then(bytes => {
        if (stop.signal.aborted) return;
        const files = unzipSync(new Uint8Array(bytes));
        setArtifact({ report: JSON.parse(strFromU8(files["forming.json"])), dxf: files["blank.dxf"] });
      }).catch(failure => { if (!stop.signal.aborted) setError(message(failure)); });
    return () => stop.abort();
  }, [api, endpoint, selection, ready]);

  async function start() {
    setBusy(true); setArtifact(undefined); setError("");
    try {
      const next = await api.json<Job>(base + "/document-export-jobs", { command_id: crypto.randomUUID(), delivery: {
        kind: "sheet-forming", format: "zip", document_id: project, revision,
        study: { blank: body, material, tool, in_plane_size_mm: size, through_thickness_elements: layers },
      } });
      setJobs(current => [next, ...current]); setSelection(next.id); refresh(value => value + 1);
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }

  function saveBlank() {
    if (!artifact) return;
    const url = URL.createObjectURL(new Blob([artifact.dxf.slice().buffer], { type: "image/vnd.dxf" }));
    const anchor = document.createElement("a");
    anchor.href = url; anchor.download = `blank-r${artifact.report.revision}.dxf`; anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const report = artifact?.report;
  const main = report?.loaded;
  return <details className="inspection-card" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>板材拉伸成形</summary>
    <form className="analysis-form" onSubmit={event => { event.preventDefault(); void start(); }}>
      <fieldset disabled={!editable || !enabled || !body || busy || pending(job)}>
        <legend>毛坯{body && ` ${body} · 修订 ${revision}`}</legend>
        <label>板材名称<input value={material.name} required maxLength={80}
          onChange={event => setMaterial(previous => ({ ...previous, name: event.target.value }))} /></label>
        <label>轧制方向<select aria-label="成形轧制方向" value={material.rolling_direction}
          onChange={event => setMaterial(previous => ({ ...previous, rolling_direction: event.target.value as "X" | "Y" }))}>
          <option value="X">X</option><option value="Y">Y</option>
        </select></label>
        <details open><summary>材料参数</summary>
          {([ ["young_mpa", "板材弹性模量 MPa", 0.01], ["poisson", "板材泊松比", 0],
            ["yield_mpa", "板材初始屈服 MPa", 0.01], ["hardening_mpa", "板材硬化模量 MPa", 0] ] as const)
            .map(([key, label, min]) => <Field key={key} label={label} min={min} value={material[key]}
              change={value => setMaterial(previous => ({ ...previous, [key]: value }))} />)}
          {(["R0", "R45", "R90"] as const).map((label, index) => <Field key={label} label={`塑性应变比 ${label}`}
            min={0.05} max={10} value={material.plastic_strain_ratios[index]} change={value => setMaterial(previous => {
              const plastic_strain_ratios = [...previous.plastic_strain_ratios] as Material["plastic_strain_ratios"];
              plastic_strain_ratios[index] = value;
              return { ...previous, plastic_strain_ratios };
            })} />)}
          <details><summary>成形极限曲线</summary>
            {material.forming_limit.map(([minor, major], row) => <div className="feature-grid" key={row}>
              {([ ["次应变", minor, 0], ["主应变", major, 1] ] as const).map(([label, value, axis]) =>
                <Field key={label} label={`极限点 ${row + 1} ${label}`} min={axis ? 0.0001 : -0.9} value={value}
                  change={next => setMaterial(previous => ({ ...previous, forming_limit: previous.forming_limit.map((pair, index) =>
                    index === row ? axis === 0 ? [next, pair[1]] : [pair[0], next] : pair) }))} />)}
              {material.forming_limit.length > 3 && <button type="button" onClick={() => setMaterial(previous => ({
                ...previous, forming_limit: previous.forming_limit.filter((_, index) => index !== row),
              }))}>移除极限点 {row + 1}</button>}
            </div>)}
            {material.forming_limit.length < 12 && <button type="button" onClick={() => setMaterial(previous => ({ ...previous,
              forming_limit: [...previous.forming_limit, [Math.min(0.9, previous.forming_limit.at(-1)![0] + 0.05), 0.4]],
            }))}>增加极限点</button>}
          </details>
        </details>
        <details open><summary>模具和工步</summary>
          {([ ["punch_width_mm", "冲头宽度 mm"], ["punch_radius_mm", "冲头圆角 mm"], ["die_opening_mm", "凹模开口 mm"],
            ["die_radius_mm", "凹模圆角 mm"], ["stroke_mm", "成形深度 mm"], ["clamp_length_mm", "单端夹持长 mm"],
            ["friction", "成形摩擦系数"] ] as const).map(([key, label]) => <Field key={key} label={label} value={tool[key]}
              min={key === "friction" ? 0 : 0.0001} max={key === "friction" ? 0.8 : 10000}
              change={value => setTool(previous => ({ ...previous, [key]: value }))} />)}
        </details>
        <Field label="面内网格 mm" min={0.01} value={size} change={setSize} />
        <Field label="厚度单元数" min={3} max={8} step={1} value={layers} change={setLayers} />
        <button type="submit">求解板材成形</button>
      </fieldset>
    </form>
    {jobs.length > 0 && <label>成形历史<select aria-label="板材成形历史" value={selection}
      onChange={event => { setSelection(event.target.value); setArtifact(undefined); setError(""); }}>
      <option value="">选择成形任务</option>{jobs.map(item => <option key={item.id} value={item.id}>
        修订 {item.revision} · {status[item.status]} · {item.id.slice(0, 8)}
      </option>)}
    </select></label>}
    {job && pending(job) && <><p role="status">{status[job.status]} · 修订 {job.revision}</p>
      {editable && <button type="button" onClick={() => void api.json(`${endpoint}/${job.id}/cancel`, {})
        .then(() => refresh(value => value + 1)).catch(failure => setError(message(failure)))}>取消成形求解</button>}</>}
    {(error || job?.error) && <p role="alert">{error || job?.error}</p>}
    {report && main && <div className="inspection-form" aria-label="板材成形结果">
      <p role="status">修订 {report.revision} · 成形深度 {number.format(report.input.tool.stroke_mm)} mm · 轧制 {report.input.material.rolling_direction}</p>
      <dl>
        <div><dt>最大冲头反力</dt><dd>{number.format(report.maximum_tool_force_n)} N</dd></div>
        <div><dt>最大回弹</dt><dd>{number.format(Math.abs(report.springback_mm))} mm</dd></div>
        <div><dt>最薄处</dt><dd>{number.format(main.min_thickness_mm)} mm · {main.minimum_thickness_position_mm.map(value => number.format(value)).join(" / ")} mm</dd></div>
        <div><dt>最大减薄</dt><dd>{number.format(main.maximum_thinning_fraction * 100)}%</dd></div>
        <div><dt>成形极限超限样点</dt><dd>{main.forming_limit_exceeded.length}</dd></div>
        {main.forming_limit_exceeded[0] && <div><dt>最严重超限位置</dt>
          <dd>{main.forming_limit_exceeded[0].position_mm.map(value => number.format(value)).join(" / ")} mm</dd></div>}
        {!!main.outside_forming_limit_curve.length && <div><dt>超出已给曲线范围的样点</dt><dd>{main.outside_forming_limit_curve.length}</dd></div>}
      </dl>
      <label>结果曲线<select value={thickness ? "thickness" : "shape"} onChange={event => setThickness(event.target.value === "thickness")}>
        <option value="shape">落模和卸载轮廓</option><option value="thickness">厚度分布</option>
      </select></label>
      <Profile report={report} thickness={thickness} />
      <small>实线为落模，虚线为卸载。</small>
      <button type="button" onClick={saveBlank}>下载毛坯 DXF</button>
      <button type="button" onClick={() => void api.download(`${endpoint}/${selection}/file`, `sheet-forming-${report.revision}.zip`)
        .catch(failure => setError(message(failure)))}>下载成形报告与毛坯</button>
    </div>}
  </details>;
}
