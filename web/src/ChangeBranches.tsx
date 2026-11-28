import { useEffect, useRef, useState } from "react";
import type { Api, Document, Measurements, Project } from "./api";

type BranchPart = { project_id: string; name: string; base_revision: number; head: number; editable: boolean };
type Branch = { id: string; name: string; version: number; parts: BranchPart[] };
export type BranchMode = { scope: string; id: string; name: string; version: number };
export type BranchSnapshot = { version: number; base_revision: number; document: Document; measurements: Measurements };

type Conflict = { project_id: string; path: string; values: Record<string, { present: boolean; value?: unknown }> };
type Dependency = { project_id: string; feature: string; source_project_id: string; publication: string;
  current_revision: number; proposed_revision: number };
type MergeReport = { conflicts: Conflict[]; dependencies: Dependency[]; targets: { project_id: string; name: string; revision: number;
  measurements?: Measurements }[]; id?: string };

export function ChangeBranches({ api, scope, projects, project, active, canEdit, disabled, epoch, dirty, openPart, merged }: {
  api: Api; scope: string; projects: Project[]; project: string; active: BranchMode | null; canEdit: boolean;
  disabled: boolean; epoch: number; dirty: boolean; openPart: (mode: BranchMode, project: string) => Promise<void>;
  merged: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Branch[]>([]);
  const [name, setName] = useState("");
  const [members, setMembers] = useState<string[]>([project]);
  const [chosen, setChosen] = useState<string[]>([]);
  const [choices, setChoices] = useState<Record<string, Record<string, string>>>({});
  const [links, setLinks] = useState<Record<string, Record<string, string>>>({});
  const [report, setReport] = useState<MergeReport>();
  const [checked, setChecked] = useState("");
  const [working, setWorking] = useState(false);
  const [failure, setFailure] = useState("");
  const lastMerge = useRef<{ input: string; command: string } | undefined>(undefined);
  const endpoint = `/projects/${scope}/change-branches`;
  const busy = disabled || working;
  const editable = canEdit && !active && !dirty;
  const available = projects.filter(item => item.role !== "viewer" && item.current_revision > 0);
  const picked = rows.filter(row => chosen.includes(row.id));
  const heads = Object.fromEntries(picked.flatMap(row => row.parts.map(part => [part.project_id, part.head])));
  const titles = Object.fromEntries(rows.flatMap(row => row.parts.map(part => [part.project_id, part.name])));
  const input = { branches: picked.map(({ id, version }) => ({ id, version })), heads, choices, links };
  const signature = JSON.stringify(input);

  async function refresh() { setRows(await api.json<Branch[]>(endpoint)); }

  useEffect(() => {
    if (!open) return;
    let live = true;
    void api.json<Branch[]>(endpoint).then(data => { if (live) setRows(data); })
      .catch(error => { if (live) setFailure(error instanceof Error ? error.message : String(error)); });
    return () => { live = false; };
  }, [api, endpoint, open, epoch]);

  async function run(action: () => Promise<void>) {
    setWorking(true); setFailure("");
    try { await action(); }
    catch (error) { setFailure(error instanceof Error ? error.message : String(error)); }
    finally { setWorking(false); }
  }

  function choose(rows: Record<string, Record<string, string>>, project: string, key: string, value: string) {
    return { ...rows, [project]: { ...rows[project], [key]: value } };
  }

  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>跨项目变更分支</summary>
    <section className="feature-fields" aria-label="跨项目变更分支">
      {failure && <p role="alert" className="error">{failure}</p>}
      <button type="button" disabled={busy} onClick={() => void run(refresh)}>刷新分支</button>
      {editable && !!available.length && <details>
        <summary>新建变更分支</summary>
        <form className="feature-fields" onSubmit={event => {
          event.preventDefault();
          void run(async () => {
            const parts = Object.fromEntries(available.filter(item => members.includes(item.id)).map(item => [item.id, item.current_revision]));
            await api.json(endpoint, { name, parts, command_id: crypto.randomUUID() });
            setName(""); await refresh();
          });
        }}>
          <label>分支名称<input value={name} maxLength={120} required onChange={event => setName(event.target.value)} /></label>
          <fieldset disabled={busy}><legend>分支零件与起始修订</legend>
            {available.map(item => <label key={item.id} className="feature-check">
              <input type="checkbox" checked={members.includes(item.id)} disabled={members.length >= 12 && !members.includes(item.id)}
                onChange={event => setMembers(event.target.checked ? [...members, item.id] : members.filter(id => id !== item.id))} />
              {item.name} · 修订 {item.current_revision}
            </label>)}
          </fieldset>
          <button disabled={busy || !name.trim() || !available.some(item => members.includes(item.id))}>建立分支</button>
        </form>
      </details>}
      <ul className="revision-list">{rows.map(branch => <li key={branch.id}>
        <div className="feature-fields">
          <strong>{branch.name} · 版本 {branch.version}</strong>
          {editable && <label className="feature-check">
            <input type="checkbox" checked={chosen.includes(branch.id)} disabled={busy || (chosen.length >= 6 && !chosen.includes(branch.id))}
              onChange={event => {
                setChosen(event.target.checked ? [...chosen, branch.id] : chosen.filter(id => id !== branch.id));
                setChoices({}); setLinks({}); setReport(undefined); setChecked("");
              }} />合并分支 {branch.name}
          </label>}
          {branch.parts.map(part => <button key={part.project_id} type="button" disabled={busy || !canEdit || dirty || !part.editable}
            onClick={() => void run(() => openPart({ scope, id: branch.id, name: branch.name, version: branch.version }, part.project_id))}>
            编辑 {branch.name} · {part.name}
          </button>)}
        </div>
      </li>)}</ul>
      {editable && chosen.length >= 2 && <>
        <button type="button" disabled={busy} onClick={() => void run(async () => {
          setChecked("");
          setReport(await api.json<MergeReport>(endpoint + "/merge/preview", input));
          setChecked(signature);
        })}>生成合并预览</button>
        {report?.conflicts.map(conflict => <label key={`${conflict.project_id}:${conflict.path}`}>
          {titles[conflict.project_id]} · {conflict.path}
          <select value={choices[conflict.project_id]?.[conflict.path] ?? ""} disabled={busy} onChange={event => {
            setChoices(choose(choices, conflict.project_id, conflict.path, event.target.value)); setLinks({});
          }}>
            <option value="" disabled>选择保留值</option>
            {Object.entries(conflict.values).map(([source, entry]) => <option value={source} key={source}>
              {source === "main" ? "主线" : rows.find(row => row.id === source)?.name} · {entry.present ? JSON.stringify(entry.value) : "已删除"}
            </option>)}
          </select>
        </label>)}
        {report?.dependencies.map(link => <label key={`${link.project_id}:${link.feature}`}>
          {titles[link.project_id]} · {link.feature} · {link.publication}
          <select value={links[link.project_id]?.[link.feature] ?? ""} disabled={busy}
            onChange={event => setLinks(choose(links, link.project_id, link.feature, event.target.value))}>
            <option value="" disabled>选择衍生修订</option>
            <option value="adopt">采用 {titles[link.source_project_id]} 修订 {link.proposed_revision}</option>
            <option value="keep">保留 {titles[link.source_project_id]} 修订 {link.current_revision}</option>
          </select>
        </label>)}
        {report?.targets.map(part => <p key={part.project_id}>{part.name} · 目标修订 {part.revision}
          {part.measurements?.size && ` · ${part.measurements.size.map(value => Number(value.toFixed(4))).join(" × ")} mm`}</p>)}
        {!!report?.targets.length && !report.conflicts.length && !report.dependencies.length && checked === signature &&
          <button type="button" disabled={busy} onClick={() => void run(async () => {
            if (lastMerge.current?.input !== signature) lastMerge.current = { input: signature, command: crypto.randomUUID() };
            const result = await api.json<MergeReport>(endpoint + "/merge", { ...input, command_id: lastMerge.current.command });
            setReport(result); setChecked(""); setChosen([]); setChoices({}); setLinks({});
            await refresh(); await merged();
          })}>确认合并到主线</button>}
      </>}
      {report?.id && <p role="status">已合并到主线 · {report.targets.length} 个零件</p>}
    </section>
  </details>;
}
