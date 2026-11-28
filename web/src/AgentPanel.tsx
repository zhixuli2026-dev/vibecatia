import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import { geometryMeasurementNames, measurementUnits } from "./GeometryMeasurements";
import { parameterText } from "./ParameterEditor";
import type { AgentProposal, Document, EdgeReference, PlanarFaceReference } from "./api";
import { faceLabel } from "./model";

const commandNames: Record<string, string> = {
  define_geometry_set: "定义几何集", move_geometry_member: "移动几何集成员",
  set_parameter: "设置参数", add_feature: "添加特征", replace_feature: "修改特征",
  remove_feature: "删除特征", set_outputs: "设置输出", set_suppression: "设置特征抑制", set_publication: "更新发布几何",
  set_configuration: "切换配置", set_design_check: "更新设计检查", set_material: "设置材料",
};

type Props = {
  token: string;
  projectId: string;
  revision: number;
  draft: Document;
  selection: string;
  selectedFace: PlanarFaceReference | null;
  selectedEdge: EdgeReference | null;
  disabled: boolean;
  historyId: string | null;
  activeProposalId: string | null;
  onPreview: (proposal: AgentProposal) => Promise<void>;
  onApply: (proposal: AgentProposal) => Promise<void>;
  onDiscard: (proposal: AgentProposal) => void;
  onStart: () => void;
};

export function AgentPanel({
  token, projectId, revision, draft, selection, selectedFace, selectedEdge, disabled, historyId, activeProposalId,
  onPreview, onApply, onDiscard, onStart,
}: Props) {
  const [prompt, setPrompt] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [proposal, setProposal] = useState<AgentProposal | null>(null);
  const [comparison, setComparison] = useState<AgentProposal | null>(null);
  const [inputDraft, setInputDraft] = useState<Document | null>(null);
  const [applyNow, setApplyNow] = useState(false);
  const currentInput = useRef({ draft, revision, disabled });
  currentInput.current = { draft, revision, disabled };
  const mounted = useRef(false);
  const path = "/projects/" + projectId + "/agent/proposals";

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    if (!historyId) return;
    const controller = new AbortController();
    const api = new Api(token);
    setPending(true);
    setError("");
    api.request(path + "/" + historyId, { signal: controller.signal })
      .then(response => response.json())
      .then(async (saved: AgentProposal) => {
        const source = saved.plan.variant_of ? await api.request(path + "/" + saved.plan.variant_of, { signal: controller.signal })
          .then(response => response.json() as Promise<AgentProposal>) : saved.plan.action === "compare" ? saved : null;
        if (!controller.signal.aborted) {
          setProposal(saved);
          setComparison(source);
          setInputDraft(null);
        }
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) {
          setError(failure instanceof Error ? failure.message : String(failure));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setPending(false);
      });
    return () => controller.abort();
  }, [token, path, historyId]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!prompt.trim() || pending || disabled) return;
    setPending(true);
    setError("");
    setApplyNow(false);
    onStart();
    try {
      const replyTo = proposal?.plan.action === "clarify" && proposal.base_revision === revision && draft === inputDraft
        ? proposal.id : null;
      const next = await new Api(token).json<AgentProposal>(path, {
        base_revision: revision, prompt: prompt.trim(),
        selected_feature: draft.features.some(item => item.id === selection) ? selection : null,
        selected_face: selectedFace,
        selected_edge: selectedEdge,
        draft, reply_to: replyTo,
      });
      setProposal(next);
      setComparison(next.plan.action === "compare" ? next : null);
      setInputDraft(draft);
      setPrompt("");
      if (applyNow && mounted.current && next.plan.action === "change" && next.document) {
        const active = currentInput.current;
        if (active.draft !== draft || active.revision !== revision || active.disabled) {
          setError("规划期间当前草稿或修订已变化。请核对当前工作后重新生成方案。");
        } else await onApply(next);
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setPending(false);
    }
  }

  async function selectAlternative(id: string) {
    if (!comparison || draft !== inputDraft || comparison.base_revision !== revision || pending || disabled) return;
    setPending(true); setError("");
    try {
      const next = await new Api(token).json<AgentProposal>(path + "/" + id);
      const active = currentInput.current;
      if (!mounted.current || active.revision !== revision || active.draft !== draft || active.disabled) return;
      setProposal(next);
      await onPreview(next);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally { setPending(false); }
  }

  const changed = proposal?.document && inputDraft ? Object.entries(proposal.document.parameters)
    .filter(([name, value]) => JSON.stringify(inputDraft?.parameters[name]) !== JSON.stringify(value)) : [];
  const alreadyApplied = proposal !== null && activeProposalId === proposal.id;
  const editable = proposal?.document != null && proposal.base_revision === revision && draft === inputDraft;
  const canCompare = comparison?.base_revision === revision && draft === inputDraft;

  return <section className="agent-panel" aria-label="建模助手">
    <form className="agent-form" onSubmit={submit}>
      <label htmlFor="agent-prompt">描述建模或修改需求</label>
      {selection && <p className="selection">当前选区 · {selection}{selectedFace && " " + faceLabel(selectedFace) + " 面"}
        {selectedEdge && " · 几何边"}</p>}
      <textarea id="agent-prompt" rows={5} value={prompt} disabled={pending || disabled}
        onChange={event => setPrompt(event.target.value)} />
      <label className="feature-check"><input type="checkbox" checked={applyNow} disabled={pending || disabled}
        onChange={event => setApplyNow(event.target.checked)} />校验通过后直接保存本次修改</label>
      <button type="submit" className="primary" disabled={pending || disabled || !prompt.trim()}>
        {pending ? "规划中" : applyNow ? "生成并保存" : "生成方案"}
      </button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
    {comparison && <section className="agent-result" aria-label="备选方案比较">
      <h2>备选方案比较</h2><p>{comparison.plan.message}</p>
      <ul className="agent-alternatives">{comparison.plan.alternatives?.map(option => <li key={option.id}>
        <strong>{option.label}</strong>
        <p>{option.measurements.size.map(value => Number(value.toFixed(3))).join(" × ")} mm ·
          {" "}{Number(option.measurements.volume.toFixed(3))} mm³</p>
        {option.measurements.geometric_checks?.map((result, index) => <p key={index}>
          {geometryMeasurementNames[result.kind]} {Number(result.value.toPrecision(7))} {measurementUnits[result.unit]}
        </p>)}
        <button type="button" disabled={pending || disabled || !canCompare} aria-pressed={proposal?.id === option.id}
          onClick={() => void selectAlternative(option.id)}>预览 {option.label}</button>
      </li>)}</ul>
    </section>}
    {proposal && proposal.plan.action !== "compare" && <section className="agent-result" aria-label="Agent 方案">
      <h2>{proposal.plan.action === "clarify" ? "待确认" : proposal.plan.action === "inspect" ? "检查结果" : "建模方案"}</h2>
      <p className="agent-request">{proposal.prompt}</p>
      {proposal.plan.selected_face && <p className="selection">参考面 · {proposal.plan.selected_face.source} {faceLabel(proposal.plan.selected_face)}</p>}
      {proposal.plan.selected_edge && <p className="selection">参考边 · {proposal.plan.selected_edge.source}</p>}
      <p>{proposal.plan.message}</p>
      {proposal.measurements && <dl>
        <div><dt>外形（mm）</dt><dd>{proposal.measurements.size.map(value => Number(value.toFixed(3))).join(" × ")}</dd></div>
        <div><dt>实体数</dt><dd>{proposal.measurements.solid_count}</dd></div>
        <div><dt>体积（mm³）</dt><dd>{Number(proposal.measurements.volume.toFixed(3))}</dd></div>
        {proposal.measurements.geometric_checks?.map((check, index) => <div key={index}>
          <dt>{geometryMeasurementNames[check.kind]}</dt><dd>{Number(check.value.toPrecision(7))} {measurementUnits[check.unit]}</dd>
        </div>)}
      </dl>}
      {changed.length > 0 && <dl>{changed.map(([name, value]) =>
        <div key={name}><dt>{name}</dt><dd>{inputDraft?.parameters[name] === undefined
          ? parameterText(value) : parameterText(inputDraft.parameters[name]) + " → " + parameterText(value)}</dd></div>)}</dl>}
      {proposal.plan.commands.length > 0 && <details>
        <summary>建模命令</summary>
        <ul className="agent-commands">{proposal.plan.commands.map((command, index) => <li key={index}>
          <span>{commandNames[command.kind] ?? command.kind}</span>
          <small>{command.name ?? command.feature?.id ?? command.id ?? command.outputs?.join(", ")}</small>
        </li>)}</ul>
      </details>}
      {proposal.document && (alreadyApplied
        ? <p role="status">已应用到修订 {revision}</p>
        : editable
          ? <div className="agent-actions">
              <button disabled={pending || disabled} onClick={() => void onPreview(proposal)}>查看 3D</button>
              <button className="primary" disabled={pending || disabled}
                onClick={() => void onApply(proposal)}>应用并保存</button>
              <button disabled={pending || disabled} onClick={() => {
                onDiscard(proposal);
                setProposal(comparison);
                if (!comparison) setInputDraft(null);
              }}>丢弃</button>
            </div>
          : <p className="selection">这是历史方案或草稿已经变化。生成新方案后再应用。</p>)}
    </section>}
  </section>;
}
