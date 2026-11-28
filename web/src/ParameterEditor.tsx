import { useState } from "react";
import type { FormEvent } from "react";
import type { Measurements, ParameterUnit, ParameterValue } from "./api";

const units: ParameterUnit[] = ["mm", "cm", "m", "inch", "deg", "rad", "scalar"];
const labels: Record<string, string> = { width: "宽度", height: "深度", thickness: "厚度", hole_diameter: "孔径" };
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 6 });

export function parameterText(value: ParameterValue | undefined) {
  if (value === undefined) return "未定义";
  if (typeof value === "number") return String(value);
  if ("expression" in value) return value.expression;
  return `${value.value} ${value.unit}`;
}

type Props = {
  values: Record<string, ParameterValue>;
  evaluated?: Measurements["parameter_values"];
  disabled: boolean;
  change: (name: string, value: ParameterValue) => void;
};

export function ParameterEditor({ values, evaluated, disabled, change }: Props) {
  const [name, setName] = useState("");
  const [existing, setExisting] = useState("");
  const [kind, setKind] = useState<"quantity" | "formula">("quantity");
  const [unit, setUnit] = useState<ParameterUnit>("mm");
  const [input, setInput] = useState("");
  const [error, setError] = useState("");

  function add(event: FormEvent) {
    event.preventDefault();
    if (!existing && Object.hasOwn(values, name)) {
      setError("该参数名称已存在。");
      return;
    }
    const value = kind === "quantity" ? { value: Number(input), unit } : { expression: input.trim() };
    if (kind === "quantity" && !Number.isFinite(Number(input))) {
      setError("请输入有限的数值。");
      return;
    }
    change(existing || name, value);
    setName("");
    setExisting("");
    setInput("");
    setError("");
  }

  function chooseExisting(key: string) {
    setExisting(key);
    setError("");
    const value = values[key];
    if (typeof value === "object" && "expression" in value) {
      setKind("formula");
      setInput(value.expression);
    } else {
      setKind("quantity");
      setUnit(typeof value === "object" ? value.unit : "mm");
      setInput(value === undefined ? "" : String(typeof value === "object" ? value.value : value));
    }
  }

  const unitOptions = units.map(option => <option key={option} value={option}>{option}</option>);

  return <>
    {Object.entries(values).map(([key, value]) => {
      const label = labels[key] ?? key;
      if (typeof value === "object" && "expression" in value) {
        const resolved = evaluated?.[key];
        return <label className="formula-parameter" key={key}>
          <span>{label} · 公式</span>
          <input value={value.expression} maxLength={256} spellCheck={false} disabled={disabled}
            onChange={event => change(key, { expression: event.target.value })} />
          {resolved && <small>{number.format(resolved.value)} {resolved.unit}</small>}
        </label>;
      }
      if (typeof value === "object") {
        return <div className="typed-parameter" key={key}>
          <span>{label}</span>
          <input aria-label={label + " 数值"} type="number" step="any" value={value.value} disabled={disabled}
            onChange={event => {
              if (Number.isFinite(event.target.valueAsNumber)) change(key, { ...value, value: event.target.valueAsNumber });
            }} />
          <select aria-label={label + " 单位"} value={value.unit} disabled={disabled}
            onChange={event => change(key, { ...value, unit: event.target.value as ParameterUnit })}>{unitOptions}</select>
        </div>;
      }
      return <label className="parameter" key={key}>
        <span>{label}</span>
        <input type="number" step="any" disabled={disabled} value={value} onChange={event => {
          if (Number.isFinite(event.target.valueAsNumber)) change(key, event.target.valueAsNumber);
        }} />
        <small>mm</small>
      </label>;
    })}
    <details className="parameters-add">
      <summary>参数定义</summary>
      <form onSubmit={add}>
        <label>参数<select aria-label="定义参数目标" value={existing} disabled={disabled}
          onChange={event => chooseExisting(event.target.value)}>
          <option value="">新建参数</option>
          {Object.keys(values).map(key => <option key={key} value={key}>{labels[key] ?? key}</option>)}
        </select></label>
        {!existing && <label>参数名称<input value={name} required maxLength={64} disabled={disabled}
          pattern="[A-Za-z][A-Za-z0-9_\-]{0,63}" autoComplete="off"
          onChange={event => { setName(event.target.value); setError(""); }} /></label>}
        <label>参数类型<select aria-label="参数类型" value={kind} disabled={disabled} onChange={event => {
          setKind(event.target.value as "quantity" | "formula");
          setInput("");
        }}><option value="quantity">带单位数值</option><option value="formula">公式</option></select></label>
        {kind === "quantity" && <label>单位<select aria-label="新参数单位" value={unit} disabled={disabled}
          onChange={event => setUnit(event.target.value as ParameterUnit)}>{unitOptions}</select></label>}
        <label>{kind === "quantity" ? "数值" : "公式"}
          <input type={kind === "quantity" ? "number" : "text"} step="any" value={input} required maxLength={256}
            spellCheck={false} disabled={disabled} onChange={event => setInput(event.target.value)} />
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button type="submit" disabled={disabled}>{existing ? "更新到草稿" : "加入草稿"}</button>
      </form>
    </details>
  </>;
}
