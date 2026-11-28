import { useEffect, useMemo, useRef, useState } from "react";
import { Api } from "./api";
import type { Project } from "./api";
import { emptyRange, ReleaseRange, releaseRange } from "./ReleaseRange";
import type { Effectivity, RangeDraft } from "./ReleaseRange";

type PartRevision = { project_id: string; revision: number };
type PublicationEdge = { consumer: PartRevision; source: PartRevision; feature: string; publication: string };
type Drawing = { id: string; name: string; revision: number; assembly_revision: number; assembly_current: number;
  part_revisions: number[]; adopted: boolean; part_trace: { roots: PartRevision[]; links: PublicationEdge[] };
  part_names: Record<string, string> };
type Impact = { id: string; name: string; editable: boolean; drawings: Drawing[]; reviewers: string[];
  policy: { rules: { minimum_reviewers: number; minimum_editing_reviewers: number } } };
type Draft = { drawing: string; reviewers: string[]; range: RangeDraft | null };
type State = "in_review" | "approved" | "rejected" | "withdrawn" | "frozen";
type Member = { id: string; project_id: string; project_name: string; state: State; drawing_revision: number; assembly_revision: number;
  reviewers: string[]; reviews: { reviewer: string; decision: "approve" | "reject"; note: string }[];
  export_status: string | null; export_error: string | null; export_job: string | null; effectivity: Effectivity | null };
type Group = { id: string; title: string; state: State; can_manage: boolean; members: Member[];
  part: { project_id: string; revision: number } };

const endpoint = "/release-groups";
const states = { in_review: "会签中", approved: "会签通过", rejected: "已驳回", withdrawn: "已撤回", frozen: "已冻结" };
const isReady = (drawing: Drawing) => drawing.adopted && drawing.assembly_current === drawing.assembly_revision;
const partRevision = (part: PartRevision, names: Record<string, string>) => `${names[part.project_id]} 修订 ${part.revision}`;

export function ReleaseGroups({ token, project, parts, editable, visible }: {
  token: string; project: string; parts: Project[]; editable: boolean; visible: boolean;
}) {
  const api = useMemo(() => new Api(token), [token]);
  const listing = `/projects/${project}/release-groups`;
  const [open, setOpen] = useState(false);
  const [groups, setGroups] = useState<Group[]>([]);
  const [selected, setSelected] = useState("");
  const [partId, setPart] = useState("");
  const [revision, setRevision] = useState(0);
  const [title, setTitle] = useState("");
  const [impact, setImpact] = useState<Impact[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const pending = useRef<{ key: string; id: string } | undefined>(undefined);
  const active = groups.find(group => group.id === selected) ?? groups[0];
  const part = parts.find(item => item.id === partId);

  useEffect(() => {
    if (!visible || !open) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const response = await api.request(listing, { signal: abort.signal });
        const rows = await response.json() as Group[];
        if (!abort.signal.aborted) { setGroups(rows); setReadError(""); }
      } catch (failure) {
        if (!abort.signal.aborted) setReadError(String(failure));
      } finally {
        if (!abort.signal.aborted) timer = setTimeout(read, 2200);
      }
    }
    void read();
    return () => { abort.abort(); clearTimeout(timer); };
  }, [api, listing, open, visible]);

  async function run(action: () => Promise<void>) {
    setBusy(true); setError("");
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function choose(row: Impact, changes: Partial<Draft>) {
    setDrafts(current => ({ ...current, [row.id]: { ...(current[row.id] ?? { drawing: "", reviewers: [], range: null }), ...changes } }));
  }

  function showGroup(group: Group) {
    setGroups(current => [group, ...current.filter(row => row.id !== group.id)]);
    setSelected(group.id);
  }

  const chosen = (impact ?? []).flatMap(row => {
    const entry = drafts[row.id];
    const drawing = row.drawings.find(item => entry?.drawing === item.id && isReady(item));
    return drawing && entry ? [{ row, entry, drawing }] : [];
  });
  const submitReady = chosen.length >= 2 && chosen.some(item => item.row.id === project) && title.trim() && chosen.every(({ row, entry }) =>
    entry.reviewers.length >= Math.max(row.policy.rules.minimum_reviewers, row.policy.rules.minimum_editing_reviewers) &&
    releaseRange(entry.range) !== undefined);

  function submit() {
    const payload = { title: title.trim(), part: { kind: "part", project_id: partId, revision },
      members: chosen.map(({ row, entry, drawing }) => ({ project_id: row.id, drawing_id: drawing.id,
        drawing_revision: drawing.revision, reviewers: entry.reviewers, effectivity: releaseRange(entry.range) })) };
    const key = JSON.stringify(payload);
    if (pending.current?.key !== key) pending.current = { key, id: crypto.randomUUID() };
    return run(async () => {
      const group = await api.json<Group>(endpoint, { ...payload, command_id: pending.current!.id });
      pending.current = undefined;
      setDrafts({}); setTitle(""); showGroup(group);
    });
  }

  return <details className="inspection-card" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>联合发布</summary>
    <section aria-label="联合发布" className="property-group">
      {error && <p role="alert" className="error">{error}</p>}
      {readError && <p role="alert" className="error">{readError}</p>}
      {editable && <fieldset disabled={busy}>
        <legend>共用件变更</legend>
        <label>共用零件<select aria-label="共用零件" value={partId} onChange={event => {
          const next = parts.find(item => item.id === event.target.value);
          setPart(next?.id ?? ""); setRevision(next?.current_revision ?? 0); setImpact(null); setDrafts({});
        }}><option value="">选择共用零件</option>{parts.filter(item => item.current_revision > 0).map(item =>
          <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label>目标零件修订<input aria-label="目标零件修订" type="number" min={1} max={part?.current_revision} step={1}
          value={revision || ""} onChange={event => { setRevision(event.target.valueAsNumber || 0); setImpact(null); setDrafts({}); }} /></label>
        <button type="button" disabled={!part || revision <= 0 || revision > part.current_revision || !Number.isInteger(revision)}
          onClick={() => void run(async () => {
            setDrafts({}); setImpact(await api.json<Impact[]>(`${endpoint}/impact?${new URLSearchParams({ part: partId, revision: String(revision) })}`));
          })}>检查受影响项目</button>
        {impact && <>
          {impact.length === 0 && <p>可见项目中没有引用此零件的工程图。</p>}
          {!!impact.length && <label>变更名称<input aria-label="变更名称" maxLength={120} value={title}
            onChange={event => setTitle(event.target.value)} /></label>}
          {impact.map(row => {
            const entry = drafts[row.id];
            return <section key={row.id} aria-label={row.name} className="drawing-note">
              <h3>{row.name}</h3>
              <ul>{row.drawings.map(drawing => <li key={drawing.id}>{drawing.name} · 图纸 {drawing.revision} · 装配 {drawing.assembly_revision}
                {` · 共用件修订 ${drawing.part_revisions.join("、")}`}
                {!isReady(drawing) && " · 等待更新基线"}
                {drawing.part_trace.links.length > 0 && <details>
                  <summary>查看衍生引用</summary>
                  <ul>{drawing.part_trace.links.map(edge =>
                    <li key={`${edge.consumer.project_id}/${edge.consumer.revision}/${edge.feature}`}>
                      {partRevision(edge.consumer, drawing.part_names)} 引用 {partRevision(edge.source, drawing.part_names)}
                      {` · ${edge.publication} · 特征 ${edge.feature}`}
                    </li>)}</ul>
                </details>}
              </li>)}</ul>
              {row.editable && row.drawings.some(isReady) && <label>联合发布图纸<select aria-label="联合发布图纸"
                value={entry?.drawing ?? ""} onChange={event => choose(row, { drawing: event.target.value })}>
                <option value="">选择发布图纸</option>{row.drawings.filter(isReady).map(drawing =>
                  <option key={drawing.id} value={drawing.id}>{drawing.name} · 修订 {drawing.revision}</option>)}</select></label>}
              {entry?.drawing && <>
                {row.reviewers.map(name => <label key={name}><input type="checkbox" checked={entry.reviewers.includes(name)}
                  disabled={entry.reviewers.length >= 5 && !entry.reviewers.includes(name)} onChange={event => choose(row,
                    { reviewers: event.target.checked ? [...entry.reviewers, name] : entry.reviewers.filter(item => item !== name) })} />{name}</label>)}
                <label className="feature-check"><input type="checkbox" checked={!!entry.range}
                  onChange={event => choose(row, { range: event.target.checked ? emptyRange : null })} />限定发布生效范围</label>
                {entry.range && <ReleaseRange value={entry.range} change={range => choose(row, { range })} />}
              </>}
            </section>;
          })}
          <button type="button" disabled={!submitReady} onClick={() => void submit()}>发起联合会签</button>
        </>}
      </fieldset>}
      {groups.length > 0 && active && <>
        <label>联合发布记录<select aria-label="联合发布记录" value={active.id} onChange={event => setSelected(event.target.value)}>
          {groups.map(group => <option key={group.id} value={group.id}>{group.title} · {states[group.state]}</option>)}
        </select></label>
        <p role="status" aria-label="联合发布状态">{states[active.state]}</p>
        <p>{parts.find(item => item.id === active.part.project_id)?.name ?? "共用件"} · 修订 {active.part.revision}</p>
        <ul className="revision-list" aria-label="参与项目">{active.members.map(member => <li key={member.id}><div>
          <strong>{member.project_name}</strong>
          <p>{states[member.state]} · 图纸 {member.drawing_revision} · 装配 {member.assembly_revision}</p>
          {member.reviewers.map(name => {
            const vote = member.reviews.find(item => item.reviewer === name);
            return <p key={name}>{name} · {vote ? vote.decision === "approve" ? "通过" : "驳回" : "待签"}{vote?.note && ` · ${vote.note}`}</p>;
          })}
          {member.effectivity && <p>{member.effectivity.configuration} · {member.effectivity.starts_on} 至 {member.effectivity.ends_on}
            {` · 序列号 ${member.effectivity.first_serial} 至 ${member.effectivity.last_serial}`}</p>}
          {member.export_error && <p role="alert" className="error">{member.export_error}</p>}
          {(member.export_status === "queued" || member.export_status === "running") && <p>正在生成交付包</p>}
          {member.export_status === "succeeded" && <button type="button" disabled={busy} onClick={() => void run(() =>
            api.download(`/projects/${member.project_id}/export-jobs/${member.export_job}/file`, `release-${member.id.slice(0, 8)}.zip`))}>
            下载 {member.project_name} 交付包</button>}
        </div></li>)}</ul>
        {active.can_manage && active.state === "approved" && <button type="button" disabled={busy} onClick={() => void run(async () =>
          showGroup(await api.json<Group>(`${endpoint}/${active.id}/freeze`, {})))}>冻结整组</button>}
        {active.can_manage && !["frozen", "withdrawn"].includes(active.state) && <button type="button" disabled={busy}
          onClick={() => void run(async () => showGroup(await api.json<Group>(`${endpoint}/${active.id}/withdraw`, {})))}>撤回整组</button>}
        {active.can_manage && active.state === "frozen" && active.members.some(member => member.export_status === "failed") &&
          <button type="button" disabled={busy} onClick={() => void run(async () =>
            showGroup(await api.json<Group>(`${endpoint}/${active.id}/freeze`, {})))}>重试未完成交付</button>}
        {active.state === "frozen" && active.members.every(member => member.export_status === "succeeded") &&
          <button type="button" disabled={busy} onClick={() => void run(() =>
            api.download(`${endpoint}/${active.id}/manifest`, `joint-release-${active.id}.json`))}>下载联合清单</button>}
      </>}
    </section>
  </details>;
}
