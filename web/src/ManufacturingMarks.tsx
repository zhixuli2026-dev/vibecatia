import { useState } from "react";
import type { EdgeReference, ManufacturingMark, MeasuredMark, PlanarFaceReference } from "./api";

export const markNames = { flatness: "平面度", surface_profile: "面轮廓度", diameter: "直径", datum: "基准",
  parallelism: "平行度", perpendicularity: "垂直度", position: "位置度", cylindricity:"圆柱度",
  circular_runout:"圆跳动", total_runout:"全跳动" };
const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 6 });
export function formatMark(mark: MeasuredMark) {
  if (mark.kind === "datum") return `基准 ${mark.letter}`;
  return [markNames[mark.kind] + (mark.kind === "position" ? " ⌀" : " ") + `${number.format(mark.value_mm ?? 0)} mm`,
    mark.material, mark.datums?.map(item => item.letter).join(" | ")].filter(Boolean).join(" · ");
}

const usesEdge = (kind: ManufacturingMark["kind"]) => kind === "diameter" || kind === "position" ||
  kind === "cylindricity" || kind === "circular_runout" || kind === "total_runout";
const axisDatum = (mark:ManufacturingMark) => mark.kind==="datum" &&
  ("samples" in mark.reference || "rim" in mark.reference || "adjacent" in mark.reference);
const letters = [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ"];

export function ManufacturingMarks({ marks, measured, face, edge, outputs, disabled, change }: {
  marks: ManufacturingMark[]; measured?: MeasuredMark[]; face?: PlanarFaceReference; edge?: EdgeReference;
  outputs: string[]; disabled: boolean; change: (marks: ManufacturingMark[]) => void;
}) {
  const [kind, setKind] = useState<ManufacturingMark["kind"]>("flatness");
  const [value, setValue] = useState(0.03);
  const [letter, setLetter] = useState("");
  const [datums, setDatums] = useState<string[]>([]);
  const [datumAxis, setDatumAxis] = useState(false);
  const [material, setMaterial] = useState<"" | "MMC" | "LMC">("");
  const features = marks.filter(mark => mark.kind === "datum");
  const unused = letters.filter(item => !features.some(mark => mark.letter === item));
  const datumLetter = unused.includes(letter) ? letter : unused[0];
  const runout = kind === "circular_runout" || kind === "total_runout";
  const datumCount = kind === "position" ? 3 : kind === "parallelism" || kind === "perpendicularity" || runout ? 1 : 0;
  const eligible = runout ? features.filter(axisDatum) : features;
  const selectedDatums = datums.filter(id => eligible.some(mark => mark.id === id)).slice(0, datumCount);
  const edgeRequired = usesEdge(kind) || kind === "datum" && datumAxis;
  const selection = edgeRequired ? edge : face;
  const available = selection && outputs.includes(selection.source);
  const hasValue = kind !== "diameter" && kind !== "datum";

  function add() {
    let index = 1;
    while (marks.some(mark => mark.id === `pmi${index}` || "datums" in mark && mark.datums.includes(`pmi${index}`))) index += 1;
    const id = `pmi${index}`;
    let mark: ManufacturingMark | undefined;
    if (kind === "diameter" && edge) mark = { id, kind, reference: edge };
    if (kind === "position" && edge) mark = { id, kind, reference: edge, value_mm: value, datums: selectedDatums, material: material || undefined };
    if (kind === "datum" && selection) mark = { id, kind, reference: selection, letter: datumLetter };
    if (kind === "cylindricity" && edge) mark = {id,kind,reference:edge,value_mm:value};
    if (runout && edge) mark = {id,kind,reference:edge,value_mm:value,datums:selectedDatums};
    if ((kind === "parallelism" || kind === "perpendicularity") && face) {
      mark = { id, kind, reference: face, value_mm: value, datums: selectedDatums };
    }
    if ((kind === "flatness" || kind === "surface_profile") && face) mark = { id, kind, reference: face, value_mm: value };
    if (mark) change([...marks, mark]);
  }

  function rebind(mark: ManufacturingMark) {
    let updated:ManufacturingMark | undefined;
    if(mark.kind==="datum") {
      const geometry=axisDatum(mark)?edge:face;
      if(geometry) updated={...mark,reference:geometry};
    } else if(mark.kind==="diameter" || mark.kind==="position" || mark.kind==="cylindricity" ||
      mark.kind==="circular_runout" || mark.kind==="total_runout") {
      if(edge) updated={...mark,reference:edge};
    } else if(face && (mark.kind==="flatness" || mark.kind==="surface_profile" ||
      mark.kind==="parallelism" || mark.kind==="perpendicularity")) updated={...mark,reference:face};
    if (updated) change(marks.map(item => item.id === mark.id ? updated : item));
  }

  return <details className="inspection-card">
    <summary>三维制造标注</summary>
    <ul className="revision-list">{marks.map(mark => {
      const report = measured?.find(item => item.id === mark.id);
      const dependents = marks.filter(item => "datums" in item && item.datums.includes(mark.id));
      const bound = dependents.length>0;
      const target = usesEdge(mark.kind) || axisDatum(mark) ? edge : face;
      const description = mark.kind === "diameter" ? "直径 · 待重建" : mark.kind === "datum" ? `${axisDatum(mark)?"基准轴":"基准"} ${mark.letter}`
        : [`${markNames[mark.kind]} ${mark.value_mm} mm`, "material" in mark ? mark.material : "",
          "datums" in mark ? mark.datums.map(id => features.find(item => item.id === id)?.letter ?? `失效基准 ${id}`).join(" | ") : ""].filter(Boolean).join(" · ");
      return <li key={mark.id}>
        <span>{description}
          {report && mark.kind === "diameter" && <small> · {formatMark(report)}</small>}
          <small> · {mark.reference.source}</small></span>
        {"value_mm" in mark && <input type="number" aria-label={mark.id + " 公差 mm"} step="any" min={0.000001} max={100}
          value={mark.value_mm} disabled={disabled} onChange={event => {
            const value_mm = event.target.valueAsNumber;
            if (value_mm > 0 && value_mm <= 100) change(marks.map(item => item.id === mark.id ? { ...mark, value_mm } : item));
          }} />}
        <button type="button" disabled={disabled || !target || !outputs.includes(target.source)} onClick={() => rebind(mark)}>重绑 {mark.id}</button>
        {bound && <details><summary>被 {dependents.map(item=>item.id).join("、")} 引用</summary>
          <button type="button" disabled={disabled} onClick={()=>change(marks.filter(item=>item.id!==mark.id))}>
            移除 {mark.id} 并保留待重绑公差</button></details>}
        {"datums" in mark && mark.datums.filter(id=>!features.some(item=>item.id===id)).map(missing=>
          <label key={missing}>修复 {mark.id} 的基准 {missing}<select aria-label={`修复 ${mark.id} 的基准 ${missing}`}
            value="" disabled={disabled} onChange={e=>change(marks.map(item=>item.id===mark.id?
              {...mark,datums:mark.datums.map(id=>id===missing?e.target.value:id)}:item))}>
            <option value="" disabled>选择替代基准</option>
            {features.filter(item=>!mark.datums.includes(item.id) && (!(mark.kind==="circular_runout" || mark.kind==="total_runout") || axisDatum(item)))
              .map(item=><option key={item.id} value={item.id}>{item.letter} · {item.id}</option>)}
          </select></label>)}
        <button type="button" disabled={disabled || bound} title={bound ? "先移除引用该基准的公差" : undefined}
          onClick={() => change(marks.filter(item => item.id !== mark.id))}>移除 {mark.id}</button>
      </li>;
    })}</ul>
    <div className="inspection-form">
      <fieldset disabled={disabled}>
        <label>制造标注类型<select aria-label="制造标注类型" value={kind} onChange={event => setKind(event.target.value as ManufacturingMark["kind"])}>
          {Object.entries(markNames).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        {hasValue && <label>制造公差 mm<input type="number" min={0.000001} max={100} step="any" value={value}
          onChange={event => setValue(event.target.valueAsNumber || 0)} /></label>}
        {kind === "datum" && <label>基准几何<select aria-label="基准几何" value={datumAxis?"axis":"plane"}
          onChange={e=>setDatumAxis(e.target.value==="axis")}><option value="plane">平面</option><option value="axis">圆柱轴线</option></select></label>}
        {kind === "datum" && <label>基准字母<select aria-label="基准字母" value={datumLetter ?? ""} onChange={event => setLetter(event.target.value)}>
          {unused.map(item => <option key={item}>{item}</option>)}
        </select></label>}
        {Array.from({ length: datumCount }, (_, i) => <label key={i}>{["第一基准", "第二基准", "第三基准"][i]}
          <select aria-label={["第一基准", "第二基准", "第三基准"][i]} value={selectedDatums[i] ?? ""} disabled={i > selectedDatums.length} onChange={event => {
            setDatums(event.target.value ? [...selectedDatums.slice(0, i), event.target.value, ...selectedDatums.slice(i + 1)] : selectedDatums.slice(0, i));
          }}>
            <option value="">选择基准</option>
            {eligible.filter(item => !selectedDatums.includes(item.id) || selectedDatums[i] === item.id)
              .map(item => <option key={item.id} value={item.id}>{item.letter}</option>)}
          </select></label>)}
        {kind === "position" && <label>材料条件<select aria-label="材料条件" value={material} onChange={event => setMaterial(event.target.value as typeof material)}>
          <option value="">无修饰</option><option value="MMC">最大实体 MMC</option><option value="LMC">最小实体 LMC</option>
        </select></label>}
        <p>{available ? `目标 ${selection.source}` : edgeRequired ? "用「拾取边」选择成品的完整圆边。" : "用「拾取面」选择成品上的目标平面。"}</p>
        <button type="button" disabled={!available || marks.length >= 48 || hasValue && (value <= 0 || value > 100)
          || kind === "datum" && !datumLetter || datumCount > 0 && !selectedDatums.length}
          onClick={add}>添加三维标注</button>
      </fieldset>
    </div>
  </details>;
}
