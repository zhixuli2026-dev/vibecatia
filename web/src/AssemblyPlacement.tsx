import { useState } from "react";
import { Api } from "./api";
import type { Point3, Project } from "./api";

type Occurrence = { path: string[]; names: string[]; project_id: string; revision: number };
type Transform = { translation: Point3; rotation: Point3 };

export function AssemblyPlacement({ api, projects, source, revision, target, apply }: {
  api: Api; projects: Project[]; source: string; revision: number; target: string; apply: (transform: Transform) => void;
}) {
  const [project, setProject] = useState("");
  const [assembly, setAssembly] = useState("");
  const [groups, setGroups] = useState<Project[]>([]);
  const [revisions, setRevisions] = useState<number[]>([]);
  const [version, setVersion] = useState(0);
  const [occurrences, setOccurrences] = useState<Occurrence[]>([]);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const matchingSources = occurrences.filter(item => item.project_id === source && item.revision === revision);
  const matchingTargets = occurrences.filter(item => item.project_id === target);

  async function run(operation: () => Promise<void>) {
    setBusy(true); setMessage(""); setError("");
    try { await operation(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setBusy(false); }
  }

  function resetOccurrences() {
    setVersion(0); setOccurrences([]); setFrom(""); setTo("");
  }

  async function chooseRevision(endpoint: string, value: number) {
    resetOccurrences();
    if (!value) return;
    const next = await api.json<Occurrence[]>(endpoint + `/revisions/${value}/occurrences`);
    setOccurrences(next); setVersion(value);
    const sources = next.filter(item => item.project_id === source && item.revision === revision);
    const targets = next.filter(item => item.project_id === target);
    if (sources.length === 1) setFrom(sources[0].path.join("/"));
    if (targets.length === 1) setTo(targets[0].path.join("/"));
  }

  const path = `/projects/${project}/assemblies`;
  const endpoint = path + "/" + assembly;

  return <details className="assembly-inspector-section">
    <summary>取装配中的相对坐标</summary>
    <fieldset disabled={busy}>
      <label>上下文项目<select aria-label="上下文项目" value={project} onChange={event => void run(async () => {
        const identifier = event.target.value;
        setProject(identifier); setAssembly(""); setGroups([]); setRevisions([]); resetOccurrences();
        if (identifier) {
          const rows = await api.json<Project[]>(`/projects/${identifier}/assemblies`);
          setGroups(rows.filter(item => item.current_revision > 0));
        }
      })}><option value="">选择装配所在项目</option>
        {projects.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      {project && <label>上下文装配<select aria-label="上下文装配" value={assembly} onChange={event => void run(async () => {
        const identifier = event.target.value;
        setAssembly(identifier); setRevisions([]); resetOccurrences();
        if (identifier) {
          const root = path + "/" + identifier;
          const rows = await api.json<{ revision: number }[]>(root + "/revisions");
          setRevisions(rows.map(item => item.revision));
          await chooseRevision(root, rows[0]?.revision ?? 0);
        }
      })}><option value="">{groups.length ? "选择装配" : "此项目没有已保存装配"}</option>
        {groups.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>}
      {revisions.length > 0 && <label>上下文装配修订<select aria-label="上下文装配修订" value={version}
        onChange={event => void run(() => chooseRevision(endpoint, Number(event.target.value)))}>
        {revisions.map(item => <option key={item} value={item}>修订 {item}</option>)}
      </select></label>}
      {version > 0 && <>
        {([["源实例", matchingSources, from, setFrom], ["目标实例", matchingTargets, to, setTo]] as const)
          .map(([label, options, value, update]) => <label key={label}>{label}<select aria-label={label} value={value}
            onChange={event => update(event.target.value)}>
            <option value="">{options.length ? "选择实例" : "此修订没有匹配实例"}</option>
            {options.map(item => <option key={item.path.join("/")} value={item.path.join("/")}>
              {item.names.join(" / ")} · 修订 {item.revision}
            </option>)}
          </select></label>)}
        <button type="button" disabled={!from || !to} onClick={() => void run(async () => {
          const next = await api.json<Transform>(endpoint + `/revisions/${version}/context-transform`, {
            source: from.split("/"), target: to.split("/"), source_project_id: source, source_revision: revision,
            target_project_id: target,
          });
          apply(next);
          setMessage("已采用所选装配修订中的相对坐标。");
        })}>采用装配相对坐标</button>
      </>}
    </fieldset>
    {message && <p role="status">{message}</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </details>;
}
