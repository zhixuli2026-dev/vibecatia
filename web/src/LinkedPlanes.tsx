import { useState } from "react";
import type { FormEvent } from "react";
import { Euler, MathUtils, Vector3 } from "three";
import { Api } from "./api";
import type { Document, Feature, LinkedDatum, LinkedPlane, PlaneSupport, Point3, Project, RevisionSummary } from "./api";
import { AssemblyPlacement } from "./AssemblyPlacement";
import { kinds, nextFeatureId } from "./model";

type Status = { feature: string; publication: string; revision: number; name?: string;
  latest_revision?: number; state: "pinned" | "update" | "repair" | "missing" };
type Impact = { id: string; name: string; kind: "part" | "assembly" | "drawing"; revision: number;
  feature: string | null; depth: number; source_revision: number };

const states = { pinned: "已固定", update: "源有新修订", repair: "新修订需要重绑", missing: "无法解析源修订" };
const documents = { part: "零件", assembly: "装配", drawing: "工程图" };
const axes = ["X", "Y", "Z"] as const;
const origin: Point3 = [0, 0, 0];
const supported = new Set(["sketch", "constrained_sketch", "holes", "rib", "datum_plane", "mirror", "draft"]);
const types = { publication: "plane", point_publication: "point", axis_publication: "axis" } as const;
const datumKinds = { publication: "datum_plane", point_publication: "datum_point", axis_publication: "datum_axis" } as const;
const datumNames = { publication: "平面", point_publication: "点", axis_publication: "轴线" };

function linked(feature: Feature): LinkedDatum | null {
  if (feature.link && (feature.kind === "datum_axis" || feature.kind === "datum_point")) return feature.link as LinkedDatum;
  const support = feature.support as PlaneSupport | undefined;
  return support && "kind" in support && support.kind === "publication" ? support : null;
}

function VectorInput({ label, unit, value, change }: { label: string; unit: string; value: Point3;
  change: (value: Point3) => void }) {
  return <fieldset><legend>{label}</legend>
    {axes.map((axis, index) => <label key={axis}>{axis} {unit}
      <input type="number" step="any" aria-label={label + " " + axis + " " + unit} value={value[index]}
        onChange={event => {
          if (!Number.isFinite(event.target.valueAsNumber)) return;
          const next: Point3 = [...value]; next[index] = event.target.valueAsNumber; change(next);
        }} />
    </label>)}
  </fieldset>;
}

export function LinkedPlanes({ api, project, projects, document, revision, disabled, apply, sketch, applyDatum }: {
  api: Api; project: Project; projects: Project[]; document: Document; revision: number; disabled: boolean;
  apply: (featureId: string, support: PlaneSupport) => void; sketch: (support: LinkedPlane) => void;
  applyDatum: (feature: Feature) => void;
}) {
  const [source, setSource] = useState("");
  const [revisions, setRevisions] = useState<RevisionSummary[]>([]);
  const [version, setVersion] = useState(0);
  const [publication, setPublication] = useState("");
  const [target, setTarget] = useState("");
  const [kind, setKind] = useState<LinkedDatum["kind"]>("publication");
  const [translation, setTranslation] = useState<Point3>(origin);
  const [rotation, setRotation] = useState<Point3>(origin);
  const [statuses, setStatuses] = useState<{ document: Document; items: Status[] } | null>(null);
  const [impacts, setImpacts] = useState<Impact[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const options = projects.filter(item => item.id !== project.id && item.current_revision > 0);
  const items = document.features.flatMap(feature => {
    const reference = linked(feature);
    return reference ? [{ feature, reference }] : [];
  });
  const sourceNames = Object.entries(revisions.find(item => item.revision === version)?.measurements.publications ?? {})
    .flatMap(([name, frame]) => frame.kind === types[kind] ? [name] : []);

  async function run(operation: () => Promise<void>) {
    setBusy(true); setError("");
    try { await operation(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setBusy(false); }
  }

  async function choose(identifier: string, desired?: LinkedDatum) {
    setSource(identifier);
    setRevisions([]); setVersion(0); setPublication("");
    if (!identifier) return;
    const rows = await api.json<RevisionSummary[]>("/projects/" + identifier + "/revisions");
    setRevisions(rows);
    const selected = rows.find(item => item.revision === desired?.revision) ?? rows[0];
    setVersion(selected?.revision ?? 0);
    if (desired && selected?.measurements.publications?.[desired.publication]?.kind === types[desired.kind]) {
      setPublication(desired.publication);
    }
  }

  function assign(featureId: string, reference: LinkedDatum) {
    if (reference.kind === "publication") {
      if (featureId) apply(featureId, reference);
      else sketch(reference);
      return;
    }
    const kind = datumKinds[reference.kind];
    applyDatum({ id: featureId || nextFeatureId(document, kind), kind, link: reference });
  }

  function detach(feature: Feature, reference: LinkedDatum) {
    if (!reference.frame) return;
    if (reference.kind === "publication") {
      apply(feature.id, { kind: "fixed_plane", frame: reference.frame, translation: reference.translation, rotation: reference.rotation });
      return;
    }
    const [rx, ry, rz] = (reference.rotation ?? origin).map(MathUtils.degToRad);
    const transform = new Euler(rx, ry, rz, "ZYX");
    const point = new Vector3(...reference.frame.origin).applyEuler(transform).add(new Vector3(...(reference.translation ?? origin)));
    if (reference.kind === "point_publication") {
      applyDatum({ id: feature.id, kind: "datum_point", position: point.toArray() });
    } else {
      const end = new Vector3(...reference.frame.direction).applyEuler(transform).add(point);
      applyDatum({ id: feature.id, kind: "datum_axis", start: point.toArray(), end: end.toArray() });
    }
  }

  function attach(event: FormEvent) {
    event.preventDefault();
    if (!source || !version || !publication) return;
    const reference: LinkedDatum = { kind, project_id: source, revision: version, publication, translation, rotation };
    assign(target, reference);
  }

  return <details className="inspection-card">
    <summary>关联基准</summary>
    {items.length > 0 && <ul className="revision-list">{items.map(({ feature, reference }) => {
      const checked = statuses?.document === document ? statuses.items.find(item => item.feature === feature.id) : undefined;
      const name = checked?.name ?? projects.find(item => item.id === reference.project_id)?.name;
      return <li key={feature.id}><div>
        <strong>{feature.id}</strong>
        <div>{name ?? "源零件"} · {reference.publication} · 修订 {reference.revision}</div>
        {checked && <small>{states[checked.state]}{checked.latest_revision && checked.latest_revision > reference.revision ?
          ` · 修订 ${checked.latest_revision}` : ""}</small>}
        <div className="history-actions">
          {checked?.state === "update" && checked.latest_revision && <button disabled={disabled || busy} onClick={() =>
            assign(feature.id, { ...reference, revision: checked.latest_revision!, frame: undefined })}>采用源修订 {checked.latest_revision}</button>}
          <button disabled={disabled || busy} onClick={() => void run(async () => {
            setKind(reference.kind); setTarget(feature.id); setTranslation(reference.translation ?? origin); setRotation(reference.rotation ?? origin);
            await choose(reference.project_id, reference);
          })}>重绑 {feature.id}</button>
          {reference.frame && <button disabled={disabled || busy} onClick={() => detach(feature, reference)}>
            断开并保留基准 {feature.id}</button>}
        </div>
      </div></li>;
    })}</ul>}
    <div className="history-actions">
      {items.length > 0 && document.outputs.length > 0 && <button disabled={disabled || busy} onClick={() => void run(async () => {
        setStatuses({ document, items: await api.json<Status[]>("/projects/" + project.id + "/links/status",
          { base_revision: revision, document }) });
      })}>检查源修订</button>}
      {revision > 0 && <button disabled={disabled || busy} onClick={() => void run(async () => {
        setImpacts(await api.json<Impact[]>("/projects/" + project.id + "/links/impact"));
      })}>查看下游影响</button>}
    </div>
    {impacts && (impacts.length ? <ul className="revision-list" aria-label="下游文档">
      {impacts.map((item, index) => <li key={index}>
        <span>{documents[item.kind]} · {item.name} · 修订 {item.revision}{item.feature ? " · " + item.feature : ""}</span>
        <small>{item.depth} 级 · 采用源修订 {item.source_revision}</small>
      </li>)}
    </ul> : <p>当前没有下游文档引用此零件修订。</p>)}
    {options.length > 0 && <form className="inspection-form" onSubmit={attach}>
      <fieldset disabled={disabled || busy}>
        <label>基准类型<select aria-label="关联基准类型" value={kind} onChange={event => {
          setKind(event.target.value as LinkedDatum["kind"]); setTarget(""); setPublication("");
        }}>{Object.entries(datumNames).map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select></label>
        <label>源零件<select aria-label="关联源零件" value={source} onChange={event => void run(() => choose(event.target.value))}>
          <option value="">选择源零件</option>
          {options.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        {revisions.length > 0 && <label>源修订<select aria-label="关联源修订" value={version} onChange={event => {
          setVersion(Number(event.target.value)); setPublication("");
        }}>{revisions.map(item => <option key={item.revision} value={item.revision}>修订 {item.revision}</option>)}</select></label>}
        {version > 0 && <label>发布{datumNames[kind]}<select aria-label={"关联发布" + datumNames[kind]} value={publication}
          onChange={event => setPublication(event.target.value)}>
          <option value="">{sourceNames.length ? "选择" + datumNames[kind] : "此修订没有发布" + datumNames[kind]}</option>
          {sourceNames.map(name => <option key={name}>{name}</option>)}
        </select></label>}
        <label>使用位置<select aria-label="关联使用位置" value={target} onChange={event => setTarget(event.target.value)}>
          <option value="">{kind === "publication" ? "新建约束草图" : "新建基准" + datumNames[kind]}</option>
          {document.features.filter(feature => kind === "publication" ? supported.has(feature.kind) : feature.kind === datumKinds[kind]).map(feature =>
            <option key={feature.id} value={feature.id}>{feature.id} · {kinds[feature.kind]}</option>)}
        </select></label>
        <details><summary>源到零件的坐标变换</summary>
          {version > 0 && <AssemblyPlacement key={source + ":" + version} api={api} projects={projects} source={source}
            revision={version} target={project.id} apply={placement => {
              setTranslation(placement.translation); setRotation(placement.rotation);
            }} />}
          <VectorInput label="平移" unit="mm" value={translation} change={setTranslation} />
          <VectorInput label="旋转" unit="°" value={rotation} change={setRotation} />
        </details>
        <button disabled={!source || !version || !publication}>{target ? "应用关联基准" : kind === "publication" ?
          "在关联平面绘制草图" : "新建关联" + datumNames[kind]}</button>
      </fieldset>
    </form>}
    {error && <p role="alert" className="error">{error}</p>}
  </details>;
}
