import { useEffect, useState } from "react";
import type { Api } from "./api";
import type { Mate } from "./AssemblyMates";

type Plane = { instance: string; side?: string; publication?: string };
type External = { kind: "external_plane"; target: Plane; moving?: "first" | "second"; offset?: number };
export type MateDrives = Record<string, number | External>;
type Peer = { id: string; name: string };

function ExternalFields({ id, drive, peers, update }: { id: string; drive: External; peers: Peer[]; update: (value: External) => void }) {
  const target = drive.target;
  return <>
    <label>外部组件<select aria-label={id + " 外部组件"} value={target.instance}
      onChange={event => update({ ...drive, target: { instance: event.target.value, side: "-X" } })}>
      {peers.map(peer => <option key={peer.id} value={peer.id}>{peer.name}</option>)}</select></label>
    <label>参考面<select aria-label={id + " 外部参考面"} value={target.side ?? "named"} onChange={event =>
      update({ ...drive, target: event.target.value === "named" ? { instance: target.instance, publication: "" }
        : { instance: target.instance, side: event.target.value } })}>
      {["+X", "-X", "+Y", "-Y", "+Z", "-Z"].map(side => <option key={side}>{side}</option>)}
      <option value="named">发布平面</option></select></label>
    {target.side === undefined && <label>发布名称<input aria-label={id + " 发布平面名称"} value={target.publication ?? ""}
      onChange={event => update({ ...drive, target: { instance: target.instance, publication: event.target.value } })} /></label>}
    <label>活动面<select aria-label={id + " 活动面"} value={drive.moving ?? "second"}
      onChange={event => update({ ...drive, moving: event.target.value as External["moving"] })}>
      <option value="first">配合第一面</option><option value="second">配合第二面</option></select></label>
    <label>沿参考面法向偏置 mm<input type="number" step="any" aria-label={id + " 参考偏置 mm"} value={drive.offset ?? 0}
      onChange={event => { if (Number.isFinite(event.target.valueAsNumber)) update({ ...drive, offset: event.target.valueAsNumber }); }} /></label>
  </>;
}

export function AssemblyMateDrives({ api, sourcePath, peers, values, disabled, change }: {
  api: Api; sourcePath: string; peers: Peer[]; values: MateDrives; disabled: boolean;
  change: (values: MateDrives) => void;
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
    {mates?.map(mate => {
      const drive = values[mate.id];
      const initial = mate.kind === "plane" ? mate.gap ?? 0 : mate.angle ?? 0;
      const set = (value: number | External) => change({ ...values, [mate.id]: value });
      return <fieldset key={mate.id} className="feature-row" disabled={disabled}>
      <label className="feature-check"><input type="checkbox" disabled={disabled} checked={mate.id in values}
        onChange={event => event.target.checked
          ? set(initial)
          : remove(mate.id)} />驱动 {mate.id}</label>
      {drive !== undefined && mate.kind === "plane" && <label>驱动方式<select aria-label={mate.id + " 驱动方式"}
        value={typeof drive === "number" ? "value" : "external"} onChange={event => event.target.value === "value" ? set(initial)
          : set({ kind: "external_plane", target: { instance: peers[0].id, side: "-X" }, moving: "second", offset: 0 })}>
        <option value="value">指定尺寸</option><option value="external" disabled={!peers.length}>跟随外部平面</option></select></label>}
      {typeof drive === "number" && <label>{mate.kind === "plane" ? "间隙 mm" : "角度 °"}<input type="number" step="any"
        aria-label={mate.id + (mate.kind === "plane" ? " 间隙 mm" : " 角度 °")} value={drive}
        onChange={event => { if (Number.isFinite(event.target.valueAsNumber)) set(event.target.valueAsNumber); }} /></label>}
      {typeof drive === "object" && <ExternalFields id={mate.id} drive={drive} peers={peers} update={set} />}
    </fieldset>; })}
    {mates && Object.keys(values).filter(id => !mates.some(m => m.id === id)).map(id => <p key={id}>
      来源缺少配合 {id} <button disabled={disabled} onClick={() => remove(id)}>移除失效驱动 {id}</button></p>)}
  </details>;
}
