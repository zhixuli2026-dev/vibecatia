import { useEffect, useState } from "react";
import { Api } from "./api";
import { DrawingNumber } from "./DrawingAnnotations";
import { viewNames, type Annotation, type Construction, type Direction, type Frame, type Point, type Source, type Station, type View } from "./drawingDocument";

const kinds = ["stepped_section", "auxiliary", "broken", "breakout"] as const;
export const specialKinds = new Set<string>(kinds);
type Catalog = { frames: (Frame & { names: string[]; kind: string })[]; hole_centers: { drilling: string; center: number }[] };
type Choice = { label: string; value: Exclude<Station, Point> };
const empty: Catalog = { frames: [], hole_centers: [] };

function stationKey(value: Station) {
  return Array.isArray(value) ? "" : "publication" in value ? [...value.path, value.publication].join("/") : value.drilling + "#" + value.center;
}

function Reference({ name, value, choices, custom, change }: { name: string; value: Station; choices: Choice[];
  custom?: boolean; change: (value: Station) => void }) {
  const key = stationKey(value);
  return <label>{name}<select aria-label={name} value={key} onChange={event => {
    const row = choices.find(c => stationKey(c.value) === event.target.value);
    if (row) change(row.value); else if (custom) change([0, 0]);
  }}>
    {custom && <option value="">坐标定位</option>}
    {key && !choices.some(item => stationKey(item.value) === key) && <option value={key}>待重绑 · {key}</option>}
    {choices.map(item => <option key={stationKey(item.value)} value={stationKey(item.value)}>{item.label}</option>)}
  </select></label>;
}

function Coordinates({ label, point, change }: { label: string; point: Point; change: (value: Point) => void }) {
  return <div className="feature-row">{(["X", "Y"] as const).map((axis, i) =>
    <DrawingNumber key={axis} label={label + " " + axis + " mm"} value={point[i]} disabled={false}
      change={value => change(i === 0 ? [value, point[1]] : [point[0], value])} />)}</div>;
}

export function DrawingSectionViews({ token, endpoint, source, views, annotations, locked, capacity, change }: {
  token: string; endpoint: string; source: Source; views: View[]; annotations: Annotation[];
  locked: boolean; capacity: number; change: (value: View[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<Construction["kind"]>("stepped_section");
  const [catalog, setCatalog] = useState<Catalog>(empty);
  const [error, setError] = useState("");
  const sourceKey = JSON.stringify(source);
  useEffect(() => {
    setCatalog(empty); setError("");
    if (!open) return;
    const abort = new AbortController();
    void new Api(token).request(endpoint + "/source-geometry", { method: "POST", signal: abort.signal,
      body: JSON.stringify({ source: JSON.parse(sourceKey) }) }).then(response => response.json()).then(rows => {
      if (!abort.signal.aborted) setCatalog(rows);
    }).catch(reason => { if (!abort.signal.aborted) setError(String(reason)); });
    return () => abort.abort();
  }, [token, endpoint, sourceKey, open]);
  const frames = (types: string[]): Choice[] => catalog.frames.filter(frame => types.includes(frame.kind)).map(frame =>
    ({ label: [...frame.names, frame.publication].join(" / "), value: { path: frame.path, publication: frame.publication } }));
  const planes = frames(["plane"]);
  const stations: Choice[] = [...frames(["point", "axis"]), ...catalog.hole_centers.map(value =>
    ({ label: value.drilling + " · 孔心 " + value.center, value }))];

  function add() {
    let construction: Construction;
    if (kind === "auxiliary") {
      if (!planes.length) return;
      construction = { kind, plane: planes[0].value as Frame };
    } else if (kind === "stepped_section") construction = { kind, along: "X", stations: [[-10, 0], [10, 0]] };
    else if (kind === "broken") construction = { kind, projection: "front", interval: [-10, 10], gap_mm: 5 };
    else construction = { kind, projection: "top", depth_mm: 2, outline: [[-5, -4], [5, -4], [5, 4], [-5, 4]] };
    let i = 1;
    while (views.some(v => v.id === kind + "-" + i)) i++;
    change([...views, { id: kind + "-" + i, kind, section_height: 0, construction }]);
  }
  return <details className="assembly-inspector-section" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>生产图纸视图</summary>
    {error && <p role="alert">{error}</p>}
    <fieldset disabled={locked}>
      <label>视图类型<select aria-label="生产视图类型" value={kind} onChange={event => setKind(event.target.value as typeof kind)}>
        {kinds.map(k => <option key={k} value={k}>{viewNames[k]}</option>)}
      </select></label>
      {kind === "auxiliary" && !planes.length && <p>请在源零件发布斜面，并选用包含该发布的修订。</p>}
      <button type="button" disabled={views.length >= capacity || (kind === "auxiliary" && !planes.length)} onClick={add}>添加生产视图</button>
      {views.map(view => {
        const spec = view.construction;
        if (!spec) return null;
        const edit = (construction: Construction) => change(views.map(row => row.id === view.id ? { ...row, construction } : row));
        return <fieldset key={view.id}><legend>{viewNames[spec.kind]} · {view.id}</legend>
          {spec.kind === "auxiliary" && <Reference name="辅助投影平面" choices={planes} value={spec.plane}
            change={plane => edit({ ...spec, plane: plane as Frame })} />}
          {spec.kind === "stepped_section" && <>
            <label>剖切走向<select aria-label="剖切走向" value={spec.along} onChange={event => edit({ ...spec, along: event.target.value as "X" | "Y" })}>
              <option>X</option><option>Y</option>
            </select></label>
            {spec.stations.map((point, i) => {
              const update = (next: Station) => edit({ ...spec, stations: spec.stations.map((p, n) => i === n ? next : p) });
              const title = "剖切站 " + (i + 1);
              return <div key={i}><Reference name={title} value={point} choices={stations} custom change={update} />
                {Array.isArray(point) && <Coordinates label={title} point={point} change={update} />}
                {spec.stations.length > 2 && <button type="button" onClick={() => edit({ ...spec,
                  stations: spec.stations.filter((_, n) => n !== i) })}>移除剖切站 {i + 1}</button>}</div>;
            })}
            <button type="button" onClick={() => edit({ ...spec, stations: [...spec.stations, [0, 0]] })}>添加剖切站</button>
          </>}
          {(spec.kind === "broken" || spec.kind === "breakout") && <label>投影方向<select aria-label="生产视图投影方向"
            value={spec.projection} onChange={event => edit({ ...spec, projection: event.target.value as Direction })}>
            {(["front", "top", "right"] as const).map(k => <option key={k} value={k}>{viewNames[k]}</option>)}
          </select></label>}
          {spec.kind === "broken" && <>
            <DrawingNumber label="断裂起点 mm" value={spec.interval[0]} disabled={locked} change={x => edit({ ...spec, interval: [x, spec.interval[1]] })} />
            <DrawingNumber label="断裂终点 mm" value={spec.interval[1]} disabled={locked} change={x => edit({ ...spec, interval: [spec.interval[0], x] })} />
            <DrawingNumber label="保留间距 mm" value={spec.gap_mm} disabled={locked} change={gap_mm => edit({ ...spec, gap_mm })} />
          </>}
          {spec.kind === "breakout" && <>
            <DrawingNumber label="局部剖深 mm" value={spec.depth_mm} disabled={locked} change={depth_mm => edit({ ...spec, depth_mm })} />
            {spec.outline.map((point, i) => <div key={i}>
              <Coordinates label={"边界点 " + (i + 1)} point={point} change={next => edit({ ...spec,
                outline: spec.outline.map((p, n) => n === i ? next : p) })} />
              {spec.outline.length > 3 && <button type="button" onClick={() => edit({ ...spec,
                outline: spec.outline.filter((_, n) => n !== i) })}>移除边界点 {i + 1}</button>}
            </div>)}
            <button type="button" onClick={() => edit({ ...spec, outline: [...spec.outline, [0, 0]] })}>添加边界点</button>
          </>}
          <button type="button" disabled={annotations.some(a => a.view === view.id)}
            onClick={() => change(views.filter(row => row.id !== view.id))}>移除 {view.id}</button>
        </fieldset>;
      })}
    </fieldset>
  </details>;
}
