import { useEffect, useState } from "react";
import type { Api, Project } from "./api";
import type { AssemblyDocument, AssemblyMeasurements, AssemblySourceReference } from "./AssemblyWorkbench";

type Source = AssemblySourceReference;
type Option = { id: string; name: string; sources?: Record<string, Source>; remove?: string[] };
type Group = { id: string; name: string; options: Option[] };
type Choice = { group: string; option: string };
type Rule = { when: Choice; relation: "requires" | "excludes"; then: Choice };
type Program = { code: string; basis_revision: number; groups: Group[]; rules: Rule[]; selected: Record<string, string>;
  merge?: { scope_id: string; id: string } };
type Evidence = { selection: Program; resolved: Record<string, string>; changed: string[]; removed: string[] };
type Result = { configuration: Evidence; document: AssemblyDocument; measurements: AssemblyMeasurements };
type SourceChoice = { key: string; name: string; source: Source };
type Merge = { id: string; targets: { name: string; revision: number }[] };
const member = (item: Choice) => `${item.group}/${item.option}`;
const sourceKey = (source: Source) => source.kind === "part" ? `part:${source.project_id}` : `assembly:${source.assembly_id}`;
const newId = () => `id-${crypto.randomUUID().slice(0, 12)}`;
const newOption = (number: number): Option => ({ id: newId(), name: `选项 ${number}`, sources: {}, remove: [] });

export function AssemblyConfigurations({ api, endpoint, revision, draft, revisionChoices, projectId, parts, children,
  busy, editable, preview, commit, clear }: {
  api: Api; endpoint: string; revision: number; draft: AssemblyDocument; revisionChoices: number[]; projectId: string;
  parts: Project[]; children: { id: string; name: string; current_revision: number }[]; busy: boolean; editable: boolean;
  preview: (result: Result) => Promise<void>; commit: (body: { base_revision: number; command_id: string; selection: Program }) => Promise<void>;
  clear: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [openedOptions, setOpenedOptions] = useState<string[]>([]);
  const [program, setProgram] = useState<Program>({ code: "", basis_revision: revision, groups: [], rules: [], selected: {} });
  const [saved, setSaved] = useState<Evidence | null>(null);
  const [loadedRevision, setLoadedRevision] = useState(0);
  const [basis, setBasis] = useState(draft);
  const [merges, setMerges] = useState<Merge[]>([]);
  const [report, setReport] = useState<Result>();
  const [checked, setChecked] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const disabled = busy || working || !editable || loadedRevision !== revision;
  const seal = JSON.stringify(program);
  const names = new Map(program.groups.flatMap(group => group.options.map(option => [`${group.id}/${option.id}`, `${group.name} / ${option.name}`])));
  const sourceChoices: SourceChoice[] = [
    ...parts.filter(part => part.current_revision > 0).map(part => ({ key: `part:${part.id}`, name: `零件 · ${part.name}`,
      source: { kind: "part" as const, project_id: part.id, revision: part.current_revision } })),
    ...children.filter(child => child.current_revision > 0).map(child => ({ key: `assembly:${child.id}`, name: `子装配 · ${child.name}`,
      source: { kind: "assembly" as const, assembly_id: child.id, revision: child.current_revision } })),
  ];

  useEffect(() => {
    if (!open || !revision || loadedRevision === revision) return;
    let live = true;
    void api.json<Evidence | null>(`${endpoint}/revisions/${revision}/configuration`).then(value => {
      if (!live) return;
      setSaved(value);
      setProgram(value?.selection ?? { code: "", basis_revision: revision, groups: [], rules: [], selected: {} });
      setReport(undefined); setChecked(""); setError(""); setLoadedRevision(revision);
    }).catch(failure => { if (live) setError(failure instanceof Error ? failure.message : String(failure)); });
    return () => { live = false; };
  }, [api, endpoint, open, revision, loadedRevision]);

  useEffect(() => {
    if (!open) return;
    let live = true;
    void api.json<Merge[]>(`/projects/${projectId}/change-branches/merges`).then(value => { if (live) setMerges(value); })
      .catch(failure => { if (live) setError(failure instanceof Error ? failure.message : String(failure)); });
    return () => { live = false; };
  }, [api, open, projectId]);

  useEffect(() => {
    if (!open || !program.basis_revision) return;
    let live = true;
    void api.json<{ document: AssemblyDocument }>(`${endpoint}/revisions/${program.basis_revision}`).then(value => {
      if (live) setBasis(value.document);
    }).catch(failure => { if (live) setError(failure instanceof Error ? failure.message : String(failure)); });
    return () => { live = false; };
  }, [api, endpoint, open, program.basis_revision]);

  async function run(action: () => Promise<void>) {
    setError(""); setWorking(true);
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setWorking(false); }
  }

  function group(id: string, change: (group: Group) => Group) {
    setProgram(current => ({ ...current, groups: current.groups.map(row => row.id === id ? change(row) : row) }));
  }

  function updateOption(groupId: string, optionId: string, change: (option: Option) => Option) {
    group(groupId, row => ({ ...row, options: row.options.map(option => option.id === optionId ? change(option) : option) }));
  }

  function removeChoice(groupId: string, optionId?: string) {
    const belongs = (choice: Choice) => choice.group === groupId && (!optionId || choice.option === optionId);
    const selected = { ...program.selected };
    if (!optionId || selected[groupId] === optionId) delete selected[groupId];
    const groups = optionId ? program.groups.map(row => row.id === groupId ? { ...row, options: row.options.filter(option => option.id !== optionId) } : row)
      : program.groups.filter(row => row.id !== groupId);
    setProgram({ ...program, selected, groups, rules: program.rules.filter(rule => !belongs(rule.when) && !belongs(rule.then)) });
  }

  const setChoice = (groupId: string, optionId: string) => {
    const selected = { ...program.selected };
    if (optionId) selected[groupId] = optionId;
    else delete selected[groupId];
    setProgram({ ...program, selected });
  };

  const summary = report?.configuration ?? saved;
  const body = { base_revision: revision, selection: program };
  const valid = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(program.code) && !!program.groups.length &&
    program.groups.every(group => group.name.trim() && group.options.every(option => option.name.trim()));

  return <details className="assembly-inspector-section" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>装配变体配置</summary>
    <section className="feature-fields" aria-label="装配变体配置">
      {error && <p role="alert" className="error">{error}</p>}
      {saved && <p>当前已保存配置 {saved.selection.code} · 基线修订 {saved.selection.basis_revision}</p>}
      <fieldset className="feature-fields" disabled={disabled}>
        <legend>配置定义</legend>
        <label>配置编码<input value={program.code} onChange={event => setProgram({ ...program, code: event.target.value })} maxLength={64} /></label>
        <label>装配配置基线<select value={program.basis_revision}
          onChange={event => setProgram({ ...program, basis_revision: Number(event.target.value) })}>
          {revisionChoices.map(number => <option value={number} key={number}>修订 {number}</option>)}
        </select></label>
        {!!merges.length && <label>采用分支合并<select value={program.merge?.id ?? ""}
          onChange={event => setProgram({ ...program, merge: event.target.value ? { scope_id: projectId, id: event.target.value } : undefined })}>
          <option value="">无</option>
          {merges.map(item => <option value={item.id} key={item.id}>{item.targets.map(part => `${part.name} r${part.revision}`).join("、")}</option>)}
        </select></label>}
        {program.groups.map((row, index) => <fieldset className="feature-fields" key={row.id}>
          <legend>选项组 {index + 1}</legend>
          <label>选项组名称<input value={row.name} onChange={event => group(row.id, current => ({ ...current, name: event.target.value }))} /></label>
          <label>选定选项<select value={program.selected[row.id] ?? ""} onChange={event => setChoice(row.id, event.target.value)}>
            <option value="">由规则确定</option>{row.options.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
          </select></label>
          {row.options.map((option, position) => <details key={option.id} onToggle={event => {
            const expanded = event.currentTarget.open;
            setOpenedOptions(current => expanded ? [...new Set([...current, option.id])] : current.filter(id => id !== option.id));
          }}>
            <summary>{option.name || `选项 ${position + 1}`}</summary>
            {openedOptions.includes(option.id) && <fieldset className="feature-fields">
              <legend>选项 {position + 1} 定义</legend>
              <label>选项名称<input value={option.name} onChange={event => updateOption(row.id, option.id, current => ({ ...current, name: event.target.value }))} /></label>
              {basis.instances.map(instance => {
                const replacement = option.sources?.[instance.id];
                const removing = option.remove?.includes(instance.id);
                const choices = sourceChoices.some(item => sourceKey(instance.source) === item.key) ? sourceChoices
                  : [...sourceChoices, { key: sourceKey(instance.source), name: instance.name, source: instance.source }];
                return <div key={instance.id} className="feature-fields">
                  <label>{instance.name} 组件处理<select value={removing ? "remove" : replacement ? "replace" : "keep"}
                    onChange={event => updateOption(row.id, option.id, current => {
                      const sources = { ...current.sources };
                      const remove = (current.remove ?? []).filter(id => id !== instance.id);
                      if (event.target.value === "remove") remove.push(instance.id);
                      if (event.target.value === "replace") sources[instance.id] = instance.source;
                      else delete sources[instance.id];
                      return { ...current, sources, remove };
                    })}>
                    <option value="keep">沿用基线</option><option value="replace">替换来源</option><option value="remove">从配置移除</option>
                  </select></label>
                  {replacement && <>
                    <label>{instance.name} 替代来源<select value={sourceKey(replacement)} onChange={event => {
                      const source = choices.find(item => item.key === event.target.value)?.source;
                      if (source) updateOption(row.id, option.id, current => ({ ...current, sources: { ...current.sources, [instance.id]: source } }));
                    }}>{choices.map(item => <option key={item.key} value={item.key}>{item.name}</option>)}</select></label>
                    <label>{instance.name} 替代修订<input type="number" min={1} step={1} value={replacement.revision}
                      onChange={event => {
                        const revision = event.target.valueAsNumber;
                        if (Number.isInteger(revision) && revision > 0) updateOption(row.id, option.id, current => ({
                          ...current, sources: { ...current.sources, [instance.id]: { ...replacement, revision } },
                        }));
                      }} /></label>
                  </>}
                </div>;
              })}
              {row.options.length > 2 && <button type="button" onClick={() => removeChoice(row.id, option.id)}>移除选项</button>}
            </fieldset>}
          </details>)}
          <button type="button" disabled={row.options.length >= 12}
            onClick={() => group(row.id, item => ({ ...item, options: [...item.options, newOption(item.options.length + 1)] }))}>添加选项</button>
          <button type="button" onClick={() => removeChoice(row.id)}>移除选项组</button>
        </fieldset>)}
        <button type="button" disabled={program.groups.length >= 12} onClick={() => setProgram({ ...program, groups: [...program.groups,
          { id: newId(), name: `选项组 ${program.groups.length + 1}`, options: [newOption(1), newOption(2)] }] })}>添加选项组</button>
        {program.rules.map((rule, index) => {
          const update = (patch: Partial<Rule>) => setProgram({ ...program, rules: program.rules.map((item, i) => i === index ? { ...item, ...patch } : item) });
          const optionFor = (key: string): Choice => { const [group, option] = key.split("/"); return { group, option }; };
          return <fieldset className="feature-fields" key={index}>
            <legend>配置规则 {index + 1}</legend>
            <label>当选择<select value={member(rule.when)} onChange={event => update({ when: optionFor(event.target.value) })}>
              {[...names].map(([key, value]) => <option key={key} value={key}>{value}</option>)}
            </select></label>
            <label>规则关系<select value={rule.relation} onChange={event => update({ relation: event.target.value as Rule["relation"] })}>
              <option value="requires">需要搭配</option><option value="excludes">不能搭配</option>
            </select></label>
            <label>规则涉及的选项<select value={member(rule.then)} onChange={event => update({ then: optionFor(event.target.value) })}>
              {[...names].map(([key, value]) => <option key={key} value={key}>{value}</option>)}
            </select></label>
            <button type="button" onClick={() => setProgram({ ...program, rules: program.rules.filter((_, i) => i !== index) })}>移除规则</button>
          </fieldset>;
        })}
        {program.groups.length >= 2 && <button type="button" disabled={program.rules.length >= 48} onClick={() => {
          const [first, second] = program.groups;
          setProgram({ ...program, rules: [...program.rules, { when: { group: first.id, option: first.options[0].id }, relation: "requires",
            then: { group: second.id, option: second.options[0].id } }] });
        }}>添加配置规则</button>}
      </fieldset>
      {editable && <div className="history-actions">
        <button type="button" disabled={disabled || !valid} onClick={() => void run(async () => {
          setReport(undefined); setChecked("");
          const result = await api.json<Result>(endpoint + "/configuration/preview", body);
          await preview(result); setReport(result); setChecked(seal);
        })}>预览解析配置</button>
        {report && <button type="button" disabled={disabled || checked !== seal} onClick={() => void run(() =>
          commit({ ...body, command_id: crypto.randomUUID() }))}>保存解析配置</button>}
        {report && <button type="button" disabled={disabled} onClick={() => { clear(); setReport(undefined); setChecked(""); }}>退出配置预览</button>}
      </div>}
      {summary && <div aria-label="配置解析结果">
        <p>{Object.entries(summary.resolved).map(([group, option]) => names.get(`${group}/${option}`) ?? option).join("、")}</p>
        <p>{summary.changed.length} 个来源替换 · {summary.removed.length} 个组件移除</p>
      </div>}
    </section>
  </details>;
}
