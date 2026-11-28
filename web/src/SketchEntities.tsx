import { useState } from "react";
import type { ConstrainedSketch, EntityConstraint, SketchEntity, SketchPoint, SketchSolution } from "./api";

export const entityLabels = { line: "线段", circle: "圆", arc: "圆弧", spline: "样条", slot: "长圆槽", ellipse: "椭圆" };
export const entityConstraintLabels = {
  parallel: "平行", perpendicular: "垂直线段", equal_length: "等长", angle: "线段夹角",
  concentric: "同心", equal_radius: "等半径", tangent: "相切", radius: "半径", diameter: "直径",
  point_on: "点在对象上", symmetric: "对称",
  semi_major: "长半轴", semi_minor: "短半轴", axis_angle: "轴线方向角",
};

export function nextId(ids: string[], prefix: string) {
  let index = 1;
  while (ids.includes(prefix + index)) index += 1;
  return prefix + index;
}

export function entityPoints(entity: SketchEntity) {
  if (entity.kind === "circle") return [entity.center];
  if (entity.kind === "arc") return [entity.center, ...entity.points];
  return entity.points;
}

function choices(ids: string[]) {
  return ids.map(id => <option key={id} value={id}>{id}</option>);
}

function PointPicker({ label, ids, value, select }: {
  label: string; ids: string[]; value: string; select: (value: string) => void;
}) {
  return <label>{label}<select aria-label={label} value={value} onChange={event => select(event.target.value)}>
    {!value && <option value="">选择草图点</option>}{choices(ids)}
  </select></label>;
}

export function SketchEntities({ draft, update }: { draft: ConstrainedSketch; update: (draft: ConstrainedSketch) => void }) {
  const [tool, setTool] = useState<SketchEntity["kind"]>("circle");
  const [pointSelection, choosePoints] = useState<string[]>([]);
  const [count, setCount] = useState(3);
  const [radius, setRadius] = useState(10);
  const [clockwise, setClockwise] = useState(false);
  const [closeSpline, setCloseSpline] = useState(false);
  const [construction, setConstruction] = useState(false);
  const pointIds = Object.keys(draft.points);
  const entities = draft.entities ?? [];
  const pointLabels = tool === "slot" ? ["第一端圆心", "第二端圆心"] : tool === "ellipse" ? ["椭圆中心", "长轴端点"] :
    tool === "circle" ? ["圆心"] : tool === "arc" ? ["圆心", "起点", "终点"] :
    tool === "line" ? ["起点", "终点"] : Array.from({ length: count }, (_, index) => "样条点 " + (index + 1));
  const points: string[] = [];
  for (const index of pointLabels.keys()) {
    const requested = pointSelection[index];
    points.push(pointIds.includes(requested) && !points.includes(requested) ? requested :
      pointIds.find(point => !points.includes(point)) ?? "");
  }
  const needsRadius = ["circle", "slot", "ellipse"].includes(tool);
  const radiusLabel = tool === "ellipse" ? "初始短半轴 mm" : "初始半径 mm";
  const addDisabled = entities.length >= 48 || !points.every(Boolean) || (needsRadius && radius <= 0);

  function add() {
    if (addDisabled) return;
    const common = { id: nextId(entities.map(item => item.id), tool), construction };
    let item: SketchEntity;
    if (tool === "line") item = { ...common, kind: tool, points: [points[0], points[1]] };
    else if (tool === "circle") item = { ...common, kind: tool, center: points[0], radius };
    else if (tool === "slot") item = { ...common, kind: tool, points: [points[0], points[1]], radius };
    else if (tool === "ellipse") item = { ...common, kind: tool, points: [points[0], points[1]], minor_radius: radius };
    else if (tool === "arc") item = { ...common, kind: tool, center: points[0], points: [points[1], points[2]], clockwise };
    else item = { ...common, kind: tool, points, closed: closeSpline };
    update({ ...draft, entities: [...entities, item] });
  }

  function revise(next: SketchEntity) {
    update({ ...draft, entities: entities.map(item => item.id === next.id ? next : item) });
  }

  return <details className="sketch-entities">
    <summary>曲线与构造几何</summary>
    <div className="sketch-toolbar">
      <label>图元类型<select aria-label="图元类型" value={tool} onChange={event => {
        setTool(event.target.value as SketchEntity["kind"]); choosePoints([]);
      }}>{Object.entries(entityLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      {tool === "spline" && <>
        <label>样条点数<select aria-label="样条点数" value={count} onChange={event => setCount(Number(event.target.value))}>
          {Array.from({ length: 22 }, (_, index) => index + 3).map(value => <option key={value}>{value}</option>)}
        </select></label>
        <label><input type="checkbox" checked={closeSpline} onChange={event => setCloseSpline(event.target.checked)} />闭合样条</label>
      </>}
      {pointLabels.map((label, index) => <PointPicker key={label} label={label} value={points[index]}
        ids={pointIds.filter(point => !points.slice(0, index).includes(point))} select={value => {
          choosePoints(points.map((point, position) => position === index ? value : point));
        }} />)}
      {needsRadius && <label>{radiusLabel}<input type="number" aria-label={radiusLabel} step="any" value={radius}
        onChange={event => setRadius(event.target.valueAsNumber || 0)} /></label>}
      {tool === "arc" && <label><input type="checkbox" checked={clockwise}
        onChange={event => setClockwise(event.target.checked)} />顺时针</label>}
      <label><input type="checkbox" checked={construction} onChange={event => setConstruction(event.target.checked)} />构造几何</label>
      <button type="button" disabled={addDisabled} onClick={add}>添加图元</button>
    </div>
    {entities.map(entity => <div className="sketch-toolbar" key={entity.id}>
      <span>{entity.id} · {entityLabels[entity.kind]} · {entityPoints(entity).join(" ")}</span>
      <label><input type="checkbox" aria-label={entity.id + " 构造几何"} checked={!!entity.construction}
        onChange={event => revise({ ...entity, construction: event.target.checked })} />构造几何</label>
      {(entity.kind === "circle" || entity.kind === "slot") && <label>{entity.id} 半径初值 mm<input type="number" step="any" min={0.000001}
        value={entity.radius} onChange={event => {
          const value = event.target.valueAsNumber;
          if (value > 0) revise({ ...entity, radius: value });
        }} /></label>}
      {entity.kind === "ellipse" && <label>{entity.id} 短半轴初值 mm<input type="number" step="any" min={0.000001}
        value={entity.minor_radius} onChange={event => {
          if (event.target.valueAsNumber > 0) revise({ ...entity, minor_radius: event.target.valueAsNumber });
        }} /></label>}
      {entity.kind === "arc" && <label><input type="checkbox" aria-label={entity.id + " 顺时针"}
        checked={entity.clockwise} onChange={event => revise({ ...entity, clockwise: event.target.checked })} />顺时针</label>}
      <button type="button" aria-label={"删除图元 " + entity.id} onClick={() => update({ ...draft,
        entities: entities.filter(item => item.id !== entity.id), constraints: draft.constraints.filter(item =>
          !("entity" in item && item.entity === entity.id) && !("entities" in item && item.entities.includes(entity.id))),
      })}>删除</button>
    </div>)}
    {!!entities.length && <EntityConstraints draft={draft} update={update} />}
  </details>;
}

function EntityConstraints({ draft, update }: { draft: ConstrainedSketch; update: (draft: ConstrainedSketch) => void }) {
  const [kind, setKind] = useState<EntityConstraint["kind"]>("radius");
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [point, setPoint] = useState("");
  const [otherPoint, setOtherPoint] = useState("");
  const [tangentMode, setTangentMode] = useState<"external" | "internal">("external");
  const round = (entity: SketchEntity) => entity.kind === "arc" || entity.kind === "circle";
  const lineKind = ["parallel", "perpendicular", "equal_length", "angle", "symmetric"].includes(kind);
  const supportedEntity = (entity: SketchEntity) => {
    if (lineKind) return entity.kind === "line";
    if (kind === "axis_angle") return ["line", "ellipse", "slot"].includes(entity.kind);
    if (kind === "semi_major" || kind === "semi_minor") return entity.kind === "ellipse";
    if (kind === "radius" || kind === "diameter") return entity.kind === "slot" || round(entity);
    return round(entity) || (entity.kind === "line" && (kind === "tangent" || kind === "point_on"));
  };
  const available = (draft.entities ?? []).filter(supportedEntity);
  const a = available.find(entity => entity.id === first) ?? available.at(0);
  const remaining = available.filter(entity => entity.id !== a?.id && (kind !== "tangent" || a?.kind !== "line" || round(entity)));
  const b = remaining.find(entity => entity.id === second) ?? remaining.at(0);
  const pair = !["radius", "diameter", "semi_minor", "semi_major", "axis_angle", "point_on", "symmetric"].includes(kind);
  const pointBased = kind === "point_on" || kind === "symmetric";
  const points = Object.keys(draft.points);
  const p = points.includes(point) ? point : points[0];
  const q = otherPoint !== p && points.includes(otherPoint) ? otherPoint : points.find(item => item !== p);

  function add() {
    if (!a || draft.constraints.length >= 96) return;
    const id = nextId(draft.constraints.map(item => item.id), "c");
    let constraint: EntityConstraint;
    if (kind === "axis_angle" && (a.kind === "line" || a.kind === "ellipse" || a.kind === "slot")) {
      const [p, q] = a.points.map(name => draft.points[name]);
      constraint = { kind, id, entity: a.id, value: Math.atan2(q[1] - p[1], q[0] - p[0]) * 180 / Math.PI };
    } else if ((kind === "semi_major" || kind === "semi_minor") && a.kind === "ellipse") {
      const [p, q] = a.points.map(name => draft.points[name]);
      constraint = { kind, id, entity: a.id, value: kind === "semi_minor" ? a.minor_radius : Math.hypot(q[0] - p[0], q[1] - p[1]) };
    } else if (kind === "radius" || kind === "diameter") {
      let value = 10;
      if (a.kind === "circle" || a.kind === "slot") value = a.radius;
      if (a.kind === "arc") {
        const [x, y] = draft.points[a.center], [startX, startY] = draft.points[a.points[0]];
        value = Math.hypot(startX - x, startY - y) || 10;
      }
      constraint = { kind, id, entity: a.id, value: kind === "diameter" ? value * 2 : value };
    } else if (kind === "point_on") {
      if (!p) return;
      constraint = { kind, id, entity: a.id, point: p };
    } else if (kind === "symmetric") {
      if (!p || !q) return;
      constraint = { kind, id, entity: a.id, points: [p, q] };
    } else if (kind === "angle") {
      if (!b) return;
      constraint = { kind, id, entities: [a.id, b.id], value: 45 };
    } else if (b && kind !== "semi_major" && kind !== "semi_minor" && kind !== "axis_angle") {
      constraint = { kind, id, entities: [a.id, b.id], ...(kind === "tangent" ? { tangent_mode: tangentMode } : {}) };
    } else return;
    update({ ...draft, constraints: [...draft.constraints, constraint] });
  }

  return <div className="sketch-toolbar">
    <label>图元约束<select aria-label="图元约束" value={kind} onChange={event => setKind(event.target.value as EntityConstraint["kind"])}>
      {Object.entries(entityConstraintLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></label>
    <label>第一个图元<select aria-label="第一个图元" value={a?.id ?? ""} onChange={event => setFirst(event.target.value)}>
      {!a && <option value="">选择图元</option>}{choices(available.map(item => item.id))}
    </select></label>
    {pair && <label>第二个图元<select aria-label="第二个图元" value={b?.id ?? ""} onChange={event => setSecond(event.target.value)}>
      {!b && <option value="">选择图元</option>}{choices(remaining.map(item => item.id))}
    </select></label>}
    {pointBased && <PointPicker label="约束点" ids={points} value={p ?? ""} select={setPoint} />}
    {kind === "symmetric" && <PointPicker label="对称点" ids={points.filter(item => item !== p)} value={q ?? ""} select={setOtherPoint} />}
    {kind === "tangent" && a && b && round(a) && round(b) && <label>相切方式<select aria-label="相切方式" value={tangentMode}
      onChange={event => setTangentMode(event.target.value as "external" | "internal")}>
      <option value="external">外切</option><option value="internal">内切</option>
    </select></label>}
    <button type="button" disabled={!a || (pair && !b) || (pointBased && !p) || (kind === "symmetric" && !q) ||
      draft.constraints.length >= 96} onClick={add}>添加图元约束</button>
  </div>;
}

export function SketchEntityPreview({ entity, points, result }: { entity: SketchEntity; points: Record<string, SketchPoint>;
  result: SketchSolution | null }) {
  const stroke = { fill: "none", stroke: entity.construction ? "#8196a0" : "var(--accent)", strokeWidth: 1.2,
    strokeDasharray: entity.construction ? "3 2" : undefined };
  const sampled = result?.curves?.[entity.id];
  if (sampled) return <polyline {...stroke} points={sampled.map(([x, y]) => `${x},${-y}`).join(" ")} />;
  if (entity.kind === "circle") {
    const [x, y] = points[entity.center];
    return <circle {...stroke} cx={x} cy={-y} r={entity.radius} />;
  }
  if (entity.kind === "ellipse" || entity.kind === "slot") {
    const [[ax, ay], [bx, by]] = entity.points.map(id => points[id]);
    const length = Math.hypot(bx - ax, by - ay);
    const angle = -Math.atan2(by - ay, bx - ax) * 180 / Math.PI;
    const transform = `translate(${ax} ${-ay}) rotate(${angle})`;
    if (entity.kind === "ellipse") return <ellipse {...stroke} transform={transform} rx={length} ry={entity.minor_radius} />;
    const r = entity.radius;
    return <rect {...stroke} transform={transform} x={-r} y={-r} width={length + 2 * r} height={2 * r} rx={r} />;
  }
  if (entity.kind !== "arc") {
    const path = entity.points.map(id => points[id]);
    if (entity.kind === "spline" && entity.closed) path.push(path[0]);
    return <polyline {...stroke} strokeDasharray={entity.kind === "spline" ? "2 2" : stroke.strokeDasharray}
      points={path.map(([x, y]) => `${x},${-y}`).join(" ")} />;
  }
  const [cx, cy] = points[entity.center], [a, b] = entity.points.map(id => points[id]);
  const radius = Math.hypot(a[0] - cx, a[1] - cy);
  const starting = Math.atan2(a[1] - cy, a[0] - cx), ending = Math.atan2(b[1] - cy, b[0] - cx);
  const full = Math.PI * 2;
  const turn = ((entity.clockwise ? starting - ending : ending - starting) + full) % full;
  return <path {...stroke} d={`M ${a[0]} ${-a[1]} A ${radius} ${radius} 0 ${turn > Math.PI ? 1 : 0}
    ${entity.clockwise ? 1 : 0} ${b[0]} ${-b[1]}`} />;
}
