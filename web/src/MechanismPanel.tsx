import { useState } from "react";
import type { FormEvent } from "react";
import type { Api, Point3 } from "./api";
import { JointAxis, MechanismClosure, mechanismLabels, VectorFields } from "./MechanismClosure";
import type { ClosureNetwork, Component, Joint, MechanismReport } from "./MechanismClosure";
import { newPair, TransmissionEditor, type Transmission } from "./TransmissionEditor";

type Knot = { time: number; value: number };
type Drive = Joint & { start: number; stop: number; knots?: Knot[] };
type Loop = { coupler: string; rocker: string; input_end: Point3; output_end: Point3; output_pivot: Point3 };
type Input = { first: string; second: string; drives: Drive[]; travel_resolution: number; gap_tolerance: number;
  four_bar?: (Loop & { input: string; input_pivot: Point3 }) | null; transmissions?:Transmission[] } & Partial<ClosureNetwork>;
export type MechanismDefinition = { id: string; name: string; motion: Input };

export function usesComponent({ motion }: MechanismDefinition, id: string) {
  return [motion.first, motion.second, motion.four_bar?.input, motion.four_bar?.coupler, motion.four_bar?.rocker].includes(id)
    || [...motion.drives, ...(motion.followers ?? [])].some(item => item.component === id || item.parent === id)
    || motion.closures?.some(item => item.first === id || item.second === id)
    || motion.transmissions?.some(item => item.driver===id || item.component===id);
}
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 5 });
const emptyDrive = (component: string): Drive => ({ component, parent: null, joint: "prismatic", axis: "X", origin: [0, 0, 0], start: 0, stop: 10 });

export function MechanismPanel({ api, endpoint, components, pair, disabled, definition, save, show }: {
  api: Api; endpoint: string; components: Component[]; pair: [string, string]; disabled: boolean;
  definition?: MechanismDefinition;
  save?: (name: string, motion: Input) => void;
  show: (mesh: ArrayBuffer | null, points: Point3[]) => void;
}) {
  const motion = definition?.motion;
  const [name, setName] = useState(definition?.name ?? "");
  const [drives, setDrives] = useState<Drive[]>(() => motion?.drives
    ?? [emptyDrive(components.find(item => !pair.includes(item.id))?.id ?? pair[1]), emptyDrive(pair[0])]);
  const [loop, setLoop] = useState<Loop | null>(motion?.four_bar ?? null);
  const [transmissions,setTransmissions] = useState<Transmission[]>(motion?.transmissions ?? []);
  const [network, setNetwork] = useState<ClosureNetwork | null>(() => motion?.followers && motion.closures
    ? { followers: motion.followers, closures: motion.closures } : null);
  const [resolution, setResolution] = useState(motion?.travel_resolution ?? 0.001);
  const [gap, setGap] = useState(motion?.gap_tolerance ?? 0.001);
  const [report, setReport] = useState<{ input: Input; result: MechanismReport } | null>(null);
  const [position, setPosition] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(work: () => Promise<void>) {
    setBusy(true); setError("");
    try { await work(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function clear() { setReport(null); show(null, []); }

  function patch(index: number, update: Partial<Drive>) {
    if (update.component) setTransmissions(old=>old.map(p=>p.driver===drives[index].component ? {...p,driver:update.component!} : p));
    setDrives(previous => previous.map((drive, i) => {
      if (i === index) return { ...drive, ...update };
      if (update.component && drive.parent === previous[index].component) return { ...drive, parent: update.component };
      return drive;
    }));
    clear();
  }

  function calculate(event: FormEvent) {
    event.preventDefault();
    clear();
    const input = { first: pair[0], second: pair[1], drives, travel_resolution: resolution, gap_tolerance: gap,
      ...(loop ? { four_bar: { ...loop, input: drives[0].component, input_pivot: drives[0].origin } } : {}), ...network,
      ...(transmissions.length ? {transmissions} : {}) };
    void run(async () => {
      const result = await api.json<MechanismReport>(endpoint + "/mechanism", input);
      setReport({ input, result });
      setPosition(result.collision?.time ?? 0);
    });
  }

  const used = new Set([...drives, ...(network?.followers ?? []), ...transmissions].map(item => item.component));
  const unused = components.find(item => !used.has(item.id));
  const nearest = report?.result.samples?.filter(sample => sample.follower_values).reduce<NonNullable<MechanismReport["samples"]>[number] | undefined>(
    (best, sample) => !best || Math.abs(sample.time - position) < Math.abs(best.time - position) ? sample : best, undefined);
  return <details className="inspection-card" open={definition ? true : undefined}>
    <summary>多关节行程与连续干涉</summary>
    <form className="inspection-form" onSubmit={calculate}>
      <fieldset disabled={busy || disabled}>
        <label className="feature-check"><input type="checkbox" checked={!!transmissions.length} disabled={!!loop || !!network}
          onChange={e=>{
            if(e.target.checked) {
              setDrives([{...emptyDrive(pair[0]),joint:"revolute",axis:"Z",stop:90}]);
              setTransmissions([newPair(pair[0],pair[1])]);
            } else {
              setDrives([emptyDrive(pair[0]),emptyDrive(pair[1])]); setTransmissions([]);
            }
            clear();
          }}/>齿轮、齿条或螺旋传动</label>
        <label className="feature-check"><input type="checkbox" checked={!!loop} disabled={components.length < 3 || !!network || !!transmissions.length}
          onChange={event => {
            if (event.target.checked) {
              const [first, second, third] = components;
              setDrives([{ ...emptyDrive(first.id), joint: "revolute", axis: "Z", stop: 30 }]);
              setLoop({ coupler: second.id, rocker: third.id, input_end: [4, 0, 0], output_end: [8, 3, 0], output_pivot: [12, 0, 0] });
            } else {
              setDrives([emptyDrive(components.find(item => !pair.includes(item.id))?.id ?? pair[1]), emptyDrive(pair[0])]);
              setLoop(null);
            }
            clear();
          }} />四杆闭环</label>
        <label className="feature-check"><input type="checkbox" checked={!!network} disabled={!!loop || components.length < 2 || !!transmissions.length}
          onChange={event => {
            if (event.target.checked) {
              setDrives([emptyDrive(components[0].id)]);
              setNetwork({ followers: [], closures: [] });
            } else {
              setDrives([emptyDrive(components.find(item => !pair.includes(item.id))?.id ?? pair[1]), emptyDrive(pair[0])]);
              setNetwork(null);
            }
            clear();
          }} />通用多闭环</label>
        {drives.map((drive, index) => <fieldset key={index} className="drawing-note">
          <legend>驱动 {index + 1}</legend>
          <label>运动组件<select aria-label={`驱动 ${index + 1} 组件`} value={drive.component} onChange={event => patch(index, { component: event.target.value })}>
            {components.filter(item => item.id === drive.component || ![loop?.coupler, loop?.rocker].includes(item.id)
              && !used.has(item.id))
              .map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select></label>
          {index > 0 && <label>随动父组件<select aria-label={`驱动 ${index + 1} 父组件`} value={drive.parent ?? ""}
            onChange={event => patch(index, { parent: event.target.value || null })}>
            <option value="">独立驱动</option>{drives.slice(0, index).map(item => <option key={item.component}>{item.component}</option>)}
          </select></label>}
          <label>关节<select aria-label={`驱动 ${index + 1} 关节`} value={drive.joint} disabled={!!loop}
            onChange={event => patch(index, { joint: event.target.value as Drive["joint"] })}>
            <option value="prismatic">滑动</option><option value="revolute">转动</option>
          </select></label>
          <JointAxis title={`驱动 ${index + 1}`} value={drive} change={value => patch(index, value)} />
          {drive.joint === "revolute" && <VectorFields title={`驱动 ${index + 1} 原点`} value={drive.origin} unit=" mm"
            change={origin => patch(index, { origin })} />}
          {(["start", "stop"] as const).map((field, position) => {
            const label = `驱动 ${index + 1} ${position ? "终值" : "始值"} ${drive.joint === "revolute" ? "°" : "mm"}`;
            return <label key={field}>{label}<input type="number" step="any" value={drive[field]} required
              onChange={event => patch(index, { [field]: event.target.valueAsNumber || 0 })} /></label>;
          })}
          {drive.knots?.map((knot, point) => {
            const label = `驱动 ${index + 1} 关键点 ${point + 1}`;
            function change(value: Partial<Knot>) {
              patch(index, { knots: drive.knots?.map((item, offset) => offset === point ? { ...item, ...value } : item) });
            }
            return <fieldset key={point} className="drawing-note">
              <legend>{label}</legend>
              <label>{label} 行程比例<input type="number" min={0.000001} max={0.999999} required step="any" value={knot.time}
                onChange={event => change({ time: event.target.valueAsNumber || 0 })} /></label>
              <label>{label} 位置 {drive.joint === "revolute" ? "°" : "mm"}<input type="number" required step="any" value={knot.value}
                onChange={event => change({ value: event.target.valueAsNumber || 0 })} /></label>
              <button type="button" onClick={() => patch(index, { knots: drive.knots?.filter((_, offset) => point !== offset) })}>
                移除{label}</button>
            </fieldset>;
          })}
          <button type="button" disabled={(drive.knots?.length ?? 0) >= 16} onClick={() => {
            const last = drive.knots?.at(-1);
            patch(index, { knots: [...(drive.knots ?? []), { time: ((last?.time ?? 0) + 1) / 2, value: drive.stop }] });
          }}>添加驱动 {index + 1} 关键点</button>
          {index >= (network ? 1 : 2) && <button type="button" onClick={() => {
            setDrives(previous => previous.filter((_, position) => position !== index).map(item =>
              item.parent === drive.component ? { ...item, parent: null } : item)); clear();
          }}>移除此驱动</button>}
        </fieldset>)}
        {!!transmissions.length && <TransmissionEditor pairs={transmissions} components={components}
          drivers={drives.filter(d=>d.joint==="revolute").map(d=>d.component)} reserved={drives.map(d=>d.component)}
          change={next=>{setTransmissions(next);clear();}}/>}
        {loop && <fieldset className="drawing-note"><legend>闭环支点</legend>
          {([ ["coupler", "从动连杆"], ["rocker", "摇杆"] ] as const).map(([field, label]) => <label key={field}>{label}
            <select aria-label={label} value={loop[field]} onChange={event => { setLoop({ ...loop, [field]: event.target.value }); clear(); }}>
              {components.filter(item => item.id === loop[field] || item.id !== drives[0].component && ![loop.coupler, loop.rocker].includes(item.id))
                .map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select></label>)}
          {([ ["input_end", "曲柄活动轴"], ["output_end", "摇杆活动轴"], ["output_pivot", "摇杆固定轴"] ] as const)
            .flatMap(([field, label]) => ["X", "Y", "Z"].map((axis, index) => <label key={field + axis}>{label} {axis} mm
              <input type="number" step="any" required value={loop[field][index]} onChange={event => {
                const value: Point3 = [...loop[field]]; value[index] = event.target.valueAsNumber || 0;
                setLoop({ ...loop, [field]: value }); clear();
              }} /></label>))}
        </fieldset>}
        <label>行程细分阈值<input type="number" step="any" min={0.0001} max={0.1} required value={resolution}
          onChange={event => { setResolution(event.target.valueAsNumber || 0); clear(); }} /></label>
        <label>间隙保守余量 mm<input type="number" step="any" min={0.000001} max={1} required value={gap}
          onChange={event => { setGap(event.target.valueAsNumber || 0); clear(); }} /></label>
        {!loop && <button type="button" disabled={!unused || drives.length >= 8} onClick={() => {
          if (unused) setDrives(previous => [...previous, emptyDrive(unused.id)]); clear();
        }}>添加驱动</button>}
        {network && <MechanismClosure components={components} drivers={drives} network={network}
          change={value => { setNetwork(value); clear(); }} />}
        <button disabled={!!network && (!network.followers.length || !network.closures.length)}>{busy ? "检查中" : "检查多关节行程"}</button>
      </fieldset>
    </form>
    {error && <p role="alert">{error}</p>}
    {report && <div role="status">
      <p>{mechanismLabels[report.result.status]} · {report.result.evaluated_poses} 个实测位姿</p>
      {report.result.method==="transmission" && <dl aria-label="传动终位">{Object.entries(report.result.samples?.at(-1)?.joint_values ?? {}).map(([id,v])=>
        <div key={id}><dt>{components.find(c=>c.id===id)?.name ?? id}</dt><dd>{number.format(v)} {report.result.joint_units?.[id]==="deg" ? "°":"mm"}</dd></div>)}</dl>}
      {report.result.method === "affine_translation" && <p>平移闭环 · 已证明 {report.result.certified_intervals} 段有间隙</p>}
      {report.result.method === "interval_closure" && <p>旋转闭环 · 已证明 {report.result.certified_intervals} 段沿同一分支保持间隙</p>}
      {report.result.collision && <p>在行程 {number.format(report.result.collision.time * 100)}% 测得重叠 {number.format(report.result.collision.overlap_mm3)} mm³</p>}
      {!!report.result.unresolved.length && <p>{report.result.samples && !report.result.method ? "已测位置之间的行程尚未判定。" :
        report.result.unresolved.length + " 段仍需细分，含可能贴近或接触的区段。"}</p>}
      {report.result.method === "interval_closure" && <details>
        <summary>连续闭环证据</summary>
        <ul>{report.result.branch_evidence?.map(entry => <li key={entry.interval.join("-")}>
          {entry.interval.map(value => `${number.format(value * 100)}%`).join(" 至 ")} · 间隙至少 {number.format(entry.clearance_lower_bound_mm)} mm
        </li>)}</ul>
        <ul>{report.result.unresolved.map(([left, right]) => <li key={`${left}-${right}`}>
          <button type="button" onClick={() => setPosition((left + right) / 2)}>
            查看未认证区间 {number.format(left * 100)}% 至 {number.format(right * 100)}%</button>
        </li>)}</ul>
        {report.result.solver_issues?.map(issue => <p key={issue.time}>{number.format(issue.time * 100)}% · {issue.message}</p>)}
      </details>}
      <label>查看位姿 <input aria-label="机构位姿" type="range" min={0} max={1} step="any" value={position}
        onChange={event => setPosition(event.target.valueAsNumber)} /></label>
      <button type="button" disabled={busy || disabled} onClick={() => void run(async () => show(
        await api.mesh(endpoint + "/mechanism/mesh", { mechanism: report.input, position }),
        position === report.result.collision?.time ? report.result.collision.points : [],
      ))}>定位机构位姿</button>
      {nearest && <dl aria-label="最近实测从动位置"><div><dt>采样行程</dt><dd>{number.format(nearest.time * 100)}%</dd></div>
        {nearest.closure_error_mm !== undefined && <div><dt>闭环位置残差</dt><dd>{number.format(nearest.closure_error_mm)} mm</dd></div>}
        {report.input.followers?.map(joint => <div key={joint.component}>
          <dt>{components.find(item => item.id === joint.component)?.name ?? joint.component}</dt>
          <dd>{number.format(nearest.follower_values![joint.component])} {joint.joint === "revolute" ? "°" : "mm"}</dd>
        </div>)}</dl>}
      <button type="button" onClick={() => show(null, [])}>查看已保存装配</button>
      {save && <div className="inspection-form">
        <label>机构名称<input value={name} maxLength={120} disabled={busy || disabled}
          onChange={event => setName(event.target.value)} /></label>
        <button type="button" disabled={busy || disabled || !name.trim()}
          onClick={() => save(name.trim(), report.input)}>{definition ? "在修订草稿中更新机构" : "将机构添加到修订草稿"}</button>
      </div>}
    </div>}
  </details>;
}
