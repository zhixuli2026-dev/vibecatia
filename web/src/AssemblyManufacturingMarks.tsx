import { useEffect, useState } from "react";
import type { Api, EdgeReference, FacePick, PlanarFaceReference, Point3 } from "./api";
import type { AssemblyDocument } from "./AssemblyWorkbench";
import { Viewport } from "./Viewport";

type Part = { kind: "part"; project_id: string; revision: number };
type Binding<Geometry> = { path: string[]; part: Part; geometry: Geometry };
type Datum = { kind: "datum"; id: string; reference: Binding<PlanarFaceReference | EdgeReference>; letter: string;
  other_targets?: Binding<PlanarFaceReference>[] };
type Boundary = "MMB" | "LMB";
type Frame = { value_mm: number; datums: string[]; material?: "MMC" | "LMC"; datum_boundaries?: Record<string, Boundary> };
type Position = Frame & { kind: "position"; id: string; reference: Binding<EdgeReference>;
  other_targets?: Binding<EdgeReference>[]; refinements?: Frame[] };
type PlaneTolerance = { kind: "flatness"; id: string; reference: Binding<PlanarFaceReference>; value_mm: number } |
  (Omit<Frame, "material"> & { kind: "parallelism" | "perpendicularity"; id: string; reference: Binding<PlanarFaceReference> });
export type AssemblyMark = Datum | Position | PlaneTolerance;
type Creation = "face" | "cylinder" | "edge" | PlaneTolerance["kind"];
export type AssemblyMarkReport = { id: string; position_mm: Point3; other_targets?: { position_mm: Point3 }[] };
type Leaf = { path: string[]; names: string[]; part: Part };
type Capture = { kind: "face" | "edge"; path: string[]; mesh: ArrayBuffer; replace?: string; additional?: number | "append" };

const pathKey = (path: string[]) => path.join("/");
const titles = { position: "孔位置度", flatness: "平面度", perpendicularity: "垂直度", parallelism: "平行度" };
const isCylindrical = (datum: Datum) => "rim" in datum.reference.geometry || "samples" in datum.reference.geometry || "adjacent" in datum.reference.geometry;

export function manufacturingMarkLabel(mark: AssemblyMark) {
  return mark.kind === "datum" ? `基准 ${mark.letter}` : `${titles[mark.kind]} ${mark.kind === "position" ? "⌀" : ""}${mark.value_mm} mm`;
}

function DatumBoundary({ name, value, change }: { name: string; value?: Boundary; change: (value?: Boundary) => void }) {
  return <label>{name}<select aria-label={name} value={value ?? ""} onChange={event => change((event.target.value || undefined) as Boundary | undefined)}>
    <option value="">默认材料边界</option><option value="MMB">MMB</option><option value="LMB">LMB</option>
  </select></label>;
}

function boundariesFor(boundaries: Frame["datum_boundaries"], datums: string[]) {
  return Object.fromEntries(Object.entries(boundaries ?? {}).filter(([id]) => datums.includes(id)));
}

export function AssemblyManufacturingMarks({ api, endpoint, revision, draft, update, reports, locate, busy }: {
  api: Api; endpoint: string; revision: number; draft: AssemblyDocument; update?: (marks: AssemblyMark[]) => void;
  reports?: AssemblyMarkReport[]; locate: (mark: AssemblyMarkReport) => void; busy: boolean;
}) {
  const marks = draft.manufacturing_marks ?? [];
  const datumMarks = marks.filter(item => item.kind === "datum");
  const [open, setOpen] = useState(false);
  const [leaves, setLeaves] = useState<Leaf[]>([]);
  const [selected, setSelected] = useState("");
  const [kind, setKind] = useState<Creation>("face");
  const [letter, setLetter] = useState("A");
  const [tolerance, setTolerance] = useState(0.1);
  const [material, setMaterial] = useState<Position["material"]>();
  const [datums, setDatums] = useState<string[]>([]);
  const [boundaries, setBoundaries] = useState<Record<string, Boundary>>({});
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [capture, setCapture] = useState<Capture | null>(null);
  const prefix = endpoint + "/preview/manufacturing";
  const disabled = busy || working;
  const selectedLeaf = leaves.find(leaf => pathKey(leaf.path) === selected);
  const candidate = { base_revision: revision, document: draft };

  useEffect(() => {
    if (!open || !update || !draft.instances.length) return;
    const abort = new AbortController();
    void api.request(prefix + "/occurrences", { method: "POST", signal: abort.signal, body: JSON.stringify(candidate) })
      .then(result => result.json()).then((rows: Leaf[]) => {
        if (abort.signal.aborted) return;
        setLeaves(rows);
        setSelected(value => rows.some(row => pathKey(row.path) === value) ? value : pathKey(rows[0]?.path ?? []));
      }).catch(error => { if (!abort.signal.aborted) setError(error instanceof Error ? error.message : String(error)); });
    return () => abort.abort();
  }, [api, prefix, revision, draft.instances, open, !!update]);

  useEffect(() => { setCapture(null); }, [revision, draft.instances, draft.mates]);

  async function run(action: () => Promise<void>) {
    setWorking(true); setError("");
    try { await action(); }
    catch (error) { setError(error instanceof Error ? error.message : String(error)); }
    finally { setWorking(false); }
  }

  function start(path: string[], kind: Capture["kind"], replace?: string, additional?: Capture["additional"]) {
    return run(async () => {
      setCapture({ path, kind, replace, additional, mesh: await api.mesh(prefix + "/mesh", { ...candidate, path }) });
    });
  }

  function updatePosition(item: Position, changes: Partial<Position>) {
    update?.(marks.map(entry => entry.id === item.id ? { ...item, ...changes } : entry));
  }

  function updateBoundary(values: Frame["datum_boundaries"], id: string, boundary?: Boundary) {
    const next = { ...values };
    if (boundary) next[id] = boundary;
    else delete next[id];
    return next;
  }

  function receive(point: FacePick) {
    if (!capture || !update || disabled) return;
    const current = capture;
    void run(async () => {
      const response = await api.json<Datum["reference"]>(prefix + "/pick", {
        ...candidate, pick: { path: current.path, kind: current.kind, point: point.point, normal: point.normal,
          tolerance: Math.min(point.tolerance, 5) },
      });
      if (current.replace) {
        update(marks.map(item => {
          if (item.id !== current.replace) return item;
          if (item.kind === "position" && current.additional !== undefined) {
            const targets = item.other_targets ?? [];
            const picked = response as Position["reference"];
            return { ...item, other_targets: current.additional === "append" ? [...targets, picked]
              : targets.map((target, index) => index === current.additional ? picked : target) };
          }
          if (item.kind === "datum" && current.additional !== undefined) {
            const targets = item.other_targets ?? [];
            const picked = response as Binding<PlanarFaceReference>;
            return { ...item, other_targets: current.additional === "append" ? [...targets, picked]
              : targets.map((target, index) => index === current.additional ? picked : target) };
          }
          if (item.kind === "datum") return { ...item, reference: response };
          return item.kind === "position" ? { ...item, reference: response as Position["reference"] }
            : { ...item, reference: response as PlaneTolerance["reference"] };
        }));
      } else {
        const id = (newDatum ? "datum" : kind === "edge" ? "position" : kind) + "-" + crypto.randomUUID();
        const datum_boundaries = boundariesFor(boundaries, uniqueDatums);
        let item: AssemblyMark;
        if (newDatum) item = { id, kind: "datum", letter, reference: response };
        else if (kind === "edge") item = { id, kind: "position", reference: response as Position["reference"],
          value_mm: tolerance, material, datums: uniqueDatums, datum_boundaries };
        else {
          const basic = { id, reference: response as PlaneTolerance["reference"], value_mm: tolerance };
          item = kind === "flatness" ? { ...basic, kind } :
            { ...basic, kind: kind as "parallelism" | "perpendicularity", datums: uniqueDatums.slice(0, 1), datum_boundaries };
        }
        update([...marks, item]);
        if (item.kind === "datum") {
          const next = [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ"].find(value => value !== item.letter && datumMarks.every(item => item.letter !== value));
          setLetter(next ?? "");
        }
      }
      setCapture(null);
    });
  }

  const uniqueDatums = datums.filter(value => value && datumMarks.some(datum => datum.id === value));
  const newDatum = kind === "face" || kind === "cylinder";
  const requiredDatums = kind === "edge" ? 3 : kind === "flatness" ? 0 : 1;
  const valid = newDatum ? /^[A-Z]$/.test(letter) && datumMarks.every(datum => datum.letter !== letter)
    : tolerance > 0 && tolerance <= 100 && (requiredDatums === 0 || (uniqueDatums.length >= 1 && new Set(uniqueDatums).size === uniqueDatums.length));
  const pickName = { face: "拾取总装基准面", cylinder: "拾取圆柱基准圆边", edge: "拾取总装孔圆边", flatness: "拾取平面度目标面",
    parallelism: "拾取平行度目标面", perpendicularity: "拾取垂直度目标面" };
  return <details className="assembly-inspector-section" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>总装三维标注</summary>
    <section aria-label="总装三维标注">
      {error && <p role="alert" className="error">{error}</p>}
      {update && <fieldset disabled={disabled || !!capture}>
        <legend>新建标注</legend>
        <label>总装标注实例<select value={selected} onChange={event => setSelected(event.target.value)}>
          {leaves.map(leaf => <option key={pathKey(leaf.path)} value={pathKey(leaf.path)}>
            {leaf.names.join(" / ")} · {pathKey(leaf.path)}</option>)}
        </select></label>
        <label>总装标注类型<select value={kind} onChange={event => {
          setKind(event.target.value as Creation); setDatums([]); setBoundaries({});
        }}>
          <option value="face">平面基准</option><option value="cylinder">圆柱基准</option><option value="edge">孔位置度</option>
          <option value="flatness">平面度</option><option value="parallelism">平行度</option><option value="perpendicularity">垂直度</option>
        </select></label>
        {newDatum ? <label>总装基准字母<input maxLength={1} value={letter} onChange={event => setLetter(event.target.value.toUpperCase())} /></label>
          : <>
            <label>{kind === "edge" ? "圆柱公差带直径 mm" : "平面公差带宽度 mm"}<input type="number" min={0.000001} max={100} step="any" value={tolerance}
              onChange={event => setTolerance(event.target.valueAsNumber || 0)} /></label>
            {kind === "edge" && <label>总装位置度材料条件<select value={material ?? ""} onChange={event => setMaterial((event.target.value || undefined) as Position["material"])}>
              <option value="">无</option><option value="MMC">MMC</option><option value="LMC">LMC</option>
            </select></label>}
            {Array.from({ length: requiredDatums }, (_, index) => {
              const term = datumMarks.find(datum => datum.id === datums[index]);
              return <div key={index}>
                <label>总装基准优先级 {index + 1}<select value={datums[index] ?? ""}
                  onChange={event => setDatums(current => [0, 1, 2].map(i => i === index ? event.target.value : current[i] ?? ""))}>
                  <option value="">选择基准</option>{datumMarks.map(datum => <option key={datum.id} value={datum.id}>
                    {datum.letter} · {pathKey(datum.reference.path)}</option>)}
                </select></label>
                {term && isCylindrical(term) && <DatumBoundary name={`总装基准 ${term.letter} 材料边界`} value={boundaries[term.id]}
                  change={value => setBoundaries(current => updateBoundary(current, term.id, value))} />}
              </div>;
            })}
          </>}
        <button type="button" disabled={!selectedLeaf || !valid || marks.length >= 48}
          onClick={() => selectedLeaf && void start(selectedLeaf.path, kind === "edge" || kind === "cylinder" ? "edge" : "face")}>{pickName[kind]}</button>
      </fieldset>}
      {capture && <section aria-label="总装标注拾取">
        <p>{pathKey(capture.path)}</p>
        <Viewport mesh={capture.mesh} label="总装标注三维视口" pick={disabled ? undefined : receive}
          pickLines={capture.kind === "edge"} pickHint={capture.kind === "face" ? "点击基准平面" : "点击实际孔圆边附近"} />
        <button type="button" disabled={disabled} onClick={() => setCapture(null)}>取消拾取总装标注</button>
      </section>}
      <ul aria-label="总装标注列表">{marks.map(item => {
        const path = pathKey(item.reference.path);
        const leaf = leaves.find(row => pathKey(row.path) === path);
        const current = leaf && leaf.part.project_id === item.reference.part.project_id && leaf.part.revision === item.reference.part.revision;
        const report = reports?.find(info => info.id === item.id);
        const title = item.kind === "datum" ? "基准 " + item.letter : titles[item.kind];
        const markKind = item.kind === "position" || (item.kind === "datum" && isCylindrical(item)) ? "edge" : "face";
        const datumText = (frame: Frame) => frame.datums.map(id => {
          const letter = datumMarks.find(datum => datum.id === id)?.letter ?? id;
          return letter + (frame.datum_boundaries?.[id] ? " " + frame.datum_boundaries[id] : "");
        }).join(" → ");
        return <li key={item.id}>
          <strong>{title}</strong> · {path} · 源修订 {item.reference.part.revision}
          {item.kind === "position" && <p>⌀{item.value_mm} mm {item.material} · {datumText(item)}</p>}
          {item.kind === "flatness" && <p>{item.value_mm} mm</p>}
          {(item.kind === "parallelism" || item.kind === "perpendicularity") && <p>{item.value_mm} mm · {datumText(item)}</p>}
          {item.kind === "datum" && (isCylindrical(item) ? <p>圆柱基准</p> : <details>
            <summary>共面基准几何</summary>
            {item.other_targets?.map((target, index) => {
              const instance = leaves.find(candidate => pathKey(candidate.path) === pathKey(target.path));
              const needsRebind = instance && (instance.part.project_id !== target.part.project_id || instance.part.revision !== target.part.revision);
              return <div key={index} className="drawing-note">
                <p>基准面目标 {index + 2} · {pathKey(target.path)} · 源修订 {target.part.revision}</p>
                {needsRebind && <p className="error">实例已更新，需重新绑定几何。</p>}
                {update && <div className="history-actions">
                  <button type="button" disabled={disabled || !!capture || (!instance && !selectedLeaf)} onClick={() =>
                    void start((instance ?? selectedLeaf)!.path, "face", item.id, index)}>重绑基准面目标 {index + 2}</button>
                  <button type="button" disabled={disabled || !!capture} onClick={() => update(marks.map(mark => mark.id === item.id
                    ? { ...item, other_targets: item.other_targets?.filter((_, position) => position !== index) } : mark))}>
                    移除基准面目标 {index + 2}</button>
                </div>}
              </div>;
            })}
            {update && <button type="button" disabled={disabled || !!capture || !selectedLeaf || (item.other_targets?.length ?? 0) >= 15}
              onClick={() => selectedLeaf && void start(selectedLeaf.path, "face", item.id, "append")}>拾取追加共面基准面</button>}
          </details>)}
          {item.kind === "position" && <details>
            <summary>孔组与复合公差框</summary>
            {item.other_targets?.map((target, index) => {
              const name = pathKey(target.path);
              const instance = leaves.find(candidate => pathKey(candidate.path) === name);
              const needsRebind = instance && (instance.part.project_id !== target.part.project_id || instance.part.revision !== target.part.revision);
              const evidence = report?.other_targets?.[index];
              return <div className="drawing-note" key={index}>
                <p>孔组目标 {index + 2} · {name} · 源修订 {target.part.revision}</p>
                {needsRebind && <p className="error">实例已更新，需重新绑定几何。</p>}
                {evidence && <button type="button" onClick={() => locate({ id: `${item.id}-${index}`, position_mm: evidence.position_mm })}>
                  定位孔组目标 {index + 2}</button>}
                {update && <div className="history-actions">
                  <button type="button" disabled={disabled || !!capture || (!instance && !selectedLeaf)} onClick={() =>
                    void start((instance ?? selectedLeaf)!.path, "edge", item.id, index)}>重绑孔组目标 {index + 2}</button>
                  <button type="button" disabled={disabled || !!capture} onClick={() =>
                    updatePosition(item, { other_targets: item.other_targets?.filter((_, position) => position !== index) })}>移除孔组目标 {index + 2}</button>
                </div>}
              </div>;
            })}
            {update && <button type="button" disabled={disabled || !!capture || !selectedLeaf || (item.other_targets?.length ?? 0) >= 15}
              onClick={() => selectedLeaf && void start(selectedLeaf.path, "edge", item.id, "append")}>拾取追加孔组目标</button>}
            {item.refinements?.map((frame, index) => {
              const label = "细化行 " + (index + 1);
              const change = (patch: Partial<Frame>) => updatePosition(item,
                { refinements: item.refinements?.map((entry, position) => position === index ? { ...entry, ...patch } : entry) });
              return <fieldset className="feature-fields" disabled={disabled || !update} key={index}>
                <legend>{label}</legend>
                <label>{label} 公差带直径 mm<input type="number" min={0.000001} max={100} step="any" required
                  value={frame.value_mm} onChange={event => change({ value_mm: event.target.valueAsNumber || 0 })} /></label>
                <label>{label} 材料条件<select value={frame.material ?? ""} onChange={event =>
                  change({ material: (event.target.value || undefined) as Frame["material"] })}>
                  <option value="">无</option><option value="MMC">MMC</option><option value="LMC">LMC</option>
                </select></label>
                {[0, 1, 2].map(position => {
                  const term = datumMarks.find(datum => datum.id === frame.datums[position]);
                  return <div key={position}>
                    <label>{label} 基准优先级 {position + 1}<select value={frame.datums[position] ?? ""} onChange={event => {
                      const datums = [0, 1, 2].map(i => i === position ? event.target.value : frame.datums[i]).filter(Boolean);
                      change({ datums, datum_boundaries: boundariesFor(frame.datum_boundaries, datums) });
                    }}>
                      <option value="">无</option>
                      {datumMarks.filter(datum => datum.id === frame.datums[position] || !frame.datums.includes(datum.id))
                        .map(datum => <option key={datum.id} value={datum.id}>{datum.letter}</option>)}
                    </select></label>
                    {term && isCylindrical(term) && <DatumBoundary name={`${label} 基准 ${term.letter} 材料边界`} value={frame.datum_boundaries?.[term.id]}
                      change={value => change({ datum_boundaries: updateBoundary(frame.datum_boundaries, term.id, value) })} />}
                  </div>;
                })}
                {update && <button type="button" onClick={() =>
                  updatePosition(item, { refinements: item.refinements?.filter((_, position) => index !== position) })}>移除{label}</button>}
              </fieldset>;
            })}
            {update && <button type="button" disabled={disabled || !!capture || (item.refinements?.length ?? 0) >= 2} onClick={() =>
              updatePosition(item, { refinements: [...(item.refinements ?? []), { value_mm: item.value_mm / 2, datums: [] }] })}>添加细化行</button>}
          </details>}
          {leaf && !current && <p className="error">实例已更新，需重新绑定几何。</p>}
          {report && <button type="button" disabled={disabled} onClick={() => locate(report)}>定位总装{title}</button>}
          {update && <>
            <button type="button" disabled={disabled || !!capture || (!leaf && !selectedLeaf)} onClick={() =>
              void start((leaf ?? selectedLeaf)!.path, markKind, item.id)}>重绑总装{title}</button>
            <button type="button" disabled={disabled || !!capture || marks.some(mark =>
              ("datums" in mark && mark.datums.includes(item.id)) ||
              (mark.kind === "position" && mark.refinements?.some(frame => frame.datums.includes(item.id)))) ||
              draft.annotation_views?.some(view => view.marks.includes(item.id))}
              onClick={() => update(marks.filter(mark => mark.id !== item.id))}>移除总装{title}</button>
          </>}
        </li>;
      })}</ul>
    </section>
  </details>;
}
