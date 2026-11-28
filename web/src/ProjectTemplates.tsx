import { useState } from "react";
import type { FormEvent } from "react";
import type { Project } from "./api";

export function ProjectTemplates({ project, projects, disabled, register, create }: {
  project: Project | null; projects: Project[]; disabled: boolean;
  register: (enabled: boolean) => void; create: (source: string, name: string) => Promise<void>;
}) {
  const [chosen, setChosen] = useState("");
  const [name, setName] = useState("");
  const templates = projects.filter(item => item.is_template);
  const selected = templates.find(item => item.id === chosen);
  if (!project && !templates.length) return null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!selected || !name.trim() || disabled) return;
    await create(selected.id, name.trim());
  }

  return <details className="inspection-card">
    <summary>项目模板</summary>
    {project?.role === "owner" && <button disabled={disabled} onClick={() => register(!project.is_template)}>
      {project.is_template ? "取消模板登记" : "登记当前项目为模板"}</button>}
    {templates.length > 0 && <form className="inspection-form" onSubmit={submit}>
      <label>源项目模板<select aria-label="源项目模板" value={selected?.id ?? ""} disabled={disabled} onChange={event => setChosen(event.target.value)}>
        <option value="">选择模板</option>{templates.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>模板实例名称<input aria-label="模板实例名称" value={name} required maxLength={120} disabled={disabled}
        onChange={event => setName(event.target.value)} /></label>
      <button disabled={!selected || !name.trim() || disabled}>从模板新建项目</button>
    </form>}
  </details>;
}
