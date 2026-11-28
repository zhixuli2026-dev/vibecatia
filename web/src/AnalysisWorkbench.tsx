import { useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import type { FacePick, FaceSelection, Point3, Revision, RevisionSummary } from "./api";
import type { AnalysisFace, AnalysisMeasurements, AnalysisRun, FieldDisplay, Load, Restraint, Side, StaticInput, SurfaceField } from "./analysis";
import { canSupplySolid, faceLabel } from "./model";
import { Viewport } from "./Viewport";
import { SheetFormingStudy } from "./SheetFormingStudy";
import { modeField, ShellResponse } from "./ShellResponse";
import type { ShellInput, ShellResult } from "./analysis";

const sides: Side[] = ["-X", "+X", "-Y", "+Y", "-Z", "+Z"];
const statusText = { queued: "排队中", running: "求解中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
const precise = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 6 });
const vector = (point: Point3) => point.map(value => precise.format(value)).join(" / ");
const initial: Omit<StaticInput, "part_revision"> = {
  body: "", mesh_size_mm: 5, material: { young_modulus_mpa: 210000, poisson_ratio: 0.3, density_kg_m3: 7850 },
  fixed: ["-X"], loads: [{ kind: "force", side: "+X", newtons: [0, 0, -20] }],
};
const waiting = (run: AnalysisRun) => run.status === "queued" || run.status === "running";
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
type PickTarget = { kind: "fixed" | "load" | "restraint" | "root" | "skin"; index: number };
const shellDefaults: Omit<ShellInput,"material"|"body"|"mesh_size_mm"|"part_revision"> = {
  kind:"shell_frequency",root:"-X",skin:"+Z",force_n:1,damping_ratio:.02,start_hz:2,end_hz:850,samples:160,modes:8,
};

function FaceSelect({ label, value, change, pick, disabled }: {
  label: string; value: AnalysisFace; change: (side: Side) => void; pick: () => void; disabled: boolean;
}) {
  return <div className="analysis-actions"><label>{label}<select aria-label={label} value={typeof value === "string" ? value : "selection"}
    onChange={event => { if (event.target.value !== "selection") change(event.target.value as Side); }}>
    {typeof value !== "string" && <option value="selection">{faceLabel(value)}</option>}
    {sides.map(side => <option key={side}>{side}</option>)}
  </select></label><button type="button" disabled={disabled} onClick={pick}>拾取{label}</button></div>;
}

function NumberField({ label, value, change, min, max, required = true }: {
  label: string; value: number | null; change: (value: number | null) => void; min?: number; max?: number; required?: boolean;
}) {
  return <label>{label}<input type="number" step="any" aria-label={label} value={value ?? ""}
    min={min} max={max} required={required}
    onChange={event => change(event.target.value === "" ? null : event.target.valueAsNumber)} /></label>;
}

export function AnalysisWorkbench({ token, projectId, currentRevision, revisions, enabled, editable = true }: {
  token: string; projectId: string; currentRevision: number; revisions: RevisionSummary[]; enabled: boolean; editable?: boolean;
}) {
  const api = useMemo(() => new Api(token), [token]);
  const base = "/projects/" + projectId;
  const endpoint = base + "/analysis-runs";
  const [name, setName] = useState("线弹性静力");
  const [sourceRevision, setSourceRevision] = useState(currentRevision);
  const selectedRevision = sourceRevision || currentRevision;
  const [inputs, setInputs] = useState(initial);
  const [studyKind,setStudyKind] = useState<"static"|"shell_frequency">("static");
  const [shell,setShell] = useState(shellDefaults);
  const [shellResult,setShellResult] = useState<{id:string;data:ShellResult}|null>(null);
  const [mode,setMode] = useState(1);
  const [source, setSource] = useState<Revision | null>(null);
  const [sourceMesh, setSourceMesh] = useState<ArrayBuffer | null>(null);
  const [runs, setRuns] = useState<AnalysisRun[]>([]);
  const [active, setActive] = useState("");
  const [output, setOutput] = useState<{ id: string; display: SurfaceField } | null>(null);
  const [quantity, setQuantity] = useState<FieldDisplay["quantity"]>("displacement");
  const [scale, setScale] = useState(1);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [target, setTarget] = useState<PickTarget | null>(null);
  const [selectedFace, setSelectedFace] = useState<FaceSelection | null>(null);
  const [showSource, setShowSource] = useState(false);
  const command = useRef<{ input: string; identifier: string } | null>(null);

  const run = runs.find(item => item.id === active);
  const runPending = runs.some(waiting);
  const runStatus = run?.status;
  const result = run?.measurements && !("kind" in run.measurements) ? run.measurements : null;
  const shellOutput = shellResult?.id === active ? shellResult.data : null;
  const isShell = studyKind === "shell_frequency";
  const bodies = source?.revision === selectedRevision ? source.document.outputs.filter(id =>
    source.document.features.some(feature => feature.id === id && canSupplySolid(feature))) : [];
  const body = bodies.includes(inputs.body) ? inputs.body : bodies[0] ?? "";
  const partMaterial = source?.revision === selectedRevision ? source.document.material : null;
  const restraints = inputs.restraints ?? [];
  const needsFaces = [...inputs.fixed, ...inputs.loads.map(item => item.side), ...restraints.map(item => item.face)]
    .some(face => typeof face !== "string" && face.source !== body);
  const hasSupports = !!inputs.fixed.length || restraints.some(item => item.displacement_mm.some(value => value !== null));
  const hasDrivingInput = !!inputs.loads.length || restraints.some(item => item.displacement_mm.some(value => value));
  const emptyRestraint = restraints.some(item => item.displacement_mm.every(value => value === null));
  const canPick = Boolean(body && sourceMesh && !working);
  const field = useMemo<FieldDisplay | null>(() => shellOutput ? modeField(shellOutput,mode) : output && output.id === active && result ? {
    data: output.display, quantity, scale,
    maximum: quantity === "stress" ? result.max_von_mises_mpa : result.max_displacement_mm,
  } : null, [output, active, quantity, scale, result, shellOutput, mode]);
  const invalidSetup = isShell ? shell.root === shell.skin || shell.start_hz>=shell.end_hz || !inputs.material.density_kg_m3 ||
    [shell.root,shell.skin].some(face=>typeof face!=="string" && face.source!==body)
    : needsFaces || !hasSupports || !hasDrivingInput || emptyRestraint;

  useEffect(() => {
    if (!selectedRevision) return;
    const abort = new AbortController();
    setSource(null);
    setSourceMesh(null);
    setTarget(null); setSelectedFace(null);
    const path = base + "/revisions/" + selectedRevision;
    void api.request(path, { signal: abort.signal }).then(response => response.json()).then((revision: Revision) => {
      if (!abort.signal.aborted) setSource(revision);
    }).catch(error => { if (!abort.signal.aborted) setError(message(error)); });
    void api.request(path + "/export/glb", { signal: abort.signal }).then(response => response.arrayBuffer()).then(mesh => {
      if (!abort.signal.aborted) setSourceMesh(mesh);
    }).catch(error => { if (!abort.signal.aborted) setError(message(error)); });
    return () => abort.abort();
  }, [api, base, selectedRevision]);

  useEffect(() => {
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      let continuePolling = runPending;
      try {
        const response = await api.request(endpoint, { signal: abort.signal });
        const updated = await response.json() as AnalysisRun[];
        if (abort.signal.aborted) return;
        setRuns(updated);
        setPollError("");
        continuePolling = updated.some(waiting);
        setActive(current => current || updated[0]?.id || "");
      } catch (error) {
        if (!abort.signal.aborted) setPollError(message(error));
      } finally {
        if (!abort.signal.aborted && continuePolling) timer = setTimeout(refresh, 1100);
      }
    }
    void refresh();
    return () => { abort.abort(); clearTimeout(timer); };
  }, [api, endpoint, runPending]);

  useEffect(() => {
    if (!active || runStatus !== "succeeded") return;
    const abort = new AbortController();
    const path = endpoint + "/" + active + "/result";
    void api.request(path, { signal: abort.signal }).then(response => response.json()).then(data => {
      if (abort.signal.aborted) return;
      if (data.measurements.kind === "shell_frequency") { setShellResult({id:active,data}); setMode(1); }
      else setOutput({ id: active, display: data.measurements.field });
    }).catch(error => { if (!abort.signal.aborted) setError(message(error)); });
    return () => abort.abort();
  }, [api, endpoint, active, runStatus]);

  async function request(operation: () => Promise<void>) {
    setError("");
    setWorking(true);
    try {
      await operation();
    } catch (error) {
      setError(message(error));
    } finally {
      setWorking(false);
    }
  }

  async function start(event: FormEvent) {
    event.preventDefault();
    if (!body || !enabled || !editable || working || invalidSetup) return;
    const definition = isShell ? {...shell,material:inputs.material,mesh_size_mm:inputs.mesh_size_mm} : inputs;
    const values = { name: name.trim(), analysis: { ...definition, body, part_revision: selectedRevision } };
    const input = JSON.stringify(values);
    if (command.current?.input !== input) command.current = { input, identifier: crypto.randomUUID() };
    const commandId = command.current.identifier;
    await request(async () => {
      const created = await api.json<AnalysisRun>(endpoint, { ...values, command_id: commandId });
      command.current = null;
      setRuns(current => [created, ...current.filter(item => item.id !== created.id)]);
      setActive(created.id);
      setTarget(null); setSelectedFace(null); setShowSource(false);
    });
  }

  function material<K extends keyof StaticInput["material"]>(key: K, value: StaticInput["material"][K]) {
    setInputs(current => ({ ...current, material: { ...current.material, [key]: value } }));
  }

  function changeLoad(index: number, value: Load) {
    setInputs(current => ({ ...current, loads: current.loads.map((load, position) => position === index ? value : load) }));
  }

  function changeRestraint(index: number, value: Restraint) {
    setInputs(current => ({ ...current, restraints: (current.restraints ?? []).map((item, position) => position === index ? value : item) }));
  }

  function beginPick(kind: PickTarget["kind"], index: number) {
    setTarget({ kind, index }); setShowSource(true); setSelectedFace(null); setError("");
  }

  function pickFace(hit: FacePick) {
    if (!target || !body || working) return;
    const picking = target;
    void request(async () => {
      const face = await api.json<FaceSelection>(base + `/revisions/${selectedRevision}/selection/face`, {
        point: hit.point, normal: hit.normal, source: hit.source,
      });
      if (face.reference.source !== body) throw new Error(`请选择分析实体 ${body} 自身的平面。`);
      if (picking.kind==="root" || picking.kind==="skin") {
        setShell(previous=>({...previous,[picking.kind]:face.reference}));
        setSelectedFace(face); setTarget(null); return;
      }
      setInputs(previous => {
        const change = <T,>(items: T[], update: (item: T) => T) => items.map((item, index) => index === picking.index ? update(item) : item);
        if (picking.kind === "fixed") return { ...previous, fixed: change(previous.fixed, () => face.reference) };
        if (picking.kind === "load") return { ...previous, loads: change(previous.loads, item => ({ ...item, side: face.reference })) };
        return { ...previous, restraints: change(previous.restraints ?? [], item => ({ ...item, face: face.reference })) };
      });
      setSelectedFace(face); setTarget(null);
    });
  }

  return <div className="assembly-workbench">
    <aside className="assembly-explorer">
      <h2>分析运行历史</h2>
      {pollError && <p role="alert">{pollError}</p>}
      {runs.length ? <ul className="feature-list">
        {runs.map(item => <li key={item.id}><button aria-pressed={item.id === active} onClick={() => {
          setActive(item.id); setError(""); setTarget(null); setShowSource(false);
        }}>
          <span>{item.name}</span><small>修订 {item.analysis.part_revision} · {statusText[item.status]}</small>
        </button></li>)}
      </ul> : <p className="saved-state">尚无分析运行</p>}
    </aside>
    <section className="assembly-sheet" aria-label={isShell?"壳模态与扫频工作台":"静力分析工作台"}>
      {error && <p role="alert" className="error">{error}</p>}
      {!enabled && <p className="saved-state">后台任务服务启用后可运行结构分析。</p>}
      {!currentRevision ? <div className="empty"><h1>线弹性静力分析</h1><p>先在零件工作区保存一个实体修订。</p></div> :
        <div className="view-layout">
          <div className="analysis-view">
            <Viewport key={selectedRevision} mesh={run && !showSource ? null : sourceMesh} field={showSource ? null : field} label="结构分析三维视口"
              selection={showSource ? selectedFace : null} pick={target && !working ? pickFace : undefined}
              pickHint="点击当前分析实体上要使用的平面。" />
            {showSource && run && <button type="button" onClick={() => { setTarget(null); setShowSource(false); }}>返回运行视图</button>}
            {field && !showSource && <div className="analysis-legend" aria-label="云图图例">
              <span>0</span><i /><span>{precise.format(field.maximum)} {shellOutput ? "归一化振型幅值" : field.quantity === "stress" ? "MPa" : "mm"}</span>
            </div>}
            {run && <section className="measurements analysis-results" aria-label="分析结果">
              <div className="section-head">
                <h2>{run.name}</h2><span role="status">{statusText[run.status]} · 源修订 {run.analysis.part_revision}</span>
              </div>
              {run.analysis.part_revision < currentRevision && <p>零件现为修订 {currentRevision}。本结果来自修订 {run.analysis.part_revision}。</p>}
              {run.error && <p role="alert">{run.error}</p>}
              <div className="analysis-actions">
                {editable && waiting(run) && <button type="button" disabled={working} onClick={() => void request(async () => {
                  const updated = await api.json<AnalysisRun>(endpoint + "/" + run.id + "/cancel", {});
                  setRuns(current => current.map(item => item.id === updated.id ? updated : item));
                })}>取消求解</button>}
                {editable && <button type="button" onClick={() => {
                  const value=run.analysis;
                  setName(run.name); setSourceRevision(value.part_revision);
                  if ("kind" in value) {
                    const {body,part_revision,mesh_size_mm,material,...settings}=value;
                    setStudyKind("shell_frequency");setShell(settings);
                    setInputs(previous=>({...previous,body,mesh_size_mm,material}));
                  } else {setStudyKind("static");setInputs(value);}
                  setTarget(null); setSelectedFace(null);
                }}>采用本次输入</button>}
                {run.measurements && <button type="button" disabled={working} onClick={() => void request(() =>
                  api.download(endpoint + "/" + run.id + "/result", ("kind" in run.analysis ? "shell-r" : "static-r") + run.analysis.part_revision + ".json")
                )}>下载分析结果</button>}
              </div>
              {shellOutput && <ShellResponse key={run.id} result={shellOutput} mode={mode} select={setMode}/>}
              {result && <><div className="analysis-actions">
                <label>云图<select aria-label="云图" value={quantity} onChange={event => setQuantity(event.target.value as FieldDisplay["quantity"])}>
                  <option value="displacement">位移幅值</option><option value="stress">等效应力（表面平均）</option>
                </select></label>
                <NumberField label="变形倍率" value={scale} min={0} max={10000} change={value => setScale(value ?? 0)} />
              </div><ResultSummary result={result} /></>}
            </section>}
          </div>
          <aside className="inspector">
            <SheetFormingStudy api={api} project={projectId} revision={selectedRevision} body={body}
              enabled={enabled} editable={editable} />
            {editable ? <form className="analysis-form" onSubmit={start}>
              <h2>分析输入</h2>
              <label>分析类型<select aria-label="分析类型" value={studyKind} onChange={event=>{
                const kind=event.target.value as typeof studyKind;
                setStudyKind(kind);setTarget(null);setSelectedFace(null);
                if(name==="线弹性静力" || name==="薄梁壳模态与扫频") setName(kind==="static"?"线弹性静力":"薄梁壳模态与扫频");
              }}><option value="static">线弹性静力</option><option value="shell_frequency">薄梁壳模态与扫频</option></select></label>
              <label>分析名称<input aria-label="分析名称" value={name} required maxLength={120}
                onChange={event => setName(event.target.value)} /></label>
              <label>源零件修订<select aria-label="源零件修订" value={selectedRevision}
                onChange={event => setSourceRevision(Number(event.target.value))}>
                {revisions.map(item => <option key={item.revision} value={item.revision}>修订 {item.revision}</option>)}
              </select></label>
              <label>分析实体<select aria-label="分析实体" required value={body}
                onChange={event => {
                  setTarget(null); setSelectedFace(null);
                  setInputs(current => ({ ...current, body: event.target.value }));
                }}>
                {bodies.length ? bodies.map(id => <option key={id}>{id}</option>) : <option value="">选择含实体的修订</option>}
              </select></label>
              <fieldset><legend>材料和网格</legend>
                {partMaterial && <button type="button" onClick={() => setInputs(current => ({ ...current, material: {
                  density_kg_m3: partMaterial.density_kg_m3,
                  young_modulus_mpa: partMaterial.young_modulus_mpa ?? current.material.young_modulus_mpa,
                  poisson_ratio: partMaterial.poisson_ratio ?? current.material.poisson_ratio,
                } }))}>{partMaterial.young_modulus_mpa != null ? "采用零件材料" : "采用零件密度"} · {partMaterial.name}</button>}
                <NumberField label="弹性模量 MPa" value={inputs.material.young_modulus_mpa} min={0.00001}
                  max={1e7} change={value => material("young_modulus_mpa", value ?? 0)} />
                <NumberField label="泊松比" value={inputs.material.poisson_ratio} min={-0.999} max={0.498999}
                  change={value => material("poisson_ratio", value ?? 0)} />
                <NumberField label="密度 kg/m³" value={inputs.material.density_kg_m3} min={0.00001}
                  max={100000} required={false} change={value => material("density_kg_m3", value)} />
                <NumberField label="网格尺寸 mm" value={inputs.mesh_size_mm} min={0.01} max={10000}
                  change={value => setInputs(current => ({ ...current, mesh_size_mm: value ?? 0 }))} />
              </fieldset>
              {isShell ? <fieldset disabled={working}><legend>薄梁边界与谐响应</legend>
                {(["root","skin"] as const).map(key=><FaceSelect key={key} label={key==="root"?"壳固定端面":"壳板面"}
                  value={shell[key]} disabled={!canPick} pick={()=>beginPick(key,0)} change={v=>setShell({...shell,[key]:v})}/>)}
                {([["damping_ratio","模态阻尼比",.000001,.3],["force_n","端面法向合力 N",.000001,1e6],
                  ["start_hz","起始频率 Hz",.000001,1e7],["end_hz","终止频率 Hz",.000001,1e7],
                  ["samples","扫频采样数",8,1000],["modes","保留模态数",4,24]] as const).map(([key,title,min,max])=>
                    <NumberField key={key} label={title} min={min} max={max} value={shell[key]}
                      change={v=>setShell({...shell,[key]:v??0})}/>)}
              </fieldset> : <><fieldset disabled={working}><legend>固定面</legend>
                {inputs.fixed.map((side, index) => <div key={index} className="analysis-actions">
                  <FaceSelect label={`固定面 ${index + 1}`} value={side} disabled={!canPick} pick={() => beginPick("fixed", index)}
                    change={value => setInputs(current => ({ ...current, fixed: current.fixed.map((entry, position) => position === index ? value : entry) }))} />
                  <button type="button" aria-label={`移除固定面 ${index + 1}`} onClick={() => {
                    setTarget(null); setInputs(current => ({ ...current, fixed: current.fixed.filter((_, position) => position !== index) }));
                  }}>移除</button>
                </div>)}
                {inputs.fixed.length < 12 && <button type="button" onClick={() => setInputs(current => ({
                  ...current, fixed: [...current.fixed, sides.find(side => !current.fixed.includes(side)) ?? "-X"],
                }))}>增加固定面</button>}
              </fieldset>
              <fieldset disabled={working}><legend>方向位移约束</legend>
                {restraints.map((item, index) => <div className="analysis-load" key={index}>
                  <FaceSelect label={`位移面 ${index + 1}`} value={item.face} disabled={!canPick} pick={() => beginPick("restraint", index)}
                    change={face => changeRestraint(index, { ...item, face })} />
                  {(["X", "Y", "Z"] as const).map((axis, position) => <NumberField key={axis} label={`约束 ${index + 1} 位移 ${axis} mm`}
                    value={item.displacement_mm[position]} min={-100000} max={100000} required={false} change={value => {
                      const displacement_mm: Restraint["displacement_mm"] = [...item.displacement_mm];
                      displacement_mm[position] = value; changeRestraint(index, { ...item, displacement_mm });
                    }} />)}
                  <button type="button" aria-label={`移除位移约束 ${index + 1}`} onClick={() => {
                    setTarget(null); setInputs(current => ({ ...current, restraints: (current.restraints ?? []).filter((_, position) => position !== index) }));
                  }}>移除</button>
                </div>)}
                {restraints.length > 0 && <small>留空的方向保持自由。</small>}
                {restraints.length < 18 && <button type="button" onClick={() => setInputs(current => ({ ...current,
                  restraints: [...(current.restraints ?? []), { face: "+X", displacement_mm: [0, null, null] }],
                }))}>增加位移约束</button>}
              </fieldset>
              <fieldset disabled={working}><legend>载荷</legend>
                {inputs.loads.map((load, index) => <div key={index} className="analysis-load">
                  <FaceSelect label={`载荷面 ${index + 1}`} value={load.side} disabled={!canPick} pick={() => beginPick("load", index)}
                    change={side => changeLoad(index, { ...load, side })} />
                  <label>载荷类型<select aria-label={`载荷类型 ${index + 1}`} value={load.kind} onChange={event => changeLoad(index,
                    event.target.value === "force" ? { kind: "force", side: load.side, newtons: [0, 0, -20] } :
                      { kind: "pressure", side: load.side, mpa: 1 })}>
                    <option value="force">总力</option><option value="pressure">法向压力</option>
                  </select></label>
                  {load.kind === "force" ? (["X", "Y", "Z"] as const).map((axis, position) => <NumberField key={axis}
                    label={`载荷 ${index + 1} 力 ${axis} N`} value={load.newtons[position]} min={-1e9} max={1e9} change={value => {
                      const force: Point3 = [...load.newtons]; force[position] = value ?? 0; changeLoad(index, { ...load, newtons: force });
                    }} />) : <NumberField label={`载荷 ${index + 1} 压力 MPa`} value={load.mpa}
                    min={0.000001} max={1e5} change={value => changeLoad(index, { ...load, mpa: value ?? 0 })} />}
                  <button type="button" aria-label={`移除载荷 ${index + 1}`} onClick={() => {
                    setTarget(null); setInputs(current => ({ ...current, loads: current.loads.filter((_, position) => position !== index) }));
                  }}>移除</button>
                </div>)}
                {inputs.loads.length < 12 && <button type="button" onClick={() => setInputs(current => ({
                  ...current, loads: [...current.loads, { kind: "force", side: "+X", newtons: [0, 0, -20] }],
                }))}>增加载荷</button>}
              </fieldset>
              {needsFaces && <p role="status">请为所选实体重新指定分析面。</p>}
              {emptyRestraint && <p role="status">每项位移约束至少填写一个方向。</p>}
              </>}
              <button className="primary" type="submit" disabled={working || !enabled || !body || invalidSetup}>
                {isShell?"运行壳模态与扫频":"运行静力分析"}</button>
            </form> : <p>选择已有求解运行查看结果。</p>}
          </aside>
        </div>}
    </section>
  </div>;
}

function ResultSummary({ result }: { result: AnalysisMeasurements }) {
  return <dl>
    <div><dt>最大位移</dt><dd>{precise.format(result.max_displacement_mm)} mm</dd></div>
    <div><dt>最大位移坐标</dt><dd>{vector(result.peak_displacement_position_mm)} mm</dd></div>
    <div><dt>最大等效应力</dt><dd>{precise.format(result.max_von_mises_mpa)} MPa</dd></div>
    <div><dt>节点 / 四面体</dt><dd>{result.nodes} / {result.elements}</dd></div>
    <div><dt>固定节点</dt><dd>{result.fixed_nodes}</dd></div>
    {result.constrained_dofs !== undefined && <div><dt>受约束自由度</dt><dd>{result.constrained_dofs}</dd></div>}
    <div><dt>施加合力 X / Y / Z</dt><dd>{vector(result.applied_force_n)} N</dd></div>
    <div><dt>体积</dt><dd>{precise.format(result.volume_mm3)} mm³</dd></div>
    <div><dt>质心 X / Y / Z</dt><dd>{vector(result.center_mm)} mm</dd></div>
    {result.mass_kg !== null && <div><dt>质量</dt><dd>{precise.format(result.mass_kg)} kg</dd></div>}
  </dl>;
}
