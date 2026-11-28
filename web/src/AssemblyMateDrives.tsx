import { useEffect, useState } from "react";
import type { Api } from "./api";
import type { Mate } from "./AssemblyMates";

export function AssemblyMateDrives({ api, sourcePath, values, disabled, change }: {
  api: Api; sourcePath: string; values: Record<string, number>; disabled: boolean;
  change: (values: Record<string, number>) => void;
}) {
  const [mates, setMates] = useState<Mate[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    setMates(null);
    setError("");
    void api.json<{ document: { mates?: Mate[] } }>(sourcePath).then(row => {
      if (current) setMates((row.document.mates ?? []).filter(m => m.kind === "plane" || m.kind === "angle"));
    }).catch(reason => { if (current) setError(String(reason)); });
    return () => { current = false; };
  }, [api, sourcePath]);

  function remove(id: string) {
    const next = { ...values };
    delete next[id];
    change(next);
  }
  return <details><summary>实例工作位</summary>
    {error && <p role="alert">{error}</p>}
    {!error && mates === null && <p role="status">正在读取源配合…</p>}
    {mates?.length === 0 && <p>此子装配没有距离或角度配合。</p>}
    {mates?.map(mate => <div key={mate.id} className="feature-row">
      <label className="feature-check"><input type="checkbox" disabled={disabled} checked={mate.id in values}
        onChange={event => event.target.checked
          ? change({ ...values, [mate.id]: mate.kind === "plane" ? mate.gap ?? 0 : mate.angle ?? 0 })
          : remove(mate.id)} />驱动 {mate.id}</label>
      {mate.id in values && <label>{mate.kind === "plane" ? "间隙 mm" : "角度 °"}<input type="number" step="any"
        aria-label={mate.id + (mate.kind === "plane" ? " 间隙 mm" : " 角度 °")} disabled={disabled} value={values[mate.id]}
        onChange={event => { if (Number.isFinite(event.target.valueAsNumber)) change({ ...values, [mate.id]: event.target.valueAsNumber }); }} /></label>}
    </div>)}
    {mates && Object.keys(values).filter(id => !mates.some(m => m.id === id)).map(id => <p key={id}>
      来源缺少配合 {id} <button disabled={disabled} onClick={() => remove(id)}>移除失效驱动 {id}</button></p>)}
  </details>;
}
