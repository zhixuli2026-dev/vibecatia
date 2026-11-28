import { useState } from "react";

export function useSceneSelection() {
  const [selected, setSelected] = useState<string[]>([]);
  const [hidden, setHidden] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [through, setThrough] = useState(false);

  function choose(ids: string[], additive: boolean, current = selected) {
    const next = new Set(additive ? current : []);
    for (const id of ids) {
      if (additive && next.has(id)) next.delete(id);
      else next.add(id);
    }
    const active = [...next];
    setSelected(active);
    return active;
  }

  return {
    selected, hidden, through, query, setQuery, setThrough, choose,
    matches(label: string) { return label.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()); },
    hide(ids: string[]) { setHidden(previous => [...new Set([...previous, ...ids])]); },
    isolate(ids: string[], available: string[]) { setHidden(available.filter(id => !ids.includes(id))); },
    showAll() { setHidden([]); },
    reset() { setSelected([]); setHidden([]); setQuery(""); setThrough(false); },
  };
}

export function SceneSelectionTools({ model, selection, available, disabled }: {
  model: ReturnType<typeof useSceneSelection>;
  selection: string[];
  available: string[];
  disabled?: boolean;
}) {
  const shown = selection.filter(id => available.includes(id) && !model.hidden.includes(id));
  const chosen = selection.filter(id => available.includes(id));
  return <div className="scene-selection-tools" aria-label="对象选择和显示">
    <input type="search" aria-label="搜索模型树" placeholder="搜索模型树" value={model.query}
      onChange={event => model.setQuery(event.target.value)} />
    {available.length > 0 && <><div className="history-actions">
      <button type="button" disabled={disabled || !shown.length} onClick={() => model.hide(shown)}>隐藏选中</button>
      <button type="button" disabled={disabled || !chosen.length} onClick={() => model.isolate(chosen, available)}>隔离选中</button>
      <button type="button" disabled={disabled || !model.hidden.length} onClick={model.showAll}>显示全部</button>
    </div>
    <label><input type="checkbox" checked={model.through} disabled={disabled}
      onChange={event => model.setThrough(event.target.checked)} />穿透框选</label>
    {chosen.length > 0 && <small role="status">已选 {chosen.length} 项</small>}</>}
  </div>;
}
