import type { Dimension } from "./api";
import { QuantityField } from "./FeatureEditor";

type Bounds = [number, number, number, number];
type Ply = { id: string; material: string; thickness: Dimension; angle: number; density_kg_m3: number; coverage?: Bounds };
const axes = ["U 下界", "U 上界", "V 下界", "V 上界"];
export type LaminateZone = { id: string; bounds: Bounds; plies: Ply[] };
type Cut = { id: string; zone: string; axis: "U" | "V"; station: number };
type Lap = { id: string; source_zone: string; receiving_zone: string; width_mm: number };
export type EnergyDrape = { guide: string; samples: number; lock_angle_deg: number; maximum_strain_percent: number;
  warp_stiffness: number; weft_stiffness: number; shear_stiffness: number; bending_stiffness: number; slip_stiffness: number;
  wrinkle_wavelength_mm: number; cuts: Cut[]; laps: Lap[] };
const newPly = (id: string): Ply => ({ id, material: "CFRP", thickness: 0.25, angle: 0, density_kg_m3: 1550 });
const newZone = (id: string, bounds: Bounds): LaminateZone => ({ id, bounds, plies: [newPly("ply1")] });
export const initialLaminateZones = () => [newZone("zone1", [0, 1, 0, 1])];
export const initialEnergyDrape = (guide: string): EnergyDrape => ({ guide, samples: 9, lock_angle_deg: 20, maximum_strain_percent: 4,
  warp_stiffness: 150, weft_stiffness: 110, shear_stiffness: 2, bending_stiffness: 0.02, slip_stiffness: 0.15,
  wrinkle_wavelength_mm: 2, cuts: [], laps: [] });

function nextId<T extends { id: string }>(values: T[], prefix: string) {
  let index = 1;
  while (values.some(item => item.id === prefix + index)) index += 1;
  return prefix + index;
}

function Numeric({ label, value, set, min, max, step = "any" }: {
  label: string; value: number; set: (next: number) => void; min: number; max: number; step?: number | "any";
}) {
  return <label>{label}<input type="number" aria-label={label} required step={step} min={min} max={max} value={value}
    onChange={event => set(event.target.valueAsNumber || 0)} /></label>;
}

export function LaminateEnergyEditor({ value, guides, zones, change }: {
  value: EnergyDrape; guides: string[]; zones: LaminateZone[]; change: (next: EnergyDrape) => void;
}) {
  const set = (patch: Partial<EnergyDrape>) => change({ ...value, ...patch });
  const midpoint = (zone: string, axis: Cut["axis"]) => {
    const range = zones.find(item => item.id === zone)!.bounds;
    return axis === "U" ? (range[0] + range[1]) / 2 : (range[2] + range[3]) / 2;
  };
  const selectZone = (label: string, selected: string, onChange: (next: string) => void, exclude?: string) =>
    <label>{label}<select aria-label={label} value={selected} onChange={event => onChange(event.target.value)}>
      {zones.filter(zone => zone.id !== exclude).map(zone => <option key={zone.id}>{zone.id}</option>)}
    </select></label>;
  return <fieldset className="feature-fields"><legend>能量铺放设置</legend>
    <label>铺放导轨<select aria-label="铺放导轨" value={value.guide} onChange={event => set({ guide: event.target.value })}>
      {guides.map(guide => <option key={guide}>{guide}</option>)}
    </select></label>
    <Numeric label="每方向铺放网格" value={value.samples} min={7} max={21} step={1} set={samples => set({ samples })} />
    <Numeric label="剪切锁定角 °" value={value.lock_angle_deg} min={0.001} max={88.99} set={lock_angle_deg => set({ lock_angle_deg })} />
    <Numeric label="纱线应变上限 %" value={value.maximum_strain_percent} min={0.001} max={60}
      set={maximum_strain_percent => set({ maximum_strain_percent })} />
    <details><summary>织物材料</summary>
      {([ ["warp_stiffness", "经向拉伸刚度 N/mm"], ["weft_stiffness", "纬向拉伸刚度 N/mm"],
        ["shear_stiffness", "面内剪切刚度 N/mm"], ["slip_stiffness", "滑移约束刚度 N/mm"],
        ["bending_stiffness", "弯曲刚度 N·mm"], ["wrinkle_wavelength_mm", "参考折皱波长 mm"] ] as const).map(([key, label]) =>
        <Numeric key={key} label={label} value={value[key]} min={0.000001} max={key === "wrinkle_wavelength_mm" ? 1000 : 1e8}
          set={next => set({ [key]: next })} />)}
    </details>
    {value.cuts.map((cut, index) => {
      const label = `切口 ${index + 1}`;
      const update = (patch: Partial<Cut>) => set({ cuts: value.cuts.map(item => item.id === cut.id ? { ...item, ...patch } : item) });
      return <fieldset className="drawing-note" key={cut.id}><legend>{label}</legend>
        {selectZone(label + " 区域", cut.zone, zone => update({ zone, station: midpoint(zone, cut.axis) }))}
        <label>定参数轴<select aria-label={label + " 定参数轴"} value={cut.axis} onChange={event => {
          const axis = event.target.value as Cut["axis"];
          update({ axis, station: midpoint(cut.zone, axis) });
        }}><option>U</option><option>V</option></select></label>
        <Numeric label={label + " 参数位置"} value={cut.station} min={0.0001} max={0.9999} set={station => update({ station })} />
        <button type="button" onClick={() => set({ cuts: value.cuts.filter(item => item.id !== cut.id) })}>移除{label}</button>
      </fieldset>;
    })}
    <button type="button" disabled={value.cuts.length >= 12} onClick={() => set({ cuts: [...value.cuts, {
      id: nextId(value.cuts, "cut"), zone: zones[0].id, axis: "V", station: midpoint(zones[0].id, "V"),
    }] })}>添加裁片切口</button>
    {value.laps.map((lap, index) => {
      const label = `搭接 ${index + 1}`;
      const update = (patch: Partial<Lap>) => set({ laps: value.laps.map(item => item.id === lap.id ? { ...item, ...patch } : item) });
      return <fieldset className="drawing-note" key={lap.id}><legend>{label}</legend>
        {selectZone(label + " 来源区", lap.source_zone, source_zone => update({ source_zone }), lap.receiving_zone)}
        {selectZone(label + " 接收区", lap.receiving_zone, receiving_zone => update({ receiving_zone }), lap.source_zone)}
        <Numeric label={label + " 单侧宽 mm"} value={lap.width_mm} min={0.001} max={10000} set={width_mm => update({ width_mm })} />
        <button type="button" onClick={() => set({ laps: value.laps.filter(item => item.id !== lap.id) })}>移除{label}</button>
      </fieldset>;
    })}
    <button type="button" disabled={zones.length < 2 || value.laps.length >= 8} onClick={() => set({ laps: [...value.laps, {
      id: nextId(value.laps, "lap"), source_zone: zones[0].id, receiving_zone: zones[1].id, width_mm: 1,
    }] })}>添加跨区搭接</button>
  </fieldset>;
}

export function LaminateEditor({ zones, parameters, change }: {
  zones: LaminateZone[]; parameters: string[]; change: (zones: LaminateZone[]) => void;
}) {
  return <>
    {zones.map((zone, row) => {
      const label = "铺层区 " + (row + 1);
      const update = (value: Partial<LaminateZone>) => change(zones.map((item, index) => index === row ? { ...zone, ...value } : item));
      return <fieldset className="feature-fields" key={zone.id}>
        <legend>{label} · {zone.id}</legend>
        {zone.bounds.map((value, index) => <Numeric key={index} label={label + " " + axes[index]}
          min={0} max={1} value={value} set={next => {
            const bounds: Bounds = [...zone.bounds]; bounds[index] = next; update({ bounds });
          }} />)}
        {zone.plies.map((ply, index) => {
          const name = `${label} 第 ${index + 1} 层`;
          const setPly = (patch: Partial<Ply>) => update({ plies: zone.plies.map((item, i) => i === index ? { ...item, ...patch } : item) });
          function move(offset: number) {
            const plies = [...zone.plies];
            [plies[index], plies[index + offset]] = [plies[index + offset], plies[index]];
            update({ plies });
          }
          return <fieldset className="drawing-note" key={ply.id}><legend>{name} · {ply.id}</legend>
            <label>材料<input aria-label={name + " 材料"} value={ply.material} maxLength={80} required
              onChange={event => setPly({ material: event.target.value })} /></label>
            <QuantityField label={name + " 厚度 mm"} value={ply.thickness} update={thickness => setPly({ thickness })} parameters={parameters} />
            <Numeric label={name + " 铺设角 °"} min={-180} max={180} value={ply.angle} set={angle => setPly({ angle })} />
            <Numeric label={name + " 密度 kg/m³"} min={0.01} max={30000} value={ply.density_kg_m3} set={density_kg_m3 => setPly({ density_kg_m3 })} />
            <label className="feature-check"><input type="checkbox" checked={!!ply.coverage}
              onChange={event => setPly({ coverage: event.target.checked ? [...(zone.plies[index - 1]?.coverage ?? [0, 1, 0, 1])] : undefined })} />
              {name} 局部覆盖</label>
            {ply.coverage?.map((value, i) => <Numeric key={i} label={name + " 覆盖 " + axes[i]} min={0} max={1} value={value} set={next => {
              const coverage: Bounds = [...ply.coverage!]; coverage[i] = next; setPly({ coverage });
            }} />)}
            <button type="button" disabled={index === 0} aria-label={"上移" + name} onClick={() => move(-1)}>上移</button>
            <button type="button" disabled={index === zone.plies.length - 1} aria-label={"下移" + name} onClick={() => move(1)}>下移</button>
            <button type="button" disabled={zone.plies.length === 1} aria-label={"移除" + name}
              onClick={() => update({ plies: zone.plies.filter(item => item.id !== ply.id) })}>移除</button>
          </fieldset>;
        })}
        <button type="button" disabled={zone.plies.length >= 32}
          onClick={() => update({ plies: [...zone.plies, newPly(nextId(zone.plies, "ply"))] })}>给{label}添加一层</button>
        <button type="button" disabled={zones.length < 2} onClick={() => change(zones.filter(item => item.id !== zone.id))}>移除{label}</button>
      </fieldset>;
    })}
    <button type="button" disabled={zones.length >= 12} onClick={() => {
      const end = Math.max(...zones.map(zone => zone.bounds[1]));
      change([...zones, newZone(nextId(zones, "zone"), [end < 1 ? end : 0, 1, 0, 1])]);
    }}>添加铺层区</button>
  </>;
}
