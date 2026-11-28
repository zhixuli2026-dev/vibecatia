import { useState } from "react";
import { Api } from "./api";
import type { ExportFormat, Measurements, RevisionSummary } from "./api";
import { Viewport } from "./Viewport";
import { formatMark } from "./ManufacturingMarks";
import type { ViewportItems } from "./Viewport";

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });

export function ReadOnlyPart({ api, project, revision, mesh, revisions, measurements, items }: {
  api: Api; project: string; revision: number; mesh: ArrayBuffer | null; revisions: RevisionSummary[];
  measurements: Measurements | null; items: ViewportItems;
}) {
  const [selection, setSelection] = useState<{ revision: number; mesh: ArrayBuffer; measurements: Measurements } | null>(null);
  const [format, setFormat] = useState<ExportFormat>("step");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const version = selection?.revision ?? revision;
  const report = selection?.measurements ?? measurements;
  const endpoint = `/projects/${project}/revisions/`;

  async function run(action: () => Promise<void>) {
    setError(""); setPending(true);
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setPending(false); }
  }

  return <section className="view-layout" aria-label="只读零件">
    <Viewport mesh={selection?.mesh ?? mesh} items={selection ? undefined : items}
      marks={report?.manufacturing_marks?.map(mark => ({ id: mark.id, position: mark.position_mm, text: formatMark(mark) }))} />
    <aside className="inspector">
      <h2>查看修订</h2>
      {error && <p className="error" role="alert">{error}</p>}
      {revision > 0 && <label>零件修订<select aria-label="零件修订" value={version} disabled={pending}
        onChange={event => void run(async () => {
          const value = Number(event.target.value);
          if (value === revision) { setSelection(null); return; }
          const record = revisions.find(row => row.revision === value);
          if (record) setSelection({ revision: value, measurements: record.measurements,
            mesh: await api.mesh(endpoint + value + "/export/glb") });
        })}>
        {revisions.map(row => <option key={row.revision} value={row.revision}>修订 {row.revision}</option>)}
      </select></label>}
      {report && <section className="measurements">
        <dl><div><dt>外形</dt><dd>{report.size.map(value => number.format(value)).join(" × ")} mm</dd></div>
          <div><dt>体积</dt><dd>{number.format(report.volume)} mm³</dd></div>
          <div><dt>实体</dt><dd>{report.solid_count}</dd></div>
        </dl>
        {!!report.manufacturing_marks?.length && <ul aria-label="三维制造标注">
          {report.manufacturing_marks.map(mark => <li key={mark.id}>{formatMark(mark)}</li>)}
        </ul>}
      </section>}
      {version > 0 && <div className="export-controls">
        <select aria-label="只读零件导出格式" value={format} disabled={pending}
          onChange={event => setFormat(event.target.value as ExportFormat)}>
          <option value="step">STEP</option><option value="iges">IGES</option><option value="stl">STL</option><option value="glb">GLB</option>
        </select>
        <button disabled={pending} onClick={() => void run(() => api.download(
          endpoint + version + "/export/" + format, `revision-${version}.${format}`,
        ))}>下载只读修订</button>
      </div>}
    </aside>
  </section>;
}
