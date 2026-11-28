import { useRef, useState } from "react";
import type { MouseEvent, PointerEvent } from "react";
import type { ConstrainedSketch, Dimension, EdgeReference, Feature, ParameterValue, PointConstraint, SketchConstraint, SketchOperation, SketchPoint, SketchSolution } from "./api";
import { DatumPlaneSelect } from "./DatumSelection";
import { parameterText } from "./ParameterEditor";
import { entityConstraintLabels, entityPoints, nextId, SketchEntities, SketchEntityPreview } from "./SketchEntities";
import { supportLabel } from "./model";
import { SketchTools } from "./SketchTools";

const constraintLabels = {
  fixed: "固定点", horizontal: "水平", vertical: "垂直", coincident: "重合",
  distance: "距离", delta_x: "X 向距离", delta_y: "Y 向距离",
  coordinate_x: "X 坐标", coordinate_y: "Y 坐标",
};
const statusLabels = {
  fully_constrained: "完全约束", underconstrained: "欠约束", redundant: "存在冗余约束", inconsistent: "约束冲突",
};
const allConstraintLabels = { ...constraintLabels, ...entityConstraintLabels };
const profileLabels = { closed: "轮廓闭合", open: "轮廓开放", invalid: "轮廓无效", unsolved: "轮廓未求解" };
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });

function distanceBetween(first: SketchPoint, second: SketchPoint) {
  return Math.hypot(first[0] - second[0], first[1] - second[1]);
}

function DimensionField({ label, value, parameters, update }: {
  label: string; value: Dimension; parameters: Record<string, ParameterValue>; update: (value: number) => void;
}) {
  if (typeof value !== "number") {
    return <span>{label} · {value.parameter} · {parameterText(parameters[value.parameter])}</span>;
  }
  return <label>{label}<input type="number" step="any" value={value} onChange={(event) => {
    if (Number.isFinite(event.currentTarget.valueAsNumber)) update(event.currentTarget.valueAsNumber);
  }} /></label>;
}

type Props = {
  initial: ConstrainedSketch;
  parameters: Record<string, ParameterValue>;
  features: Feature[];
  sourceEdge?: EdgeReference;
  solve: (feature: ConstrainedSketch) => Promise<SketchSolution>;
  edit: (feature: ConstrainedSketch, operation: SketchOperation) => Promise<{ feature: ConstrainedSketch; solution: SketchSolution }>;
  apply: (feature: ConstrainedSketch) => void;
  cancel: () => void;
};

export function SketchEditor({ initial, parameters, features, sourceEdge, solve, edit, apply, cancel }: Props) {
  const [draft, setDraft] = useState(initial);
  const [result, setResult] = useState<SketchSolution | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [previousEdit, setPreviousEdit] = useState<ConstrainedSketch | null>(null);
  const [kind, setKind] = useState<PointConstraint["kind"]>("fixed");
  const singlePoint = kind === "fixed" || kind === "coordinate_x" || kind === "coordinate_y";
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [drawing, setDrawing] = useState(false);
  const [polyline, setPolyline] = useState<string[]>([]);
  const [cursor, setCursor] = useState<{ point: SketchPoint; id?: string; alignment?: "horizontal" | "vertical" } | null>(null);
  const errorBox = useRef<HTMLDivElement>(null);
  const dragStart = useRef<{ id: string; x: number; y: number } | null>(null);
  const skipClick = useRef(false);
  const pointIds = Object.keys(draft.points);
  const start = pointIds.includes(first) ? first : pointIds[0];
  const end = second !== start && pointIds.includes(second) ? second : pointIds.find(id => id !== start);
  const points = result?.points ?? draft.points;
  const entities = draft.entities ?? [];
  const projected = new Set(draft.projections?.map(item => item.entity));
  const projectedPoints = new Set(entities.filter(item => projected.has(item.id)).flatMap(entityPoints));
  const drawn = draft.outline.length || entities.length ? draft.outline : pointIds;
  const displayPoints = drawn.map(id => points[id]);
  const roundBounds = entities.flatMap(entity => {
    if (entity.kind !== "circle" && entity.kind !== "arc") return [];
    const [x, y] = points[entity.center];
    const radius = result?.radii?.[entity.id] ?? (entity.kind === "circle" ? entity.radius :
      Math.hypot(points[entity.points[0]][0] - x, points[entity.points[0]][1] - y));
    return [[x - radius, y - radius], [x + radius, y + radius]];
  });
  const extent = Math.max(140, ...[...Object.values(points), ...roundBounds]
    .flatMap(([x, y]) => [Math.abs(x) + 12, (Math.abs(y) + 12) * 1.5]));
  const height = extent * 2 / 3;
  const grid = extent > 280 ? Math.ceil(extent / 140) * 10 : 10;

  function update(next: ConstrainedSketch) {
    const valid = new Set(next.entities?.map(item => item.id));
    setDraft({ ...next, projections: next.projections?.filter(item => valid.has(item.entity)) });
    setResult(null);
    setError("");
    setPreviousEdit(null);
  }

  function unlinkProjection(identifier: string) {
    const reference = entities.find(item => item.id === identifier);
    if (!reference) return;
    const located = Object.fromEntries(entityPoints(reference).map(point => [point, points[point]]));
    const radius = result?.radii?.[identifier];
    update({ ...draft, points: { ...draft.points, ...located }, projections: draft.projections?.filter(item => item.entity !== identifier),
      entities: entities.map(item => item.id === identifier && item.kind === "circle" && radius ? { ...item, radius } : item) });
  }

  function addPoint(point: SketchPoint) {
    const id = nextId(pointIds, "p");
    update({ ...draft, points: { ...draft.points, [id]: point } });
  }

  function locate(event: MouseEvent<SVGSVGElement>, snap = true) {
    const svg = event.currentTarget;
    const matrix = svg.getScreenCTM();
    if (!matrix) return null;
    const hit = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    const point: SketchPoint = [hit.x, -hit.y];
    if (!snap || event.altKey) return { point: point.map(value => Number(value.toFixed(3))) as SketchPoint };
    const distance = (a: SketchPoint) => distanceBetween(point, a);
    const tolerance = 7 / Math.hypot(matrix.a, matrix.b);
    const id = pointIds.reduce<string | undefined>((best, next) =>
      distance(points[next]) < (best ? distance(points[best]) : tolerance) ? next : best, undefined);
    if (id) return { id, point: points[id] };
    const tail = points[polyline.at(-1) ?? ""];
    const rounded: SketchPoint = [Math.round(point[0]), Math.round(point[1])];
    if (tail && drawing) {
      const dx = Math.abs(point[0] - tail[0]), dy = Math.abs(point[1] - tail[1]);
      if (Math.min(dx, dy) < tolerance && draft.constraints.length < 96) {
        const horizontal = dy <= dx;
        return { point: horizontal ? [rounded[0], tail[1]] as SketchPoint : [tail[0], rounded[1]] as SketchPoint,
          alignment: horizontal ? "horizontal" as const : "vertical" as const };
      }
    }
    return { point: rounded };
  }

  function draw(event: MouseEvent<SVGSVGElement>) {
    if (busy || skipClick.current) return;
    const hit = locate(event);
    if (!hit) return;
    if (!drawing) {
      if (hit.id) setFirst(hit.id);
      else if (pointIds.length < 48) addPoint(hit.point);
      return;
    }
    const next = hit.id ?? (pointIds.length < 48 ? nextId(pointIds, "p") : "");
    const prior = polyline.at(-1);
    if (!next || next === prior || (prior && entities.length >= 48)) return;
    if (prior && distanceBetween(points[prior], hit.point) <= 1e-7) return;
    if (prior && entities.some(item => item.kind === "line" && item.points.includes(prior) && item.points.includes(next))) return;
    const remaining = hit.id ? draft.points : { ...draft.points, [next]: hit.point };
    const lines = prior ? [...entities, { kind: "line" as const, id: nextId(entities.map(item => item.id), "e"),
      points: [prior, next] as [string, string] }] : entities;
    const constraints = prior && hit.alignment ? [...draft.constraints, { kind: hit.alignment,
      id: nextId(draft.constraints.map(item => item.id), "c"), points: [prior, next] as [string, string] }] : draft.constraints;
    update({ ...draft, points: remaining, entities: lines, constraints });
    if (polyline.length >= 3 && next === polyline[0]) stopDrawing();
    else setPolyline([...polyline, next]);
  }

  function stopDrawing() {
    setDrawing(false); setPolyline([]); setCursor(null);
  }

  function startPointDrag(event: PointerEvent<SVGGElement>, id: string) {
    if (busy || event.button !== 0 || drawing) return;
    setFirst(id);
    if (projectedPoints.has(id)) return;
    dragStart.current = { id, x: event.clientX, y: event.clientY };
    event.currentTarget.ownerSVGElement?.setPointerCapture(event.pointerId);
  }

  function finishPointDrag(event: PointerEvent<SVGSVGElement>) {
    const start = dragStart.current;
    dragStart.current = null; setCursor(null);
    if (!start || event.type !== "pointerup" || Math.hypot(event.clientX - start.x, event.clientY - start.y) < 4) return;
    const hit = locate(event, false);
    if (!hit) return;
    skipClick.current = true;
    setTimeout(() => { skipClick.current = false; }, 0);
    void editGeometry({ kind: "drag_point", point: start.id, position: hit.point });
  }

  function removePoint(id: string) {
    if (polyline.includes(id)) stopDrawing();
    const remaining = { ...draft.points };
    delete remaining[id];
    const removed = new Set(entities.filter(item => entityPoints(item).includes(id)).map(item => item.id));
    update({ ...draft, points: remaining, outline: draft.outline.filter(point => point !== id),
      entities: entities.filter(item => !removed.has(item.id)),
      constraints: draft.constraints.filter(constraint =>
        !("point" in constraint && constraint.point === id) &&
        !("points" in constraint && constraint.points.includes(id)) &&
        !("entity" in constraint && removed.has(constraint.entity)) &&
        !("entities" in constraint && constraint.entities.some(item => removed.has(item)))) });
  }

  function addConstraint() {
    if (!start || (!singlePoint && !end)) return;
    const id = nextId(draft.constraints.map(item => item.id), "c");
    let next: PointConstraint;
    if (kind === "fixed") {
      next = { kind, id, point: start, position: [...draft.points[start]] };
    } else if (kind === "coordinate_x" || kind === "coordinate_y") {
      next = { kind, id, point: start, value: draft.points[start][kind === "coordinate_x" ? 0 : 1] };
    } else {
      const endpoints: [string, string] = [start, end!];
      const [x, y] = draft.points[start];
      const [endX, endY] = draft.points[end!];
      if (kind === "distance") next = { kind, id, points: endpoints, value: Math.hypot(endX - x, endY - y) || 1 };
      else if (kind === "delta_x" || kind === "delta_y") {
        next = { kind, id, points: endpoints, value: kind === "delta_x" ? endX - x : endY - y };
      } else next = { kind, id, points: endpoints };
    }
    update({ ...draft, constraints: [...draft.constraints, next] });
  }

  function changeConstraint(next: SketchConstraint) {
    update({ ...draft, constraints: draft.constraints.map(item => item.id === next.id ? next : item) });
  }

  async function requestSolution() {
    setBusy(true);
    setError("");
    try {
      setResult(await solve(draft));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
      requestAnimationFrame(() => errorBox.current?.focus());
    } finally {
      setBusy(false);
    }
  }

  async function editGeometry(operation: SketchOperation) {
    setBusy(true);
    setError("");
    try {
      const next = await edit(draft, operation);
      setPreviousEdit(draft);
      setDraft(next.feature);
      setResult(next.solution);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
      requestAnimationFrame(() => errorBox.current?.focus());
    } finally {
      setBusy(false);
    }
  }

  const pairs = (ids: string[]) => ids.map(id => <option key={id} value={id}>{id}</option>);
  const isClosed = draft.outline.length >= 3;
  const tail = points[polyline.at(-1) ?? ""];
  const feedback = cursor?.id ? `吸附到 ${cursor.id}` : cursor?.alignment ? `将添加${constraintLabels[cursor.alignment]}约束` : "";

  return <section className="sketch-editor" aria-label="二维草图编辑器" aria-busy={busy}>
    <header className="section-head"><h2>约束草图 · {draft.id}</h2><button onClick={cancel}>关闭草图</button></header>
    <fieldset disabled={busy}>
      <div className="sketch-toolbar">
        {draft.support ? <span>基准面 · {supportLabel(draft.support)}</span> : <label>草图平面<select aria-label="草图平面" value={draft.plane} onChange={event => update({ ...draft, plane: event.target.value as ConstrainedSketch["plane"] })}>
          <option>XY</option><option>XZ</option><option>YZ</option>
        </select></label>}
        <DatumPlaneSelect label="草图基准" features={features} value={draft.support}
          onChange={support => update({ ...draft, support })} />
        <DimensionField label="平面偏移 mm" value={draft.offset} parameters={parameters} update={value => update({ ...draft, offset: value })} />
      </div>
      <SketchTools draft={draft} sourceEdge={sourceEdge} edit={operation => void editGeometry(operation)} unlink={unlinkProjection}
        undo={previousEdit ? () => update(previousEdit) : undefined} />
      <div className="sketch-toolbar">
        <button type="button" aria-pressed={drawing} onClick={() => drawing ? stopDrawing() : setDrawing(true)}>
          {drawing ? "结束连续线" : "绘制连续线"}</button>
        {drawing && <small>点击或吸附放置端点，按 Alt 暂停吸附与自动约束，Esc 结束。</small>}
        {feedback && drawing && <output>{feedback}</output>}
      </div>
      <svg className="sketch-drawing" viewBox={`${-extent} ${-height} ${extent * 2} ${height * 2}`}
        role="img" tabIndex={0} aria-label="草图轮廓，点击空白处添加轮廓点" onClick={draw}
        onPointerMove={event => { if (!busy && (drawing || dragStart.current)) setCursor(locate(event, drawing)); }}
        onPointerUp={finishPointDrag} onPointerCancel={finishPointDrag} onPointerLeave={() => setCursor(null)}
        onKeyDown={event => { if (event.key === "Escape" && !event.nativeEvent.isComposing && drawing) stopDrawing(); }}>
        <defs><pattern id="sketch-grid" width={grid} height={grid} patternUnits="userSpaceOnUse">
          <path d={`M ${grid} 0 H 0 V ${grid}`} fill="none" stroke="#d8e2e7" strokeWidth="0.55" />
        </pattern></defs>
        <rect x={-extent} y={-height} width={extent * 2} height={height * 2} fill="url(#sketch-grid)" />
        <path d={`M ${-extent} 0 H ${extent} M 0 ${-height} V ${height}`} stroke="#9aaeb7" strokeWidth="0.65" />
        <polyline points={[...displayPoints, ...(isClosed ? displayPoints.slice(0, 1) : [])].map(([x, y]) => `${x},${-y}`).join(" ")}
          fill={isClosed ? "#d8e8ed" : "none"} stroke="var(--accent)" strokeWidth="1.2" />
        {entities.map(entity => <SketchEntityPreview key={entity.id} entity={entity} points={points} result={result} />)}
        {drawing && tail && cursor && <path d={`M ${tail[0]} ${-tail[1]} L ${cursor.point[0]} ${-cursor.point[1]}`}
          stroke="#235d78" strokeWidth="1" strokeDasharray="2 2" pointerEvents="none" />}
        {cursor && (drawing || dragStart.current) && <circle cx={cursor.point[0]} cy={-cursor.point[1]} r="3" fill="none"
          stroke={cursor.id || cursor.alignment ? "#28754c" : "#48819c"} strokeWidth="1" pointerEvents="none" />}
        {Object.entries(points).map(([id, [x, y]]) => <g key={id} onPointerDown={event => startPointDrag(event, id)}>
          <circle cx={x} cy={-y} r="4" fill="transparent" className={projectedPoints.has(id) || drawing ? undefined : "sketch-drag-point"} />
          <circle cx={x} cy={-y} r={id === start ? "2.2" : "1.6"} fill={result?.open_points?.includes(id) ? "#b54d2e" : "var(--accent)"} />
          <text x={x + 3} y={-y - 3} fontSize="5" fill="#2a4654">{id}</text>
        </g>)}
      </svg>
      <div className="sketch-toolbar">
        <button disabled={pointIds.length === 48} onClick={() => addPoint([0, 0])}>添加轮廓点</button>
        <button disabled={pointIds.length < 3 || isClosed} onClick={() => update({ ...draft, outline: pointIds })}>闭合轮廓</button>
        <button disabled={!isClosed} onClick={() => update({ ...draft, outline: [] })}>打开轮廓</button>
      </div>
      {pointIds.length > 0 && <details><summary>点坐标（mm）</summary>
        {pointIds.map(id => <div className="sketch-row" key={id}>
          <strong>{id}</strong>
          {projectedPoints.has(id) ? <span>投影点 · {points[id].map(value => number.format(value)).join("，")}</span> :
            ([0, 1] as const).map(axis => <DimensionField key={axis} label={id + (axis ? " Y" : " X")}
            value={draft.points[id][axis]} parameters={parameters} update={value => {
              const point: SketchPoint = [...draft.points[id]];
              point[axis] = value;
              update({ ...draft, points: { ...draft.points, [id]: point } });
            }} />)}
          <button aria-label={`删除点 ${id} 及其约束`} onClick={() => removePoint(id)}>删除</button>
        </div>)}
      </details>}
      <SketchEntities draft={draft} update={update} />
      {pointIds.length > 0 && <div className="sketch-toolbar">
        <label>约束<select aria-label="约束" value={kind} onChange={event => setKind(event.target.value as PointConstraint["kind"])}>
          {Object.entries(constraintLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <label>第一个点<select aria-label="第一个点" value={start} onChange={event => setFirst(event.target.value)}>{pairs(pointIds)}</select></label>
        {!singlePoint && <label>第二个点<select aria-label="第二个点" disabled={!end} value={end ?? ""}
          onChange={event => setSecond(event.target.value)}>{pairs(pointIds.filter(id => id !== start))}</select></label>}
        <button disabled={draft.constraints.length === 96 || (!singlePoint && !end)} onClick={addConstraint}>添加约束</button>
      </div>}
      {draft.constraints.map(constraint => <div className="sketch-row" key={constraint.id} id={`constraint-${constraint.id}`}>
        <span>{constraint.id} · {allConstraintLabels[constraint.kind]} · {[
          ...("point" in constraint ? [constraint.point] : []),
          ...("points" in constraint ? constraint.points : []),
          ...("entity" in constraint ? [constraint.entity] : []),
          ...("entities" in constraint ? constraint.entities : []),
        ].join("–")}</span>
        {constraint.kind === "fixed" && ([0, 1] as const).map(axis => <DimensionField key={axis}
          label={constraint.id + (axis ? " 固定 Y" : " 固定 X")} value={constraint.position[axis]} parameters={parameters} update={value => {
            const position: [Dimension, Dimension] = [...constraint.position];
            position[axis] = value;
            changeConstraint({ ...constraint, position });
          }} />)}
        {"value" in constraint && <>
          {!constraint.reference && <DimensionField label={constraint.id + " 尺寸 " + (constraint.kind === "angle" || constraint.kind === "axis_angle" ? "°" : "mm")}
            value={constraint.value} parameters={parameters} update={value => changeConstraint({ ...constraint, value })} />}
          <label><input type="checkbox" aria-label={constraint.id + " 参考尺寸"} checked={!!constraint.reference}
            onChange={event => changeConstraint({ ...constraint, reference: event.target.checked })} />参考尺寸</label>
          {result?.reference_dimensions?.[constraint.id] && <output>
            {number.format(result.reference_dimensions[constraint.id].value)} {result.reference_dimensions[constraint.id].unit}
          </output>}
        </>}
        {result?.conflicts.includes(constraint.id) && <strong className="sketch-conflict">冲突</strong>}
        {result?.redundant.includes(constraint.id) && <span>冗余</span>}
        <button aria-label={`删除约束 ${constraint.id}`} onClick={() => update({ ...draft,
          constraints: draft.constraints.filter(item => item.id !== constraint.id) })}>删除</button>
      </div>)}
    </fieldset>
    {error && <div className="error" tabIndex={-1} ref={errorBox} role="alert">{error}</div>}
    {result && <div className={result.conflicts.length ? "error" : "sketch-solution"} role={result.conflicts.length ? "alert" : "status"}>
      {statusLabels[result.status]} · 自由度 {result.degrees_of_freedom} · {profileLabels[result.profile]}
      {result.conflicts.map(id => <a href={`#constraint-${id}`} key={id}>{id}</a>)}
      {result.open_points?.map(id => <button type="button" key={id} onClick={() => setFirst(id)}>定位开口点 {id}</button>)}
      {result.profile === "invalid" && <p>检查交叉或重合的轮廓边。</p>}
    </div>}
    <div className="sketch-toolbar">
      <button disabled={busy || !pointIds.length} onClick={() => void requestSolution()}>{busy ? "正在求解" : "求解草图"}</button>
      <button className="primary" disabled={busy || result?.profile !== "closed"} onClick={() => apply(draft)}>应用草图</button>
    </div>
    {result && Object.entries(result.points).map(([id, [x, y]]) => <small key={id} className="sketch-coordinate">
      {id} ({number.format(x)}, {number.format(y)})
    </small>)}
  </section>;
}
