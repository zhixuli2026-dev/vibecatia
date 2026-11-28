import { useState } from "react";
import type { ReactNode } from "react";
import type { Dimension } from "./api";

export type SheetPanel = { id: string; length: Dimension; bend?: { angle: Dimension; radius: Dimension } | null };
export type AllowanceRow = { id: string; thickness: Dimension; radius: Dimension; angle: Dimension; allowance: Dimension };
type CutKind = "rectangle" | "slot" | "corner_relief" | "bend_relief";
type Side = "near" | "far";
type Opening = { id: string; panel: string; kind: "rectangle" | "slot"; along: Dimension; across: Dimension;
  length: Dimension; width: Dimension; direction: "along" | "across" };
type Corner = { id: string; panel: string; kind: "corner_relief"; end: "start" | "end"; side: Side; length: Dimension; depth: Dimension };
type Bend = { id: string; panel: string; kind: "bend_relief"; side: Side; before: Dimension; after: Dimension; depth: Dimension };
export type SheetCut = Opening | Corner | Bend;

const names = { rectangle: "矩形开口", slot: "长圆孔", corner_relief: "角部避让", bend_relief: "折弯避让" };
const directions = { along: "顺板段", across: "横向" };
const ends = { start: "起始角", end: "末端角" };
const sides = { near: "近侧 · Y=0", far: "远侧 · Y=板宽" };

function Select<T extends string>({ label, value, options, change }: {
  label: string; value: T; options: Record<T, string>; change: (next: T) => void;
}) {
  return <label>{label}<select value={value} onChange={event => change(event.target.value as T)}>
    {Object.entries(options).map(([key, name]) => <option key={key} value={key}>{String(name)}</option>)}
  </select></label>;
}

function identifier(prefix: string, used: readonly string[]) {
  let index = 1;
  while (used.includes(prefix + index)) index += 1;
  return prefix + index;
}

export function SheetMetalDetails({ panels, thickness, cuts, rows, changeCuts, changeRows, quantity }: {
  panels: SheetPanel[]; thickness: Dimension; cuts: SheetCut[]; rows: AllowanceRow[];
  changeCuts: (value: SheetCut[]) => void; changeRows: (value: AllowanceRow[]) => void;
  quantity: (label: string, value: Dimension, change: (value: Dimension) => void) => ReactNode;
}) {
  const [kind, setKind] = useState<CutKind>("slot");
  const first = panels[0];
  const last = panels.at(-1)!;
  const bendPanels = panels.filter(panel => panel.bend);
  const options = Object.fromEntries(panels.map(panel => [panel.id, panel.id]));
  const bendOptions = Object.fromEntries(bendPanels.map(panel => [panel.id, panel.id]));

  function addCut() {
    const id = identifier("cut", cuts.map(cut => cut.id));
    const common = { id, panel: first.id };
    const cut: SheetCut = kind === "rectangle" || kind === "slot" ?
      { ...common, kind, along: 20, across: 14, length: 12, width: 4, direction: "along" } : kind === "corner_relief" ?
      { ...common, kind, end: "start", side: "near", length: 4, depth: 4 } :
      { ...common, kind, panel: bendPanels[0].id, side: "near", before: 2, after: 2, depth: 3 };
    changeCuts([...cuts, cut]);
  }

  function addRow() {
    const bend = bendPanels[Math.min(rows.length, bendPanels.length - 1)]?.bend;
    const angle = typeof bend?.angle === "number" ? Math.abs(bend.angle) : 90;
    changeRows([...rows, { id: identifier("process", rows.map(row => row.id)), thickness,
      radius: bend?.radius ?? 3, angle, allowance: 6 }]);
  }

  return <>
    <section className="assembly-inspector-section" aria-label="钣金切口">
      <h3>开口与避让</h3>
      {cuts.map(cut => {
        const change = (next: SheetCut) => changeCuts(cuts.map(item => item.id === cut.id ? next : item));
        return <fieldset key={cut.id}><legend>{names[cut.kind]} · {cut.id}</legend>
          <div className="feature-grid">
            {cut.kind === "corner_relief" ? <>
              <Select label="外角" value={cut.end} options={ends}
                change={end => change({ ...cut, end, panel: end === "start" ? first.id : last.id })} />
              <Select label="板边" value={cut.side} options={sides} change={side => change({ ...cut, side })} />
              {quantity("沿板段长度 mm", cut.length, length => change({ ...cut, length }))}
              {quantity("切口深度 mm", cut.depth, depth => change({ ...cut, depth }))}
            </> : cut.kind === "bend_relief" ? <>
              <Select label="折弯所在板段" value={cut.panel} options={bendOptions} change={panel => change({ ...cut, panel })} />
              <Select label="板边" value={cut.side} options={sides} change={side => change({ ...cut, side })} />
              {quantity("折弯前延伸 mm", cut.before, before => change({ ...cut, before }))}
              {quantity("折弯后延伸 mm", cut.after, after => change({ ...cut, after }))}
              {quantity("切口深度 mm", cut.depth, depth => change({ ...cut, depth }))}
            </> : <>
              <Select label="切口所在板段" value={cut.panel} options={options} change={panel => change({ ...cut, panel })} />
              <Select label="长度方向" value={cut.direction} options={directions} change={direction => change({ ...cut, direction })} />
              {quantity("中心沿板段 mm", cut.along, along => change({ ...cut, along }))}
              {quantity("中心横向 mm", cut.across, across => change({ ...cut, across }))}
              {quantity("总长度 mm", cut.length, length => change({ ...cut, length }))}
              {quantity("切口宽度 mm", cut.width, width => change({ ...cut, width }))}
            </>}
          </div>
          <button type="button" onClick={() => changeCuts(cuts.filter(item => item.id !== cut.id))}>移除切口</button>
        </fieldset>;
      })}
      <div className="history-actions">
        <Select label="切口类型" value={kind} options={names} change={setKind} />
        <button type="button" disabled={cuts.length >= 64 || (kind === "bend_relief" && !bendPanels.length)} onClick={addCut}>添加切口</button>
      </div>
    </section>
    <section className="assembly-inspector-section" aria-label="折弯补偿表">
      <h3>折弯补偿表</h3>
      {rows.map(row => {
        const update = (key: keyof Omit<AllowanceRow, "id">, value: Dimension) =>
          changeRows(rows.map(item => item.id === row.id ? { ...item, [key]: value } : item));
        return <fieldset key={row.id}><legend>工艺记录 · {row.id}</legend>
          <div className="feature-grid">
            {quantity("匹配板厚 mm", row.thickness, value => update("thickness", value))}
            {quantity("匹配内半径 mm", row.radius, value => update("radius", value))}
            {quantity("匹配绝对角度 °", row.angle, value => update("angle", value))}
            {quantity("折弯余量 mm", row.allowance, value => update("allowance", value))}
          </div>
          <button type="button" onClick={() => changeRows(rows.filter(item => item.id !== row.id))}>移除工艺记录</button>
        </fieldset>;
      })}
      <div className="history-actions">
        <button type="button" disabled={rows.length >= 64 || !bendPanels.length} onClick={addRow}>添加工艺记录</button>
        <small>{rows.length ? "按板厚、内半径和绝对角度匹配" : "展开使用 K 因子"}</small>
      </div>
    </section>
  </>;
}
