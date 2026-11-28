import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import { AssemblyMates } from "./AssemblyMates";
import { AssemblyMateDrives, type MateDrives } from "./AssemblyMateDrives";
import { AssemblyDrilling, type AssemblyHole, type DrillingReports } from "./AssemblyDrilling";
import { AssemblyAgent } from "./AssemblyAgent";
import { AssemblyOccurrences, type Leaf } from "./AssemblyOccurrences";
import { AssemblyManufacturingMarks, manufacturingMarkLabel } from "./AssemblyManufacturingMarks";
import type { AssemblyMark, AssemblyMarkReport } from "./AssemblyManufacturingMarks";
import { AssemblyAnnotationViews, type AnnotationView } from "./AssemblyAnnotationViews";
import { AssemblyConfigurations } from "./AssemblyConfigurations";
import { ContactStudy } from "./ContactStudy";
import { NonlinearContactStudy } from "./NonlinearContactStudy";
import type { Mate, MateDiagnostics } from "./AssemblyMates";
import type { ExportFormat, Measurements, Point3, Project } from "./api";
import { MotionPanel, SectionPanel } from "./InspectionWorkbench";
import { MechanismPanel, usesComponent } from "./MechanismPanel";
import type { MechanismDefinition } from "./MechanismPanel";
import { ServicePathPanel, type ServicePath, type ServiceReport } from "./ServicePathPanel";
import { StandardParts } from "./StandardParts";
import type { CatalogPart } from "./StandardParts";
import { RoutingPanel } from "./RoutingPanel";
import type { Circuit, CircuitReport } from "./HarnessCircuits";
import type { RouteDefinition, RouteReport } from "./RoutingPanel";
import { RoutingSchematic } from "./RoutingSchematic";
import type { Schematic, SchematicLine, SchematicReport } from "./RoutingSchematic";
import { ToleranceStacks } from "./ToleranceStacks";
import type { StackReport, ToleranceStack } from "./ToleranceStacks";
import { DraftRecovery } from "./DraftRecovery";
import { DocumentExports, enqueueDocumentExport } from "./DocumentExports";
import { useDocumentHistory } from "./documentHistory";
import type { DocumentRevision, HistoryAction } from "./documentHistory";
import { buildPreview } from "./PreviewJobs";
import { SceneSelectionTools, useSceneSelection } from "./SceneSelectionTools";
import { RenderScenes, type RenderScene } from "./RenderScenes";
import { ReachStudies, type ReachStudy, type ReachReport } from "./ReachStudies";
import { EnterpriseFasteners, type EnterprisePart } from "./EnterpriseFasteners";
import { SupplierReleases, type SupplierRelease } from "./SupplierReleases";
import { Viewport } from "./Viewport";

type Assembly = { id: string; name: string; current_revision: number };
export type AssemblySourceReference = { kind: "part"; project_id: string; revision: number }
  | { kind: "assembly"; assembly_id: string; revision: number };
type Source = AssemblySourceReference;
type Color = [number, number, number, number];
type Instance = { id: string; name: string; source: Source; translation: Point3; rotation: Point3; fixed?: boolean; color?: Color;
  mate_drives?: MateDrives };
export type AssemblyDocument = { instances: Instance[]; default_representation?: Representation; mates?: Mate[]; mechanisms?: MechanismDefinition[];
  render_scenes?: RenderScene[];
  reach_studies?: ReachStudy[];
  supplier_releases?:SupplierRelease[];
  service_paths?:ServicePath[];
  tolerance_stacks?: ToleranceStack[]; routes?: RouteDefinition[]; harness_circuits?: Circuit[]; manufacturing_marks?: AssemblyMark[];
  schematics?: Schematic[]; annotation_views?: AnnotationView[]; drilling?: AssemblyHole[] };
type Document = AssemblyDocument;
export type AssemblyMeasurements = Omit<Measurements, "manufacturing_marks"> & { instance_count: number;
  reach_studies?:Record<string,ReachReport>;
  service_paths?:Record<string,ServiceReport>;
  constraints?: MateDiagnostics; placements?: Record<string, { translation: Point3; rotation: Point3 }>;
  subassembly_bom?: { assembly_id: string; revision: number; name: string; quantity: number }[];
  drilling?: DrillingReports;
  external_drives?: Record<string, { resolved_gap_mm: number; residual_mm: number }>;
  tolerance_stacks?: Record<string, StackReport>;
  routes?: Record<string, RouteReport>;
  harness_circuits?: Record<string, CircuitReport>;
  schematics?: Record<string, SchematicReport>;
  manufacturing_marks?: AssemblyMarkReport[];
  bom: { project_id: string; revision: number; name: string; quantity: number; part_number?:string;catalog_origin?:EnterprisePart["catalog_origin"] }[] };
type Revision = DocumentRevision & { document: Document; measurements: AssemblyMeasurements };
type Representation = "exact" | "envelope";
type Envelope = { boxes: { path: string[]; name: string }[]; leaf_count: number; sum_excess_mm3: number;
  outward_minus_mm: Point3; outward_plus_mm: Point3; includes_route_bound: boolean };
type Axis = "X" | "Y" | "Z";
type DragResult = { document: Document; measurements: AssemblyMeasurements; drag: { distance_mm: number; solved: Point3 } };
export type Proximity = { components: [string, string]; status: "interference" | "clearance" | "contact";
  overlap_mm3: number; gap_mm: number; points: Point3[] };

const maxDirectInstances = 512;
const fields = ["X", "Y", "Z"];
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
const proximityStatus = { interference: "干涉", clearance: "有间隙", contact: "接触" };

function sourceKey(source: Source) {
  return source.kind === "part" ? `part:${source.project_id}` : `assembly:${source.assembly_id}`;
}

function nextInstance(instances: Instance[]) {
  let number = 1;
  while (instances.some(instance => instance.id === `component${number}`)) number += 1;
  return `component${number}`;
}

export function AssemblyWorkbench({ token, projectId, initialAssembly, editable = true, queued = false, visible = true, onPreview, onOpened, onOpening, onOpenPart }: {
  token: string; projectId: string; initialAssembly?: string; editable?: boolean; queued?: boolean; visible?: boolean;
  onPreview?: () => void; onOpened?: (document: Assembly, revision?: number, path?: string, components?:string[]) => void; onOpenPart?: (part: Project) => void;
  onOpening?: (pending:boolean) => void;
}) {
  const api = useMemo(() => new Api(token), [token]);
  const root = "/projects/" + projectId + "/assemblies";
  const [assemblies, setAssemblies] = useState<Assembly[]>([]);
  const [parts, setParts] = useState<Project[]>([]);
  const [name, setName] = useState("");
  const [active, setActive] = useState<Assembly | null>(null);
  const [revision, setRevision] = useState(0);
  const [history, setHistory] = useState<DocumentRevision[]>([]);
  const edits = useDocumentHistory<Document>(() => ({ instances: [] }));
  const { draft, dirty } = edits;
  const [selected, setSelected] = useState("");
  const sceneSelection = useSceneSelection();
  const [chosen, setChosen] = useState("");
  const [sourceRevisions, setSourceRevisions] = useState<number[]>([]);
  const [sourceRevision, setSourceRevision] = useState(0);
  const [mesh, setMesh] = useState<ArrayBuffer | null>(null);
  const [mechanismView, setMechanismView] = useState<{ mesh: ArrayBuffer; points: Point3[] } | null>(null);
  const [locatedMark, setLocatedMark] = useState<AssemblyMarkReport | null>(null);
  const [annotationView, setAnnotationView] = useState<AnnotationView | null>(null);
  const [annotationOrientation, setAnnotationOrientation] = useState<{ direction: AnnotationView["orientation"] }>();
  const [locatedLine, setLocatedLine] = useState<SchematicLine | null>(null);
  const [isolated, setIsolated] = useState<ArrayBuffer | null>(null);
  const [currentMesh, setCurrentMesh] = useState<ArrayBuffer | null>(null);
  const [representation, setRepresentation] = useState<Representation>("exact");
  const [envelope, setEnvelope] = useState<Envelope | null>(null);
  const [focusedPath, setFocusedPath] = useState("");
  const [measurements, setMeasurements] = useState<AssemblyMeasurements | null>(null);
  const [committedMeasurements, setCommittedMeasurements] = useState<AssemblyMeasurements | null>(null);
  const [proximity, setProximity] = useState<Proximity | null>(null);
  const [pair, setPair] = useState<[string, string]>(["", ""]);
  const [mechanismId, setMechanismId] = useState("");
  const [format, setFormat] = useState<ExportFormat>("step");
  const [deliveryUpdates, setDeliveryUpdates] = useState(0);
  const [draftCommit, setDraftCommit] = useState(0);
  const [previewed, setPreviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [activeProposal, setActiveProposal] = useState<string | null>(null);
  const [isAgentPreview, setIsAgentPreview] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [dragAxis, setDragAxis] = useState<Axis | "screen">("screen");
  const [dragResult, setDragResult] = useState<DragResult["drag"] | null>(null);
  const [exploded, setExploded] = useState<ArrayBuffer | null>(null);
  const [reachLines,setReachLines]=useState<Point3[][]>([]);
  const [explosion, setExplosion] = useState<{ axis: Axis; spacing: number }>({ axis: "X", spacing: 20 });

  useEffect(() => {
    if (!visible) return;
    const connection = new Api(token);
    let present = true;
    Promise.all([connection.json<Assembly[]>(root), connection.json<Project[]>(`/projects/${projectId}/part-sources`)])
      .then(([loaded, owned]) => { if (present) { setAssemblies(loaded); setParts(owned); } })
      .catch(failure => { if (present) setError(String(failure)); });
    return () => { present = false; };
  }, [token, root, visible]);

  useEffect(() => {
    if (initialAssembly) void run(() => open(initialAssembly));
  }, [initialAssembly]);

  const destination = active ? root + "/" + active.id : "";
  const envelopeVisible = representation === "envelope" && !previewed && !isAgentPreview && !exploded && !mechanismView && !isolated;
  const activeHistory = history.find(row => row.revision === revision);
  const instanceIds = draft.instances.map(item => item.id);
  const selectedItems = [...new Set([...sceneSelection.selected, selected])].filter(id => instanceIds.includes(id));
  const viewMarkers = annotationView?.marks.flatMap(id => {
    const record = draft.manufacturing_marks?.find(mark => mark.id === id);
    const measured = measurements?.manufacturing_marks?.find(mark => mark.id === id);
    if (!record || !measured) return [];
    const text = manufacturingMarkLabel(record);
    return [measured, ...(measured.other_targets ?? [])].map((target, index) => ({
      id: `${id}-${index}`, text, position: target.position_mm,
    }));
  });

  useEffect(() => { setIsolated(null); }, [destination, revision, dirty, previewed]);
  useEffect(()=>setReachLines([]),[destination,revision,dirty,previewed,selected]);
  useEffect(() => { setLocatedLine(null); }, [destination, revision, dirty, previewed]);
  useEffect(() => { setAnnotationView(null); setAnnotationOrientation(undefined); }, [destination, revision]);
  const instance = draft.instances.find(item => item.id === selected);
  const definitions = draft.mechanisms ?? [];
  const activeMechanism = definitions.find(item => item.id === mechanismId);
  const requiredBy = [
    ...draft.instances.flatMap(item => Object.entries(item.mate_drives ?? {})
      .filter(([, drive]) => typeof drive === "object" && drive.target.instance === selected)
      .map(([name]) => item.name + " / " + name)),
    ...(draft.drilling ?? []).filter(hole => [hole.guide, ...hole.targets].some(binding => binding.path[0] === selected))
      .map(hole => "装配孔 " + hole.id),
    ...definitions.filter(item => usesComponent(item, selected)).map(item => item.name),
    ...(draft.service_paths ?? []).filter(p=>p.moving===selected || p.obstacles.includes(selected)).map(p=>p.name),
    ...(draft.tolerance_stacks ?? []).filter(item => item.terms.some(term => term.first.instance === selected || term.second.instance === selected))
      .map(item => item.name),
    ...(draft.routes ?? []).filter(item => [item.first.instance, item.second.instance, ...(item.obstacles ?? [])].includes(selected)).map(item => item.name),
    ...(draft.schematics ?? []).filter(item => item.lines.some(line => line.first.instance === selected || line.second.instance === selected))
      .map(item => item.name),
    ...(draft.manufacturing_marks ?? []).filter(item => item.reference.path[0] === selected ||
      ("other_targets" in item && item.other_targets?.some(target => target.path[0] === selected)))
      .map(item => item.kind === "datum" ? "总装基准 " + item.letter : "总装三维标注"),
  ];
  const position = instance && measurements?.placements?.[instance.id]?.translation;
  const canDrag = !!(editable && position && !instance?.fixed && mesh && !sceneSelection.hidden.includes(selected) &&
    (!dirty || previewed) && !isAgentPreview && !exploded);
  const sourceChoices = [...parts.filter(item => item.current_revision > 0).map(item => ({
    key: "part:" + item.id, name: item.name, label: "零件 · " + item.name, latest: item.current_revision,
  })), ...assemblies.filter(item => item.current_revision > 0 && item.id !== active?.id).map(item => ({
    key: "assembly:" + item.id, name: item.name, label: "装配 · " + item.name, latest: item.current_revision,
  }))];
  const activeSource = instance && sourceChoices.find(choice => choice.key === sourceKey(instance.source));

  async function run(operation: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await operation(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function update(document: Document) {
    if (!editable) return;
    edits.edit(document);
    clearPreview();
  }

  function clearPreview() {
    setPreviewed(false);
    setMesh(currentMesh);
    setMeasurements(committedMeasurements);
    setProximity(null);
    setMechanismView(null);
    setLocatedMark(null);
    setAnnotationView(null);
    setAnnotationOrientation(undefined);
    setExploded(null);
    setDragging(false);
    setDragResult(null);
    setIsAgentPreview(false);
  }

  function applyAnnotationView(view: AnnotationView | null) {
    setAnnotationView(view);
    setAnnotationOrientation(view ? { direction: view.orientation } : undefined);
    setIsolated(null);
    setExploded(null);
    setMechanismView(null);
    setLocatedMark(null);
    setLocatedLine(null);
  }

  async function displayRepresentation(path: string, number: number, mode: Representation) {
    const endpoint = path + "/revisions/" + number;
    const [data, info] = await Promise.all([
      api.mesh(endpoint + (mode === "exact" ? "/export/glb" : "/envelope/glb")),
      mode === "envelope" ? api.json<Envelope>(endpoint + "/envelope") : Promise.resolve(null),
    ]);
    setEnvelope(info);
    setRepresentation(mode);
    setMesh(data);
    setCurrentMesh(data);
  }

  async function load(path: string, current: Revision | null, preserveSelection = true) {
    const instances = current?.document.instances ?? [];
    setRevision(current?.revision ?? 0);
    setActiveProposal(current?.document_proposal_id ?? null);
    edits.reset(current?.document ?? { instances: [] });
    setMeasurements(current?.measurements ?? null);
    setCommittedMeasurements(current?.measurements ?? null);
    setSelected(selected => preserveSelection && instances.some(item => item.id === selected) ? selected : instances[0]?.id ?? "");
    setPair(previous => preserveSelection && previous.every(id => instances.some(item => item.id === id)) ? previous
      : [instances[0]?.id ?? "", instances[1]?.id ?? ""]);
    setMechanismId(previous => preserveSelection && current?.document.mechanisms?.some(item => item.id === previous) ? previous : "");
    setProximity(null);
    setLocatedMark(null);
    setPreviewed(false);
    setExploded(null);
    setDragging(false);
    setDragResult(null);
    setIsAgentPreview(false);
    setMesh(null);
    setCurrentMesh(null);
    setEnvelope(null);
    if (!preserveSelection) setFocusedPath("");
    setHistory(await api.json<DocumentRevision[]>(path + "/revisions"));
    if (current) {
      const saved = localStorage.getItem("assembly-representation:" + path + "/" + current.revision);
      const mode = saved === "exact" || saved === "envelope" ? saved
        : current.document.default_representation ?? (current.measurements.instance_count >= 256 ? "envelope" : "exact");
      await displayRepresentation(path, current.revision, mode);
    }
  }

  async function open(id: string) {
    const path = root + "/" + id;
    onOpening?.(true);
    let document:Assembly;
    try {
      document = await api.json<Assembly>(path);
      onOpened?.(document);
    } finally {
      onOpening?.(false);
    }
    setActive(document);
    setDeliveryUpdates(0);
    sceneSelection.reset();
    setChosen("");
    setSourceRevisions([]);
    setSourceRevision(0);
    await load(path, document.current_revision ? await api.json<Revision>(path + `/revisions/${document.current_revision}`) : null, false);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      const document = await api.json<Assembly>(root, { name });
      setAssemblies(await api.json<Assembly[]>(root));
      setName("");
      await open(document.id);
    });
  }

  async function chooseSource(key: string) {
    setChosen(key);
    setSourceRevision(0);
    setSourceRevisions([]);
    if (!key) return;
    await run(async () => {
      const [kind, id] = key.split(":");
      const path = kind === "part" ? "/projects/" + id : root + "/" + id;
      const versions = await api.json<{ revision: number }[]>(path + "/revisions");
      const ids = versions.map(version => version.revision);
      setSourceRevisions(ids);
      setSourceRevision(ids[0] ?? 0);
    });
  }

  function insert(replace: boolean) {
    const choice = sourceChoices.find(item => item.key === chosen);
    if (!choice || !sourceRevision) return;
    const [kind, id] = chosen.split(":");
    const source: Source = kind === "part" ? { kind, project_id: id, revision: sourceRevision }
      : { kind: "assembly", assembly_id: id, revision: sourceRevision };
    if (replace) {
      if (selectedItems.length) update({ ...draft, instances: draft.instances.map(item => selectedItems.includes(item.id)
        ? { ...item, source } : item) });
      return;
    }
    const next: Instance = { id: nextInstance(draft.instances), name: choice.name, source,
      translation: [0, 0, 0], rotation: [0, 0, 0], fixed: !draft.instances.length };
    update({ ...draft, instances: [...draft.instances, next] });
    setSelected(next.id);
  }

  function duplicate() {
    if (draft.instances.length + selectedItems.length > maxDirectInstances) return;
    const instances = [...draft.instances];
    const added: string[] = [];
    for (const original of draft.instances) {
      if (!selectedItems.includes(original.id)) continue;
      const id = nextInstance(instances);
      instances.push({ ...original, id, fixed: false });
      added.push(id);
    }
    update({ ...draft, instances });
    chooseComponents(added, false);
  }

  function edit(next: Instance) {
    update({ ...draft, instances: draft.instances.map(item => item.id === next.id ? next : item) });
  }

  async function renderCandidate(document: Document, base: number, known?: AssemblyMeasurements) {
    const body = { base_revision: base, document };
    const result = queued && active ? await buildPreview<AssemblyMeasurements>(api, projectId,
      { ...body, kind: "assembly", document_id: active.id }, onPreview) : {
      measurements: known ?? (await api.json<{ measurements: AssemblyMeasurements }>(destination + "/preview", body)).measurements,
      artifact: null,
    };
    return { ...result, mesh: await (result.artifact ? api.mesh(result.artifact) : api.mesh(destination + "/preview/mesh", body)) };
  }

  async function preview() {
    const result = await renderCandidate(draft, revision);
    setMesh(result.mesh);
    setMeasurements(result.measurements);
    setPreviewed(true);
    setExploded(null);
    setDragging(false);
    setDragResult(null);
    setIsAgentPreview(false);
  }

  function move(delta: Point3) {
    if (!instance || !position || !canDrag || busy) return;
    const translation = position.map((value, index) => value +
      (dragAxis === "screen" || dragAxis === fields[index] ? delta[index] : 0)) as Point3;
    if (translation.every((value, index) => Math.abs(value - position[index]) < 1e-5)) return;
    void run(async () => {
      const result = await api.json<DragResult>(destination + "/preview/drag", { base_revision: revision, document: draft,
        drag: { instance: instance.id, translation } });
      const data = await api.mesh(destination + "/preview/mesh", { base_revision: revision, document: result.document });
      update(result.document);
      setMesh(data);
      setMeasurements(result.measurements);
      setPreviewed(true);
      setDragResult(result.drag);
    });
  }

  function downloadExploded() {
    if (!exploded) return;
    const url = URL.createObjectURL(new Blob([exploded], { type: "model/gltf-binary" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "assembly-exploded.glb";
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }

  async function save(path: string, data: Document | undefined) {
    const current = await api.json<Revision>(path, { base_revision: revision, command_id: crypto.randomUUID(),
      ...(data ? { document: data } : {}) });
    setDraftCommit(value => value + 1);
    await load(destination, current);
    if (active) onOpened?.({ ...active, current_revision: current.revision });
    setAssemblies(await api.json<Assembly[]>(root));
  }

  function navigate(action: HistoryAction) {
    const local = edits.navigate(action);
    if (local) {
      clearPreview();
      const instances = local.document.instances;
      if (!instances.some(item => item.id === selected)) setSelected(instances[0]?.id ?? "");
      if (local.clean) setDraftCommit(value => value + 1);
    } else if (!dirty) void run(() => save(destination + "/history/" + action, undefined));
  }

  function chooseComponents(ids: string[], additive: boolean) {
    setFocusedPath("");
    const next = sceneSelection.choose(ids, additive, selectedItems);
    if (active) onOpened?.(active, revision, undefined, next);
    setSelected(next.at(-1) ?? "");
    setDragging(false);
    setDragResult(null);
    if (next.length === 2) { setPair([next[0], next[1]]); setMechanismId(""); }
  }

  function focusOccurrence(path: string) {
    setFocusedPath(path);
    if (path) setSelected(path.split("/")[0]);
    if (active) onOpened?.(active, revision, path);
  }

  async function advanceOccurrence(leaf: Leaf, target: number) {
    const current = await api.json<Revision>(destination + "/revisions/" + revision + "/occurrence/advance", {
      command_id: crypto.randomUUID(), path: leaf.path, part_id: leaf.project_id, from_revision: leaf.revision, to_revision: target,
    });
    if (active) onOpened?.({ ...active, current_revision: current.revision }, current.revision, leaf.path.join("/"));
    await load(destination, current);
    setDraftCommit(value => value + 1);
    setAssemblies(await api.json<Assembly[]>(root));
  }

  function queueDelivery(revision: number, format: ExportFormat) {
    return run(async () => {
      if (!active) return;
      await enqueueDocumentExport(api, projectId, "assembly", active.id, revision, format);
      setDeliveryUpdates(value => value + 1);
    });
  }

  return <div className="assembly-workbench">
    <aside className="assembly-explorer">
      <div className="section-head"><h2>装配文档</h2><button disabled={busy} onClick={() => void run(async () => {
        const [documents, sources] = await Promise.all([api.json<Assembly[]>(root), api.json<Project[]>(`/projects/${projectId}/part-sources`)]);
        setAssemblies(documents); setParts(sources);
      })}>刷新来源</button></div>
      {editable && <form className="create" onSubmit={create}>
        <input aria-label="新装配名称" placeholder="装配名称" value={name} required disabled={busy}
          onChange={event => setName(event.target.value)} />
        <button disabled={busy}>新建装配</button>
      </form>}
      {assemblies.length > 0 && <select aria-label="打开装配" disabled={busy} value={active?.id ?? ""}
        onChange={event => void run(() => open(event.target.value))}>
        <option value="" disabled>选择装配</option>
        {assemblies.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>}
      {active && <>
        {editable && <DraftRecovery key={"draft-" + destination} token={token} endpoint={destination + "/draft"}
          document={draft} revision={revision} dirty={dirty} disabled={busy} committed={draftCommit} restore={update} />}
        <h2>组件树</h2>
        <SceneSelectionTools model={sceneSelection} selection={selectedItems} available={instanceIds} disabled={busy || !mesh} />
        <ul className="feature-list">{draft.instances.filter(item => sceneSelection.matches(item.name + " " + item.id)).map(item => <li key={item.id}>
          <button aria-pressed={selectedItems.includes(item.id)} disabled={busy}
            onClick={event => chooseComponents([item.id], event.shiftKey)}>
            <span>{item.name}</span><small>{item.id}{sceneSelection.hidden.includes(item.id) ? " · 已隐藏" : ""}</small>
          </button></li>)}</ul>
        {!!revision && <AssemblyOccurrences key={destination + revision} api={api}
          endpoint={destination + "/revisions/" + revision} disabled={busy || dirty || previewed} show={setIsolated}
          focused={focusedPath} focus={focusOccurrence} parts={parts} isolated={!!isolated} openSource={onOpenPart}
          advance={editable ? (leaf, target) => void run(() => advanceOccurrence(leaf, target)) : undefined} />}
        <h2>装配修订</h2>
        <ul className="revision-list">{history.map(item => <li key={item.revision}>
          <span>修订 {item.revision}{item.navigation_action ? ` · ${item.navigation_action === "undo" ? "撤销" : "重做"}` : ""}</span>
          {item.revision === revision ? <small>当前</small> :
            <button disabled={busy} onClick={() => void run(async () => {
              if (editable) await save(destination + `/revisions/${item.revision}/restore`, undefined);
              else await load(destination, await api.json<Revision>(destination + `/revisions/${item.revision}`));
            })}>{editable ? "恢复" : "查看"}</button>}
        </li>)}</ul>
      </>}
    </aside>
    <section className="assembly-sheet" aria-label="装配工作台">
      {error && <p role="alert" className="error">{error}</p>}
      {active ? <>
        <div className="tools">
          <h2>{active.name}</h2>
          {!!revision && <label>总装表示<select aria-label="总装表示" value={representation} disabled={busy || dirty || previewed || isAgentPreview}
            onChange={event => {
              const mode = event.target.value as Representation;
              void run(async () => {
                await displayRepresentation(destination, revision, mode);
                setIsolated(null); setExploded(null); setMechanismView(null);
                localStorage.setItem("assembly-representation:" + destination + "/" + revision, mode);
              });
            }}><option value="exact">精确几何</option><option value="envelope">轻量外包络</option></select></label>}
          <span role="status" className="saved-state">{busy ? "执行中" : exploded ? "爆炸视图" : previewed ? "装配预览" : dirty ? "有未提交修改" :
            revision ? `已保存 · 装配修订 ${revision}` : ""}</span>
          {editable && <>
            <button disabled={busy || !(edits.canUndo || (!dirty && activeHistory?.undo_revision))}
              onClick={() => navigate("undo")}>撤销</button>
            <button disabled={busy || !(edits.canRedo || (!dirty && activeHistory?.redo_revision))}
              onClick={() => navigate("redo")}>重做</button>
            <button disabled={busy || !draft.instances.length} onClick={() => void run(preview)}>预览装配</button>
            <button className="primary" disabled={busy || !dirty || !draft.instances.length}
              onClick={() => void run(() => save(destination + "/revisions", draft))}>保存装配修订</button>
          </>}
        </div>
        <div className="view-layout">
          <Viewport key={active.id + (isolated ? "-isolated" : "")} mesh={isolated ?? exploded ?? mechanismView?.mesh ?? mesh}
            guideLines={!isolated && !exploded && !mechanismView && !envelopeVisible ? reachLines : undefined}
            orientation={!isolated && !exploded && !mechanismView ? annotationOrientation : undefined}
            marks={mechanismView ? mechanismView.points.map((position, i) => ({ id: "collision-" + i, text: "干涉位置", position })) :
              !isolated && !exploded ? locatedMark ? [{ id: locatedMark.id, text: "总装标注", position: locatedMark.position_mm }] :
                locatedLine ? [
                  { id: locatedLine.id + "-start", text: locatedLine.id + " 起点", position: locatedLine.first.point_mm },
                  { id: locatedLine.id + "-end", text: locatedLine.id + " 终点", position: locatedLine.second.point_mm },
                ] : viewMarkers : undefined}
            items={busy || isAgentPreview || isolated ? undefined : {
            names: envelopeVisible && envelope ? Object.fromEntries(envelope.boxes.map(box => [box.path.join("/"), box.name]))
              : Object.fromEntries(draft.instances.map(item => [item.id, item.name])),
            selected: envelopeVisible && focusedPath ? [focusedPath] : selectedItems,
            hidden: envelopeVisible && envelope ? envelope.boxes.filter(box => sceneSelection.hidden.includes(box.path[0])).map(box => box.path.join("/"))
              : sceneSelection.hidden, through: sceneSelection.through, choose: (ids, additive) => {
                if (envelopeVisible && ids.length === 1) focusOccurrence(ids[0]);
                else chooseComponents(envelopeVisible ? [...new Set(ids.map(id => id.split("/")[0]))] : ids, additive);
              },
          }} drag={!isolated && dragging && canDrag && position && !busy ? {
            origin: position, move, hint: "按住主键拖动，松开后按约束求解选中组件。",
          } : undefined} />
          <aside className="inspector">
            {editable && !!revision && <label>默认打开表示<select aria-label="默认打开表示" value={draft.default_representation ?? "auto"} disabled={busy}
              onChange={event => update({ ...draft, default_representation: event.target.value === "auto" ? undefined : event.target.value as Representation })}>
              <option value="auto">按装配规模</option><option value="exact">精确几何</option><option value="envelope">轻量外包络</option>
            </select></label>}
            {envelopeVisible && envelope && <section aria-label="外包络量测">
              <h2>外包络</h2>
              <p>{envelope.leaf_count} 个叶实例 · 包围盒体积合计超出精确体积 {number.format(envelope.sum_excess_mm3)} mm³</p>
              <p>负向外扩 X / Y / Z　{envelope.outward_minus_mm.map(value => number.format(value)).join(" / ")} mm</p>
              <p>正向外扩 X / Y / Z　{envelope.outward_plus_mm.map(value => number.format(value)).join(" / ")} mm</p>
              {envelope.includes_route_bound && <p>布置件使用总装边界包围盒。</p>}
              <button disabled={busy} onClick={() => void run(() => api.download(destination + "/revisions/" + revision + "/envelope/step",
                "assembly-envelope-r" + revision + ".step"))}>下载外包络 STEP</button>
            </section>}
            {editable && <>
            <h2>组件来源</h2>
            <select aria-label="组件来源" value={chosen} disabled={busy} onChange={event => void chooseSource(event.target.value)}>
              <option value="">选择已保存的零件或装配</option>
              {sourceChoices.map(choice => <option key={choice.key} value={choice.key}>{choice.label}</option>)}
            </select>
            {sourceRevisions.length > 0 && <select aria-label="组件来源修订" value={sourceRevision} disabled={busy}
              onChange={event => setSourceRevision(Number(event.target.value))}>
              {sourceRevisions.map(item => <option key={item} value={item}>修订 {item}</option>)}
            </select>}
            <div className="history-actions">
              <button disabled={busy || !sourceRevision || draft.instances.length >= maxDirectInstances} onClick={() => insert(false)}>插入组件</button>
              <button disabled={busy || !sourceRevision || !selectedItems.length} onClick={() => insert(true)}>替换选中组件</button>
              <button disabled={busy || !selectedItems.length || draft.instances.length + selectedItems.length > maxDirectInstances}
                onClick={duplicate}>复制选中组件</button>
            </div>
            <StandardParts key={"catalog-" + active.id} api={api} disabled={busy || draft.instances.length >= maxDirectInstances}
              action="插入标准件" apply={selection => run(async () => {
                const part = await api.json<CatalogPart>("/catalog/standard-parts", selection);
                setParts(previous => [part, ...previous.filter(item => item.id !== part.id)]);
                const next: Instance = { id: nextInstance(draft.instances), name: part.name,
                  source: { kind: "part", project_id: part.id, revision: part.source_revision },
                  translation: [0, 0, 0], rotation: [0, 0, 0], fixed: !draft.instances.length,
                };
                update({ ...draft, instances: [...draft.instances, next] });
                setSelected(next.id);
              })} />
            </>}
            <EnterpriseFasteners key={"company-"+destination} api={api} project={projectId} disabled={busy || !editable}
              selectedPart={instance?.source.kind==="part" ? instance.source : undefined}
              selectedOrigin={measurements?.bom.find(b=>instance?.source.kind==="part" && b.project_id===instance.source.project_id && b.revision===instance.source.revision)?.catalog_origin}
              apply={(part,replace)=>{
                setParts(previous=>[part,...previous.filter(p=>p.id!==part.id)]);
                const source:Source={kind:"part",project_id:part.id,revision:part.source_revision};
                if(replace && instance){
                  update({...draft,instances:draft.instances.map(i=>i.id===instance.id ? {...i,source,name:part.name} : i)});
                } else {
                  const next:Instance={id:nextInstance(draft.instances),name:part.name,source,translation:[0,0,0],rotation:[0,0,0],fixed:!draft.instances.length};
                  update({...draft,instances:[...draft.instances,next]});setSelected(next.id);
                }
              }}/>
            {instance && <section className="assembly-inspector-section" aria-label="组件位置">
              <h2>{instance.id}</h2>
              <p className="selection">{activeSource?.label ?? instance.source.kind}
                {` · 修订 ${instance.source.revision}`}</p>
              {activeSource && instance.source.revision < activeSource.latest && <div className="history-actions">
                <span>来源已有修订 {activeSource.latest}</span>
                {editable && <button type="button" disabled={busy} onClick={() => edit({ ...instance,
                  source: { ...instance.source, revision: activeSource.latest } })}>采用新来源修订</button>}
              </div>}
              <label>组件名称<input value={instance.name} disabled={busy || !editable} onChange={event => edit({ ...instance, name: event.target.value })} /></label>
              {instance.source.kind === "assembly" && <AssemblyMateDrives key={instance.id} api={api}
                peers={draft.instances.filter(item => item.id !== instance.id)}
                sourcePath={root + "/" + instance.source.assembly_id + "/revisions/" + instance.source.revision}
                values={instance.mate_drives ?? {}} disabled={busy || !editable} change={values => edit({ ...instance,
                  mate_drives: Object.keys(values).length ? values : undefined })} />}
              {instance.source.kind === "part" && instance.mate_drives && <button disabled={busy || !editable}
                onClick={() => edit({ ...instance, mate_drives: undefined })}>移除旧子装配驱动</button>}
              <label className="feature-check"><input type="checkbox" checked={!!instance.color} disabled={busy || !editable} onChange={event =>
                edit({ ...instance, color: event.target.checked ? [0.3, 0.55, 0.7, 1] : undefined })} />自定义组件颜色</label>
              {instance.color && <label>组件颜色<input type="color" disabled={busy || !editable}
                value={"#" + instance.color.slice(0, 3).map(channel => Math.round(channel * 255).toString(16).padStart(2, "0")).join("")}
                onChange={event => {
                  const rgb = event.target.value.slice(1).match(/../g)?.map(channel => Number.parseInt(channel, 16) / 255);
                  if (rgb?.length === 3) edit({ ...instance, color: [rgb[0], rgb[1], rgb[2], instance.color![3]] });
                }} /></label>}
              <label className="feature-check"><input type="checkbox" checked={instance.fixed ?? false} disabled={busy || !editable}
                onChange={event => edit({ ...instance, fixed: event.target.checked })} />固定组件</label>
              {(["translation", "rotation"] as const).map(kind => <div key={kind} className="assembly-vector">
                {instance[kind].map((value, axis) => <label key={axis}>
                  {kind === "rotation" ? "转角 " : "位移 "}{fields[axis]} {kind === "rotation" ? "°" : "mm"}
                  <input type="number" step="any" disabled={busy || !editable} value={value} onChange={event => {
                    if (!Number.isFinite(event.target.valueAsNumber)) return;
                    const next: Point3 = [...instance[kind]];
                    next[axis] = event.target.valueAsNumber;
                    edit({ ...instance, [kind]: next });
                  }} />
                </label>)}
              </div>)}
              {(previewed || !dirty) && measurements?.placements?.[instance.id] && <p className="selection">
                求解位置 · {measurements.placements[instance.id].translation.map(value => number.format(value)).join(", ")} mm
              </p>}
              {editable && !instance.fixed && <div className="assembly-inspector-section">
                <label>拖动方向<select aria-label="拖动方向" value={dragAxis} disabled={busy}
                  onChange={event => setDragAxis(event.target.value as typeof dragAxis)}>
                  <option value="screen">屏幕平面</option>{fields.map(axis => <option key={axis}>{axis}</option>)}
                </select></label>
                <button disabled={busy || !canDrag} aria-pressed={dragging} onClick={() => {
                  setDragging(!dragging); setDragResult(null);
                }}>{dragging ? "退出拖动" : "拖动组件"}</button>
                {dragResult && <p role="status">已求解拖动 · {dragResult.solved.map(value => number.format(value)).join(", ")} mm
                  {dragResult.distance_mm > 0.001 ? ` · 约束限制偏差 ${number.format(dragResult.distance_mm)} mm` : ""}</p>}
              </div>}
              {editable && <button disabled={busy || !!requiredBy.length} onClick={() => {
                update({ ...draft, instances: draft.instances.filter(item => item.id !== selected),
                  mates: draft.mates?.filter(mate => mate.first.instance !== selected && mate.second.instance !== selected) });
                setSelected("");
              }}>移除选中组件</button>}
              {editable && !!requiredBy.length && <p>{requiredBy.join("、")} 引用了该组件。先移除引用，再移除组件。</p>}
            </section>}
            {draft.instances.length >= 2 && <AssemblyMates key={"mates-" + active.id} instances={draft.instances} mates={draft.mates ?? []}
              disabled={busy || !editable} diagnostics={previewed || !dirty ? measurements?.constraints : undefined}
              change={mates => update({ ...draft, mates })} />}
            {!!draft.instances.length && <AssemblyDrilling key={destination + "/" + revision} api={api} endpoint={destination}
              revision={revision} draft={draft} busy={busy} reports={previewed || !dirty ? measurements?.drilling : undefined}
              update={editable && revision === (assemblies.find(item => item.id === active.id)?.current_revision ?? active.current_revision)
                ? drilling => update({ ...draft, drilling }) : undefined} />}
            {draft.instances.length > 0 && <ToleranceStacks key={"stacks-" + active.id}
              components={draft.instances} items={draft.tolerance_stacks ?? []} disabled={busy || !editable}
              reports={previewed || !dirty ? measurements?.tolerance_stacks : undefined}
              onChange={tolerance_stacks => update({ ...draft, tolerance_stacks })} />}
            {draft.instances.length > 1 && <RoutingPanel key={"routes-" + active.id} components={draft.instances}
              items={draft.routes ?? []} reports={previewed || !dirty ? measurements?.routes : undefined} disabled={busy || !editable}
              circuits={draft.harness_circuits ?? []} circuitReports={previewed || !dirty ? measurements?.harness_circuits : undefined}
              changeCircuits={harness_circuits => update({ ...draft, harness_circuits })}
              downloadBoard={!revision || dirty || previewed ? undefined : id=>void run(()=>api.download(
                destination+"/revisions/"+revision+"/harness/"+id+"/formboard.dxf",id+"-r"+revision+"-formboard.dxf"))}
              change={routes => update({ ...draft, routes })} assembly={active.id} revision={revision} dirty={dirty} />}
            {((draft.routes?.length ?? 0) > 0 || (draft.schematics?.length ?? 0) > 0) &&
              <RoutingSchematic key={destination} api={api} path={destination} revision={revision}
                routes={draft.routes ?? []} diagrams={draft.schematics ?? []}
                reports={previewed || !dirty ? measurements?.schematics : undefined} disabled={busy || !editable} saved={revision > 0 && !dirty && !previewed}
                change={schematics => update({ ...draft, schematics })}
              locate={line => { applyAnnotationView(null); setLocatedLine(line); }} />}
            <RenderScenes key={"studio-"+destination} api={api} path={destination} revision={revision}
              scenes={draft.render_scenes ?? []} instances={draft.instances} selected={selected}
              size={measurements?.size} minimum={measurements?.minimum} saved={revision>0 && !dirty && !previewed}
              editable={editable && !busy} run={run} change={render_scenes=>update({...draft,render_scenes})}/>
            <ReachStudies key={"reach-"+destination} instances={draft.instances} selected={selected} studies={draft.reach_studies ?? []}
              reports={previewed || !dirty ? measurements?.reach_studies : undefined} editable={editable && !busy}
              saved={revision>0 && !dirty && !previewed} change={reach_studies=>update({...draft,reach_studies})} show={setReachLines}
              download={id=>void run(()=>api.download(destination+"/revisions/"+revision+"/reach/"+id+".json",id+"-r"+revision+".json"))}/>
            <SupplierReleases key={"supplier-"+destination} api={api} path={destination} project={projectId} revision={revision} plans={draft.supplier_releases ?? []}
              saved={revision>0 && !dirty && !previewed} editable={editable && !busy} run={run}
              change={supplier_releases=>update({...draft,supplier_releases})}/>
            {draft.instances.length >= 2 && <details className="assembly-inspector-section">
              <summary>组件爆炸视图</summary>
              <label>爆炸方向<select aria-label="爆炸方向" value={explosion.axis} disabled={busy} onChange={event => {
                setExplosion({ ...explosion, axis: event.target.value as Axis }); setExploded(null);
              }}>{fields.map(axis => <option key={axis}>{axis}</option>)}</select></label>
              <label>最小组件间距 mm<input type="number" step="any" min={0} max={10000} value={explosion.spacing} disabled={busy}
                onChange={event => {
                  if (Number.isFinite(event.target.valueAsNumber)) {
                    setExplosion({ ...explosion, spacing: event.target.valueAsNumber }); setExploded(null);
                  }
                }} /></label>
              <div className="history-actions">
                <button disabled={busy || (!editable && revision !== active.current_revision) || isAgentPreview ||
                  explosion.spacing < 0 || explosion.spacing > 10000} onClick={() => void run(async () => {
                  setDragging(false);
                  setExploded(await api.mesh(destination + "/preview/exploded", { base_revision: revision, document: draft, explosion }));
                })}>查看爆炸视图</button>
                {exploded && <>
                  <button disabled={busy} onClick={() => setExploded(null)}>恢复装配视图</button>
                  <button disabled={busy} onClick={downloadExploded}>下载爆炸视图 GLB</button>
                </>}
              </div>
            </details>}
            {!!draft.instances.length && <AssemblyManufacturingMarks key={destination} api={api} endpoint={destination} revision={revision}
              draft={draft} busy={busy} reports={dirty && !previewed ? undefined : measurements?.manufacturing_marks}
              update={editable && revision === (assemblies.find(item => item.id === active.id)?.current_revision ?? active.current_revision)
                ? marks => update({ ...draft, manufacturing_marks: marks }) : undefined}
              locate={mark => { applyAnnotationView(null); setLocatedMark(mark); }} />}
            {!!draft.manufacturing_marks?.length && <AssemblyAnnotationViews key={"views-" + destination} views={draft.annotation_views ?? []}
              marks={draft.manufacturing_marks} active={annotationView?.id} apply={applyAnnotationView} busy={busy}
              update={editable && revision === (assemblies.find(item => item.id === active.id)?.current_revision ?? active.current_revision)
                ? views => update({ ...draft, annotation_views: views }) : undefined} />}
            {revision > 0 && <AssemblyConfigurations key={"configuration-" + destination} api={api} endpoint={destination}
              revision={revision} revisionChoices={history.map(item => item.revision)} draft={draft} projectId={projectId} parts={parts}
              children={assemblies.filter(item => item.id !== active.id)} busy={busy}
              editable={editable && !dirty && revision === (assemblies.find(item => item.id === active.id)?.current_revision ?? active.current_revision)}
              preview={async candidate => {
                const previewMesh = await api.mesh(destination + "/preview/mesh", { base_revision: revision, document: candidate.document });
                applyAnnotationView(null);
                setMesh(previewMesh); setMeasurements(candidate.measurements); setPreviewed(true); setIsAgentPreview(true);
                setDragging(false); setDragResult(null);
              }} commit={input => run(async () => {
                const result = await api.json<Revision>(destination + "/configuration", input);
                setDraftCommit(value => value + 1);
                await load(destination, result);
                setAssemblies(await api.json<Assembly[]>(root));
                onOpened?.({ ...active, current_revision: result.revision });
              })} clear={clearPreview} />}
            {measurements && <section className="measurements" aria-label="装配测量与明细">
              {Object.entries(measurements.external_drives ?? {}).map(([path, drive]) => <p key={path}>
                {path} · 求解间隙 {number.format(drive.resolved_gap_mm)} mm · 平面残差 {number.format(Math.abs(drive.residual_mm))} mm</p>)}
              {measurements.subassembly_bom?.map(row => <p key={row.assembly_id + "/" + row.revision}>
                子装配 · {row.name} · 修订 {row.revision} · 数量 {row.quantity}</p>)}
              <h2>{previewed ? "装配预览测量" : "装配修订测量"}</h2>
              <dl><div><dt>外形</dt><dd>{measurements.size.map(value => number.format(value)).join(" × ")} mm</dd></div>
                <div><dt>组件数</dt><dd>{measurements.instance_count}</dd></div></dl>
              <h2>物料明细</h2>
              <table><thead><tr><th scope="col">零件</th><th scope="col">修订</th><th scope="col">数量</th></tr></thead>
                <tbody>{measurements.bom.map(row => <tr key={`${row.project_id}/${row.revision}`}>
                  <td>{row.name}{row.catalog_origin && <small> · {row.catalog_origin.catalog} 版 {row.catalog_origin.edition} · 件号 {row.part_number}</small>}</td><td>{row.revision}</td><td>{row.quantity}</td>
                </tr>)}</tbody></table>
            </section>}
            {editable && <AssemblyAgent key={"agent-" + active.id} token={token} endpoint={destination} revision={revision} draft={draft}
              selected={selected} disabled={busy} dirty={dirty} activeProposal={activeProposal}
              queueDelivery={queued ? queueDelivery : undefined}
              preview={proposal => run(async () => {
                const summary = proposal.measurements?.measurements;
                if (!proposal.document || !summary) return;
                const result = await renderCandidate(proposal.document, proposal.base_revision, summary);
                setMesh(result.mesh); setMeasurements(result.measurements); setPreviewed(true); setIsAgentPreview(true);
                setExploded(null); setDragging(false); setDragResult(null);
              })}
              confirm={proposal => run(async () => {
                const result = await api.json<Revision>(destination + "/agent/proposals/" + proposal.id + "/apply", {
                  command_id: crypto.randomUUID(),
                });
                setDraftCommit(value => value + 1);
                await load(destination, result);
                setAssemblies(await api.json<Assembly[]>(root));
              })}
              discard={() => {
                setMesh(currentMesh); setMeasurements(committedMeasurements); setPreviewed(false); setIsAgentPreview(false);
              }} />}
            {revision > 0 && <section className="assembly-inspector-section" aria-label="装配交付">
              <div className="export-controls">
                <select aria-label="装配导出格式" value={format} disabled={busy} onChange={event => setFormat(event.target.value as ExportFormat)}>
                  <option value="step">STEP</option><option value="iges">IGES</option>
                  <option value="stl">STL</option><option value="glb">GLB</option>
                </select>
                <button disabled={busy} onClick={() => void run(() => api.download(
                  destination + `/revisions/${revision}/export/${format}`, `assembly-${revision}.${format}`,
                ))}>下载装配</button>
                {queued && editable && <button disabled={busy} onClick={() => void queueDelivery(revision, format)}>后台导出装配</button>}
              </div>
              {queued && <DocumentExports key={"delivery-" + active.id} token={token} project={projectId} document={active.id}
                update={deliveryUpdates} editable={editable} />}
              {!dirty && <SectionPanel key={destination + revision} api={api} endpoint={destination + `/revisions/${revision}`}
                components={draft.instances} disabled={busy} />}
              {!!definitions.length && <div className="inspection-form">
                <label>已保存机构<select aria-label="已保存机构" value={activeMechanism?.id ?? ""} disabled={busy} onChange={event => {
                  const id = event.target.value;
                  const motion = definitions.find(item => item.id === id)?.motion;
                  setMechanismId(id); setMechanismView(null); setProximity(null);
                  if (motion) setPair([motion.first, motion.second]);
                }}>
                  <option value="">新机构</option>
                  {definitions.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
                </select></label>
                {editable && activeMechanism && <button disabled={busy} onClick={() => {
                  update({ ...draft, mechanisms: definitions.filter(item => item.id !== activeMechanism.id) });
                  setMechanismId("");
                }}>移除机构定义</button>}
              </div>}
              {!dirty && draft.instances.length >= 2 && <>
                <h2>空间检查</h2>
                <ServicePathPanel key={destination+revision+"-service-paths"} api={api} endpoint={destination+`/revisions/${revision}`}
                  components={draft.instances} paths={draft.service_paths ?? []} reports={measurements?.service_paths} editable={editable && !busy}
                  save={path=>{
                    const paths=draft.service_paths ?? [];
                    update({...draft, service_paths:paths.some(p=>p.id===path.id) ? paths.map(p=>p.id===path.id ? path:p) : [...paths,path]});
                  }} remove={id=>update({...draft,service_paths:(draft.service_paths ?? []).filter(p=>p.id!==id)})}
                  show={(mesh,points)=>{if(mesh) {setIsolated(null);setExploded(null);} setMechanismView(mesh ? {mesh,points}:null);}}/>
                {pair.map((id, index) => <select aria-label={`检查组件 ${index + 1}`} key={index} value={id} disabled={busy}
                  onChange={event => {
                    const next: [string, string] = [...pair];
                    next[index] = event.target.value;
                    setPair(next); setMechanismId(""); setProximity(null); setMechanismView(null);
                  }}><option value="">选择组件</option>
                  {draft.instances.map(item => <option key={item.id} value={item.id}>{item.name} · {item.id}</option>)}
                </select>)}
                <button disabled={busy || !pair[0] || !pair[1] || pair[0] === pair[1]} onClick={() => void run(async () =>
                  setProximity(await api.json<Proximity>(destination + `/revisions/${revision}/proximity`, { first: pair[0], second: pair[1] }))
                )}>检查干涉与间隙</button>
                {proximity && <dl role="status"><div><dt>结果</dt><dd>{proximityStatus[proximity.status]}</dd></div>
                  <div><dt>最小间隙</dt><dd>{number.format(proximity.gap_mm)} mm</dd></div>
                  <div><dt>干涉体积</dt><dd>{number.format(proximity.overlap_mm3)} mm³</dd></div>
                  {proximity.points.map((point, index) => <div key={index}><dt>位置 {index + 1}</dt><dd>{point.map(value => number.format(value)).join(", ")} mm</dd></div>)}
                </dl>}
                <MotionPanel key={destination + revision + pair.join("/")} api={api} endpoint={destination + `/revisions/${revision}`}
                  pair={pair} disabled={busy} />
                <ContactStudy key={destination + revision + "-contact"} api={api} endpoint={destination + `/revisions/${revision}`}
                  components={draft.instances} disabled={busy} />
                <NonlinearContactStudy key={`${active.id}-${revision}-contact-fe`} api={api} project={projectId} assembly={active.id}
                  revision={revision} components={draft.instances} editable={editable && !busy} />
                {pair[0] && pair[1] && pair[0] !== pair[1] && <MechanismPanel
                  key={destination + revision + pair.join("/") + "-mechanism-" + (activeMechanism?.id ?? "")}
                  api={api} endpoint={destination + `/revisions/${revision}`}
                  components={draft.instances} pair={pair} disabled={busy} definition={activeMechanism}
                  save={editable && (activeMechanism || definitions.length < 16) ? (name, motion) => {
                    const next = { id: activeMechanism?.id ?? "mechanism-" + crypto.randomUUID(), name, motion };
                    update({ ...draft, mechanisms: activeMechanism ? definitions.map(item => item.id === next.id ? next : item) : [...definitions, next] });
                    setMechanismId(next.id);
                  } : undefined} show={(view, points) => {
                    if (view) { setIsolated(null); setExploded(null); }
                    setMechanismView(view ? { mesh: view, points } : null);
                  }} />}
              </>}
            </section>}
          </aside>
        </div>
      </> : <div className="empty"><h1>装配设计</h1><p>新建装配，从已保存修订插入零件和子装配。</p></div>}
    </section>
  </div>;
}
