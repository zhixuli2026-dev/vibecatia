import { useState } from "react";
import type { FormEvent } from "react";
import type { DrillOperation, FiveAxisSetup, MachinePose, MachiningBox, MachiningPlan, MachiningReport, MachiningTool, MillingOperation,
  MultiAxisPath, PlanarFaceReference, PocketMilling, Point3, SurfacePocket } from "./api";

const toolAt = (number: number): MachiningTool => ({ number, diameter_mm: 4, gauge_mm: 12, holder_diameter_mm: 12, holder_length_mm: 20 });
const operationAt = (id: string, tool: number, stock: MachiningBox): DrillOperation => ({
  id, tool, centers: [[stock.origin[0] + stock.size[0] / 2, stock.origin[1] + stock.size[1] / 2]],
  bottom_mm: stock.origin[2] - 0.5, feed_mm_min: 180, spindle_rpm: 2400,
});
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });
type OperationEdits = Partial<DrillOperation & Omit<MillingOperation, "kind"> & Omit<PocketMilling, "kind">>;
type FaceCapture = (receive: (point: Point3, source?: string) => void) => void;

function surfaceAt(id: string, tool: MachiningTool, stock: MachiningBox): SurfacePocket {
  return { id, tool: tool.number, kind: "surface_pocket",
    support_point: [stock.origin[0] + stock.size[0] / 2, stock.origin[1] + stock.size[1] / 2, stock.origin[2] + stock.size[2]],
    step_down_mm: .75, step_over_mm: tool.diameter_mm / 2, roughing_allowance_mm: .2, finishing_clearance_mm: .01,
    feed_mm_min: 330, finish_feed_mm_min: 210, plunge_mm_min: 115, spindle_rpm: 4200 };
}

function Numeric({ label, value, change, min, step = "any" }: {
  label: string; value: number; change: (value: number) => void; min?: number; step?: number | "any";
}) {
  return <label>{label}<input type="number" aria-label={label} step={step} min={min} required value={value}
    onChange={event => change(event.target.valueAsNumber || 0)} /></label>;
}

function Vector({ label, value, change, min }: {
  label: string; value: Point3; change: (next: Point3) => void; min?: number;
}) {
  return <div className="feature-grid">{value.map((coordinate, index) => <Numeric key={index}
    label={`${label} ${"XYZ"[index]} mm`} value={coordinate} min={min} change={next => {
      const updated: Point3 = [...value]; updated[index] = next; change(updated);
    }} />)}</div>;
}

function Box({ label, value, change }: { label: string; value: MachiningBox; change: (next: MachiningBox) => void }) {
  return <fieldset><legend>{label}</legend>
    <Vector label={label + " 起点"} value={value.origin} change={origin => change({ ...value, origin })} />
    <Vector label={label + " 尺寸"} value={value.size} min={0.001} change={size => change({ ...value, size })} />
  </fieldset>;
}

function MachineSettings({ machine, set }: { machine: FiveAxisSetup; set: (machine: FiveAxisSetup) => void }) {
  return <fieldset><legend>XYZAC 转台</legend>
    <Numeric label="仿真网格 mm" value={machine.simulation_grid_mm} min={.05}
      change={simulation_grid_mm => set({ ...machine, simulation_grid_mm })} />
    <Box label="机床直线轴行程" value={machine.linear_joint_limits} change={linear_joint_limits => set({ ...machine, linear_joint_limits })} />
    <div className="feature-grid">
      {(["A", "C"] as const).map(axis => {
        const key = axis === "A" ? "a_limits_deg" : "c_limits_deg";
        return <div key={axis}>
          <Numeric label={axis + " 轴下限 °"} value={machine[key][0]} change={value => set({ ...machine, [key]: [value, machine[key][1]] })} />
          <Numeric label={axis + " 轴上限 °"} value={machine[key][1]} change={value => set({ ...machine, [key]: [machine[key][0], value] })} />
        </div>;
      })}
    </div>
    <details><summary>转台标定与机床零点</summary>
      <Vector label="转台旋转枢轴" value={machine.pivot_mm} change={pivot_mm => set({ ...machine, pivot_mm })} />
      <Vector label="G54 机床原点" value={machine.g54_machine_mm} change={g54_machine_mm => set({ ...machine, g54_machine_mm })} />
      <Numeric label="转台 Y 偏置 mm" value={machine.rotary_offsets_mm[0]}
        change={value => set({ ...machine, rotary_offsets_mm: [value, machine.rotary_offsets_mm[1]] })} />
      <Numeric label="转台 Z 偏置 mm" value={machine.rotary_offsets_mm[1]}
        change={value => set({ ...machine, rotary_offsets_mm: [machine.rotary_offsets_mm[0], value] })} />
      <Numeric label="回转进给 °/min" value={machine.rotary_feed_deg_min} min={.001}
        change={rotary_feed_deg_min => set({ ...machine, rotary_feed_deg_min })} />
    </details>
  </fieldset>;
}

function AxisOperation({ operation, tools, label, target, capture, update }: {
  operation: SurfacePocket | MultiAxisPath; tools: MachiningTool[]; label: string; target: string;
  capture?: FaceCapture; update: (next: SurfacePocket | MultiAxisPath) => void;
}) {
  const [pickError, setPickError] = useState(false);
  function changePose(index: number, patch: Partial<MachinePose>) {
    if (operation.kind === "axis_path")
      update({ ...operation, poses: operation.poses.map((item, i) => i === index ? { ...item, ...patch } : item) });
  }
  return <>
    <label>工序刀具<select aria-label={label + " 刀具"} value={operation.tool}
      onChange={event => update({ ...operation, tool: Number(event.target.value) })}>
      {tools.map(tool => <option key={tool.number} value={tool.number}>T{tool.number}</option>)}</select></label>
    <Numeric label={label + " 进给 mm/min"} value={operation.feed_mm_min} min={.01}
      change={feed_mm_min => update({ ...operation, feed_mm_min })} />
    <Numeric label={label + " 转速 rpm"} value={operation.spindle_rpm} min={1} step={1}
      change={spindle_rpm => update({ ...operation, spindle_rpm })} />
    {operation.kind === "surface_pocket" ? <>
      <button type="button" disabled={!capture} onClick={() => capture?.((point, source) => {
        setPickError(!!source && source !== target);
        if (!source || source === target) update({ ...operation, support_point: point });
      })}>拾取曲面底部</button>
      {pickError && <p role="status">请在选定成品的曲面上拾取。</p>}
      <Vector label="曲面定位" value={operation.support_point} change={support_point => update({ ...operation, support_point })} />
      {([
        ["step_down_mm", "粗加工步深 mm", .001], ["step_over_mm", "横向步距 mm", .001],
        ["roughing_allowance_mm", "粗加工留量 mm", 0], ["finishing_clearance_mm", "精加工留量 mm", 0],
        ["finish_feed_mm_min", "精加工进给 mm/min", .01], ["plunge_mm_min", "下刀进给 mm/min", .01],
      ] as const).map(([key, field, min]) => <Numeric key={key} label={label + " " + field}
        value={operation[key]} min={min} change={value => update({ ...operation, [key]: value })} />)}
    </> : <>
      <p>首尾刀姿须在安全平面或上方。勾选切削会从上一刀姿开始模拟去料。</p>
      {operation.poses.map((pose, index) => <fieldset key={index}><legend>刀姿 {index + 1}</legend>
        <Vector label={`刀姿 ${index + 1}`} value={pose.point_mm} change={point_mm => changePose(index, { point_mm })} />
        <div className="feature-grid">
          <Numeric label={`刀姿 ${index + 1} A °`} value={pose.a_deg} change={a_deg => changePose(index, { a_deg })} />
          <Numeric label={`刀姿 ${index + 1} C °`} value={pose.c_deg} change={c_deg => changePose(index, { c_deg })} />
        </div>
        <label className="feature-check"><input type="checkbox" checked={pose.cutting} disabled={index === 0}
          onChange={event => changePose(index, { cutting: event.target.checked })} />{ `刀姿 ${index + 1} 切削` }</label>
        <button type="button" disabled={operation.poses.length <= 2} onClick={() =>
          update({ ...operation, poses: operation.poses.filter((_, i) => i !== index)
            .map((item, i) => i === 0 ? { ...item, cutting: false } : item) })}>移除刀姿 {index + 1}</button>
      </fieldset>)}
      <button type="button" disabled={operation.poses.length >= 64} onClick={() =>
        update({ ...operation, poses: [...operation.poses, { ...operation.poses[operation.poses.length - 1], cutting: false }] })}>添加刀姿</button>
    </>}
  </>;
}

export function MachiningVerification({ report, locate }: {
  report: MachiningReport; locate?: (point: Point3, text: string) => void;
}) {
  return <>
    <p>{report.verified ? "刀路验证通过" : "刀路验证未通过"} · {report.postprocessor}</p>
    {report.turning && <><p>卡爪最小净距 {number.format(report.turning.chuck_gap_mm)} mm · 切断件长 {number.format(report.turning.cut_length_mm)} mm</p>
      {report.turning.sections.map(s=><p key={s.start_mm}>轴向 {s.start_mm}–{s.end_mm} mm · 直径 {s.diameter_mm} mm</p>)}
      {report.turning.turrets && <p>刀塔 {report.turning.turrets.turrets.join(" / ")} · {number.format(report.turning.turrets.time_s)} s ·
        最小净距 {number.format(report.turning.turrets.gap_mm)} mm</p>}</>}
    {report.residual_mm3 !== undefined && <p>余料 {number.format(report.residual_mm3)} mm³ · 过切 {number.format(report.overcut_mm3 ?? 0)} mm³</p>}
    {(report.postprocessor === "linuxcnc-pocket-v1" || report.machine) && <p>粗加工轮廓 {report.operations?.filter(operation =>
      "phase" in operation && operation.phase === "rough").length ?? 0} · 精加工轮廓 {report.operations?.filter(operation =>
      "phase" in operation && operation.phase === "finish").length ?? 0}</p>}
    {report.machine && <>
      <p>已检查 {report.machine.segments_checked} 段 · 刀柄净距下界 {report.machine.holder_clearance_mm === null ?
        "—" : number.format(report.machine.holder_clearance_mm) + " mm"}</p>
      <p>{Object.entries(report.machine.certified_joint_ranges).map(([axis, [min, max]]) =>
        `${axis} ${number.format(min)} 到 ${number.format(max)} ${"AC".includes(axis) ? "°" : "mm"}`).join(" · ")}</p>
    </>}
    {report.simulation && <p>去料 {number.format(report.removed_mm3 ?? 0)} mm³ · 两级网格余料 {
      report.simulation.map(item => number.format(item.residual_mm3)).join(" / ")} mm³</p>}
    {report.issues.map(({ operation, description, point_mm: point }, index) => <p key={index}>{operation && operation + " · "}{description}
      {point && ` (${point.map(value => number.format(value)).join(", ")}) mm`}
      {locate && point && <button type="button" onClick={() => locate(point, description)}>
        定位刀路问题 {index + 1}</button>}</p>)}
  </>;
}

export function MachiningPanel({ plans, reports, saved, outputs, bounds, selectedFace, disabled, change, exportProgram, show, capture, locate }: {
  plans: MachiningPlan[]; reports?: Record<string, MachiningReport>; saved?: Record<string, MachiningReport>;
  outputs: string[]; bounds?: MachiningBox; selectedFace?: PlanarFaceReference; disabled: boolean; change: (items: MachiningPlan[]) => void;
  exportProgram: (id: string) => void; show: (lines: Point3[][]) => void; capture?: FaceCapture;
  locate?: (point: Point3, text: string) => void;
}) {
  const [draft, setDraft] = useState<MachiningPlan | null>(null);
  const selectedFloor = selectedFace?.source === draft?.target ? selectedFace : undefined;

  function start(fiveAxis = false) {
    let index = 1;
    while (plans.some(item => item.id === "cam" + index)) index += 1;
    const stock = bounds && bounds.size.every(value => value >= 0.001) ? bounds : { origin: [-20, -10, 0], size: [40, 20, 6] } as MachiningBox;
    const [x, y, z] = stock.origin, top = z + stock.size[2];
    const work_origin: Point3 = [x, y, top];
    const flatPlan: MachiningPlan = { id: "cam" + index, target: outputs[0], stock, fixtures: [], work_origin, safe_z_mm: top + 6,
      tools: [toolAt(1)], operations: [operationAt("drill1", 1, stock)], volume_tolerance_mm3: 0.00001 };
    if (!fiveAxis) {
      setDraft(flatPlan);
      return;
    }
    const tool: MachiningTool = { number: 1, diameter_mm: .9, gauge_mm: 5, holder_diameter_mm: 2.4,
      holder_length_mm: 4, tip: "ball", length_compensation_mm: 5 };
    setDraft({ ...flatPlan, tools: [tool], operations: [surfaceAt("surface1", tool, stock)], volume_tolerance_mm3: 8,
      machine: { linear_joint_limits: { origin: [-100, -100, -100], size: [200, 200, 200] },
        a_limits_deg: [-90, 90], c_limits_deg: [-180, 180], simulation_grid_mm: .3, rotary_feed_deg_min: 900,
        pivot_mm: [0, 0, 0], g54_machine_mm: work_origin, rotary_offsets_mm: [0, 0] } });
  }

  function apply(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    change(plans.some(item => item.id === draft.id) ? plans.map(item => item.id === draft.id ? draft : item) : [...plans, draft]);
    setDraft(null);
  }

  function toolpath(report: MachiningReport) {
    if (!report.work_origin_mm || report.safe_z_mm === undefined) return;
    const [a, b, c] = report.work_origin_mm, top = report.safe_z_mm + c;
    const rows = report.operations ?? [];
    if (report.postprocessor === "linuxcnc-xyzac-v1") {
      show(rows.flatMap(row => "kind" in row && row.kind === "xyzac" ?
        [[row.start, ...row.poses].map(({ point_mm: [x, y, z] }): Point3 => [x + a, y + b, z + c])] : []));
      return;
    }
    const passes: Point3[][] = [];
    for (let index = 0; index < rows.length; index++) {
      const row = rows[index];
      if (!("kind" in row)) {
        passes.push(...row.positions_mm.map(spot => [spot]));
        continue;
      }
      if (row.kind !== "mill") continue;
      const contours = [row.path_mm];
      while (index + 1 < rows.length) {
        const next = rows[index + 1];
        if (!("kind" in next) || next.kind !== "mill" || next.operation !== row.operation || next.phase !== row.phase) break;
        contours.push(next.path_mm);
        index++;
      }
      for (const z of row.depths_mm) {
        passes.push(...contours.map(contour => contour.map(([x, y]) => [x, y, z] as Point3)));
      }
    }
    const lines: Point3[][] = [];
    let previous: Point3 | undefined;
    for (const pass of passes) {
      const points: Point3[] = pass.map(([x, y, z]) => [x + a, y + b, z + c]);
      const [x0, y0] = points[0], [x1, y1] = points[points.length - 1];
      const start: Point3 = [x0, y0, top], end: Point3 = [x1, y1, top];
      if (previous) lines.push([previous, start]);
      lines.push([start, ...points, end]);
      previous = end;
    }
    show(lines);
  }

  return <details className="inspection-card">
    <summary>加工与刀路验证</summary>
    <button type="button" disabled={disabled || !outputs.length || plans.length >= 8} onClick={() => start()}>新建加工方案</button>
    <button type="button" disabled={disabled || !outputs.length || plans.length >= 8} onClick={() => start(true)}>新建五轴加工方案</button>
    {plans.map(plan => {
      const report = reports?.[plan.id];
      return <section key={plan.id} aria-label={"加工方案 " + plan.id} className="drawing-note">
        <h3>{plan.id} · {plan.target}</h3>
        {report && <div role="status">
          <MachiningVerification report={report} locate={locate} />
          {!!report.operations?.length && <button type="button" disabled={disabled} onClick={() => toolpath(report)}>
            {report.operations.some(operation => "kind" in operation) ? "显示铣削刀路" : "显示钻孔刀路"}
          </button>}
        </div>}
        {saved?.[plan.id]?.verified && <button type="button" disabled={disabled} onClick={() => exportProgram(plan.id)}>下载 {plan.id} NC</button>}
        <button type="button" disabled={disabled} onClick={() => setDraft({ ...plan, fixtures: plan.fixtures ?? [] })}>编辑 {plan.id}</button>
        <button type="button" disabled={disabled} onClick={() => {
          change(plans.filter(item => item.id !== plan.id));
          if (draft?.id === plan.id) setDraft(null);
        }}>删除 {plan.id}</button>
      </section>;
    })}
    {draft && <form className="inspection-form" onSubmit={apply}>
      <fieldset disabled={disabled}>
        <label>成品输出<select aria-label="成品输出" value={draft.target}
          disabled={draft.operations.some(operation => "kind" in operation && operation.kind === "pocket_mill")}
          onChange={event => setDraft({ ...draft, target: event.target.value })}>
          {[...new Set([draft.target, ...outputs])].map(id => <option key={id}>{id}</option>)}</select></label>
        <Box label="毛坯" value={draft.stock} change={stock => setDraft({ ...draft, stock })} />
        <Vector label="工件零点" value={draft.work_origin} change={work_origin => setDraft({ ...draft, work_origin })} />
        <Numeric label="安全平面 Z mm" value={draft.safe_z_mm} change={safe_z_mm => setDraft({ ...draft, safe_z_mm })} />
        <label className="feature-check"><input type="checkbox" checked={!!draft.travel_wcs} onChange={event => setDraft({ ...draft,
          travel_wcs: event.target.checked ? { origin: [-10, -10, -40], size: [100, 100, 80] } : undefined,
        })} />检查 G54 行程</label>
        {draft.travel_wcs && <Box label="G54 行程" value={draft.travel_wcs} change={travel_wcs => setDraft({ ...draft, travel_wcs })} />}
        {draft.machine && <MachineSettings machine={draft.machine} set={machine => setDraft({ ...draft, machine })} />}
        <Numeric label="余料和过切体积容差 mm³" value={draft.volume_tolerance_mm3} min={0.00000001}
          change={volume_tolerance_mm3 => setDraft({ ...draft, volume_tolerance_mm3 })} />
        {(draft.fixtures ?? []).map((item, index) => <div key={index}>
          <Box label={`夹具 ${index + 1}`} value={item} change={next =>
            setDraft({ ...draft, fixtures: draft.fixtures?.map((box, i) => i === index ? next : box) })} />
          <button type="button" onClick={() => setDraft({ ...draft, fixtures: draft.fixtures?.filter((_, i) => i !== index) })}>
            移除夹具 {index + 1}</button>
        </div>)}
        <button type="button" disabled={(draft.fixtures?.length ?? 0) >= 12} onClick={() => {
          const [x, y, z] = draft.stock.origin;
          setDraft({ ...draft, fixtures: [...(draft.fixtures ?? []), { origin: [x - 5, y, z], size: [4, 4, 4] }] });
        }}>添加夹具</button>
        {draft.tools.map((tool, index) => <fieldset key={tool.number}><legend>刀具 T{tool.number}</legend>
          {([["diameter_mm", "直径"], ["gauge_mm", "刀尖至刀柄"], ["holder_diameter_mm", "刀柄直径"], ["holder_length_mm", "刀柄长度"]] as const)
            .map(([key, label]) => <Numeric key={key} label={`T${tool.number} ${label} mm`} value={tool[key]} min={0.001}
              change={value => setDraft({ ...draft, tools: draft.tools.map((item, i) => i === index ? { ...item, [key]: value } : item) })} />)}
          {draft.machine && <Numeric label={`T${tool.number} 刀长补偿 mm`} value={tool.length_compensation_mm ?? 0}
            change={length_compensation_mm => setDraft({ ...draft, tools: draft.tools.map((item, i) =>
              i === index ? { ...item, length_compensation_mm } : item) })} />}
          <button type="button" disabled={draft.operations.some(item => item.tool === tool.number)}
            onClick={() => setDraft({ ...draft, tools: draft.tools.filter(item => item.number !== tool.number) })}>移除 T{tool.number}</button>
        </fieldset>)}
        <button type="button" disabled={draft.tools.length >= 12} onClick={() => {
          let next = 1;
          while (draft.tools.some(item => item.number === next)) next += 1;
          const tool = draft.machine ? { ...draft.tools[0], number: next } : toolAt(next);
          setDraft({ ...draft, tools: [...draft.tools, tool] });
        }}>添加刀具</button>
        {draft.operations.map((operation, index) => {
          if ("kind" in operation && (operation.kind === "surface_pocket" || operation.kind === "axis_path")) {
            const label = `${operation.kind === "surface_pocket" ? "曲面型腔" : "多轴刀姿"}工序 ${index + 1}`;
            return <fieldset key={operation.id}><legend>{label}</legend>
              <AxisOperation operation={operation} label={label} tools={draft.tools} target={draft.target} capture={capture}
                update={next => setDraft(current => current && ({ ...current, operations: current.operations.map(item =>
                  item.id === next.id ? next : item) }))} />
              <button type="button" disabled={draft.operations.length <= 1} onClick={() =>
                setDraft({ ...draft, operations: draft.operations.filter(item => item.id !== operation.id) })}>移除{label}</button>
            </fieldset>;
          }
          const milling = "kind" in operation;
          const pocket = milling && operation.kind === "pocket_mill";
          const label = `${pocket ? "自动型腔" : milling ? "铣削" : "钻孔"}工序 ${index + 1}`;
          const points = "path" in operation ? operation.path : "centers" in operation ? operation.centers : [];
          const update = (patch: OperationEdits) => setDraft({ ...draft, operations: draft.operations.map((item, i) =>
            i === index ? { ...item, ...patch } : item) });
          const changePoints = (next: [number, number][]) => update(milling ? { path: next } : { centers: next });
          return <fieldset key={operation.id}><legend>{label}</legend>
            <label>工序刀具<select aria-label={label + " 刀具"} value={operation.tool} onChange={event => update({ tool: Number(event.target.value) })}>
              {draft.tools.map(tool => <option key={tool.number} value={tool.number}>T{tool.number}</option>)}</select></label>
            {"bottom_mm" in operation && <Numeric label={label + (milling ? " 铣削底面 Z mm" : " 孔底 Z mm")}
              value={operation.bottom_mm} change={bottom_mm => update({ bottom_mm })} />}
            <Numeric label={label + " 进给 mm/min"} value={operation.feed_mm_min} min={0.01} change={feed_mm_min => update({ feed_mm_min })} />
            <Numeric label={label + " 转速 rpm"} value={operation.spindle_rpm} min={1} step={1} change={spindle_rpm => update({ spindle_rpm })} />
            {milling && <>
              <Numeric label={label + " 步深 mm"} value={operation.step_down_mm} min={0.001} change={step_down_mm => update({ step_down_mm })} />
              <Numeric label={label + " 下刀进给 mm/min"} value={operation.plunge_mm_min} min={0.01} change={plunge_mm_min => update({ plunge_mm_min })} />
            </>}
            {pocket && <>
              <p>型腔底面 {operation.floor.source}{operation.floor.plane_distance !== undefined && ` · Z ${number.format(operation.floor.plane_distance)} mm`}</p>
              <button type="button" disabled={!selectedFloor} onClick={() => selectedFloor && update({ floor: selectedFloor })}>采用选中的底面</button>
              <Numeric label={label + " 粗加工步距 mm"} value={operation.step_over_mm} min={0.001} change={step_over_mm => update({ step_over_mm })} />
              <Numeric label={label + " 侧壁余量 mm"} value={operation.wall_allowance_mm} min={0} change={wall_allowance_mm => update({ wall_allowance_mm })} />
              <Numeric label={label + " 精加工进给 mm/min"} value={operation.finish_feed_mm_min} min={0.01}
                change={finish_feed_mm_min => update({ finish_feed_mm_min })} />
            </>}
            {points.map(([x, y], point) => <div className="feature-grid" key={point}>
              <Numeric label={`${label} ${milling ? "点" : "孔"} ${point + 1} X mm`} value={x} change={value =>
                changePoints(points.map((entry, i) => i === point ? [value, y] : entry))} />
              <Numeric label={`${label} ${milling ? "点" : "孔"} ${point + 1} Y mm`} value={y} change={value =>
                changePoints(points.map((entry, i) => i === point ? [x, value] : entry))} />
              <button type="button" disabled={points.length <= (milling ? 2 : 1)} onClick={() =>
                changePoints(points.filter((_, i) => i !== point))}>移除{milling ? "点" : "孔"} {point + 1}</button>
            </div>)}
            {!pocket && <button type="button" disabled={points.length >= (milling ? 48 : 32)}
              onClick={() => changePoints([...points, [0, 0]])}>给{label}添加{milling ? "路径点" : "孔位"}</button>}
            <button type="button" disabled={draft.operations.length <= 1} onClick={() =>
              setDraft({ ...draft, operations: draft.operations.filter(item => item.id !== operation.id) })}>移除{label}</button>
          </fieldset>;
        })}
        {draft.machine ? <>
          <button type="button" disabled={draft.operations.length >= 12} onClick={() => {
            let index = 1;
            while (draft.operations.some(item => item.id === "surface" + index)) index += 1;
            setDraft({ ...draft, operations: [...draft.operations, surfaceAt("surface" + index, draft.tools[0], draft.stock)] });
          }}>添加曲面型腔工序</button>
          <button type="button" disabled={draft.operations.length >= 12} onClick={() => {
            let index = 1;
            while (draft.operations.some(item => item.id === "axis" + index)) index += 1;
            const [x, y, z] = draft.stock.origin;
            const point: Point3 = [x + draft.stock.size[0] / 2, y + draft.stock.size[1] / 2, draft.safe_z_mm];
            const path: MultiAxisPath = { id: "axis" + index, kind: "axis_path", tool: draft.tools[0].number, feed_mm_min: 170,
              spindle_rpm: 4200, poses: [{ point_mm: point, a_deg: 0, c_deg: 0, cutting: false },
                { point_mm: [point[0], point[1], (z + draft.safe_z_mm) / 2], a_deg: 10, c_deg: 15, cutting: true },
                { point_mm: point, a_deg: 10, c_deg: 15, cutting: true }] };
            setDraft({ ...draft, operations: [...draft.operations, path] });
          }}>添加多轴刀姿工序</button>
        </> : <>
        <button type="button" disabled={draft.operations.length >= 12} onClick={() => {
          let index = 1;
          while (draft.operations.some(item => item.id === "drill" + index)) index += 1;
          setDraft({ ...draft, operations: [...draft.operations, operationAt("drill" + index, draft.tools[0].number, draft.stock)] });
        }}>添加钻孔工序</button>
        <button type="button" disabled={draft.operations.length >= 12} onClick={() => {
          let index = 1;
          while (draft.operations.some(item => item.id === "mill" + index)) index += 1;
          const [x, y, z] = draft.stock.origin, [width, depth, height] = draft.stock.size;
          const path: [number, number][] = [[x + width / 4, y + depth / 2], [x + width * 3 / 4, y + depth / 2]];
          const milling: MillingOperation = { kind: "mill", id: "mill" + index, tool: draft.tools[0].number, path,
            bottom_mm: z + height - Math.min(2, height / 2), step_down_mm: 1, feed_mm_min: 300, plunge_mm_min: 120, spindle_rpm: 3600 };
          setDraft({ ...draft, operations: [...draft.operations, milling] });
        }}>添加铣削工序</button>
        {!selectedFloor && <p>在三维视口拾取成品的型腔底面，即可生成刀路。</p>}
        <button type="button" disabled={!selectedFloor || draft.operations.length >= 12} onClick={() => {
          if (!selectedFloor) return;
          let index = 1;
          while (draft.operations.some(item => item.id === "pocket" + index)) index += 1;
          const tool = draft.tools[0];
          const operation: PocketMilling = { kind: "pocket_mill", id: "pocket" + index, tool: tool.number, floor: selectedFloor,
            step_down_mm: 1, step_over_mm: Math.max(0.001, tool.diameter_mm / 3), wall_allowance_mm: Math.min(0.2, tool.diameter_mm / 10),
            feed_mm_min: 300, finish_feed_mm_min: 180, plunge_mm_min: 120, spindle_rpm: 3600 };
          setDraft({ ...draft, operations: [...draft.operations, operation] });
        }}>从选中底面添加自动型腔</button>
        </>}
        <button type="submit">应用加工方案</button>
        <button type="button" onClick={() => setDraft(null)}>取消加工方案编辑</button>
      </fieldset>
    </form>}
  </details>;
}
