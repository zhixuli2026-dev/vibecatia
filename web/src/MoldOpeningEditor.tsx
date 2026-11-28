import type { ReactNode } from "react";
import type { Dimension, Feature } from "./api";

type Move = { component: string; target_mm: Dimension };
export type Stage = Move & { co_moves?: Move[] };
type Interlock = { component: string; requires: string; minimum_mm: Dimension };
type Component = { id: string; stroke: Dimension };

export function MoldOpeningEditor({ feature, components, change, quantity }: {
  feature: Feature;
  components: Component[];
  change: (key: string, value: unknown) => void;
  quantity: (name: string, value: Dimension, update: (value: Dimension) => void) => ReactNode;
}) {
  const sequence = (feature.opening_sequence ?? []) as Stage[];
  const interlocks = (feature.opening_interlocks ?? []) as Interlock[];
  const defaultStages = components.map(({ id, stroke }) => ({ component: id, target_mm: stroke }));
  const name = (id: string) => id === "halves" ? "凸模与凹模" : id;
  function selector(label: string, value: string, update: (id: string) => void, excluded: string[] = []) {
    const options = components.filter(item => !excluded.includes(item.id));
    return <label>{label}<select value={value} onChange={event => update(event.target.value)}>
      {options.map(item => <option value={item.id} key={item.id}>{name(item.id)}</option>)}
    </select></label>;
  }
  function changeStage(index: number, patch: Partial<Stage>) {
    change("opening_sequence", sequence.map((stage, i) => i === index ? { ...stage, ...patch } : stage));
  }
  function moveStage(index: number, delta: number) {
    const reordered = [...sequence];
    [reordered[index], reordered[index + delta]] = [reordered[index + delta], reordered[index]];
    change("opening_sequence", reordered);
  }
  function changeRule(index: number, patch: Partial<Interlock>) {
    change("opening_interlocks", interlocks.map((rule, i) => i === index ? { ...rule, ...patch } : rule));
  }
  return <details open={sequence.length > 0 || interlocks.length > 0 ? true : undefined}>
    <summary>开模顺序与互锁</summary>
    <p>默认先退出侧抽芯，再打开凸模与凹模。可编排分段行程，以闭模位置为零点。</p>
    <label className="feature-check"><input type="checkbox" checked={!!feature.continuous_opening}
      onChange={event => change("continuous_opening", event.target.checked || undefined)} />检查整个开模行程</label>
    {!sequence.length && <button type="button" onClick={() => change("opening_sequence", defaultStages)}>编辑开模顺序</button>}
    {sequence.map((stage, index) => {
      const peers = stage.co_moves ?? [];
      const available = defaultStages.find(move => move.component !== stage.component && peers.every(peer => peer.component !== move.component));
      const updatePeer = (number: number, patch: Partial<Move>) => changeStage(index,
        { co_moves: peers.map((peer, i) => i === number ? { ...peer, ...patch } : peer) });
      return <fieldset key={index}>
      <legend>开模阶段 {index + 1}</legend>
      {selector(`阶段 ${index + 1} 部件`, stage.component, component => changeStage(index, { component }), peers.map(move => move.component))}
      {quantity(`阶段 ${index + 1} 目标行程 mm`, stage.target_mm, target_mm => changeStage(index, { target_mm }))}
      {peers.map((peer, number) => <fieldset key={number}>
        <legend>联动部件 {number + 1}</legend>
        {selector(`阶段 ${index + 1} 联动部件 ${number + 1}`, peer.component, component => updatePeer(number, { component }),
          [stage.component, ...peers.filter((_, i) => i !== number).map(move => move.component)])}
        {quantity(`阶段 ${index + 1} 联动行程 ${number + 1} mm`, peer.target_mm, target_mm => updatePeer(number, { target_mm }))}
        <button type="button" onClick={() => changeStage(index, { co_moves: peers.filter((_, i) => i !== number) })}>
          移除联动部件 {number + 1}</button>
      </fieldset>)}
      {available && <button type="button" onClick={() => changeStage(index, { co_moves: [...peers, available] })}>
        添加阶段 {index + 1} 联动部件</button>}
      <div className="feature-row">
        <button type="button" disabled={index === 0} onClick={() => moveStage(index, -1)}>上移阶段 {index + 1}</button>
        <button type="button" disabled={index === sequence.length - 1} onClick={() => moveStage(index, 1)}>下移阶段 {index + 1}</button>
        <button type="button" onClick={() => change("opening_sequence", sequence.filter((_, i) => i !== index))}>移除阶段 {index + 1}</button>
      </div>
    </fieldset>;
    })}
    {sequence.length > 0 && <button type="button" disabled={sequence.length >= 24}
      onClick={() => change("opening_sequence", [...sequence, { ...defaultStages.at(-1)! }])}>添加开模阶段</button>}
    {interlocks.map((rule, index) => <fieldset key={index}>
      <legend>开模互锁 {index + 1}</legend>
      {selector(`互锁 ${index + 1} 受控部件`, rule.component, component => changeRule(index, { component }), [rule.requires])}
      {selector(`互锁 ${index + 1} 先行部件`, rule.requires, requires => changeRule(index, { requires }), [rule.component])}
      {quantity(`互锁 ${index + 1} 最小行程 mm`, rule.minimum_mm, minimum_mm => changeRule(index, { minimum_mm }))}
      <button type="button" onClick={() => change("opening_interlocks", interlocks.filter((_, i) => i !== index))}>移除互锁 {index + 1}</button>
    </fieldset>)}
    {components.length > 1 && <button type="button" disabled={interlocks.length >= 24}
      onClick={() => change("opening_interlocks", [...interlocks, { component: "halves", requires: components[0].id, minimum_mm: 1 }])}>
      添加开模互锁</button>}
  </details>;
}
