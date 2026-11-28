import { useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";
import type { Project } from "./api";

type Family = { id: string; name: string; sizes: number[]; lengths: number[] };
export type CatalogSelection = { family: string; size: number; length: number | null };
export type CatalogPart = Project & { source_revision: number };

export function StandardParts({ api, disabled, action, apply }: {
  api: Api; disabled: boolean; action: string; apply: (selection: CatalogSelection) => Promise<void>;
}) {
  const [families, setFamilies] = useState<Family[]>([]);
  const [mode, setMode] = useState("");
  const [size, setSize] = useState(0);
  const [length, setLength] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const family = families.find(item => item.id === mode);

  function select(item: Family | undefined) {
    setMode(item?.id ?? ""); setSize(item?.sizes[0] ?? 0); setLength(item?.lengths[0] ?? 0);
  }

  async function read() {
    setLoading(true); setError("");
    try {
      const rows = await api.json<Family[]>("/catalog/standard-parts");
      setFamilies(rows); select(rows[0]);
    } catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setLoading(false); }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (family && size) void apply({ family: family.id, size, length: length || null });
  }

  return <details className="inspection-card" onToggle={event => {
    if (event.currentTarget.open && !families.length && !loading && !error) void read();
  }}>
    <summary>标准件</summary>
    {error && <><p className="error" role="alert">{error}</p><button disabled={disabled || loading} onClick={() => void read()}>
      重新加载标准件</button></>}
    {loading && <p role="status">读取标准件目录</p>}
    {family && <form className="inspection-form" onSubmit={submit}>
      <fieldset disabled={disabled || loading}>
        <label>标准件类型<select aria-label="标准件类型" value={mode} onChange={event => select(families.find(item => item.id === event.target.value))}>
          {families.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <label>公称规格<select aria-label="公称规格" value={size} onChange={event => setSize(Number(event.target.value))}>
          {family.sizes.map(item => <option key={item} value={item}>M{item}</option>)}
        </select></label>
        {family.lengths.length > 0 && <label>杆长 mm<select aria-label="杆长 mm" value={length} onChange={event => setLength(Number(event.target.value))}>
          {family.lengths.map(item => <option key={item}>{item}</option>)}
        </select></label>}
        <button>{action}</button>
      </fieldset>
    </form>}
  </details>;
}
