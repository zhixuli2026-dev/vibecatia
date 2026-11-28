import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import { ContactResult } from "./ContactStudy";
import type { ContactSummary } from "./ContactStudy";
import type { ExportFormat } from "./api";
import type { AssemblyDocument, AssemblyMeasurements, Proximity } from "./AssemblyWorkbench";
import { mechanismLabels } from "./MechanismClosure";
import type { MechanismReport } from "./MechanismClosure";

type Summary = { id: string; prompt: string; base_revision: number; action: string };
export type Proposal = { id: string; prompt: string; base_revision: number; document: AssemblyDocument | null;
  plan: { action: "change" | "inspect" | "clarify" | "deliver"; message: string; commands: Record<string, unknown>[] };
  measurements: { measurements?: AssemblyMeasurements; proximity?: Proximity;
    mechanism?: MechanismReport;
    contact?: ContactSummary;
    delivery?: { revision: number; format: ExportFormat } } | null };

const labels = { change: "装配方案", inspect: "检查结果", clarify: "待确认", deliver: "交付准备" };
const commands: Record<string, string> = {
  set_instance: "添加或更新组件", remove_instance: "移除组件", set_mate: "添加或更新配合", remove_mate: "移除配合",
};
const proximity = { contact: "接触", interference: "干涉", clearance: "有间隙" };
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });

export function AssemblyAgent({ token, endpoint, revision, draft, selected, disabled, dirty, activeProposal,
  preview, confirm, discard, queueDelivery }: {
  token: string; endpoint: string; revision: number; draft: AssemblyDocument; selected: string; disabled: boolean;
  dirty: boolean; activeProposal: string | null; preview: (proposal: Proposal) => Promise<void>;
  confirm: (proposal: Proposal) => Promise<void>; discard: () => void;
  queueDelivery?: (revision: number, format: ExportFormat) => Promise<void>;
}) {
  const [prompt, setPrompt] = useState("");
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [history, setHistory] = useState<Summary[]>([]);
  const [sent, setSent] = useState<AssemblyDocument | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = endpoint + "/agent/proposals";

  useEffect(() => {
    const abort = new AbortController();
    void new Api(token).request(path, { signal: abort.signal }).then(response => response.json()).then((items: Summary[]) => {
      if (!abort.signal.aborted) setHistory(items);
    }).catch(failure => { if (!abort.signal.aborted) setError(String(failure)); });
    return () => abort.abort();
  }, [token, path]);

  async function run(operation: (api: Api) => Promise<void>) {
    setBusy(true); setError("");
    try { await operation(new Api(token)); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function generate(event: FormEvent) {
    event.preventDefault();
    if (!prompt.trim() || busy || disabled) return;
    void run(async api => {
      const response = await api.json<Proposal>(path, { base_revision: revision, draft, prompt: prompt.trim(),
        selected_instance: selected || null, reply_to: proposal?.base_revision === revision &&
          proposal.plan.action === "clarify" && sent === draft ? proposal.id : null });
      setProposal(response); setSent(draft); setPrompt("");
      setHistory(current => [{ id: response.id, prompt: response.prompt, base_revision: response.base_revision,
        action: response.plan.action }, ...current.filter(item => item.id !== response.id)]);
    });
  }

  const eligible = proposal && proposal.base_revision === revision && (sent ? sent === draft : !dirty);
  const alreadyApplied = proposal?.id === activeProposal;
  const result = proposal?.measurements;
  return <details className="assembly-inspector-section">
    <summary>装配 Agent</summary>
    <form className="agent-form" onSubmit={generate}>
      <label>描述装配任务<textarea aria-label="描述装配任务" rows={4} maxLength={4000} required value={prompt}
        disabled={busy || disabled} onChange={event => setPrompt(event.target.value)} /></label>
      <button type="submit" className="primary" disabled={!prompt.trim() || busy || disabled}>
        {busy ? "正在处理" : "生成装配方案"}</button>
    </form>
    {history.length > 0 && <label>方案记录<select aria-label="装配 Agent 方案记录" value={proposal?.id ?? ""}
      disabled={busy || disabled} onChange={event => {
        const id = event.target.value;
        if (id) void run(async api => { setProposal(await api.json<Proposal>(path + "/" + id)); setSent(null); });
      }}>
      <option value="">选择历史方案</option>
      {history.map(item => <option key={item.id} value={item.id}>修订 {item.base_revision} · {item.prompt}</option>)}
    </select></label>}
    {error && <p role="alert" className="error">{error}</p>}
    {proposal && <section className="agent-result" aria-label="装配 Agent 结果">
      <h2>{labels[proposal.plan.action]}</h2><p>{proposal.plan.message}</p>
      {result?.measurements && <p>{result.measurements.size.map(value => number.format(value)).join(" × ")} mm
        · {result.measurements.instance_count} 个组件</p>}
      {result?.proximity && <dl>
        <div><dt>检查结果</dt><dd>{proximity[result.proximity.status]}</dd></div>
        <div><dt>最小间隙</dt><dd>{number.format(result.proximity.gap_mm)} mm</dd></div>
        <div><dt>干涉体积</dt><dd>{number.format(result.proximity.overlap_mm3)} mm³</dd></div>
      </dl>}
      {result?.mechanism && <p>{mechanismLabels[result.mechanism.status]} · {result.mechanism.evaluated_poses} 个实测位姿</p>}
      {result?.contact && <ContactResult key={proposal.id} result={result.contact} api={new Api(token)} endpoint={endpoint} />}
      {proposal.plan.commands.length > 0 && <details><summary>待执行命令</summary><ul className="agent-commands">
        {proposal.plan.commands.map((command, index) => <li key={index}>
          {commands[String(command.kind)] ?? String(command.kind)}
          <span>{String(command.id ?? (command.instance as { id?: string } | undefined)?.id ??
            (command.mate as { id?: string } | undefined)?.id ?? "")}</span>
        </li>)}
      </ul></details>}
      {proposal.document && (alreadyApplied ? <p>方案已保存。</p> : eligible ? <div className="agent-actions">
        <button type="button" disabled={disabled || busy} onClick={() => void preview(proposal)}>预览 Agent 装配</button>
        <button type="button" className="primary" disabled={disabled || busy} onClick={() => void confirm(proposal)}>应用 Agent 方案</button>
        <button type="button" disabled={disabled || busy} onClick={discard}>回到装配草稿</button>
      </div> : <p>草稿或基础修订已变化，请重新生成方案。</p>)}
      {result?.delivery && <button type="button" disabled={busy || disabled} onClick={() => void run(api => {
        const delivery = result.delivery!;
        return api.download(endpoint + `/revisions/${delivery.revision}/export/${delivery.format}`,
          `assembly-${delivery.revision}.${delivery.format}`);
      })}>下载修订 {result.delivery.revision} {result.delivery.format.toUpperCase()}</button>}
      {result?.delivery && queueDelivery && <button type="button" disabled={busy || disabled} onClick={() =>
        void queueDelivery(result.delivery!.revision, result.delivery!.format)}>后台交付装配方案</button>}
    </section>}
  </details>;
}
