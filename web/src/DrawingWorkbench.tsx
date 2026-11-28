import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import type { MeasuredMark, Project } from "./api";
import { DrawingAgent } from "./DrawingAgent";
import type { Proposal } from "./DrawingAgent";
import { DrawingAnnotations, DrawingNumber as Numeric } from "./DrawingAnnotations";
import { DrawingSectionViews, specialKinds } from "./DrawingSectionViews";
import { DraftRecovery } from "./DraftRecovery";
import { DocumentExports, enqueueDocumentExport } from "./DocumentExports";
import { EngineeringReleases } from "./EngineeringReleases";
import { ReleaseGroups } from "./ReleaseGroups";
import { useDocumentHistory } from "./documentHistory";
import type { DocumentRevision, HistoryAction } from "./documentHistory";
import { buildPreview } from "./PreviewJobs";
import { formatNumber, viewNames } from "./drawingDocument";
import type { Document, DrawingPage, Note, Point, Sheet, Source, View, ViewKind } from "./drawingDocument";

type Revision = DocumentRevision & { document: Document };

function defaultDocument(title: string): Document {
  return { title, source: null, paper: "A4", projection: "first_angle", scale: null, hidden_lines: true,
    dimension_extents: true, views: ["front", "top", "right", "isometric"].map(kind => ({
      id: kind, kind: kind as ViewKind, section_height: 0,
    })), notes: [] };
}

function sourceId(source: Source | null) {
  return source?.kind === "part" ? "part:" + source.project_id : source ? "assembly:" + source.assembly_id : "";
}

function referenceKey(document: Document) {
  return JSON.stringify([document.source, document.include_bom ?? false, document.include_frame_schedule ?? false, document.include_tooling_bom ?? false, document.views]);
}

export function SheetPreview({ sheet, onDimension, selectedDimensions = [] }: {
  sheet: Sheet; onDimension?: (id: string) => void; selectedDimensions?: string[];
}) {
  const dimensions = new Set(sheet.annotations?.filter(mark => mark.kind === "dimension").map(mark => mark.id));
  function highlight(id?: string) { return id && selectedDimensions.includes(id) ? " picked-dimension" : ""; }
  return <svg className="drawing-paper" role={onDimension ? "group" : "img"} aria-label="工程图纸预览" viewBox={`0 0 ${sheet.width} ${sheet.height}`}>
    <rect width={sheet.width} height={sheet.height} fill="white" />
    {sheet.lines.map((line, index) => line.circle ? <circle key={index} className={`drawing-line ${line.layer}${highlight(line.annotation)}`}
      cx={line.circle.center[0]} cy={sheet.height - line.circle.center[1]} r={line.circle.radius} /> :
      <polyline key={index} className={`drawing-line ${line.layer}${highlight(line.annotation)}`}
        points={line.points.map(([x, y]) => `${x},${sheet.height - y}`).join(" ")} />)}
    {sheet.texts.map((text, index) => {
      const id = text.annotation;
      const pick = id && dimensions.has(id) && onDimension ? () => onDimension(id) : undefined;
      return <text key={index} className={`drawing-text ${text.layer}${highlight(id)}`}
        role={pick ? "button" : undefined} aria-label={pick ? "拾取尺寸 " + id : undefined}
        aria-pressed={pick ? selectedDimensions.includes(id!) : undefined} tabIndex={pick ? 0 : undefined}
        onClick={pick} onKeyDown={pick ? event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); pick(); } } : undefined}
        x={text.position[0]} y={sheet.height - text.position[1]} fontSize={text.size}>{text.text}</text>;
    })}
  </svg>;
}

export function DrawingWorkbench({ token, projectId, initialDrawing, editable = true, queued = false, visible = true, onPreview }: {
  token: string; projectId: string; initialDrawing?: string; editable?: boolean; queued?: boolean; visible?: boolean; onPreview?: () => void;
}) {
  const api = new Api(token);
  const parent = "/projects/" + projectId;
  const root = parent + "/drawings";
  const [records, setRecords] = useState<Project[]>([]);
  const [parts, setParts] = useState<Project[]>([]);
  const [assemblies, setAssemblies] = useState<Project[]>([]);
  const [name, setName] = useState("");
  const [current, setCurrent] = useState<Project | null>(null);
  const [revision, setRevision] = useState(0);
  const [history, setHistory] = useState<DocumentRevision[]>([]);
  const [versions, setVersions] = useState<number[]>([]);
  const edits = useDocumentHistory(() => defaultDocument(""));
  const { draft: document, dirty } = edits;
  const [pageIndex, setPageIndex] = useState(0);
  const currentPage = Math.min(pageIndex, document.additional_pages?.length ?? 0);
  const draft: Document = currentPage ? { ...document.additional_pages![currentPage - 1], source: document.source } : document;
  const sourceKey = sourceId(document.source);
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [committed, setCommitted] = useState<Sheet | null>(null);
  const [agentSheet, setAgentSheet] = useState<Sheet | null>(null);
  const [anchors, setAnchors] = useState<{ key: string; views: Sheet["views"] } | null>(null);
  const [partDetails, setPartDetails] = useState<{ source: string; flats: string[]; developed: string[]; marks: MeasuredMark[] } | null>(null);
  const [draftCommit, setDraftCommit] = useState(0);
  const [previewed, setPreviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [format, setFormat] = useState<"pdf" | "dxf">("pdf");
  const [deliveryUpdates, setDeliveryUpdates] = useState(0);
  const locked = busy || !editable;

  useEffect(() => {
    if (!visible) return;
    const connection = new Api(token);
    let live = true;
    Promise.all([connection.json<Project[]>(root), connection.json<Project[]>(parent + "/part-sources"),
      connection.json<Project[]>(parent + "/assemblies")]).then(([documents, owned, groups]) => {
      if (live) { setRecords(documents); setParts(owned); setAssemblies(groups); }
    }).catch(failure => { if (live) setError(String(failure)); });
    return () => { live = false; };
  }, [token, root, parent, visible]);

  useEffect(() => {
    if (initialDrawing) void run(() => open(initialDrawing));
  }, [initialDrawing]);

  const partSource = draft.source?.kind === "part" ? draft.source.project_id : null;
  const partRevision = draft.source?.kind === "part" ? draft.source.revision : null;
  const pinnedPart = partSource && partRevision ? `${partSource}/revisions/${partRevision}` : null;
  useEffect(() => {
    if (!pinnedPart) return;
    const abort = new AbortController();
    void new Api(token).request("/projects/" + pinnedPart, { signal: abort.signal }).then(response => response.json())
      .then((row: { measurements?: { sheet_metal?: Record<string, unknown>; coupled_blends?: Record<string, {flat_pattern?: unknown}>; manufacturing_marks?: MeasuredMark[] } }) => {
        const developed = Object.entries(row.measurements?.coupled_blends ?? {}).filter(([, report]) => report.flat_pattern).map(([id]) => id);
        if (!abort.signal.aborted) setPartDetails({source:pinnedPart, flats:[...Object.keys(row.measurements?.sheet_metal ?? {}), ...developed],
          developed,
          marks:row.measurements?.manufacturing_marks ?? []});
      }).catch(failure => { if (!abort.signal.aborted) setError(String(failure)); });
    return () => abort.abort();
  }, [token, pinnedPart]);

  const destination = current ? root + "/" + current.id : "";
  const activeHistory = history.find(row => row.revision === revision);
  const sources = [...parts.filter(item => item.current_revision > 0).map(item => ({
    key: "part:" + item.id, label: "零件 · " + item.name, latest: item.current_revision,
  })), ...assemblies.filter(item => item.current_revision > 0).map(item => ({
    key: "assembly:" + item.id, label: "装配 · " + item.name, latest: item.current_revision,
  }))];
  const selectedModel = sources.find(item => item.key === sourceId(draft.source));
  const fullSheet = agentSheet ?? sheet;
  const displayed = currentPage ? fullSheet?.additional_pages?.[currentPage - 1] : fullSheet;
  const references = anchors?.key === referenceKey(draft) ? anchors.views : [];
  const orthographic = draft.views.filter(view => ["front", "top", "right"].includes(view.kind));
  const pinnedDetails = pinnedPart && partDetails?.source === pinnedPart ? partDetails : null;
  const availableFlats = pinnedDetails?.flats ?? [];

  async function run(work: () => Promise<void>) {
    setBusy(true); setError("");
    try { await work(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function change(patch: Partial<Document>) {
    if (!editable) return;
    edits.edit(previous => {
      if (!currentPage) return { ...previous, ...patch };
      const { source, additional_pages: _, ...page } = patch;
      return { ...previous, source: source === undefined ? previous.source : source,
        additional_pages: previous.additional_pages?.map((item, index) => index === currentPage - 1 ? { ...item, ...page } : item) };
    });
    clearPreview();
  }

  function selectPage(index: number) {
    setPageIndex(index);
    const page = index ? document.additional_pages?.[index - 1] : document;
    const result = index ? fullSheet?.additional_pages?.[index - 1] : fullSheet;
    setAnchors(page && result ? { key: referenceKey({ ...page, source: document.source }), views: result.views } : null);
  }

  function addPage() {
    const number = (document.additional_pages?.length ?? 0) + 2;
    const { source: _, additional_pages: _pages, ...next } = defaultDocument(`第 ${number} 页`);
    const page: DrawingPage = { ...next, views: next.views.slice(0, 1) };
    edits.edit(previous => ({ ...previous, additional_pages: [...(previous.additional_pages ?? []), page] }));
    setPageIndex(number - 1);
    setAnchors(null);
    clearPreview();
  }

  function removePage() {
    if (!currentPage) return;
    edits.edit(previous => ({ ...previous, additional_pages: previous.additional_pages?.filter((_, index) => index !== currentPage - 1) }));
    selectPage(0);
    clearPreview();
  }

  function clearPreview() {
    setPreviewed(false);
    setSheet(committed);
    setAgentSheet(null);
  }

  async function sourceVersions(key: string) {
    const [kind, id] = key.split(":");
    const path = kind === "part" ? "/projects/" + id : parent + "/assemblies/" + id;
    return (await api.json<{ revision: number }[]>(path + "/revisions")).map(row => row.revision);
  }

  useEffect(() => {
    if (!visible || !sourceKey) return;
    let active = true;
    void sourceVersions(sourceKey).then(rows => { if (active) setVersions(rows); })
      .catch(reason => { if (active) setError(reason instanceof Error ? reason.message : String(reason)); });
    return () => { active = false; };
  }, [visible, sourceKey, token, parent]);

  async function chooseSource(key: string) {
    if (!key) { change({ source: null, include_bom: false }); setVersions([]); return; }
    const [kind, id] = key.split(":");
    const available = await sourceVersions(key);
    if (!available.length) throw new Error("该源模型没有可用的已保存修订。");
    const source: Source = kind === "part" ? { kind, project_id: id, revision: available[0] }
      : { kind: "assembly", assembly_id: id, revision: available[0] };
    change({ source, include_bom: source.kind === "assembly" && draft.include_bom,
      include_frame_schedule: source.kind === "part" && draft.include_frame_schedule,
      include_tooling_bom: source.kind === "part" && draft.include_tooling_bom });
    setVersions(available);
  }

  async function load(path: string, existing: Project, saved: Revision | null) {
    const active = saved?.document ?? defaultDocument(existing.name);
    setRevision(saved?.revision ?? 0);
    edits.reset(active);
    setPreviewed(false);
    setAgentSheet(null);
    setSheet(null); setCommitted(null);
    setAnchors(null);
    const version = saved?.revision;
    const [rows, next, available] = await Promise.all([
      api.json<DocumentRevision[]>(path + "/revisions"),
      version ? api.json<Sheet>(path + `/revisions/${version}/sheet`) : null,
      active.source ? sourceVersions(sourceId(active.source)) : [],
    ]);
    setHistory(rows); setSheet(next); setCommitted(next); setVersions(available);
    if (next) setAnchors({ key: referenceKey(active), views: next.views });
  }

  async function open(id: string) {
    const path = root + "/" + id;
    const entry = await api.json<Project>(path);
    setCurrent(entry);
    setPageIndex(0);
    setDeliveryUpdates(0);
    const saved = entry.current_revision ? await api.json<Revision>(path + `/revisions/${entry.current_revision}`) : null;
    await load(path, entry, saved);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      const entry = await api.json<Project>(root, { name });
      setRecords(await api.json<Project[]>(root));
      setName("");
      await open(entry.id);
    });
  }

  async function save(path: string, data?: Document) {
    const saved = await api.json<Revision>(path, { base_revision: revision, command_id: crypto.randomUUID(),
      ...(data ? { document: data } : {}) });
    setDraftCommit(value => value + 1);
    await load(destination, current!, saved);
  }

  function navigate(action: HistoryAction) {
    const local = edits.navigate(action);
    if (local) {
      clearPreview();
      if (local.clean) setDraftCommit(value => value + 1);
      void run(async () => setVersions(local.document.source ? await sourceVersions(sourceId(local.document.source)) : []));
    } else if (!dirty) void run(() => save(destination + "/history/" + action));
  }

  function queueDelivery(revision: number, format: "pdf" | "dxf") {
    return run(async () => {
      if (!current) return;
      await enqueueDocumentExport(api, projectId, "drawing", current.id, revision, format);
      setDeliveryUpdates(value => value + 1);
    });
  }

  function previewProposal(proposal: Proposal) {
    return run(async () => setAgentSheet(await previewSheet(proposal.base_revision, proposal.document)));
  }

  async function previewSheet(base_revision: number, document: Document | null) {
    const body = { base_revision, document };
    if (!queued || !current) return api.json<Sheet>(destination + "/preview", body);
    const preview = await buildPreview(api, projectId, { ...body, kind: "drawing", document_id: current.id }, onPreview);
    return api.json<Sheet>(preview.artifact);
  }

  function confirmProposal(proposal: Proposal) {
    return run(async () => {
      const saved = await api.json<Revision>(destination + `/agent/proposals/${proposal.id}/apply`, { command_id: crypto.randomUUID() });
      setDraftCommit(value => value + 1);
      await load(destination, current!, saved);
    });
  }

  function noteChange(id: string, patch: Partial<Note>) {
    change({ notes: draft.notes.map(note => note.id === id ? { ...note, ...patch } : note) });
  }

  function viewChange(id: string, patch: Partial<View>) {
    change({ views: draft.views.map(view => view.id === id ? { ...view, ...patch } : view) });
  }

  function nextView(kind: ViewKind): View {
    const view = { id: kind, kind, section_height: 0 };
    if (kind === "detail") {
      const detail_from = orthographic[0].id;
      return { ...view, detail_from, detail_center: references.find(item => item.id === detail_from)?.projection_center_mm ?? [0, 0],
        detail_size: [22, 16], magnification: 2 };
    }
    if (kind === "flat_pattern") return { ...view, flat_feature: availableFlats[0] };
    return view;
  }

  const sections = draft.views.filter(view => view.kind === "section");
  const viewCapacity = draft.paper === "A3" ? 8 : 4;
  const detail = draft.views.find(view => view.kind === "detail");
  const flatPattern = draft.views.find(view => view.kind === "flat_pattern");
  const viewName = (view: View) => view.flat_feature && pinnedDetails?.developed.includes(view.flat_feature) ? "可展板展开" : viewNames[view.kind];

  return <div className="assembly-workbench drawing-workbench">
    <aside className="assembly-explorer">
      <div className="section-head"><h2>工程图文档</h2><button disabled={busy} onClick={() => void run(async () => {
        const [documents, owned, groups] = await Promise.all([api.json<Project[]>(root), api.json<Project[]>(parent + "/part-sources"),
          api.json<Project[]>(parent + "/assemblies")]);
        setRecords(documents); setParts(owned); setAssemblies(groups);
        if (draft.source) setVersions(await sourceVersions(sourceId(draft.source)));
      })}>刷新图纸来源</button></div>
      {editable && <form className="create" onSubmit={create}>
        <input aria-label="新图纸名称" placeholder="图纸名称" required disabled={busy} value={name}
          onChange={event => setName(event.target.value)} />
        <button disabled={busy}>新建图纸</button>
      </form>}
      {records.length > 0 && <select aria-label="打开图纸" value={current?.id ?? ""} disabled={busy}
        onChange={event => void run(() => open(event.target.value))}>
        <option value="" disabled>选择图纸</option>
        {records.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>}
      {current && <><h2>图纸修订</h2><ul className="revision-list">{history.map(row => <li key={row.revision}>
        <span>修订 {row.revision}{row.navigation_action ? ` · ${row.navigation_action === "undo" ? "撤销" : "重做"}` : ""}</span>
        {row.revision === revision ? <small>当前</small> :
          <button disabled={busy} onClick={() => void run(async () => {
            if (editable) await save(destination + `/revisions/${row.revision}/restore`);
            else await load(destination, current, await api.json<Revision>(destination + `/revisions/${row.revision}`));
          })}>{editable ? "恢复" : "查看"}</button>}
      </li>)}</ul></>}
      {current && editable && <DraftRecovery key={"draft-" + destination} token={token} endpoint={destination + "/draft"}
        document={document} revision={revision} dirty={dirty} disabled={busy} committed={draftCommit}
        restore={next => {
          edits.edit(next); clearPreview();
          return run(async () => setVersions(next.source ? await sourceVersions(sourceId(next.source)) : []));
        }} />}
    </aside>
    <section className="assembly-sheet" aria-label="工程图工作台">
      {error && <p role="alert" className="error">{error}</p>}
      {current ? <>
        <div className="tools">
          <h2>{current.name}</h2>
          <span className="saved-state" role="status">{busy ? "生成中" : agentSheet ? "Agent 图纸预览" : previewed ? "图纸预览" : dirty ? "有未提交修改" :
            revision ? `已保存 · 图纸修订 ${revision}` : ""}</span>
          {editable && <>
          <button disabled={busy || !(edits.canUndo || (!dirty && activeHistory?.undo_revision))}
            onClick={() => navigate("undo")}>撤销</button>
          <button disabled={busy || !(edits.canRedo || (!dirty && activeHistory?.redo_revision))}
            onClick={() => navigate("redo")}>重做</button>
          <button disabled={busy || !draft.source || !draft.views.length} onClick={() => void run(async () => {
            const next = await previewSheet(revision, document);
            const page = currentPage ? next.additional_pages?.[currentPage - 1] : next;
            setSheet(next); setAgentSheet(null); setPreviewed(true);
            setAnchors(page ? { key: referenceKey(draft), views: page.views } : null);
          })}>预览图纸</button>
          <button className="primary" disabled={busy || !!agentSheet || !dirty || !draft.source || !draft.views.length}
            onClick={() => void run(() => save(destination + "/revisions", document))}>保存图纸修订</button></>}
          <label>图纸页<select aria-label="图纸页" value={currentPage} disabled={busy} onChange={event => selectPage(Number(event.target.value))}>
            <option value={0}>第 1 页</option>{document.additional_pages?.map((_, index) => <option key={index} value={index + 1}>第 {index + 2} 页</option>)}
          </select></label>
          {editable && <><button type="button" disabled={busy || (document.additional_pages?.length ?? 0) >= 15} onClick={addPage}>添加图纸页</button>
            <button type="button" disabled={busy || !currentPage} onClick={removePage}>移除当前图纸页</button></>}
        </div>
        <div className="view-layout">
          <div className="drawing-canvas">
            {displayed ? <SheetPreview sheet={displayed} /> : <p>选择源模型后预览图纸。</p>}
          </div>
          <aside className="inspector drawing-inspector">
            {editable && <DrawingAgent key={destination} token={token} endpoint={destination} revision={revision} draft={document}
              dirty={dirty} disabled={busy} history={history} preview={previewProposal} confirm={confirmProposal}
              queueDelivery={queued ? queueDelivery : undefined}
              dismiss={() => setAgentSheet(null)} describeSource={document => {
                const source = sources.find(item => item.key === sourceId(document.source));
                return source && document.source ? `${source.label} · 修订 ${document.source.revision}` : "源模型";
              }} />}
            <h2>图纸来源</h2>
            {draft.source && selectedModel && draft.source.revision < selectedModel.latest && <div className="history-actions">
              <span role="status">来源已有修订 {selectedModel.latest}</span>
              {editable && <button type="button" disabled={busy} onClick={() => {
                if (draft.source) change({ source: { ...draft.source, revision: selectedModel.latest } });
              }}>采用图纸来源新修订</button>}
            </div>}
            <select aria-label="图纸源模型" value={sourceId(draft.source)} disabled={locked}
              onChange={event => void run(() => chooseSource(event.target.value))}>
              <option value="">选择源零件或装配</option>
              {sources.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
            </select>
            {draft.source && <select aria-label="图纸源修订" disabled={locked} value={draft.source.revision} onChange={event => {
              if (draft.source) change({ source: { ...draft.source, revision: Number(event.target.value) } });
            }}>{versions.map(value => <option key={value} value={value}>修订 {value}</option>)}</select>}
            {editable && draft.source && selectedModel && selectedModel.latest > draft.source.revision && <button disabled={busy}
              onClick={() => void run(() => chooseSource(selectedModel.key))}>采用源模型修订 {selectedModel.latest}</button>}
            <div className="assembly-inspector-section">
              <label>图纸标题<input value={draft.title} disabled={locked} onChange={event => change({ title: event.target.value })} /></label>
              <label>图幅<select aria-label="图幅" value={draft.paper} disabled={locked}
                onChange={event => change({ paper: event.target.value as Document["paper"] })}><option>A4</option><option>A3</option></select></label>
              <label>投影法<select aria-label="投影法" value={draft.projection} disabled={locked}
                onChange={event => change({ projection: event.target.value as Document["projection"] })}>
                <option value="first_angle">第一角法</option><option value="third_angle">第三角法</option>
              </select></label>
              <label className="feature-check"><input type="checkbox" checked={draft.scale === null} disabled={locked}
                onChange={event => change({ scale: event.target.checked ? null : 1 })} />自动比例</label>
              {draft.scale !== null && <Numeric label="比例倍率" value={draft.scale} disabled={locked} change={scale => change({ scale })} />}
              <label className="feature-check"><input type="checkbox" checked={draft.hidden_lines} disabled={locked}
                onChange={event => change({ hidden_lines: event.target.checked })} />隐藏线</label>
              <label className="feature-check"><input type="checkbox" checked={draft.dimension_extents} disabled={locked}
                onChange={event => change({ dimension_extents: event.target.checked })} />外形尺寸</label>
              {draft.source?.kind === "assembly" && <label className="feature-check"><input type="checkbox"
                checked={!!draft.include_bom} disabled={locked || !!draft.annotations?.some(mark => mark.kind === "balloon")}
                onChange={event => change({ include_bom: event.target.checked })} />
                装配明细表</label>}
              {draft.source?.kind === "part" && <label className="feature-check"><input type="checkbox"
                checked={!!draft.include_frame_schedule} disabled={locked} onChange={event => change({ include_frame_schedule: event.target.checked })}/>
                型材下料与焊缝表</label>}
              {draft.source?.kind === "part" && <label className="feature-check"><input type="checkbox"
                checked={!!draft.include_tooling_bom} disabled={locked} onChange={event => change({ include_tooling_bom:event.target.checked })}/>
                模架明细表</label>}
            </div>
            <section aria-label="选用图纸视图" className="assembly-inspector-section"><h2>视图</h2>
              {Object.entries(viewNames).filter(([kind]) => !specialKinds.has(kind)).map(([kind, title]) => {
                const active = draft.views.find(view => view.kind === kind);
                const enabled = !!active;
                const unavailable = kind === "detail" ? !orthographic.length : kind === "flat_pattern" ? !availableFlats.length : false;
                return <label key={kind} className="feature-check"><input type="checkbox" checked={enabled}
                  disabled={locked || (!enabled && (draft.views.length >= viewCapacity || unavailable)) ||
                    !!draft.annotations?.some(mark => draft.views.some(view => view.kind === kind && view.id === mark.view)) ||
                    (enabled && active.id === detail?.detail_from)}
                  onChange={event => change({
                    views: event.target.checked ? [...draft.views, nextView(kind as ViewKind)]
                      : draft.views.filter(view => view.kind !== kind),
                  })} />{kind === "flat_pattern" && pinnedDetails?.developed.length ? "展开视图" : title}</label>;
              })}
              {sections.map((section, index) => <div className="feature-row" key={section.id}>
                <Numeric label={index ? `剖切 ${index + 1} Z mm` : "剖切 Z mm"} value={section.section_height} disabled={locked}
                  change={section_height => viewChange(section.id, { section_height })} />
                {index > 0 && <button type="button" disabled={locked || draft.annotations?.some(mark => mark.view === section.id)}
                  onClick={() => change({ views: draft.views.filter(view => view.id !== section.id) })}>移除剖切 {index + 1}</button>}
              </div>)}
              {!!sections.length && <button type="button" disabled={locked || draft.views.length >= viewCapacity} onClick={() => {
                let suffix = 2;
                while (draft.views.some(view => view.id === `section${suffix}`)) suffix += 1;
                change({ views: [...draft.views, { ...nextView("section"), id: `section${suffix}`, section_height: sections.at(-1)!.section_height }] });
              }}>添加剖切视图</button>}
              {detail && <fieldset className="drawing-note"><legend>局部详图范围</legend>
                <label>母视图<select disabled={locked} value={detail.detail_from} onChange={event => {
                  const detail_from = event.target.value;
                  viewChange(detail.id, { detail_from,
                    detail_center: references.find(item => item.id === detail_from)?.projection_center_mm ?? [0, 0] });
                }}>
                  {orthographic.map(view => <option key={view.id} value={view.id}>{viewNames[view.kind]}</option>)}
                </select></label>
                {([ ["detail_center", "范围中心 X mm", "范围中心 Y mm"], ["detail_size", "范围宽 mm", "范围高 mm"] ] as const)
                  .flatMap(([key, x, y]) => [x, y].map((label, index) => <Numeric key={label} label={label}
                    value={detail[key]?.[index] ?? 0} min={key === "detail_size" ? 0.000001 : undefined} disabled={locked}
                    change={value => {
                      const point: Point = [...(detail[key] ?? [0, 0])]; point[index] = value;
                      viewChange(detail.id, { [key]: point });
                    }} />))}
                <Numeric label="相对放大倍率" value={detail.magnification ?? 2} min={1.25} max={10} disabled={locked}
                  change={magnification => viewChange(detail.id, { magnification })} />
              </fieldset>}
              {flatPattern && <label>展开特征<select aria-label="展开特征" disabled={locked} value={flatPattern.flat_feature}
                onChange={event => viewChange(flatPattern.id, { flat_feature: event.target.value })}>
                {!availableFlats.includes(flatPattern.flat_feature ?? "") && <option value={flatPattern.flat_feature}>当前特征不可用</option>}
                {availableFlats.map(id => <option key={id}>{id}</option>)}
              </select></label>}
              {[...orthographic, ...(flatPattern ? [flatPattern] : [])].map(view => <fieldset
                key={view.id} className="drawing-note">
                <legend>{viewName(view)}标注</legend>
                {([["center_marks", "孔中心线"], ["hole_callouts", "孔径标注"]] as const).map(([key, text]) =>
                  <label key={key} className="feature-check"><input type="checkbox" aria-label={viewName(view) + text}
                    checked={!!view[key]} disabled={locked} onChange={event => change({ views: draft.views.map(item =>
                      item.id === view.id ? { ...item, [key]: event.target.checked } : item) })} />{text}</label>)}
              </fieldset>)}
            </section>
            {draft.source && <DrawingSectionViews key={destination + "/" + currentPage} token={token} endpoint={destination}
              source={draft.source} views={draft.views} annotations={draft.annotations ?? []} locked={locked} capacity={viewCapacity}
              change={views => change({ views })} />}
            <DrawingAnnotations disabled={busy} editable={editable} draft={draft}
              references={references} manufacturing={pinnedDetails?.marks ?? []}
              results={previewed || !dirty ? displayed?.annotations : undefined}
              loadReferences={() => void run(async () => {
                const next = await api.json<Sheet>(destination + "/preview", { base_revision: revision,
                  document: currentPage ? { ...document, additional_pages: document.additional_pages?.map((item, index) =>
                    index === currentPage - 1 ? { ...item, annotations: [], notes: [] } : item) } : { ...document, annotations: [], notes: [] } });
                const page = currentPage ? next.additional_pages?.[currentPage - 1] : next;
                setAnchors(page ? { key: referenceKey(draft), views: page.views } : null);
              })} change={annotations => change({ annotations })} />
            <section className="assembly-inspector-section" aria-label="图纸说明"><h2>图纸说明</h2>
              {draft.notes.map(note => <fieldset className="drawing-note" key={note.id}>
                <legend>{note.id}</legend>
                <label>说明文字<input value={note.text} disabled={locked} maxLength={120}
                  onChange={event => noteChange(note.id, { text: event.target.value })} /></label>
                <Numeric label="纸上 X mm" value={note.position[0]} disabled={locked} change={x => noteChange(note.id, { position: [x, note.position[1]] })} />
                <Numeric label="纸上 Y mm" value={note.position[1]} disabled={locked} change={y => noteChange(note.id, { position: [note.position[0], y] })} />
                {editable && <button disabled={busy} onClick={() => change({ notes: draft.notes.filter(item => item.id !== note.id) })}>删除说明</button>}
              </fieldset>)}
              {editable && <button disabled={busy || draft.notes.length >= 20} onClick={() => {
                let index = 1;
                while (draft.notes.some(note => note.id === `note${index}`)) index += 1;
                change({ notes: [...draft.notes, { id: `note${index}`, text: "加工说明", position: [10, 25] }] });
              }}>添加说明</button>}
            </section>
            {displayed && <section aria-label="图纸测量" className="measurements"><h2>比例 {displayed.scale_label}</h2>
              <dl>{displayed.views.map(view => <div key={view.id}><dt>{viewNames[view.kind]}</dt>
                <dd>{view.size.map(value => formatNumber.format(value)).join(" × ")} mm</dd></div>)}</dl>
              {displayed.bom && <table aria-label="工程图装配明细表">
                <thead><tr><th>件号</th><th>名称</th><th>修订</th><th>数量</th></tr></thead>
                <tbody>{displayed.bom.map(row => <tr key={row.item}><td>{row.item}</td><td>{row.name}</td>
                  <td>{row.revision}</td><td>{row.quantity}</td></tr>)}</tbody>
              </table>}
            </section>}
            {revision > 0 && <><div className="export-controls"><select aria-label="图纸导出格式" value={format} disabled={busy}
              onChange={event => setFormat(event.target.value as "pdf" | "dxf")}>
              <option value="pdf">PDF</option><option value="dxf">DXF</option>
            </select><button disabled={busy} onClick={() => void run(() => api.download(
              destination + `/revisions/${revision}/export/${format}`, `drawing-${revision}.${format}`,
            ))}>下载图纸</button>
            {queued && editable && <button disabled={busy} onClick={() => void queueDelivery(revision, format)}>后台导出图纸</button>}
            </div>
            {queued && <DocumentExports key={"delivery-" + current.id} token={token} project={projectId} document={current.id}
              update={deliveryUpdates} editable={editable} />}
            {queued && <EngineeringReleases key={"approval-" + current.id} token={token} project={projectId}
              drawing={current.id} revision={revision} source={document.source?.kind === "assembly" ? document.source.revision : null}
              sourceAssembly={document.source?.kind === "assembly" ? document.source.assembly_id : null}
              canSubmit={!busy && !dirty && document.source?.kind === "assembly"} editable={editable} />}
            {queued && <ReleaseGroups token={token} project={projectId} parts={parts} editable={editable} visible={visible} />}</>}
          </aside>
        </div>
      </> : <div className="empty"><h1>工程图</h1><p>新建图纸，选择已保存的零件或装配修订。</p></div>}
    </section>
  </div>;
}
