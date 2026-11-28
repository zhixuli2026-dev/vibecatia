import { useState } from "react";
import type { Api, Document } from "./api";

type Candidate = {
  id: string;
  profile: { kind: "circle"; diameter: number } | { kind: "rectangle"; width: number; height: number };
  through: boolean;
  depth: number;
};
type Recognition = {
  document: Document;
  candidates: Candidate[];
  intersections: [string, string][];
  difference_mm3: number;
};
const dimension = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });

export function FeatureRecognition({ api, path, busy, run, apply }: {
  api: Api; path: string; busy: boolean;
  run: (operation: () => Promise<void>) => Promise<void>;
  apply: (document: Document) => Promise<void>;
}) {
  const [result, setResult] = useState<Recognition | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  if (!result) return <button disabled={busy} onClick={() => void run(async () => {
    setResult(await api.json<Recognition>(path));
  })}>识别孔和型腔</button>;
  return <section aria-label="STEP 特征识别">
    <h3>可编辑特征</h3>
    <ul>{result.candidates.map(item => <li key={item.id}>
      {item.profile.kind === "circle" ? `Ø${dimension.format(item.profile.diameter)} mm ${item.through ? "通孔" : "盲孔"}`
        : `${dimension.format(item.profile.width)} × ${dimension.format(item.profile.height)} mm 矩形盲腔`}
      {!item.through && ` · 深 ${dimension.format(item.depth)} mm`} · {item.id}
    </li>)}</ul>
    <p>重建与原件的差异体积 {dimension.format(result.difference_mm3)} mm³</p>
    {!!result.intersections.length && <>
      <p>以下切除区域相交。改动其中一个尺寸可能会影响另一个开口。</p>
      <ul>{result.intersections.map(pair => <li key={pair.join("/")}>{pair.join(" / ")}</li>)}</ul>
      <label><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />确认相交切除的重建顺序</label>
    </>}
    <button disabled={busy || (!!result.intersections.length && !confirmed)}
      onClick={() => void run(() => apply(result.document))}>采用识别特征</button>
    <button disabled={busy} onClick={() => { setResult(null); setConfirmed(false); }}>取消识别</button>
  </section>;
}
