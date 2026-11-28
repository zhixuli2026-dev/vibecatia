# 装配和工程图接口

装配与工程图属于项目，分别维护自己的修订。源模型使用明确引用。零件引用包含 `kind: part`、`project_id`、`revision`，子装配引用包含 `kind: assembly`、`assembly_id`、`revision`。重建时重新验证源模型权限和修订。 [固定源修订的决策](../decisions/0004-versioned-document-sources.md)

## 型材下料与焊缝表

对以框架零件为来源的图页设置 `include_frame_schedule`，图纸从该零件的固定修订和实际输出框架读取件号、材料截面、每支下料长、两端切角和角焊缝。图纸测量的 `frame_schedule` 保留对应件号和三维焊缝端点。俯视图在焊缝中点投影处画出符号和编号，DXF 以 `CUT_LIST` 和 `WELD` 图层交付，PDF 和工作台预览使用同一图纸。换用新来源修订才会更新图页；旧版图纸和下料单仍可读取。

## 实例工作位

距离配合还可使用对象驱动，例如 `{"kind":"external_plane","target":{"instance":"stop","publication":"止挡面"},"moving":"second","offset":2}`。目标是父级中的另一个组件，可指定外侧面 `side` 或发布名 `publication`。`moving` 选择源配合的第一面或第二面，默认第二面。偏置单位为毫米，正向随目标平面法向。求解将两面的法向平行和法向距离作为几何验收条件。当两面不平行、目标丢失或夹爪无法到达指定位置时，预览和发布均返回诊断。

每个外部驱动的求解结果按“实例路径/配合编号”写入 `measurements.external_drives`，包含目标、活动面、偏置、实际间隙和带符号的平面残差。移动一个止挡后重建父装配会重新求解其绑定工作位。共享夹具的源配合和旧父装配修订可继续读取。

子装配实例可通过 `mate_drives` 把源配合编号映射到该工位的数值。平面配合按毫米设置间隙，角度配合按度设置 0 至 180 之间的角度。父装配修订保存驱动值，子装配仍指向原始固定修订。`measurements.driven_placements` 按实例路径返回局部求解位姿，`subassembly_bom` 按原始子装配及修订合计数量。装配 STEP 和关联图纸使用各工位实际位姿。来源升级后若编号失效，重新绑定或移除该值再保存。

## 装配孔

装配修订按 `drilling` 数组顺序加工。每个操作保存稳定编号、定位平面 `guide`、局部孔心 `centers` 和作用目标 `targets`。每个目标绑定叶实例路径、固定零件来源以及成品实体名，可单独设置孔径、盲孔深度、孔座和公制螺纹。进给方向为定位面的内法向，每层从射线首次进入该层材料的位置计深。缺失目标、盲孔底部材料不足及不连续的螺纹孔壁会产生操作级诊断。装配修订和工程包保存加工要求，STEP 包含各实例实际成品，物料明细按原始来源合计。

`measurements.drilling` 返回各操作局部装配坐标系下的孔心、逐实例入刀位置、去料体积和有效螺纹。对话中的总装面、边及顶点在加工后的成品上解析，保留零件原始修订与实例路径。 [三层板实测](../quality/implementation-status.md#三层板的装配孔)

## 生产视图与源几何

工程图视图可保存四种剖切或投影定义。辅助视图绑定发布平面的实例路径与局部坐标架，按该平面投影真形。阶梯剖视沿 X 或 Y 跨过一系列切割点，可引用发布的孔心、装配孔中心或输入坐标。源修订升级时重新解析引用。断裂视图保存基础投影和省略区间，几何尺寸仍从完整模型量取。局部剖视保存剖开区域、投影方向和剖深，深度以模型单位计量。

图纸工作台从 `source-geometry` 读取当前源修订提供的引用。PDF 按页绘制，DXF 的视图线和剖面线附带 `VIBECATIA_VIEW` 扩展数据，可按视图编号独立核对投影几何。 [浏览器与文件回读](../quality/implementation-status.md#阶梯剖视辅助视图断裂和局部剖视)

## 项目内零件

`GET /api/projects/{id}/parts` 返回项目原有零件与各独立零件。用 `POST /api/projects/{id}/parts` 传入 `id` 和 `name` 新建独立零件。各零件沿用常规零件接口及修订链，`parent_project_id` 标记它所属的项目。原项目 ID 和历史继续可直接读取。

零件继承项目角色。装配和图纸通过 `GET /api/projects/{id}/part-sources` 读取组内零件与可访问的外部零件，并固定使用指定源修订。项目包包含组内零件的完整修订序列。 [项目包](project-package.md)

## 修订流程

两类文档的根路径分别为 `/api/projects/{id}/assemblies` 和 `/api/projects/{id}/drawings`。

| 接口后缀 | 行为 |
| --- | --- |
| 根路径 | `GET` 列出文档，`POST` 用 `name` 创建空文档 |
| `/{document_id}` | 读取文档名称和当前修订 |
| `/{document_id}/preview` | `POST` 提交 `base_revision` 和草稿 `document`，返回候选结果 |
| `/{document_id}/revisions` | `GET` 读取修订历史，`POST` 用 `command_id`、`base_revision` 和 `document` 确认保存 |
| `/{document_id}/revisions/{revision}` | 读取精确快照与测量 |
| `/{document_id}/revisions/{revision}/restore` | `POST` 用命令 ID 和当前基础修订恢复历史快照为新修订 |
| `/{document_id}/history/{undo\|redo}` | `POST` 用命令 ID 和当前基础修订在历史链上撤销或重做，重新校验源模型后追加修订 |
| `/{document_id}/revisions/{revision}/export/{format}` | 下载该修订对应文件 |

相同命令和输入的重复提交返回原记录。版本冲突返回 HTTP 409。不可访问的项目、源部件和文档返回 HTTP 404。预览不落库。已保存的修订返回 `undo_revision`、`redo_revision`，导航产生的快照另含 `navigation_action`。后续保存会从该状态开启新分支并清空重做入口。首个已保存修订是历史链起点。

### 成员权限与个人草稿

`GET /api/projects/{id}` 及项目列表返回当前身份的 `role`。所有者通过 `GET /api/projects/{id}/members` 查看成员，使用 `POST` 提交已配置的 `member` 与 `role`。角色可为 `editor`、`viewer`，传 `null` 移除。编辑者有权保存、恢复和发起 Agent 方案，查看者可以读取已保存修订和下载工件。若装配、图纸或关联基准引用其他项目，访问时还会验证对应项目和源修订。

零件的 `/api/projects/{id}/draft`、装配及图纸的 `/{document_id}/draft` 分别保存当前编辑身份的个人草稿。`GET` 读当前草稿或 `null`，`POST` 提交 `base_revision`、完整 `document` 以及上一次的 `draft_version`。首次保存使用 `null`，每次成功写入分配新的草稿版本。`POST .../draft/discard` 使用已读到的草稿版本清除。版本不符返回 HTTP 409，刷新后可检查另一标签页保存的草稿。草稿与项目的已提交修订各有自己的版本，采用和恢复草稿仍需正常预览与提交。

### 后台预览任务

`POST /api/projects/{id}/preview-jobs` 提交 `command_id` 和 `preview`。`preview` 包含 `kind`、`base_revision` 及完整候选 `document`。`assembly` 与 `drawing` 另需 `document_id`。零件可以从基础修订 0 开始。服务端核对基础修订与源权限，再保存任务并向 Redis 投递。相同命令及内容会返回原任务。

`GET` 根路径读取当前身份的任务历史。`GET /{job_id}` 查询排队、执行、成功、失败及取消，成功时返回测量摘要。`POST /{job_id}/cancel` 取消排队或执行中的任务。`GET /{job_id}/artifact` 返回零件或装配 GLB，或返回工程图矢量 JSON。已提交工程修订通过通常的保存接口产生。项目的其他成员拥有各自的预览任务列表。

### 后台文档导出

`POST /api/projects/{id}/document-export-jobs` 传入 `command_id` 与 `delivery`。装配和图纸分别使用 `kind: assembly` 或 `kind: drawing`，并指定 `document_id`、已保存的 `revision` 和 `format`。装配可交付 STEP、IGES、STL 或 GLB，图纸可交付 PDF 或 DXF。API 返回 HTTP 202 和任务 ID。相同命令和输入可安全重试。

含制造标注的装配 STEP 使用 AP242，将零件固定修订中的语义公差附到该零件定义的成品几何。多个实例复用同一份定义及标注，各自保留实例名称和位姿。基准优先级、材料条件和圆柱公差带随交付保留。 [E60D 验收](../quality/product-e2e-requirements.md)

总装文档可独立保存 `manufacturing_marks`。平面基准和孔位置度分别引用支撑平面或圆孔边。每项引用记录从当前装配到叶实例的 `reference.path`、该叶实例固定的 `reference.part` 和零件局部坐标系的 `reference.geometry`。位置度使用按优先顺序排列的总装基准 ID，可指定 MMC 或 LMC。引用的零件或修订发生变化时，保存拒绝失效标注并指出所属实例，重绑保留标注 ID 和位置度的基准顺序。项目包恢复时同步重映射零件及标注引用中的 ID 和修订。

在装配文档的 `/preview/manufacturing` 下，`POST /occurrences` 列出草稿的精确叶实例，`POST /mesh` 生成选定叶实例在装配中的 GLB，`POST /pick` 接收实例路径、选取类型、空间点及法向。三个请求均带装配草稿和基础修订。网格与拾取使用相同的装配约束求解和 B-rep，拾取结果保留精确引用。AP242 通过 `COMPONENT_PATH_SHAPE_ASPECT` 关联实例与底层面的几何引用，多级实例通过 `MULTI_LEVEL_REFERENCE_DESIGNATOR` 保留完整路径。 [CAx-IF AP242 PMI 第 9.3.4 节](https://www.mbx-if.org/home/wp-content/uploads/2024/06/rec_pracs_pmi_v41.pdf) · [E60E–E60F 验收](../quality/product-e2e-requirements.md)

平面基准的 `other_targets` 必须与主要面在装配坐标中共面，可跨多个叶实例。圆柱基准引用相邻有圆柱面的孔或轴圆边。`position` 可用 `other_targets` 定义孔组。公差框主行和最多两条 `refinements` 各自保存公差值、材料条件与有序基准。`position`、`parallelism` 和 `perpendicularity` 的 `datum_boundaries` 可引用该行的圆柱基准并指定 `MMB` 或 `LMB`。`flatness` 直接约束平面。STEP 采用 `COMPOSITE_GROUP_SHAPE_ASPECT`、逐行 `GEOMETRIC_TOLERANCE_RELATIONSHIP` 和基准修饰符。 [CAx-IF AP242 PMI 第 6.4、6.9 节](https://www.mbx-if.org/home/wp-content/uploads/2024/06/rec_pracs_pmi_v41.pdf)

`annotation_views` 随装配修订保存。每项由唯一 ID、名称、视向和可见标注 ID 列表组成。可用视向为 `iso`、`top`、`front`、`right`。一个标注可被多个视图引用，已被视图引用的标注须先从相关视图移出才能删除。AP242 保存相机、几何映射、具名 `DRAUGHTING_MODEL` 和各视图选择的标注图形。图形使用轮廓文字和引线，轮廓说明对应语义标注中的值、基准和材料条件。历史交付使用目标修订的视图。 [CAx-IF AP242 PMI 第 7.3、8.1、9.4 节](https://www.mbx-if.org/home/wp-content/uploads/2024/06/rec_pracs_pmi_v408.pdf)

项目通用 `/export-jobs` 接口列出和查找任务，文档导出任务另含 `document_kind`、`document_id` 及文档的 `revision`。成功后请求对应 `/file` 下载，服务端再次检查文档及其固定来源的访问权限。编辑者可通过 `/cancel` 取消待处理或运行中的导出。

### 发布会签与冻结

`GET /api/projects/{project}/engineering-releases?drawing={drawing}` 返回当前身份、权限、可选审核人及最近 100 份发布单。`POST` 接收 `drawing_id`、`drawing_revision`、`reviewers`、`command_id` 及可选 `supersedes`。提审时读取图纸实际引用的装配修订，并固定本次交付采用的项目和文档修订上限。审核人是 1 至 5 位具备项目权限的其他成员。已驳回的单据需使用更新的同一图纸重新发起。经撤回可继续选择原图纸修订。

`POST /{release}/vote` 指定 `decision`、`note`、`command_id`。一位指定审核人只产生一条决定。驳回需要意见，会立即结束会签。全部审核人通过进入已批准状态。`POST /{release}/withdraw` 由提交人或项目所有人执行。`POST /{release}/freeze` 在编写权限和全员会签通过时执行，再核验当前审核人仍有项目权限。冻结和后台任务在同一事务写入，重复冻结返回同一个任务。生成失败可以重试该任务。

冻结包包含装配 STEP、PDF/DXF 图纸、BOM 与原生项目文件。`manifest.json` 记录图纸和装配源修订、项目快照、审核人及签署时间、冻结人及时间、前序单号和工件校验摘要。项目成员通过现有工件接口鉴权下载。 [达索变更审批流程](https://3dswym.3dexperience.3ds.com/post/enovia-user-community/route-usage-in-change-actions_OYJQ1IBQThSEv0tnPKmJ6A)

项目所有者可以通过 `POST /api/projects/{project}/release-policy` 提交 `base_version` 和 `rules`。规则包括最少审核人数、其中最少有编辑权限的人数及是否要求图纸实际引用的装配修订具有已通过的公差链。提审保存规则快照，冻结复查规则版本和审核人的当前角色。提审后规则变更须重新发起会签。冻结包将规则版本和内容一并记录。 [达索工程定义成熟度规则](https://3dswym.3dexperience.3ds.com/post/enovia-user-community/lifecycle-rules_YL_isly8TKiNN1CVQl_b8Q)

提审可附 `effectivity`，包含 `configuration`、`starts_on`、`ends_on`、`first_serial`、`last_serial`。日期使用 `YYYY-MM-DD`，日期和序列区间均含两端。同一项目、装配文档及配置编码下，冻结时在项目事务锁下拒绝日期和序列**同时**有交集的记录。不同项目分别维护其发布范围。`GET /api/projects/{project}/engineering-releases/effective` 使用 `assembly`、`configuration`、`on`、`serial` 解析一个已冻结的基线，返回其图纸和装配修订以及当前交付状态。冻结 ZIP 的 `manifest.json` 保存提审时的生效范围，并沿用该发布单固定的零件和装配引用。 [达索配置管理](https://www.3ds.com/products/enovia/configuration-management)

### 跨项目变更与装配变体

`/api/projects/{scope}/change-branches` 创建以固定零件修订为起点的具名分支。`/{id}/parts/{project}` 读写分支版本，保存以 `version` 和 `command_id` 做并发与重复提交校验。`?version=` 可读取分支历史。分支编辑存储 CAD 定义及原生内核测量。

`POST .../change-branches/merge/preview` 接收固定分支 ID 与版本、各零件预期主线修订、字段冲突选择 `choices` 和衍生基准决定 `links`。相同起点之间按字段三方合并，双方改动同一字段时按 JSON Pointer 返回各版本值。引用推进需要明确采用新修订或继续固定原修订。`POST .../merge` 对相同输入重算所有零件并按依赖顺序冻结为同一事务内的主线修订。主线或分支提前推进会拒绝提交。`GET .../merge/{id}` 返回合并输入、结果及审计时间。 [达索受控变更分支](https://3dswym.3dexperience.3ds.com/post/enovia-user-community/revise-branch-and-release-with-the-same-change-action_NvyORi5zRMinVRzDAO_LTQ)

装配的 `POST .../configuration/preview` 使用一个已保存结构为变体基线。`selection` 指定配置编码、互斥选项组、显式选择以及跨组 `requires`、`excludes` 规则。确定的规则结果可推导未填写的选项，并按结果重新生成装配。选项可以替换具体实例的固定来源或移除实例。可关联一次分支合并，按真实实例和多级发布引用检查合并结果的修订。`POST .../configuration` 保存配置证据及解析后的装配，`GET .../revisions/{revision}/configuration` 可读取固定规则、选择、分支版本与合并零件。

使用已解析配置的工程图提审时，`effectivity.configuration` 必须等于装配配置编码。冻结 ZIP 除了 CAD 文件和原生包，还保存配置基线、解析规则、所选选项、合并记录与固定零件版本。 [达索产品结构的配置规则](https://3dswym.3dexperience.3ds.com/wiki/enovia-user-community/faq-configuration-engineering_LbKd9Fa9RQyODMMh4SFjIw)

### 共用件联合发布

`GET /api/release-groups/impact?part={part}&revision={revision}` 查询当前用户能读取的工程图，按图纸固定的装配修订展开直接零件和多级发布基准引用。每条 `part_trace.links` 包含引用者的零件修订、特征、源零件修订和发布名。`roots` 表示走到该目标的装配零件修订。结果中同时有旧版和新版时，工程图须更新。任何依赖不可读取时跳过相应图纸。

`POST /api/release-groups` 发送 `title`、`command_id`、带目标修订的 `part` 引用和 `members`。每个项目指定一张当前工程图、评审人及可选 `effectivity`。整组须至少包含两个不同的根项目，提交人须在所有参与项目拥有编辑权限。所有直接实例及衍生引用须采用目标修订。提交时固定追踪图，冻结和交付按固定的原生项目包复核。

各项目审核人用现有发布会签按钮投票。`POST /api/release-groups/{id}/freeze` 依项目编号顺序取得项目事务锁，复核每个参与项目的图纸和装配基线、全部审核意见、权限、规则版本及生效冲突，然后在同一事务写入所有冻结记录和交付任务。重复提交及冻结沿用原记录和任务。未冻结的整组可用 `POST /api/release-groups/{id}/withdraw` 撤回，各项目中已驳回的记录保留原审核结果。

`GET /api/projects/{project}/release-groups` 展示用户能读取全部参与项目及共用件的联合记录。单一项目审核人可以查看自己的项目会签。各 ZIP 包分别绑定本项目冻结修订并保存 `approval.group_id` 和提审时的 `part_trace`。全部交付完成后，`GET /api/release-groups/{id}/manifest` 返回联合清单，含共用件修订、冻结时间、各项目图纸、装配、生效范围、文件大小和 SHA-256。下载前复核各条链上零件的访问权限。早期记录按其交付时的字段读取。 [达索工程变更](https://www.3ds.com/products/enovia/configuration-management)

## 装配

`instances` 包含稳定的实例 ID、名称、源引用、毫米平移、度制转角和可选固定状态。旋转按全局 X、Y、Z 顺序应用，再执行平移。同一零件修订可多次插入。每个文档支持 512 个直接实例。嵌套最多八层，累计展开的子装配和零件实例上限共 2048 个。父装配重新构建已绑定的子装配修订，装配互相引用导致循环时返回诊断。

装配可保存 `default_representation`。可选值为 `envelope`、`exact`，省略时工作台对 256 个及以上叶实例自动采用外包络。只在浏览器切换表示时，个人选择记录在该文档的当前修订下。更改「默认打开表示」并保存，接收同一修订或工程包的用户也能读取此选择。

在装配修订入口下，`GET /envelope` 返回各叶实例的路径、局部尺寸、世界中心、旋转四元数，以及总装六个方向的外扩量。`sum_excess_mm3` 是各包围盒体积之和减去装配精确体积，交叠盒会重复计数。`GET /envelope/glb` 实例化同一份立方体网格，`GET /envelope/step` 交付按毫米定位的外包络实体。含管线等布置件的修订额外包含一个覆盖整套装配的边界盒，报告以 `includes_route_bound` 标明。

`POST /occurrence/mesh` 接收 `path`。服务沿路径读取绑定修订的求解位姿，只重建所选叶零件。命中装配加工目标时，返回包含该加工结果的实例几何。`POST /occurrence/advance` 接收 `command_id`、`path`、`part_id`、`from_revision`、`to_revision`。新零件修订和实例绑定必须存在。父链的新修订同时发布，来源分叉规则与重试语义见架构决策。 [深层装配实例的修订与表示](../decisions/0008-assembly-occurrences.md)

`mates` 支持刚体组件之间的局部几何约束。`plane` 指定两个外侧面、法向关系和有符号间距。`coincident` 指定两局部点，`coaxial` 指定两局部轴线，`angle` 指定两局部轴的角度。服务端在刚体旋转和平移上求解，返回实际位置、自由度和冗余约束。冲突返回相关配合 ID。

装配配合的任一侧可填写 `publication`，从实例绑定的零件修订解析同名点、轴或平面。更换实例源修订后复用名称重新求解。源名称消失或类型变化时给出配合与组件，修复可修改引用名称或替换源修订。

装配追加 `POST /{document_id}/preview/mesh` 返回 GLB，交付格式为 STEP、IGES、STL、GLB。BOM 按零件来源和修订汇总，展开子装配的数量。

`POST /{document_id}/preview/drag` 接收装配候选与 `drag`，其中包含目标 `instance` 和请求的世界坐标 `translation`。求解保留全部配合和固定组件，返回经约束投影的候选位姿、实际测量和未达到请求位置的偏差。候选可继续编辑或保存。

`POST /{document_id}/preview/exploded` 接收装配候选与 `explosion`。指定 `axis` 和沿轴的最小 `spacing`，对当前一级实例沿轴排列并返回爆炸视图 GLB。保存修订和普通导出继续使用当前配合求解的装配位姿。

| 保存修订的检查接口 | 输入与结果 |
| --- | --- |
| `POST /{document_id}/revisions/{revision}/proximity` | `first` 和 `second` 指定两实例，返回干涉体积、最小间隙、相交区域中心或最近点 |
| `POST /{document_id}/revisions/{revision}/section` | 指定 `plane`、`offset` 和可选 `component`，返回精确区域面积总和和二维轮廓 |
| `POST /{document_id}/revisions/{revision}/motion` | 指定运动实例和静止实例，给定世界轴、起点、终点与 2–21 个采样位置。支持滑动和绕给定原点转动 |

虚拟关节从保存的求解位姿取样，报告每个位置的间隙、接触或干涉。装配中的其余组件保留已保存的位置。截面按实体区域求和。若组件重叠，参与截面的各实体可能覆盖同一区域。

`GET /{document_id}/revisions/{revision}/occurrences` 返回展开后的零件路径、名称和固定源修订。路径由各级实例标识组成，能够区分同一零件的多次出现。`POST /{document_id}/revisions/{revision}/context-transform` 接收 `source`、`target` 实例路径及对应的 `source_project_id`、`source_revision`、`target_project_id`。利用保存的各级求解位姿将源零件坐标转换为目标零件坐标，可用于上下文建模的发布平面。 [发布几何](model-api.md#发布几何)

### 驱动链与平面四杆

同一装配修订下 `POST .../mechanism` 检查 `first`、`second` 两个组件的一段行程。输入 `drives` 定义被驱动的独立组件、可选的在先父驱动、滑动或转动类型、轴向、原点和起止值。`start` 与 `stop` 对应归一化行程 0 与 1。`knots` 中每个关键点含 `time` 和 `value`，按行程顺序排列，位置单位随关节类型为毫米或度。关键点之间按位置线性插值，支持起止值相同的往返驱动。可另传 `four_bar`，以一个独立转动关节和三个额外支点确定从动连杆及摇杆。初始位姿决定闭合分支，越过死点或全行程无法闭合时拒绝执行。 [达索 DMU 运动规律](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/dmu-kinematics-simulator-2-kin_5TFJgAkXQbuBy3zwMAj1dg)

检查以精确实体距离和重叠为判定，使用运动速度上界排除一段行程中的潜在干涉。达到细分阈值或计算预算后仍可能接近的区间返回 `indeterminate`。有实际重叠时返回证据位姿、体积和定位点。`POST .../mechanism/mesh` 接受 `{mechanism, position}` 输出固定装配修订在该行程位置的 GLB。检查和查看均不会改变保存的装配位姿。

### 通用多闭环

在同一个 `/mechanism` 接口提供 `drives`、`followers` 和 `closures`。两种关节树输入均可指定 `axis_direction` 三维方向覆盖默认的 X/Y/Z。每个从动关节记录组件、可选父组件、滑动或转动、转轴原点和包含零位的 `minimum`、`maximum`。驱动关节在前，从动关节按父子顺序声明，输入以已保存装配位姿作零位。`closures` 用 `first` 和 `second` 关联两组件，`second` 为空时接到基座。每个接头记录参考构型共同 `anchor` 和所需方向，支持球铰、转动、滑动和刚性。

内核用带限位的非线性最小二乘沿参考位形所属分支继续求解。每个从动关节可填写限位内的 `reference`，作为驱动全部为零时该从动关节的分支初值，单位和限位一致。求解结果的首个样本给出实际从动位置。检查闭环位置和转动残差及从动 Jacobian 的秩，超限、欠约束和奇异位形包含发生位置。最多 12 个从动关节和 12 个闭环接头。报告中的 `samples` 给出归一化时间、从动关节角度或毫米位移，以及两个组件实际接触、间隙或干涉。定位位姿使用相同请求和装配修订。

带旋转的通用闭环使用 `interval_closure`。每个分段驱动区间对非线性方程的独立约束做区间 Krawczyk 收缩验证，并检查剩余约束的容差。相邻区段共享已验证的端点根。用区间内的位姿变换和组件边界盒保守估计位移，扣除后得到 `branch_evidence` 的间隙下界。位形奇异、关节越限、闭环残差或间隙边界无法证明时返回 `unresolved` 和 `solver_issues`。 [区间 Krawczyk 路径认证](https://arxiv.org/abs/2402.07053) · [E58D](../quality/product-e2e-requirements.md)

内部驱动关键点均进入 `samples`。各样点同时返回 `closure_error_mm`（毫米）和 `closure_orientation_error`（无量纲方向残差）。装配文档的 `mechanisms` 保存可选的 `{id, name, motion}` 列表，定义与实例位姿使用同一装配修订历史。删除仍被机构定义引用的实例会返回校验错误。装配 Agent 支持 `set_mechanism`、`remove_mechanism`。

### 传动副

`mechanisms[].motion.transmissions` 将一个在先的旋转驱动或齿轮输出连到独立的从动实例。主动与从动以保存的装配位姿作零位，共用同一个父运动坐标系。每级变换都作用于真实组件，干涉检查使用同一运动和速度界。角位移用度、直线位移用毫米。报告 `samples[].joint_values` 与 `joint_units` 给出实测位姿对应的关节值。[齿轮运动关系](https://www.cs.cmu.edu/~rapidproto/mechanisms/chpt7.html)

| 类型 | 输入与运动关系 |
| --- | --- |
| `external_gear`、`internal_gear` | 给定 `driver_teeth`、`follower_teeth`、`module_mm`、从动轴上一点 `origin`。轴距分别为模数乘齿数之和或差的绝对值再除以二。外啮合反转，内啮合同向。转角比绝对值为主动齿数除以从动齿数 |
| `rack` | 给定主动齿数、模数及正行程方向 `positive_direction`。该方向须垂直于输入转轴。每转齿条走过一个分度圆周长 |
| `screw` | 给出有符号每转导程 `lead_mm`。从动件沿输入轴线移动 |

### 拆装轨迹与扫掠体

要让多个组件在同一段内联动，可以向 `service_paths[].steps` 中插入 `{"kind":"coordinated","moves":[{"component":"pin","motion":{"kind":"translate","by":[0,-10,0]}}]}`。旋转动作使用 `kind: rotate`、工程坐标轴心、轴向和度数。段内各动作按相同进度从 0 运行到 1，随后把终位传给下一段。未列入动作的组件停在当前位姿。每段最多八个运动组件，均须列入主运动件或已选检查对象。同一组件在同一段有一个动作。

同步检查按时间成对计算原生实体交集和最近距离。只有当区间中点的间隙超过两组件在该区间内可能发生的相对位移时，才将整个区间判为可通行。求解预算内仍可能接触的区间记作 `indeterminate`。报告 `first_impact` 给出最早已证实干涉的两个实例、段号、归一化进度区间和位置。`unresolved_competitors` 列出可能更早接触的其他组件对。`minimum_gap_mm` 表示已测姿态中的最小距离，`gap_lower_bound_mm` 表示整段检查保证的下界。STEP 交付所有运动件占据空间的并集。 [连续几何验收](../../tests/test_service_timeline.py)

装配修订的 `service_paths[]` 保存 `id`、`name`、运动实例 `moving`、障碍实例 `obstacles` 和顺序执行的 `steps`。平移段 `{kind:"translate",by:[x,y,z]}` 使用毫米，旋转段 `{kind:"rotate",axis:[x,y,z],origin:[x,y,z],degrees:90}` 使用有符号角度。每段从前段终位出发，全部方向和轴心在装配坐标系中给出。引用仍被轨迹使用的实例时，删除操作会指出失效轨迹。

`POST …/revisions/{r}/service-paths/check` 对已保存的装配检查候选路径。保存装配修订时重新计算并写入 `measurements.service_paths[id]`。每段报告运动件整段占据的体积与各障碍的间隙或交叠体积，并列出干涉段。端点都可达的轨迹仍可能中途碰撞。固定修订的 `GET …/revisions/{r}/service-paths/{id}/export/step` 交付扫掠实体，末段改为 `/export/glb` 可查看三维占用区域。

内核按平面、圆柱面、锥面和球面的速度方向分开运动边界，构造解析拉伸或旋转扫掠，再与段首实体合并。完整球体的圆弧轨迹在轨道半径大于球半径时可用管体和两个半球封闭。圆柱侧面和锥侧面支持与各自轴线平行或重合的转轴。未能构造有效闭实体时返回段号与原因，保留上一次已保存的结果。 [OCCT 扫掠算法](https://occt3d.com/dev/doc/overview/html/occt_user_guides__modeling_algos.html)

锥面的平移可沿任意方向。设锥轴单位向量为 `a`，半径随轴向距离的有符号斜率为 `k`，速度为 `v`。通过锥顶、法向为 `v - (1+k²)(a·v)a` 的平面分开向前和向后运动的锥面，实体内孔的法向取反。绕平行轴转动时，用锥顶的瞬时速度计算分割平面。沿锥轴自转时侧面始终切向运动。内锥座的中心通孔在扫掠交付中保留。 [独立截面积和 STEP 回读](../../tests/test_conical_service.py)

### 装配尺寸与公差链

装配文档的 `tolerance_stacks` 可包含 16 条沿装配 X/Y/Z 轴的一维链。每条链记录 `id`、`name`、`axis`、`limits_mm` 和至多 12 条 `terms`。每条尺寸用两个 `ComponentFace`（外侧面或发布平面）、`sign`（-1 或 1）及上下偏差 `lower_mm`、`upper_mm` 定义。尺寸名义值为终点减起点在指定轴的投影，两面须垂直于该轴。尺寸可使用同一实例的两个不同面。

提交和预览使用本修订的精确几何与已求解位姿。逐项把上下偏差加到实际尺寸再乘符号，累加各项最小和最大贡献，得到 `measurements.tolerance_stacks` 中的最坏工况和验收状态。各项公差按独立允许区间计算。验收上下限用于诊断，缺失或方向失配的几何引用会阻止提交并定位尺寸项。装配 Agent 支持 `set_tolerance_stack` 与 `remove_tolerance_stack`。

`axis_direction` 可给定自定义装配投影向量。名义尺寸仍按两张垂直于该方向的精确基准面计算。`angular_sources` 为被引用组件添加一个局部枢轴点、旋转轴和包含零的角度区间，计算所引各基准锚点的投影变化。相同组件的项使用同一个旋转量，先合并系数，再在整个角度区间求极值。多个组件的独立偏差按最坏情况叠加。

### 滑块接触动力与温升

`POST .../revisions/{revision}/contact` 在固定装配修订计算单轴滑块与止挡的响应。两组件以 `instance` 与局部 `side` 选择相对平面。沿滑块外法向计算初始间隙，把滑块面移至止挡平面求得精确面域交叠。缺少面域交叠、相向平面或有效的起始关系会返回诊断。

两件的材料参数包含弹性模量、有效受压深度、集中热容及初温。有效接触刚度为接触面积除以两件的轴向材料柔度之和。输入还包括滑块质量、初始速度、恒定轴力、压缩相关阻尼、导轨正压力与平滑库仑摩擦、分热比例及接触热导。响应按自适应积分给出接触事件、离散反力和位移速度、两件温度与三项守恒残差。压力是反力除以几何交叠面积。CSV 保存输入、装配 ID、修订与全部样点。

这是单自由度轴向与集中热容模型。有限元应力、局部温度场、多向粘滑和网格收敛仍由独立 E59 样件验收。 [SciPy 积分接口](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.solve_ivp.html) · [达索接触与热仿真范围](https://www.3ds.com/fileadmin/PRODUCTS-SERVICES/SIMULIA/RESOURCES/SIMULIA-Abaqus-for-CATIA-V5.pdf)

`thermal_cells` 可在各材料的有效深度方向划分 2 至 24 个等厚单元，并给定 `conductivity_w_m_k`。单元通过给定热导率和接触实测面积交换热量，接触面热阻包含两侧半单元材料热阻，外端绝热。结果包括各单元深度和温度、估算接触面温度及热守恒误差。默认一个单元表示集中热容。 [NIST 有限体积离散](https://pages.nist.gov/fipy/en/master/numerical/discret.html)

装配 Agent 可返回 `inspect` 和 `contact`，通过同一求解器计算已保存装配的响应。`measurements.contact` 保存装配修订、归一化输入和测量摘要。连续对话可用该输入复算并仅更新用户改动的参数。下载 CSV 使用原对话中的修订和输入发起完整计算。

### 端口、管道与线束

`routes` 保存两个实例及发布轴作为端口，支持管道和电缆。管道包含外径、壁厚，电缆包含导线、截面积及端接余量。设定最小弯曲半径，可选择中途点和障碍实例。求解取当前装配实例位姿和零件发布位置，通过圆弧构建可导出的扫掠实体，对障碍计算净距或返回问题位置。显式修订记录随装配保存，布线表包含切长和端口。总装 STEP 保留管线节点。 [CATIA 管道设计](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/3d-piping-flexible-tube-hose-design_sotukY3ITReE8oAB2oSZLw) · [CATIA 线束装配](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-electrical-harness-installation-2-ehi_yhoHvpJrSDqzC-27gBlJHA)

`harness_circuits` 将各段线芯按组件标识和针脚连接。至少两段，每段线芯只能属于一个回路。校验连通性及针脚归属，三段及以上连接到同一针脚形成分支。装配重新定位端口后重新计算每段长度和总切长，线束连接 JSON 包含回路定义、各段及其结果。

在回路设置 `formboard` 可生成制造钉板。用 `root_instance`、`root_pin` 选定原点，用 `branches[].route`、`heading_deg` 设置某条分支相对板上 X 轴的逆时针角度，并可设置 `mirrored` 翻转弯曲方向。每一段保留三维中心线中的真实直段长度、圆弧长度和半径，从公共针脚向外展开；后续接头跟随已放置分支的终点。修改三维接头位姿会重建该修订的钉板。每根导线的切长包含两端余量。

`clearance_mm` 为板上分支外表面间所需净距。对共享针脚，`junction_mm` 指定自该针脚沿各分支允许并束的长度。其余区域按实际二维直线和圆弧检查，间距不足时报告两条路线和板上位置。弯头内侧的圆钉按 `peg_diameter_mm` 贴合线束外圆。校核通过后，`GET /api/projects/{project}/assemblies/{assembly}/revisions/{revision}/harness/{circuit}/formboard.dxf` 发放 1:1 毫米图。DXF 含 LINE、ARC、圆钉、端子和含切长的接线表。回路闭环、多线芯共用同一段的整束排布和连接器外壳的物理尺寸需要独立建模。 [展平原理](../../server/vibecatia/formboard.py) · [线束制造能力对标](../product/catia-v5-native-audit.md)

`schematics` 保存连接示意图、独立线号及逻辑端口规格。每条管路或线芯映射到实体路线，端口引用包含实例和零件发布轴。管路校验接头标准、公称尺寸、外径、弯曲半径和净距。线芯校验接头标准、针脚存在性、线芯走向、截面积和切长。变更实体端口或针脚导致映射失效时，保存错误含受影响线号。已有线束回路继续验证实际分支的连通性。

`GET /api/projects/{project}/assemblies/{id}/revisions/{revision}/schematics/{diagram_id}/export/{format}` 支持 `svg` 或 `json`。SVG 使用连接图布局并标记线号。JSON 含逻辑约束、几何端口坐标、接头规格、线路尺寸和来源修订。下载复核固定零件与装配来源的读取权限。 [达索管路原理图到三维](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/3d-piping-3d-design-from-2d-schematic_0VnXEZwXTgSHKHmmKpIAxA)

### 装配 Agent

`POST /{document_id}/agent/proposals` 接收 `base_revision`、自然语言 `prompt`、可选草稿、选中组件与追问 ID。可提出组件及配合变更，查询两组件的干涉和间隙，或准备指定格式的已保存修订交付。模型提出的命令经原生装配校验和精确几何求解。现有组件和可用源来自调用者有权读取的项目与修订。规划上下文按固定零件修订给出实例对应的实际发布名称、类型和方向。

`GET /{document_id}/agent/proposals` 查询最近方案，附加 `/{proposal_id}` 读取方案、候选及实际测量。`POST /{document_id}/agent/proposals/{proposal_id}/apply` 接收 `command_id`，再次校验基础修订并提交候选。应用的方案 ID 随装配修订保留。交付方案给出对应修订和格式，从该修订的交付接口实际下载。

## 工程图

### 引用零件的三维制造标注

零件工程图的 `annotations` 可保存 `{"kind":"manufacturing_projection","id":"frame1","source_mark":"runout","view":"front","position":[20,140]}`。主视、俯视及右视图支持此定义。图纸按自己固定的零件修订重建三维标注，投影其绑定点，生成引线、符号、数值和基准顺序；PDF 和 DXF 使用同一套矢量几何。`position` 为用户布置标注框的纸面坐标。输出中的 `anchor_mm` 为引线指向的纸面位置，`model_point_mm` 为被引用零件上的实际点。

主动切换源修订后，如果零件上公差的数值或字母已变，预览和保存会读取新值。源标注被删除时，返回失效图纸标注及原三维标注 ID。可在原位置重选来源后保存。旧图纸仍可按原值导出。 [三维制造标注定义](model-api.md#三维制造标注)

图纸设置包括标题、源修订、A4 或 A3 图幅、第一角或第三角投影、自动或固定比例、隐藏线和外形尺寸。视图可选主视、俯视、右视、等轴测、给定 Z 值的水平剖切截面、局部详图及钣金展开。每页的视图限制取决于图幅。`notes` 保存带 ID 和纸面毫米坐标的说明。

局部详图的 `detail_from` 指向已有正投影视图。`detail_center` 和 `detail_size` 使用模型投影坐标及毫米范围，`magnification` 为图纸比例的 1.25 至 10 倍。母视图标注矩形范围与详图 ID，详图截取该范围内的原生边并显示实际比例。钣金展开使用已固定零件修订的 `flat_feature`，保留切割轮廓、孔和带方向的折弯线。 [CATIA Generative Drafting 视图](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-generative-drafting-2-gdr_zMnLy9wbSG6u6Euasa7Phg)

主视、俯视、右视和钣金展开支持分别启用 `center_marks` 与 `hole_callouts`。正投影视图根据参与投影的平面内孔轮廓和可见的原生圆匹配实际孔径，同径孔合计并随源修订重新计算。在装配图打开 `include_bom` 会按展开后的零件来源及修订生成件号、名称、修订与数量表。A4 和 A3 图幅各支持 12 行和 20 行，图纸预览与 PDF/DXF 共用同一份数据。

| `annotations` 类型 | 锚点及表现 |
| --- | --- |
| `dimension` | `measure` 选视图宽、高、圆孔直径、圆孔中心到左界及下界的距离、投影边长或夹角。`hole` 与 `edges` 用模型投影坐标。`tolerance` 按下偏差和上偏差的非负幅值保存，长度单位为毫米，角度单位为度。尺寸由源几何实测 |
| `datum`、`geometric_tolerance`、`roughness` | 使用视图投影边界及选边比例，或指定投影圆孔中心。比例落在分离轮廓之间时，引线附着到横向距离最近的可见轮廓。图纸保存唯一的基准字母，可添加平面度、平行度、垂直度及位置度公差框。粗糙度保存微米制 `ra_um` |
| `balloon` | 绑定装配叶零件的实例 ID 路径，从当前固定修订的明细表读取件号，重算引线和气泡 |

上述标注各有稳定 `id` 和关联 `view`。图纸预览回传 `hole_anchors` 和 `occurrences`，关联圆孔在中心位置相同且结果唯一时随孔径重算。孔位变化或装配实例消失时返回 HTTP 422 和失效标注 ID，恢复时可对同一草稿重新读取锚点并重绑。标注位置采用纸面毫米。PDF 和 DXF 输出相同的矢量图线及标注内容。 [CATIA 交互标注对照](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-interactive-drafting-1-id1_o8zKcIvWRcm7_cIj98_vDQ)

`GET /{document_id}/revisions/{revision}/sheet` 从保存的模型修订返回矢量图纸。选择新的源修订后重新投影，已有说明留在原纸面坐标。DXF 使用毫米及独立图层，直线和完整圆以各自的矢量实体输出，其他曲线按图上误差采样。PDF 用相同图纸坐标生成，Linux 容器使用随镜像安装的中文字体进行嵌入。 [build123d 工程图参考](https://build123d.readthedocs.io/en/latest/tutorials/bracket_drawing.html) · [DXF 实体参考](https://ezdxf.readthedocs.io/en/stable/tasks/add_dxf_entities.html) · [ReportLab 字体](https://docs.reportlab.com/reportlab/userguide/ch3_fonts/)

### 多页、重复剖切和投影尺寸

工程图的根字段仍表示第一页。`additional_pages` 为最多 15 页额外布局，每页独立保存图幅、视图、标注和说明，所有页面共用根 `source`。A4 可容纳四个视图，A3 可容纳八个。剖切和局部详图可重复，视图 ID 在各自页面内唯一。

投影尺寸 `edge_length`、`edge_angle` 使用视图返回的 `edge_anchors`。一条边由两个模型投影坐标确定。长度使用精确投影直线，夹角使用两条无向边的较小夹角。原几何无法唯一解析时，重新选取对应边再提交。PDF 汇集全部页面。DXF 第一页保存在模型空间，其余页进入 `Sheet 2` 起的图纸空间。原生文档包仍保存各页设置、注释和同一个源修订。

### 工程图 Agent

`POST /{document_id}/agent/proposals` 接收 `base_revision`、`prompt`、可选的 `draft` 与 `reply_to`。源目录提供当前身份可读取的零件和本项目装配。方案可修改图幅、比例、投影、源修订、视图、说明及关联标注。视图和标注按标识添加、更新或移除。当前草稿源已明确时，模型可使用实测图纸锚点及钣金特征名。内核试算后才记录候选及其实际测量。

第一页沿用原有变更字段。`append_pages` 添加完整布局，`edit_pages` 按原图纸页码编辑额外页面，`remove_pages` 使用同一基础修订的页码删除。额外页面从第 2 页起，同一份方案中每个原始页码只能指定一次。所有页面共用源修订。已有页面的投影锚点按页码提供，剖切的 `section_height` 表示 XY 水平剖面在模型坐标中的 Z 值。

明确要求在第一页添加或去掉物料明细时，方案的首页 `include_bom` 采用该指令。附页分别使用自己的明细设置。设计对话转交给工程图工作台时，单文档请求保留原始页面指令，多文档任务使用对应图纸的指令。候选仍由内核出图并核对明细与视图。

- 变更候选通过原图纸预览接口出图。`POST /{document_id}/agent/proposals/{proposal_id}/apply` 接收 `command_id`，按基础修订重新计算并提交，修订记录保留方案标识。
- 检查返回视图实际尺寸、已启用的孔径标注统计及明细表。交付返回固定的图纸修订与 PDF 或 DXF 格式。修改和交付同次提出时，确认产生的图纸修订可在方案内下载。
- `GET /{document_id}/agent/proposals` 读取方案历史。对应的带标识 GET 读取完整方案；澄清可以在当前图纸版本引用该方案继续。

## 模架明细表

当工程图绑定含双板模架的零件修订时，可在图页设置 `include_tooling_bom`。PDF 列出该修订输出的独立模架件、数量和校核状态，DXF 将同一张表写入 BOM 图层。查询图页可从 `tooling_bom` 读取件号、来源特征、修订、数量、体积与外形尺寸。修改水路后重新采用源修订会生成新的图页记录。 [模架设置](model-api.md#双板模架顶出与冷却)

## 装配外观场景

装配修订的 `render_scenes` 保存摄像机、背景、平行光、材质表、表面绑定和像素尺寸。摄像机的眼点和瞄准点使用装配毫米坐标，垂直视场角使用度，正交投影使用垂直取景高度。灯向量从模型指向远光源，颜色采用六位十六进制 sRGB。材质包含底色、金属度和粗糙度。绑定可覆盖整个实例，也可用实例局部的语义平面覆盖该实例的默认材质。重复指定同一面或无法重建的面会令该场景校验失败。

`GET /api/projects/{project_id}/assemblies/{assembly_id}/revisions/{revision}/scenes/{scene_id}.png` 根据固定装配和组件修订生成 PNG，项目权限沿用装配规则。Linux 进程使用实际 B-rep 面三角化、装配求解位置、透视或正交投影、近平面裁剪和逐像素深度比较。着色在线性空间组合漫反射与高光，再转换成 sRGB。PNG 文本元数据记录装配 ID、修订、场景 ID。场景使用定向直接光和常量环境光；纹理、物体投射的阴影、环境反射和全局光照属于后续覆盖。 [原生图像回归](../../tests/test_appearance.py) · [达索实时渲染功能范围](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/real-time-rendering-2-rtr_ua9zJx-JQzig60EL7LbqPA)

## 维修可达性和视线

`reach_studies` 保存目标装配实例、该实例局部坐标下的表面操作点、待检查的障碍物，以及每位操作员的肩点、眼点、视向、视场、两段臂长、手臂半径、起始角及关节限位。肩点、眼点和方向使用装配坐标。服务端按装配求解位姿变换目标点，并验证该点位于目标的实际边界。每个人体样件采用用户输入的尺寸。手臂模型用肩部偏航、仰角和肘部屈曲模拟伸手，沿选定的向上或向下肘部姿态解析求解。几何不可达、越过关节限位和途中首次接触分别报告。

从起始角到目标角按归一化时间做关节角线性插值。碰撞检查将两段手臂视作胶囊体，以其中心线至障碍实体的距离减去半径作为间隙，使用各关节角速度和臂长给出的空间速度上界推进。首次接触容差为 0.02 mm。视线使用从眼点通往目标点的有限线段，按实际 B-rep 交点距离确定第一个遮挡物，并检验水平、垂直视场和目标自身遮挡。该样件覆盖单臂和固定躯干的几何校核，全身姿态舒适度、力量及其他动作路径需独立验证。

`GET /api/projects/{project_id}/assemblies/{assembly_id}/revisions/{revision}/reach/{study_id}.json` 下载该修订的输入、目标、各人体姿态、运动接触与目视结果。 [解析位置和独立碰撞校核](../../tests/test_ergonomics.py) · [达索人体姿态分析范围](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/human-posture-analysis-2-hpa_Zef1pXjOT8qTT4uLdkTgXA)

## 企业紧固件目录和安装选型

工程可维护多个带分类的内六角螺钉目录。每个规格有稳定 ID、企业件号、杆径、杆长、头部及六角槽尺寸、螺距、允许的通孔直径区间和啮合长度区间。夹持长度从螺钉座面量到配合螺纹的入口。适配件须同时满足孔径范围及啮合范围，啮合长度等于杆长减去夹持长度。实体采用光杆与六角槽，螺距是原生参数。界面可以实测固定零件修订内的完整内圆柱面并取其轴向孔段跨度。多板夹持时应输入实际叠厚。

在 `/api/projects/{library}/fastener-catalogs` 查看可读目录。向 `/{key}/editions` 提交 `base_edition`、`command_id` 和文档以发布；相同请求可安全重试，过期基线返回 409。在 `/{key}/editions/{edition}/fit` 提交 `bore_mm`、`grip_mm` 和可选分类即可查询匹配规格。向同一路径下的 `parts` 提交安装条件、规格和可写的接收工程，生成固定的原生源修订，并在事务内同时建立工程子零件和几何修订。每个接收工程、目录版次和规格都有确定的零件 ID，重复插入引用同一源。用户可读取已获授权的另一工程的目录，生成的子零件继承接收工程权限。 [选型和事务回归](../../tests/test_enterprise_catalog.py)

装配 BOM 从所引用的源修订读取企业件号、分类、来源目录和版次。主动升级替换所选实例的来源，并保留实例 ID、位置和约束。目录下一版的发布独立于已保存装配。装配对话支持根据孔径和夹持长度选型，或要求升级上轮选中的规格。
