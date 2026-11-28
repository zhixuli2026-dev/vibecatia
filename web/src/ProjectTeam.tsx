import { useState } from "react";
import type { FormEvent } from "react";
import { Api } from "./api";

type Role = "editor" | "viewer";
type Member = { member: string; role: Role };
const roles = { viewer: "查看者", editor: "编辑者" };

export function ProjectTeam({ api, project, disabled }: { api: Api; project: string; disabled: boolean }) {
  const [members, setMembers] = useState<Member[] | null>(null);
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const endpoint = `/projects/${project}/members`;

  async function run(action: () => Promise<void>) {
    setError(""); setPending(true);
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : String(failure)); }
    finally { setPending(false); }
  }

  async function save(member: string, role: Role | null) {
    setMembers(await api.json<Member[]>(endpoint, { member, role }));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    void run(async () => { await save(name.trim(), role); setName(""); });
  }

  return <details className="inspection-card" onToggle={event => {
    if (event.currentTarget.open && members === null && !pending && !error) {
      void run(async () => setMembers(await api.json<Member[]>(endpoint)));
    }
  }}>
    <summary>项目成员</summary>
    <ul className="revision-list">{members?.map(item => <li key={item.member}>
      <span>{item.member} · {roles[item.role]}</span>
      <button disabled={disabled || pending} onClick={() => {
        setName(item.member); setRole(item.role);
      }}>调整 {item.member}</button>
      <button disabled={disabled || pending} onClick={() => void run(() => save(item.member, null))}>移除 {item.member}</button>
    </li>)}</ul>
    <form className="inspection-form" onSubmit={submit}>
      <fieldset disabled={disabled || pending}>
        <label>成员身份<input value={name} maxLength={120} required onChange={event => setName(event.target.value)} /></label>
        <label>项目角色<select aria-label="项目角色" value={role} onChange={event => setRole(event.target.value as Role)}>
          <option value="viewer">查看者</option><option value="editor">编辑者</option>
        </select></label>
        <button disabled={!name.trim()}>保存成员权限</button>
      </fieldset>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
  </details>;
}
