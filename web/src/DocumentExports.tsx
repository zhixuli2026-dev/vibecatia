import { useEffect, useMemo, useState } from "react";
import { Api } from "./api";
import type { ExportFormat, ExportJob } from "./api";

type Kind = "assembly" | "drawing";
type Format = ExportFormat | "pdf" | "dxf";
type Job = Omit<ExportJob, "format"> & { format: Format | "zip"; document_kind?: Kind | "release"; approval_id?: string };

const status = { queued: "排队中", running: "生成中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
const pending = (job: Job) => job.status === "queued" || job.status === "running";

export function enqueueDocumentExport(api: Api, project: string, kind: Kind, id: string, revision: number, format: Format) {
  return api.json<Job>(`/projects/${project}/document-export-jobs`, {
    command_id: crypto.randomUUID(), delivery: { kind, document_id: id, revision, format },
  });
}

export function DocumentExports({ token, project, document, update, editable }: {
  token: string; project: string; document: string; update: number; editable: boolean;
}) {
  const api = useMemo(() => new Api(token), [token]);
  const endpoint = `/projects/${project}/export-jobs`;
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState("");
  const [request, refresh] = useState(0);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const response = await api.request(endpoint, { signal: controller.signal });
        const rows = (await response.json() as Job[]).filter(job => job.document_id === document && !job.approval_id);
        if (controller.signal.aborted) return;
        setJobs(rows); setError("");
        if (rows.some(pending)) timer = setTimeout(read, 1100);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure));
      }
    }
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, endpoint, document, update, request]);

  useEffect(() => { if (update) setExpanded(true); }, [update]);

  return <details className="inspection-card" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>文档导出任务</summary>
    <button type="button" onClick={() => refresh(value => value + 1)}>刷新文档导出任务</button>
    {error && <p role="alert" className="error">{error}</p>}
    <ul className="revision-list">{jobs.map(job => <li key={job.id}>
      <div><span>修订 {job.revision} · {job.format.toUpperCase()}</span><small>{status[job.status]}</small>
        {job.error && <p>{job.error}</p>}</div>
      {editable && pending(job) && <button type="button" onClick={() => void api.json(`${endpoint}/${job.id}/cancel`, {})
        .then(() => refresh(value => value + 1)).catch(failure => setError(String(failure)))}>取消文档导出</button>}
      {job.status === "succeeded" && <button type="button" onClick={() => void api.download(`${endpoint}/${job.id}/file`,
        `${job.document_kind}-${job.revision}.${job.format}`).catch(failure => setError(String(failure)))}>下载文档工件</button>}
    </li>)}</ul>
  </details>;
}
