import { useEffect, useRef, useState } from "react";
import { Api } from "./api";

type Saved<T> = { draft_version: string; base_revision: number; document: T; updated_at: string };

export function DraftRecovery<T>({ token, endpoint, document, revision, dirty, disabled, committed, restore }: {
  token: string; endpoint: string; document: T; revision: number; dirty: boolean; disabled: boolean;
  committed: number; restore: (document: T) => void | Promise<void>;
}) {
  const [boot, setBoot] = useState(0);
  const [ready, setReady] = useState(false);
  const [pending, setPending] = useState(false);
  const [recovery, setRecovery] = useState<Saved<T> | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const record = useRef<Saved<T> | null>(null);
  const signature = useRef("");
  const generation = useRef(0);
  const confirmed = useRef(committed);
  const workingSignature = dirty ? JSON.stringify([revision, document]) : "";

  useEffect(() => {
    const version = ++generation.current;
    setReady(false); setError(""); setPending(false); setSaved(false);
    void new Api(token).json<Saved<T> | null>(endpoint).then(next => {
      if (version !== generation.current) return;
      record.current = next;
      signature.current = "";
      setRecovery(next); setReady(true);
    }).catch(failure => {
      if (version === generation.current) setError(failure instanceof Error ? failure.message : String(failure));
    });
    return () => { generation.current += 1; };
  }, [token, endpoint, boot]);

  async function mutate(action: (api: Api) => Promise<void>) {
    const version = generation.current;
    setPending(true); setError("");
    try { await action(new Api(token)); }
    catch (failure) { if (version === generation.current) setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { if (version === generation.current) setPending(false); }
  }

  async function discard(api: Api, version: string) {
    const marker = generation.current;
    await api.json(endpoint + "/discard", { draft_version: version });
    if (marker !== generation.current) return;
    record.current = null; signature.current = "";
    setRecovery(null); setSaved(false);
  }

  useEffect(() => {
    if (!ready || recovery || pending || disabled || error) return;
    if (!dirty && confirmed.current !== committed) {
      confirmed.current = committed;
      if (record.current) {
        const version = record.current.draft_version;
        void mutate(api => discard(api, version));
      }
      return;
    }
    if (!dirty) return;
    const key = workingSignature;
    if (signature.current === key) return;
    const marker = generation.current;
    const save = () => void mutate(async api => {
      const next = await api.json<Saved<T>>(endpoint, {
        draft_version: record.current?.draft_version ?? null, base_revision: revision, document,
      });
      if (generation.current !== marker) return;
      record.current = next; signature.current = key; setSaved(true);
    });
    const timer = setTimeout(save, 650);
    return () => clearTimeout(timer);
  }, [endpoint, token, document, revision, pending, ready, dirty, recovery, disabled, error, committed, workingSignature]);

  if (!recovery && !error && !(dirty && (pending || saved))) return null;
  return <section className="inspection-card" aria-label="个人草稿">
    {recovery && <>
      <p>可恢复的草稿 · 基于修订 {recovery.base_revision}</p>
      {recovery.base_revision !== revision && <p>当前为修订 {revision}。恢复后请重新预览并核对变化。</p>}
      <div className="history-actions">
        <button disabled={disabled || pending || !!error} onClick={() => void mutate(async () => {
          await restore(recovery.document);
          signature.current = JSON.stringify([recovery.base_revision, recovery.document]);
          setRecovery(null); setSaved(true);
        })}>恢复个人草稿</button>
        <button disabled={disabled || pending || !!error}
          onClick={() => void mutate(api => discard(api, recovery.draft_version))}>舍弃个人草稿</button>
      </div>
    </>}
    {!recovery && !error && dirty && <p role="status">{pending ? "正在自动保存草稿" :
      workingSignature === signature.current ? "草稿已自动保存" : "个人草稿待同步"}</p>}
    {error && <><p role="alert" className="error">{error}</p>
      <button disabled={disabled || pending} onClick={() => setBoot(value => value + 1)}>检查服务器草稿</button></>}
  </section>;
}
