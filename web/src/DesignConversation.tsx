import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { OpeningList, type Opening } from "./SurfaceOpenings";
import { TrialTable } from "./DesignExperiments";
import { MoldEquipmentReport } from "./MoldEquipmentReport";
import { PlyPlacement } from "./PlyPlacement";
import { Formboard, type BoardReport } from "./HarnessFormboard";
import type { FormEvent } from "react";
import type { ExportJob, FacePick, Measurements, Point3, Project, Revision } from "./api";
import { Api, developedPatterns, StaleRevisionError, ComposerConflictError } from "./api";
import { surfaceTypeName } from "./model";
import { ContactResult } from "./ContactStudy";
import type { ContactSummary } from "./ContactStudy";
import { SheetPreview } from "./DrawingWorkbench";
import { mergePin, pinKey, PinSummary, ReferenceComposer, requestPin } from "./ConversationReferences";
import type { DimensionPick, DocumentPin, DraftPin, ReferencePick, RepairReport, RepairSource } from "./ConversationReferences";
import { ReferenceRepair } from "./ReferenceRepair";
import { ConversationDraft, type ComposerContent } from "./ConversationDraft";
import { DraftComparison } from "./DraftComparison";
import type { Sheet } from "./drawingDocument";
import { geometryMeasurementNames, measurementUnits } from "./GeometryMeasurements";
import { MachiningVerification } from "./MachiningPanel";
import { mechanismLabels } from "./MechanismClosure";
import type { MechanismReport } from "./MechanismClosure";
import { ServicePathReport, type ServiceReport } from "./ServicePathPanel";
import { Viewport } from "./Viewport";
import { ShellRunCard } from "./ShellResponse";

const endpoint = "/design/threads";
const activeThread = "vibecatia-design-thread";
const pending = (turn: Turn) => turn.state === "queued" || turn.state === "running";
const formatNumber = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
const selectionLabels = { feature: "特征", component: "组件", face: "面", edge: "边", vertex: "顶点", cage_edge: "控制棱" };

type ObjectSelection = { kind: "feature" | "component"; source: string; path?: string[] };
type Selection = ObjectSelection | {kind:"cage_edge"; source:string; vertices:[number,number]} | ({ kind: "face" | "edge" | "vertex" } & FacePick);
export type PartHandoff = { projectId: string; revision: number; selections: Selection[] };
function asSelection(pick:ReferencePick):Selection{
  if(pick.kind==="cage_edge")return pick;
  if(pick.kind==="feature" || pick.kind==="component")return {kind:pick.kind,source:pick.source!,path:pick.path};
  if(pick.kind==="dimension")throw new Error("图纸标注需要在图纸视图恢复。");
  return {kind:pick.kind as "face"|"edge"|"vertex",source:pick.source,point:pick.point!,normal:pick.normal??[0,0,1],tolerance:pick.tolerance??1};
}
function compactPin(pin:DraftPin):DraftPin{
  return {id:pin.id,kind:pin.kind,name:pin.name,revision:pin.revision,picks:pin.picks};
}
type RecordedSelection = { kind: Selection["kind"]; source?: string; path?: string[]; name?: string; names?: string[]; vertices?:[number,number];
  reference?: { source: string; side?: string }; surface?: { type: string }; point_mm?: Point3; coordinates?: Point3 };
type Check = {
  first: string; second: string | null; status: "g0" | "g1" | "g2" | "g3" | "disconnected"; minimum_boundary_distance_mm: number | null;
  maximum_normal_angle_deg: number | null; maximum_curvature_difference_per_mm?: number | null;
  maximum_curvature_gradient_difference_per_mm2?: number | null;
  boundaries: { points: Point3[] }[]; open_boundaries?: { points: Point3[] }[]; openings?: Opening[];
};
type Proximity = { status: "interference" | "contact" | "clearance"; gap_mm: number; overlap_mm3: number };
type OpeningCount = {source:string; loops:number; free_edges:number; branches:number};
type OpeningComparison = {from_revision:number; to_revision:number; items:{before:OpeningCount; after:OpeningCount; delta:number}[]};
type Measured = Measurements & {
  opening_comparison?:OpeningComparison;
  service_paths?:Record<string,ServiceReport>;
  surface_checks?: Check[]; instance_count?: number; constraints?: { degrees_of_freedom: number };
  harness_circuits?:Record<string,{formboard?:BoardReport}>;
  bom?: { name: string; quantity: number; project_id: string; revision: number }[]; proximity?: Proximity;
  motion?: { axis: string; unit: "deg" | "mm"; moving_path: string[]; obstacle_path: string[];
    request?: object; samples: (Proximity & { position: number; points: Point3[] })[] };
  mechanism?: MechanismReport & { request: { first: string; second: string } };
  contact?: ContactSummary;
};
export type DesignDestination = { kind: "part" | "assembly" | "drawing"; id: string; name: string };
export type AssemblyHandoff = { projectId: string; destination: DesignDestination & { kind: "assembly" }; revision: number; path?: string; components?:string[] };
type Candidate = { id: string; label: string; measurements: Measured; destination?: DesignDestination };
type Result = {
  message: string; action?: "change" | "inspect" | "clarify" | "compare" | "deliver" | "release" | "analyze"; base_revision?: number;
  analysis_run?:string;
  diagnostic?: string | { feature?: string; message?: string }; measurements?: Measured; formats?: string[];
  candidates?: Candidate[]; group?: string;
  commit?: { revision?: number; candidate: string; destination?: DesignDestination;
    documents?: { destination: DesignDestination; revision: number }[] };
  destination?: DesignDestination;
  release?: { assembly_revision: number; revision: number };
  basis?: { source: "user" | "assumption" | "unresolved"; detail: string }[];
  standard_sources?: { id: string; name: string; revision: number }[];
};
type Turn = {
  id: string; prompt: string; state: "queued" | "running" | "ready" | "failed" | "cancelled" | "superseded";
  context: { part?: { project_id: string; revision: number; selections: RecordedSelection[]; picks?:ReferencePick[] };
    assembly?: { id: string; revision: number; selections: RecordedSelection[]; picks?:ReferencePick[] }; references?: DocumentPin[];
    edit_target?: Pick<DesignDestination, "kind" | "id">; save_when_valid?: boolean };
  result?: Result;
};
type ThreadInfo = { id: string; title: string; project_id: string | null; has_draft?:boolean; draft_excerpt?:string };
type Attachment = { id: string; part_id: string; revision: number; asset_id: string; name: string; format: "step" | "iges" | "dxf" | "xyz" };
type Thread = ThreadInfo & { turns: Turn[]; attachments?: Attachment[] };
type SelectionMark = {id:string;position:Point3;text:string};
function savedMarks(items:{kind:string;point_mm?:Point3;coordinates?:Point3}[]):SelectionMark[]{
  return items.flatMap((item,index)=>{
    const point=item.point_mm??item.coordinates;
    const title=selectionLabels[item.kind as Selection["kind"]];
    return point && title ? [{id:String(index+1),position:point,text:title+" "+(index+1)}] : [];
  });
}
type View = { headNumber?:number; referenceMarks?:SelectionMark[]; bytes?: ArrayBuffer; sheet?: Sheet; revision?: Revision; caption: string; proposal?: string;
  destination?: DesignDestination; savedNumber?: number; componentNames?: Record<string, string>; inspectionPreview?: boolean;
  occurrences?: { path: string[]; names: string[] }[]; referenceHighlights?: string[] };
type ReferenceView = { number: number; marks: SelectionMark[]; highlights: string[]; dimensions?: DimensionPick[] };
const states = { queued: "已排队", running: "正在规划设计", ready: "已完成", failed: "无法完成",
  cancelled: "已取消", superseded: "已由更新的要求接替" };
const continuity = { g0: "G0 位置连续", g1: "G1 切向连续", g2: "G2 曲率连续", g3: "G3 曲率变化率连续", disconnected: "未找到匹配接缝" };
const basisLabels = { user: "已给定", assumption: "采用假设", unresolved: "待核对" };
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const proximity = (value: Proximity) => value.status === "interference"
  ? "干涉 " + formatNumber.format(value.overlap_mm3) + " mm³"
  : value.status === "contact" ? "接触" : "间隙 " + formatNumber.format(value.gap_mm) + " mm";

function marker(point: Point3): Point3[][] {
  const [x, y, z] = point;
  return [[[x - 2, y, z], [x + 2, y, z]], [[x, y - 2, z], [x, y + 2, z]], [[x, y, z - 2], [x, y, z + 2]]];
}

function DeliveryFile({ api, path, revision, format, active }: { api: Api; path: string; revision: number; format: string; active: boolean }) {
  const [job, setJob] = useState<ExportJob | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const downloadWhenReady = useRef(false);
  const filename = `revision-${revision}.${format}`;
  const producing = job?.status === "queued" || job?.status === "running";
  const retry = job?.status === "failed" || job?.status === "cancelled";

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function track() {
      try {
        const response = await api.request(path, { signal: controller.signal });
        const current = await response.json() as ExportJob | null;
        if (controller.signal.aborted) return;
        setJob(current);
        if (current?.status === "queued" || current?.status === "running") timer = setTimeout(() => void track(), 700);
        else if (current?.status === "succeeded" && downloadWhenReady.current) {
          downloadWhenReady.current = false;
          await api.download(path + "/file", filename);
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(message(failure));
      }
    }
    void track();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, path, filename, active, refresh]);

  async function start() {
    setBusy(true);
    setError("");
    try {
      if (job?.status === "succeeded") await api.download(path + "/file", filename);
      else {
        downloadWhenReady.current = true;
        setJob(await api.json<ExportJob>(path, retry ? { retry_from: job?.id } : {}));
        setRefresh(value => value + 1);
      }
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }

  return <div className="conversation-actions">
    <button type="button" disabled={busy || producing} onClick={() => void start()}>
      {(retry ? "重试 " : "下载 ") + format.toUpperCase()}
    </button>
    {producing && <>
      <small role="status">{job?.status === "queued" ? "文件排队中" : "正在生成文件"}</small>
      <button type="button" onClick={() => {
        downloadWhenReady.current = false;
        void api.json<ExportJob>(path + "/cancel", {}).then(setJob).catch(failure => setError(message(failure)));
      }}>取消导出</button>
    </>}
    {(error || job?.error) && <p className="error" role="alert">{error || job?.error}</p>}
  </div>;
}

function OpeningComparisonTable({comparison, busy, revisit}:{
  comparison:OpeningComparison; busy:boolean; revisit:(revision:number, source:string)=>void;
}) {
  const rows = comparison.items.flatMap(({before, after}) => [
    {revision:comparison.from_revision, count:before, side:"before"},
    {revision:comparison.to_revision, count:after, side:"after"},
  ]);
  return <section className="conversation-measurements" aria-label="开口修订对比">
    <table><caption>开口修订对比</caption><thead><tr><th>修订与片体</th><th>闭环</th><th>开边</th><th>分支边组</th></tr></thead>
      <tbody>{rows.map(({revision,count,side})=><tr key={side+count.source}>
        <th scope="row"><button type="button" disabled={busy} onClick={()=>revisit(revision,count.source)}>
          修订 {revision} · {count.source}</button></th>
        <td>{count.loops}</td><td>{count.free_edges}</td><td>{count.branches}</td>
      </tr>)}</tbody>
    </table>
  </section>;
}

function Quantities({ value, locateMotion, locateMechanism }: {
  value: Measured; locateMotion?: (index: number) => void; locateMechanism?: () => void;
}) {
  const mechanism = value.mechanism;
  const witness = mechanism?.collision ?? mechanism?.minimum_sample;
  return <>
  {value.size && <dl className="conversation-measurements">
    <div><dt>外形</dt><dd>{value.size.map(item => formatNumber.format(item)).join(" × ")} mm</dd></div>
    {value.solid_count > 0 && <div><dt>体积</dt><dd>{formatNumber.format(value.volume)} mm³</dd></div>}
    {!!value.surface_area && <div><dt>曲面面积</dt><dd>{formatNumber.format(value.surface_area)} mm²</dd></div>}
    {!!value.curve_length && <div><dt>曲线长度</dt><dd>{formatNumber.format(value.curve_length)} mm</dd></div>}
    {value.instance_count !== undefined && <div><dt>叶实例</dt><dd>{value.instance_count}</dd></div>}
    {value.constraints && <div><dt>自由度</dt><dd>{value.constraints.degrees_of_freedom}</dd></div>}
    {value.geometric_checks?.map((item, index) => <div key={index}>
      <dt>{geometryMeasurementNames[item.kind]}</dt><dd>{formatNumber.format(item.value)} {measurementUnits[item.unit]}</dd>
    </div>)}
  </dl>}
  {!!value.bom?.length && <details><summary>装配明细</summary><dl>
    {value.bom.map(row => <div key={row.project_id + "/" + row.revision}><dt>{row.name}</dt><dd>{row.quantity}</dd></div>)}
  </dl></details>}
  {value.proximity && <p>{proximity(value.proximity)}</p>}
  {Object.entries(value.molds ?? {}).map(([id,mold])=>mold.equipment && <MoldEquipmentReport key={id} report={mold.equipment}/>)}
  {Object.entries(value.laminates ?? {}).map(([id,laminate])=>laminate.placement && <PlyPlacement key={id} report={laminate.placement}/>)}
  {Object.entries(value.service_paths ?? {}).map(([id,report])=><ServicePathReport key={id} report={report}/>)}
  {Object.entries(value.harness_circuits ?? {}).map(([id,circuit])=>circuit.formboard && <Formboard key={id} board={circuit.formboard}/>)}
  {Object.entries(value.experiments ?? {}).map(([id,report])=><TrialTable key={id} report={report}/>)}
  {value.motion && <section className="conversation-measurements" aria-label="装配行程测量">
    <h2>{value.motion.moving_path.join(" / ")} 与 {value.motion.obstacle_path.join(" / ")}</h2>
    <dl>{value.motion.samples.map((sample, index) => <div key={sample.position}>
      <dt>{value.motion!.axis} {formatNumber.format(sample.position)} {value.motion!.unit === "deg" ? "°" : "mm"}</dt>
      <dd>{proximity(sample)} {locateMotion && <button type="button" onClick={() => locateMotion(index)}
        aria-label={`定位 ${value.motion!.axis} ${formatNumber.format(sample.position)} ${value.motion!.unit === "deg" ? "°" : "mm"}`}>定位</button>}</dd>
    </div>)}</dl>
  </section>}
  {mechanism && witness && <section className="conversation-measurements" aria-label="机构行程测量">
    <h2>{mechanism.request.first} 与 {mechanism.request.second}</h2>
    <p>{mechanismLabels[mechanism.status]} · {mechanism.evaluated_poses} 个实测位姿</p>
    {mechanism.method==="transmission" && <dl>{Object.entries(mechanism.samples?.at(-1)?.joint_values ?? {}).map(([id,v])=>
      <div key={id}><dt>{id} 终位</dt><dd>{formatNumber.format(v)} {mechanism.joint_units?.[id]==="deg"?"°":"mm"}</dd></div>)}</dl>}
    <p>{formatNumber.format(witness.time * 100)}% 行程 · {proximity(witness)}</p>
    {!!mechanism.unresolved.length && <p>仍有未判定的行程区间。</p>}
    {locateMechanism && <button type="button" onClick={locateMechanism}>定位机构测量位姿</button>}
  </section>}
  </>;
}

function documentPath(project: string, destination?: DesignDestination) {
  if (!destination || destination.kind === "part") return "/projects/" + (destination?.id ?? project);
  return "/projects/" + project + (destination.kind === "drawing" ? "/drawings/" : "/assemblies/") + destination.id;
}

export function DesignConversation({ api, active, project, workbenchRevision, handoff, assemblyHandoff, openDocument }: {
  api: Api; active: boolean; project: Project | null; workbenchRevision: number; handoff?: PartHandoff; assemblyHandoff?: AssemblyHandoff;
  openDocument: (projectId: string, destination?: DesignDestination) => void;
}) {
  const [id, setId] = useState(() => sessionStorage.getItem(activeThread));
  const [thread, setThread] = useState<Thread | null>(null);
  const [draftSession,setDraftSession] = useState(()=>new ConversationDraft(api,id??crypto.randomUUID(),!!id,null));
  const [composerReady,setComposerReady] = useState(draftSession.initialized);
  const [draftBoot,setDraftBoot] = useState(0);
  const [,renderDraft] = useState(0);
  const activeDraft=useRef(draftSession);
  const restoringPick=useRef<{pin:DraftPin;page:number}|null>(null);
  const suppressDraft=useRef(false);
  const lastCapture=useRef("");
  const [recent, setRecent] = useState<ThreadInfo[]>([]);
  const [prompt, setPrompt] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [viewBusy, setViewBusy] = useState(false);
  const [view, setView] = useState<View | null>(null);
  const [guides, setGuides] = useState<Point3[][]>([]);
  const [picks, setPicks] = useState<Selection[]>([]);
  const [pins, setPins] = useState<DocumentPin[]>([]);
  const [editTarget, setEditTarget] = useState("");
  const [repair, setRepair] = useState<{source:RepairSource; report:RepairReport; index:number|null}|null>(null);
  const [staleDraft, setStaleDraft] = useState<DraftPin|null>(null);
  const [dimensions, setDimensions] = useState<DimensionPick[]>([]);
  const [sheetPage, setSheetPage] = useState(1);
  const [pickMode, setPickMode] = useState<Selection["kind"] | null>(null);
  const [saveWhenValid, setSaveWhenValid] = useState(false);
  const [chosenFocus, setChosenFocus] = useState<{ destination: DesignDestination; turnId?: string; revision?: number }>();
  const attachmentInput = useRef<HTMLInputElement>(null);
  const sampleCommand = useRef<string | null>(null);
  const uploadCommand = useRef<{ signature: string; threadId: string; attachmentId: string } | null>(null);
  const submission = useRef<{ signature: string; threadId: string; turnId: string } | null>(null);
  const viewGeneration = useRef(0);
  const pickSequence = useRef(0);
  const pickQueue = useRef(Promise.resolve());
  const [pendingPicks,setPendingPicks] = useState(0);
  function discardPendingPicks(){
    ++pickSequence.current;
    pickQueue.current = Promise.resolve();
    setPendingPicks(0);
  }
  const activeId = useRef(id);
  const update = useRef(0);
  const list = useRef<HTMLOListElement>(null);
  const seenProposal = useRef<string | null>(null);
  const appliedHandoff = useRef<PartHandoff | undefined>(undefined);
  const appliedAssembly = useRef<AssemblyHandoff | undefined>(undefined);
  const appliedOccurrence = useRef<AssemblyHandoff | undefined>(undefined);
  const current = thread?.id === id ? thread : null;
  const projectId = current ? current.project_id : !id ? project?.parent_project_id ?? project?.id ?? null : null;
  const latestTurn = current?.turns.at(-1);
  const lastDestination = current?.turns.findLast(turn => !!turn.result?.destination)?.result?.destination;
  const physicalPart = project && (project.parent_project_id ?? project.id) === projectId ? project : null;
  const chosen = chosenFocus && (!latestTurn?.result?.destination || chosenFocus.turnId === latestTurn.id)
    ? chosenFocus.destination : undefined;
  const focusId = chosen?.id ?? lastDestination?.id ?? physicalPart?.id;
  const focusKind = chosen?.kind ?? lastDestination?.kind ?? "part";
  const focusName = chosen?.name ?? lastDestination?.name ?? physicalPart?.name;
  const focusRevision = chosen && chosenFocus?.revision;
  const savedInThread = (current?.turns ?? []).reduce((saved, turn) => {
    const commit = turn.result?.commit;
    if (!commit) return saved;
    const destination = commit.destination ?? turn.result?.destination;
    const standalone = destination?.id === focusId && destination?.kind === focusKind ? commit.revision : undefined;
    const grouped = commit.documents?.find(item => item.destination.id === focusId && item.destination.kind === focusKind);
    return Math.max(saved, standalone ?? 0, grouped?.revision ?? 0);
  }, 0);
  const currentWorkbench = physicalPart && physicalPart.id === focusId && focusKind === "part" ? workbenchRevision : 0;
  const latestKnownRevision = Math.max(currentWorkbench, savedInThread);
  const needsSavedView = !focusRevision && !view?.inspectionPreview && !view?.proposal &&
    latestKnownRevision > (view?.destination?.id === focusId ? view?.savedNumber ?? 0 : 0);
  const pendingAssembly = active && assemblyHandoff && projectId === assemblyHandoff.projectId &&
    (appliedAssembly.current !== assemblyHandoff || ((assemblyHandoff.path || assemblyHandoff.components?.length) &&
      appliedOccurrence.current !== assemblyHandoff));
  const switchingDocument = !!pendingAssembly || (!!chosen && (viewBusy || view?.destination?.id !== chosen.id));

  const refresh = useCallback(async (threadId: string) => {
    const ticket = ++update.current;
    if(activeDraft.current.id===threadId) await activeDraft.current.ensure();
    const data = await api.json<Thread>(endpoint + "/" + threadId);
    if (activeId.current === threadId && update.current === ticket) setThread(data);
    return data;
  }, [api]);
  const loadRecent = useCallback(async () => setRecent(await api.json<ThreadInfo[]>(endpoint)), [api]);

  useEffect(() => {
    if (!active) return;
    void loadRecent().catch(failure => setError(message(failure)));
  }, [active, loadRecent, latestTurn?.state, current?.title]);

  useEffect(() => {
    if (!id || !active) return;
    let timer: ReturnType<typeof setTimeout>;
    let disposed = false;
    async function poll(threadId: string) {
      try {
        const data = await refresh(threadId);
        if (!disposed && data.turns.some(pending)) timer = setTimeout(() => void poll(threadId), 550);
      } catch (failure) {
        if (!disposed && activeId.current === threadId) setError(message(failure));
      }
    }
    void poll(id);
    return () => { disposed = true; clearTimeout(timer); };
  }, [id, active, refresh, latestTurn?.id]);

  function chooseThread(threadId: string | null) {
    const old = activeDraft.current;
    const next = new ConversationDraft(api,threadId??crypto.randomUUID(),!!threadId,project?.parent_project_id??project?.id??null);
    activeDraft.current=next;
    setDraftBoot(0);
    setDraftSession(next); setComposerReady(next.initialized);
    restoringPick.current=null;suspendedPick.current=null;lastCapture.current="";suppressDraft.current=false;
    old.dispose();
    setSaveWhenValid(false);
    activeId.current = threadId;
    if (threadId) sessionStorage.setItem(activeThread, threadId);
    else sessionStorage.removeItem(activeThread);
    discardPendingPicks();
    setId(threadId);
    setThread(null);
    setRepair(null);
    setStaleDraft(null);
    setView(null);
    setChosenFocus(undefined);
    appliedAssembly.current = undefined;
    setPicks([]);
    setPins([]);
    setEditTarget("");
    setDimensions([]);
    setSheetPage(1);
    setPickMode(null);
    setGuides([]);
    setError("");
    setPrompt("");
    submission.current = null;
    uploadCommand.current = null;
    viewGeneration.current++;
    seenProposal.current = null;
  }

  const suspendedPick = useRef<{pin:DraftPin;page:number}|null>(null);
  useEffect(()=>{
    if(!active){
      const saved=activeDraft.current.content;
      suspendedPick.current=saved?.loose ? {pin:saved.loose,page:saved.page} : null;
    }
  },[active]);
  const showSaved = useCallback(async (source: string, destination?: DesignDestination, reference?: ReferenceView, workbenchNumber?: number) => {
    const ticket = ++viewGeneration.current;
    setViewBusy(true);
    discardPendingPicks();
    setPickMode(null);
    setPicks([]);
    setDimensions(reference?.dimensions ?? []);
    setSheetPage(reference?.dimensions?.[0]?.page ?? 1);
    setGuides([]);
    try {
      const root = documentPath(source, destination);
      const item = await api.json<Project>(root);
      const suspended=suspendedPick.current;
      const returning=!reference && suspended?.pin.id===destination?.id ? suspended : null;
      const savedNumber = reference?.number ?? (returning ? item.current_revision : workbenchNumber) ?? item.current_revision;
      if (!savedNumber) {
        if (viewGeneration.current === ticket) setView(null);
        return;
      }
      const path = root + "/revisions/" + savedNumber;
      const caption = item.name + " · 修订 " + savedNumber + (reference ? " · 引用回看" : "");
      let next: Partial<View>;
      if (destination?.kind === "drawing") {
        next = { sheet: await api.json<Sheet>(path + "/sheet") };
      } else if (destination?.kind === "assembly") {
        const [bytes, row, occurrences] = await Promise.all([api.mesh(path + "/export/glb"),
          api.json<{ document: { instances: { id: string; name: string }[] } }>(path),
          api.json<NonNullable<View["occurrences"]>>(path + "/occurrences")]);
        next = { bytes, occurrences, componentNames: Object.fromEntries(row.document.instances.map(item => [item.id, item.name])) };
      } else {
        const [bytes, revision] = await Promise.all([api.mesh(path + "/export/glb"), api.json<Revision>(path)]);
        next = { bytes, revision };
      }
      if (viewGeneration.current === ticket) {
        if (reference) setGuides(reference.marks.flatMap(item=>marker(item.position)));
        setView({ ...next, destination, caption, savedNumber, headNumber:item.current_revision, inspectionPreview: !!reference, referenceMarks:reference?.marks, referenceHighlights: reference?.highlights });
        suspendedPick.current=null;
        if(returning && returning.pin.revision!==savedNumber) setStaleDraft(returning.pin);
        const restore=restoringPick.current ?? returning;
        if(restore && destination?.id===restore.pin.id && savedNumber===restore.pin.revision && !reference){
          if(destination.kind==="drawing"){
            setDimensions(restore.pin.picks.filter((p):p is DimensionPick=>p.kind==="dimension"));
            setSheetPage(restore.page);
          } else setPicks(restore.pin.picks.map(asSelection));
          restoringPick.current=null;
        }
      }
    } catch (failure) {
      if (viewGeneration.current === ticket) setError(message(failure));
    } finally {
      if (viewGeneration.current === ticket) setViewBusy(false);
    }
  }, [api]);

  useEffect(() => {
    if (projectId && active) void showSaved(projectId, focusId ? { id: focusId, kind: focusKind, name: focusName ?? "" } : undefined, undefined, focusRevision);
  }, [projectId, active, showSaved, focusId, focusKind, focusName, focusRevision, latestKnownRevision]);

  useEffect(() => {
    if (!active || !assemblyHandoff || projectId !== assemblyHandoff.projectId || appliedAssembly.current === assemblyHandoff) return;
    appliedAssembly.current = assemblyHandoff;
    setChosenFocus({ destination: assemblyHandoff.destination, turnId: latestTurn?.id, revision: assemblyHandoff.revision });
  }, [active, assemblyHandoff, id, projectId, latestTurn?.id]);

  useEffect(() => {
    if (!active || !assemblyHandoff || !(assemblyHandoff.path || assemblyHandoff.components?.length) ||
        viewBusy || view?.inspectionPreview || appliedOccurrence.current === assemblyHandoff ||
        view?.destination?.id !== assemblyHandoff.destination.id || view.savedNumber !== assemblyHandoff.revision) return;
    const paths = assemblyHandoff.path
      ? (view.occurrences ?? []).filter(item=>item.path.join("/") === assemblyHandoff.path).map(item=>item.path)
      : (assemblyHandoff.components ?? []).filter(id=>view.componentNames && Object.hasOwn(view.componentNames,id)).map(id=>[id]);
    appliedOccurrence.current = assemblyHandoff;
    setPicks(paths.slice(0,12).map(path=>({
      kind:"component", source:path[0],
      path: view.occurrences?.some(item=>item.path.join("/") === path.join("/")) ? path : undefined,
    })));
    if (paths.length !== (assemblyHandoff.path ? 1 : assemblyHandoff.components!.length)) setError("部分组件已不在此修订，可在三维视图中重新选取。");
  }, [active, assemblyHandoff, view, viewBusy]);

  useEffect(() => {
    if (!active || !handoff || appliedHandoff.current === handoff || viewBusy || !view?.revision || view.inspectionPreview) return;
    if (handoff.projectId === (view.destination?.id ?? projectId) && handoff.revision === view.revision.revision) {
      appliedHandoff.current = handoff;
      setPicks(handoff.selections);
    }
  }, [active, handoff, projectId, view, viewBusy]);

  const showCandidate = useCallback(async (threadId: string, turnId: string, candidate: Candidate, historical = false) => {
    const ticket = ++viewGeneration.current;
    setViewBusy(true);
    discardPendingPicks();
    setPickMode(null);
    setPicks([]);
    setDimensions([]);
    setSheetPage(1);
    setGuides(candidate.measurements?.surface_checks?.flatMap(check => check.boundaries.map(boundary => boundary.points)) ?? []);
    try {
      const destination = candidate.destination;
      const path = endpoint + "/" + threadId + "/turns/" + turnId + "/candidates/" + candidate.id + "/view";
      const next = destination?.kind === "drawing"
        ? { sheet: await api.json<Sheet>(path) }
        : { bytes: await api.mesh(path) };
      const caption = [destination?.name, candidate.label, historical ? "方案回看" : "待确认"].filter(Boolean).join(" · ");
      if (viewGeneration.current === ticket) setView({ ...next, caption, proposal: candidate.id, destination });
    } catch (failure) {
      if (viewGeneration.current === ticket) setError(message(failure));
    } finally {
      if (viewGeneration.current === ticket) setViewBusy(false);
    }
  }, [api]);

  useEffect(() => {
    const result = latestTurn?.result;
    const candidate = (result?.group || result?.candidates?.length === 1) && !result?.commit ? result?.candidates?.[0] : null;
    if (active && id && latestTurn?.state === "ready" && candidate && seenProposal.current !== candidate.id) {
      seenProposal.current = candidate.id;
      void showCandidate(id, latestTurn.id, candidate);
    }
  }, [active, id, latestTurn, showCandidate]);

  useEffect(() => {
    if (list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [latestTurn?.id, latestTurn?.state]);

  async function run(operation: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await operation(); }
    catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }

  async function ensureThread(target: string) {
    const session=activeDraft.current;
    if(session.id===target) await session.ensure(projectId);
    if (id) return;
    const created = session.id===target ? await api.json<ThreadInfo>(endpoint+"/"+target) : await api.json<ThreadInfo>(endpoint, { id: target, project_id: projectId ?? null });
    activeId.current = target;
    sessionStorage.setItem(activeThread, target);
    setId(target);
    setThread({ ...created, turns: [] });
  }

  function attach(file: File) {
    const extension = file.name.split(".").at(-1)?.toLowerCase();
    const format = extension === "step" || extension === "stp" ? "step"
      : extension === "igs" || extension === "iges" ? "iges" : extension === "dxf" || extension === "xyz" ? extension : null;
    if (!format) {
      setError("请选择 STEP、IGES、DXF 或 XYZ 文件。");
      return;
    }
    const signature = JSON.stringify([file.name, file.size, file.lastModified]);
    const previous = uploadCommand.current;
    const command = previous?.signature === signature && (!id || id === previous.threadId) ? previous :
      { signature, threadId: id ?? draftSession.id, attachmentId: crypto.randomUUID() };
    uploadCommand.current = command;
    void run(async () => {
      await ensureThread(command.threadId);
      const query = new URLSearchParams({ filename: file.name, attachment_id: command.attachmentId });
      const attachment = await api.upload<Attachment>(endpoint + "/" + command.threadId + "/attachments/" + format + "?" + query, file);
      uploadCommand.current = null;
      await refresh(command.threadId);
      setChosenFocus({ destination: { kind: "part", id: attachment.part_id, name: attachment.name }, turnId: latestTurn?.id });
    });
  }

  function pickGeometry(kind:"face"|"edge"|"vertex", hit:FacePick) {
    if (!projectId || !view?.savedNumber || !view.destination || view.proposal || view.inspectionPreview) return;
    if(picks.length+pendingPicks>=12){setError("每份文档最多选择 12 个元素，请先移除一项。");return;}
    const destination=view.destination;
    const revision=view.savedNumber;
    const request=kind==="face" ? {kind,source:hit.source,point:hit.point,normal:hit.normal}
      : {kind,source:hit.source,point:hit.point,tolerance:hit.tolerance};
    const draft={...destination,revision,picks:[request]};
    const ticket=pickSequence.current, generation=viewGeneration.current;
    setError("");
    setPendingPicks(count=>count+1);
    // Commit hits in click order, including when one of the earlier hits is rejected.
    pickQueue.current=pickQueue.current.then(async()=>{
      if(ticket!==pickSequence.current || generation!==viewGeneration.current) return;
      try{
        const [pin]=await api.json<DocumentPin[]>(endpoint+"/references/preview",
          {project_id:projectId,references:[requestPin(draft)]});
        if(ticket!==pickSequence.current || generation!==viewGeneration.current) return;
        const selected=pin.selections[0];
        const exact = destination.kind==="part" ? selected.point_on_edge??selected.coordinates??selected.point_mm : undefined;
        setPicks(existing=>[...existing,{kind,...hit,point:exact??hit.point}].slice(0,12));
      }catch(failure){
        if(ticket!==pickSequence.current || generation!==viewGeneration.current) return;
        if(failure instanceof StaleRevisionError) setStaleDraft({...draft,picks:[...geometryPicks(),request].slice(0,12)});
        setError(message(failure));
      }finally{
        if(ticket===pickSequence.current) setPendingPicks(count=>Math.max(0,count-1));
      }
    });
  }

  async function restoreComposer(session:ConversationDraft, content:ComposerContent|null){
    if(activeDraft.current!==session) return;
    suppressDraft.current=true;
    if(!content){
      setPrompt("");setPins([]);setEditTarget("");setPicks([]);setDimensions([]);setRepair(null);setStaleDraft(null);
      setSaveWhenValid(false);restoringPick.current=null;lastCapture.current="";suppressDraft.current=false;
      setComposerReady(true);return;
    }
    const savedThread=await api.json<Thread>(endpoint+"/"+session.id);
    const scope=savedThread.project_id;
    session.project=scope;
    async function readPins(items:DraftPin[]){
      if(!items.length || !scope)return [];
      return api.json<DocumentPin[]>(endpoint+"/references/preview",
        {project_id:scope,historical:true,references:items.map(requestPin)});
    }
    const [fixed,loose]=await Promise.all([readPins(content.pins),readPins(content.loose?[content.loose]:[])]);
    if(activeDraft.current!==session)return;
    const selected=loose[0];
    let stale=content.stale;
    let dest=content.repair?.report ?? selected ?? content.focus;
    if(selected && selected.revision!==selected.current_revision){
      stale=compactPin(selected);
      dest={...selected,revision:selected.current_revision!};
    } else if(selected)restoringPick.current={pin:compactPin(selected),page:content.page};
    setPrompt(content.prompt);setPins(fixed);setEditTarget(content.editTarget);setSaveWhenValid(content.saveWhenValid);
    setStaleDraft(stale);setRepair(content.repair);setPicks([]);setDimensions([]);setSheetPage(content.page);
    if(dest && scope){
      setChosenFocus({destination:dest,revision:dest.revision,turnId:savedThread.turns.at(-1)?.id});
      await showSaved(scope,dest,undefined,dest.revision);
      if(restoringPick.current && activeDraft.current===session){
        // A concurrent focus load may have superseded this exact revision load.
        await showSaved(scope,dest,undefined,dest.revision);
      }
    }
    if(activeDraft.current===session){
      setSheetPage(content.page);
      lastCapture.current="";suppressDraft.current=false;setComposerReady(true);
      if(session.dirty && !session.conflict)session.schedule();
    }
  }

  useEffect(()=>{
    const session=draftSession;
    session.listen(()=>{if(activeDraft.current===session)renderDraft(n=>n+1);});
    if(!session.initialized || draftBoot){
      setComposerReady(false);
      void session.load().then(value=>restoreComposer(session,value)).catch(failure=>{
        if(activeDraft.current===session){session.error=message(failure);renderDraft(n=>n+1);}
      });
    }
    const reconnect=()=>{if(session.dirty && session.initialized && !session.conflict)session.schedule();};
    window.addEventListener("online",reconnect);
    return ()=>{window.removeEventListener("online",reconnect);session.listen(()=>{});};
  },[draftSession,draftBoot]);

  useEffect(()=>()=>activeDraft.current.dispose(),[]);

  function captureComposer():ComposerContent|null {
    const loose=currentPin();
    if(!prompt && !pins.length && !loose && !repair && !staleDraft && !saveWhenValid)return null;
    const focus=view?.destination && view.savedNumber && !view.inspectionPreview && !view.proposal ?
      {kind:view.destination.kind,id:view.destination.id,name:view.destination.name,revision:view.savedNumber}:undefined;
    return {schema:1,prompt,pins:pins.map(compactPin),loose:loose&&compactPin(loose),
      focus,editTarget,saveWhenValid,page:sheetPage,
      repair:repair && {source:{id:repair.source.id,name:repair.source.name,kind:repair.source.kind,
        revision:repair.source.revision,picks:repair.source.picks,selections:repair.source.selections?.map(({kind})=>({kind}))},
        report:{id:repair.report.id,kind:repair.report.kind,name:repair.report.name,from_revision:repair.report.from_revision,revision:repair.report.revision,items:repair.report.items},index:repair.index},stale:staleDraft&&compactPin(staleDraft)};
  }

  useLayoutEffect(()=>{
    if(!active || !composerReady || suppressDraft.current || restoringPick.current || viewBusy ||
       pendingPicks || busy || (id && !current) || !draftSession.initialized)return;
    const content=captureComposer();
    const signature=JSON.stringify(content);
    if(signature===lastCapture.current)return;
    lastCapture.current=signature;
    if(!content && !draftSession.content)return;
    draftSession.change(content,projectId);
    if(content && !id){
      activeId.current=draftSession.id;sessionStorage.setItem(activeThread,draftSession.id);
      setId(draftSession.id);setThread({id:draftSession.id,title:"新设计任务",project_id:projectId,turns:[]});
    }
  });

  function switchThread(next:string|null){
    if(draftSession.dirty && !draftSession.conflict){
      void run(async()=>{await draftSession.flush();chooseThread(next);});
    } else chooseThread(next);
  }

  function geometryPicks() {
    return picks.map(item => !("point" in item) ? item : item.kind === "face"
        ? { kind: item.kind, source: item.source, point: item.point, normal: item.normal }
        : { kind: item.kind, source: item.source, point: item.point, tolerance: item.tolerance });
  }

  function currentPin(): DraftPin | undefined {
    if (!view?.destination || !view.savedNumber || view.inspectionPreview || view.proposal || viewBusy || pendingPicks) return;
    const picks = view.destination.kind === "drawing" ? dimensions : geometryPicks();
    if (picks.length) return { ...view.destination, revision: view.savedNumber, picks };
  }

  function resolvePin(pin: DraftPin) {
    if (!projectId) return;
    const previous=pins.find(item=>pinKey(item)===pinKey(pin));
    if(previous && previous.revision!==pin.revision){beginRepair(previous);return;}
    void run(async () => {
      const next = mergePin(pins, pin);
      if (next.length > 12 || next.some(item => item.picks.length > 12)) {
        throw new Error("每轮最多引用 12 份文档，每份最多选择 12 个元素。");
      }
      const merged = next.find(item => pinKey(item) === pinKey(pin))!;
      const [resolved] = await api.json<DocumentPin[]>(endpoint + "/references/preview",
        { project_id: projectId, references: [requestPin(merged)] });
      setPins(next.map(item => pinKey(item) === pinKey(resolved) ? resolved : pins.find(old => pinKey(old) === pinKey(item))!));
      setPicks([]);
      setPickMode(null);
      setDimensions([]);
    });
  }

  function beginRepair(source:RepairSource) {
    if (!projectId) return;
    void run(async () => {
      let report:RepairReport;
      if (source.picks) {
        report = await api.json<RepairReport>(endpoint+"/references/repair",
          {project_id:projectId, reference:requestPin({...source,picks:source.picks})});
      } else {
        const head = await api.json<Project>(documentPath(projectId,source));
        report = {...source,name:head.name,revision:head.current_revision,from_revision:source.revision,
          items:(source.selections??[]).map(({kind})=>({kind,reason:"此条历史消息未记录原始拾取，请在当前修订重选。"}))};
      }
      setRepair({source,report,index:null});
      setChosenFocus({destination:report,turnId:latestTurn?.id,revision:report.revision});
      await showSaved(projectId,report,undefined,report.revision);
    });
  }

  const repairViewReady = !!repair && !viewBusy && !view?.inspectionPreview && !view?.proposal &&
    view?.destination?.id===repair.report.id && view?.savedNumber===repair.report.revision;
  const repairPick = currentPin()?.picks;
  const replacement = repairViewReady && repair && repair.index!==null && repairPick?.length===1 &&
    repairPick[0].kind===repair.report.items[repair.index].kind ? repairPick[0] : undefined;

  function repick(index:number) {
    if (!repair || !repairViewReady) return;
    discardPendingPicks(); setPicks([]); setDimensions([]);
    const kind=repair.report.items[index].kind;
    setPickMode(kind==="dimension"?null:kind);
    setRepair({...repair,index});
  }

  function acceptReplacement() {
    if (!repair || repair.index===null || !replacement || !projectId) return;
    void run(async()=>{
      const [pin]=await api.json<DocumentPin[]>(endpoint+"/references/preview",
        {project_id:projectId,references:[requestPin({...repair.report,picks:[replacement]})]});
      const items=repair.report.items.map((row,i)=>i===repair.index?{kind:row.kind,pick:pin.picks[0],replaced:true}:row);
      setRepair({...repair,report:{...repair.report,items},index:null});
      setPicks([]); setDimensions([]); setPickMode(null);
    });
  }

  function useRepaired() {
    if (!repair || !projectId || !repairViewReady || repair.index!==null || repair.report.items.some(row=>!row.pick)) return;
    void run(async()=>{
      const picks=repair.report.items.map(row=>row.pick!);
      if (pins.length>=12 && !pins.some(pin=>pinKey(pin)===pinKey(repair.report))) throw new Error("每轮最多引用 12 份文档。");
      const [pin]=await api.json<DocumentPin[]>(endpoint+"/references/preview",
        {project_id:projectId,references:[requestPin({...repair.report,picks})]});
      setPins(list=>list.some(p=>pinKey(p)===pinKey(pin))?list.map(p=>pinKey(p)===pinKey(pin)?pin:p):[...list,pin]);
      setRepair(null); setStaleDraft(null); setPicks([]); setPickMode(null); setDimensions([]);
    });
  }

  const staleComposerReference = !!staleDraft || pins.some(p=>p.current_revision && p.current_revision!==p.revision);

  function send(event: FormEvent) {
    event.preventDefault();
    if (!prompt.trim() || !composerReady || staleComposerReference || draftSession.conflict || busy || pendingPicks || repair || needsSavedView || switchingDocument || (id && !current)) return;
    const content = prompt.trim();
    const selections = geometryPicks();
    const workRevision = view?.inspectionPreview ? view.headNumber : view?.revision?.revision ?? view?.savedNumber;
    const liveSelections = view?.inspectionPreview ? [] : selections;
    const part = projectId && view?.revision && workRevision ? { project_id: view.destination?.id ?? projectId,
      revision: workRevision, selections:liveSelections } : undefined;
    const assembly = view?.destination?.kind === "assembly" && workRevision
      ? { id: view.destination.id, revision: workRevision, selections:liveSelections } : undefined;
    const draft = currentPin();
    const pinned = draft && pins.find(item=>pinKey(item)===pinKey(draft));
    if(pinned && draft && pinned.revision!==draft.revision){beginRepair(pinned);return;}
    const contextual = pins.length > 0 || draft?.kind === "drawing";
    const references = contextual ? (draft ? mergePin(pins, draft) : pins).map(requestPin) : undefined;
    const selectedTarget = pins.find(pin => pinKey(pin) === editTarget);
    const context = references ? { references, edit_target: selectedTarget && { id: selectedTarget.id, kind: selectedTarget.kind } }
      : { part, assembly };
    const signature = JSON.stringify({ prompt: content, projectId, context, saveWhenValid });
    const remembered = draftSession.sending;
    const previous = submission.current ?? (remembered ? {signature:remembered.signature,threadId:draftSession.id,turnId:remembered.id} : null);
    const command = previous?.signature === signature && (!id || id === previous.threadId) ? previous :
      { signature, threadId: id ?? draftSession.id, turnId: crypto.randomUUID() };
    submission.current = command;
    void run(async () => {
      const target = command.threadId;
      await ensureThread(target);
      draftSession.change(captureComposer(),projectId);
      const draftVersion=await draftSession.flush();
      draftSession.markSending(command.turnId,signature);
      try {
        await api.json<Turn>(endpoint + "/" + target + "/turns", { id: command.turnId, prompt: content, ...context,
          save_when_valid: saveWhenValid || undefined, draft_version:draftVersion??undefined });
      } catch (failure) {
        if(failure instanceof ComposerConflictError) await draftSession.checkConflict();
        if (failure instanceof StaleRevisionError && draft && !pins.some(p=>pinKey(p)===pinKey(draft))) setStaleDraft(draft);
        throw failure;
      }
      draftSession.accepted(command.turnId);
      setStaleDraft(null);
      submission.current = null;
      setPins([]); setEditTarget(""); setPicks([]); setDimensions([]);
      setPrompt("");
      setSaveWhenValid(false);
      if ((view?.proposal || view?.inspectionPreview) && projectId) {
        setView(null);
        void showSaved(projectId, view.destination);
      }
      await refresh(target);
    });
  }

  function changeTurn(turn: Turn, operation: "confirm" | "cancel", candidate?: string) {
    if (!current || busy) return;
    void run(async () => {
      await api.json<Turn>(endpoint + "/" + current.id + "/turns/" + turn.id + "/" + operation,
        candidate ? { candidate } : {});
      await refresh(current.id);
      if (current.project_id && (operation === "confirm" || view?.proposal)) await showSaved(current.project_id, turn.result?.destination);
    });
  }

  function showSample() {
    void run(async () => setView({ bytes: await api.mesh("/design/sample/mesh"), caption: "安装板样件 · 80 × 50 × 6 mm" }));
  }

  function copySample() {
    const command = sampleCommand.current ?? crypto.randomUUID();
    sampleCommand.current = command;
    void run(async () => {
      const sample = await api.json<Project>("/design/sample", { command_id: command });
      sampleCommand.current = null;
      chooseThread(null);
      openDocument(sample.id);
    });
  }

  function showMotion(turn: Turn, sample: number) {
    const result = turn.result;
    const report = result?.measurements?.motion;
    const target = result?.destination;
    if (!projectId || target?.kind !== "assembly" || !result?.base_revision || !report?.request) return;
    const revision = result.base_revision;
    const position = report.samples[sample].position;
    const ticket = ++viewGeneration.current;
    void run(async () => {
      const path = documentPath(projectId, target) + `/revisions/${revision}/motion/mesh`;
      const bytes = await api.mesh(path, { motion: report.request, sample });
      if (viewGeneration.current !== ticket) return;
      clearPicks();
      const points = report.samples[sample].points;
      setGuides(points.length === 2 ? [points] : points.flatMap(marker));
      setView({ bytes, destination: target, inspectionPreview: true,
        caption: `${target.name} · 修订 ${revision} · ${report.axis} ${formatNumber.format(position)} ${report.unit === "deg" ? "°" : "mm"}` });
    });
  }

  function showMechanism(turn: Turn) {
    const result = turn.result;
    const report = result?.measurements?.mechanism;
    const target = result?.destination;
    const revision = result?.base_revision;
    if (!projectId || target?.kind !== "assembly" || !revision || !report) return;
    const witness = report.collision ?? report.minimum_sample;
    const ticket = ++viewGeneration.current;
    void run(async () => {
      const path = documentPath(projectId, target) + `/revisions/${revision}/mechanism/mesh`;
      const bytes = await api.mesh(path, { mechanism: report.request, position: witness.time });
      if (viewGeneration.current !== ticket) return;
      clearPicks();
      setGuides(witness.points.length === 2 ? [witness.points] : witness.points.flatMap(marker));
      setView({ bytes, destination: target, inspectionPreview: true,
        caption: `${target.name} · 修订 ${revision} · ${formatNumber.format(witness.time * 100)}% 行程` });
    });
  }

  function showReference(turn: Turn) {
    const part = turn.context.part;
    const assembly = turn.context.assembly;
    const context = part ?? assembly;
    if (!projectId || !context) return;
    const target: DesignDestination | undefined = part ? { kind: "part", id: part.project_id, name: "" }
      : assembly ? { kind: "assembly", id: assembly.id, name: "" } : undefined;
    const marks = savedMarks(context.selections);
    const highlights = context.selections.flatMap(item => item.kind === "feature" && item.source ? [item.source]
      : item.kind === "component" && item.path?.length ? [item.path[0]] : []);
    void showSaved(projectId, target, { number: context.revision, marks, highlights });
  }

  function revisitPin(pin: DocumentPin) {
    if (!projectId) return;
    const marks = savedMarks(pin.selections);
    const highlights = pin.selections.flatMap(pick => pick.kind === "feature" && pick.source ? [pick.source]
      : pick.kind === "component" && pick.path?.length ? [pick.path[0]] : []);
    const dimensions = pin.picks.filter((pick): pick is DimensionPick => pick.kind === "dimension");
    void showSaved(projectId, pin, { number: pin.revision, marks, highlights, dimensions });
  }

  function toggleDimension(annotation: string) {
    setDimensions(current => current.some(item => item.page === sheetPage && item.annotation === annotation)
      ? current.filter(item => item.page !== sheetPage || item.annotation !== annotation)
      : [...current, { kind: "dimension" as const, page: sheetPage, annotation }].slice(0, 12));
  }

  const names = useMemo(() => Object.fromEntries((view?.revision?.document.features ?? [])
    .map(feature => [feature.id, feature.id])), [view?.revision]);
  const referenceMarks = picks.flatMap((item,index) => "point" in item ? [{
    id:String(index+1),position:item.point,text:selectionLabels[item.kind]+" "+(index+1)
  }]:[]);
  const selectedObjects = picks.flatMap(item => item.kind === "feature" || item.kind === "component" ? [item.source] : []);
  const controlGuides = useMemo(() => Object.entries(view?.revision?.measurements?.branched_cages ?? {}).flatMap(
    ([source,cage]) => cage.control_edges.map((vertices,i) => ({source, vertices, line:cage.cage_lines[i]}))
  ), [view?.revision]);
  const showingControls = pickMode === "cage_edge" && controlGuides.length > 0;
  const latestPick = picks.at(-1);
  const highlightedControl = latestPick?.kind === "cage_edge" ? controlGuides.findIndex(item =>
    item.source === latestPick.source && item.vertices.every((v,i) => v === latestPick.vertices[i])) : -1;
  const allowedPicks = view?.componentNames ? ["component", "face", "edge", "vertex"] as const
    : ["feature", "face", "edge", "vertex"] as const;
  const clearPicks = () => { discardPendingPicks(); setPicks([]); setPickMode(null); };
  const displayedSheet = sheetPage === 1 ? view?.sheet : view?.sheet?.additional_pages?.[sheetPage - 2];
  const canSelectDimension = !!view?.sheet && !!view.savedNumber && !view.inspectionPreview && !viewBusy;
  const actionReady = latestTurn?.state === "ready" && !latestTurn.result?.commit;
  return <section className="conversation" hidden={!active} aria-label="设计对话工作区">
    <div className="conversation-thread">
      <div className="conversation-heading">
        <h1>{current?.title ?? "开始设计"}</h1>
        <button type="button" disabled={busy} onClick={() => switchThread(null)}>新对话</button>
      </div>
      {recent.length > 0 && <select aria-label="打开设计对话" disabled={busy} value={id ?? ""}
        onChange={event => switchThread(event.target.value || null)}>
        <option value="">选择最近的对话</option>
        {recent.map(item => <option key={item.id} value={item.id}>{item.has_draft ? (item.draft_excerpt || item.title)+" · 草稿" : item.title}</option>)}
      </select>}
      <ol className="conversation-history" ref={list} aria-label="设计消息">
        {current?.turns.map(turn => {
          const result = turn.result;
          const context = turn.context.part ?? turn.context.assembly;
          const revision = result?.commit?.revision ?? (result?.action !== "change" && result?.action !== "compare" ? result?.base_revision : 0);
          const currentTurn = turn.id === latestTurn?.id;
          return <li className="conversation-turn" key={turn.id}>
            <p className="conversation-request">{turn.prompt}</p>
            {turn.context.save_when_valid && <small>请求校验通过后保存单项方案</small>}
            {!!turn.context.references?.length && <div aria-label="随消息发送的文档引用">
              {turn.context.references.map(pin => <div className="conversation-chips" key={pinKey(pin)}>
                <PinSummary pin={pin} />
                {turn.context.edit_target && pinKey(turn.context.edit_target) === pinKey(pin) && <strong>本轮编辑目标</strong>}
                <button type="button" disabled={viewBusy} onClick={() => revisitPin(pin)}>回看 {pin.name}</button>
                <button type="button" disabled={busy} onClick={() => beginRepair(pin)}>核对新版引用 {pin.name}</button>
                <button type="button" disabled={busy} onClick={() => resolvePin(pin)}>再次引用 {pin.name}</button>
              </div>)}
            </div>}
            {context && !turn.context.references && <div className="conversation-chips" aria-label="随消息发送的选区">
              <span>修订 {context.revision}</span>
              {context.selections.map((item, index) => <span key={index} title={(item.point_mm??item.coordinates)?.map(v=>formatNumber.format(v)).join(" / ")}>
                {context.selections.length>1 && `第 ${index+1} 项 · `}
                {selectionLabels[item.kind]} {item.names?.join(" / ") ?? item.name ?? item.reference?.source ?? item.source} {item.vertices?.join("–") ?? item.reference?.side}
                {item.surface && " · " + surfaceTypeName(item.surface.type)}
              </span>)}
              {!!context.selections.length && <><button type="button" disabled={viewBusy} onClick={() => showReference(turn)}>回看本轮选区</button>
                <button type="button" disabled={busy} onClick={()=>beginRepair({...context,name:"",
                  kind:turn.context.part?"part":"assembly",id:turn.context.part?.project_id??turn.context.assembly!.id})}>核对本轮选区的新版</button></>}
            </div>}
            <div className="conversation-response">
              {result?.message ? <p>{result.message}</p> : <p role="status">{states[turn.state]}</p>}
              {result?.analysis_run && result.destination && <ShellRunCard api={api} part={result.destination.id} runId={result.analysis_run} active={active}/>}
              {result && turn.state === "cancelled" && <p role="status">已舍弃方案</p>}
              {!!result?.diagnostic && <p className="error">{typeof result.diagnostic === "string" ? result.diagnostic :
                [result.diagnostic.feature, result.diagnostic.message].filter(Boolean).join(" · ")}</p>}
              {!!result?.basis?.length && <ul className="conversation-basis" aria-label="几何和工艺依据">
                {result.basis.map((entry, index) => <li key={index}><strong>{basisLabels[entry.source]}</strong> {entry.detail}</li>)}
              </ul>}
              {pending(turn) && <button type="button" disabled={busy} onClick={() => changeTurn(turn, "cancel")}>停止规划</button>}
              {result?.measurements && <Quantities value={result.measurements}
                locateMotion={result.measurements.motion?.request ? sample => showMotion(turn, sample) : undefined}
                locateMechanism={result.measurements.mechanism ? () => showMechanism(turn) : undefined} />}
              {result?.measurements?.contact && current?.project_id && result.destination &&
                <ContactResult result={result.measurements.contact} api={api}
                  endpoint={documentPath(current.project_id, result.destination)} />}
              {result?.destination?.kind === "part" && Object.entries({...result.measurements?.sheet_metal, ...developedPatterns(result.measurements)}).map(([id, profile]) => {
                const developed = "cut_area_mm2" in profile;
                const revision = result.commit?.revision ?? (result.action === "inspect" || result.action === "deliver" ? result.base_revision : undefined);
                return <section key={id} aria-label={id + " 展开下料"}>
                  {developed ? <p>{id} · 下料面积 {formatNumber.format(profile.cut_area_mm2)} mm² · 轮廓公差 {profile.tolerance_mm} mm{"inner_contours" in profile && ` · ${profile.inner_contours.length} 个内轮廓`}</p> :
                    profile.circular_flange ? <p>{id} · 等厚体积估算的毛坯半径 {formatNumber.format(profile.circular_flange.stock_radius_mm)} mm · 自由边周长变化 {formatNumber.format(profile.circular_flange.edge_circumference_change*100)}%</p> :
                    profile.hopper ? <p>{id} · 扇形下料 {formatNumber.format(profile.hopper.sector_angle_deg)}° · 内半径 {formatNumber.format(profile.hopper.sector_inner_radius_mm)} mm · 外半径 {formatNumber.format(profile.hopper.sector_outer_radius_mm)} mm</p> :
                    <p>{id} · 下料外形 {formatNumber.format(profile.length)} × {formatNumber.format(profile.width)} mm{profile.roll && ` · 卷壁中性层半径 ${formatNumber.format(profile.roll.neutral_radius_mm)} mm`}{profile.roll?.blank_area_mm2!=null && ` · 毛坯净面积 ${formatNumber.format(profile.roll.blank_area_mm2)} mm²`}</p>}
                  {revision && <button type="button" disabled={busy} onClick={() => void run(() =>
                    api.download(`/projects/${result.destination!.id}/revisions/${revision}/${developed ? "developable" : "sheet-metal"}/${id}/flat.dxf`, `${id}-r${revision}.dxf`))}>
                    下载 {id} 展开 DXF</button>}
                </section>;
              })}
              {result?.destination?.kind === "part" && Object.entries(result.measurements?.machining ?? {}).map(([planId, proof]) => {
                const destination = result.destination!;
                return <section className="conversation-measurements" key={planId} aria-label={`刀路验证 ${planId}`}>
                  <MachiningVerification report={proof} />
                  {!!result.commit?.revision && proof.verified && <button type="button" disabled={busy} onClick={() => void run(() =>
                    api.download(`/projects/${destination.id}/revisions/${result.commit!.revision}/machining/${planId}.nc`,
                      `${planId}-r${result.commit!.revision}.nc`))}>下载 {planId} NC</button>}
                </section>;
              })}
              {!!result?.standard_sources?.length && <div className="conversation-chips" aria-label="标准件来源">
                {result.standard_sources.map(source => <span key={source.id}>{source.name} · 修订 {source.revision}</span>)}
              </div>}
              {result?.measurements?.opening_comparison && <OpeningComparisonTable comparison={result.measurements.opening_comparison}
                busy={viewBusy} revisit={(n,source)=>projectId && void showSaved(projectId,result.destination,{number:n,marks:[],highlights:[source]})} />}
              {result?.measurements?.surface_checks?.map(check => <div className="conversation-check" key={check.first + "/" + check.second}>
                <strong>{check.first}{check.second && " / " + check.second}</strong>
                <span>{!check.second && check.status==="disconnected" ? "没有面间接缝" : continuity[check.status]}
                  {check.minimum_boundary_distance_mm != null && " · " + formatNumber.format(check.minimum_boundary_distance_mm) + " mm"}
                  {check.maximum_normal_angle_deg !== null && " · " + formatNumber.format(check.maximum_normal_angle_deg) + "°"}
                  {check.maximum_curvature_difference_per_mm != null && " · " + formatNumber.format(check.maximum_curvature_difference_per_mm) + " 1/mm"}
                  {check.maximum_curvature_gradient_difference_per_mm2 != null && " · " + formatNumber.format(check.maximum_curvature_gradient_difference_per_mm2) + " 1/mm²"}
                  {check.open_boundaries && " · 开边 " + check.open_boundaries.length}</span>
                {!!check.boundaries.length && currentTurn && <button type="button"
                  onClick={() => setGuides(check.boundaries.map(boundary => boundary.points))}>定位接合边</button>}
                {check.openings && revision && result.action === "inspect" && <button type="button" disabled={viewBusy}
                  onClick={()=>projectId && void showSaved(projectId,result.destination,{number:revision,marks:[],highlights:[check.first]})}>
                  回看 {check.first} · 修订 {revision}</button>}
                {check.openings && <OpeningList items={check.openings} busy={busy || viewBusy} locate={currentTurn && view?.destination?.id===result.destination?.id &&
                  ((revision && view?.savedNumber===revision) || (!revision && view?.proposal)) ? item=>
                  setGuides(item.edges.map(i=>check.open_boundaries![i].points)) : undefined}
                  action="引用开口" act={revision && result.destination?.kind==="part" ? item=>{
                    if(!item.edge || item.seed_index==null)return;
                    const points=check.open_boundaries![item.seed_index].points;
                    resolvePin({...result.destination!,revision,picks:[{kind:"edge",source:item.edge.source,
                      point:points[Math.floor(points.length/2)],tolerance:0.01,opening_edge:item.edge}]});
                  } : undefined}/>}
                {!!check.open_boundaries?.length && currentTurn && <button type="button"
                  onClick={() => setGuides((check.open_boundaries ?? []).map(boundary => boundary.points))}>定位开边</button>}
              </div>)}
              {!!result?.commit?.revision && <p>已保存 · 修订 {result.commit.revision}</p>}
              {result?.release && <p aria-label="交付修订">总装修订 {result.release.assembly_revision} · 图纸修订 {result.release.revision}
                <br />STEP / PDF / DXF / 物料明细 / 原生项目包</p>}
              {result?.commit?.documents?.map(item => <p key={item.destination.id}>
                已保存 {item.destination.name} · 修订 {item.revision}
              </p>)}
              {id && (actionReady && currentTurn || result?.action === "compare") && result?.candidates?.map(candidate => {
                const editable = actionReady && currentTurn && !result.group;
                return <section className="conversation-candidate" key={candidate.id} aria-label={candidate.label}>
                  {result.action === "compare" && <Quantities value={candidate.measurements} />}
                  <div className="conversation-actions">
                    <button type="button" disabled={viewBusy}
                      onClick={() => void showCandidate(id, turn.id, candidate, !actionReady || !currentTurn)}>查看{candidate.label}</button>
                    {editable && <button type="button" className="primary" disabled={busy || view?.proposal !== candidate.id}
                      onClick={() => changeTurn(turn, "confirm", candidate.id)}>确认并保存</button>}
                  </div>
                </section>;
              })}
              {actionReady && currentTurn && result?.group && <button type="button" className="primary" disabled={busy}
                onClick={() => changeTurn(turn, "confirm", result.group)}>应用全部</button>}
              {actionReady && currentTurn && !!result?.candidates?.length && <button type="button" disabled={busy}
                onClick={() => changeTurn(turn, "cancel")}>舍弃方案</button>}
              {!!revision && id && !!result?.formats?.length && <div className="conversation-actions">
                {result.formats.map(format => <DeliveryFile key={format} api={api}
                  path={endpoint + "/" + id + "/turns/" + turn.id + "/delivery/" + format}
                  format={format} revision={revision} active={active} />)}
              </div>}
              {turn.state === "failed" && <button type="button" onClick={() => setPrompt(turn.prompt)}>编辑后重试</button>}
            </div>
          </li>;
        })}
        {!current?.turns.length && <li className="conversation-empty">
          <p>输入建模要求，或在已有模型上选择几何后继续修改。</p>
        </li>}
      </ol>
      <form className="conversation-composer" onSubmit={send}>
        {error && <p role="alert" className="error">{error}</p>}
        {staleDraft && !repair && <div aria-label="原修订的临时选区">
          <button type="button" disabled={busy} onClick={()=>beginRepair(staleDraft)}>核对刚才的选区</button>
          <button type="button" disabled={busy} onClick={()=>{
            setStaleDraft(null);setPicks([]);setDimensions([]);
          }}>移除刚才的选区</button>
        </div>}
        {repair && <ReferenceRepair report={repair.report} active={repair.index} busy={busy || viewBusy} ready={repairViewReady}
          canPick={!!replacement} select={repick} replace={acceptReplacement} apply={useRepaired} recheck={()=>beginRepair(repair.source)}
          cancel={()=>{setRepair(null);setPicks([]);setDimensions([]);setPickMode(null);}}/>}
        {projectId && <ReferenceComposer api={api} projectId={projectId} destination={view?.destination}
          refreshKey={latestTurn?.id + "/" + latestTurn?.state} pins={pins} repair={beginRepair} busy={busy || viewBusy || !!repair}
          canPin={!!currentPin()} editTarget={editTarget} target={setEditTarget} report={setError}
          choose={destination => { setChosenFocus({ destination, turnId: latestTurn?.id });
            if (view?.inspectionPreview || view?.proposal) void showSaved(projectId, destination); }}
          pin={() => { const pin = currentPin(); if (pin) resolvePin(pin); }}
          remove={pin => { setPins(pins.filter(item => pinKey(item) !== pinKey(pin))); if (editTarget === pinKey(pin)) setEditTarget(""); }} />}
        {!!current?.attachments?.length && <div className="conversation-chips" aria-label="设计附件">
          {current.attachments.map(item => <button type="button" key={item.id}
            onClick={() => setChosenFocus({ destination: { kind: "part", id: item.part_id, name: item.name },
              turnId: latestTurn?.id })}>查看 {item.name}</button>)}
        </div>}
        {pendingPicks>0 && <span role="status">正在核对所选几何（{pendingPicks}）</span>}
        {!!picks.length && <div className="conversation-chips" aria-label="本轮参考几何">
          {picks.map((item, index) => <button type="button" key={index}
            title={"point" in item ? item.point.map(v=>formatNumber.format(v)).join(" / ")+" mm" : undefined} onClick={() => setPicks(existing => existing.filter((_, i) => i !== index))}>
            移除 {selectionLabels[item.kind]} {item.kind === "cage_edge" ? item.source+" "+item.vertices.join("–") : item.kind === "component" && item.path?.length ? item.path.join(" / ") : item.source ?? index + 1}{picks.length>1 && ` · 第 ${index+1} 项`}
          </button>)}
          <button type="button" onClick={clearPicks}>清空选区</button>
        </div>}
        {draftSession.conflict && <div role="group" aria-label="对话草稿冲突">
          <p>另一窗口已经更新这份草稿。</p>
          <DraftComparison label="此页草稿" value={draftSession.content}/>
          <DraftComparison label="服务器草稿" value={draftSession.conflict.content}/>
          <button type="button" disabled={busy} onClick={()=>void run(async()=>{await draftSession.resolve(true);})}>保留此页草稿</button>
          <button type="button" disabled={busy} onClick={()=>void run(async()=>{await restoreComposer(draftSession,await draftSession.resolve(false));})}>采用服务器草稿</button>
        </div>}
        {draftSession.error && !draftSession.conflict && <div role="alert">{draftSession.error}
          <button type="button" disabled={busy} onClick={()=>composerReady?void run(async()=>{await draftSession.flush();}):setDraftBoot(n=>n+1)}>重试草稿同步</button></div>}
        {draftSession.status && !draftSession.conflict && <small role="status" aria-label="对话草稿状态">{draftSession.status}</small>}
        <textarea aria-label="设计要求" disabled={busy || !composerReady} value={prompt} onChange={event => setPrompt(event.target.value)}
          placeholder="例如：做一块 80 × 50 × 6 mm 的安装板" rows={3} maxLength={12000} onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }} />
        <div className="conversation-actions composer-actions">
          <input type="file" hidden ref={attachmentInput} aria-label="设计附件文件" accept=".step,.stp,.iges,.igs,.dxf,.xyz"
            onChange={event => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = "";
              if (file) attach(file);
            }} />
          <button type="button" disabled={busy || (!!id && !current)} onClick={() => attachmentInput.current?.click()}>添加几何文件</button>
          <label className="save-intent"><input type="checkbox" checked={saveWhenValid} disabled={busy}
            onChange={event => setSaveWhenValid(event.target.checked)} />校验通过后直接保存</label>
          <button className="primary" disabled={busy || !composerReady || staleComposerReference || !!draftSession.conflict || !!pendingPicks || !!repair || needsSavedView || switchingDocument || !prompt.trim() || (!!id && !current)}>发送</button>
        </div>
      </form>
    </div>
    <div className="conversation-view" aria-label="设计模型">
      <div className="conversation-view-tools">
        <h2>{view?.caption ?? "三维视图"}</h2>
        {(viewBusy || needsSavedView) && <span role="status">正在载入几何</span>}
        {(switchingDocument || needsSavedView) && !viewBusy && projectId && error && <button type="button" onClick={() => {
          setError("");
          void showSaved(projectId, focusId ? {id: focusId, kind: focusKind, name: focusName ?? ""} : undefined, undefined, focusRevision);
        }}>{chosen?.kind === "assembly" ? "重试载入装配" : "重试载入文档"}</button>}
        {!projectId && !view && <button type="button" disabled={busy} onClick={showSample}>查看安装板样件</button>}
        {!projectId && view?.bytes && <button type="button" disabled={busy} onClick={copySample}>从样件新建项目</button>}
        {projectId && <button type="button" disabled={busy} onClick={() => openDocument(projectId, view?.destination)}>
          {view?.destination?.kind === "assembly" ? "打开装配工作台" : view?.destination?.kind === "drawing"
            ? "打开工程图工作台" : "打开零件工作台"}
        </button>}
        {projectId && (view?.proposal || view?.inspectionPreview) && <button type="button" disabled={viewBusy}
          onClick={() => void showSaved(projectId, view.destination)}>查看已保存模型</button>}
      </div>
      {(view?.revision || view?.componentNames) && !view?.inspectionPreview && !needsSavedView && <div className="conversation-view-tools" role="group" aria-label="几何拾取">
        {allowedPicks.map(mode =>
          <button key={mode} type="button" aria-pressed={pickMode === mode}
            onClick={() => setPickMode(pickMode === mode ? null : mode)}>拾取{selectionLabels[mode]}</button>)}
        {controlGuides.length > 0 && <button type="button" aria-pressed={showingControls}
          onClick={() => setPickMode(showingControls ? null : "cage_edge")}>拾取控制棱</button>}
        {!!view.occurrences?.length && <label>装配实例路径<select aria-label="装配实例路径" value="" onChange={event => {
          const item = view.occurrences?.find(entry => entry.path.join("/") === event.target.value);
          if (item) setPicks(list => list.some(pick => pick.kind === "component" && pick.path?.join("/") === item.path.join("/"))
            ? list : [...list, { kind: "component" as const, source: item.path[0], path: item.path }].slice(0, 12));
        }}><option value="">选取实例</option>{view.occurrences.map(item => <option key={item.path.join("/")} value={item.path.join("/")}>
          {item.names.join(" / ")} · {item.path.join("/")}</option>)}</select></label>}
      </div>}
      {active && (view?.sheet ? <div className="conversation-sheet">
        {!!view.sheet.additional_pages?.length && <label>对话图纸页<select aria-label="对话图纸页" value={sheetPage} onChange={event => setSheetPage(Number(event.target.value))}>
          {[view.sheet, ...view.sheet.additional_pages].map((_, i) => <option value={i + 1} key={i}>第 {i + 1} 页</option>)}</select></label>}
        {displayedSheet && <SheetPreview sheet={displayedSheet} onDimension={canSelectDimension ? toggleDimension : undefined}
          selectedDimensions={dimensions.filter(item => item.page === sheetPage).map(item => item.annotation)} />}
      </div>
      : <Viewport mesh={view?.bytes ?? null} marks={view?.inspectionPreview ? view.referenceMarks : repairViewReady && repair && repair.index===null ?
        repair.report.items.flatMap((row,index)=>row.pick && "point" in row.pick && row.pick.point ?
          [{id:String(index+1),position:row.pick.point,text:selectionLabels[row.kind as Selection["kind"]]+" "+(index+1)}]:[]) : referenceMarks} twoSided guideLines={showingControls ? controlGuides.map(item=>item.line) : guides} label="设计三维视口"
        highlightedGuide={showingControls ? highlightedControl : undefined} pickGuide={showingControls ? i => {
          const {source,vertices} = controlGuides[i];
          setPicks(existing => existing.some(pick => pick.kind === "cage_edge" && pick.source === source &&
            pick.vertices.every((v,k)=>v===vertices[k])) ? existing : [...existing, {kind:"cage_edge" as const,source,vertices}].slice(0,12));
        } : undefined}
        emptyMessage="模型生成后在这里预览和拾取几何。"
        items={view?.referenceHighlights?.length ? { names: view.componentNames ?? names, selected: view.referenceHighlights,
          hidden: [], through: false, choose: () => {} } : pickMode === "feature" || pickMode === "component" ? {
          names: view?.componentNames ?? names, selected: selectedObjects, hidden: [], through: false, choose: (ids, additive) => {
          setPicks(existing => {
            const keep = additive ? existing.filter(item => item.kind !== pickMode || !ids.includes(item.source)) : [];
            const next = ids.filter(source => !additive || !selectedObjects.includes(source)).map(source => ({ kind: pickMode, source }));
            return [...keep, ...next].slice(0, 12);
          });
        } } : undefined}
        pickLines={pickMode === "edge" || pickMode === "vertex"}
        pick={pickMode && pickMode !== "feature" && pickMode !== "component" && pickMode !== "cage_edge" ? hit => {
          pickGeometry(pickMode,hit);
        } : undefined}
        pickHint={pickMode ? "在视图中点击要加入本轮对话的" + selectionLabels[pickMode] + "。" : undefined} />)}
      {!!view?.bytes && <p className="conversation-view-hint">拖动旋转 · 滚轮缩放 · 右键平移{pickMode ? " · 拾取时按住中键旋转" : ""}</p>}
    </div>
  </section>;
}
