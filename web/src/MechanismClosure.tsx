import type { Point3 } from "./api";

export type Component = { id: string; name: string };
export type Joint = { component: string; parent: string | null; joint: "prismatic" | "revolute";
  axis: "X" | "Y" | "Z"; axis_direction?: Point3; origin: Point3 };
type Follower = Joint & { minimum: number; maximum: number; reference?: number };
type Closure = { first: string; second: string | null; joint: "spherical" | "revolute" | "prismatic" | "fixed";
  anchor: Point3; axis_direction: Point3 };
export type ClosureNetwork = { followers: Follower[]; closures: Closure[] };
type Witness = { time: number; status: "interference" | "contact" | "clearance"; gap_mm: number;
  overlap_mm3: number; points: Point3[]; follower_values?: Record<string, number>; joint_values?: Record<string,number> };
export type MechanismReport = { status: "interference" | "clearance" | "indeterminate"; evaluated_poses: number;
  method?: "affine_translation" | "interval_closure" | "transmission"; joint_units?:Record<string,string>; certified_intervals: number;
  unresolved: [number, number][]; collision: Witness | null; minimum_sample: Witness;
  samples?: (Witness & { follower_values?: Record<string, number>; closure_error_mm?: number; closure_orientation_error?: number })[];
  branch_evidence?: { interval: [number, number]; motion_bound_mm: number; clearance_lower_bound_mm: number; contraction: number }[];
  solver_issues?: { time: number; message: string }[] };
export const mechanismLabels = { interference: "行程内发生干涉", clearance: "已核查整段行程，未发现干涉", indeterminate: "部分行程未能判定" };

const directions = ["X", "Y", "Z"] as const;

export function VectorFields({ title, value, change, unit = "" }: {
  title: string; value: Point3; change: (value: Point3) => void; unit?: string;
}) {
  return directions.map((axis, index) => <label key={axis}>{title} {axis}{unit}
    <input type="number" step="any" required value={value[index]} onChange={event => {
      const next: Point3 = [...value];
      next[index] = event.target.valueAsNumber || 0;
      change(next);
    }} />
  </label>);
}

export function JointAxis({ title, value, change }: {
  title: string; value: Joint; change: (patch: Partial<Joint>) => void;
}) {
  return <>
    <label>轴向<select aria-label={title + " 轴向"} value={value.axis_direction ? "vector" : value.axis}
      onChange={event => change(event.target.value === "vector" ? { axis_direction: [0, 0, 1] }
        : { axis: event.target.value as Joint["axis"], axis_direction: undefined })}>
      {directions.map(axis => <option key={axis}>{axis}</option>)}<option value="vector">自定义方向</option>
    </select></label>
    {value.axis_direction && <VectorFields title={title + " 方向"} value={value.axis_direction}
      change={axis_direction => change({ axis_direction })} />}
  </>;
}

export function MechanismClosure({ components, drivers, network, change }: {
  components: Component[]; drivers: Joint[]; network: ClosureNetwork; change: (next: ClosureNetwork) => void;
}) {
  const { followers, closures } = network;
  const driven = [...drivers, ...followers].map(item => item.component);
  const available = components.find(item => !driven.includes(item.id));
  const options = (entries: Component[]) => entries.map(item => <option key={item.id} value={item.id}>{item.name}</option>);
  const entities = (ids: string[]) => components.filter(item => ids.includes(item.id));
  function patchFollower(index: number, patch: Partial<Follower>) {
    change({ ...network, followers: followers.map((item, i) => i === index ? { ...item, ...patch } : item) });
  }
  function patchClosure(index: number, patch: Partial<Closure>) {
    change({ ...network, closures: closures.map((item, i) => i === index ? { ...item, ...patch } : item) });
  }
  return <>
    {followers.map((item, index) => {
      const title = `从动 ${index + 1}`;
      return <fieldset key={index} className="drawing-note"><legend>{title}</legend>
        <label>组件<select aria-label={title + " 组件"} value={item.component}
          onChange={event => patchFollower(index, { component: event.target.value })}>
          {options(components.filter(component => component.id === item.component || !driven.includes(component.id)))}
        </select></label>
        <label>父组件<select aria-label={title + " 父组件"} value={item.parent ?? ""}
          onChange={event => patchFollower(index, { parent: event.target.value || null })}>
          <option value="">基座</option>{options(entities(driven.slice(0, drivers.length + index)))}
        </select></label>
        <label>关节<select aria-label={title + " 关节"} value={item.joint}
          onChange={event => patchFollower(index, { joint: event.target.value as Joint["joint"] })}>
          <option value="prismatic">滑动</option><option value="revolute">转动</option>
        </select></label>
        <JointAxis title={title} value={item} change={patch => patchFollower(index, patch)} />
        {item.joint === "revolute" && <VectorFields title={title + " 原点"} value={item.origin} unit=" mm"
          change={origin => patchFollower(index, { origin })} />}
        {(["minimum", "maximum"] as const).map(field => <label key={field}>{title} {field === "minimum" ? "下限" : "上限"} {item.joint === "revolute" ? "°" : "mm"}
          <input type="number" step="any" required value={item[field]} onChange={event =>
            patchFollower(index, { [field]: event.target.valueAsNumber || 0 })} />
        </label>)}
        <label>{title} 参考分支 {item.joint === "revolute" ? "°" : "mm"}
          <input type="number" step="any" min={item.minimum} max={item.maximum} value={item.reference ?? ""}
            placeholder="从装配零位求解" onChange={event => patchFollower(index, {
              reference: event.target.value === "" ? undefined : event.target.valueAsNumber,
            })} />
        </label>
        <button type="button" onClick={() => change({
          followers: followers.filter(follower => follower !== item).map(follower =>
            follower.parent === item.component ? { ...follower, parent: null } : follower),
          closures: closures.filter(joint => joint.first !== item.component && joint.second !== item.component),
        })}>移除{title}</button>
      </fieldset>;
    })}
    <button type="button" disabled={!available || followers.length >= 12} onClick={() => {
      if (available) change({ ...network, followers: [...followers, { component: available.id, parent: null,
        joint: "prismatic", axis: "X", origin: [0, 0, 0], minimum: -60, maximum: 60 }] });
    }}>添加从动关节</button>
    {closures.map((item, index) => {
      const title = `闭环接头 ${index + 1}`;
      return <fieldset key={index} className="drawing-note"><legend>{title}</legend>
        <label>第一组件<select aria-label={title + " 第一组件"} value={item.first}
          onChange={event => patchClosure(index, { first: event.target.value })}>
          {options(components.filter(component => component.id !== item.second))}
        </select></label>
        <label>第二组件<select aria-label={title + " 第二组件"} value={item.second ?? ""}
          onChange={event => patchClosure(index, { second: event.target.value || null })}>
          <option value="">基座</option>{options(components.filter(component => component.id !== item.first))}
        </select></label>
        <label>接头<select aria-label={title + " 类型"} value={item.joint}
          onChange={event => patchClosure(index, { joint: event.target.value as Closure["joint"] })}>
          <option value="spherical">球铰</option><option value="revolute">转动</option>
          <option value="prismatic">滑动</option><option value="fixed">刚性</option>
        </select></label>
        <VectorFields title={title + " 支点"} value={item.anchor} unit=" mm" change={anchor => patchClosure(index, { anchor })} />
        {(item.joint === "revolute" || item.joint === "prismatic") && <VectorFields title={title + " 方向"}
          value={item.axis_direction} change={axis_direction => patchClosure(index, { axis_direction })} />}
        <button type="button" onClick={() => change({ ...network, closures: closures.filter(joint => joint !== item) })}>移除{title}</button>
      </fieldset>;
    })}
    <button type="button" disabled={!drivers.length || closures.length >= 12} onClick={() => change({ ...network,
      closures: [...closures, { first: drivers[0].component, second: null, joint: "spherical", anchor: [0, 0, 0], axis_direction: [0, 0, 1] }],
    })}>添加闭环接头</button>
  </>;
}
