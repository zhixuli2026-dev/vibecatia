import type { DatumAxisReference, DatumPlaneReference, Feature, PlaneSupport } from "./api";

const planes = ["XY", "XZ", "YZ"] as const;
const axes = ["X", "Y", "Z"] as const;

export type Axis = typeof axes[number];
type PlaneOption = { source: string; plane: typeof planes[number] };
type AxisOption = { source: string; axis: Axis };

export function datumPlanes(features: Feature[]): PlaneOption[] {
  return features.flatMap<PlaneOption>(feature => feature.kind === "datum_plane" ? [{ source: feature.id, plane: planes[0] }]
    : feature.kind === "coordinate_system" ? planes.map(plane => ({ source: feature.id, plane })) : []);
}

export function DatumPlaneSelect({ label, features, value, onChange }: {
  label: string; features: Feature[]; value?: PlaneSupport; onChange: (item: DatumPlaneReference | undefined) => void;
}) {
  const options = datumPlanes(features);
  if (!options.length && !(value && "kind" in value && value.kind === "datum_plane")) return null;
  const current = value && "kind" in value && value.kind === "datum_plane" ? `${value.source}/${value.plane ?? "XY"}` : "";
  return <label>{label}<select aria-label={label} value={current} onChange={event => {
    const chosen = options.find(option => `${option.source}/${option.plane}` === event.target.value);
    onChange(chosen ? { kind: "datum_plane", ...chosen } : undefined);
  }}>
    <option value="">使用默认平面</option>
    {options.map(option => <option key={option.source + option.plane} value={option.source + "/" + option.plane}>
      {option.source} · {option.plane}</option>)}
    {current && !options.some(option => `${option.source}/${option.plane}` === current) && <option value={current}>{current}</option>}
  </select></label>;
}

export function DatumAxisSelect({ label, features, value, onChange }: {
  label: string; features: Feature[]; value: Axis | DatumAxisReference; onChange: (item: Axis | DatumAxisReference) => void;
}) {
  const options = features.flatMap<AxisOption>(feature => feature.kind === "datum_axis" ? [{ source: feature.id, axis: axes[2] }]
    : feature.kind === "coordinate_system" ? axes.map(axis => ({ source: feature.id, axis })) : []);
  const current = typeof value === "string" ? value : `${value.source}/${value.axis ?? "Z"}`;
  return <label>{label}<select aria-label={label} value={current} onChange={event => {
    const chosen = options.find(option => `${option.source}/${option.axis}` === event.target.value);
    onChange(chosen ? { kind: "datum_axis", ...chosen } : event.target.value as Axis);
  }}>
    {axes.map(axis => <option key={axis}>{axis}</option>)}
    {options.map(option => <option key={option.source + option.axis} value={option.source + "/" + option.axis}>
      {option.source} · {option.axis}</option>)}
    {typeof value !== "string" && !options.some(option => `${option.source}/${option.axis}` === current) &&
      <option value={current}>{current}</option>}
  </select></label>;
}
