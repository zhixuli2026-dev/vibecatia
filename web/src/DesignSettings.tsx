import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import type { DesignCheck, Document, Measurements, ParameterUnit, ParameterValue, PartMaterial } from "./api";
import { parameterText } from "./ParameterEditor";

const identifier = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/;
const relationLabels = { lt: "<", le: "≤", eq: "=", ge: "≥", gt: ">" };
const precise = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });

export function parseEngineeringValue(text: string): ParameterValue {
  const numeric = /^([-+]?(?:\d*\.\d+|\d+\.?)(?:e[-+]?\d+)?)(?:\s+(mm|cm|m|inch|deg|rad|scalar))?$/i.exec(text.trim());
  if (!numeric) return { expression: text.trim() };
  const value = Number(numeric[1]);
  if (!Number.isFinite(value)) throw new Error("参数值超出有效范围。");
  return numeric[2] ? { value, unit: numeric[2].toLowerCase() as ParameterUnit } : value;
}

export function Configurations({ document, disabled, change }: {
  document: Document; disabled: boolean; change: (patch: Partial<Document>) => void;
}) {
  const configurations = document.configurations ?? {};
  const [name, setName] = useState("");
  const [parameter, setParameter] = useState("");
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const active = document.active_configuration ?? "";
  const overrides = configurations[active] ?? {};

  function add(event: FormEvent) {
    event.preventDefault();
    const key = name.trim();
    if (!identifier.test(key) || Object.hasOwn(configurations, key) || Object.keys(configurations).length >= 64) {
      setError("请输入唯一的配置标识，最多 64 个配置。");
      return;
    }
    change({ configurations: { ...configurations, [key]: {} }, active_configuration: key });
    setName(""); setParameter(""); setValue(""); setError("");
  }

  function update(event: FormEvent) {
    event.preventDefault();
    try {
      const parsed = parseEngineeringValue(value);
      change({ configurations: { ...configurations, [active]: { ...overrides, [parameter]: parsed } } });
      setError("");
    } catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
  }

  return <details className="inspection-card">
    <summary>配置族</summary>
    <label>当前配置<select aria-label="当前配置" value={active} disabled={disabled}
      onChange={event => {
        change({ active_configuration: event.target.value || null });
        setParameter(""); setValue(""); setError("");
      }}><option value="">基础参数</option>
      {Object.keys(configurations).map(item => <option key={item}>{item}</option>)}
    </select></label>
    <form className="inspection-form" onSubmit={add}>
      <label>新配置标识<input disabled={disabled} required value={name} maxLength={64} onChange={event => setName(event.target.value)} /></label>
      <button disabled={disabled}>添加配置</button>
    </form>
    {!!active && <>
      {Object.entries(overrides).map(([key, entry]) => <div className="feature-row" key={key}>
        <span>{key} · {parameterText(entry)}</span>
        <button disabled={disabled} onClick={() => {
          const next = { ...overrides }; delete next[key];
          change({ configurations: { ...configurations, [active]: next } });
        }}>恢复基础值 {key}</button>
      </div>)}
      <form className="inspection-form" onSubmit={update}>
        <label>配置参数<select aria-label="配置参数" disabled={disabled} required value={parameter} onChange={event => {
          const key = event.target.value;
          setParameter(key);
          setValue(key ? parameterText(overrides[key] ?? document.parameters[key]) : "");
        }}><option value="">选择基础参数</option>
          {Object.keys(document.parameters).map(item => <option key={item}>{item}</option>)}
        </select></label>
        <label>配置值<input value={value} disabled={disabled || !parameter} required maxLength={256}
          placeholder="数值、带单位数值或公式" onChange={event => setValue(event.target.value)} /></label>
        <button disabled={disabled || !parameter || !value.trim()}>保存到配置草稿</button>
      </form>
      <button disabled={disabled} onClick={() => {
        const next = { ...configurations }; delete next[active];
        change({ configurations: next, active_configuration: null });
        setParameter(""); setValue("");
      }}>删除配置 {active}</button>
    </>}
    {error && <p className="error" role="alert">{error}</p>}
  </details>;
}

const emptyCheck: DesignCheck = { id: "", left: "", relation: "ge", right: "", severity: "warning" };

export function DesignChecks({ values, results, disabled, change }: {
  values: DesignCheck[]; results?: Measurements["design_checks"]; disabled: boolean;
  change: (values: DesignCheck[]) => void;
}) {
  const [input, setInput] = useState<DesignCheck>(emptyCheck);
  const [error, setError] = useState("");
  function save(event: FormEvent) {
    event.preventDefault();
    const id = input.id.trim();
    if (!identifier.test(id) || !input.left.trim() || !input.right.trim()) {
      setError("请填写有效的标识和两个比较表达式。");
      return;
    }
    const item = { ...input, id, left: input.left.trim(), right: input.right.trim() };
    change(values.some(value => value.id === id) ? values.map(value => value.id === id ? item : value) : [...values, item]);
    setInput(emptyCheck); setError("");
  }
  return <details className="inspection-card">
    <summary>设计检查</summary>
    {values.map(item => {
      const result = results?.find(row => row.id === item.id);
      return <div className="drawing-note" key={item.id}>
        <strong>{item.id}</strong>
        <p>{item.left} {relationLabels[item.relation]} {item.right}</p>
        {result && <p role="status">{result.passed ? "通过" : "未通过"} · {precise.format(result.left.value)} {result.left.unit}
          {" / "}{precise.format(result.right.value)} {result.right.unit}</p>}
        <div className="history-actions">
          <button disabled={disabled} onClick={() => setInput(item)}>编辑规则 {item.id}</button>
          <button disabled={disabled} onClick={() => change(values.filter(value => value.id !== item.id))}>删除规则 {item.id}</button>
        </div>
      </div>;
    })}
    <form className="inspection-form" onSubmit={save}>
      <fieldset disabled={disabled}>
        <label>规则标识<input value={input.id} maxLength={64} required onChange={event => setInput({ ...input, id: event.target.value })} /></label>
        <label>左表达式<input value={input.left} maxLength={256} required placeholder="[width]"
          onChange={event => setInput({ ...input, left: event.target.value })} /></label>
        <label>比较关系<select aria-label="比较关系" value={input.relation}
          onChange={event => setInput({ ...input, relation: event.target.value as DesignCheck["relation"] })}>
          {Object.entries(relationLabels).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
        </select></label>
        <label>右表达式<input value={input.right} maxLength={256} required placeholder="100 * mm"
          onChange={event => setInput({ ...input, right: event.target.value })} /></label>
        <label>失败处理<select aria-label="失败处理" value={input.severity}
          onChange={event => setInput({ ...input, severity: event.target.value as DesignCheck["severity"] })}>
          <option value="warning">警告</option><option value="error">阻止提交</option>
        </select></label>
        <button disabled={values.length >= 64 && !values.some(item => item.id === input.id)}>保存检查规则</button>
      </fieldset>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
  </details>;
}

function MaterialNumber({ label, value, change, min, max, required }: {
  label: string; value: string; change: (value: string) => void; min: number; max: number; required?: boolean;
}) {
  return <label>{label}<input aria-label={label} type="number" min={min} max={max} step="any" value={value}
    required={required} onChange={event => change(event.target.value)} /></label>;
}

export function MaterialSettings({ value, mass, disabled, change }: {
  value?: PartMaterial | null; mass?: Measurements["mass_properties"]; disabled: boolean; change: (value: PartMaterial | null) => void;
}) {
  const [name, setName] = useState(value?.name ?? "");
  const [density, setDensity] = useState(value ? String(value.density_kg_m3) : "");
  const [young, setYoung] = useState(value?.young_modulus_mpa != null ? String(value.young_modulus_mpa) : "");
  const [poisson, setPoisson] = useState(value?.poisson_ratio != null ? String(value.poisson_ratio) : "");

  useEffect(() => {
    setName(value?.name ?? "");
    setDensity(value ? String(value.density_kg_m3) : "");
    setYoung(value?.young_modulus_mpa != null ? String(value.young_modulus_mpa) : "");
    setPoisson(value?.poisson_ratio != null ? String(value.poisson_ratio) : "");
  }, [value]);

  function save(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || !density || (!!young !== !!poisson)) return;
    change({ name: name.trim(), density_kg_m3: Number(density), young_modulus_mpa: young ? Number(young) : null,
      poisson_ratio: poisson ? Number(poisson) : null });
  }

  return <details className="inspection-card">
    <summary>材料与质量</summary>
    {mass && <dl className="measurements" aria-label="质量属性">
      <div><dt>材料</dt><dd>{mass.material}</dd></div>
      <div><dt>质量</dt><dd>{precise.format(mass.mass_kg)} kg</dd></div>
      <div><dt>重心</dt><dd>{mass.center_mm.map(entry => precise.format(entry)).join(" / ")} mm</dd></div>
    </dl>}
    <form className="inspection-form" onSubmit={save}>
      <fieldset disabled={disabled}>
        <label>材料名称<input value={name} maxLength={80} required onChange={event => setName(event.target.value)} /></label>
        <MaterialNumber label="材料密度 kg/m³" value={density} change={setDensity} min={0.00001} max={100000} required />
        <MaterialNumber label="材料弹性模量 MPa" value={young} change={setYoung} min={0.00001} max={1e7} required={!!poisson} />
        <MaterialNumber label="材料泊松比" value={poisson} change={setPoisson} min={-0.999} max={0.498999} required={!!young} />
        <button disabled={!name.trim() || !density || (!!young !== !!poisson)}>应用材料</button>
        {value && <button type="button" onClick={() => {
          change(null); setName(""); setDensity(""); setYoung(""); setPoisson("");
        }}>移除材料</button>}
      </fieldset>
    </form>
  </details>;
}
