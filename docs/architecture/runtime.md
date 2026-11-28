# 文档、几何与任务运行架构

浏览器负责编辑输入、显示候选和查看修订。Linux 服务端负责权限校验、几何计算、数据保存和文件交换。零件、装配和工程图都有明确文档类型，手工与 Agent 使用相同的文档校验和原生计算路径。 [产品与技术设计](../product-design.md)

```mermaid
flowchart LR
    Workbench[浏览器工作台] --> API[同源 HTTP API]
    API --> Planner[模型服务与结构化方案]
    API --> Native[OCCT 几何进程]
    API --> PG[PostgreSQL 修订与任务]
    API --> Redis[Redis 投递]
    Redis --> Worker[Linux CAD worker]
    PG --> Worker
    Worker --> Native
    Worker --> Solvers[Gmsh 与 CalculiX]
    Worker --> Storage[S3 源文件与工件]
    API --> Storage
```

## 原生文档

- REST 请求在 `api.py`、`assembly_api.py`、`drawing_api.py` 进入校验。`model.py`、`assembly_model.py`、`drawing_model.py` 定义可保存和可重建的输入。零件保留在项目自身的修订链，装配与图纸保留在各自的文档修订链。 [原生建模接口](../reference/model-api.md) · [装配与图纸接口](../reference/project-documents.md)
- 通过 `repository.py` 和 `documents.py` 保存。提交携带基础修订和命令 UUID。事务验证当前修订、既往命令及写权限，并一次保存输入、实际测量与当前修订。撤销、重做和恢复追加修订。个人草稿用身份和草稿版本独立保存。
- `publication_links.py` 验证固定引用，`assembly_context.py` 解析嵌套实例的坐标，项目包由 `project_package.py` 重分配 ID 并重新校验来源。下游文档持有源修订及标识。选择新源需要再次预览和提交。 [固定源修订](../decisions/0004-versioned-document-sources.md) · [原生项目包](../reference/project-package.md)

## 几何与显示

- `geometry.py` 按特征依赖重建零件并计算 OCCT 实体、面和线。草图经约束求解生成原生轮廓。装配求解实例位姿后调用精确几何检查，图纸从固定源生成矢量投影。静力分析在独立进程应用网格、载荷和约束。 [线弹性静力分析](../reference/static-analysis.md)
- GLB 携带稳定输出或实例标识，由 `Viewport` 解析。浏览器针对实际可见结果定位对象，要求精确几何的操作还将目标 ID、坐标和容差交给 OCCT。工程图候选以矢量 JSON 显示，PDF、DXF 和中性三维文件通过各自的几何导出路径生成。 [工作台交互](../ux/workbench.md) · [选取与测量](../reference/model-api.md#精确测量)
- 三维视图使用 Three.js 的 WebGL 2 渲染器。首页样件、零件候选和零件修订沿用同一 GLB 载入、相机及渲染逻辑。Linux 的 OCCT 负责建模及可供拾取的网格。
- 模型服务输出类型化计划、命令及可选检查。服务端用现有零件、装配及工程图模型进行验证，并用内核生成候选和测量。用户确认或明确选择直接提交时，再按基础修订校验并保存。方案与修订保留关联。 [Agent 方案](../reference/model-api.md#agent-方案)

## 持久任务

浏览器预览、固定修订导出和线弹性静力任务先写 PostgreSQL，再投递 Redis。任务完成后提供绑定修订或候选的工件。确认保存、几何选取、装配拖动和草图编辑使用 API 的独立几何进程。后台 worker 的租约、取消、工件清理和恢复见以下文档。 [持久 CAD 任务决策](../decisions/0005-persistent-cad-tasks.md) · [Linux 部署与数据恢复](../operations/linux.md)

设计对话的消息、选区快照及规划状态写入 PostgreSQL。API 规划循环领取待处理轮次，受租约约束写入结果。零件候选被用户确认时使用原生修订确认入口，消息保存对应的修订号。 [持久化设计对话](../decisions/0006-durable-design-conversations.md)
