import { useState } from "react";
import type { MeasuredMark } from "./api";
import { formatMark } from "./ManufacturingMarks";
import { formatNumber, viewNames } from "./drawingDocument";
import type { Annotation, Document, GeometricTolerance, Point, Sheet } from "./drawingDocument";

const names = { dimension: "模型尺寸", datum: "基准", geometric_tolerance: "形位公差", roughness: "粗糙度", balloon: "件号气泡",
  manufacturing_projection:"引用三维制造标注" };
const measures = { width: "视图宽度", height: "视图高度", hole_diameter: "孔径", hole_x: "孔中心距左界", hole_y: "孔中心距下界",
  edge_length: "投影边长", edge_angle: "投影边夹角" };
const sides = { top: "上边", right: "右边", bottom: "下边", left: "左边" };
const characteristics = { flatness: "平面度", parallelism: "平行度", perpendicularity: "垂直度", position: "位置度" };

export function DrawingNumber({ label, value, disabled, change, min, max }: {
  label: string; value: number; disabled: boolean; change: (value: number) => void; min?: number; max?: number;
}) {
  return <label>{label}<input type="number" step="any" value={value} min={min} max={max} disabled={disabled} onChange={event => {
    const next = event.target.valueAsNumber;
    if (Number.isFinite(next) && (min === undefined || next >= min) && (max === undefined || next <= max)) change(next);
  }} /></label>;
}

function newMark(id: string, view: string, kind: Annotation["kind"], letters: string[], occurrence: string[],
                 sourceMark: string, index: number): Annotation {
  const position: Point = [20, 140];
  const edge = { id, view, position, side: "top" as const, fraction: 0.5 };
  switch (kind) {
    case "dimension": return { id, view, kind, measure: "width", offset: 8 };
    case "datum": return { ...edge, kind, letter: [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ"].find(letter => !letters.includes(letter)) ?? "A" };
    case "geometric_tolerance": return { ...edge, kind, characteristic: "flatness", value_mm: 0.1, datums: [], diametral: false };
    case "roughness": return { ...edge, kind, ra_um: 3.2 };
    case "balloon": return { id, view, position, kind, occurrence };
    case "manufacturing_projection": return {id,view,kind,source_mark:sourceMark,position:[20+42*Math.floor(index/12),140-7*(index%12)]};
  }
}

function supported(view: Document["views"][number], kind: Annotation["kind"]) {
  if (kind==="manufacturing_projection") return ["front","right","top"].includes(view.kind);
  return kind === "dimension" ? !["isometric", "detail"].includes(view.kind) :
    kind === "balloon" ? ["front", "top", "right", "isometric"].includes(view.kind) : true;
}

function samePoint(left: Point, right?: Point | null) {
  return !!right && Math.hypot(left[0] - right[0], left[1] - right[1]) <= 1e-5;
}

function MarkEditor({ mark, views, references, result, letters, manufacturing, locked, protectedDatum, change, remove }: {
  mark: Annotation; views: Document["views"]; references: Sheet["views"]; result?: string;
  letters: string[]; manufacturing: MeasuredMark[]; locked: boolean; protectedDatum: boolean; change: (next: Annotation) => void; remove: () => void;
}) {
  const data = references.find(view => view.id === mark.view);
  const holes = data?.hole_anchors ?? [];
  const edges = data?.edge_anchors ?? [];
  const occurrences = data?.occurrences ?? [];
  const hole = "hole" in mark ? mark.hole : null;
  const selectedHole = holes.findIndex(item => samePoint(item.center_mm, hole));
  const holeSelect = (choose: (point: Point) => void) => <label>关联孔中心<select disabled={locked || !holes.length}
    value={selectedHole < 0 ? "" : String(selectedHole)} onChange={event => {
      const option = holes[Number(event.target.value)];
      if (option) choose(option.center_mm);
    }}>
    <option value="" disabled>{hole ? "当前孔未匹配，请重新选择" : "选择圆孔"}</option>
    {holes.map((item, index) => <option key={index} value={String(index)}>
      {item.center_mm.map(value => formatNumber.format(value)).join("，")} mm · Ø{formatNumber.format(item.diameter_mm)}
    </option>)}
  </select></label>;

  return <fieldset className="drawing-note">
    <legend>{names[mark.kind]} · {mark.id}</legend>
    {result && <output>{result}</output>}
    <label>关联视图<select disabled={locked} value={mark.view} onChange={event => change({ ...mark, view: event.target.value })}>
      {views.filter(view => supported(view, mark.kind)).map(view => <option key={view.id} value={view.id}>
        {viewNames[view.kind]}{view.kind === "section" && ` · Z ${view.section_height} mm`}
      </option>)}
    </select></label>
    {mark.kind === "dimension" ? <>
      <label>测量内容<select disabled={locked} value={mark.measure} onChange={event => {
        const measure = event.target.value as typeof mark.measure;
        change({ ...mark, measure, hole: measure.startsWith("hole_") ? hole ?? holes[0]?.center_mm : null,
          edges: measure.startsWith("edge_") ? edges.slice(0, measure === "edge_angle" ? 2 : 1) : undefined });
      }}>{Object.entries(measures).map(([key, name]) => <option key={key} value={key}
        disabled={key !== mark.measure && (key.startsWith("hole_") && !holes.length ||
          key.startsWith("edge_") && edges.length < (key === "edge_angle" ? 2 : 1))}>{name}</option>)}</select></label>
      {mark.measure.startsWith("hole_") && holeSelect(hole => change({ ...mark, hole }))}
      {mark.measure.startsWith("edge_") && Array.from({ length: mark.measure === "edge_angle" ? 2 : 1 }, (_, index) => {
        const key = JSON.stringify(mark.edges?.[index]);
        return <label key={index}>投影边 {index + 1}<select aria-label={`投影边 ${index + 1}`} disabled={locked || !edges.length}
          value={edges.some(item => JSON.stringify(item) === key) ? key : ""} onChange={event => {
            const selected = edges.find(item => JSON.stringify(item) === event.target.value);
            if (selected) {
              const next = [...(mark.edges ?? [])]; next[index] = selected; change({ ...mark, edges: next });
            }
          }}><option value="" disabled>选择可见直边</option>
          {edges.filter(item => JSON.stringify(item) !== JSON.stringify(mark.edges?.[1 - index])).map(item => {
            const value = JSON.stringify(item);
            return <option key={value} value={value}>{item.map(point => point.map(coordinate => formatNumber.format(coordinate)).join("，")).join(" → ")} mm</option>;
          })}
        </select></label>;
      })}
      <DrawingNumber label="尺寸线偏移 mm" value={mark.offset} min={3} max={40} disabled={locked}
        change={offset => change({ ...mark, offset })} />
      <label className="feature-check"><input type="checkbox" checked={!!mark.tolerance} disabled={locked}
        onChange={event => change({ ...mark, tolerance: event.target.checked ? [0.1, 0.1] : null })} />尺寸公差</label>
      {mark.tolerance && <>
        <DrawingNumber label={mark.measure === "edge_angle" ? "下偏差幅值 °" : "下偏差幅值 mm"} value={mark.tolerance[0]} min={0} disabled={locked}
          change={value => change({ ...mark, tolerance: [value, mark.tolerance![1]] })} />
        <DrawingNumber label={mark.measure === "edge_angle" ? "上偏差幅值 °" : "上偏差幅值 mm"} value={mark.tolerance[1]} min={0} disabled={locked}
          change={value => change({ ...mark, tolerance: [mark.tolerance![0], value] })} />
      </>}
    </> : <>
      {mark.kind==="manufacturing_projection" ? <label>来源三维标注<select aria-label="来源三维标注" disabled={locked} value={mark.source_mark}
        onChange={e=>change({...mark,source_mark:e.target.value})}>
        {!manufacturing.some(m=>m.id===mark.source_mark) && <option disabled value={mark.source_mark}>{mark.source_mark} · 来源已失效</option>}
        {manufacturing.map(m=><option key={m.id} value={m.id}>{m.id} · {formatMark(m)}</option>)}
      </select></label> : mark.kind === "balloon" ? <label>零件实例<select disabled={locked || !occurrences.length}
        value={occurrences.some(item => JSON.stringify(item.path) === JSON.stringify(mark.occurrence)) ? JSON.stringify(mark.occurrence) : ""}
        onChange={event => {
          const selected = occurrences.find(item => JSON.stringify(item.path) === event.target.value);
          if (selected) change({ ...mark, occurrence: selected.path });
        }}>
        <option value="" disabled>选择装配中的实例</option>
        {occurrences.map(item => <option key={JSON.stringify(item.path)} value={JSON.stringify(item.path)}>{item.item} · {item.name}</option>)}
      </select></label> : <>
        <label className="feature-check"><input type="checkbox" disabled={locked || (!mark.hole && !holes.length)} checked={!!mark.hole}
          onChange={event => change({ ...mark, hole: event.target.checked ? holes[0]?.center_mm : null })} />附着在圆孔中心</label>
        {mark.hole ? holeSelect(hole => change({ ...mark, hole })) : <>
          <label>引出侧<select disabled={locked} value={mark.side}
            onChange={event => change({ ...mark, side: event.target.value as keyof typeof sides })}>
            {Object.entries(sides).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
          </select></label>
          <DrawingNumber label="沿轮廓比例 (0–1)" value={mark.fraction} min={0} max={1} disabled={locked}
            change={fraction => change({ ...mark, fraction })} />
        </>}
      </>}
      {mark.kind === "datum" && <label>基准字母<select disabled={locked} value={mark.letter}
        onChange={event => change({ ...mark, letter: event.target.value })}>
        {[..."ABCDEFGHIJKLMNOPQRSTUVWXYZ"].filter(letter => letter === mark.letter || !letters.includes(letter))
          .map(letter => <option key={letter}>{letter}</option>)}
      </select></label>}
      {mark.kind === "roughness" && <DrawingNumber label="Ra μm" value={mark.ra_um} min={0.000001} disabled={locked}
        change={ra_um => change({ ...mark, ra_um })} />}
      {mark.kind === "geometric_tolerance" && <>
        <label>公差特征<select disabled={locked} value={mark.characteristic} onChange={event => {
          const characteristic = event.target.value as GeometricTolerance["characteristic"];
          const datums = characteristic === "flatness" ? [] : mark.datums.length ? mark.datums : letters.slice(0, 1);
          change({ ...mark, characteristic, datums, diametral: characteristic !== "flatness" && mark.diametral });
        }}>{Object.entries(characteristics).map(([key, label]) => <option key={key} value={key}
          disabled={!letters.length && ["parallelism", "perpendicularity"].includes(key) && key !== mark.characteristic}>{label}</option>)}</select></label>
        <DrawingNumber label="公差值 mm" value={mark.value_mm} min={0.000001} disabled={locked}
          change={value_mm => change({ ...mark, value_mm })} />
        {mark.characteristic !== "flatness" && <>
          <label className="feature-check"><input type="checkbox" checked={mark.diametral} disabled={locked}
            onChange={event => change({ ...mark, diametral: event.target.checked })} />直径公差带</label>
          {[0, 1, 2].filter(index => index <= mark.datums.length).map(index => <label key={index}>基准顺序 {index + 1}
            <select disabled={locked} value={mark.datums[index] ?? ""} onChange={event => {
              const letter = event.target.value;
              const datums = letter ? [...mark.datums.slice(0, index), letter, ...mark.datums.slice(index + 1)] : mark.datums.slice(0, index);
              change({ ...mark, datums });
            }}>
              <option value="" disabled={index === 0 && mark.characteristic !== "position"}>无</option>
              {[...new Set([...letters, ...(mark.datums[index] ? [mark.datums[index]] : [])])]
                .filter(letter => mark.datums[index] === letter || !mark.datums.includes(letter))
                .map(letter => <option key={letter}>{letter}</option>)}
            </select>
          </label>)}
        </>}
      </>}
      <DrawingNumber label="纸上 X mm" value={mark.position[0]} min={9} disabled={locked}
        change={x => change({ ...mark, position: [x, mark.position[1]] })} />
      <DrawingNumber label="纸上 Y mm" value={mark.position[1]} min={9} disabled={locked}
        change={y => change({ ...mark, position: [mark.position[0], y] })} />
    </>}
    {!locked && <button disabled={protectedDatum} onClick={remove}>{protectedDatum ? "基准被公差引用" : "删除标注"}</button>}
  </fieldset>;
}

export function DrawingAnnotations({ disabled, editable, draft, references, results, manufacturing, loadReferences, change }: {
  disabled: boolean; editable: boolean; draft: Document; references: Sheet["views"]; results?: Sheet["annotations"];
  manufacturing: MeasuredMark[]; loadReferences: () => void; change: (annotations: Annotation[]) => void;
}) {
  const [kind, setKind] = useState<Annotation["kind"]>("dimension");
  const marks = draft.annotations ?? [];
  const letters = marks.flatMap(mark => mark.kind === "datum" ? [mark.letter] : []);
  const view = draft.views.find(item => supported(item, kind) && (kind !== "balloon" ||
    references.some(reference => reference.id === item.id && reference.occurrences?.length)));
  const occurrence = references.find(item => item.id === view?.id)?.occurrences?.[0]?.path;
  function update(previous: Annotation, next: Annotation) {
    change(marks.map(item => {
      if (item.id === previous.id) return next;
      if (previous.kind === "datum" && next.kind === "datum" && item.kind === "geometric_tolerance" && previous.letter !== next.letter) {
        return { ...item, datums: item.datums.map(letter => letter === previous.letter ? next.letter : letter) };
      }
      return item;
    }));
  }
  return <section className="assembly-inspector-section" aria-label="关联标注"><h2>关联标注</h2>
    {editable && <>
      <button disabled={disabled || !draft.source || !draft.views.length} onClick={loadReferences}>读取孔位和装配实例</button>
      <label>标注类型<select disabled={disabled} value={kind} onChange={event => setKind(event.target.value as Annotation["kind"])}>
        {Object.entries(names).map(([key, label]) => <option key={key} value={key}
          disabled={key === "balloon" && !draft.include_bom || key==="manufacturing_projection" && !manufacturing.length}>{label}</option>)}
      </select></label>
      <button disabled={disabled || !view || marks.length >= 40 || (kind === "balloon" && !occurrence) ||
        (kind === "datum" && letters.length >= 26) || (kind==="manufacturing_projection" && !manufacturing.length)} onClick={() => {
        let index = 1;
        while (marks.some(mark => mark.id === `mark${index}`)) index += 1;
        const unused = manufacturing.find(m=>!marks.some(a=>a.kind==="manufacturing_projection" && a.view===view?.id && a.source_mark===m.id));
        if (view) change([...marks, newMark(`mark${index}`, view.id, kind, letters, occurrence ?? [],
          (unused ?? manufacturing[0])?.id ?? "", marks.length)]);
      }}>添加标注</button>
    </>}
    {marks.map(mark => <MarkEditor key={mark.id} mark={mark} views={draft.views} references={references} manufacturing={manufacturing}
      result={results?.find(item => item.id === mark.id)?.text} letters={letters} locked={disabled || !editable}
      protectedDatum={mark.kind === "datum" && marks.some(item => item.kind === "geometric_tolerance" && item.datums.includes(mark.letter))}
      change={next => update(mark, next)}
      remove={() => change(marks.filter(item => item.id !== mark.id))} />)}
  </section>;
}
