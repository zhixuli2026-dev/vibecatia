# 设计对话接口

闭合圆柱、圆锥下料可以直接把选中的面内点作为切缝，或提供经过切缝的材料坐标。下一轮说“把切缝移动到经过指定点的母线”时，沿用上一次的源面与轮廓公差。

在工程图中明确要求测量并保持整张图纸原样时，工作台读取该修订的实测视图和孔径，答复以只读方式保存。

已有导入零件的面选区也可直接生成保留内孔的下料图。新建 `surface_develop` 时从已解析的选区绑定源特征和实际面内点，保留零件输出。随后调整轮廓公差时沿用同一特征，各轮按其保存的修订下载。对已经由两条导边生成的可展板，普通下料请求直接在原板面特征上设置公差。以后换导边，原板面的下料结果会随修订更新。独立交付的切割 DXF 不需要改变零件 STEP 的输出清单。 [展开契约](model-api.md#线框与曲面)

工作台可把已保存零件上拾取的非平面送入同一对话。消息携带零件、修订、所属特征、毫米坐标和法向。服务端重新命中精确面并写入 `surface.type`、`surface.area_mm2` 和 `point_mm`。工作台高亮用的三角网格保留在视口请求中，消息记录只保存语义选区。对可展板下料，已答复的只读选面消息也能成为后续修改的上下文，按相同零件与修订限定。 [选面契约](model-api.md)

工程图修改中明确指定“确认图纸修订后导出 PDF”或“保存后下载 DXF”时，所选格式随方案保存。确认前可查看计划，确认后从相应修订取文件。带引号的图面注释、条件句和格式选择问句继续交由图纸规划处理。 [工程图规划](../../server/vibecatia/drawing_agent.py)

以下接口要求工作台访问令牌，使用同源 `/api`。设计任务归创建身份，关联项目时也检查项目可访问性。零件规划与当前修订使用常规原生建模入口。

| 方法 | 路径 | 输入及结果 |
| --- | --- | --- |
| GET | `/api/design/threads` | 最近设计任务，包含 ID、标题、项目及更新时间 |
| POST | `/api/design/threads` | 浏览器生成的 UUID、可选标题和项目。新任务也可等到首次实际建模时建立项目 |
| GET | `/api/design/threads/{thread_id}` | 私有任务及按提交顺序排列的消息 |
| POST | `/api/design/threads/references/preview` | 传入项目 ID 和文档引用，在拾取的修订中解析几何、叶实例或尺寸，返回已解析参考清单 |
| POST | `/api/design/threads/{thread_id}/turns` | 消息 UUID、要求 `prompt` 和可选文档上下文。返回 202，由规划循环处理 |
| POST | `/api/design/threads/{thread_id}/turns/{turn_id}/cancel` | 取消排队或规划中的消息。保留消息及终态 |
| POST | `/api/design/threads/{thread_id}/turns/{turn_id}/confirm` | 候选 UUID `candidate`。确认有效方案并保存原生修订 |
| GET | `/api/design/threads/{thread_id}/turns/{turn_id}/candidates/{candidate_id}/view` | 读取候选零件或装配的 GLB，或候选工程图矢量 JSON。比较方案可在提交后回看 |
| POST | `/api/design/sample` | 按 `command_id` 建立可编辑的安装板样件修订 1。重复同一命令返回同一项目 |
| POST、GET | `/api/design/threads/{thread_id}/turns/{turn_id}/delivery/{format}` | 为固定修订创建或读回导出任务。失败或取消时用 `retry_from` 新建尝试 |
| GET | `/api/design/sample/mesh` | 安装板样件的 GLB，可在登录后直接查看 |
| POST | `/api/design/threads/{thread_id}/attachments/{format}` | 上传 STEP、IGES、DXF 或 XYZ 原始字节。查询参数为文件名 `filename` 和幂等 UUID `attachment_id`。返回可打开的源零件及修订。多个测站共同拟合时，从零件工作台把各片导入同一零件 |

`part` 包含 `project_id`、已保存 `revision` 和 `selections`。特征参考使用 `kind=feature` 及 `source`。面使用视口拾取点和法向，边与顶点使用拾取点和容差。输入坐标为 CAD 毫米，法向为无量纲向量。服务端对照已保存修订定位面和边，消息保存解析后的引用。

同一轮可用 `references` 发送最多 12 份项目文档，每份最多 12 个元素，允许多份同类型文档。`kind=part` 使用 `project_id`，装配和图纸使用 `id`，均指定修订和选区。装配组件可通过 `path` 选中某个工位的叶实例。图纸尺寸用 `kind=dimension`、从 1 开始的 `page` 和标注 ID `annotation`。可用 `edit_target` 指定其中一份文档接受修改。

预览、发送、规划与确认均复核引用修订。保存时在同一数据库事务锁定引用文档，再写入目标修订及消息结果。过期引用返回 409 并标明文档。重试已接受的消息 UUID 和原输入可读回原结果。历史消息保存原始拾取和解析结果，支持按原修订回看。

规划期间遇到建连失败或上游断开连接时，服务使用同一份请求和选区快照再向模型申请一次方案。这次重连复用原消息，取得有效方案后才进入 CAD 检查和确认。若第二次连接仍断开，界面提供「编辑后重试」。上游已返回的 HTTP 错误和等待模型内容的读取超时直接交给用户处理。

装配上下文 `assembly` 使用文档 `id`、`revision` 和 `selections`。组件参考用 `kind=component` 和顶层实例标识。精确面、边和顶点拾取以单个匹配的叶实例为准，消息带实际实例路径、源零件和修订。零件的精确面引用同时保留面中心及本地二维坐标。

附件在项目内形成独立的源零件修订。设计任务可以用已上传文件、当前零件或跨到装配和工程图继续规划。单一候选指向其文档和基础修订。两个或更多独立文档的变更组使用结果中的 `group` UUID 作为确认候选。确认复验全部基础和几何，一次提交同组修订，结果返回 `commit.documents`。 [项目内零件和文档](project-documents.md)

统一交付选择一份已保存的总装工程图。系统从图纸源取得准确的总装修订，并固定此时工程中文档的修订范围。对话结果的 `release` 记录这两个修订及项目包范围。`/delivery/zip` 使用同一后台任务和下载接口，归档包含 `assembly.step`、`drawing.pdf`、`drawing.dxf`、`bom.json`、`project.vibecatia`、`manifest.json`。清单给出装配和工程图的 ID 与修订，以及五份文件各自的长度和 SHA-256。之后的保存形成下一版，原交付仍能按原修订回读。 [项目包契约](project-package.md)

在对话中点名唯一的已保存文档和格式，例如「下载滑台总装图的 DXF」，会直接固定到该文档修订。「用滑台总装图修订 1 统一交付 STEP、PDF、DXF、BOM、原生项目包，打包成 ZIP」固定这份图纸及它引用的总装。名称相同的候选由对话继续澄清。

`turns` 可接受显式的 `save_when_valid`。只有同一条消息生成的单项修改候选可直接保存，写入前复验修订、属性校验和几何，工程修订和对话状态一起提交。比较方案或跨文档组仍保留人工确认入口。`/cancel` 也能舍弃未保存的候选，历史保留操作记录。

对话视口中的曲面拾取以固定修订和 CAD 内核重新计算。`surface` 包含曲面类型、该特征的面索引、拾取点法向和面积。平面拾取的 `reference` 继续用于草图和面加工；曲面作为具体对象提供给对话，需要平面支撑的建模命令可另选基准。

规划依据可由 `basis` 检视。`user` 来自明确给出的条件，`assumption` 表示被允许的设计假设，`unresolved` 进入澄清。实际测量独立来自几何内核。模型执行新一轮时带入任务开头及最近已记录的工程对话，再附上精确选区、文档目录及已解析的标准件修订。界面可以重新打开完整的任务记录。

装配行程报告保留完整检查参数、单独的采样位姿、相交或最近点和两个实际叶实例路径。平移量相对于已保存位姿，输入轴使用总装坐标。对话中的「定位」请求固定总装修订的 `/motion/mesh`，以实际 CAD 几何重现采样姿态，标出两个被测实例及最近点或干涉中心，可回到原修订复查。

对话可按名称检查已保存的拆装轨迹，也可在下一轮引用「刚才那条轨迹」修改动作。装配计划的 `set_service_path` 按轨迹 ID 更新，`remove_service_path` 按 ID 移除。在一次消息中修改并复查时，`service_path` 引用候选修订中的轨迹。检查结果保存发生干涉的段号、间隙和检测修订。机构检查显示各主动件和传动从动件的末端角度或位移。 [传动与轨迹契约](project-documents.md#拆装轨迹与扫掠体)

消息依次进入 `queued`、`running` 和 `ready` 或 `failed`。取消消息写入 `cancelled`，被要求取代时写入 `superseded`。按原消息 UUID 重发相同要求与上下文会返回原记录。确认时底层零件提交按命令 UUID 保持幂等。

零件 Agent 计划可用 `surface_checks` 指定两个曲面特征及公差。由内核计算连续状态、接合边、位置距离和法向夹角。显式要求在后续步骤使用的活动线框、曲面或基准，可列入 `construction_roots`，其依赖随模型一起校验。请求通过 `delivery_formats` 指定交付格式，确认后从固定修订下载。

交付使用现有后台队列和 S3 工件。每条消息的格式与保存修订固定。状态接口下的 `/file` 读取已经生成的工件，`POST …/cancel` 取消排队或运行中的任务。重复下载读取同一工件。

手工曲面连续检查使用已保存零件修订的 `POST /api/projects/{project_id}/revisions/{revision}/surface-continuity`。同路径的 GET 返回该身份在该修订中最近测量及输入，或空值。`POST …/surface-continuity/mesh` 用同一输入生成定位网格。 [曲线与曲面命令](model-api.md#线框与曲面)

对话可用 `set_design_experiment` 定义参数水平、配置、规则和载荷。返回的试验表列出每个组合的实际重建结果。用户在下一轮说「采用刚才质量最低的可行组合」时，`adopt_experiment_winner` 以当前模型及规则重新核验，生成一个可保存的活动配置。 [试验及适用条件](model-api.md#悬臂支架设计试验)
