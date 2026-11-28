import { useEffect, useRef, useState } from "react";
import type { Api, Project } from "./api";

export type Leaf = { path: string[]; names: string[]; project_id: string; revision: number };
type Branch = { id: string; name: string; leaf?: Leaf; children: Map<string, Branch> };

function tree(leaves: Leaf[]) {
  const root = new Map<string, Branch>();
  for (const leaf of leaves) {
    let level = root;
    for (const [index, id] of leaf.path.entries()) {
      let node = level.get(id);
      if (!node) {
        node = { id, name: leaf.names[index], children: new Map() };
        level.set(id, node);
      }
      if (index === leaf.path.length - 1) node.leaf = leaf;
      level = node.children;
    }
  }
  return [...root.values()];
}

function OccurrenceBranches({ nodes, expand, select, busy }: {
  nodes: Branch[]; expand: boolean; select: (leaf: Leaf) => void; busy: boolean;
}) {
  return <ul className="occurrence-list">{nodes.map(node => <li key={node.id}>
    {node.leaf ? <button type="button" disabled={busy} onClick={() => select(node.leaf!)}
      aria-label={"隔离 " + node.leaf.path.join(" / ")}>{node.name} <small>{node.id}</small></button>
      : <details open={expand || undefined}>
        <summary>{node.name} <small>{node.id}</small></summary>
        <OccurrenceBranches nodes={[...node.children.values()]} expand={expand} select={select} busy={busy} />
      </details>}
  </li>)}</ul>;
}

export function AssemblyOccurrences({ api, endpoint, disabled, show, focused, focus, parts, isolated, openSource, advance }: {
  api: Api; endpoint: string; disabled: boolean; show: (mesh: ArrayBuffer | null) => void;
  focused: string; focus: (key: string) => void; parts: Project[]; isolated: boolean;
  openSource?: (part: Project) => void; advance?: (leaf: Leaf, target: number) => void;
}) {
  const [visible, setVisible] = useState(false);
  const [leaves, setLeaves] = useState<Leaf[]>([]);
  const [query, setQuery] = useState("");
  const selection = leaves.find(leaf => leaf.path.join("/") === focused);
  const part = parts.find(item => item.id === selection?.project_id);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const picking = useRef<AbortController | null>(null);
  const found = leaves.filter(leaf => (leaf.names.join(" / ") + " " + leaf.path.join(" / ")).toLowerCase()
    .includes(query.trim().toLowerCase()));

  useEffect(() => { if (focused) setVisible(true); }, [focused]);
  useEffect(() => {
    if (!visible) return;
    const controller = new AbortController();
    void api.request(endpoint + "/occurrences", { signal: controller.signal })
      .then(response => response.json()).then(rows => {
        if (!controller.signal.aborted) setLeaves(rows);
      }).catch(failure => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure));
      });
    return () => controller.abort();
  }, [api, endpoint, visible]);

  useEffect(() => () => picking.current?.abort(), [endpoint]);

  async function isolate(leaf: Leaf) {
    const controller = new AbortController();
    picking.current?.abort();
    picking.current = controller;
    setLoading(true);
    setError("");
    try {
      const mesh = await api.request(endpoint + "/occurrence/mesh", {
          method: "POST", body: JSON.stringify({ path: leaf.path }), signal: controller.signal,
        }).then(response => response.arrayBuffer());
      if (controller.signal.aborted) return;
      focus(leaf.path.join("/"));
      show(mesh);
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  return <details className="occurrence-inspector" open={visible} onToggle={event => setVisible(event.currentTarget.open)}>
    <summary>装配层级</summary>
    <input aria-label="搜索装配层级" placeholder="名称或实例路径" value={query} onChange={event => setQuery(event.target.value)} />
    <p role="status">{found.length} 个叶实例</p>
    {error && <p role="alert" className="error">{error}</p>}
    {selection && <div className="occurrence-source">
      <p>{selection.path.join(" / ")}</p>
      <p>{part?.name ?? selection.names.at(-1)} · 源修订 {selection.revision}</p>
      {!isolated && <button type="button" disabled={disabled || loading} onClick={() => void isolate(selection)}>精确查看所选实例</button>}
      {part && openSource && <button type="button" disabled={disabled || loading}
        onClick={() => openSource(part)}>打开源零件 · 修订 {part.current_revision}</button>}
      {part && advance && part.current_revision > selection.revision && <button type="button" disabled={disabled || loading}
        onClick={() => advance(selection, part.current_revision)}>仅此实例采用修订 {part.current_revision}</button>}
      <button type="button" disabled={loading} onClick={() => { focus(""); show(null); }}>返回总装</button>
    </div>}
    <OccurrenceBranches nodes={tree(found)} expand={!!query.trim()} select={leaf => void isolate(leaf)} busy={disabled || loading} />
  </details>;
}
