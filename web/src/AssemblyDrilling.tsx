import { useEffect, useState } from "react";
import type { Api, Dimension, FacePick, PlanarFaceReference, SketchPoint } from "./api";
import type { AssemblyDocument, AssemblySourceReference } from "./AssemblyWorkbench";
import { QuantityField } from "./FeatureEditor";
import { Viewport } from "./Viewport";

type Part = Extract<AssemblySourceReference, { kind: "part" }>;
type Binding = { path: string[]; part: Part };
type Guide = Binding & { geometry: PlanarFaceReference };
type Leaf = Binding & { names: string[]; outputs: string[]; parameters: string[] };
type Seat = { kind: "counterbore"; diameter: Dimension; depth: Dimension }
  | { kind: "countersink"; diameter: Dimension; angle: Dimension };
type Thread = { nominal_diameter: Dimension; pitch: Dimension; depth: Dimension; left_hand?: boolean };
type Target = Binding & { body: string; diameter: number; depth?: number | null; seat?: Seat | null; thread?: Thread | null };
export type AssemblyHole = { id: string; guide: Guide; centers: SketchPoint[]; targets: Target[] };
export type DrillingReports = Record<string, { targets: { path: string[]; volume_removed_mm3: number;
  threads: { callout: string }[] }[] }>;
type Form = Omit<AssemblyHole, "guide"> & { guide?: Guide };
const pathKey = (path: string[]) => path.join("/");

function NumberField({ label, value, change }: { label: string; value: number; change: (v: number) => void }) {
  return <label>{label}<input type="number" step="any" value={value} onChange={event => {
    if (Number.isFinite(event.target.valueAsNumber)) change(event.target.valueAsNumber);
  }} /></label>;
}

function TargetEditor({ target, leaf, change, remove }: { target: Target; leaf?: Leaf; change: (target: Target) => void; remove: () => void }) {
  const { seat, thread } = target;
  const qty = (label: string, value: Dimension, update: (value: Dimension) => void) =>
    <QuantityField label={label} value={value} parameters={leaf?.parameters ?? []} update={update} />;
  return <fieldset><legend>{leaf?.names.join(" / ") ?? pathKey(target.path)}</legend>
    {(!leaf || leaf.part.project_id !== target.part.project_id || leaf.part.revision !== target.part.revision)
      && <p role="alert">目标来源已变更，请移除后重新添加。</p>}
    <label>成品实体<select value={target.body} onChange={event => change({ ...target, body: event.target.value })}>
      {Array.from(new Set([target.body, ...(leaf?.outputs ?? [])])).map(body => <option key={body}>{body}</option>)}
    </select></label>
    <NumberField label="底孔直径 mm" value={target.diameter} change={diameter => change({ ...target, diameter })} />
    <label><input type="checkbox" checked={target.depth != null} onChange={event =>
      change({ ...target, depth: event.target.checked ? 10 : undefined })} />盲孔</label>
    {target.depth != null && <NumberField label="钻深 mm" value={target.depth} change={depth => change({ ...target, depth })} />}
    <label>孔座<select value={seat?.kind ?? ""} onChange={event => change({ ...target,
      seat: event.target.value === "counterbore" ? { kind: "counterbore", diameter: target.diameter + 4, depth: 3 }
        : event.target.value === "countersink" ? { kind: "countersink", diameter: target.diameter + 4, angle: 90 } : undefined })}>
      <option value="">无孔座</option><option value="counterbore">圆柱沉孔</option><option value="countersink">锥形沉头</option>
    </select></label>
    {seat && qty("孔座直径 mm", seat.diameter, diameter => change({ ...target, seat: { ...seat, diameter } }))}
    {seat?.kind === "counterbore" && qty("孔座深度 mm", seat.depth, depth => change({ ...target, seat: { ...seat, depth } }))}
    {seat?.kind === "countersink" && qty("沉头夹角 °", seat.angle, angle => change({ ...target, seat: { ...seat, angle } }))}
    <label><input type="checkbox" checked={!!thread} onChange={event => change({ ...target, thread: event.target.checked
      ? { nominal_diameter: target.diameter + 1, pitch: 1, depth: Math.min(target.depth ?? 7, 7) } : undefined })} />公制内螺纹</label>
    {thread && <>
      {qty("螺纹公称直径 mm", thread.nominal_diameter, nominal_diameter => change({ ...target, thread: { ...thread, nominal_diameter } }))}
      {qty("螺距 mm", thread.pitch, pitch => change({ ...target, thread: { ...thread, pitch } }))}
      {qty("有效螺纹深 mm", thread.depth, depth => change({ ...target, thread: { ...thread, depth } }))}
      <label><input type="checkbox" checked={!!thread.left_hand} onChange={event => change({ ...target,
        thread: { ...thread, left_hand: event.target.checked } })} />左旋</label>
    </>}
    <button type="button" onClick={remove}>移除加工目标</button>
  </fieldset>;
}

export function AssemblyDrilling({ api, endpoint, revision, draft, reports, busy, update }: {
  api: Api; endpoint: string; revision: number; draft: AssemblyDocument; reports?: DrillingReports;
  busy: boolean; update?: (holes: AssemblyHole[]) => void;
}) {
  const holes = draft.drilling ?? [];
  const [open, setOpen] = useState(false);
  const [leaves, setLeaves] = useState<Leaf[]>([]);
  const [selected, setSelected] = useState("");
  const [form, setForm] = useState<Form | null>(null);
  const [capture, setCapture] = useState<{ mesh: ArrayBuffer; leaf: Leaf } | null>(null);
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const leaf = leaves.find(row => pathKey(row.path) === selected);
  const prefix = endpoint + "/preview/manufacturing";
  const index = holes.findIndex(hole => hole.id === form?.id);
  const candidate = { base_revision: revision, document: { ...draft, drilling: index < 0 ? holes : holes.slice(0, index) } };

  useEffect(() => {
    if (!open || !update) return;
    const abort = new AbortController();
    setCapture(null);
    void api.request(prefix + "/occurrences", { method: "POST", signal: abort.signal,
      body: JSON.stringify({ base_revision: revision, document: { instances: draft.instances } }) })
      .then(response => response.json()).then((rows: Leaf[]) => {
        if (abort.signal.aborted) return;
        setLeaves(rows);
        setSelected(value => rows.some(row => pathKey(row.path) === value) ? value : pathKey(rows[0]?.path ?? []));
      }).catch(reason => { if (!abort.signal.aborted) setError(String(reason)); });
    return () => abort.abort();
  }, [open, !!update, api, prefix, revision, draft.instances]);

  async function run(operation: () => Promise<void>) {
    setWorking(true); setError("");
    try { await operation(); } catch (reason) { setError(String(reason)); } finally { setWorking(false); }
  }
  function pick(point: FacePick) {
    if (!capture || !form || working) return;
    void run(async () => {
      const guide = await api.json<Guide>(prefix + "/pick", { ...candidate, pick: { path: capture.leaf.path,
        kind: "face", point: point.point, normal: point.normal, tolerance: Math.min(point.tolerance, 5) } });
      setForm({ ...form, guide }); setCapture(null);
    });
  }
  function edit(value: Form | null) { setForm(value); setError(""); setCapture(null); }
  return <details className="assembly-inspector-section" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>装配孔加工</summary>
    {error && <p role="alert">{error}</p>}
    {holes.map(hole => <div key={hole.id}>
      <p>{hole.id} · {hole.centers.length} 个孔心 · {hole.targets.length} 个目标</p>
      {update && <><button type="button" disabled={busy || working} onClick={() => edit(hole)}>编辑 {hole.id}</button>
        <button type="button" disabled={busy || working} onClick={() => { update(holes.filter(row => row.id !== hole.id)); edit(null); }}>移除 {hole.id}</button></>}
    </div>)}
    {Object.entries(reports ?? {}).map(([operation, report]) => <dl key={operation} aria-label={operation + " 去料测量"}>
      {report.targets.map((target, i) => <div key={i}><dt>{pathKey(target.path)}</dt><dd>
        {target.volume_removed_mm3.toFixed(2)} mm³ {target.threads[0]?.callout}</dd></div>)}
    </dl>)}
    {update && !form && <button type="button" disabled={busy} onClick={() => {
      let n = 1;
      while (holes.some(h => h.id === "drill-" + n)) n++;
      edit({ id: "drill-" + n, targets: [], centers: [[0, 0]] });
    }}>新建装配孔</button>}
    {update && form && <fieldset disabled={busy || working}><legend>{form.id}</legend>
      <label>叶实例<select value={selected} onChange={event => { setSelected(event.target.value); setCapture(null); }}>
        {leaves.map(row => <option key={pathKey(row.path)} value={pathKey(row.path)}>{row.names.join(" / ")} · {pathKey(row.path)}</option>)}
      </select></label>
      <button type="button" disabled={!leaf} onClick={() => leaf && void run(async () =>
        setCapture({ leaf, mesh: await api.mesh(prefix + "/mesh", { ...candidate, path: leaf.path }) }))}>拾取装配孔定位面</button>
      {capture && <><Viewport mesh={capture.mesh} label="装配孔定位三维视口" pick={working ? undefined : pick} pickHint="点击钻孔进给的起始平面" />
        <button type="button" onClick={() => setCapture(null)}>取消定位面拾取</button></>}
      {form.guide && <p>定位面 · {pathKey(form.guide.path)} · {form.guide.geometry.source} {form.guide.geometry.side}</p>}
      {form.centers.map((center, i) => <div key={i}>
        {(["U", "V"] as const).map((axis, which) => <NumberField key={axis} label={"孔心 " + (i + 1) + " " + axis + " mm"} value={center[which]}
          change={value => setForm({ ...form, centers: form.centers.map((p, j) => j !== i ? p : which === 0 ? [value, p[1]] : [p[0], value]) })} />)}
        {form.centers.length > 1 && <button type="button" onClick={() => setForm({ ...form, centers: form.centers.filter((_, j) => i !== j) })}>移除孔心 {i + 1}</button>}
      </div>)}
      <button type="button" onClick={() => setForm({ ...form, centers: [...form.centers, [0, 0]] })}>添加孔心</button>
      <button type="button" disabled={!leaf?.outputs.length} onClick={() => {
        if (!leaf) return;
        const body = leaf.outputs.find(id => !form.targets.some(t => pathKey(t.path) === selected && t.body === id));
        if (!body) { setError("该实例的成品实体均已加入加工目标。"); return; }
        setError(""); setForm({ ...form, targets: [...form.targets, { path: leaf.path, part: leaf.part, body, diameter: 6 }] });
      }}>添加加工目标</button>
      {form.targets.map((target, i) => <TargetEditor key={i} target={target} leaf={leaves.find(row => pathKey(row.path) === pathKey(target.path))}
        change={next => setForm({ ...form, targets: form.targets.map((t, j) => j === i ? next : t) })}
        remove={() => setForm({ ...form, targets: form.targets.filter((_, j) => j !== i) })} />)}
      <button type="button" disabled={!form.guide || !form.targets.length || !!capture} onClick={() => {
        if (!form.guide) return;
        const value = { ...form, guide: form.guide };
        update(index < 0 ? [...holes, value] : holes.map((h, i) => i === index ? value : h)); edit(null);
      }}>应用装配孔</button>
      <button type="button" onClick={() => edit(null)}>取消编辑装配孔</button>
    </fieldset>}
  </details>;
}
