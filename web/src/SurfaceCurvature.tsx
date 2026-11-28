import { useState } from "react";
import { Api } from "./api";
import type { Point3, Revision } from "./api";
import { sheetSurfaceKinds } from "./model";

type Sample = { face: number; uv: [number, number]; point_mm: Point3; boundary: boolean;
  principal_per_mm: [number, number]; mean_per_mm: number; gaussian_per_mm2: number; abs_principal_per_mm: number };
type Report = { revision: number; feature: string; peak: Sample; faces: Sample[]; samples: Sample[]; guides: Point3[][] };
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });

function download(report: Report) {
  const rows = report.samples.map(row => [report.revision, report.feature, row.face, ...row.uv, ...row.point_mm,
    ...row.principal_per_mm, row.mean_per_mm, row.gaussian_per_mm2, row.boundary].join(","));
  const csv = ["revision,feature,face,u,v,x_mm,y_mm,z_mm,k1_per_mm,k2_per_mm,mean_per_mm,gaussian_per_mm2,boundary", ...rows];
  const url = URL.createObjectURL(new Blob([csv.join("\n") + "\n"], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url; link.download = `${report.feature}-r${report.revision}-curvature.csv`; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function SurfaceCurvature({ api, endpoint, disabled, show }: {
  api: Api; endpoint: string; disabled: boolean;
  show: (mesh: ArrayBuffer, guides: Point3[][], point: Point3) => void;
}) {
  const [surfaces, setSurfaces] = useState<string[] | null>(null);
  const [feature, setFeature] = useState("");
  const [samples, setSamples] = useState(17);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState<Report | null>(null);
  const [mesh, setMesh] = useState<ArrayBuffer | null>(null);

  async function run(work: () => Promise<void>) {
    setBusy(true); setError("");
    try { await work(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  return <details className="inspection-card" onToggle={event => {
    if (!event.currentTarget.open || surfaces || busy) return;
    void run(async () => {
      const row = await api.json<Revision>(endpoint);
      const suppressed = new Set(row.document.suppressed);
      const candidates = row.document.features.filter(item => !suppressed.has(item.id) &&
        [...sheetSurfaceKinds, "iges_import", "step_import"].includes(item.kind)).map(item => item.id);
      setSurfaces(candidates); setFeature(candidates[0] ?? "");
    });
  }}>
    <summary>曲面内部曲率</summary>
    {surfaces?.length === 0 && <p>当前修订没有可检查的曲面。</p>}
    {!!surfaces?.length && <form className="inspection-form" onSubmit={event => {
      event.preventDefault();
      setReport(null); setMesh(null);
      void run(async () => {
        const path = endpoint + "/surface-curvature";
        const input = { feature, samples };
        const [measured, bytes] = await Promise.all([api.json<Report>(path, input), api.mesh(path + "/mesh", input)]);
        setReport(measured); setMesh(bytes);
        show(bytes, measured.guides, measured.peak.point_mm);
      });
    }}><fieldset disabled={busy || disabled}>
      <label>曲率检查曲面<select aria-label="曲率检查曲面" value={feature} onChange={event => {
        setFeature(event.target.value); setReport(null);
      }}>{surfaces.map(item => <option key={item}>{item}</option>)}</select></label>
      <label>每轴基础样点<input type="number" aria-label="每轴基础样点" required min={7} max={33} value={samples}
        onChange={event => { setSamples(event.target.valueAsNumber || 0); setReport(null); }} /></label>
      <button type="submit">分析曲面曲率</button>
    </fieldset></form>}
    {busy && <p role="status">计算中</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {report && <section aria-label="曲率分析结果" className="measurements">
      <p>修订 {report.revision} · {report.samples.length} 个样点与局部精化结果</p>
      <dl><div><dt>主曲率绝对值峰值</dt><dd>{number.format(report.peak.abs_principal_per_mm)} mm⁻¹</dd></div>
        <div><dt>峰值位置</dt><dd>{report.peak.point_mm.map(value => number.format(value)).join(", ")} mm</dd></div>
        <div><dt>区域</dt><dd>{report.peak.boundary ? "裁剪或面边界" : "面内"}</dd></div>
        <div><dt>高斯曲率</dt><dd>{number.format(report.peak.gaussian_per_mm2)} mm⁻²</dd></div></dl>
      {mesh && report.faces.map(row => <button key={row.face} type="button" onClick={() => show(mesh, report.guides, row.point_mm)}>
        定位面 {row.face} 峰值
      </button>)}
      <button type="button" onClick={() => download(report)}>下载曲率样点 CSV</button>
    </section>}
  </details>;
}
