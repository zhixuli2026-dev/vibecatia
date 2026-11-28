import type { Feature, Point3, ScanPatchReport, ScanSurfaceReport } from "./api";

type Landmark = { local: Point3; reference: Point3 };
type Placement = { source: string; translation?: Point3; rotation?: Point3; landmarks?: Landmark[] };
type Region = { center: Point3; radius: number };
const zero: Point3 = [0, 0, 0];

function Scalar({ label, value, update }: { label: string; value: number; update: (value: number) => void }) {
  return <label>{label}<input type="number" step="any" required value={value}
    onChange={event => { if (Number.isFinite(event.target.valueAsNumber)) update(event.target.valueAsNumber); }} /></label>;
}

function Coordinates({ label, value, update }: { label: string; value: Point3; update: (value: Point3) => void }) {
  return <div className="feature-grid">{value.map((v, i) => <Scalar key={i} label={label + " " + "XYZ"[i]} value={v}
    update={n => { const next: Point3 = [...value]; next[i] = n; update(next); }} />)}</div>;
}

export function ScanCylinderEditor({ feature, sources, report, change }: { feature: Feature; sources: Feature[];
  report?: ScanSurfaceReport; change: (key: string, value: unknown) => void }) {
  const scans = feature.scans as Placement[];
  const freeform = feature.kind === "scan_freeform";
  const checkScans = (feature.check_scans ?? []) as Placement[];
  const regions = (feature.exclusions ?? []) as Region[];
  const patch = (id: string, values: Partial<Placement>) => {
    const check = checkScans.some(item => item.source === id);
    change(check ? "check_scans" : "scans", (check ? checkScans : scans).map(scan => scan.source === id ? { ...scan, ...values } : scan));
  };
  function useStation(id: string, role: string) {
    const prior = [...scans, ...checkScans].find(scan => scan.source === id) ?? {source: id};
    for (const [key, values] of [["scans", scans], ["check_scans", checkScans]] as const) {
      const remaining = values.filter(scan => scan.source !== id);
      change(key, key === role ? [...remaining, prior] : remaining);
    }
  }
  const setRegion = (i: number, update: Partial<Region>) => change("exclusions", regions.map((r, n) => i === n ? { ...r, ...update } : r));
  return <>
    {freeform && <fieldset><legend>拟合范围与控制网</legend>
      <label>投影平面<select value={String(feature.plane)} onChange={e => change("plane", e.target.value)}>
        {["XY", "XZ", "YZ"].map(p => <option key={p}>{p}</option>)}</select></label>
      {(["u_range", "v_range", "control_counts"] as const).map(key => {
        const pair = feature[key] as [number, number];
        const labels = {u_range: ["U 起点 mm", "U 终点 mm"], v_range: ["V 起点 mm", "V 终点 mm"],
          control_counts: ["U 控制点数", "V 控制点数"]}[key];
        return <div className="feature-grid" key={key}>{pair.map((v,i) => <Scalar key={i} label={labels[i]} value={v}
          update={n => change(key, pair.map((old, j) => j === i ? n : old))}/>)}</div>;
      })}
    </fieldset>}
    {sources.map(source => {
      const id = source.id;
      const scan = [...scans, ...checkScans].find(item => item.source === id);
      const markers = scan?.landmarks ?? [];
      return <fieldset key={id}><legend>{freeform ? <label>{String(source.name ?? id)}
        <select aria-label={id + " 测站用途"} value={scans.some(s => s.source === id) ? "scans" : scan ? "check_scans" : ""}
          onChange={e => useStation(id, e.target.value)}><option value="">停用</option>
          <option value="scans">拟合</option><option value="check_scans">独立检测</option></select></label> : <label><input type="checkbox" checked={!!scan}
        onChange={event => change("scans", event.target.checked ? [...scans, { source: id }] : scans.filter(item => item.source !== id))} />
        {String(source.name ?? id)}</label>}</legend>
        {scan && <>
          <label>配准方式<select aria-label={id + " 配准方式"} value={markers.length ? "marks" : "pose"}
            onChange={event => patch(id, event.target.value === "marks"
              ? { translation: zero, rotation: zero, landmarks: Array.from({length:3}, () => ({ local: zero, reference: zero })) }
              : { landmarks: [] })}>
            <option value="pose">已知位姿</option><option value="marks">成对标志点</option></select></label>
          {markers.length ? <>{markers.map((mark, i) => <fieldset key={i}><legend>标志点 {i+1}</legend>
            {(["local", "reference"] as const).map(key => <Coordinates key={key} label={id + " " + (key === "local" ? "测站" : "工程") + (i+1)}
              value={mark[key]} update={v => patch(id, { landmarks: markers.map((m,n) => i === n ? {...m,[key]:v} : m) })}/>)}
            {markers.length > 3 && <button type="button" onClick={() => patch(id, { landmarks: markers.filter((_,n) => n !== i) })}>移除标志点 {i+1}</button>}
          </fieldset>)}<button type="button" disabled={markers.length >= 32}
            onClick={() => patch(id,{landmarks:[...markers,{local:zero,reference:zero}]})}>添加标志点</button></> :
          <><Coordinates label={id + " 平移 mm"} value={scan.translation ?? zero} update={v => patch(id,{translation:v})}/>
            <Coordinates label={id + " 转角 °"} value={scan.rotation ?? zero} update={v => patch(id,{rotation:v})}/></>}
        </>}
      </fieldset>;
    })}
    <Scalar label="拟合容差 mm" value={Number(feature.tolerance_mm)} update={v => change("tolerance_mm", v)}/>
    {!freeform && <label><input type="checkbox" checked={feature.neighbor_radius_mm != null} onChange={event =>
      change("neighbor_radius_mm", event.target.checked ? 2 : undefined)}/>清理孤立点</label>}
    {feature.neighbor_radius_mm != null && <Scalar label="邻域半径 mm" value={Number(feature.neighbor_radius_mm)} update={v => change("neighbor_radius_mm", v)}/>}
    {regions.map((region,i) => <fieldset key={i}><legend>排除区 {i+1}</legend>
      <Coordinates label={"排除中心 "+(i+1)} value={region.center} update={v => setRegion(i,{center:v})}/>
      <Scalar label={"排除半径 "+(i+1)+" mm"} value={region.radius} update={v => setRegion(i,{radius:v})}/>
      <button type="button" onClick={() => change("exclusions",regions.filter((_,n) => n!==i))}>移除排除区 {i+1}</button></fieldset>)}
    <button type="button" onClick={() => change("exclusions",[...regions,{center:zero,radius:1}])}>添加排除区</button>
    {report?.worst[0] && <button type="button" onClick={() => change("exclusions",
      [...regions,{center:report.worst[0].position_mm,radius:1}])}>在最大偏差处添加排除区</button>}
  </>;
}

const value = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 5});
export function ScanPatchInspection({report, locate}: {report: ScanPatchReport; locate: (point: Point3, label: string) => void}) {
  const witness = report.worst[0];
  return <section className="measurements" aria-label="独立测站偏差"><h2>独立测站偏差</h2>
    <p>{report.within_tolerance ? "检测点通过容差" : "检测点超出容差"} · 最大距离 {value.format(report.maximum_mm)} mm · 均方根 {value.format(report.rms_mm)} mm</p>
    <p>控制网 {report.control_counts.join(" × ")} · 拟合 {report.fit_count} 点 · 高度残差均方根 {value.format(report.fit_rms_height_mm)} mm</p>
    {report.check_scans.map(scan => <p key={scan.source}>{scan.source} · 已检测 {scan.checked} / 区间内 {scan.count - scan.outside} 点</p>)}
    {witness && <button onClick={() => locate(witness.position_mm, witness.source + " #" + witness.point_number + " · " + value.format(witness.signed_mm) + " mm")}>定位独立检测点</button>}
  </section>;
}
export function ScanInspection({report, locate}: {report: ScanSurfaceReport; locate: (point: Point3, label: string) => void}) {
  return <section className="measurements" aria-label="扫描拟合偏差"><h2>扫描拟合偏差</h2>
    <p>圆柱半径 {value.format(report.radius_mm)} mm · 轴向 {report.axis.map(v=>value.format(v)).join(" / ")}</p>
    <p>{report.within_tolerance ? "保留点通过容差" : "保留点超出容差"} · 最大偏差 {value.format(report.maximum_mm)} mm · 均方根 {value.format(report.rms_mm)} mm</p>
    <p>拟合 {report.fit_count} 点 · 独立核验 {report.holdout_count} 点 · 清理前最大偏差 {value.format(report.raw_maximum_mm)} mm</p>
    {report.scans.map(scan=><p key={scan.source}>{scan.source} · 原始 {scan.count} 点 · 排除 {scan.region_excluded} 点 · 孤立 {scan.isolated} 点 · 配准均方根 {value.format(scan.registration_rms_mm)} mm</p>)}
    {report.worst[0] && <button onClick={() => {
      const witness=report.worst[0]; locate(witness.position_mm,witness.source+" #"+witness.point_number+" · "+value.format(witness.signed_mm)+" mm");
    }}>定位最大偏差点</button>}
  </section>;
}
