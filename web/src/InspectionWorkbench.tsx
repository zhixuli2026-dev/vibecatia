import { useRef, useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import type { EdgeReference, EdgeSelection, FacePick, FaceSelection, Point3, Project, RevisionSummary, SketchPoint } from "./api";
import { GeometryMeasurements } from "./GeometryMeasurements";
import type { PickGeometry, Probe } from "./GeometryMeasurements";
import { SurfaceContinuity } from "./SurfaceContinuity";
import { SurfaceCurvature } from "./SurfaceCurvature";
import { Viewport } from "./Viewport";

type Plane = "XY" | "XZ" | "YZ";
type Section = { plane: Plane; offset: number; area_mm2: number; regions: number; curves: SketchPoint[][];
  bounds: [number, number, number, number] | null };
type Region = { volume_mm3: number; count: number; bounds: [Point3, Point3] | null };
type Difference = { added: Region; removed: Region };
type MotionSample = { position: number; status: "interference" | "contact" | "clearance"; gap_mm: number; overlap_mm3: number };
type Motion = { unit: "deg" | "mm"; samples: MotionSample[]; first_collision: MotionSample | null; minimum: MotionSample };

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
const proximity = { interference: "干涉", contact: "接触", clearance: "有间隙" };
const errorMessage = (error: unknown) => error instanceof Error ? error.message : String(error);

export function SectionPanel({ api, endpoint, components = [], disabled = false }: {
  api: Api; endpoint: string; components?: { id: string; name: string }[]; disabled?: boolean;
}) {
  const [plane, setPlane] = useState<Plane>("XY");
  const [offset, setOffset] = useState(0);
  const [component, setComponent] = useState("");
  const [section, setSection] = useState<Section | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function measure(event: FormEvent) {
    event.preventDefault();
    setLoading(true); setError(""); setSection(null);
    try {
      setSection(await api.json<Section>(endpoint + "/section", { plane, offset, component: component || null }));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setLoading(false); }
  }

  return <section className="inspection-card" aria-label="截面测量">
    <h2>截面测量</h2>
    <form className="inspection-form" onSubmit={measure}>
      <fieldset disabled={loading || disabled}>
        {components.length > 0 && <label>剖切组件<select aria-label="剖切组件" value={component} onChange={event => {
          setComponent(event.target.value); setSection(null);
        }}>
          <option value="">整个装配</option>
          {components.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>}
        <label>剖切平面<select aria-label="剖切平面" value={plane} onChange={event => {
          setPlane(event.target.value as Plane); setSection(null);
        }}>{["XY", "XZ", "YZ"].map(value => <option key={value}>{value}</option>)}</select></label>
        <label>剖切偏移 mm<input type="number" aria-label="剖切偏移 mm" step="any" required value={offset}
          onChange={event => { setOffset(event.target.valueAsNumber || 0); setSection(null); }} /></label>
        <button>{loading ? "计算截面中" : "计算截面"}</button>
      </fieldset>
    </form>
    {error && <p role="alert">{error}</p>}
    {section && <div role="status">
      {section.bounds ? <><dl><div><dt>截面积</dt><dd>{number.format(section.area_mm2)} mm²</dd></div>
        <div><dt>截面区域</dt><dd>{section.regions}</dd></div></dl><SectionPlot section={section} /></> :
        <p>该平面与所选实体没有截面。</p>}
    </div>}
  </section>;
}

function SectionPlot({ section }: { section: Section }) {
  const [left, bottom, right, top] = section.bounds!;
  const margin = Math.max(right - left, top - bottom, 1) * 0.08;
  return <svg role="img" aria-label="剖面轮廓" className="section-plot"
    viewBox={`${left - margin} ${-top - margin} ${right - left + margin * 2} ${top - bottom + margin * 2}`}>
    {section.curves.map((points, index) => <polyline key={index} fill="none" stroke="var(--accent)"
      vectorEffect="non-scaling-stroke" strokeWidth={1.4} points={points.map(([x, y]) => `${x},${-y}`).join(" ")} />)}
  </svg>;
}

export function MotionPanel({ api, endpoint, pair, disabled }: {
  api: Api; endpoint: string; pair: [string, string]; disabled: boolean;
}) {
  const [joint, setJoint] = useState<"prismatic" | "revolute">("prismatic");
  const [axis, setAxis] = useState("X");
  const [origin, setOrigin] = useState<Point3>([0, 0, 0]);
  const [start, setStart] = useState(0);
  const [stop, setStop] = useState(-20);
  const [samples, setSamples] = useState(7);
  const [result, setResult] = useState<Motion | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const unit = joint === "prismatic" ? "mm" : "°";

  async function calculate(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setResult(null); setError("");
    try {
      setResult(await api.json<Motion>(endpoint + "/motion", {
        moving: pair[0], obstacle: pair[1], joint, axis, origin, start, stop, samples,
      }));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  return <details className="inspection-card">
    <summary>虚拟关节行程</summary>
    <p>第一个检查组件运动，第二个组件保持在保存的位姿。</p>
    <form className="inspection-form" onSubmit={calculate}>
      <fieldset disabled={disabled || busy}>
        <label>关节<select aria-label="关节" value={joint} onChange={event => {
          setJoint(event.target.value as typeof joint); setResult(null);
        }}><option value="prismatic">滑动</option><option value="revolute">转动</option></select></label>
        <label>世界坐标轴<select aria-label="世界坐标轴" value={axis} onChange={event => {
          setAxis(event.target.value); setResult(null);
        }}>{["X", "Y", "Z"].map(value => <option key={value}>{value}</option>)}</select></label>
        {joint === "revolute" && ["X", "Y", "Z"].map((name, index) => <label key={name}>转轴原点 {name} mm
          <input type="number" step="any" aria-label={`转轴原点 ${name} mm`} value={origin[index]} required onChange={event => {
            const next: Point3 = [...origin]; next[index] = event.target.valueAsNumber || 0; setOrigin(next); setResult(null);
          }} /></label>)}
        <label>行程起点 {unit}<input type="number" step="any" aria-label={`行程起点 ${unit}`} value={start} required
          onChange={event => { setStart(event.target.valueAsNumber || 0); setResult(null); }} /></label>
        <label>行程终点 {unit}<input type="number" step="any" aria-label={`行程终点 ${unit}`} value={stop} required
          onChange={event => { setStop(event.target.valueAsNumber || 0); setResult(null); }} /></label>
        <label>采样位置数<input type="number" aria-label="采样位置数" min={2} max={21} value={samples} required
          onChange={event => { setSamples(event.target.valueAsNumber || 2); setResult(null); }} /></label>
        <button disabled={!pair[0] || !pair[1] || pair[0] === pair[1] || start === stop}>
          {busy ? "检查行程中" : "检查行程"}
        </button>
      </fieldset>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <div role="status">
      <p>{result.first_collision ? `首个干涉采样位置 ${number.format(result.first_collision.position)} ${unit}` : "各采样位置无干涉"}</p>
      <table aria-label="离散行程结果"><thead><tr><th>{unit}</th><th>状态</th><th>间隙 mm</th><th>干涉 mm³</th></tr></thead>
        <tbody>{result.samples.map(item => <tr key={item.position}><td>{number.format(item.position)}</td>
          <td>{proximity[item.status]}</td><td>{number.format(item.gap_mm)}</td><td>{number.format(item.overlap_mm3)}</td>
        </tr>)}</tbody></table>
    </div>}
  </details>;
}

export function InspectionWorkbench({ token, project, revisions, editableRevision, repairOpening }: {
  token: string; project: Project; revisions: RevisionSummary[]; editableRevision?:number; repairOpening:(edge:EdgeReference)=>void;
}) {
  const api = new Api(token);
  const [target, setTarget] = useState(0);
  const [reference, setReference] = useState(0);
  const [difference, setDifference] = useState<Difference | null>(null);
  const [mesh, setMesh] = useState<ArrayBuffer | null>(null);
  const [showReflection, setShowReflection] = useState(false);
  const [reflection, setReflection] = useState<"zebra" | "lines">();
  const [boundary, setBoundary] = useState<Point3[][]>([]);
  const [picking, setPicking] = useState<PickGeometry | null>(null);
  const [picked, setPicked] = useState<FaceSelection | EdgeSelection | null>(null);
  const modelMesh = useRef<{ endpoint: string; bytes: ArrayBuffer } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const latest = revisions[0]?.revision ?? project.current_revision;
  const revision = target || latest;
  const alternatives = revisions.filter(row => row.revision !== revision);
  const baseline = alternatives.some(row => row.revision === reference) ? reference : alternatives[0]?.revision;
  const endpoint = `/projects/${project.id}/revisions/${revision}`;
  const hasChange = !!difference && difference.added.count + difference.removed.count > 0;
  const activeEndpoint = useRef(endpoint);
  activeEndpoint.current = endpoint;

  async function choose(target: PickGeometry) {
    setError(""); setBusy(true);
    try {
      const bytes = modelMesh.current?.endpoint === endpoint ? modelMesh.current.bytes : await api.mesh(endpoint + "/export/glb");
      if (activeEndpoint.current !== endpoint) return;
      modelMesh.current = { endpoint, bytes };
      setDifference(null); setMesh(bytes); setBoundary([]); setPicked(null); setPicking(target);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function selectGeometry(hit: FacePick) {
    if (!picking || busy) return;
    const target = picking;
    setError(""); setBusy(true);
    try {
      const selection = endpoint + "/selection/" + target.kind;
      if (target.kind === "face") {
        const found = await api.json<FaceSelection>(selection, { point: hit.point, normal: hit.normal, source: hit.source });
        if (activeEndpoint.current !== endpoint) return;
        setPicked(found); target.receive({ kind: "face", reference: found.reference }, hit.point);
      } else if (target.kind === "edge") {
        const found = await api.json<EdgeSelection>(selection, { point: hit.point, tolerance: hit.tolerance, source: hit.source });
        if (activeEndpoint.current !== endpoint) return;
        setPicked(found); target.receive({ kind: "edge", reference: found.reference }, hit.point);
      } else {
        const found = await api.json<Extract<Probe, { kind: "vertex" }>>(selection, { point: hit.point, tolerance: hit.tolerance, source: hit.source });
        if (activeEndpoint.current !== endpoint) return;
        target.receive(found, found.coordinates);
        setBoundary([[[found.coordinates[0] - 1, found.coordinates[1], found.coordinates[2]],
          [found.coordinates[0] + 1, found.coordinates[1], found.coordinates[2]]]]);
      }
      setPicking(null);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  async function compare(event: FormEvent) {
    event.preventDefault();
    if (!baseline) return;
    setDifference(null); setMesh(null); setBoundary([]); setPicked(null); setPicking(null); setError(""); setBusy(true);
    setShowReflection(false); setReflection(undefined);
    const request = { reference_revision: baseline };
    try {
      const report = await api.json<Difference>(endpoint + "/difference", request);
      setDifference(report);
      if (report.added.count || report.removed.count) setMesh(await api.mesh(endpoint + "/difference/mesh", request));
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  return <section className="assembly-sheet" aria-label="模型检查工作台">
    {!revision ? <div className="empty"><h1>模型检查</h1><p>保存零件修订后可检查截面与几何差异。</p></div> :
      <div className="view-layout">
        <div className="analysis-view">
          <Viewport mesh={mesh} guideLines={boundary} twoSided={boundary.length > 0} label="几何差异三维视口" reflection={reflection}
            pickLines={picking?.kind === "edge" || picking?.kind === "vertex"}
            selection={picked} pick={picking && !busy ? hit => void selectGeometry(hit) : undefined} pickHint="点击要测量的几何位置。" />
          {showReflection && <div className="actions" role="group" aria-label="曲面反射检查">
            <button type="button" aria-pressed={!reflection} onClick={() => setReflection(undefined)}>实体着色</button>
            <button type="button" aria-pressed={reflection === "zebra"} onClick={() => setReflection("zebra")}>斑马纹</button>
            <button type="button" aria-pressed={reflection === "lines"} onClick={() => setReflection("lines")}>反射线</button>
          </div>}
          {hasChange && <div className="inspection-difference-legend">
            <span><i />新增材料</span><span><i />移除材料</span>
          </div>}
          {difference && <section className="measurements analysis-results" aria-label="几何差异结果">
            {hasChange ? <dl><div><dt>新增体积</dt><dd>{number.format(difference.added.volume_mm3)} mm³</dd></div>
              <div><dt>移除体积</dt><dd>{number.format(difference.removed.volume_mm3)} mm³</dd></div>
              <div><dt>新增 / 移除实体</dt><dd>{difference.added.count} / {difference.removed.count}</dd></div>
            </dl> : <p>两修订的实体几何一致。</p>}
          </section>}
        </div>
        <aside className="inspector">
          {error && <p role="alert" className="error">{error}</p>}
          <label>检查零件修订<select aria-label="检查零件修订" value={revision} disabled={busy} onChange={event => {
            setTarget(Number(event.target.value)); setDifference(null); setMesh(null); setBoundary([]); setPicking(null); setPicked(null);
            setShowReflection(false); setReflection(undefined);
          }}>{revisions.map(row => <option key={row.revision} value={row.revision}>修订 {row.revision}</option>)}</select></label>
          <GeometryMeasurements key={"measure-" + endpoint} api={api} endpoint={endpoint} disabled={busy}
            choose={target => void choose(target)} cancel={() => setPicking(null)} show={lines => {
              if (activeEndpoint.current !== endpoint) return;
              if (lines.length && modelMesh.current?.endpoint === endpoint) {
                setMesh(modelMesh.current.bytes); setDifference(null);
              }
              setShowReflection(false); setReflection(undefined);
              setBoundary(lines);
            }} />
          <SectionPanel key={endpoint} api={api} endpoint={endpoint} disabled={busy} />
          <SurfaceContinuity key={"continuity-" + endpoint} api={api} endpoint={endpoint} disabled={busy}
            repair={revision === editableRevision ? repairOpening : undefined}
            show={(view, lines) => {
              if (activeEndpoint.current !== endpoint) return;
              setDifference(null); setMesh(view); setBoundary(lines); setPicked(null); setPicking(null);
              setShowReflection(true);
            }} />
          <SurfaceCurvature key={"curvature-" + endpoint} api={api} endpoint={endpoint} disabled={busy}
            show={(view, lines, [x, y, z]) => {
              if (activeEndpoint.current !== endpoint) return;
              const cross: Point3[][] = [[[x - 1.5, y, z], [x + 1.5, y, z]], [[x, y - 1.5, z], [x, y + 1.5, z]],
                [[x, y, z - 1.5], [x, y, z + 1.5]]];
              setDifference(null); setMesh(view); setBoundary([...lines, ...cross]); setPicked(null); setPicking(null);
              setShowReflection(true);
            }} />
          <section className="inspection-card" aria-label="修订几何差异">
            <h2>修订几何差异</h2>
            <form className="inspection-form" onSubmit={compare}>
              <fieldset disabled={busy || !baseline}>
                <label>参照修订<select aria-label="参照修订" value={baseline ?? ""} onChange={event => {
                  setReference(Number(event.target.value)); setDifference(null); setMesh(null);
                }}>
                  {!baseline && <option value="">需要另一个已保存修订</option>}
                  {alternatives.map(row => <option key={row.revision} value={row.revision}>修订 {row.revision}</option>)}
                </select></label>
                <button>{busy ? "计算几何差异中" : "比较实体"}</button>
              </fieldset>
            </form>
          </section>
        </aside>
      </div>}
  </section>;
}
