import { useState } from "react";

export type HistoryAction = "undo" | "redo";
export type DocumentRevision = {
  revision: number;
  document_proposal_id?: string | null;
  undo_revision?: number | null;
  redo_revision?: number | null;
  navigation_action?: HistoryAction | null;
};

type LocalHistory<T> = { saved: T; current: T; past: T[]; future: T[] };

function initial<T>(current: T): LocalHistory<T> {
  return { saved: current, current, past: [], future: [] };
}

export function useDocumentHistory<T>(create: () => T) {
  const [history, setHistory] = useState(() => initial(create()));

  function edit(next: T | ((current: T) => T)) {
    setHistory(previous => ({
      ...previous, future: [], past: [...previous.past.slice(-99), previous.current],
      current: typeof next === "function" ? (next as (current: T) => T)(previous.current) : next,
    }));
  }

  function navigate(action: HistoryAction) {
    const undo = action === "undo";
    const target = undo ? history.past.at(-1) : history.future[0];
    if (target === undefined) return null;
    setHistory(undo ? { ...history, current: target, past: history.past.slice(0, -1), future: [history.current, ...history.future] }
      : { ...history, current: target, past: [...history.past, history.current], future: history.future.slice(1) });
    return { document: target, clean: target === history.saved };
  }

  return {
    draft: history.current, dirty: history.current !== history.saved, edit, navigate,
    reset(document: T) { setHistory(initial(document)); },
    canUndo: history.past.length > 0, canRedo: history.future.length > 0,
  };
}
