import { useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import type { Document, FaceSide, FeatureTemplate, PlanarFaceReference, Project, Revision, RevisionSummary, TemplateInstance } from "./api";
import { parseEngineeringValue } from "./DesignSettings";
import { canSupplySolid, kinds } from "./model";

const identifier = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/;
const sides: FaceSide[] = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"];
const supported = new Set(["sketch", "constrained_sketch", "holes", "rib", "datum_plane", "mirror", "draft"]);
const swap = (record: Record<string, string>) => Object.fromEntries(Object.entries(record).map(([a, b]) => [b, a]));

function Ports({ title, values, names, update }: {
  title: string; values: Record<string, string>; names: string[]; update: (next: Record<string, string>) => void;
}) {
  return <fieldset><legend>{title}</legend>
    {names.map(name => <div key={name}>
      <label className="feature-check"><input type="checkbox" checked={Object.hasOwn(values, name)} onChange={event => {
        const next = { ...values };
        if (event.target.checked) next[name] = name; else delete next[name];
        update(next);
      }} />{name}</label>
      {Object.hasOwn(values, name) && <label>{name} 接口名<input value={values[name]} maxLength={64} required
        onChange={event => update({ ...values, [name]: event.target.value })} /></label>}
    </div>)}
  </fieldset>;
}

function TemplateDefinition({ draft, disabled, change }: { draft: Document; disabled: boolean;
  change: (values: Record<string, FeatureTemplate>) => void }) {
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [selected, setSelected] = useState<string[] | null>(null);
  const [parameters, setParameters] = useState<Record<string, string>>({});
  const [planes, setPlanes] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const templates = draft.templates ?? {};
  const outputs = (selected ?? draft.outputs).filter(item => draft.outputs.includes(item));

  function save(event: FormEvent) {
    event.preventDefault();
    const key = id.trim();
    const valid = (ports: Record<string, string>) =>
      Object.values(ports).every(name => identifier.test(name)) && new Set(Object.values(ports)).size === Object.keys(ports).length;
    if (!identifier.test(key) || !name.trim() || !outputs.length || !valid(parameters) || !valid(planes)) {
      setError("请输入模板标识和名称，选择输出，并为同类接口使用不同的有效标识。");
      return;
    }
    change({ ...templates, [key]: { name: name.trim(), outputs, parameters: swap(parameters), planes: swap(planes) } });
    setError("");
  }

  return <details className="assembly-inspector-section">
    <summary>定义模板</summary>
    {Object.entries(templates).map(([key, item]) => <div className="feature-row" key={key}>
      <span>{item.name} · {key}</span>
      <button disabled={disabled} onClick={() => {
        setId(key); setName(item.name); setSelected(item.outputs);
        setParameters(swap(item.parameters)); setPlanes(swap(item.planes));
      }}>编辑模板 {key}</button>
      <button disabled={disabled} onClick={() => { const next = { ...templates }; delete next[key]; change(next); }}>
        移除模板 {key}</button>
    </div>)}
    <form className="inspection-form" onSubmit={save}>
      <fieldset disabled={disabled || !draft.outputs.length}>
        <label>模板标识<input value={id} maxLength={64} required onChange={event => setId(event.target.value)} /></label>
        <label>模板名称<input value={name} maxLength={120} required onChange={event => setName(event.target.value)} /></label>
        <fieldset><legend>模板输出</legend>
          {draft.outputs.map(item => <label key={item} className="feature-check"><input type="checkbox" checked={outputs.includes(item)}
            onChange={event => setSelected(event.target.checked ? [...outputs, item] : outputs.filter(value => value !== item))} />{item}</label>)}
        </fieldset>
        {Object.keys(draft.parameters).length > 0 && <Ports title="参数接口" names={Object.keys(draft.parameters)}
          values={parameters} update={setParameters} />}
        {draft.features.some(item => supported.has(item.kind)) && <Ports title="平面接口"
          names={draft.features.filter(item => supported.has(item.kind)).map(item => item.id)} values={planes} update={setPlanes} />}
        <button disabled={!outputs.length || (Object.keys(templates).length >= 32 && !Object.hasOwn(templates, id))}>
          定义到草稿</button>
      </fieldset>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
  </details>;
}

export function FeatureTemplates({ api, projects, draft, face, disabled, change, instantiate }: {
  api: Api; projects: Project[]; draft: Document; face?: PlanarFaceReference; disabled: boolean;
  change: (values: Record<string, FeatureTemplate>) => void; instantiate: (instance: TemplateInstance) => Promise<void>;
}) {
  const [source, setSource] = useState("");
  const [version, setVersion] = useState(0);
  const [versions, setVersions] = useState<number[]>([]);
  const [available, setAvailable] = useState<Record<string, FeatureTemplate>>({});
  const [selected, setSelected] = useState("");
  const [prefix, setPrefix] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [supports, setSupports] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const template = available[selected];

  async function run(operation: () => Promise<void>) {
    setBusy(true); setError("");
    try { await operation(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function chooseTemplate(key: string) {
    setSelected(key); setValues({}); setSupports({});
  }

  async function load(identifier: string, number: number) {
    setVersion(number);
    setAvailable({});
    chooseTemplate("");
    if (!number) return;
    const row = await api.json<Revision>(`/projects/${identifier}/revisions/${number}`);
    setAvailable(row.document.templates ?? {});
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      const parameters: TemplateInstance["parameters"] = {};
      const planes: TemplateInstance["planes"] = {};
      for (const [name, text] of Object.entries(values)) {
        if (!text.trim()) continue;
        const match = /^\[([A-Za-z][A-Za-z0-9_-]{0,63})\]$/.exec(text.trim());
        if (match) { parameters[name] = { parameter: match[1] }; continue; }
        const value = parseEngineeringValue(text);
        if (typeof value === "object" && "expression" in value) throw new Error(`${name} 需要数值、单位或 [目标参数]。`);
        parameters[name] = value;
      }
      for (const [name, value] of Object.entries(supports)) {
        if (!value) continue;
        if (value === "selection") {
          if (!face) throw new Error(`${name} 需要当前拾取的平面。`);
          planes[name] = face;
        } else {
          const [source, side] = value.split("/");
          planes[name] = { source, side: side as FaceSide };
        }
      }
      if (!identifier.test(prefix.trim())) throw new Error("请输入有效的实例前缀。");
      await instantiate({ template_project_id: source, template_revision: version, template: selected,
        prefix: prefix.trim(), parameters, planes });
    });
  }

  return <details className="inspection-card">
    <summary>特征模板</summary>
    <TemplateDefinition key="definition" draft={draft} disabled={disabled || busy} change={change} />
    <details className="assembly-inspector-section">
      <summary>实例化模板</summary>
      <form className="inspection-form" onSubmit={submit}>
        <fieldset disabled={disabled || busy}>
          <label>模板来源<select aria-label="模板来源" value={source} onChange={event => void run(async () => {
            const identifier = event.target.value;
            setSource(identifier); setVersions([]);
            if (!identifier) { await load("", 0); return; }
            const rows = await api.json<RevisionSummary[]>(`/projects/${identifier}/revisions`);
            setVersions(rows.map(row => row.revision));
            await load(identifier, rows[0]?.revision ?? 0);
          })}>
            <option value="">选择含模板的项目</option>
            {projects.filter(item => item.current_revision > 0).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select></label>
          {versions.length > 0 && <label>模板源修订<select aria-label="模板源修订" value={version}
            onChange={event => void run(() => load(source, Number(event.target.value)))}>
            {versions.map(item => <option key={item}>{item}</option>)}
          </select></label>}
          {version > 0 && <label>源模板<select aria-label="源模板" value={selected} onChange={event => chooseTemplate(event.target.value)}>
            <option value="">{Object.keys(available).length ? "选择模板" : "该修订没有模板"}</option>
            {Object.entries(available).map(([key, item]) => <option key={key} value={key}>{item.name}</option>)}
          </select></label>}
          {template && <>
            <label>实例前缀<input value={prefix} maxLength={64} required onChange={event => setPrefix(event.target.value)} /></label>
            {Object.keys(template.parameters).map(name => <label key={name}>输入参数 · {name}
              <input value={values[name] ?? ""} placeholder="沿用模板值" maxLength={128}
                onChange={event => setValues({ ...values, [name]: event.target.value })} /></label>)}
            {Object.keys(template.planes).map(name => <label key={name}>输入平面 · {name}
              <select aria-label={"输入平面 · " + name} value={supports[name] ?? ""}
                onChange={event => setSupports({ ...supports, [name]: event.target.value })}>
                <option value="">沿用模板平面</option>
                {face && <option value="selection">使用当前拾取的平面</option>}
                {draft.features.filter(canSupplySolid).flatMap(item => sides.map(side => <option key={item.id + side}
                  value={item.id + "/" + side}>{item.id} · {kinds[item.kind] ?? item.kind} · {side}</option>))}
              </select></label>)}
            <button disabled={!prefix.trim()}>实例化至草稿</button>
          </>}
        </fieldset>
      </form>
    </details>
    {error && <p className="error" role="alert">{error}</p>}
  </details>;
}
