import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import { formatNumber, viewNames } from "./drawingDocument";
import type { Document, Sheet } from "./drawingDocument";

type Format = "pdf" | "dxf";
type Action = "change" | "clarify" | "inspect" | "deliver";
type Summary = { id: string; prompt: string; base_revision: number; action: Action };
export type Proposal = { id: string; prompt: string; base_revision: number; document: Document | null;
  plan: { action: Action; message: string; format?: Format };
  measurements: { sheet_summary?: Pick<Sheet, "scale_label" | "views" | "bom" | "annotations">;
    delivery?: { revision: number; format: Format } } | null };

const labels = { change: "工程图方案", clarify: "待确认", inspect: "图纸检查", deliver: "交付准备" };

export function DrawingAgent({ token, endpoint, revision, draft, dirty, disabled, history, describeSource,
  preview, confirm, dismiss, queueDelivery }: {
  token: string; endpoint: string; revision: number; draft: Document; dirty: boolean; disabled: boolean;
  history: { revision: number; document_proposal_id?: string | null }[];
  describeSource: (document: Document) => string;
  preview: (proposal: Proposal) => Promise<void>; confirm: (proposal: Proposal) => Promise<void>; dismiss: () => void;
  queueDelivery?: (revision: number, format: Format) => Promise<void>;
}) {
  const [prompt, setPrompt] = useState("");
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [records, setRecords] = useState<Summary[]>([]);
  const [sent, setSent] = useState<Document | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = endpoint + "/agent/proposals";

  useEffect(() => {
    const abort = new AbortController();
    void new Api(token).request(path, { signal: abort.signal }).then(response => response.json()).then((items: Summary[]) => {
      if (!abort.signal.aborted) setRecords(items);
    }).catch(failure => { if (!abort.signal.aborted) setError(String(failure)); });
    return () => abort.abort();
  }, [token, path]);

  async function run(operation: (api: Api) => Promise<void>) {
    setBusy(true);
    setError("");
    try { await operation(new Api(token)); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  const eligible = proposal && proposal.base_revision === revision && (sent ? sent === draft : !dirty);
  const applied = proposal && history.find(row => row.document_proposal_id === proposal.id);
  const result = proposal?.measurements?.sheet_summary;
  const delivery = proposal?.measurements?.delivery ??
    (applied && proposal?.plan.format ? { revision: applied.revision, format: proposal.plan.format } : null);

  function generate(event: FormEvent) {
    event.preventDefault();
    if (!prompt.trim() || busy || disabled) return;
    void run(async api => {
      const next = await api.json<Proposal>(path, { base_revision: revision, draft, prompt: prompt.trim(),
        reply_to: eligible && proposal.plan.action === "clarify" ? proposal.id : null });
      dismiss();
      setProposal(next);
      setSent(draft);
      setPrompt("");
      setRecords(items => [{ id: next.id, prompt: next.prompt, base_revision: next.base_revision,
        action: next.plan.action }, ...items].slice(0, 50));
    });
  }

  return <details className="assembly-inspector-section">
    <summary>工程图 Agent</summary>
    <form className="agent-form" onSubmit={generate}>
      <label>描述图纸任务<textarea rows={4} maxLength={4000} required value={prompt} disabled={busy || disabled}
        onChange={event => setPrompt(event.target.value)} /></label>
      <button className="primary" disabled={!prompt.trim() || busy || disabled}>
        {busy ? "正在处理" : "生成图纸方案"}</button>
    </form>
    {records.length > 0 && <label>方案记录<select aria-label="工程图 Agent 方案记录" value={proposal?.id ?? ""}
      disabled={busy || disabled} onChange={event => {
        const id = event.target.value;
        if (id) void run(async api => {
          const next = await api.json<Proposal>(path + "/" + id);
          dismiss();
          setProposal(next); setSent(null);
        });
      }}>
      <option value="">选择历史方案</option>
      {records.map(item => <option key={item.id} value={item.id}>修订 {item.base_revision} · {item.prompt}</option>)}
    </select></label>}
    {error && <p role="alert" className="error">{error}</p>}
    {proposal && <section className="agent-result" aria-label="工程图 Agent 结果">
      <h2>{labels[proposal.plan.action]}</h2>
      <p>{proposal.plan.message}</p>
      {proposal.document && <p>{proposal.document.title} · {proposal.document.paper} · {describeSource(proposal.document)}</p>}
      {result && <>
        <p>比例 {result.scale_label}</p>
        <dl>{result.views.map(view => <div key={view.id}>
          <dt>{viewNames[view.kind]}</dt><dd>{view.size.map(value => formatNumber.format(value)).join(" × ")} mm
            {view.holes?.map(hole => <span key={hole.diameter_mm}> · {hole.count}×Ø{formatNumber.format(hole.diameter_mm)}</span>)}
          </dd>
        </div>)}</dl>
        {result.bom && <p>明细 {result.bom.length} 项 · {result.bom.reduce((count, item) => count + item.quantity, 0)} 件</p>}
        {result.annotations?.length ? <ul>{result.annotations.map(mark => <li key={mark.id}>{mark.id} · {mark.text}</li>)}</ul> : null}
      </>}
      {proposal.document && (applied ? <p>已保存为图纸修订 {applied.revision}。</p>
        : eligible ? <div className="agent-actions">
          <button type="button" disabled={disabled || busy} onClick={() => void preview(proposal)}>预览 Agent 图纸</button>
          <button type="button" className="primary" disabled={disabled || busy}
            onClick={() => void confirm(proposal)}>应用 Agent 图纸方案</button>
          <button type="button" disabled={disabled || busy} onClick={dismiss}>回到图纸草稿</button>
        </div> : <p>草稿或基础修订已变化，请重新生成方案。</p>)}
      {delivery && <button type="button" disabled={disabled || busy} onClick={() => void run(api => api.download(
        endpoint + `/revisions/${delivery.revision}/export/${delivery.format}`,
        `drawing-${delivery.revision}.${delivery.format}`,
      ))}>下载图纸修订 {delivery.revision} {delivery.format.toUpperCase()}</button>}
      {delivery && queueDelivery && <button type="button" disabled={disabled || busy} onClick={() =>
        void queueDelivery(delivery.revision, delivery.format)}>后台交付图纸方案</button>}
    </section>}
  </details>;
}
