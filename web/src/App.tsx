import { useEffect, useMemo, useRef, useState } from "react";
import { GeometrySets } from "./GeometrySets";
import { MoldEquipmentReport } from "./MoldEquipmentReport";
import { PlyPlacement } from "./PlyPlacement";
import { ScanInspection, ScanPatchInspection } from "./ScanCylinderEditor";
import type { FormEvent } from "react";
import { Api, CadRequestError, developedPatterns } from "./api";
import { AgentPanel } from "./AgentPanel";
import { ChangeBranches, type BranchMode, type BranchSnapshot } from "./ChangeBranches";
import { AnalysisWorkbench } from "./AnalysisWorkbench";
import { AssemblyWorkbench } from "./AssemblyWorkbench";
import { DatumEditor } from "./DatumEditor";
import { clearComposerJournals } from "./ConversationDraft";
import { DesignConversation } from "./DesignConversation";
import type { AssemblyHandoff, DesignDestination, PartHandoff } from "./DesignConversation";
import { Configurations, DesignChecks, MaterialSettings } from "./DesignSettings";
import { DesignExperiments } from "./DesignExperiments";
import { DrawingWorkbench } from "./DrawingWorkbench";
import { DraftRecovery } from "./DraftRecovery";
import { buildPreview, PreviewJobs } from "./PreviewJobs";
import { ProjectTemplates } from "./ProjectTemplates";
import { CommandSearch } from "./CommandSearch";
import type { WorkspaceCommand } from "./CommandSearch";
import { FeatureEditor, editableFeature } from "./FeatureEditor";
import { FeatureRecognition } from "./FeatureRecognition";
import { FeatureTemplates } from "./FeatureTemplates";
import { FlatPatternView } from "./FlatPatternView";
import { InspectionWorkbench } from "./InspectionWorkbench";
import { LinkedPlanes } from "./LinkedPlanes";
import { formatMark, ManufacturingMarks } from "./ManufacturingMarks";
import { MachiningPanel } from "./MachiningPanel";
import { LayoutPanel } from "./LayoutPanel";
import { TurningPanel } from "./TurningPanel";
import { SurfaceEditor } from "./SurfaceEditor";
import type { SurfaceCapture } from "./SurfaceEditor";
import { ParameterEditor } from "./ParameterEditor";
import { Publications } from "./Publications";
import { ProjectTeam } from "./ProjectTeam";
import { ReadOnlyPart } from "./ReadOnlyPart";
import { SceneSelectionTools, useSceneSelection } from "./SceneSelectionTools";
import { StandardParts } from "./StandardParts";
import type { AgentProposal, ConstrainedSketch, Document, EdgeSelection, ExportFormat, ExportJob, FacePick, FaceSelection, PickedSurface, Feature,
  Measurements, Point3, Project, Revision, RevisionSummary, SketchSolution, SourceFormat } from "./api";
import { addFeature, addGeometrySource, canSupplySolid, emptyDocument, faceLabel, surfaceTypeName, isDatum, isSketch, isSurfaceTool, kinds, mountingPlate,
  newConstrainedSketch, nextFeatureId, sourceExtensions } from "./model";
import { SketchEditor } from "./SketchEditor";
import { Viewport } from "./Viewport";

const tokenKey = "vibecatia-token";
const exportState = { queued: "排队", running: "处理中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });

function Connect({ connect }: { connect: (token: string) => void }) {
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError("");
    try {
      await new Api(token.trim()).json("/projects");
      connect(token.trim());
    } catch (error) {
      setError(error instanceof Error ? error.message : String(error));
    } finally {
      setPending(false);
    }
  }
  return <main className="connect">
    <form onSubmit={submit} className="connect-sheet">
      <Mark />
      <h1>打开工作台</h1>
      <label htmlFor="token">访问令牌</label>
      <input id="token" type="password" autoComplete="off" required value={token}
        onChange={(event) => setToken(event.target.value)} />
      {error && <p role="alert" className="error">{error}</p>}
      <button className="primary" disabled={pending} type="submit">进入项目</button>
    </form>
  </main>;
}

function Mark() {
  return <span className="mark">
    <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <path d="M3.5 5.5 10 2l6.5 3.5V14L10 18l-6.5-4V5.5Zm0 0L10 9l6.5-3.5M10 9v9"
        stroke="currentColor" strokeWidth="1.35" strokeLinejoin="round" />
    </svg>
    VibeCATIA
  </span>;
}

function Workbench({ token, disconnect }: { token: string; disconnect: () => void }) {
  const api = useMemo(() => new Api(token), [token]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [branchMode, setBranchMode] = useState<BranchMode | null>(null);
  const [parts, setParts] = useState<Project[]>([]);
  const [partName, setPartName] = useState("");
  const workspaceProject = project?.parent_project_id ?? project?.id;
  const groupProject = project?.parent_project_id ? parts.find(part => part.id === workspaceProject) ?? null : project;
  const canEditProject = project?.role !== "viewer";
  const [name, setName] = useState("");
  const partSources = [...new Map([...projects, ...parts].map(item => [item.id, item])).values()];
  const [workspace, setWorkspace] = useState<"conversation" | "part" | "assembly" | "drawing" | "analysis" | "inspection">("conversation");
  const [assemblyVisited, setAssemblyVisited] = useState(false);
  const [initialAssembly, setInitialAssembly] = useState("");
  const [drawingVisited, setDrawingVisited] = useState(false);
  const [initialDrawing, setInitialDrawing] = useState("");
  const [analysisVisited, setAnalysisVisited] = useState(false);
  const [draft, setDraft] = useState<Document>(emptyDocument);
  const effectiveParameters = { ...draft.parameters, ...(draft.configurations?.[draft.active_configuration ?? ""] ?? {}) };
  const baseline = useRef<Document>(draft);
  const [draftHistory, setDraftHistory] = useState<{ previous: Document[]; next: Document[] }>({ previous: [], next: [] });
  const [history, setHistory] = useState<RevisionSummary[]>([]);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState("");
  const sceneSelection = useSceneSelection();
  const [sketchEditing, setSketchEditing] = useState<ConstrainedSketch | null>(null);
  const [featureEditing, setFeatureEditing] = useState<Feature | "new" | "fillet" | "chamfer" | "draft" | null>(null);
  const [datumEditing, setDatumEditing] = useState<Feature | "new" | null>(null);
  const [surfaceEditing, setSurfaceEditing] = useState<Feature | "new" | null>(null);
  const [surfaceCapture, setSurfaceCapture] = useState<SurfaceCapture | "idle" | null>(null);
  const [picking, setPicking] = useState<"face" | "edge" | "machining" | null>(null);
  const machiningCapture = useRef<((point: Point3, source?: string) => void) | null>(null);
  const [pickedFace, setPickedFace] = useState<FaceSelection | PickedSurface | null>(null);
  const faceSelection = pickedFace && "reference" in pickedFace ? pickedFace : null;
  const curvedFace = pickedFace && "surface" in pickedFace ? pickedFace : null;
  const [edgeSelection, setEdgeSelection] = useState<EdgeSelection | null>(null);
  const [manualSelection, setManualSelection] = useState<PartHandoff["selections"]>([]);
  const [handoff, setHandoff] = useState<PartHandoff>();
  const [assemblyHandoff, setAssemblyHandoff] = useState<AssemblyHandoff>();
  const [openingAssembly, setOpeningAssembly] = useState(false);
  const openedAssembly = useRef<AssemblyHandoff | undefined>(undefined);
  const [sketchEdge, setSketchEdge] = useState<EdgeSelection["reference"]>();
  const [previewRequests, setPreviewRequests] = useState(0);
  const [searching, setSearching] = useState(false);
  const announcePreview = () => setPreviewRequests(value => value + 1);
  const [showFlat, setShowFlat] = useState(false);
  const [mesh, setMesh] = useState<ArrayBuffer | null>(null);
  const [committedMesh, setCommittedMesh] = useState<ArrayBuffer | null>(null);
  const [measurements, setMeasurements] = useState<Measurements | null>(null);
  const [committedMeasurements, setCommittedMeasurements] = useState<Measurements | null>(null);
  const [isPreview, setIsPreview] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [draftCommit, setDraftCommit] = useState(0);
  const [isLoading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [diagnosticEdges, setDiagnosticEdges] = useState<Point3[][]>([]);
  const [showCage, setShowCage] = useState(false);
  const [featureMarker, setFeatureMarker] = useState<{ project: string; feature: string; revision: number; point: Point3; text: string; paths?:Point3[][] } | null>(null);
  const [definition, setDefinition] = useState("");
  const [listRequested, setListRequested] = useState(false);
  const [panel, setPanel] = useState<"parameters" | "agent">("parameters");
  const [proposalReview, setProposalReview] = useState<string | null>(null);
  const [previewedProposal, setPreviewedProposal] = useState<string | null>(null);
  const [queuedExports, setQueuedExports] = useState(false);
  const [sourceFormats, setSourceFormats] = useState<SourceFormat[]>([]);
  const [exportFormat, setExportFormat] = useState<ExportFormat>("step");
  const [exports, setExports] = useState<ExportJob[]>([]);
  const [exportError, setExportError] = useState("");
  const [importedProject, setImportedProject] = useState<Project | null>(null);
  const sourceInputs = useRef<Partial<Record<SourceFormat, HTMLInputElement | null>>>({});
  const packageInput = useRef<HTMLInputElement>(null);
  const stepAssemblyInput = useRef<HTMLInputElement>(null);

  const projectId = project?.id;
  const hasPendingExport = exports.some((job) => job.status === "queued" || job.status === "running");

  useEffect(() => {
    if (!projectId || !hasPendingExport) return;
    const connection = new Api(token);
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const jobs = await connection.json<ExportJob[]>("/projects/" + projectId + "/export-jobs");
        if (!stopped) {
          setExports(jobs.filter(job => !job.document_id));
          setExportError("");
        }
      } catch (failure) {
        if (!stopped) setExportError(failure instanceof Error ? failure.message : String(failure));
      }
      if (!stopped) timer = setTimeout(poll, 1500);
    }
    timer = setTimeout(poll, 1500);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [token, projectId, hasPendingExport]);

  async function run(operation: () => Promise<unknown>) {
    setLoading(true);
    setError("");
    setDiagnosticEdges([]);
    try {
      await operation();
    } catch (error) {
      setError(error instanceof Error ? error.message : String(error));
      if (error instanceof CadRequestError) setDiagnosticEdges(error.guideLines);
    } finally {
      setLoading(false);
    }
  }

  function basePath() {
    return "/projects/" + project!.id;
  }

  function updateDraft(next: Document) {
    setDraftHistory(current => ({ previous: [...current.previous.slice(-49), draft], next: [] }));
    writeDraft(next);
  }

  function clearSelection() {
    setPickedFace(null);
    setEdgeSelection(null);
    setPicking(null);
    setManualSelection([]);
  }

  function writeDraft(next: Document) {
    setDiagnosticEdges([]);
    setDraft(next);
    setDefinition(JSON.stringify(next, null, 2));
    setDirty(next !== baseline.current);
    if (!next.features.some(feature => feature.id === selected)) setSelected(next.features.at(-1)?.id ?? "");
    setIsPreview(false);
    setPreviewedProposal(null);
    clearSelection();
    setShowFlat(false);
    setMesh(committedMesh);
    setMeasurements(committedMeasurements);
  }

  function display(current: Pick<Revision, "document" | "measurements" | "revision"> | null) {
    const next = current?.document ?? emptyDocument();
    baseline.current = next;
    setDraftHistory({ previous: [], next: [] });
    setRevision(current?.revision ?? 0);
    setDraft(next);
    setDefinition(JSON.stringify(next, null, 2));
    setMeasurements(current?.measurements ?? null);
    setCommittedMeasurements(current?.measurements ?? null);
    setSelected(next.features.at(-1)?.id ?? "");
    setSketchEditing(null);
    setFeatureEditing(null);
    setDatumEditing(null);
    setSurfaceEditing(null);
    setSurfaceCapture(null);
    clearSelection();
    setShowFlat(false);
    setDirty(false);
    setIsPreview(false);
    setPreviewedProposal(null);
  }

  async function list() {
    const all = await api.json<Project[]>("/projects");
    setProjects(all);
    setListRequested(true);
  }

  async function open(item: Project) {
    if (project?.id !== item.id) sceneSelection.reset();
    const path = "/projects/" + item.id;
    const latest = await api.json<Project>(path);
    const [revisions, exportJobs, capabilities, documents] = await Promise.all([
      api.json<RevisionSummary[]>(path + "/revisions"),
      api.json<ExportJob[]>(path + "/export-jobs"),
      api.json<{ queued_exports: boolean; source_formats: SourceFormat[] }>("/health"),
      api.json<Project[]>(path + "/parts"),
    ]);
    const current = latest.current_revision > 0
      ? await api.json<Revision>(path + "/revisions/" + latest.current_revision) : null;
    setProject(latest);
    setBranchMode(null);
    setParts(documents);
    setSketchEdge(undefined);
    setWorkspace("part");
    if ((latest.parent_project_id ?? latest.id) !== workspaceProject) openedAssembly.current = undefined;
    setInitialAssembly("");
    setInitialDrawing("");
    setExports(exportJobs.filter(job => !job.document_id));
    setQueuedExports(capabilities.queued_exports);
    setExportFormat("step");
    setSourceFormats(capabilities.source_formats);
    setExportError("");
    setPanel("parameters");
    setProposalReview(null);
    setHistory(revisions);
    setMesh(null);
    setCommittedMesh(null);
    display(current);
    if (current) {
      const data = await api.mesh(path + "/revisions/" + current.revision + "/export/glb");
      setMesh(data);
      setCommittedMesh(data);
    }
    return latest;
  }

  function branchPath(branch: BranchMode, id: string) {
    return `/projects/${branch.scope}/change-branches/${branch.id}/parts/${id}`;
  }

  async function installBranch(branch: BranchMode, item: Project, snapshot: BranchSnapshot) {
    const data = await api.mesh(`/projects/${item.id}/preview/mesh`, { base_revision: item.current_revision, document: snapshot.document });
    setBranchMode({ ...branch, version: snapshot.version });
    setPanel("parameters");
    display({ revision: item.current_revision, document: snapshot.document, measurements: snapshot.measurements });
    setMesh(data);
    setCommittedMesh(data);
    setDraftCommit(value => value + 1);
  }

  async function openBranch(branch: BranchMode, id: string) {
    await run(async () => {
      const loaded = await api.json<Project>("/projects/" + id);
      const snapshot = await api.json<BranchSnapshot>(branchPath(branch, id));
      const latest = await open(loaded);
      await installBranch(branch, latest, snapshot);
    });
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      const created = await api.json<Project>("/projects", { name });
      await list();
      setName("");
      await open(created);
    });
  }

  function createPart(event: FormEvent) {
    event.preventDefault();
    if (!workspaceProject) return;
    void run(async () => {
      const created = await api.json<Project>("/projects/" + workspaceProject + "/parts",
        { id: crypto.randomUUID(), name: partName });
      setPartName("");
      await open(created);
    });
  }

  async function previewPart(document: Document, base: number) {
    const body = { base_revision: base, document };
    const result = queuedExports && project ? await buildPreview<Measurements>(api, project.id,
      { ...body, kind: "part" }, announcePreview) : {
      ...(await api.json<{ measurements: Measurements }>(basePath() + "/preview", body)), artifact: null,
    };
    const previewMesh = await (result.artifact ? api.mesh(result.artifact) : api.mesh(basePath() + "/preview/mesh", body));
    return { mesh: previewMesh, measurements: result.measurements };
  }

  async function previewDocument(document: Document, onVerified?: () => void) {
    const candidate = await previewPart(document, revision);
    onVerified?.();
    setMeasurements(candidate.measurements);
    setMesh(candidate.mesh);
    setIsPreview(true);
    setPreviewedProposal(null);
    clearSelection();
  }

  async function importSource(file: File, format: SourceFormat) {
    await run(async () => {
      const source = await api.importSource(basePath() + "/assets/" + format, file);
      const next = addGeometrySource(draft, source, format);
      await previewDocument(next, () => {
        updateDraft(next);
        setSelected(next.features.at(-1)!.id);
      });
    });
  }

  async function importPackage(file: File) {
    await run(async () => {
      const uploaded = await api.upload<Project>("/projects/import-package", file);
      setImportedProject(uploaded);
      await list();
      if (!project) await open(uploaded);
    });
  }

  async function importStepAssembly(file: File) {
    await run(async () => {
      const uploaded = await api.upload<Project & { assembly_id: string }>(
        "/projects/import-step-assembly?" + new URLSearchParams({ filename: file.name }), file,
      );
      await list();
      await open(uploaded);
      setAssemblyVisited(true);
      setInitialAssembly(uploaded.assembly_id);
      setWorkspace("assembly");
    });
  }

  async function displayRevision(result: Revision) {
    display(result);
    setDraftCommit(value => value + 1);
    setHistory(await api.json<RevisionSummary[]>(basePath() + "/revisions"));
    setMesh(null);
    setCommittedMesh(null);
    const data = await api.mesh(basePath() + "/revisions/" + result.revision + "/export/glb");
    setMesh(data);
    setCommittedMesh(data);
  }

  async function save() {
    await run(async () => {
      if (branchMode && project) {
        const result = await api.json<BranchSnapshot>(branchPath(branchMode, project.id), {
          version: branchMode.version, document: draft, command_id: crypto.randomUUID(),
        });
        const latest = await api.json<Project>(basePath());
        await installBranch(branchMode, latest, result);
        return;
      }
      const result = await api.json<Revision>(basePath() + "/revisions", {
        base_revision: revision, document: draft, command_id: crypto.randomUUID(),
      });
      await displayRevision(result);
    });
  }

  async function restore(oldRevision: number) {
    await run(async () => {
      const result = await api.json<Revision>(basePath() + "/revisions/" + oldRevision + "/restore", {
        base_revision: revision, command_id: crypto.randomUUID(),
      });
      await displayRevision(result);
    });
  }

  function navigate(direction: "undo" | "redo") {
    const previous = direction === "undo";
    const target = (previous ? draftHistory.previous : draftHistory.next).at(-1);
    if (target) {
      setDraftHistory(previous ? {
        previous: draftHistory.previous.slice(0, -1), next: [...draftHistory.next, draft],
      } : {
        previous: [...draftHistory.previous, draft], next: draftHistory.next.slice(0, -1),
      });
      writeDraft(target);
      setError("");
      return;
    }
    if (dirty || !revision || branchMode) return;
    void run(async () => {
      const result = await api.json<Revision>(basePath() + "/history/" + direction, {
        base_revision: revision, command_id: crypto.randomUUID(),
      });
      await displayRevision(result);
    });
  }

  async function createExport() {
    await run(async () => {
      if (!queuedExports) {
        await api.download(basePath() + "/revisions/" + revision + "/export/" + exportFormat,
          "revision-" + revision + "." + exportFormat);
        return;
      }
      await api.json<ExportJob>(basePath() + "/revisions/" + revision + "/export-jobs", {
        format: exportFormat, command_id: crypto.randomUUID(),
      });
      await refreshExports();
    });
  }

  async function refreshExports() {
    const jobs = await api.json<ExportJob[]>(basePath() + "/export-jobs");
    setExports(jobs.filter(job => !job.document_id));
  }

  async function showProposal(proposal: AgentProposal) {
    if (!proposal.document) return;
    const document = proposal.document;
    await run(async () => {
      const candidate = await previewPart(document, proposal.base_revision);
      setMesh(candidate.mesh);
      setMeasurements(proposal.measurements);
      setIsPreview(true);
      setPreviewedProposal(proposal.id);
      clearSelection();
    });
  }

  async function applyProposal(proposal: AgentProposal) {
    await run(async () => {
      const result = await api.json<Revision>(basePath() + "/agent/proposals/" + proposal.id + "/apply", {
        command_id: crypto.randomUUID(),
      });
      await displayRevision(result);
    });
  }

  function discardProposal(proposal: AgentProposal) {
    if (proposal.id !== previewedProposal) return;
    setPreviewedProposal(null);
    setMesh(committedMesh);
    setMeasurements(committedMeasurements);
    setIsPreview(false);
  }

  const selectedIndex = draft.features.findIndex(feature => feature.id === selected);
  const selectedFeature = draft.features[selectedIndex];
  const selectedItems = [...new Set([...sceneSelection.selected, selected])].filter(id => draft.features.some(feature => feature.id === id));
  const viewportItems = { names: {}, selected: selectedItems, hidden: sceneSelection.hidden,
    through: sceneSelection.through, choose: chooseFeatures };

  function chooseFeatures(ids: string[], additive: boolean) {
    const next = sceneSelection.choose(ids, additive, selectedItems);
    setSelected(next.at(-1) ?? "");
    clearSelection();
    setManualSelection(next.map(source => ({ kind: "feature", source })));
    setShowFlat(false);
  }
  const activeDatum = isPreview || !dirty ? measurements?.datums?.[selected] : undefined;
  const suppressed = new Set(draft.suppressed);
  const committed = history.find(row => row.revision === revision);
  const canUndo = draftHistory.previous.length > 0 || (!branchMode && !dirty && !!committed?.undo_revision);
  const canRedo = draftHistory.next.length > 0 || (!branchMode && !dirty && !!committed?.redo_revision);
  const flat = measurements?.sheet_metal?.[selected];
  const developed = developedPatterns(measurements)[selected];
  const displayedFlat = flat ?? developed;
  const laminate = measurements?.laminates?.[selected];
  const layupMethod = laminate?.drape?.method === "orthotropic_energy" ? "能量铺放" : "球面铺放";
  const frozenRepair = measurements?.frozen_boundary_repairs?.[selected];
  const shortEdgeRepair = measurements?.short_edge_repairs?.[selected];
  const panelRetention = measurements?.panel_retention?.[selected];
  const regionDeformation = measurements?.region_deformations?.[selected];
  const mold = measurements?.molds?.[selected];
  const frame = measurements?.structural_frames?.[selected];
  const cage = measurements?.subdivision_cages?.[selected];
  const branchCage = measurements?.branched_cages?.[selected];
  const cagePick = manualSelection.find(item => item.kind === "cage_edge" && item.source === selected);
  const cageEdge = cagePick?.kind === "cage_edge" ? cagePick.vertices : undefined;
  const selectingCage = !!branchCage && showCage && !picking && !isLoading && !dirty &&
    !branchMode && !isPreview && !previewedProposal && !sceneSelection.hidden.includes(selected);
  const selectedGuide = branchCage?.control_edges.findIndex(([a,b]) => a === cageEdge?.[0] && b === cageEdge?.[1]);
  function selectCageEdge(index:number) {
    const vertices = branchCage?.control_edges[index];
    if (vertices && selectingCage) setManualSelection([{kind:"cage_edge", source:selected, vertices}]);
  }
  const marks = measurements?.manufacturing_marks?.filter(mark => !sceneSelection.hidden.includes(mark.source))
    .map(mark => ({ id: mark.id, position: mark.position_mm, text: formatMark(mark) })) ?? [];
  const activeMarker = featureMarker?.project === project?.id && featureMarker?.feature === selected && featureMarker.revision === revision && !isPreview ? featureMarker : null;
  if (activeMarker) {
    marks.push({ id: "feature-witness", position: activeMarker.point, text: activeMarker.text });
  }

  function markFeature(point: Point3, text: string, paths?:Point3[][]) {
    if (project) setFeatureMarker({ project: project.id, feature: selected, revision, point, text, paths });
  }
  const hasSketch = draft.features.some(item => !suppressed.has(item.id) && isSketch(item));
  const hasBodies = draft.features.some(feature => draft.outputs.includes(feature.id) && canSupplySolid(feature));
  const stlAllowed = !!committedMeasurements && (committedMeasurements.solid_count > 0 || (committedMeasurements.surface_area ?? 0) > 0);

  function moveFeature(direction: -1 | 1) {
    const position = selectedIndex + direction;
    if (selectedIndex < 0 || position < 0 || position >= draft.features.length) return;
    const features = draft.features.slice();
    [features[position], features[selectedIndex]] = [features[selectedIndex], features[position]];
    const candidate = { ...draft, features };
    void run(() => previewDocument(candidate, () => updateDraft(candidate)));
  }

  function toggleSuppression() {
    if (suppressed.has(selected)) suppressed.delete(selected);
    else suppressed.add(selected);
    const candidate = { ...draft, suppressed: [...suppressed] };
    void run(() => previewDocument(candidate, () => updateDraft(candidate)));
  }

  async function selectFace(pick: FacePick) {
    await run(async () => {
      setPickedFace(null);
      setEdgeSelection(null);
      setManualSelection([]);
      const selection = await api.json<FaceSelection | PickedSurface>(basePath() + "/revisions/" + revision + "/selection/face", {
        point: pick.point, normal: pick.normal, source: pick.source, include_curved: true,
      });
      const hit = "surface" in selection
        ? { ...pick, point: selection.point_mm, normal: selection.surface.normal, source: selection.source }
        : { ...pick, source: selection.reference.source };
      setPickedFace(selection);
      setManualSelection([{ kind: "face", ...hit }]);
      setSelected(hit.source);
      setPicking(null);
    });
  }

  async function selectEdge(pick: FacePick) {
    await run(async () => {
      setPickedFace(null);
      setEdgeSelection(null);
      setManualSelection([]);
      setSketchEdge(undefined);
      const selection = await api.json<EdgeSelection>(basePath() + "/revisions/" + revision + "/selection/edge", {
        point: pick.point, tolerance: pick.tolerance, source: pick.source,
      });
      setEdgeSelection(selection);
      setManualSelection([{ kind: "edge", ...pick, source: selection.reference.source }]);
      setSketchEdge(selection.reference);
      setSelected(selection.reference.source);
      setPicking(null);
    });
  }

  function pickSurfaceInput(pick: FacePick) {
    if (!surfaceCapture || surfaceCapture === "idle") return;
    if (surfaceCapture.kind === "face" && !surfaceCapture.precise) {
      surfaceCapture.receive(pick.point, pick.source);
      setSurfaceCapture("idle");
      return;
    }
    const capture = surfaceCapture;
    void run(async () => {
      if (capture.kind === "face") {
        const hit = await api.json<FaceSelection | PickedSurface>(basePath() + "/revisions/" + revision + "/selection/face", {
          point: pick.point, normal: pick.normal, source: pick.source, include_curved: true,
        });
        if ("surface" in hit) capture.receive(hit.point_mm, hit.source);
        else capture.receive(pick.point, hit.reference.source);
        setSurfaceCapture("idle");
        return;
      }
      if (capture.kind === "vertex") {
        const selection = await api.json<{ source: string; coordinates: Point3 }>(basePath() + "/revisions/" + revision + "/selection/vertex", {
          point: pick.point, tolerance: pick.tolerance, source: pick.source,
        });
        capture.receive(selection.coordinates, selection.source);
        setSurfaceCapture("idle");
        return;
      }
      const selection = await api.json<EdgeSelection>(basePath() + "/revisions/" + revision + "/selection/edge", {
        point: pick.point, tolerance: pick.tolerance, source: pick.source,
      });
      if (capture.kind === "closing") {
        if (!selection.point_on_edge) throw new Error("未取得边上精确坐标，请重新拾取。");
        capture.receive(selection.reference,selection.point_on_edge);
      } else capture.receive(selection.reference);
      setEdgeSelection(selection);
      setSurfaceCapture("idle");
    });
  }

  function pickMachiningSurface(pick: FacePick) {
    machiningCapture.current?.(pick.point, pick.source);
    machiningCapture.current = null;
    setPicking(null);
  }

  function applySketch(feature: ConstrainedSketch) {
    let features = draft.features;
    if (features.some(item => item.id === feature.id)) {
      features = features.map(item => item.id === feature.id ? feature : item);
    } else {
      features = [...features, feature];
    }
    updateDraft({ ...draft, features });
    setSelected(feature.id);
    setSketchEditing(null);
  }

  function append(kind: "rectangle" | "circle" | "extrude" | "holes") {
    try {
      const next = addFeature(draft, kind, selected, faceSelection?.reference);
      updateDraft(next);
      setError("");
      setSelected(next.features.at(-1)!.id);
    } catch (error) {
      setError(error instanceof Error ? error.message : String(error));
    }
  }

  const partCommand = workspace === "part" && !!project && canEditProject && !isLoading &&
    !sketchEditing && !featureEditing && !surfaceEditing && !datumEditing;
  const navigateTo = (mode: typeof workspace) => {
    if (branchMode && mode !== "part") return;
    if (mode === "conversation") {
      setHandoff(workspace === "part" && project && revision && !dirty && !isPreview && manualSelection.length
        ? { projectId: project.id, revision, selections: manualSelection }
        : undefined);
      const assembly = openedAssembly.current;
      setAssemblyHandoff(workspace === "assembly" && assembly && assembly.projectId === workspaceProject ? { ...assembly } : undefined);
    }
    if (mode === "assembly") setAssemblyVisited(true);
    if (mode === "drawing") setDrawingVisited(true);
    if (mode === "analysis") setAnalysisVisited(true);
    setWorkspace(mode);
  };
  function openDesignDocument(projectId: string, target?: DesignDestination) {
    if (!target || target.kind === "part") {
      const identifier = target?.id ?? projectId;
      if (project?.id === identifier && dirty) navigateTo("part");
      else void run(async () => open(await api.json<Project>("/projects/" + identifier)));
      return;
    }
    void run(async () => {
      if (workspaceProject !== projectId) await open(await api.json<Project>("/projects/" + projectId));
      if (target.kind === "assembly") setInitialAssembly(target.id);
      else setInitialDrawing(target.id);
      navigateTo(target.kind);
    });
  }
  const commands: WorkspaceCommand[] = [
    { label: "矩形草图", enabled: partCommand, execute: () => append("rectangle") },
    { label: "圆形草图", enabled: partCommand, execute: () => append("circle") },
    { label: "约束草图", keywords: "sketch 二维", enabled: partCommand, execute: () => setSketchEditing(newConstrainedSketch(draft)) },
    { label: "拉伸", keywords: "凸台 pad extrude", enabled: partCommand && hasSketch, execute: () => append("extrude") },
    { label: "打孔", keywords: "孔 hole", enabled: partCommand && hasBodies, execute: () => append("holes") },
    { label: "倒圆角", keywords: "圆角 fillet", enabled: partCommand && hasBodies, execute: () => setFeatureEditing("fillet") },
    { label: "倒角", keywords: "chamfer", enabled: partCommand && hasBodies, execute: () => setFeatureEditing("chamfer") },
    { label: "面拔模", keywords: "斜度 draft", enabled: partCommand && hasBodies, execute: () => setFeatureEditing("draft") },
    { label: "新建基准", keywords: "平面 轴 点 坐标系 datum", enabled: partCommand, execute: () => setDatumEditing("new") },
    { label: "添加实体特征", keywords: "抽壳 切除 镜像 阵列 钣金 加强筋", enabled: partCommand, execute: () => setFeatureEditing("new") },
    { label: "线框与曲面", keywords: "GSD 曲线 样条 放样 扫掠 缝合 桥接 填面 修复 封闭", enabled: partCommand, execute: () => setSurfaceEditing("new") },
    { label: "预览零件", enabled: partCommand && !!draft.outputs.length, execute: () => void run(() => previewDocument(draft)) },
    { label: "保存零件修订", enabled: partCommand && dirty && !!draft.outputs.length && !previewedProposal, execute: () => void save() },
    { label: "撤销零件操作", enabled: partCommand && canUndo, execute: () => navigate("undo") },
    { label: "重做零件操作", enabled: partCommand && canRedo, execute: () => navigate("redo") },
    ...([ ["part", "零件"], ["assembly", "装配"], ["drawing", "工程图"], ["analysis", "结构分析"],
          ["inspection", "模型检查"] ] as const).map(([mode, label]) => ({
      label: "打开" + label + "工作区", enabled: !!project && !isLoading && (!branchMode || mode === "part"), execute: () => navigateTo(mode),
    })),
  ];

  return <div className={"workbench" + (workspace === "conversation" ? " conversation-active" : "")} onKeyDown={event => {
    const editingText = (event.target as HTMLElement).closest("input, textarea, select, [contenteditable]");
    if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !event.nativeEvent.isComposing && !editingText && !searching) {
      event.preventDefault(); setSearching(true); return;
    }
    if (!(event.ctrlKey || event.metaKey) || event.altKey || event.nativeEvent.isComposing || workspace !== "part" ||
        !canEditProject || isLoading || sketchEditing || featureEditing || surfaceEditing || datumEditing ||
        editingText || searching) return;
    const key = event.key.toLowerCase();
    if (key === "z" && !event.shiftKey && canUndo) {
      event.preventDefault(); navigate("undo");
    } else if ((key === "y" || (key === "z" && event.shiftKey)) && canRedo) {
      event.preventDefault(); navigate("redo");
    }
  }}>
    <header className="topbar">
      <Mark />
      <span className="project-heading">{project?.name ?? "项目"}</span>
      {project?.role === "viewer" && <span className="saved-state">查看权限</span>}
      <span className="saved-state" role="status">
        {workspace === "part" && (isLoading ? "执行中" : isPreview ? (previewedProposal ? "Agent 方案预览" : "未提交的预览") :
          dirty ? "有未提交修改" : branchMode ? `已保存 · 分支版本 ${branchMode.version}` : revision ? "已保存 · 修订 " + revision : "")}
      </span>
      {workspace !== "conversation" && <button onClick={() => navigateTo("conversation")}
        disabled={isLoading || !!branchMode || (workspace === "assembly" && openingAssembly)}>设计对话</button>}
      <button onClick={disconnect} disabled={isLoading}>断开连接</button>
      <button onClick={() => setSearching(true)}>命令搜索</button>
    </header>
    {searching && <CommandSearch commands={commands} close={() => setSearching(false)} />}

    <aside className="explorer">
      <div className="section-head">
        <h2>项目</h2>
        <button disabled={isLoading} onClick={() => void run(list)}>{listRequested ? "刷新" : "打开列表"}</button>
      </div>
      <form className="create" onSubmit={create}>
        <input aria-label="新项目名称" placeholder="项目名称" value={name} required
          onChange={(event) => setName(event.target.value)} disabled={isLoading} />
        <button disabled={isLoading}>新建</button>
      </form>
      {projects.length > 0 && <select aria-label="打开项目" disabled={isLoading} value={workspaceProject ?? ""}
        onChange={(event) => {
          const item = projects.find((p) => p.id === event.target.value);
          if (item) void run(() => open(item));
        }}>
        <option value="" disabled>选择项目</option>
        {projects.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>}
      {project && <section className="project-parts" aria-label="项目零件">
        <label>零件文档<select aria-label="零件文档" value={project.id} disabled={isLoading}
          onChange={event => {
            const selectedPart = parts.find(item => item.id === event.target.value);
            if (selectedPart) void run(() => open(selectedPart));
          }}>
          {parts.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></label>
        {canEditProject && <form className="create" onSubmit={createPart}>
          <input aria-label="新零件名称" placeholder="零件名称" value={partName} required maxLength={120}
            disabled={isLoading} onChange={event => setPartName(event.target.value)} />
          <button disabled={isLoading}>添加零件</button>
        </form>}
      </section>}
      <details className="project-package">
        <summary>项目包</summary>
        <button disabled={isLoading} onClick={() => packageInput.current?.click()}>导入项目包</button>
        <button disabled={isLoading} onClick={() => stepAssemblyInput.current?.click()}>导入 STEP 装配</button>
        <input hidden aria-label="STEP 装配文件" ref={stepAssemblyInput} type="file" accept={sourceExtensions.step}
          onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void importStepAssembly(file);
          }} />
        <input hidden aria-label="VibeCATIA 项目包" ref={packageInput} type="file" accept=".vibecatia"
          onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void importPackage(file);
          }} />
        {groupProject && <button disabled={isLoading} onClick={() => void run(() =>
          api.download("/projects/" + groupProject.id + "/package", groupProject.name + ".vibecatia")
        )}>下载已保存项目包</button>}
        {importedProject && <div role="status">
          <p>已导入 {importedProject.name}</p>
          {importedProject.id !== project?.id && <button disabled={isLoading} onClick={() => void run(() => open(importedProject))}>
            打开导入项目
          </button>}
        </div>}
      </details>
      <ProjectTemplates project={groupProject} projects={projects} disabled={isLoading}
        register={enabled => void run(async () => {
          if (!groupProject) return;
          const updated = await api.json<Project>("/projects/" + groupProject.id + "/template", { enabled });
          if (project?.id === updated.id) setProject(updated);
          setParts(previous => previous.map(part => part.id === updated.id ? updated : part));
          await list();
        })} create={(source, name) => run(async () => {
          const next = await api.json<Project>(`/projects/${source}/from-template`, { name });
          await list(); await open(next);
        })} />
      {project?.role === "owner" && <ProjectTeam key={project.id} api={api} project={project.id} disabled={isLoading} />}
      {project && canEditProject && queuedExports && <PreviewJobs key={"jobs-" + project.id} token={token} project={project.id} update={previewRequests} />}
      {workspace === "part" && <StandardParts api={api} disabled={isLoading} action="打开标准件" apply={selection => run(async () => {
        const part = await api.json<Project>("/catalog/standard-parts", selection);
        await list();
        await open(part);
      })} />}
      {project && canEditProject && !branchMode && <div hidden={workspace !== "part"}>
        <DraftRecovery key={"draft-" + project.id} token={token} endpoint={basePath() + "/draft"}
          document={draft} revision={revision} dirty={dirty} disabled={isLoading} committed={draftCommit}
          restore={document => updateDraft(document)} />
      </div>}
      {project && workspace === "part" && <>
        <ChangeBranches key={"branches-" + (branchMode?.scope ?? workspaceProject)} api={api} scope={branchMode?.scope ?? workspaceProject!}
          projects={partSources.map(item => item.id === project.id ? { ...item, current_revision: revision } : item)}
          project={project.id} active={branchMode} canEdit={canEditProject} disabled={isLoading} dirty={dirty} epoch={draftCommit}
          openPart={openBranch} merged={() => run(async () => { await list(); await open(project); })} />
        {branchMode && <div className="feature-fields">
          <p>变更分支 · {branchMode.name}</p>
          <button type="button" disabled={isLoading} onClick={() => void run(() => open(project))}>
            {dirty ? "放弃未保存修改并返回主线" : "返回零件主线"}
          </button>
        </div>}
        <div className="section-head"><h2>模型树</h2>
          {!branchMode && <button disabled={isLoading} onClick={() => void run(() => open(project))}>重新打开</button>}
        </div>
        <SceneSelectionTools model={sceneSelection} selection={selectedItems} available={draft.outputs} disabled={isLoading || !mesh} />
        <GeometrySets key={"geometry-sets-" + project.id} api={api} project={project.id} draft={draft} selected={selectedItems} editable={canEditProject}
          busy={isLoading} select={(id,additive)=>chooseFeatures([id],additive)} change={updateDraft} run={run} />
        <ul className="feature-list">
          {draft.features.filter(feature => sceneSelection.matches(feature.id + " " + (kinds[feature.kind] ?? feature.kind))).map(feature => <li key={feature.id}>
            <button disabled={isLoading} aria-pressed={selectedItems.includes(feature.id)} onClick={event => chooseFeatures([feature.id], event.shiftKey)}>
              <span>{feature.id}</span><small>{suppressed.has(feature.id) ? "已抑制" : kinds[feature.kind] ?? feature.kind}
                {sceneSelection.hidden.includes(feature.id) ? " · 已隐藏" : ""}</small>
            </button>
          </li>)}
        </ul>
        {!branchMode && <><div className="section-head"><h2>修订</h2></div>
        <ul className="revision-list">
          {history.map((row) => <li key={row.revision}>
            <span>修订 {row.revision}{row.navigation_action === "undo" ? " · 撤销" : row.navigation_action === "redo" ? " · 重做" : ""}</span>
            <span className="history-actions">
              {canEditProject && row.agent_proposal_id && <button disabled={isLoading} onClick={() => {
                setProposalReview(row.agent_proposal_id);
                setPanel("agent");
              }}>方案</button>}
              {row.revision === revision ? <small>当前</small>
                : canEditProject && <button disabled={isLoading} onClick={() => void restore(row.revision)}>恢复</button>}
            </span>
          </li>)}
        </ul></>}
      </>}
    </aside>

    <main className="sheet">
      {error && <p className="error" role="alert">{error}</p>}
      <DesignConversation api={api} active={workspace === "conversation"} project={project} workbenchRevision={revision} handoff={handoff}
        assemblyHandoff={assemblyHandoff} openDocument={openDesignDocument} />
      {project && workspace !== "conversation" && <nav className="workspace-tabs" aria-label="设计工作区">
        <button aria-pressed={workspace === "part"} disabled={isLoading} onClick={() => navigateTo("part")}>零件</button>
        <button aria-pressed={workspace === "assembly"} disabled={isLoading || !!branchMode} onClick={() => navigateTo("assembly")}>装配</button>
        <button aria-pressed={workspace === "drawing"} disabled={isLoading || !!branchMode} onClick={() => navigateTo("drawing")}>工程图</button>
        <button aria-pressed={workspace === "analysis"} disabled={isLoading || !!branchMode} onClick={() => navigateTo("analysis")}>结构分析</button>
        <button aria-pressed={workspace === "inspection"} disabled={isLoading || !!branchMode}
          onClick={() => navigateTo("inspection")}>模型检查</button>
      </nav>}
      {workspaceProject && assemblyVisited && <div className="assembly-pane" hidden={workspace !== "assembly"}>
        <AssemblyWorkbench key={workspaceProject} token={token} projectId={workspaceProject} initialAssembly={initialAssembly} editable={canEditProject}
          queued={queuedExports} visible={workspace === "assembly"} onPreview={announcePreview} onOpening={setOpeningAssembly}
          onOpenPart={part => openDesignDocument(workspaceProject, { kind: "part", id: part.id, name: part.name })}
          onOpened={(document, displayed = document.current_revision, path, components) => {
            openedAssembly.current = displayed ? { projectId: workspaceProject, revision: displayed, path, components,
              destination: { kind: "assembly", id: document.id, name: document.name } } : undefined;
          }} />
      </div>}
      {workspaceProject && drawingVisited && <div className="assembly-pane" hidden={workspace !== "drawing"}>
        <DrawingWorkbench key={workspaceProject} token={token} projectId={workspaceProject} initialDrawing={initialDrawing} editable={canEditProject}
          queued={queuedExports} visible={workspace === "drawing"} onPreview={announcePreview} />
      </div>}
      {project && analysisVisited && <div className="assembly-pane" hidden={workspace !== "analysis"}>
        <AnalysisWorkbench key={project.id} token={token} projectId={project.id}
          currentRevision={revision} revisions={history} enabled={queuedExports} editable={canEditProject} />
      </div>}
      {project && workspace === "inspection" && <div className="assembly-pane">
        <InspectionWorkbench key={project.id} token={token} project={project} revisions={history}
          editableRevision={canEditProject && !branchMode && !dirty ? revision : undefined}
          repairOpening={edge => {
            setWorkspace("part");
            setSurfaceCapture(null);
            setSurfaceEditing({kind:"surface_cap",id:nextFeatureId(draft,"surface_cap"),edge,continuity:"g0",tolerance:0.001});
          }} />
      </div>}
      <div className="part-workspace" hidden={workspace !== "part"}>
      {project && !canEditProject ? <ReadOnlyPart key={project.id + revision} api={api} project={project.id}
        revision={revision} mesh={mesh} revisions={history} measurements={measurements} items={viewportItems} /> : <>
      {project && !sketchEditing && !featureEditing && !surfaceEditing && !datumEditing && <div className="tools" aria-label="零件建模工具">
        {!draft.features.length && <button disabled={isLoading} onClick={() => updateDraft(mountingPlate())}>安装板模板</button>}
        {sourceFormats.map(format => <span className="source-import" key={format}>
          <button disabled={isLoading} onClick={() => sourceInputs.current[format]?.click()}>导入 {format.toUpperCase()}</button>
          <input hidden aria-label={format.toUpperCase() + " 源文件"} ref={node => { sourceInputs.current[format] = node; }}
            type="file" accept={sourceExtensions[format]}
            onChange={(event) => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = "";
              if (file) void importSource(file, format);
            }} />
        </span>)}
        <button disabled={isLoading} onClick={() => append("rectangle")}>矩形草图</button>
        <button disabled={isLoading} onClick={() => append("circle")}>圆形草图</button>
        <button disabled={isLoading} onClick={() => setSketchEditing(newConstrainedSketch(draft))}>约束草图</button>
        <button disabled={isLoading || !revision || !!branchMode || isPreview || !mesh || showFlat} aria-pressed={picking === "face"}
          onClick={() => setPicking(picking === "face" ? null : "face")}>拾取面</button>
        <button disabled={isLoading || !revision || !!branchMode || isPreview || !mesh || showFlat} aria-pressed={picking === "edge"}
          onClick={() => setPicking(picking === "edge" ? null : "edge")}>拾取边</button>
        <button disabled={isLoading || !hasSketch} onClick={() => append("extrude")}>拉伸</button>
        <button disabled={isLoading || !hasBodies} onClick={() => append("holes")}>打孔</button>
        <button disabled={isLoading} onClick={() => setDatumEditing("new")}>新建基准</button>
        <button disabled={isLoading}
          onClick={() => setFeatureEditing("new")}>更多特征</button>
        <button disabled={isLoading} onClick={() => setSurfaceEditing("new")}>线框与曲面</button>
        <div className="actions">
          <button disabled={isLoading || !canUndo} onClick={() => navigate("undo")}>撤销</button>
          <button disabled={isLoading || !canRedo} onClick={() => navigate("redo")}>重做</button>
          <button disabled={isLoading || !draft.outputs.length} onClick={() => void run(() => previewDocument(draft))}>预览</button>
          <button className="primary" disabled={isLoading || !!previewedProposal || !dirty || !draft.outputs.length} onClick={() => void save()}>
            {branchMode ? "保存分支版本" : "保存修订"}</button>
        </div>
      </div>}
      {project && sketchEditing ? <SketchEditor key={sketchEditing.id} initial={sketchEditing} parameters={effectiveParameters} sourceEdge={sketchEdge}
        features={draft.features.some(item => item.id === sketchEditing.id) ?
          draft.features.slice(0, draft.features.findIndex(item => item.id === sketchEditing.id)) : draft.features}
        solve={feature => api.json<SketchSolution>(basePath() + "/sketch/solve", {
          base_revision: revision, feature, parameters: effectiveParameters, ...(feature.projections?.length ? { context: draft } : {}),
        })} edit={(feature, operation) => api.json(basePath() + "/sketch/edit", {
          base_revision: revision, feature, operation, parameters: effectiveParameters,
          ...(operation.kind === "project" || feature.projections?.length ? { context: draft } : {}),
        })} apply={applySketch} cancel={() => setSketchEditing(null)} /> :
      project && featureEditing ? <FeatureEditor document={draft} selection={selected} face={faceSelection?.reference} measurements={measurements ?? undefined}
        cageEdge={cageEdge}
        renderRimPicker={revision && committedMesh && !branchMode ? (accept,title="料口圆边选取视口")=><div className="surface-picker">
          <Viewport mesh={committedMesh} label={title} twoSided pickLines
            pickHint="点击要关联的圆边。" pick={isLoading ? undefined : hit=>void run(async()=>{
              const selected=await api.json<EdgeSelection>(basePath()+"/revisions/"+revision+"/selection/edge",
                {point:hit.point,tolerance:hit.tolerance,source:hit.source});
              accept(selected.reference);
            })}/>
        </div>:undefined}
        extrudeCage={(feature,quad,distance,port) => api.json(basePath()+"/cage/extrude",
          {feature,quad,distance,interface:port})}
        recognized={typeof featureEditing === "object" ? measurements?.recognized_sheets?.[featureEditing.id] : undefined}
        scanReport={typeof featureEditing === "object" ? measurements?.scan_surfaces?.[featureEditing.id] : undefined}
        edge={edgeSelection?.reference} initialKind={featureEditing === "fillet" || featureEditing === "chamfer" || featureEditing === "draft" ?
          featureEditing : undefined}
        existing={typeof featureEditing === "string" ? undefined : featureEditing} apply={(next, id) => {
          updateDraft(next);
          setSelected(id);
          setFeatureEditing(null);
        }} cancel={() => setFeatureEditing(null)} /> :
      project && datumEditing ? <DatumEditor document={draft} existing={datumEditing === "new" ? undefined : datumEditing}
        face={faceSelection?.reference} apply={feature => {
          updateDraft({ ...draft, features: datumEditing === "new" ? [...draft.features, feature] :
            draft.features.map(item => item.id === feature.id ? feature : item) });
          setSelected(feature.id); setDatumEditing(null);
        }} cancel={() => setDatumEditing(null)} /> :
      project && surfaceEditing ? <SurfaceEditor document={draft} selected={selected}
        inspectEdges={revision && !dirty && !branchMode ? (surface,threshold,offset)=>{
          const mm=typeof threshold === "number" ? threshold : measurements?.parameter_values?.[threshold.parameter]?.value;
          if(mm == null) throw new Error("保存并重新计算长度参数后再检查短边。");
          return api.json(basePath()+`/revisions/${revision}/short-edges`,{surface, maximum_length_mm:mm, offset});
        } : undefined}
        capture={revision && committedMesh && !branchMode ? setSurfaceCapture : undefined}
        picker={surfaceCapture && <div className="surface-picker">
          <Viewport mesh={committedMesh} label="曲面选取三维视口" twoSided
            pick={surfaceCapture !== "idle" && !isLoading ? pickSurfaceInput : undefined}
            pickLines={surfaceCapture !== "idle" && (surfaceCapture.kind === "edge" || surfaceCapture.kind === "closing")}
            selection={edgeSelection} pickHint={surfaceCapture === "idle" ? undefined :
              { edge: "请在目标边的中段点击。", closing: "请在闭合边上点击起缝位置。", face: "请在目标面的内部点击。", vertex: "请在共用角点内侧附近点击。" }[surfaceCapture.kind]} />
        </div>}
        initial={surfaceEditing === "new" ? undefined : surfaceEditing}
        existing={surfaceEditing === "new" ? undefined : draft.features.find(item => item.id === surfaceEditing.id)} apply={(next, id) => {
          updateDraft(next);
          setSelected(id);
          setSurfaceEditing(null);
          setSurfaceCapture(null);
        }} cancel={() => { setSurfaceEditing(null); setSurfaceCapture(null); }} /> : project ? <div className="view-layout">
        {displayedFlat && showFlat ? <FlatPatternView profile={displayedFlat} /> :
          <Viewport key={project.id} mesh={mesh} pick={picking && !isLoading ?
            { face: selectFace, edge: selectEdge, machining: pickMachiningSurface }[picking] : undefined}
            pickLines={picking === "edge"}
            items={isLoading || previewedProposal || selectingCage ? undefined : viewportItems}
            guideLines={selectingCage ? branchCage?.cage_lines : diagnosticEdges.length ? diagnosticEdges :
              activeMarker?.paths ?? (showCage ? cage?.cage_lines : undefined)}
            pickGuide={selectingCage ? selectCageEdge : undefined} highlightedGuide={selectingCage ? selectedGuide : undefined}
            selection={pickedFace ?? edgeSelection} pickHint={picking === "face" ? "点击要用于建模或带入对话的面。" : picking === "edge" ? "在目标几何边的中段点击。" :
              picking === "machining" ? "在曲面型腔底部点击。" : selectingCage ? "点击控制棱，可在设计对话中引用。" : undefined}
            twoSided={(measurements?.surface_area ?? 0) > 0} datum={activeDatum}
            marks={marks}
            datumScale={Math.max(2, Math.max(...(measurements?.size ?? [80])) * 0.22)} />}
        <aside className="inspector">
          <div className="inspector-tabs" aria-label="检查器">
            <button aria-pressed={panel === "parameters"} onClick={() => setPanel("parameters")}>参数</button>
            {!branchMode && <button aria-pressed={panel === "agent"} onClick={() => setPanel("agent")}>Agent</button>}
          </div>
          <div className="inspector-section" hidden={panel !== "parameters"}>
          <h2>{draft.active_configuration ? "基础参数" : "参数"}</h2>
          <ParameterEditor key={"parameters-" + project.id} values={draft.parameters} disabled={isLoading}
            evaluated={draft.active_configuration || (dirty && !isPreview) ? undefined : measurements?.parameter_values}
            change={(key, value) => updateDraft({ ...draft, parameters: { ...draft.parameters, [key]: value } })} />
          <Configurations key={"configurations-" + project.id} document={draft} disabled={isLoading}
            change={patch => updateDraft({ ...draft, ...patch })} />
          <DesignChecks key={"checks-" + project.id} values={draft.design_checks ?? []} disabled={isLoading}
            results={dirty && !isPreview ? undefined : measurements?.design_checks}
            change={design_checks => updateDraft({ ...draft, design_checks })} />
          <DesignExperiments key={"studies-" + project.id} document={draft} disabled={isLoading}
            reports={dirty && !isPreview ? undefined : measurements?.experiments}
            canAdopt={!dirty && !!revision && !branchMode} change={experiments => updateDraft({...draft, experiments})}
            adopt={id=>void run(async ()=>{
              const candidate=await api.json<{document: Document}>(basePath()+`/revisions/${revision}/experiments/${id}/winner`,{});
              updateDraft(candidate.document);
            })}/>
          <LayoutPanel key={"layout-" + project.id} document={draft} disabled={isLoading} saved={!!revision && !dirty && !branchMode}
            reports={dirty && !isPreview ? undefined : measurements?.layouts} change={updateDraft} choose={id=>chooseFeatures([id],false)}
            download={id=>void run(()=>api.download(basePath()+`/revisions/${revision}/layouts/${id}.dxf`,`${id}-r${revision}.dxf`))}/>
          <MaterialSettings key={"material-" + project.id} value={draft.material} mass={dirty && !isPreview ? undefined : measurements?.mass_properties}
            disabled={isLoading} change={material => updateDraft({ ...draft, material })} />
          <ManufacturingMarks key={project.id} marks={draft.manufacturing_marks ?? []}
            measured={dirty && !isPreview ? undefined : measurements?.manufacturing_marks} face={faceSelection?.reference}
            edge={edgeSelection?.reference} outputs={draft.outputs} disabled={isLoading}
            change={manufacturing_marks => updateDraft({ ...draft, manufacturing_marks })} />
          <MachiningPanel key={"machining-" + project.id} plans={(draft.machining_plans ?? []).filter(p=>"stock" in p)}
            reports={dirty && !isPreview ? undefined : measurements?.machining}
            saved={dirty ? undefined : committedMeasurements?.machining} outputs={draft.outputs}
            selectedFace={faceSelection?.reference}
            locate={isPreview ? undefined : markFeature}
            capture={mesh && !showFlat ? receive => {
              machiningCapture.current = receive;
              setPicking("machining");
            } : undefined}
            bounds={measurements?.minimum ? { origin: measurements.minimum, size: measurements.size } : undefined}
            disabled={isLoading} change={plans => updateDraft({ ...draft, machining_plans:[...plans,...(draft.machining_plans??[]).filter(p=>"kind" in p)] })}
            show={setDiagnosticEdges} exportProgram={id => void run(() =>
              api.download(basePath() + `/revisions/${revision}/machining/${id}.nc`, `${id}-r${revision}.nc`)
            )} />
          <TurningPanel key={"lathe-"+project.id} plans={(draft.machining_plans??[]).filter(p=>"kind" in p)}
            outputs={draft.outputs} bounds={measurements?.minimum && {origin:measurements.minimum,size:measurements.size}}
            reports={dirty && !isPreview?undefined:measurements?.machining} saved={dirty?undefined:committedMeasurements?.machining}
            change={plans=>updateDraft({...draft,machining_plans:[...(draft.machining_plans??[]).filter(p=>!("kind" in p)),...plans]})}
            disabled={isLoading} show={setDiagnosticEdges} locate={isPreview?undefined:markFeature}
            download={id=>void run(()=>api.download(basePath()+`/revisions/${revision}/machining/${id}.nc`,`${id}-r${revision}.nc`))}/>
          <FeatureTemplates key={"templates-" + project.id} api={api} projects={partSources} draft={draft} face={faceSelection?.reference}
            disabled={isLoading} change={templates => updateDraft({ ...draft, templates })}
            instantiate={instance => run(async () => {
              const candidate = await api.json<{ document: Document }>(basePath() + "/templates/instantiate",
                { base_revision: revision, draft, ...instance });
              updateDraft(candidate.document);
            })} />
          {selectedFeature && <p className="selection">选中 · {selectedFeature.id}</p>}
          {activeDatum && <dl className="measurements" aria-label="基准坐标">
            <div><dt>原点</dt><dd>{activeDatum.origin.map(value => number.format(value)).join(" / ")} mm</dd></div>
            {activeDatum.direction && <div><dt>{activeDatum.kind === "plane" ? "法向" : "方向"}</dt>
              <dd>{activeDatum.direction.map(value => number.format(value)).join(" / ")}</dd></div>}
          </dl>}
          {selectedFeature && draft.outputs.length > 0 && <div className="feature-history-actions" aria-label="特征顺序与抑制">
            <button disabled={isLoading || selectedIndex === 0} onClick={() => moveFeature(-1)}>上移特征</button>
            <button disabled={isLoading || selectedIndex === draft.features.length - 1} onClick={() => moveFeature(1)}>下移特征</button>
            <button disabled={isLoading} onClick={toggleSuppression}>{suppressed.has(selected) ? "恢复特征" : "抑制特征"}</button>
          </div>}
          {pickedFace && !branchMode && !dirty && !isPreview && <section aria-label="已拾取的面">
            {curvedFace && <p>{curvedFace.source} · {surfaceTypeName(curvedFace.surface.type)} · 面积 {number.format(curvedFace.surface.area_mm2)} mm²</p>}
            <button disabled={isLoading} onClick={() => navigateTo("conversation")}>将此面带入对话</button>
          </section>}
          {faceSelection && <button disabled={isLoading} onClick={() => setSketchEditing({
            ...newConstrainedSketch(draft), support: faceSelection.reference,
          })}>在 {faceLabel(faceSelection.reference)} 面绘制草图</button>}
          {edgeSelection && selectedFeature && canSupplySolid(selectedFeature) && <div className="feature-history-actions">
            <button disabled={isLoading} onClick={() => setFeatureEditing("fillet")}>对此边倒圆角</button>
            <button disabled={isLoading} onClick={() => setFeatureEditing("chamfer")}>对此边倒角</button>
          </div>}
          {selectedFeature?.kind === "constrained_sketch" && <button disabled={isLoading}
            onClick={() => setSketchEditing(selectedFeature as ConstrainedSketch)}>编辑约束草图</button>}
          {selectedFeature && editableFeature(selectedFeature) && <button disabled={isLoading}
            onClick={() => setFeatureEditing(selectedFeature)}>编辑特征</button>}
          {selectedFeature && isDatum(selectedFeature) && <button disabled={isLoading}
            onClick={() => setDatumEditing(selectedFeature)}>编辑基准</button>}
          {selectedFeature && faceSelection && canSupplySolid(selectedFeature) && <button disabled={isLoading}
            onClick={() => setFeatureEditing("draft")}>对选中面拔模</button>}
          {selectedFeature && isSurfaceTool(selectedFeature) && <button disabled={isLoading}
            onClick={() => setSurfaceEditing(selectedFeature)}>编辑曲面特征</button>}
          {draft.outputs.length > 0 && <Publications key={"publications-" + project.id}
            values={draft.publications ?? {}} frames={dirty && !isPreview ? undefined : measurements?.publications}
            face={faceSelection?.reference} edge={edgeSelection?.reference} features={draft.features} disabled={isLoading}
            update={(publications, changed) => updateDraft({ ...draft, publications,
              features: changed ? draft.features.map(feature => feature.id === changed.id ? changed : feature) : draft.features,
            })} />}
          <LinkedPlanes key={"linked-planes-" + project.id} api={api} project={project} projects={partSources} document={draft} revision={revision}
            disabled={isLoading} sketch={support => setSketchEditing({ ...newConstrainedSketch(draft), support })}
            applyDatum={feature => {
              const features = draft.features.some(item => item.id === feature.id) ?
                draft.features.map(item => item.id === feature.id ? feature : item) : [...draft.features, feature];
              updateDraft({ ...draft, features }); setSelected(feature.id);
            }}
            apply={(id, support) => updateDraft({ ...draft,
              features: draft.features.map(feature => feature.id !== id ? feature : feature.kind === "datum_plane" ?
                { ...feature, support, through: undefined } : { ...feature, support }),
            })} />
          {selectedFeature?.kind === "step_import" && revision > 0 && !dirty && !branchMode && draft.outputs.includes(selected) &&
            <FeatureRecognition key={project.id + "/" + revision + "/" + selected} api={api} busy={isLoading} run={run}
              path={basePath() + "/revisions/" + revision + "/recognition/" + encodeURIComponent(selected)}
              apply={next => previewDocument(next, () => updateDraft(next))} />}
          {typeof selectedFeature?.asset_id === "string" && typeof selectedFeature.name === "string" && <button
            disabled={isLoading} onClick={() => void run(() => api.download(
              basePath() + "/assets/" + selectedFeature.asset_id + "/file", String(selectedFeature.name)
            ))}>下载源文件 · {selectedFeature.name}</button>}
          {measurements && <section className="measurements">
            <h2>{isPreview ? "预览测量" : "修订测量"}</h2>
            <dl>
              <div><dt>外形</dt><dd>{measurements.size.map((entry) => number.format(entry)).join(" × ")} mm</dd></div>
              {measurements.solid_count > 0 && <><div><dt>实体</dt><dd>{measurements.solid_count}</dd></div>
                <div><dt>体积</dt><dd>{number.format(measurements.volume)} mm³</dd></div>
                {measurements.center_of_volume_mm && <div><dt>体积中心</dt>
                  <dd>{measurements.center_of_volume_mm.map(value => number.format(value)).join(" / ")} mm</dd></div>}</>}
              {(measurements.surface_area ?? 0) > 0 && <div><dt>曲面面积</dt><dd>{number.format(measurements.surface_area!)} mm²</dd></div>}
              {(measurements.curve_length ?? 0) > 0 && <div><dt>曲线长度</dt><dd>{number.format(measurements.curve_length!)} mm</dd></div>}
            </dl>
          </section>}
          {frozenRepair && <section className="measurements" aria-label="冻结边修复结果">
            <h3>冻结边修复结果</h3><dl>
              <div><dt>修复面数</dt><dd>{frozenRepair.face_count}</dd></div>
              <div><dt>片体位移上界</dt><dd>{number.format(frozenRepair.displacement_bound_mm)} mm</dd></div>
              <div><dt>修复后接缝间隙</dt><dd>{number.format(frozenRepair.seam_gap_mm)} mm</dd></div>
              <div><dt>冻结边复测偏差</dt><dd>{number.format(frozenRepair.frozen_deviation_mm)} mm</dd></div>
            </dl></section>}
          {shortEdgeRepair && <section className="measurements" aria-label="短边处理结果">
            <h3>短边处理结果</h3><dl>
              <div><dt>长度阈值</dt><dd>{number.format(shortEdgeRepair.threshold_mm)} mm</dd></div>
              <div><dt>短边</dt><dd>{shortEdgeRepair.original_short_edges} → {shortEdgeRepair.remaining_short_edges}</dd></div>
              <div><dt>全部边</dt><dd>{shortEdgeRepair.original_edges} → {shortEdgeRepair.result_edges}</dd></div>
              <div><dt>冻结边</dt><dd>{shortEdgeRepair.protected_edges}</dd></div>
            </dl></section>}
          {panelRetention && <section className="measurements" aria-label="联动曲面偏差">
            <h2>联动曲面偏差</h2>
            <dl><div><dt>最大偏差</dt><dd>{number.format(panelRetention.maximum_deviation_mm)} mm</dd></div>
              <div><dt>最大偏差位置</dt><dd>{panelRetention.maximum_at.map(value => number.format(value)).join(" / ")} mm</dd></div>
              <div><dt>均方根偏差</dt><dd>{number.format(panelRetention.rms_deviation_mm)} mm</dd></div>
              <div><dt>测点</dt><dd>{panelRetention.sample_count}</dd></div></dl>
          </section>}
          {measurements?.coupled_blends?.[selected] && <section className="measurements" aria-label="桥接对应截面">
            <h2>桥接对应截面</h2>
            {measurements.coupled_blends[selected].gaussian_bound_per_mm2 !== undefined &&
              <p>整面绝对高斯曲率上界 {measurements.coupled_blends[selected].gaussian_bound_per_mm2?.toExponential(3)} mm⁻²</p>}
            {measurements.coupled_blends[selected].seam_offsets_mm && <p>起缝拾取点到实际截面端点的距离（第一边、第二边） {measurements.coupled_blends[selected].seam_offsets_mm?.map(d=>number.format(d)).join("、")} mm</p>}
            {measurements.coupled_blends[selected].patch_ranges && <p>桥接分片 {measurements.coupled_blends[selected].patch_ranges?.length} 张</p>}
            <dl>{measurements.coupled_blends[selected].stations.map(station=>{
              const title="spine_ratio" in station ? (station.spine_ratio===0 && measurements.coupled_blends?.[selected]?.periodic
                ? "起缝 · 脊线 0%" : "脊线 "+number.format(station.spine_ratio*100)+"%") :
                measurements.coupled_blends?.[selected]?.periodic && station.first_ratio===0 ? "起缝" :
                number.format(station.first_ratio*100)+"% → "+number.format(station.second_ratio*100)+"%";
              return <div key={title}><dt>{title}</dt><dd>
                <button onClick={()=>markFeature(station.section_mm[8],title,[station.section_mm])}>定位截面 {title}</button>
                {"plane_error_mm" in station && <small>截面离面偏差 {number.format(station.plane_error_mm)} mm</small>}
              </dd></div>;
            })}</dl>
          </section>}
          {regionDeformation && <section className="measurements" aria-label="曲面区域位移">
            <h2>曲面区域位移</h2>
            <dl><div><dt>全域位移上界</dt><dd>{number.format(regionDeformation.maximum_upper_bound_mm)} mm</dd></div>
              {regionDeformation.maximum_at && <div><dt>上界达成位置</dt><dd>{regionDeformation.maximum_at.map(value => number.format(value)).join(" / ")} mm</dd></div>}
              <div><dt>保留曲面</dt><dd>{regionDeformation.face_count}</dd></div>
              <div><dt>保留内环</dt><dd>{regionDeformation.inner_loops}</dd></div>
              <div><dt>共享接缝</dt><dd>{regionDeformation.shared_edges}{regionDeformation.continuity && !regionDeformation.periodic_pole &&
                " · " + (regionDeformation.continuity === "preserve" ? "维持原接缝" : regionDeformation.continuity.toUpperCase())}</dd></div>
              {regionDeformation.periodic_pole && regionDeformation.continuity && <div><dt>接缝校验</dt><dd>{regionDeformation.continuity === "preserve" ? "维持原接缝" : regionDeformation.continuity.toUpperCase()}</dd></div>}
              {regionDeformation.periodic_pole && <div><dt>局部控制点 U / V</dt><dd>{regionDeformation.periodic_pole.join(" / ")}</dd></div>}
              {Object.entries(regionDeformation.periodic_seams ?? {}).map(([axis, check]) => <div key={axis}>
                <dt>{axis} 周期接缝</dt><dd>间距 {number.format(check.position_gap_mm)} mm
                  {check.derivative_gaps.map((gap, i) => <span key={i}> · {i + 1} 阶导数差 {number.format(gap)}</span>)}</dd></div>)}</dl>
          </section>}
          {measurements?.point_clouds?.[selected] && <p>扫描测点 {measurements.point_clouds[selected].count} 个</p>}
          {cage && <section className="measurements" aria-label="细分控制笼检查"><h2>细分控制笼</h2>
            <label><input type="checkbox" checked={showCage} onChange={e=>setShowCage(e.target.checked)}/>显示三维控制笼</label>
            <p>控制点 {cage.cage_vertices} · 笼格 {cage.cage_quads} · 已加密 {cage.refined_quads} 格</p>
            <p>工程曲面 {cage.surface_patches} 片 · 对称点最大间距 {number.format(cage.symmetry_gap_mm)} mm</p>
            <p>光滑接缝最大法向角 {number.format(cage.smooth_angle_deg)}°</p>
            {cage.crease_angle_range_deg && <p>折痕 {cage.crease_edges} 条边 · 两侧法向夹角 {cage.crease_angle_range_deg.map(n=>number.format(n)).join(" 至 ")}°</p>}
          </section>}
          {measurements?.scan_surfaces?.[selected] && <ScanInspection report={measurements.scan_surfaces[selected]} locate={markFeature}/>}
          {branchCage && <section className="measurements" aria-label="分支控制笼检查">
            <h2>分支控制笼</h2>
            <label><input type="checkbox" checked={showCage} onChange={e=>setShowCage(e.target.checked)}/>显示三维分支控制笼</label>
            {selectingCage && <label>待引用控制棱<select aria-label="待引用控制棱" value={selectedGuide ?? -1}
              onChange={e=>selectCageEdge(Number(e.target.value))}><option value="-1" disabled>在视口或列表中选择</option>
              {branchCage.control_edges.map((pair,index)=><option key={index} value={index}>{pair.join("–")}</option>)}</select></label>}
            <p>{branchCage.cage_vertices} 个控制点 · {branchCage.cage_quads} 个四边形笼面</p>
            <p>光滑接缝最大法向角 {number.format(branchCage.max_smooth_angle_deg)}° · 最大间隙 {number.format(branchCage.max_seam_gap_mm)} mm</p>
            <dl>{Object.entries(branchCage.interfaces).map(([name, port])=><div key={name}>
              <dt>{name}</dt><dd>{number.format(port.area_mm2)} mm²</dd></div>)}</dl>
          </section>}
          {measurements?.scan_patches?.[selected] && <ScanPatchInspection report={measurements.scan_patches[selected]} locate={markFeature}/>}
          {developed && <section className="measurements" aria-label="可展板下料">
            <h2>可展板下料</h2>
            <dl><div><dt>下料面积</dt><dd>{number.format(developed.cut_area_mm2)} mm²</dd></div>
              <div><dt>边界长度最大误差</dt><dd>{number.format("max_contour_error_mm" in developed ? developed.max_contour_error_mm : developed.max_rail_error_mm)} mm</dd></div>
              {"inner_contours" in developed && <div><dt>内轮廓</dt><dd>{developed.inner_contours.length}</dd></div>}
              {"seam_point_mm" in developed && developed.seam_point_mm && <div><dt>切缝见证点</dt>
                <dd>{developed.seam_point_mm.map(v => number.format(v)).join(" / ")} mm</dd></div>}
              <div><dt>弦偏差上界</dt><dd>{number.format(developed.max_chord_bound_mm)} mm</dd></div>
              <div><dt>轮廓公差</dt><dd>{number.format(developed.tolerance_mm)} mm</dd></div></dl>
            <div className="history-actions">
              <button disabled={isLoading} aria-pressed={showFlat} onClick={() => { setShowFlat(!showFlat); setPicking(null); }}>
                {showFlat ? "返回三维板面" : "查看可展板展开图"}</button>
              {!branchMode && !dirty && !isPreview && revision > 0 && developedPatterns(committedMeasurements)[selected] &&
                <button disabled={isLoading} onClick={() => void run(() =>
                  api.download(basePath() + `/revisions/${revision}/developable/${selected}/flat.dxf`, `${selected}-r${revision}.dxf`))}>
                  下载可展板展开 DXF</button>}
            </div>
          </section>}
          {flat && <section className="measurements" aria-label="钣金展开">
            <h2>钣金展开</h2>
            {flat.circular_flange && <><p>{flat.circular_flange.side==="outer"?"外缘翻边":"孔口翻边"} · 等体积毛坯半径 {number.format(flat.circular_flange.stock_radius_mm)} mm</p>
              <p>自由边周长变化 {number.format(flat.circular_flange.edge_circumference_change*100)}% · 按等厚体积估算</p></>}
            {flat.hopper && <><p>料斗母线长 {number.format(flat.hopper.slant_mm)} mm · 展开扇形角 {number.format(flat.hopper.sector_angle_deg)}°</p>
              <p>扇形内外半径 {number.format(flat.hopper.sector_inner_radius_mm)} / {number.format(flat.hopper.sector_outer_radius_mm)} mm · 净面积 {number.format(flat.hopper.blank_area_mm2)} mm²</p>
              <button onClick={()=>{setShowFlat(false);markFeature(flat.hopper!.seam_line_mm[0],"料斗展开起边",[flat.hopper!.seam_line_mm]);}}>定位料斗起边</button></>}
            {flat.roll && <><p>卷壁内半径 {number.format(flat.roll.inner_radius_mm)} mm · 中性层半径 {number.format(flat.roll.neutral_radius_mm)} mm</p>
              {flat.roll.windows && <p>{flat.roll.windows.length} 个卷壁窗口 · 毛坯净面积 {number.format(flat.roll.blank_area_mm2!)} mm² · {flat.inner_contours?.length??0} 个内轮廓</p>}
              <button onClick={()=>{setShowFlat(false);markFeature(flat.roll!.seam_line_mm[0],"卷壁展开起点",[flat.roll!.seam_line_mm]);}}>定位展开起边</button></>}
            {measurements?.recognized_sheets?.[selected] && <p>识别板段 {measurements.recognized_sheets[selected].panels.length} ·
              板厚 {number.format(flat.thickness)} mm · 体积差 {number.format(measurements.recognized_sheets[selected].difference_mm3)} mm³</p>}
            <dl><div><dt>展开外形</dt><dd>{number.format(flat.length)} × {number.format(flat.width)} mm</dd></div>
              {flat.bends.map(bend => <div key={bend.id}><dt>{bend.id} · {bend.direction === "up" ? "上折" : "下折"}</dt>
                <dd>{number.format(bend.angle)}° · {number.format(bend.allowance)} mm{bend.allowance_row ? ` · ${bend.allowance_row}` : ""}{bend.opened && " · 已展开"}</dd></div>)}</dl>
            <div className="history-actions">
              <button disabled={isLoading} aria-pressed={showFlat} onClick={() => {
                setShowFlat(!showFlat);
                setPicking(null);
              }}>{showFlat ? "查看折叠模型" : "查看展开图"}</button>
              {!branchMode && revision > 0 && committedMeasurements?.sheet_metal?.[selected] && <button disabled={isLoading} onClick={() => void run(
                () => api.download(basePath() + `/revisions/${revision}/sheet-metal/${selected}/flat.dxf`, `${selected}-r${revision}.dxf`),
              )}>{dirty || isPreview ? `下载修订 ${revision} 的展开 DXF` : "下载展开 DXF"}</button>}
            </div>
          </section>}
          {laminate && <section className="measurements" aria-label="复材铺层结果">
            <h2>复材铺层</h2>
            {laminate.placement && <PlyPlacement key={project.id+"/"+selected+"/"+revision} report={laminate.placement}
              show={isPreview ? undefined : (paths,p,label)=>markFeature(p,label,paths)}
              actions={branchMode || !revision || dirty || isPreview ? undefined : {api,root:basePath(),feature:selected,revision,
                canExport:laminate.drape?.status!=="exceeds_limits",busy:isLoading,run}}/>}
            <p>{laminate.ply_count} 层 · {number.format(laminate.mass_kg)} kg</p>
            {laminate.drape && <p role="status">{laminate.drape.status === "within_limits" ? `${layupMethod}样点通过` :
              `${layupMethod}超限 · ${laminate.drape.failed.map(item => `${item.zone}/${item.ply}`).join("、")}`}</p>}
            {laminate.drape?.guide && <p>铺放导轨 {laminate.drape.guide}</p>}
            {laminate.zones.map(zone => <details key={zone.id}>
              <summary>{zone.id} · {number.format(zone.thickness_mm)} mm</summary>
              <ol>{zone.plies.map(ply => <li key={ply.id}>{ply.id} · {ply.material} · {number.format(ply.angle_deg)}° ·
                {number.format(ply.width_mm)} × {number.format(ply.height_mm)} mm
                {ply.drape && <>
                  <p>剪切角 {number.format(ply.drape.maximum_shear.value)}° · 纱线应变 {number.format(ply.drape.maximum_yarn_strain.value)}%
                    { ` · 纤维偏转 ${number.format(ply.drape.maximum_fiber_deviation.value)}°`}</p>
                  <button type="button" disabled={isPreview} onClick={() => markFeature(ply.drape!.maximum_shear.point_mm, "铺放剪切峰值")}>
                    定位 {zone.id}/{ply.id} 剪切峰值</button>
                  <button type="button" disabled={isPreview} onClick={() => markFeature(ply.drape!.maximum_yarn_strain.point_mm, "铺放应变峰值")}>
                    定位 {zone.id}/{ply.id} 应变峰值</button>
                  {ply.drape.maximum_slip && <p>滑移 {number.format(ply.drape.maximum_slip.value)} mm ·
                    折皱预测幅值 {number.format(ply.drape.wrinkle_amplitude?.value ?? 0)} mm</p>}
                  {!!ply.drape.wrinkle_amplitude?.value && <button type="button" disabled={isPreview}
                    onClick={() => markFeature(ply.drape!.wrinkle_amplitude!.point_mm, "折皱预测位置")}>
                    定位 {ply.id} 折皱</button>}
                </>}
              </li>)}</ol>
              {zone.drops?.map((drop, index) => <div key={`${drop.axis}-${drop.station}-${drop.span[0]}`}>
                <p>减层 {index + 1} · {drop.within_limits ? "通过" : "超限"} · 厚差 {number.format(drop.thickness_step_mm)} mm
                  {drop.spacing_mm !== null && ` · 间距 ${number.format(drop.spacing_mm)} mm`}</p>
                <button type="button" disabled={isPreview} onClick={() => markFeature(drop.point_mm, `减层 ${index + 1}`)}>定位减层 {index + 1}</button>
              </div>)}
            </details>)}
            {laminate.overlaps?.map(lap => <p key={lap.id}>搭接 {lap.id} · {lap.zones.join(" / ")} ·
              单侧宽 {number.format(lap.minimum_width_mm)}–{number.format(lap.maximum_width_mm)} mm</p>)}
            {laminate.transitions.map(joint => <div key={`${joint.zones.join("/")}/${joint.point_mm.join(",")}`}>
              <p>{joint.zones.join(" / ")} · {joint.within_limits ? "跨区检查通过" : "跨区超限"} ·
                {number.format(joint.angle_step_deg)}° · 厚度变化 {number.format(joint.thickness_step_mm)} mm</p>
              <button type="button" disabled={isPreview} onClick={() => markFeature(joint.point_mm, joint.zones.join(" / "))}>定位铺层分区边界</button>
            </div>)}
            {!branchMode && !!revision && committedMeasurements?.laminates?.[selected] && <button
              disabled={isLoading || committedMeasurements.laminates[selected].drape?.status === "exceeds_limits"} onClick={() => void run(
              () => api.download(basePath() + `/revisions/${revision}/laminates/${selected}/flat.dxf`, `${selected}-r${revision}-plies.dxf`),
            )}>下载铺层展开 DXF</button>}
          </section>}
          {frame && <section className="measurements" aria-label="型材下料清单"><h2>型材下料清单</h2>
            <p>{frame.material} · {frame.members.length} 支 · 总下料长 {number.format(frame.total_cut_length_mm)} mm</p>
            <table><thead><tr><th>件号</th><th>切长 mm</th><th>两端锯角</th></tr></thead>
              <tbody>{frame.members.map(item => <tr key={item.mark}><td>{item.mark}</td><td>{number.format(item.cut_length_mm)}</td>
                <td>{item.end_angles_deg.map(a => number.format(a) + "°").join(" / ")}</td></tr>)}</tbody></table>
            {frame.welds.map(weld => <p key={weld.id}>{weld.id} · {weld.members.join(" / ")} · 焊脚 {weld.leg_mm} mm · 焊长 {weld.length_mm} mm</p>)}
          </section>}
          {mold && <section className="measurements" aria-label="模具分型结果">
            <h2>模具分型</h2>
            {mold.equipment && <MoldEquipmentReport report={mold.equipment} locate={isPreview ? undefined : markFeature} revision={isPreview ? undefined : revision}/>}
            <dl>
              <div><dt>闭合分型线</dt><dd>{mold.parting_loops} 条 · {number.format(mold.parting_length_mm)} mm</dd></div>
              {mold.parting_surface && <div><dt>分型曲面</dt><dd>{mold.parting_surface} · {mold.parting_faces} 面 · {number.format(mold.parting_area_mm2)} mm²</dd></div>}
              <div><dt>凸模体积</dt><dd>{number.format(mold.core_volume_mm3)} mm³</dd></div>
              <div><dt>凹模体积</dt><dd>{number.format(mold.cavity_volume_mm3)} mm³</dd></div>
              {mold.opening_direction && <div><dt>主开模向量</dt><dd>{mold.opening_direction.map(value => number.format(value)).join(" / ")}</dd></div>}
              <div><dt>最小采样拔模角</dt><dd>{mold.minimum_sampled_draft_deg === null ? "缺少有效样点"
                : number.format(mold.minimum_sampled_draft_deg) + "°"}</dd></div>
              <div><dt>开模样点</dt><dd>{mold.opening_samples.length} 个 · {mold.opening_program?.status === "blocked" ? "互锁阻止执行"
                : mold.maximum_overlap_mm3 > 0.000001 ? `测得干涉 ${number.format(mold.maximum_overlap_mm3)} mm³` :
                  mold.opening_program?.status === "interference" ? "样点间存在干涉" :
                  mold.opening_program?.status === "indeterminate" ? "有区间未能确认" : "未测得干涉"}</dd></div>
            </dl>
            <button type="button" disabled={isPreview} onClick={() => markFeature(mold.parting_point_mm, "分型线")}>定位分型线</button>
            {mold.draft_risks.map(risk => <button key={risk.face} type="button" disabled={isPreview}
              onClick={() => markFeature(risk.point_mm, `拔模风险 ${number.format(risk.angle_deg)}°`)}>
              定位拔模风险 {risk.face} · {number.format(risk.angle_deg)}°</button>)}
            {mold.opening_program && <section aria-label="开模程序">
              <h3>开模程序</h3>
              <ol>{mold.opening_program.stages.map((stage, index) => <li key={index}>
                <strong>{stage.component === "halves" ? "凸模与凹模" : stage.component}</strong>
                <span>{` · ${number.format(stage.from_mm)} → ${number.format(stage.to_mm)} mm · ${{
                  blocked: "已被互锁阻止", interference: "测得干涉", sampled_clear: "样点无干涉",
                  continuous_clear: "全程无干涉", indeterminate: "有区间未能确认",
                }[stage.status]}`}</span>
                {stage.co_moves?.map(move => <p key={move.component}>联动 {move.component === "halves" ? "凸模与凹模" : move.component}
                  {` · ${number.format(move.from_mm)} → ${number.format(move.to_mm)} mm`}</p>)}
                {stage.continuous?.intervals.map(interval => <p key={interval.moving + ":" + interval.obstacle}>
                  {interval.moving} / {interval.obstacle} · 阶段进度 {interval.progress.map(value => number.format(value * 100) + "%").join(" 至 ")}
                  {interval.status === "indeterminate" ? " · 未能确认" : " · 首次干涉区间"}
                  {interval.witness && <button type="button" disabled={isPreview}
                    onClick={() => markFeature(interval.witness!.point_mm, `开模干涉 阶段 ${index + 1}`)}>定位区间内干涉</button>}
                </p>)}
                {stage.blocking?.map(rule => <p key={rule.component}>{rule.component === "halves" ? "凸模与凹模" : rule.component}
                  { ` 已走 ${number.format(rule.actual_mm)} mm，须先达到 ${number.format(rule.minimum_mm)} mm。`}</p>)}
                {stage.worst && <button type="button" disabled={isPreview}
                  onClick={() => markFeature(stage.worst!.point_mm, `开模干涉 阶段 ${index + 1}`)}>
                  定位阶段 {index + 1} 干涉 · {number.format(stage.worst.overlap_mm3)} mm³</button>}
              </li>)}</ol>
            </section>}
            <details><summary>开模采样结果</summary><ul>{mold.opening_samples.map(sample => <li key={sample.travel_mm}>
              {number.format(sample.travel_mm)} mm · 凸模 {number.format(sample.core_overlap_mm3)} mm³ ·
              凹模 {number.format(sample.cavity_overlap_mm3)} mm³
              {sample.core_insert_overlap_mm3 !== undefined && ` · 与侧抽芯重叠 ${number.format(sample.core_insert_overlap_mm3 + (sample.cavity_insert_overlap_mm3 ?? 0))} mm³`}
            </li>)}</ul></details>
            {mold.side_pulls?.map((pull, index) => <details key={pull.id}>
              <summary>侧抽芯 {index + 1} · {pull.side} · {number.format(pull.stroke_mm)} mm</summary>
              {pull.direction && <p>退出向量 {pull.direction.map(value => number.format(value)).join(" / ")}</p>}
              <p>侧抽芯体积 {number.format(pull.volume_mm3)} mm³ · 最大采样重叠 {number.format(pull.maximum_overlap_mm3)} mm³</p>
              <button type="button" disabled={isPreview} onClick={() => markFeature(pull.point_mm, `侧抽芯 ${index + 1}`)}>定位侧抽芯 {index + 1}</button>
              <ul>{pull.samples.map(sample => <li key={sample.travel_mm}>{number.format(sample.travel_mm)} mm · 零件重叠
                {number.format(sample.product_overlap_mm3)} mm³ · 模具重叠 {number.format(sample.tooling_overlap_mm3)} mm³</li>)}</ul>
            </details>)}
          </section>}
          {!branchMode && revision > 0 && <section className="export-controls" aria-label="导出当前修订">
            <select aria-label="导出格式" disabled={isLoading} value={exportFormat}
              onChange={(event) => setExportFormat(event.target.value as ExportFormat)}>
              <option value="step">STEP</option><option value="iges">IGES</option>
              <option value="stl" disabled={!stlAllowed}>STL</option><option value="glb">GLB</option>
            </select>
            <button disabled={isLoading || (exportFormat === "stl" && !stlAllowed)} onClick={() => void createExport()}>
              {queuedExports ? "导出当前修订 " : "下载当前修订 "}{exportFormat.toUpperCase()}
            </button>
          </section>}
          {!branchMode && exports.length > 0 && <section className="measurements" aria-label="导出任务">
            <h2>导出任务</h2>
            {exportError && <p className="error" role="alert">{exportError}</p>}
            <ul className="export-jobs">{exports.map(job => <li key={job.id}>
              <div><span>修订 {job.revision} · {job.format.toUpperCase()}</span><small>{exportState[job.status]}</small></div>
              {job.error && <p className="error">{job.error}</p>}
              {job.status === "succeeded" && <button disabled={isLoading} onClick={() => void run(
                () => api.download(basePath() + "/export-jobs/" + job.id + "/file", "revision-" + job.revision + "." + job.format)
              )}>下载</button>}
              {(job.status === "queued" || job.status === "running") && <button disabled={isLoading} onClick={() => void run(async () => {
                await api.json(basePath() + "/export-jobs/" + job.id + "/cancel", {});
                await refreshExports();
              })}>取消</button>}
            </li>)}</ul>
          </section>}
          <details>
            <summary>模型定义</summary>
            <textarea aria-label="模型定义 JSON" spellCheck={false} rows={10} value={definition}
              onChange={(event) => setDefinition(event.target.value)} disabled={isLoading} />
            <button disabled={isLoading} onClick={() => {
              try {
                const parsed = JSON.parse(definition) as Document;
                if (!parsed || !parsed.parameters || !Array.isArray(parsed.features) ||
                    !Array.isArray(parsed.outputs)) throw new Error("需要 parameters、features 和 outputs。");
                updateDraft(parsed);
                setError("");
              } catch (error) {
                setError(error instanceof Error ? error.message : String(error));
              }
            }}>应用到草稿</button>
          </details>
          </div>
          {!branchMode && <div hidden={panel !== "agent"}>
            <AgentPanel key={project.id} token={token} projectId={project.id}
              revision={revision} draft={draft} selection={selected} selectedFace={faceSelection?.reference ?? null}
              selectedEdge={edgeSelection?.reference ?? null} disabled={isLoading}
              historyId={proposalReview}
              activeProposalId={history.find(row => row.revision === revision)?.agent_proposal_id ?? null}
              onPreview={showProposal} onApply={applyProposal} onDiscard={discardProposal}
              onStart={() => setProposalReview(null)} />
          </div>}
        </aside>
      </div> : <div className="empty">
        <h1>机械设计工作台</h1>
        <p>新建项目，或从项目列表打开已有模型。</p>
      </div>}
      </>}
      </div>
    </main>
  </div>;
}

export function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem(tokenKey) ?? "");
  return token ? <Workbench token={token} disconnect={() => {
    sessionStorage.removeItem(tokenKey);
    sessionStorage.removeItem("vibecatia-design-thread");
    clearComposerJournals();
    setToken("");
  }} /> : <Connect connect={(value) => {
    sessionStorage.setItem(tokenKey, value);
    setToken(value);
  }} />;
}
