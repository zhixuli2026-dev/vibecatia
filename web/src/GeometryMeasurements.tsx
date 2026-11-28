import { useState } from "react";
import type { FormEvent } from "react";
import type { Api, EdgeReference, GeometryMeasurement, PlanarFaceReference, Point3 } from "./api";

export type Probe = { kind: "face"; reference: PlanarFaceReference } | { kind: "edge"; reference: EdgeReference }
  | { kind: "vertex"; source: string; coordinates: Point3 };
export type PickGeometry = { kind: Probe["kind"]; receive: (probe: Probe, point: Point3) => void };
type Choice = { probe: Probe; point: Point3 };
type Measurement = GeometryMeasurement;

export const geometryMeasurementNames = { distance: "最短距离", angle: "夹角", length: "边长", radius: "半径", diameter: "直径", area: "平面面积",
  thickness: "局部厚度", hole_clearance: "孔到外轮廓最小距离", curvature_comb: "曲率梳 · 采样峰值" };
const operations = geometryMeasurementNames;
const probeNames = { face: "平面", edge: "边", vertex: "顶点" };
export const measurementUnits = { mm: "mm", mm2: "mm²", deg: "°", per_mm: "1/mm" };
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });

export function GeometryMeasurements({ api, endpoint, disabled, choose, cancel, show }: {
  api: Api; endpoint: string; disabled: boolean; choose: (target: PickGeometry) => void; cancel: () => void;
  show: (segments: Point3[][]) => void;
}) {
  const [kind, setKind] = useState<Measurement["kind"]>("distance");
  const [selections, setSelections] = useState<[Choice | null, Choice | null]>([null, null]);
  const [types, setTypes] = useState<[Probe["kind"], Probe["kind"]]>(["face", "face"]);
  const [result, setResult] = useState<Measurement | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const slots = kind === "distance" || kind === "angle" ? [0, 1] as const : [0] as const;
  const choices: Probe["kind"][] = ["area", "thickness", "hole_clearance"].includes(kind) ? ["face"] : ["length", "radius", "diameter", "curvature_comb"].includes(kind) ?
    ["edge"] : kind === "angle" ? ["face", "edge"] : ["face", "edge", "vertex"];

  function changeKind(next: Measurement["kind"]) {
    cancel(); setKind(next); setSelections([null, null]); setResult(null); setError(""); show([]);
  }

  async function measure(event: FormEvent) {
    event.preventDefault();
    const [first, second] = selections;
    if (!first || (slots.length === 2 && !second)) return;
    cancel(); setResult(null); setError(""); setBusy(true);
    try {
      const response = await api.json<Measurement>(endpoint + "/measure", {
        kind, first: first.probe, ...(slots.length === 2 && second ? { second: second.probe } : {}),
        ...(kind === "thickness" ? { witness: first.point } : {}),
      });
      setResult(response); show(response.segments);
    } catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  return <details className="inspection-card" onToggle={event => { if (!event.currentTarget.open) cancel(); }}>
    <summary>测量几何</summary>
    <form className="inspection-form" onSubmit={measure}>
      <fieldset disabled={disabled || busy}>
        <label>测量类型<select aria-label="测量类型" value={kind} onChange={event => changeKind(event.target.value as Measurement["kind"])}>
          {Object.entries(operations).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        {slots.map(index => {
          const ordinal = index + 1, type = choices.includes(types[index]) ? types[index] : choices[0];
          const chosen = selections[index]?.probe;
          return <div className="history-actions" key={index}>
            <label>几何 {ordinal}<select aria-label={`测量几何 ${ordinal} 类型`} value={type} onChange={event => {
              const value = event.target.value as Probe["kind"];
              cancel(); setResult(null); show([]);
              setTypes(current => index === 0 ? [value, current[1]] : [current[0], value]);
              setSelections(current => index === 0 ? [null, current[1]] : [current[0], null]);
            }}>{choices.map(item => <option key={item} value={item}>{probeNames[item]}</option>)}</select></label>
            <button type="button" onClick={() => choose({ kind: type, receive: (probe, point) => {
              setResult(null); setError(""); show([]);
              setSelections(current => index === 0 ? [{ probe, point }, current[1]] : [current[0], { probe, point }]);
            } })}>拾取几何 {ordinal}</button>
            {chosen && <small>{chosen.kind === "vertex" ? chosen.source : chosen.reference.source} · {probeNames[chosen.kind]}</small>}
          </div>;
        })}
        <button disabled={slots.some(index => !selections[index])}>计算测量</button>
      </fieldset>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {result && <dl role="status"><div><dt>{operations[result.kind]}</dt><dd>{number.format(result.value)} {measurementUnits[result.unit]}</dd></div></dl>}
  </details>;
}
