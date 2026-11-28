import { useEffect, useMemo, useRef, useState } from "react";
import { Api } from "./api";
import { configurationCode, emptyRange, maxSerial, ReleaseRange, releaseRange } from "./ReleaseRange";
import type { Effectivity, RangeDraft } from "./ReleaseRange";

type Vote = { reviewer: string; decision: "approve" | "reject"; note: string; decided_at: string };
type Rules = { minimum_reviewers: number; minimum_editing_reviewers: number; require_passing_tolerance_stacks: boolean };
type Policy = { version: number; rules: Rules };
type Release = {
  id: string; requester: string; state: "in_review" | "approved" | "rejected" | "withdrawn" | "frozen";
  drawing_id: string; drawing_revision: number; assembly_id: string; assembly_revision: number; reviewers: string[]; reviews: Vote[];
  supersedes: string | null; export_job: string | null; export_status: string | null; export_error: string | null;
  frozen_by: string | null; frozen_at: string | null;
  policy: Policy;
  effectivity?: Effectivity | null;
  configuration?: { code: string; resolved: Record<string, string> } | null;
  group_id?: string | null;
};
type Listing = { actor: string; role: "owner" | "editor" | "viewer"; policy: Policy; eligible_reviewers: string[]; releases: Release[] };

const states = { in_review: "会签中", approved: "会签通过", rejected: "已驳回", withdrawn: "已撤回", frozen: "已冻结" };
const dates = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short" });

export function EngineeringReleases({ token, project, drawing, revision, source, sourceAssembly, canSubmit, editable }: {
  token: string; project: string; drawing: string; revision: number; source: number | null;
  sourceAssembly: string | null;
  canSubmit: boolean; editable: boolean;
}) {
  const api = useMemo(() => new Api(token), [token]);
  const root = `/projects/${project}`;
  const endpoint = `${root}/engineering-releases`;
  const listing = `${endpoint}?drawing=${drawing}`;
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Listing | null>(null);
  const [reviewers, setReviewers] = useState<string[]>([]);
  const [previous, setPrevious] = useState("");
  const [policyDraft, setPolicyDraft] = useState<Policy | null>(null);
  const [selected, setSelected] = useState("");
  const [note, setNote] = useState("");
  const [range, setRange] = useState<RangeDraft | null>(null);
  const [sourceConfiguration, setSourceConfiguration] = useState<string | null>(null);
  const [resolved, setResolved] = useState<Release | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const commands = useRef(new Map<string, string>());
  const active = data?.releases.find(row => row.id === selected) ?? data?.releases[0];

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const response = await api.request(listing, { signal: controller.signal });
        const result = await response.json() as Listing;
        if (!controller.signal.aborted) { setData(result); setReadError(""); }
      } catch (failure) {
        if (!controller.signal.aborted) setReadError(String(failure));
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(read, 2300);
      }
    }
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, listing, open]);

  useEffect(() => {
    setSourceConfiguration(null);
    if (!open || !sourceAssembly || !source) return;
    let live = true;
    void api.json<{ selection: { code: string } } | null>(`${root}/assemblies/${sourceAssembly}/revisions/${source}/configuration`)
      .then(value => { if (live) setSourceConfiguration(value?.selection.code ?? null); })
      .catch(failure => { if (live) setReadError(failure instanceof Error ? failure.message : String(failure)); });
    return () => { live = false; };
  }, [api, root, sourceAssembly, source, open]);

  async function run(action: () => Promise<void>) {
    setBusy(true); setError("");
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  async function send(path: string, body: object, identified = false) {
    const key = JSON.stringify([path, body]);
    const command = commands.current.get(key) ?? crypto.randomUUID();
    if (identified) commands.current.set(key, command);
    const row = await api.json<Release>(path, identified ? { ...body, command_id: command } : body);
    commands.current.delete(key);
    setData(await api.json<Listing>(listing));
    setSelected(row.id);
  }

  const eligible = data?.eligible_reviewers ?? [];
  const chosen = reviewers.filter(member => eligible.includes(member));
  const selectionMinimum = Math.max(data?.policy.rules.minimum_reviewers ?? 1, data?.policy.rules.minimum_editing_reviewers ?? 0);
  const canManage = editable && active && !active.group_id && (data?.actor === active.requester || data?.role === "owner");
  const canVote = active?.state === "in_review" && data && active.reviewers.includes(data.actor)
    && !active.reviews.some(review => review.reviewer === data.actor);
  const effectivity = releaseRange(range);

  return <details className="inspection-card" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>发布会签</summary>
    <section aria-label="发布会签" className="property-group">
      {readError && <p role="alert" className="error">{readError}</p>}
      {error && <p role="alert" className="error">{error}</p>}
      {data && <div>
        <p>发布规则 {data.policy.version || "默认"} · 至少 {selectionMinimum} 位审核人
          {data.policy.rules.minimum_editing_reviewers ? ` · 至少 ${data.policy.rules.minimum_editing_reviewers} 位有编辑权限` : ""}
          {data.policy.rules.require_passing_tolerance_stacks ? " · 装配公差链必须全部通过" : ""}</p>
        {data.role === "owner" && !policyDraft && <button type="button" disabled={busy} onClick={() => setPolicyDraft(data.policy)}>
          编辑发布规则
        </button>}
        {data.role === "owner" && policyDraft && <form className="inspection-form" onSubmit={event => {
          event.preventDefault();
          void run(async () => {
            await api.json(`${root}/release-policy`, { base_version: policyDraft.version, rules: policyDraft.rules });
            setData(await api.json<Listing>(listing)); setPolicyDraft(null);
          });
        }}><fieldset disabled={busy}>
          <legend>发布规则</legend>
          {([["minimum_reviewers", "最少审核人数", 1], ["minimum_editing_reviewers", "最少编辑权限审核人数", 0]] as const)
            .map(([key, label, min]) => <label key={key}>{label}<input type="number" aria-label={label} required min={min} max={5} step={1}
              value={policyDraft.rules[key]} onChange={event => setPolicyDraft({ ...policyDraft,
                rules: { ...policyDraft.rules, [key]: event.target.valueAsNumber || 0 },
              })} /></label>)}
          <label className="feature-check"><input type="checkbox" checked={policyDraft.rules.require_passing_tolerance_stacks}
            onChange={event => setPolicyDraft({ ...policyDraft, rules: { ...policyDraft.rules,
              require_passing_tolerance_stacks: event.target.checked,
            } })} />要求装配公差链通过</label>
          <button type="submit">保存发布规则</button>
          <button type="button" onClick={() => setPolicyDraft(null)}>取消规则编辑</button>
        </fieldset></form>}
      </div>}
      {editable && <fieldset disabled={busy || !canSubmit}>
        <legend>提交工程图修订 {revision}</legend>
        {source !== null && <p>引用装配修订 {source}</p>}
        {sourceConfiguration && <p>装配配置 {sourceConfiguration}</p>}
        {eligible.map(member => <label key={member}><input type="checkbox" checked={chosen.includes(member)}
          disabled={chosen.length >= 5 && !chosen.includes(member)} onChange={event => setReviewers(current =>
            event.target.checked ? [...current, member] : current.filter(value => value !== member))} />{member}</label>)}
        {data && !eligible.length && <p>请先在项目中添加审核成员。</p>}
        <label className="feature-check"><input type="checkbox" checked={!!range}
          onChange={event => setRange(event.target.checked ? { ...emptyRange, configuration: sourceConfiguration ?? "" } : null)} />限定发布生效范围</label>
        {range && <ReleaseRange value={range} change={setRange} />}
        {data?.releases.some(row => row.state === "rejected" || row.state === "withdrawn") &&
          <label>接续发布单<select value={previous} onChange={event => setPrevious(event.target.value)}>
            <option value="">新发布单</option>
            {data.releases.filter(row => row.state === "rejected" || row.state === "withdrawn").map(row =>
              <option key={row.id} value={row.id}>{states[row.state]} · 图纸 {row.drawing_revision} · {row.id.slice(0, 8)}</option>)}
          </select></label>}
        <button type="button" disabled={chosen.length < selectionMinimum || effectivity === undefined} onClick={() => void run(async () => {
          await send(endpoint, { drawing_id: drawing, drawing_revision: revision, reviewers: chosen,
            supersedes: previous || null, effectivity }, true);
          setReviewers([]); setPrevious(""); setNote(""); setRange(null);
        })}>提交会签</button>
      </fieldset>}
      {data && <button type="button" disabled={busy} onClick={() => void run(async () => setData(await api.json<Listing>(listing)))}>刷新会签记录</button>}
      {data?.releases.length === 0 && <p>暂无发布单。</p>}
      {data && sourceAssembly && <details>
        <summary>查找生效发布</summary>
        <form className="inspection-form" onChange={() => setResolved(null)} onSubmit={event => {
          event.preventDefault();
          const input = new FormData(event.currentTarget);
          const params = new URLSearchParams({ assembly: sourceAssembly, configuration: String(input.get("configuration")),
            on: String(input.get("day")), serial: String(input.get("serial")) });
          setResolved(null);
          void run(async () => setResolved(await api.json<Release>(`${endpoint}/effective?${params}`)));
        }}><fieldset disabled={busy}>
          <label>查找配置<input name="configuration" aria-label="查找配置" pattern={configurationCode} required /></label>
          <label>查找日期<input name="day" aria-label="查找日期" type="date" required /></label>
          <label>查找序列号<input name="serial" aria-label="查找序列号" type="number" min={1} max={maxSerial} step={1} required /></label>
          <button type="submit">查找发布</button>
        </fieldset></form>
        {resolved && resolved.assembly_id === sourceAssembly && <section aria-label="生效发布结果">
          <p>{resolved.effectivity?.configuration} · 图纸修订 {resolved.drawing_revision} · 装配修订 {resolved.assembly_revision}</p>
          {resolved.export_status === "succeeded" && <button type="button" disabled={busy} onClick={() => void run(() =>
            api.download(`${root}/export-jobs/${resolved.export_job}/file`, `release-${resolved.id.slice(0, 8)}.zip`))}>下载生效交付包</button>}
        </section>}
      </details>}
      {data && active && <>
        <label>发布记录<select value={active.id} onChange={event => { setSelected(event.target.value); setNote(""); setError(""); }}>
          {data.releases.map(row => <option key={row.id} value={row.id}>
            {states[row.state]} · 图纸 {row.drawing_revision} · {row.id.slice(0, 8)}
          </option>)}
        </select></label>
        <p role="status" aria-label="会签状态">{states[active.state]}</p>
        <p>提交人 {active.requester} · 图纸修订 {active.drawing_revision} · 装配修订 {active.assembly_revision}</p>
        {active.configuration && <p>装配配置 {active.configuration.code}</p>}
        {active.effectivity && <p aria-label="发布生效范围">{active.effectivity.configuration} · {active.effectivity.starts_on} 至 {active.effectivity.ends_on}
          {` · 序列号 ${active.effectivity.first_serial} 至 ${active.effectivity.last_serial}`}</p>}
        <p>提审采用发布规则 {active.policy.version || "默认"}</p>
        {active.group_id && <p>此会签属于联合发布，整组冻结和撤回在「联合发布」办理。</p>}
        <button type="button" disabled={busy} onClick={() => void run(() => api.download(
          `${root}/drawings/${drawing}/revisions/${active.drawing_revision}/export/pdf`,
          `drawing-${active.drawing_revision}.pdf`,
        ))}>下载提审图纸 PDF</button>
        {active.supersedes && <button type="button" onClick={() => setSelected(active.supersedes!)}>查看上次会签</button>}
        <ul className="revision-list" aria-label="审核意见">{active.reviewers.map(member => {
          const vote = active.reviews.find(review => review.reviewer === member);
          return <li key={member}><div><span>{member} · {vote ? vote.decision === "approve" ? "通过" : "驳回" : "待签"}</span>
            {vote?.note && <p>{vote.note}</p>}
            {vote && <small>{dates.format(new Date(vote.decided_at))}</small>}</div></li>;
        })}</ul>
        {canVote && <fieldset disabled={busy}>
          <legend>我的审核</legend>
          <label>审核意见<textarea value={note} maxLength={1000} onChange={event => setNote(event.target.value)} /></label>
          {(["approve", "reject"] as const).map(decision => <button key={decision} type="button"
            disabled={decision === "reject" && !note.trim()} onClick={() => void run(() => send(
              `${endpoint}/${active.id}/vote`, { decision, note }, true,
            ))}>{decision === "approve" ? "通过会签" : "驳回会签"}</button>)}
        </fieldset>}
        {canManage && ["in_review", "approved"].includes(active.state) && <button type="button" disabled={busy}
          onClick={() => void run(() => send(`${endpoint}/${active.id}/withdraw`, {}))}>撤回会签</button>}
        {canManage && (active.state === "approved" || active.export_status === "failed") && <button type="button"
          disabled={busy} onClick={() => void run(() => send(`${endpoint}/${active.id}/freeze`, {}))}>
          {active.state === "approved" ? "冻结并生成交付包" : "重试生成交付包"}
        </button>}
        {active.frozen_at && <p>冻结人 {active.frozen_by} · {dates.format(new Date(active.frozen_at))}</p>}
        {active.export_status === "queued" || active.export_status === "running" ? <p>正在生成交付包</p> : null}
        {active.export_error && <p role="alert" className="error">{active.export_error}</p>}
        {active.export_status === "succeeded" && <button type="button" disabled={busy} onClick={() => void run(() =>
          api.download(`${root}/export-jobs/${active.export_job}/file`, `release-${active.id.slice(0, 8)}.zip`))}>下载冻结交付包</button>}
      </>}
    </section>
  </details>;
}
