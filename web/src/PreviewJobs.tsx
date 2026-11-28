import { useEffect, useMemo, useRef, useState } from "react";
import { Api } from "./api";

type Kind = "part" | "assembly" | "drawing";
type Candidate = { kind: "part"; base_revision: number; document: unknown } |
  { kind: "assembly" | "drawing"; document_id: string; base_revision: number; document: unknown };
type Status = "queued" | "running" | "succeeded" | "failed" | "cancelled";
type Job<T = unknown> = { id: string; kind: Kind; status: Status; base_revision: number; document_id: string | null;
  error: string | null; measurements?: T };

const names = { part: "零件预览", assembly: "装配预览", drawing: "图纸预览" };
const labels = { queued: "排队中", running: "计算中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
const pending = (job: Job) => job.status === "queued" || job.status === "running";
const path = (project: string) => `/projects/${project}/preview-jobs`;

export async function buildPreview<T>(api: Api, project: string, candidate: Candidate, notify?: () => void) {
  const endpoint = path(project);
  let current = await api.json<Job<T>>(endpoint, { command_id: crypto.randomUUID(), preview: candidate });
  notify?.();
  const limit = Date.now() + 300_000;
  while (pending(current) && Date.now() < limit) {
    await new Promise(resolve => setTimeout(resolve, 700));
    current = await api.json<Job<T>>(`${endpoint}/${current.id}`);
  }
  if (current.status !== "succeeded") throw new Error(current.error ??
    (pending(current) ? "预览仍在后台运行，可从预览任务查看状态。" : labels[current.status]));
  return { measurements: current.measurements as T, artifact: `${endpoint}/${current.id}/artifact` };
}

export function PreviewJobs({ token, project, update }: { token: string; project: string; update: number }) {
  const api = useMemo(() => new Api(token), [token]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [request, setRequest] = useState(0);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState(false);
  const wasPending = useRef(false);
  const endpoint = path(project);

  useEffect(() => {
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const response = await api.request(endpoint, { signal: control.signal });
        const list = await response.json() as Job[];
        if (control.signal.aborted) return;
        const active = list.some(pending);
        if (active && !wasPending.current) setExpanded(true);
        wasPending.current = active;
        setJobs(list);
        setError("");
        if (active) timer = setTimeout(refresh, 1100);
      } catch (failure) {
        if (!control.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure));
      }
    }
    void refresh();
    return () => { control.abort(); clearTimeout(timer); };
  }, [api, endpoint, update, request]);

  return <details className="inspection-card" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>预览任务</summary>
    <button onClick={() => setRequest(value => value + 1)}>刷新预览任务</button>
    {error && <p role="alert" className="error">{error}</p>}
    <ul className="revision-list">{jobs.map(job => <li key={job.id}>
      <div><span>{names[job.kind]}</span><small>基础修订 {job.base_revision} · {labels[job.status]}</small>
        {job.error && <p>{job.error}</p>}</div>
      {pending(job) && <button onClick={() => void api.json(`${endpoint}/${job.id}/cancel`, {}).then(() => setRequest(value => value + 1))
        .catch(failure => setError(String(failure)))}>取消预览</button>}
      {job.status === "succeeded" && <button onClick={() => void api.download(`${endpoint}/${job.id}/artifact`,
        job.kind === "drawing" ? "sheet.json" : "preview.glb").catch(failure => setError(String(failure)))}>下载预览</button>}
    </li>)}</ul>
  </details>;
}
