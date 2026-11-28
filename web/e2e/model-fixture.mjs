// OpenAI-compatible replies at the model boundary for isolated acceptance tests.
import { createServer } from "node:http";

const dimensions = (width = 80) => [
  { kind: "add_feature", feature: { kind: "sketch", id: "outline", profiles: [{ kind: "rectangle", width, height: 50 }] } },
  { kind: "add_feature", feature: { kind: "extrude", id: "body", sketch: "outline", distance: 6 } },
  { kind: "set_outputs", outputs: ["body"] },
];

function solid(width, height, thickness, centers) {
  const commands = dimensions(width);
  commands[0].feature.profiles[0].height = height;
  commands[1].feature.distance = thickness;
  if (centers) {
    commands.splice(2, 0, { kind: "add_feature", feature: { kind: "holes", id: "bores", body: "body", diameter: 6.5, centers } });
    commands.at(-1).outputs = ["bores"];
  }
  return commands;
}

const guideParts = {
  "安装底座": [160, 100, 10, [[-60, -32], [60, -32], [-60, 32], [60, 32]]],
  "导轨": [120, 12, 10],
  "滑台板": [42, 68, 8, [[-12, -28], [12, -28], [-12, 28], [12, 28]]],
  "限位挡块": [12, 20, 10],
};

function assemblyCommands(state, name) {
  const part = (title) => {
    const source = state.catalog.parts.find(item => item.name === title);
    if (!source) throw new Error("Missing part in assembly catalog.");
    const { name, ...record } = source;
    return record;
  };
  const component = (id, name, source, translation, fixed = true) => ({
    kind: "set_instance", instance: { id, name, source, translation, fixed },
  });
  if (name === "滑台子装配") {
    const fastenerName = state.catalog.parts.find(item => item.name.startsWith("ISO 4762 M6×10")).name;
    return [
      component("plate", "滑台板", part("滑台板"), [0, 0, 0]),
      ...[[-12, -28], [12, -28], [-12, 28], [12, 28]].map(([x, y], index) =>
        component("screw" + (index + 1), "M6 紧固件", part(fastenerName), [x, y, -2])),
    ];
  }
  const { name: label, ...subassembly } = state.catalog.assemblies.find(item => item.name === "滑台子装配");
  return [
    component("base", "安装底座", part("安装底座"), [0, 0, 0]),
    component("rail_left", "导轨", part("导轨"), [0, -28, 10]),
    component("rail_right", "导轨", part("导轨"), [0, 28, 10]),
    component("slider", label, subassembly, [0, 0, 20], false),
    component("stop", "限位挡块", part("限位挡块"), [48, 0, 20]),
    { kind: "set_mate", mate: { kind: "coaxial", id: "travel", first: { instance: "base", axis: "X", origin: [0, 0, 20] },
      second: { instance: "slider", axis: "X" } } },
    { kind: "set_mate", mate: { kind: "angle", id: "orientation", first: { instance: "base", axis: "Z" },
      second: { instance: "slider", axis: "Z" }, angle: 0 } },
  ];
}

function guideReply(system, state) {
  const prompt = state.request;
  const source = (kind, name) => state.conversation.catalog.find(item => item.kind === kind && item.name === name);
  if (prompt.startsWith("底座 160 × 100 × 10 mm")) {
    return { action: "delegate", message: "四个零件分别预览并一起保存。", targets: Object.keys(guideParts).map(name => ({
      kind: "part", name, instruction: "按给定尺寸创建零件 " + name, expected_size_mm: guideParts[name].slice(0, 3),
    })) };
  }
  if (prompt.startsWith("按给定尺寸创建零件 ")) {
    const name = prompt.split(" ").at(-1);
    const commands = solid(...guideParts[name]);
    if (name === "安装底座" && !state.previous_plan_error) commands[1].feature.distance = 20;
    return { action: "change", message: "零件已生成候选。", commands };
  }
  if (prompt.startsWith("用滑台板和四枚 ISO 4762")) {
    return { action: "delegate", message: "创建滑台子装配。", target: { kind: "assembly", name: "滑台子装配",
      instruction: "装配滑台板和四枚 M6 螺钉。", standard_parts: [{ family: "iso4762", size: 6, length: 10 }] } };
  }
  if (prompt.startsWith("创建导轨滑台总装")) {
    return { action: "delegate", message: "创建导轨滑台总装。", target: {
      kind: "assembly", name: "导轨滑台总装", instruction: "使用已保存的工装零件构建总装。",
    } };
  }
  if (prompt === "装配滑台板和四枚 M6 螺钉。" || prompt === "使用已保存的工装零件构建总装。") {
    const isSubassembly = prompt.startsWith("装配滑台板");
    const commands = assemblyCommands(state, isSubassembly ? "滑台子装配" : "导轨滑台总装");
    if (!isSubassembly && !state.previous_plan_error) {
      commands.find(item => item.instance?.id === "slider").instance.source.assembly_id = "00000000-0000-4000-8000-000000000001";
    }
    return { action: "change", message: "装配候选可检查。", commands };
  }
  if (prompt.startsWith("检查总装的滑台板和挡块") || prompt.startsWith("把总装的限位挡块")) {
    if (system.includes("mechanical assembly edits")) {
      if (prompt.startsWith("检查总装的滑台板和挡块")) return { action: "inspect", message: "在三个位置检查行程。", motion: {
        moving: "slider", moving_path: ["slider", "plate"], obstacle: "stop", obstacle_path: ["stop"],
        joint: "prismatic", axis: "X", start: 18, stop: 24, samples: 3,
      } };
      const stop = state.draft.instances.find(item => item.id === "stop");
      return { action: "change", message: "限位挡块向 +X 平移 6 mm。", commands: [{
        kind: "set_instance", instance: { ...stop, translation: [stop.translation[0] + 6, ...stop.translation.slice(1)] },
      }] };
    }
    return { action: "delegate", message: "操作当前总装。", target: {
      kind: "assembly", id: source("assembly", "导轨滑台总装").id, instruction: prompt,
    } };
  }
  if (prompt.startsWith("从已保存的导轨滑台总装生成 A3")) {
    return { action: "delegate", message: "从总装生成图纸。", target: {
      kind: "drawing", name: "滑台总装图", instruction: "新建总装工程图并准备 PDF。",
    } };
  }
  if (prompt === "新建总装工程图并准备 PDF。") {
    const source = state.catalog.assemblies.find(item => item.name === "导轨滑台总装");
    return { action: "change", message: "A3 总装图可预览。", format: "pdf", changes: {
      settings: { title: "滑台总装图", source: { kind: "assembly", assembly_id: source.assembly_id, revision: source.revision },
        paper: "A3", include_bom: true },
      set_views: [{ kind: "section", id: "section", section_height: 24 }], remove_views: ["isometric"],
      append_pages: [{ title: "剖切对照", paper: "A3", views: [
        { kind: "section", id: "section_21", section_height: 21 },
        { kind: "section", id: "section_24", section_height: 24 },
      ] }],
    } };
  }
}

function reply(system, state) {
  const prompt = state.request;
  const guided = guideReply(system, state);
  if (guided) return guided;
  if (prompt === "做一套能滑动的导轨工装") {
    return { action: "clarify", message: "底座多大？请确认导轨行程和长度单位。",
      basis: [{ source: "unresolved", detail: "导轨行程和长度单位" }] };
  }
  if (prompt === "底座 80 × 50 × 6 mm，导轨行程 24 mm。从空白开始先做底座。") {
    if (!state.conversation.history.some(entry => entry.prompt === "做一套能滑动的导轨工装")) {
      throw new Error("Expected the original request in the planning context.");
    }
    return { action: "change", message: "先建底座，行程按 24 mm 继续设计。", commands: dimensions() };
  }
  if (prompt === "E05 同时把零件改宽并更新图纸标题") {
    const catalog = state.conversation.catalog;
    const part = catalog.find(entry => entry.kind === "part");
    const drawing = catalog.find(entry => entry.kind === "drawing");
    if (!part || !drawing) throw new Error("Expected the two document targets in the catalog.");
    return { action: "delegate", message: "零件和图纸有两项改动待确认。", targets: [
      { kind: "part", id: part.id, instruction: "E05 仅修改零件宽度至 90 mm" },
      { kind: "drawing", id: drawing.id, instruction: "E05 仅更新标题" },
    ] };
  }
  if (prompt === "E05 仅修改零件宽度至 90 mm") {
    const outline = state.draft.features.find(feature => feature.id === "outline");
    return { action: "change", message: "宽度 90 mm。", commands: [{ kind: "replace_feature",
      feature: { ...outline, profiles: [{ kind: "rectangle", width: 90, height: 50 }] } }] };
  }
  if (prompt === "E05 仅更新标题" && system.includes("engineering drawing")) {
    return { action: "change", message: "标题改为已审图纸。", changes: { settings: { title: "已审图纸" } } };
  }
  if (prompt === "E18 无效几何") {
    return { action: "change", message: "无效候选。", commands: [{ kind: "set_outputs", outputs: ["missing_feature"] }] };
  }
  if (prompt === "E16 比较四孔的 Ø8 mm 和 Ø10 mm 方案") {
    return { action: "compare", message: "比较两种孔径。", alternatives: [8, 10].map(diameter => ({
      label: "孔径 Ø" + diameter, commands: [{ kind: "set_parameter", name: "hole_diameter", value: diameter }],
    })) };
  }
  if (prompt.startsWith("E18 把当前底座宽度改为 85 mm")) {
    const outline = state.draft.features.find(feature => feature.id === "outline");
    return { action: "change", message: "已准备 85 mm 的修订候选。", commands: [{ kind: "replace_feature",
      feature: { ...outline, profiles: [{ kind: "rectangle", width: 85, height: 50 }] } }] };
  }
  if (prompt === "E30 把挡块挪开" || prompt === "E30 先别改，检查已保存总装的间隙") {
    const target = state.conversation.catalog.find(entry => entry.kind === "assembly");
    return { action: "delegate", message: "在装配文档规划。", target: {
      kind: "assembly", id: target.id, instruction: prompt === "E30 把挡块挪开" ? "E30 延迟挡块变更" : "E30 检查间隙",
    } };
  }
  if (prompt === "E30 延迟挡块变更") {
    const stop = state.draft.instances.find(item => item.id === "stop");
    return { action: "change", message: "此挡块改动应已被取代。", commands: [{
      kind: "set_instance", instance: { ...stop, translation: [90, 0, 0] },
    }] };
  }
  if (prompt === "E30 检查间隙") {
    return { action: "inspect", message: "检查已保存的装配。", pair: { first: "base", second: "stop" } };
  }
  if (prompt === "E26 取消这个等待中的要求") {
    return { action: "change", message: "此候选已经停止。", commands: dimensions() };
  }
  if (prompt === "E26 创建 80 mm 安装板") {
    return { action: "change", message: "安装板候选。", commands: dimensions() };
  }
  if (prompt === "E26 交付已保存的 STEP") {
    return { action: "deliver", message: "交付本次保存的安装板。", delivery_formats: ["step"] };
  }
  if (prompt === "E03 查看同名导轨总装" || prompt === "E03 移动这个" || prompt === "E03 移动导轨") {
    if (system.includes("mechanical assembly edits")) {
      if (prompt === "E03 查看同名导轨总装") return { action: "inspect", message: "总装有两根导轨。" };
      if (!state.selected_instance) return { action: "clarify", message: "请从 rail_left 或 rail_right 中选择一根导轨。" };
      const chosen = state.draft.instances.find(item => item.id === state.selected_instance);
      return { action: "change", message: "已定位 " + chosen.id, commands: [{
        kind: "set_instance", instance: { ...chosen, translation: [chosen.translation[0] + 2, ...chosen.translation.slice(1)] },
      }] };
    }
    const assembly = state.conversation.catalog.find(item => item.kind === "assembly");
    return { action: "delegate", message: "在总装定位导轨。", target: { kind: "assembly", id: assembly.id, instruction: prompt } };
  }
  if (prompt.startsWith("E08 ")) {
    if (system.includes("mechanical assembly edits")) {
      const plane = { kind: "plane", id: "support", first: { instance: "base", side: "+Z" },
        second: { instance: "cap", side: "-Z" }, gap: 0 };
      const set = mate => ({ kind: "set_mate", mate });
      if (prompt === "E08 添加接触") return { action: "change", message: "添加接触配合。", commands: [set(plane)] };
      if (prompt === "E08 添加平移约束") return { action: "change", message: "保留一个沿 X 的平移自由度。", commands: [
        set({ ...plane, gap: 3 }),
        set({ kind: "coaxial", id: "travel", first: { instance: "base", axis: "X", origin: [0, 0, 9] },
          second: { instance: "cap", axis: "X" } }),
        set({ kind: "angle", id: "orientation", first: { instance: "base", axis: "Z" },
          second: { instance: "cap", axis: "Z" }, angle: 0 }),
      ] };
      if (prompt === "E08 加入矛盾间距") return { action: "change", message: "验证矛盾输入。", commands: [
        set({ ...plane, id: "blocked", gap: 5 }),
      ] };
    }
    const assembly = state.conversation.catalog.find(item => item.kind === "assembly");
    return { action: "delegate", message: "规划装配配合。", target: { kind: "assembly", id: assembly.id, instruction: prompt } };
  }
  throw new Error("No model fixture matches the requested acceptance case.");
}

const host = process.env.VIBE_E2E_FIXTURE_BIND ?? "127.0.0.1";
const port = Number(process.env.VIBE_E2E_FIXTURE_PORT ?? "3000");
createServer(async (request, response) => {
  if (request.method === "GET" && request.url === "/health") {
    response.writeHead(200).end();
    return;
  }
  if (request.method !== "POST" || request.url !== "/v1/chat/completions") {
    response.writeHead(404).end();
    return;
  }
  try {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const model = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    const [system, user] = model.messages;
    const input = JSON.parse(user.content);
    if (input.request === "E18 请求超时") {
      await new Promise(resolve => setTimeout(resolve, 64000));
      if (!response.destroyed) response.writeHead(504).end();
      return;
    }
    if (input.request === "E30 延迟挡块变更") await new Promise(resolve => setTimeout(resolve, 4200));
    if (input.request === "E26 取消这个等待中的要求") await new Promise(resolve => setTimeout(resolve, 5000));
    const content = JSON.stringify(reply(system.content, input));
    response.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({
      choices: [{ message: { content }, finish_reason: "stop" }],
    }));
  } catch (error) {
    process.stderr.write(error.message + "\n");
    response.writeHead(422, { "content-type": "application/json" }).end(JSON.stringify({ error: "Unsupported test input" }));
  }
}).listen(port, host);
