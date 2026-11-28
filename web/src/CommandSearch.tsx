import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";

export type WorkspaceCommand = { label: string; keywords?: string; enabled: boolean; execute: () => void };

export function CommandSearch({ commands, close }: { commands: WorkspaceCommand[]; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [highlight, setHighlight] = useState(0);
  const normalized = query.trim().toLocaleLowerCase();
  const matches = commands.filter(command => `${command.label} ${command.keywords ?? ""}`.toLocaleLowerCase().includes(normalized));
  const available = matches.filter(command => command.enabled);
  const active = available[highlight] ?? available[0];

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function invoke(command: WorkspaceCommand) {
    if (!command.enabled) return;
    close(); command.execute();
  }

  function keys(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || !available.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setHighlight(index => (index + step + available.length) % available.length);
    } else if (event.key === "Enter" && active) {
      event.preventDefault(); invoke(active);
    }
  }

  return <dialog ref={dialog} className="command-search" aria-label="命令搜索" onCancel={event => {
    event.preventDefault(); close();
  }}>
    <header className="section-head"><h2>命令搜索</h2><button type="button" onClick={close}>关闭搜索</button></header>
    <input aria-label="查找命令" autoFocus value={query} onChange={event => { setQuery(event.target.value); setHighlight(0); }}
      onKeyDown={keys} />
    <ul className="command-matches">{matches.map(command => <li key={command.label}>
      <button type="button" disabled={!command.enabled} aria-current={active === command ? "true" : undefined}
        onClick={() => invoke(command)}>{command.label}</button>
    </li>)}</ul>
    {!matches.length && <p role="status">没有匹配命令。</p>}
  </dialog>;
}
