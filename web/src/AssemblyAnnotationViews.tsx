import { useState } from "react";
import { manufacturingMarkLabel, type AssemblyMark } from "./AssemblyManufacturingMarks";
import type { ViewOrientation } from "./Viewport";

export type AnnotationView = { id: string; name: string; orientation: ViewOrientation; marks: string[] };

const directions: Record<ViewOrientation, string> = { iso: "等轴", top: "俯视", front: "前视", right: "右视" };

export function AssemblyAnnotationViews({ views, marks, active, apply, update, busy }: {
  views: AnnotationView[]; marks: AssemblyMark[]; active?: string; apply: (view: AnnotationView | null) => void;
  update?: (value: AnnotationView[]) => void; busy: boolean;
}) {
  const [edit, setEdit] = useState<AnnotationView | null>(null);
  const duplicate = edit && views.some(view => view.id !== edit.id && view.name.toLowerCase() === edit.name.trim().toLowerCase());
  const markIds = edit?.marks.filter(id => marks.some(mark => mark.id === id)) ?? [];
  return <details className="assembly-inspector-section">
    <summary>总装标注视图</summary>
    <section aria-label="总装标注视图">
      {active && <button type="button" disabled={busy} onClick={() => apply(null)}>退出标注视图</button>}
      <ul>{views.map(view => <li key={view.id}>
        <strong>{view.name}</strong> · {directions[view.orientation]} · {view.marks.length} 项标注
        <div className="history-actions">
          <button type="button" disabled={busy} aria-pressed={active === view.id} onClick={() => apply(view)}>查看 {view.name}</button>
          {update && <>
            <button type="button" disabled={busy} onClick={() => setEdit(view)}>编辑 {view.name}</button>
            <button type="button" disabled={busy} onClick={() => { update(views.filter(item => item.id !== view.id)); setEdit(null); }}>
              移除 {view.name}</button>
          </>}
        </div>
      </li>)}</ul>
      {update && !edit && <button type="button" disabled={busy || views.length >= 16 || !marks.length}
        onClick={() => setEdit({ id: `view-${crypto.randomUUID()}`, name: "", orientation: "iso", marks: [] })}>新建标注视图</button>}
      {update && edit && <fieldset disabled={busy}>
        <legend>编辑标注视图</legend>
        <label>视图名称<input value={edit.name} maxLength={120} onChange={event => setEdit({ ...edit, name: event.target.value })} /></label>
        <label>视图方向<select value={edit.orientation} onChange={event => setEdit({ ...edit, orientation: event.target.value as ViewOrientation })}>
          {Object.entries(directions).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select></label>
        <div className="feature-fields" aria-label="视图可见标注">
          {marks.map(mark => <label key={mark.id}>
            <input type="checkbox" checked={markIds.includes(mark.id)} onChange={event => setEdit({ ...edit,
              marks: event.target.checked ? [...markIds, mark.id] : markIds.filter(id => id !== mark.id) })} />
            {manufacturingMarkLabel(mark)} · {mark.reference.path.join("/")}
          </label>)}
        </div>
        {duplicate && <p role="alert">已存在同名标注视图。</p>}
        <div className="history-actions">
          <button type="button" disabled={!edit.name.trim() || !markIds.length || !!duplicate} onClick={() => {
            const next = { ...edit, name: edit.name.trim(), marks: markIds };
            update(views.some(view => view.id === next.id) ? views.map(view => view.id === next.id ? next : view) : [...views, next]);
            setEdit(null);
          }}>应用标注视图设置</button>
          <button type="button" onClick={() => setEdit(null)}>取消编辑标注视图</button>
        </div>
      </fieldset>}
    </section>
  </details>;
}
