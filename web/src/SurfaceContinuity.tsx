import { useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import type { EdgeReference, Point3, Revision } from "./api";
import { OpeningList, type Opening } from "./SurfaceOpenings";
import { sheetSurfaceKinds } from "./model";

type Result = { status: "g3" | "g2" | "g1" | "g0" | "disconnected"; minimum_boundary_distance_mm: number | null;
  maximum_normal_angle_deg: number | null; maximum_curvature_difference_per_mm?: number | null;
  maximum_curvature_gradient_difference_per_mm2?: number | null;
  boundaries: { gap_mm: number; angle_deg: number; angle_at?: Point3; sample_count?: number; points: Point3[];
    curvature_gradient_difference_per_mm2?: number | null; curvature_gradient_at?: Point3 | null }[];
  open_boundaries?: { length_mm: number; points: Point3[] }[]; openings?: Opening[] };
type Selection = { first: string; second: string | null; position_tolerance: number; angle_tolerance: number;
  curvature_tolerance?: number | null; curvature_gradient_tolerance?: number | null };
type Saved = { revision: number; selection: Selection; report: Result };
const labels = { g3: "G3 曲率变化率连续", g2: "G2 曲率连续", g1: "G1 切向连续", g0: "G0 位置连续", disconnected: "未找到匹配的完整边界" };
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 6 });

export function SurfaceContinuity({ api, endpoint, disabled, show, repair }: {
  api: Api; endpoint: string; disabled: boolean; repair?: (edge:EdgeReference)=>void; show: (mesh: ArrayBuffer, lines: Point3[][]) => void;
}) {
  const [surfaces, setSurfaces] = useState<string[] | null>(null);
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [gap, setGap] = useState(0.001);
  const [angle, setAngle] = useState(0.1);
  const [internal, setInternal] = useState(false);
  const [checkCurvature, setCheckCurvature] = useState(false);
  const [curvature, setCurvature] = useState(0.001);
  const [checkGradient, setCheckGradient] = useState(false);
  const [gradient, setGradient] = useState(0.0001);
  const [result, setResult] = useState<Result | null>(null);
  const [recorded, setRecorded] = useState<Selection | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const worstGradient = result?.boundaries.find(row => row.curvature_gradient_at &&
    row.curvature_gradient_difference_per_mm2 === result.maximum_curvature_gradient_difference_per_mm2);
  const worstAngle = result?.boundaries.find(row => row.angle_at && row.angle_deg === result.maximum_normal_angle_deg)?.angle_at;

  async function run(operation: () => Promise<void>) {
    setBusy(true); setError("");
    try { await operation(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function measure(event: FormEvent) {
    event.preventDefault();
    if (!first || (!internal && (!second || first === second))) return;
    setResult(null);
    void run(async () => {
      const input = {
        first, second: internal ? null : second, position_tolerance: gap, angle_tolerance: angle,
        ...(checkCurvature ? { curvature_tolerance: curvature } : {}),
        ...(checkGradient ? { curvature_gradient_tolerance: gradient } : {}),
      };
      const checked = await api.json<Result>(endpoint + "/surface-continuity", input);
      setRecorded(input);
      setResult(checked);
      const mesh = await api.mesh(endpoint + "/surface-continuity/mesh", input);
      show(mesh, [...checked.boundaries, ...(checked.open_boundaries ?? [])].map(item => item.points));
    });
  }

  return <details className="inspection-card" onToggle={event => {
    if (event.currentTarget.open && surfaces === null && !busy) void run(async () => {
      const [row, saved] = await Promise.all([
        api.json<Revision>(endpoint), api.json<Saved | null>(endpoint + "/surface-continuity"),
      ]);
      const suppressed = new Set(row.document.suppressed);
      const candidates = row.document.features.filter(item => !suppressed.has(item.id) &&
        [...sheetSurfaceKinds, "iges_import", "step_import"].includes(item.kind)).map(item => item.id);
      setSurfaces(candidates); setFirst(candidates[0] ?? ""); setSecond(candidates[1] ?? "");
      if (candidates.length === 1) setInternal(true);
      if (saved) {
        setFirst(saved.selection.first); setSecond(saved.selection.second ?? candidates[1] ?? "");
        setGap(saved.selection.position_tolerance); setAngle(saved.selection.angle_tolerance);
        setInternal(!saved.selection.second);
        setCheckCurvature(saved.selection.curvature_tolerance != null);
        setCurvature(saved.selection.curvature_tolerance ?? 0.001);
        setCheckGradient(saved.selection.curvature_gradient_tolerance != null);
        setGradient(saved.selection.curvature_gradient_tolerance ?? 0.0001);
        setRecorded(saved.selection); setResult(saved.report);
      }
    });
  }}>
    <summary>曲面连续性</summary>
    {surfaces && (surfaces.length === 0 ? <p>当前修订没有曲面。</p> :
      <form className="inspection-form" onSubmit={measure}>
        <fieldset disabled={busy || disabled}>
          <label className="feature-check"><input type="checkbox" checked={internal} disabled={surfaces.length < 2}
            onChange={event => { setInternal(event.target.checked); setResult(null); }} />检查壳内接缝与开边</label>
          <label>第一曲面<select aria-label="第一曲面" value={first} onChange={event => { setFirst(event.target.value); setResult(null); }}>
            {surfaces.map(item => <option key={item}>{item}</option>)}
          </select></label>
          {!internal && <label>第二曲面<select aria-label="第二曲面" value={second} onChange={event => { setSecond(event.target.value); setResult(null); }}>
            {surfaces.map(item => <option key={item}>{item}</option>)}
          </select></label>}
          <label>位置公差 mm<input type="number" step="any" min={0.0000001} max={10} required value={gap}
            onChange={event => setGap(event.target.valueAsNumber || 0)} /></label>
          <label>法向角公差 °<input type="number" step="any" min={0.00001} max={30} required value={angle}
            onChange={event => setAngle(event.target.valueAsNumber || 0)} /></label>
          <label className="feature-check"><input type="checkbox" checked={checkCurvature}
            onChange={event => { setCheckCurvature(event.target.checked); if (!event.target.checked) setCheckGradient(false); setResult(null); }} />检查 G2 曲率</label>
          {checkCurvature && <label>曲率差容差 1/mm<input type="number" step="any" min={0.0000001} max={10} required value={curvature}
            onChange={event => setCurvature(event.target.valueAsNumber || 0)} /></label>}
          <label className="feature-check"><input type="checkbox" checked={checkGradient}
            onChange={event => { setCheckGradient(event.target.checked); if (event.target.checked) setCheckCurvature(true); setResult(null); }} />检查 G3 曲率变化率</label>
          {checkGradient && <label>曲率变化率差容差 1/mm²<input type="number" step="any" min={0.000000001} max={10} required value={gradient}
            onChange={event => setGradient(event.target.valueAsNumber || 0)} /></label>}
          <button disabled={!first || (!internal && (!second || first === second))}>测量曲面连续性</button>
        </fieldset>
      </form>)}
    {error && <p role="alert" className="error">{error}</p>}
    {result && recorded && <>
      <p>{recorded.first}{recorded.second && " / " + recorded.second}</p>
      <dl role="status">
      <div><dt>结果</dt><dd>{!recorded.second && result.status==="disconnected" ? "没有面间接缝" : labels[result.status]}</dd></div>
      <div><dt>匹配边界</dt><dd>{result.boundaries.length}</dd></div>
      {result.minimum_boundary_distance_mm != null && <div><dt>最小边界距离</dt><dd>{number.format(result.minimum_boundary_distance_mm)} mm</dd></div>}
      {result.open_boundaries && <div><dt>开边</dt><dd>{result.open_boundaries.length}</dd></div>}
      {result.maximum_normal_angle_deg !== null && <div><dt>最大法向夹角</dt>
        <dd>{number.format(result.maximum_normal_angle_deg)}°</dd></div>}
      {worstAngle && <div><dt>最大法向夹角位置 X / Y / Z</dt><dd>{worstAngle.map(value => number.format(value)).join(" / ")} mm</dd></div>}
      {result.maximum_curvature_difference_per_mm != null && <div><dt>最大曲率差</dt>
        <dd>{number.format(result.maximum_curvature_difference_per_mm)} 1/mm</dd></div>}
      {recorded.curvature_gradient_tolerance != null && <div><dt>最大曲率变化率差</dt>
        <dd>{result.maximum_curvature_gradient_difference_per_mm2 == null ? "无法计算" :
          number.format(result.maximum_curvature_gradient_difference_per_mm2) + " 1/mm²"}</dd></div>}
      {worstGradient?.curvature_gradient_at && <div><dt>最大变化率差位置 X / Y / Z</dt>
        <dd>{worstGradient.curvature_gradient_at.map(value => number.format(value)).join(" / ")} mm</dd></div>}
      </dl>
      {!!result.boundaries.length && <button type="button" disabled={busy || disabled} onClick={() => void run(async () => {
        const mesh = await api.mesh(endpoint + "/surface-continuity/mesh", recorded);
        show(mesh, result.boundaries.map(item => item.points));
      })}>定位接合边</button>}
      {worstAngle && <button type="button" disabled={busy || disabled} onClick={() => void run(async () => {
        const [x, y, z] = worstAngle;
        const mesh = await api.mesh(endpoint + "/surface-continuity/mesh", recorded);
        show(mesh, [...result.boundaries.map(item => item.points), [[x, y - 1, z], [x, y + 1, z]],
          [[x, y, z - 1], [x, y, z + 1]]]);
      })}>定位最大法向夹角</button>}
      {result.openings && <OpeningList items={result.openings} busy={busy || disabled} locate={item => void run(async()=>{
        const mesh=await api.mesh(endpoint+"/surface-continuity/mesh",recorded);
        show(mesh,item.edges.map(i=>result.open_boundaries![i].points));
      })} act={repair ? item=>{if(item.edge)repair(item.edge);} : undefined} action="修补开口" />}
      {!!result.open_boundaries?.length && <button type="button" disabled={busy || disabled} onClick={() => void run(async () => {
        const mesh = await api.mesh(endpoint + "/surface-continuity/mesh", recorded);
        show(mesh, (result.open_boundaries ?? []).map(item => item.points));
      })}>定位开边</button>}
    </>}
  </details>;
}
