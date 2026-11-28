import { useState } from "react";
import type { ConstrainedSketch, EdgeReference, SketchOperation, SketchPoint } from "./api";

export function SketchTools({ draft, sourceEdge, edit, unlink, undo }: {
  draft: ConstrainedSketch; sourceEdge?: EdgeReference; edit: (operation: SketchOperation) => void;
  unlink: (entity: string) => void; undo?: () => void;
}) {
  const [kind, setKind] = useState<Exclude<SketchOperation["kind"], "drag_point">>("trim");
  const [entity, setEntity] = useState("");
  const [tool, setTool] = useState("");
  const [keep, setKeep] = useState<"start" | "end">("start");
  const [pickNear, setPickNear] = useState(false);
  const [near, setNear] = useState<SketchPoint>([0, 0]);
  const [selection, setSelection] = useState<string[]>([]);
  const [axis, setAxis] = useState("");
  const [distance, setDistance] = useState(3);
  const [construction, setConstruction] = useState(true);
  const entities = draft.entities ?? [];
  const trims = entities.filter(item => item.kind === "line" || item.kind === "arc").map(item => item.id);
  const target = trims.includes(entity) ? entity : trims[0] ?? "";
  const cutters = entities.filter(item => item.id !== target).map(item => item.id);
  const blade = cutters.includes(tool) ? tool : cutters[0] ?? "";
  const selected = selection.filter(identifier => entities.some(item => item.id === identifier));
  const axes = entities.filter(item => item.kind === "line" && !selected.includes(item.id)).map(item => item.id);
  const chosenAxis = axes.includes(axis) ? axis : axes[0] ?? "";
  const options = (items: string[]) => items.map(id => <option key={id}>{id}</option>);
  const eligible = kind === "auto_dimension" ? !!selected.length :
    kind === "trim" ? !!target && !!blade : kind === "mirror" ? !!selected.length && !!chosenAxis : kind === "project" ? !!sourceEdge :
    (!!selected.length || draft.outline.length >= 3) && Number.isFinite(distance) && distance !== 0;

  function apply() {
    if (kind === "trim") edit({ kind, entity: target, tool: blade, keep, ...(pickNear ? { near } : {}) });
    else if (kind === "offset") edit({ kind, entities: selected, distance });
    else if (kind === "mirror") edit({ kind, entities: selected, axis: chosenAxis });
    else if (kind === "auto_dimension") edit({ kind, entities: selected });
    else if (sourceEdge) edit({ kind, reference: sourceEdge, construction });
  }

  return <details className="assembly-inspector-section"><summary>草图编辑工具</summary>
    <label>草图操作<select aria-label="草图操作" value={kind} onChange={event => setKind(event.target.value as typeof kind)}>
      <option value="trim">修剪</option><option value="offset">偏移</option><option value="mirror">镜像</option>
      <option value="project">关联投影</option>
      <option value="auto_dimension">自动标注选中图元</option>
    </select></label>
    {kind === "trim" ? <>
      <label>修剪对象<select value={target} onChange={event => setEntity(event.target.value)}>{options(trims)}</select></label>
      <label>剪切边界<select value={blade} onChange={event => setTool(event.target.value)}>{options(cutters)}</select></label>
      <label>保留端<select value={keep} onChange={event => setKeep(event.target.value as typeof keep)}>
        <option value="start">起点端</option><option value="end">终点端</option>
      </select></label>
      <label className="feature-check"><input type="checkbox" checked={pickNear} onChange={event => setPickNear(event.target.checked)} />
        用近点区分交点</label>
      {pickNear && ([0, 1] as const).map(index => <label key={index}>交点附近 {index === 0 ? "X" : "Y"} mm
        <input type="number" step="any" value={near[index]} onChange={event => {
          const value = event.target.valueAsNumber;
          if (Number.isFinite(value)) setNear(index === 0 ? [value, near[1]] : [near[0], value]);
        }} /></label>)}
    </> : kind === "project" ? <>
      <p>{sourceEdge ? `已拾取 ${sourceEdge.source} 的模型边` : "在零件视口中拾取模型边，再打开草图。"}</p>
      <label className="feature-check"><input type="checkbox" checked={construction}
        onChange={event => setConstruction(event.target.checked)} />投影为构造几何</label>
      {draft.projections?.map(item => <div key={item.entity} className="sketch-row">
        <span>{item.entity} · {item.reference.source}</span>
        <button type="button" disabled={!sourceEdge} onClick={() => {
          if (sourceEdge) edit({ kind: "project", reference: sourceEdge, construction, entity: item.entity });
        }}>重绑 {item.entity}</button>
        <button type="button" onClick={() => unlink(item.entity)}>断开 {item.entity}</button>
      </div>)}
    </> : <>
      {entities.length > 0 && <label>草图图元<select aria-label="操作图元" multiple size={Math.min(6, entities.length)} value={selected}
        onChange={event => setSelection(Array.from(event.currentTarget.selectedOptions, option => option.value))}>
        {options(entities.map(item => item.id))}
      </select></label>}
      {kind === "offset" ? <>
        {!selected.length && draft.outline.length >= 3 && <p>使用现有闭合轮廓</p>}
        <label>有符号偏移 mm<input type="number" step="any" value={distance} onChange={event => {
          if (Number.isFinite(event.target.valueAsNumber)) setDistance(event.target.valueAsNumber);
        }} /></label>
      </> : kind === "mirror" && <label>镜像基准线<select value={chosenAxis} onChange={event => setAxis(event.target.value)}>{options(axes)}</select></label>}
    </>}
    <div className="history-actions">
      <button type="button" disabled={!eligible} onClick={apply}>执行草图操作</button>
      {undo && <button type="button" onClick={undo}>撤销草图操作</button>}
    </div>
  </details>;
}
