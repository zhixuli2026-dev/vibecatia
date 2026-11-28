import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import type { Api, Point3, PortConnector } from "./api";
import type { RouteDefinition } from "./RoutingPanel";

type Terminal = { instance: string; publication: string; connector: string };
type Pin = Terminal & { pin: string };
type Connection = { id: string; route: string; minimum_bend_mm: number; minimum_clearance_mm: number };
type Pipe = Connection & { kind: "pipe"; first: Terminal; second: Terminal; nominal_mm: number; outside_mm: number };
type Wire = Connection & { kind: "wire"; first: Pin; second: Pin; wire: string; minimum_area_mm2: number };
type Line = Pipe | Wire;
export type Schematic = { id: string; name: string; lines: Line[] };
type LocatedTerminal = Terminal & { point_mm: Point3; connector_data: PortConnector; pin?: string };
export type SchematicLine = { id: string; kind: Line["kind"]; route: string; length_mm: number; cut_length_mm?: number;
  first: LocatedTerminal; second: LocatedTerminal; bend_radius_mm: number | null; clearance_mm: number | null };
export type SchematicReport = { name: string; lines: SchematicLine[]; total_length_mm: number };

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
const idPattern = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/;

function connect(route: RouteDefinition, id: string, previous?: Line, wireId?: string): Line {
  const basic = { id, route: route.id, minimum_bend_mm: previous?.minimum_bend_mm ?? route.bend_radius_mm,
    minimum_clearance_mm: previous?.minimum_clearance_mm ?? route.clearance_mm };
  const terminal = (key: "first" | "second"): Terminal => {
    const port = route[key];
    const prior = previous?.[key];
    return { instance: port.instance, publication: port.publication,
      connector: prior?.instance === port.instance && prior.publication === port.publication ? prior.connector : "" };
  };
  if (route.kind === "pipe") return { ...basic, kind: "pipe", first: terminal("first"), second: terminal("second"),
    nominal_mm: previous?.kind === "pipe" ? previous.nominal_mm : route.diameter_mm,
    outside_mm: previous?.kind === "pipe" ? previous.outside_mm : route.diameter_mm };
  const wire = route.wires.find(item => item.id === wireId) ?? route.wires[0];
  return { ...basic, kind: "wire", wire: wire.id, minimum_area_mm2: previous?.kind === "wire" ? previous.minimum_area_mm2 : wire.area_mm2,
    first: { ...terminal("first"), pin: wire.first_pin }, second: { ...terminal("second"), pin: wire.second_pin } };
}

function NumberField({ label, value, min = 0.001, set }: {
  label: string; value: number; min?: number; set: (value: number) => void;
}) {
  return <label>{label}<input type="number" min={min} step="any" required value={value}
    onChange={event => set(event.target.valueAsNumber || 0)} /></label>;
}

function DiagramImage({ api, url, name }: { api: Api; url: string; name: string }) {
  const [image, setImage] = useState("");
  const [failure, setFailure] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    let objectUrl = "";
    async function load() {
      try {
        const response = await api.request(url, { signal: abort.signal });
        const blob = await response.blob();
        if (!abort.signal.aborted) {
          objectUrl = URL.createObjectURL(blob);
          setImage(objectUrl);
          setFailure("");
        }
      } catch (error) {
        if (!abort.signal.aborted) setFailure(error instanceof Error ? error.message : String(error));
      }
    }
    void load();
    return () => { abort.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [api, url]);
  if (failure) return <p role="alert">{failure}</p>;
  return image ? <img className="schematic-preview" src={image} alt={name + " 接线图"} /> : <p role="status">正在读取连接图</p>;
}

export function RoutingSchematic({ api, path, revision, routes, diagrams, reports, disabled, saved, change, locate }: {
  api: Api; path: string; revision: number; routes: RouteDefinition[]; diagrams: Schematic[];
  reports?: Record<string, SchematicReport>; disabled: boolean; saved: boolean;
  change: (diagrams: Schematic[]) => void; locate: (line: SchematicLine) => void;
}) {
  const [draft, setDraft] = useState<Schematic | null>(null);
  const [failure, setFailure] = useState("");
  const [opened, setOpened] = useState<string[]>([]);
  function editLine(index: number, line: Line) {
    setDraft(previous => previous && ({ ...previous, lines: previous.lines.map((entry, i) => i === index ? line : entry) }));
  }
  function create() {
    let index = 1;
    while (diagrams.some(item => item.id === "diagram" + index)) index += 1;
    setDraft({ id: "diagram" + index, name: "", lines: [] });
  }
  function addLine() {
    if (!draft) return;
    const free = routes.find(route => !draft.lines.some(line => line.route === route.id)) ?? routes[0];
    if (!free) return;
    let index = 1;
    while (draft.lines.some(item => item.id === "L" + index)) index += 1;
    setDraft({ ...draft, lines: [...draft.lines, connect(free, "L" + index)] });
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!draft || !draft.lines.length || !draft.name.trim()) return;
    const identifiers = new Set(draft.lines.map(line => line.id));
    if (identifiers.size !== draft.lines.length || draft.lines.some(line => !idPattern.test(line.id) || !line.first.connector.trim() || !line.second.connector.trim())) {
      setFailure("请填写完整的接头规格，并使用不同的线号。");
      return;
    }
    const next = { ...draft, name: draft.name.trim() };
    change(diagrams.some(item => item.id === next.id) ? diagrams.map(item => item.id === next.id ? next : item) : [...diagrams, next]);
    setDraft(null);
    setFailure("");
  }
  async function download(url: string, name: string) {
    setFailure("");
    try { await api.download(url, name); }
    catch (error) { setFailure(error instanceof Error ? error.message : String(error)); }
  }
  return <details className="assembly-inspector-section">
    <summary>连接示意图</summary>
    <section aria-label="连接示意图">
      {failure && <p role="alert" className="error">{failure}</p>}
      <button type="button" onClick={create} disabled={disabled || !routes.length || diagrams.length >= 16}>新建连接示意图</button>
      {diagrams.map(diagram => {
        const report = reports?.[diagram.id];
        const base = `${path}/revisions/${revision}/schematics/${diagram.id}/export`;
        return <details key={diagram.id} className="drawing-note" onToggle={event => {
          const open = event.currentTarget.open;
          setOpened(current => open ? [...current.filter(id => id !== diagram.id), diagram.id] : current.filter(id => id !== diagram.id));
        }}>
          <summary>{diagram.name}</summary>
          {opened.includes(diagram.id) && saved && report && <DiagramImage key={base} api={api} url={base + "/svg"} name={diagram.name} />}
          <ul>{diagram.lines.map(line => {
            const measured = report?.lines.find(entry => entry.id === line.id);
            return <li key={line.id}><strong>{line.id}</strong> · {line.first.instance}/{line.first.publication}
              {"pin" in line.first && "/" + line.first.pin} → {line.second.instance}/{line.second.publication}
              {"pin" in line.second && "/" + line.second.pin}
              {measured && <> · {number.format(measured.cut_length_mm ?? measured.length_mm)} mm
                <button type="button" onClick={() => locate(measured)}>定位线号 {line.id}</button></>}
            </li>;
          })}</ul>
          <div className="history-actions">
            <button type="button" disabled={disabled} onClick={() => setDraft(diagram)}>编辑示意图 {diagram.name}</button>
            <button type="button" disabled={disabled} onClick={() => {
              change(diagrams.filter(item => item.id !== diagram.id));
              if (draft?.id === diagram.id) setDraft(null);
            }}>移除示意图 {diagram.name}</button>
            {saved && report && (["svg", "json"] as const).map(format => <button key={format} type="button"
              onClick={() => void download(base + "/" + format, `${diagram.id}-r${revision}.${format}`)}>下载示意图 {format.toUpperCase()}</button>)}
          </div>
        </details>;
      })}
      {draft && <form className="inspection-form" onSubmit={submit}>
        <fieldset className="feature-fields" disabled={disabled}>
          <legend>连接示意图编辑</legend>
          <label>示意图名称<input value={draft.name} required maxLength={120} onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
          {draft.lines.map((line, index) => {
            const route = routes.find(item => item.id === line.route);
            const name = "线路 " + (index + 1);
            return <fieldset key={index} className="feature-fields"><legend>{name}</legend>
              <label>{name} 线号<input required maxLength={64} value={line.id} onChange={event => editLine(index, { ...line, id: event.target.value })} /></label>
              <label>{name} 实体路线<select value={line.route} onChange={event => {
                const next = routes.find(item => item.id === event.target.value);
                if (next) editLine(index, connect(next, line.id, line));
              }}>
                {!route && <option value={line.route}>{line.route} · 缺少路线</option>}
                {routes.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select></label>
              {line.kind === "wire" && route?.kind === "harness" && <label>{name} 线芯<select value={line.wire}
                onChange={event => editLine(index, connect(route, line.id, line, event.target.value))}>
                {!route.wires.some(wire => wire.id === line.wire) && <option value={line.wire}>{line.wire} · 缺少线芯</option>}
                {route.wires.map(wire => <option key={wire.id}>{wire.id}</option>)}</select></label>}
              {route && <button type="button" onClick={() => editLine(index, connect(route, line.id, line, line.kind === "wire" ? line.wire : undefined))}>
                按当前路线重绑 {name}</button>}
              {(["first", "second"] as const).map((end, side) => {
                const terminal = line[end];
                const label = name + (side === 0 ? " 起点接头" : " 终点接头");
                return <label key={end}>{label}
                  <input aria-label={label} required maxLength={64} value={terminal.connector}
                    onChange={event => editLine(index, { ...line, [end]: { ...terminal, connector: event.target.value.trimStart() } })} />
                  <small>{terminal.instance}/{terminal.publication}{"pin" in terminal && "/" + terminal.pin}</small>
                </label>;
              })}
              {line.kind === "pipe" ? <>
                <NumberField label={name + " 公称尺寸 mm"} value={line.nominal_mm} set={nominal_mm => editLine(index, { ...line, nominal_mm })} />
                <NumberField label={name + " 外径 mm"} value={line.outside_mm} set={outside_mm => editLine(index, { ...line, outside_mm })} />
              </> : <NumberField label={name + " 最小截面积 mm²"} value={line.minimum_area_mm2}
                set={minimum_area_mm2 => editLine(index, { ...line, minimum_area_mm2 })} />}
              <NumberField label={name + " 最小弯曲半径 mm"} value={line.minimum_bend_mm}
                set={minimum_bend_mm => editLine(index, { ...line, minimum_bend_mm })} />
              <NumberField label={name + " 最小净距 mm"} value={line.minimum_clearance_mm} min={0}
                set={minimum_clearance_mm => editLine(index, { ...line, minimum_clearance_mm })} />
              <button type="button" onClick={() => setDraft({ ...draft, lines: draft.lines.filter((_, i) => i !== index) })}>移除{name}</button>
            </fieldset>;
          })}
          <button type="button" disabled={!routes.length || draft.lines.length >= 64} onClick={addLine}>添加示意线路</button>
          <div className="history-actions">
            <button type="submit" disabled={!draft.lines.length}>应用连接示意图</button>
            <button type="button" onClick={() => setDraft(null)}>取消示意图编辑</button>
          </div>
        </fieldset>
      </form>}
    </section>
  </details>;
}
