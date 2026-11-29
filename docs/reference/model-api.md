# 建模输入与接口

首个可运行版本使用显式零件模型输入。文档包含参数、按顺序排列的特征和交付输出。特征的 ID 在文档内唯一并用于依赖引用，输出是要展示和导出的实体特征列表。

- `sketch` 支持 XY、XZ、YZ 平面和偏移。可创建矩形、圆和闭合多边形，并从轮廓中减去开口。
- `constrained_sketch` 保存带稳定 ID 的二维点、图元、闭合轮廓及约束。图元包括线段、圆、圆弧、插值样条和构造几何。驱动尺寸可引用带单位的参数，参考尺寸在求解后测量。闭合并通过求解的草图可直接拉伸或旋转。
- `extrude` 和 `revolve` 由前置草图生成实体。拉伸支持 `distance`、关联平行终止面 `up_to` 和拔模角 `taper`。扩展操作与数值约定见下节。
- `holes` 接受孔中心、直径、方向平面和可选深度。省略深度时贯穿被引用实体，显式深度从指定平面向内加工。
- 公制内螺纹在 `holes.thread` 保存 `nominal_diameter`、`pitch`、`depth` 及可选 `left_hand`。三项长度可引用参数。底孔直径和钻深仍由孔特征保存。有效牙长从孔座底量起，内核按实际内圆柱面的交叠面积验证整段支撑。此表示交付底孔的精确 B-rep 及语义螺纹。扩孔消除支撑后，后续成品图相应撤下螺纹标注。
- `fillet` 和 `chamfer` 用 `parallel_to` 选择指定全局方向的边组，或用 `edge_ref` 加工一个已验证的原生边。
- 实体变半径圆角在独立开边上设置 `size`、`end_radius` 及可选的有序 `stations`，如 `[{"at":0.5,"radius":2.25}]`。起点取两端按模型 X、Y、Z 排序后的较小端。内核以归一化沿边位置插值控制半径。方向边组、闭环或自动延伸的相切边链需要先选择独立开边。
- `step_import`、`iges_import` 和 `dxf_import` 用项目内的 `asset_id` 和显示名称 `name` 引用不可变的原始文件。STEP 或 IGES 的实际拓扑决定可用的下游命令。DXF 作为 XY 草图输入。
- 尺寸使用毫米，旋转角使用度。特征字段可直接填写数值，或使用 `{"parameter": "width"}` 引用文档中定义的数值参数。特征引用需要指向排在前面的有效特征。

## STEP 导入实体的特征识别

`GET /api/projects/{id}/revisions/{revision}/recognition/{source}` 对指定修订的 STEP 输出进行只读分析。输入须为单个实体，零件可带整体旋转或平移。识别器选择内环开口总面积最大的平面作为入口，沿该方向查找具有内圆柱壁的孔，以及四边与入口坐标轴平行的矩形盲腔。开口轮廓须在板边以内。单次分析覆盖这一加工方向。

结果包含候选特征 ID、原始尺寸、相交切除对、重建差异体积和完整的候选文档。文档保留原始 STEP 引用，通过封闭轮廓、拉伸和并集补回被识别的区域，再以原生 `holes`、`sketch` 和 `pocket` 依次重建切除。采用前需双向计算布尔差并验证实体数。工作台保存后，源文件、历史输出和可编辑特征可随项目包携带。

对话使用 `recognize_step_cuts`，参数为导入特征 `source` 和可选的 `edits`。每项修改按 `hole_diameter` 或 `pocket_depth` 匹配实测的 `original_mm`，用 `target_mm` 设置新值。匹配数须为一。相交区域的方案带有几何内核生成的确认提示。用户确认后可继续编辑已保存的原生特征。

## 参数、单位和公式

参数可保存兼容的数字、带单位的数值或公式。例如下列参数定义使最终宽度为 70.8 mm。

```json
{
  "stock-width": {"value": 2, "unit": "inch"},
  "width": {"expression": "[stock-width] + 2 * cm"}
}
```

公式接受括号、四则运算和参数引用。参数名含连字符时使用 `[stock-width]`。可用单位为 `mm`、`cm`、`m`、`inch`、`deg`、`rad` 和 `scalar`。加减要求量纲一致，长度和角度分别规范化为毫米和度。无量纲输入沿用特征默认单位。模型重建报告循环、未知参数、除零或量纲不匹配。预览及修订测量包含带单位或公式项目的 `parameter_values`。

## 实体特征

| 特征 | 输入及行为 |
| --- | --- |
| `extrude` | `distance` 和 `up_to` 二选一。`up_to` 引用前序模型的平面，并以平行于草图为条件。`taper` 可用角度量纲的参数 |
| `loft` | 有序且互不相同的 `sections` 引用 2 至 12 个草图，每个草图应构成一个有效闭合区域。可选直纹放样 `ruled` |
| `sweep` | `sketch` 在 `path` 折线路径起点处生成扫掠。路径点使用模型坐标，首点位于草图平面 |
| `boolean` 与 `transform` | 布尔支持合并、切除、相交。变换支持绕全局轴旋转、平移 |
| `mirror` | 通过 `plane`、`offset` 指定镜像平面，`keep_original` 允许结果包含源实体 |
| `rectangular_pattern` 和 `circular_pattern` | 矩形阵列可用两个不同轴。圆周阵列含旋转轴原点和总角度，满周均布时首末位置各留一个间隔。实例数包含源实体，可选择合并相交实体 |
| `shell` | 对单实体的 `opening` 外侧面开口，`thickness` 指定向内壁厚 |
| `pocket` | 以闭合草图对目标实体拉伸切除。显式 `depth` 从草图沿内侧加工，省略深度时贯穿实体 |
| `groove` | 旋转草图生成刀体后切除目标实体，输入轴向、轴原点与角度 |
| `rib` | 用支撑面或基准平面内的两个端点、厚度和高度生成直线加强筋，与原实体连接并合并 |
| `holes` | `seat` 可设 `counterbore` 并给直径、深度，或 `countersink` 并给直径、全夹角。孔口自基准面朝材料侧切入，盲孔深度应大于孔口深度 |
| `draft` | 对 `body` 的 `faces` 列表添加有符号的 `angle`。每个引用要解析到实体的平面。通过 `plane`、`offset` 或 `support` 指定中性平面。保持中性平面处的交线，重建后校验实体 |
| `sheet_metal` | 定宽直条板由有序板段、内半径折弯、板段开孔与避让组成。使用 K 因子或折弯补偿表。折叠实体和展开可进入工程图 |

放样、扫掠与抽壳使用 OpenCASCADE 几何操作。 [build123d Operations](https://build123d.readthedocs.io/en/stable/reference/operations.html) · [OCCT Modeling Algorithms](https://www.occt3d.com/dev/doc/overview/html/occt_user_guides__modeling_algos.html)

### 矩形型材框架

`structural_frame` 以同一零件中已有的平面折线 `skeleton` 为骨架，每条直边生成一支独立空心矩形管。输入截面宽、高、壁厚、材料名，以及垂直于骨架平面的截面高度方向。长度可绑定零件参数。相邻边在公共角平分面斜切，开放端使用直切。折返点、重合点、过短边造成的交叉端切和超过半截面宽高的壁厚会使重建返回诊断。

每个角焊缝以稳定编号、从 0 起计的骨架顶点、焊脚和焊长定义。焊缝沿截面高度方向居中，导出独立实体。`measurements.structural_frames` 按特征编号返回各支件号、中心长、毛坯下料长、两端相对于直切的锯角、实际体积，以及焊缝两端坐标和相邻件号。零件 STEP 保存型材和焊缝实体。修改同一条骨架边上的尺寸后重算这些值。 [图纸下料与焊缝表](project-documents.md#型材下料与焊缝表)

### 钣金展开

`rolled_wall` 建立有厚度的圆弧卷壁。`profile.kind=dimensions` 用内半径 `inner_radius`、带方向的圆心角 `sweep_angle`、局部起始角 `start_angle`、轮廓平面 `plane` 和世界坐标圆心 `center` 定义。`profile.kind=edge` 引用已有圆或圆弧，`source` 可以是含唯一圆弧边的特征编号或完整三维选边引用。`position` 将关联轮廓放在内侧 `inner`、板厚中面 `middle` 或外侧 `outer`。关联源更新后重新计算内外半径。`width` 沿原始圆的轴线量取，`reverse_width` 改变轴向出板方向。

开放轮廓从它的第一条母线展开。整圈用 `seam_angle` 显式指定起缝，单位为度，从轮廓起点沿其走向量取。下料长度为圆心角绝对值的弧度值乘以 `内半径 + K × 板厚`。`unfolded=true` 生成与起缝处相切的平板实体，恢复 `false` 得到成形实体。修改 K 值影响平板长度，成形内外圆柱保持原尺寸。`sheet_metal[特征名].roll` 返回内外与中性层半径、实际起缝外缘母线、展开切向和成形状态。下料 DXF 的 CUT 轮廓附有 `VIBECATIA` 扩展数据，依次保存类型、内半径、中性层半径、圆心角、起缝角、外缘起缝两端和展开切向。 [几何及交换回读](../../tests/test_rolled_wall.py)

`circular_flange` 在现有薄板的整圆外边或整圆孔口生成曲边翻边。精确选边用 `attachment:{kind:"edge",edge}`，板面选择用 `{kind:"face",face,boundary:"inner"|"outer"}`。同一面上若有多条候选圆边须指定具体的边。内弯半径为 `inside_radius`，`angle` 给出角度和方向，`straight_length` 从弯曲切点量至自由端，可以为零。内核从选边侧壁取得该处板厚，负角朝向另一侧。默认在源板等厚时生成等体积毛坯，`unfolded=true` 可将该平板作为实体输出。若源板远处有台阶或等体积毛坯没有可行的正孔径，设置 `omit_stock_estimate=true` 可交付成形件，此时可下载 STEP。已有毛坯的 `sheet_metal[特征名].circular_flange` 返回毛坯圆边半径、净面积、自由边中面半径和周长变化比例。 [圆周翻边的下料假设](../decisions/0026-circular-flange-stock.md)

`conical_hopper` 生成法向等厚的圆锥台形料斗。尺寸定义用 `profile.kind=dimensions`、起始与终止内半径 `start_radius`、`end_radius`、轴向高度 `height`、起点圆心 `center` 与平面 `plane`。也可用 `profile.kind=rims` 和 `start`、`end` 分别引用两个共轴整圆，各自接受含唯一圆边的特征编号或完整三维选边引用。高度取两圆心距离，轴向取起端指向终端，首圆的几何起点定义零度母线。角度、起缝、K 因子、折回和修订级文件的用法与卷壁相同。板端沿法向切齐，内外圆口存在轴向错位。 `sheet_metal[特征名].hopper` 给出两端中性层半径、母线长、展开圆环扇形角、扇形内外半径、净面积和实际起边。`outline_bulges` 与 `outline` 的顶点一一对应，零值表示直边。 [料斗模型约定](../decisions/0025-conical-hopper-patterns.md)

`rolled_wall.windows` 为矩形贯穿窗口数组。每项提供唯一 `id`、相对原始轮廓起点的 `start_angle`、沿轮廓方向的正角宽 `sweep_angle`、沿板宽方向的 `axial_start` 与 `axial_end`。各尺寸可以引用参数。整圈允许负起始角或跨越 360°，开放圆弧的整个窗口须落在其范围内。窗口可触及板边。两个窗口须有间距，毛坯须保持为一个连通面。改起缝时窗口材料坐标保持原值。`roll.windows` 返回求值后的窗口，`roll.blank_area_mm2` 返回毛坯净面积。顶层 `outline` 返回有缺口的外边界，`inner_contours` 返回完整内孔。工程图与 DXF 使用同一组闭合边界。

`recognized_sheet` 引用 STEP 导入的单实体，适用于等宽、等厚、由平行圆柱折弯连接直壁的输入。在端截面配对内外壁及同心圆弧，重建后将成品与导入实体做双向布尔差。识别报告 `recognized_sheets` 提供板厚、宽度、各直壁切点间长度、折弯角与内半径、局部基准及体积差。几何偏差、额外截面和板厚变化会触发带坐标的诊断。源 STEP 保留在零件历史中。

`open_bends` 用折弯前的壁号指定展开区，例如 `["wall1"]`。打开一个折弯时以中性层展开长度连接上下游壁，其余折弯保持原半径和转角。`holes` 中的板段、沿段及横向位置在打开和折回时保持关联。清空展开列表后得到折回的加工件。整张展开 DXF 和局部打开的三维表示可在同一零件修订上读取。

板段 `length` 取折弯切点之间的直段长度。`bend` 保存内半径 `radius` 和带符号的 `angle`，末段结束后无折弯。圆孔以 `panel`、沿板段距离和横向距离定位。圆孔必须完全落在直段内。

展开折弯余量为内半径加 `K × 板厚`，再乘以折弯角绝对值的弧度值。配置 `allowance_table` 后，每道弯折必须唯一匹配一条板厚 `thickness`、内半径 `radius` 和绝对 `angle` 相同的工艺记录。展开采用记录给定的 `allowance` 毫米值，找不到或匹配多条时返回折弯标识。 [折弯余量公式](https://help.autodesk.com/cloudhelp/2014/ENU/Inventor/files/GUID-2B82E54A-2A8A-4F99-8647-55405D373747.htm)

`cuts` 支持矩形开口 `rectangle` 和长圆孔 `slot`。`panel` 指定所在直板段，`along`、`across` 为中心，`length`、`width` 为总长和宽，`direction` 控制顺板段或横向。`corner_relief` 在首板起点或末板终点的近侧、远侧切除矩形外角。`bend_relief` 选择折弯所在板段、横向侧边及深度，用 `before`、`after` 指定进入两侧直板段的距离。切口必须互不接触且保留连通折叠实体。展开和折叠从同一输入生成，折弯中线在避让处缩短。

`GET /api/projects/{id}/revisions/{revision}/sheet-metal/{feature_id}/flat.dxf` 输出该修订的切割轮廓、圆孔、精确的长圆孔弧段和带方向的折弯中线。DXF 使用毫米，图层为 `CUT`、`BEND_UP` 和 `BEND_DOWN`。

`sheet_tray` 由矩形基板和各边独立的 `flanges` 组成，每边设置直段、折弯角度、内弯半径和两端角部避让，展开使用 K 因子或工艺表。邻边有实体重叠时拒绝生成。`corner_joints` 为两条相邻法兰指定同一基板角和双端最小退让，记录折叠后实际间隙及测距点。`minimum_clearance` 用于报告验收状态。

`process` 给出弹性模量、屈服强度、轧制方向和顺横向应变限值。每条折弯以中面纯弯的矩形截面及弹性理想塑性假设估算外纤维应变和卸载回弹。温度、应变硬化、模具摩擦和拉伸成形由更完整的材料模型验证。诊断记录板材与几何，展开 DXF 的 `GRAIN` 图层画出轧制方向，`CUT` 轮廓的 `VIBECATIA` XDATA 携带板材与工艺参数。 [纯弯回弹研究](https://doi.org/10.1007/s00419-026-03071-y)

`sheet_emboss` 在该基板上指定中心、`radius` 和正负高度。可选 `radius_y` 将成形轮廓变为独立 X/Y 半轴的椭圆。椭圆用原生成形截面的仿射 B-rep 变换生成，过渡区包含法向测厚的采样范围和最薄样点。展开保留毛坯轮廓，圆或椭圆成形标记写入 `FORM_UP` 或 `FORM_DOWN`。采样厚度来自成品几何，材料塑性流动与应变分布需另外求解。 [OCCT 仿射形体变换](https://occt3d.com/dev/doc/refman/html/class_b_rep_builder_a_p_i___g_transform.html)

## 修订与工件

浏览器通过 Bearer 令牌取得身份。项目与修订接口按身份限制读写。OpenAPI 可从服务的 `/docs` 查看。

| 接口 | 行为 |
| --- | --- |
| `POST /api/projects` | 用名称创建空项目，开始于修订 0 |
| `GET /api/projects` | 列出身份拥有的项目 |
| `POST /api/projects/{id}/preview` | 根据 `base_revision` 和 `document` 计算候选尺寸、实体数和体积 |
| `POST /api/projects/{id}/preview/mesh` | 计算候选的 GLB 数据 |
| `POST /api/projects/{id}/sketch/solve` | 传入 `base_revision`、约束草图 `feature` 和 `parameters`，返回局部解和诊断 |
| `POST /api/projects/{id}/sketch/edit` | 在同一输入上附加 `operation`。在临时草稿中拖动、修剪、偏移、镜像、投影或重绑，并返回草图和重求解结果 |
| `POST /api/projects/{id}/revisions` | 在候选输入上增加 UUID `command_id`。几何验证及修订比对通过后保存 |
| `GET /api/projects/{id}/revisions/{revision}` | 读取指定修订的文档与测量 |
| `POST /api/projects/{id}/revisions/{revision}/selection/face` | 用毫米坐标 `point` 和方向 `normal` 匹配原生平面，返回引用和高亮网格。传入 `include_curved: true` 可命中曲面，返回所属特征、曲面类型、精确投影点、法向、面积及该面的高亮网格 |
| `POST /api/projects/{id}/revisions/{revision}/selection/edge` | 用毫米坐标 `point` 和 `tolerance` 匹配原生边，返回引用和高亮线 |
| `POST /api/projects/{id}/revisions/{revision}/selection/vertex` | 用毫米坐标 `point` 和 `tolerance` 匹配原生顶点，返回输出名和世界坐标 |
| `POST /api/projects/{id}/revisions/{revision}/section` | 用 `plane`、`offset` 及可选 `component`（特征 ID）计算精确截面积和二维轮廓 |
| `POST /api/projects/{id}/revisions/{revision}/difference` | 用 `reference_revision` 比较同项目实体，返回新增与移除的体积、数量和边界 |
| `POST /api/projects/{id}/revisions/{revision}/difference/mesh` | 返回与同一差异输入对应的彩色 GLB 几何 |
| `POST /api/projects/{id}/revisions/{revision}/restore` | 以指定修订的文档创建新修订，请求包含基础修订和命令 ID |
| `POST /api/projects/{id}/history/undo`、`POST /api/projects/{id}/history/redo` | 请求包含基础修订和命令 ID。按当前撤销或重做链追加修订 |
| `GET /api/projects/{id}/revisions/{revision}/export/{format}` | 针对该修订实时导出 STEP、IGES、STL 或 GLB |

预览只计算候选。提交时重新校验基础修订，在一个事务中保存文档、测量和新的当前修订。同一项目下重复发送相同的命令 ID 和输入时返回原修订。版本冲突返回 HTTP 409，几何失败返回 HTTP 422 和对应特征。

原生零件包含可选 `suppressed` 列表，保存被抑制的特征 ID。抑制打孔、倒角等修改体特征时，沿该特征的引用流传递原始基体。其他被抑制特征若仍被活动特征依赖，重建明确指出失效依赖。存在多个别名引用同一个原始体时只输出一次。特征重排在同一依赖约束下先验证候选。Agent 可用 `set_suppression` 修改状态。

修订返回 `undo_revision`、`redo_revision` 和可选的导航动作。撤销与重做在 PostgreSQL 追加对应几何快照，保留历史。重新保存新的修改后，从该版本建立新的撤销链并清空重做入口。

约束求解返回局部点坐标、自由度、轮廓状态、冗余及冲突约束 ID。自由度以解处的雅可比矩阵秩计算。求解保留带稳定 ID 的原始点和约束，重建时重新计算尺寸。开放轮廓可以求解，闭合且有效的轮廓可以构建精确实体。 [SciPy 非线性最小二乘](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html)

草图可在 `entities` 中混合线段、圆、圆弧与样条。圆弧引用圆心、两端点和转向，两端共圆由求解器校验。已有 `outline` 可与曲线组合为多轮廓。标记为 `construction` 的参考线或曲线参与约束与显示。求解支持固定点、水平、垂直、重合、距离、平行、垂直线段、等长、夹角、同心、等半径、相切、点在对象上、关于线段对称、半径及直径。`reference: true` 只计算实际尺寸值，结果在 `reference_dimensions` 中返回。

草图 `trim` 用另一图元的精确交点修剪直线或圆弧，保留 `keep` 指定端及原图元标识。多交点时可添加 `near`。直接引用目标的驱动约束需要先处理。`offset` 可对直线、圆、圆弧或闭合边链生成副本，空 `entities` 使用已有多边形 `outline`。单线正向取起点到终点的左侧，圆类正值增大半径，闭合边链正值向外。`mirror` 对所选图元沿另一条直线生成镜像，包括样条的控制点。

`project` 使用拾取的原生边 `reference`，在当前草图面中投影直线及与草图平面平行的圆和圆弧。可选 `construction`，引用源必须在草图之前。已存在的 `projections` 保存投影图元 `entity` 与原边引用，每次重建把投影点或半径纳入求解，保持人工约束引用的图元与点标识。重绑时把已有图元 ID 和新原边一起传入，返回的草稿同时保存新源的点坐标和原生曲线参数。斜圆边或垂直直边会返回诊断。

关联草图的即时求解和编辑支持发送当前零件草稿 `context`，从中重建草图之前的特征。省略时读取对应保存修订作为上游。偏移、镜像和修剪保存结果图元，关联投影保存图元及源引用。所有草图修改继续经普通零件预览和修订接口提交。

`drag_point` 接收草图 `point` 标识和目标二维 `position`，在现有驱动约束下求解实际位置。返回草稿以已求解坐标作为下次重建的初值，约束清单随草稿保留。投影驱动的点需要先断开源关联。轮廓未闭合时，求解结果中的 `open_points` 指出检测到的端点。

草图、拉伸终止和打孔均可引用原生平面。常用外侧面用 `source` 与 `side` 定位，按实体外包络追踪。其他平面用源特征和精确单位法向 `normal` 定位。有多个同向面时，附加有符号世界坐标距离 `plane_distance`。拾取同一输出中的共面分离区域时还保存拾取点 `region_point`，重建时校验该点所属的面。重建得到零个或多个候选时返回诊断。`offset` 沿平面外法向，盲孔沿内法向加工。

选边返回三种引用之一。两邻接平面交边用 `adjacent`，单一平面上的完整圆边用 `rim` 的 `plane` 和圆心 `center`，其余边用 `samples`。圆边以同一支撑面上的投影圆心匹配，因此可随孔径和支撑面法向偏移重建。圆心移动或出现多个同心结果时，系统校验失败并提示重新选边。

三种选取接口都可提供当前修订的稳定输出 `source`。视口从 GLB 的节点标识传入该值，重叠实体可据此定位到实际可见输出。服务端仍以原生几何校验坐标、方向或容差。

### 精确测量

`curvature_comb` 用精确边引用返回二阶微分得到的最大采样曲率 `per_mm` 和 33 个点的曲率。`segments` 提供当前边及用 `plot_scale_mm2` 放大的梳线，可在模型检查中定位。

`POST /api/projects/{id}/revisions/{revision}/measure` 在固定修订上接收 `kind` 和选中的几何。`first`、可选 `second` 是 `face`、`edge` 或 `vertex`。前两种使用原生 `reference`，顶点使用 `source` 和世界毫米 `coordinates`，可从 `/selection/vertex` 读取。测量返回 `value`、`unit` 和可在视口显示的 `segments`。

`distance` 返回两个实际几何对象的最短距离及最近点。`angle` 返回直线与平面或两同类型对象的较小夹角。`length`、`radius`、`diameter`、`area` 分别测量边长、圆弧半径、直径和平面面积。`hole_clearance` 接收同一实体的平面与完整圆孔边，测量孔边到所在面外轮廓的最短距离。`thickness` 另需平面内部的世界坐标 `witness`，沿内法向寻找首次离开材料的位置，可测开口薄壁件。 [Open CASCADE 射线与形状求交](https://dev.opencascade.org/doc/refman/html/class_int_curves_face___shape_intersector.html)

单边圆角和倒角可引用两侧精确平面，重建时取两邻面的共同边。其他可唯一定位的边用源模型中的若干精确采样点绑定。采样引用匹配经过全部采样点的唯一边，几何变化后可重新拾取。

## 发布几何

零件的 `publications` 是名称到几何定义的映射。平面引用可选中的原生面，轴线有起点和方向，点有毫米坐标。点与轴线起点可引用项目参数。重建在 `measurements.publications` 返回各名称的解析坐标和方向，失效面可定位到发布名称。装配可用名称绑定已保存零件修订中的几何。 [装配引用](project-documents.md#装配)

`circular_edge` 可发布完整平面圆边的 `point` 或 `axis`。`reference` 使用拾取的 `rim` 引用，圆心和所在平面法向由重建后的几何确定。孔径或所在面沿法向变化时可重新解析。圆心匹配失败或出现歧义时定位到发布名称，重新选择原生圆边。

`holes.centers` 允许原有二维坐标数组，也允许 `{id, point}` 为具体孔位分配稳定标识。`feature_hole` 以 `source` 指向孔特征，以 `center` 指向这个标识。`component` 可输出加工平面内的孔中心或带法向的轴。修改该孔位驱动参数或调整同组孔的顺序后按标识解析。删除所引用孔位返回发布诊断。

外部发布点与轴可分别写入 `datum_point.link` 和 `datum_axis.link`，对应 `kind` 为 `point_publication` 和 `axis_publication`。`project_id`、`revision`、`publication` 固定源项目修订与命名几何，`translation` 和 `rotation` 在目标零件坐标系中放置该基准。服务端从固定源修订回读并填充 `frame`。支持检查源修订、重绑、断开、包迁移以及下游影响。链接基准可被后续特征当作本地基准使用。

### 原生基准

`datum_point` 使用带单位或参数的 `position`。`datum_axis` 通过 `start`、`end` 建立轴，两端分别引用位置或已有基准点。`datum_plane` 可从全局平面、已有支撑平面或 `through` 三点构造，可沿法向 `offset` 并绕局部 `about` 轴倾斜 `tilt`。`coordinate_system` 使用原点、X 方向和 Z 方向构造正交坐标系。

基准依赖先于使用它的特征重建。草图、孔、加强筋、镜像、拔模和拉伸终止面可选 `kind: datum_plane`。旋转、圆周阵列及按轴构造的 GSD 曲面可选 `kind: datum_axis`。两类引用均通过 `source` 指向基准特征，引用坐标系时用 `plane` 或 `axis` 选择分量。`measurements.datums` 返回坐标与单位方向。`publications` 中的 `kind: datum` 可发布已有基准，坐标系可指定 `component` 分量。

`datum_plane.origin` 可设置三维坐标或引用先前基准点。用可选 `support` 确定平面方向，采用原点后按局部方向应用偏移和倾角。这样，关联点移动会驱动以该平面定位的草图和孔。通过三个点创建的平面使用三点确定的坐标系。

草图、约束草图、孔和直线加强筋的 `support` 也可使用跨零件发布平面。字段为 `kind: publication`、源 `project_id`、`revision` 和 `publication` 名称。可选 `rotation` 为绕 X、Y、Z 的外旋角度，可选 `translation` 为三轴毫米平移。该变换将源坐标系映射到当前零件的坐标系。特征 `offset` 在变换后沿平面法向应用。

约束草图的 `slot` 图元由两端圆心和 `radius` 定义，生成两条直线与两个相切半圆。`ellipse` 图元用中心和长轴端点确定方向及长半轴，`minor_radius` 给出短半轴初值。约束 `semi_major` 和 `semi_minor` 驱动两个半轴，`axis_angle` 驱动轴相对草图 X 正向的有符号角度。`coordinate_x`、`coordinate_y` 可单独驱动某点的位置。长度和角度驱动可引用相应量纲的工程参数。

草图编辑操作 `auto_dimension` 接收选中的图元 ID 数组 `entities`。服务端在原求解位置计算已有约束的雅可比矩阵，优先补齐选区的形状尺寸、方向和定位，仅加入能消除独立自由度的约束。关联投影提供的位置关系参与计算。返回值为添加驱动后的草图和求解报告，适用常规编辑、撤销和修订流程。

预览与提交从当前身份可访问的源修订验证发布类型及循环依赖。服务端生成 `frame`，包含毫米原点与两个单位向量，随修订保存并用于复现。将草稿的源修订改为目标版本会重新解析。移除关联并保持基准可将已保存的支撑面转为 `kind: fixed_plane`，沿用同一坐标系和变换。

| 关联接口 | 结果 |
| --- | --- |
| `POST /api/projects/{id}/links/status` | 接收 `base_revision` 与 `document`。逐个检查固定的源修订和最新修订，返回可更新、需重绑、已固定或缺失 |
| `GET /api/projects/{id}/links/impact` | 按固定的修订引用链查找活跃的下游零件、装配和工程图，返回使用位置、采用的直接源修订与依赖深度 |

源模型改动后，已保存的下游修订可继续复现。采用新源、重绑和断开均属于草稿操作，由预览和提交确认。 [固定源修订](../decisions/0004-versioned-document-sources.md)

## 配置族、设计检查与材料

### 悬臂支架设计试验

零件的 `experiments[]` 保存试验 ID、名称、规则版次、一个或多个参数的离散水平、参与试验的配置及悬臂校核条件。未列出配置时从基础参数起算。每个组合先应用配置，再覆盖因素，重解公式并独立重建几何。水平可带工程单位或公式。一个零件修订最多计算 32 个组合。配置、材料或阈值改变后，保存新修订会产生新的试验表。 [全因子设计的组合定义](https://itl.nist.gov/div898/handbook/pri/section3/pri333.htm)

示例为 `cantilever: {"span_axis":"Z","load_axis":"Y","end_force_n":30,"allowable_mpa":40}`，可另指定 `deflection_limit_mm`。需单个连通等截面实体，沿全局坐标轴布置，一端固支，另一端受横向集中力，载荷沿截面主轴。最大应力采用 `F L c / I`，挠度采用 `F L³ / (3 E I)`。截面面积、惯性矩、材料密度和几何体积来自每个组合重建的模型。服务端将中截面拉回全长，按双向体积差识别局部变截面，孔洞会反映在截面惯性矩中。应力集中、接触载荷和屈曲需另作分析。 [悬臂挠度关系](https://ocw.mit.edu/courses/2-002-mechanics-and-materials-ii-spring-2004/bc25a56b5a91ad29ca5c7419616686f7_lec2.pdf)

`measurements.experiments[id]` 随修订保存每次的配置、各因素取值、质量、应力、可用时的挠度、结果及原因。规则指纹涵盖公式方法对应的版次标识、用户阈值、零件检查和材料。同质量取试验顺序中的首个可行项。如果全部失败，`winner` 为空。几何重建失败或超出梁假设的组合保留诊断，便于区别于应力或挠度超限。读取 `POST /api/projects/{project_id}/revisions/{revision}/experiments/{id}/winner` 可取得已测最优组合的配置草稿。以原修订为基础保存后生效，已有同名配置、各试验配置和历史数据保持可读取。

### 参数配置与规则

`parameters` 保存基础参数。`configurations` 将配置标识映射到待覆盖的参数和值，值格式与基础参数一致。通过 `active_configuration` 选择配置，省略时使用基础值。覆盖后重新求解公式并驱动全部特征及发布几何。每个配置使用已有参数，表达式依赖必须可解，解析后的量纲需与基础一致。

`design_checks` 的每一项包括 `id`、`left`、`relation`、`right` 和 `severity`。两侧使用参数公式语法，比较关系支持 `lt`、`le`、`eq`、`ge` 和 `gt`。失败的 `warning` 随实测值返回，`error` 会中止几何候选并返回规则 ID。`material` 保存材料名称和 `density_kg_m3`，可同时指定 `young_modulus_mpa` 和 `poisson_ratio`。实体体积中心与均匀材料质量由精确几何计算，多实体按各自的实体体积累计。线弹性静力工作台可采用指定修订的材料输入。

零件 Agent 可用 `set_configuration` 选择已有配置、`set_design_check` 增删检查项与 `set_material` 更新明确给定的材料。普通 `set_parameter` 编辑当前配置，`scope: base` 指向基础定义。

## 特征模板

零件的 `templates` 以标识保存模板名称、选定输出特征、命名参数接口及命名平面接口。服务端收录输出使用的原生特征历史，引用完整保留。模板平面可绑定到目标零件的面、固定坐标面或另一零件的发布平面。参数接口可采用模板值、给定数值或目标参数引用。

`POST /api/projects/{id}/templates/instantiate` 接收 `base_revision`、`draft`、`template_project_id`、`template_revision`、`template`、`prefix` 及可选的 `parameters`、`planes` 绑定。响应包含经校验的零件候选及实测结果。每个实例的特征、公式和参数有独立前缀，依赖同一个目标参数的实例可由该参数共同驱动。候选通过普通修订接口保存，模板源留在自己的修订历史中。

### 标准件

`GET /api/catalog/standard-parts` 返回名录和可选尺寸。`POST /api/catalog/standard-parts` 提交 `family`、毫米制公称 `size`，内六角圆柱头螺钉另需 `length`。系统创建具有参数、特征树和发布几何的独立零件项目。相同身份和规格重复请求返回同一项目，装配可以直接插入名录初始修订。平垫圈采用 ISO 7089 的圆孔、外径和板厚，螺钉采用 ISO 4762 的杆、头部与六角孔尺寸。螺杆按公称直径建模，螺距作为参数保存。 [ISO 7089 尺寸](https://marketplacemedia.witglobal.net/source/marketplace/stmedia/wuerth/documents/documents/std.lang.all/29208934.pdf) · [螺钉规格](https://assets.wurth.ca/wca/master-catalogue/en/FASTENERS.pdf) · [六角孔尺寸](https://fullerfasteners.com/tech/iso-4762-12474-specifications-hex-socket-cap-screws/)

## 中性格式源文件

`POST /api/projects/{id}/assets/{format}?filename=...` 接收原始字节，格式为 `step`、`iges`、`dxf` 或 `xyz`。支持 `.stp`、`.step`、`.igs`、`.iges`、`.dxf`、`.xyz`，每个文件上限 25 MiB。独立几何进程有 45 秒完成检查，验证通过后将原始字节存入 S3。返回源文件 `id`、`name` 和精确测量。同项目、同格式重复上传相同字节时返回同一个源文件 ID。上传和保存模型修订分别完成。

`GET /api/projects/{id}/assets/{asset_id}/file` 提供原始文件及 `X-Content-SHA256` 响应头。重建、恢复、Agent 方案与导出先在当前项目解析源文件 ID，再逐字节核对 SHA-256。STEP 或 IGES 可提供实体、曲面与线框，可在导入几何上继续添加原生特征。结构化 STEP 装配使用独立入口。 [STEP 装配交换](project-package.md#step-装配交换) · [OCCT IGES 读取接口](https://occt3d.com/dev/doc/refman/html/class_i_g_e_s_control___reader.html)

DXF 从模型空间读取位于 Z = 0 的直线、圆、圆弧和二维多段线，使用 `$INSUNITS` 换算为毫米。未声明单位时按毫米处理。闭合外轮廓和内孔作为草图输入，源平面与圆弧精度保留。注释图元跳过，开口、交叉轮廓和不支持的几何图元会说明原因。上限为 4,096 条边和 128 个闭合轮廓。 [ezdxf 单位说明](https://ezdxf.readthedocs.io/en/stable/concepts/units.html)

### 扫描配准和圆柱拟合

自由曲面拟合还会使用距边界不超过该轴区间跨度 5% 的测点来约束边界多项式。`scan_patches[id].scans[].border_support` 是每站实际使用的区间外点数。交付边界及独立检测仍取指定的矩形。

`xyz_import` 读取 UTF-8 文本，每个有效行是三个以空白分隔的有限毫米坐标。支持空行和 `#` 注释。每片至多十万点。原始测点通过 GLB 的 POINTS 图元显示。源资产和初始修订可单独打开。 [glTF 几何图元](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)

`scan_freeform` 在所选投影平面的矩形区域内拟合一张双三次 B 样条曲面。每个投影位置对应一个高度。字段 `plane` 可选 XY、XZ 或 YZ，`u_range`、`v_range` 用毫米表示两个轴的递增范围，`control_counts` 两个方向各支持 4 至 12 个控制点。测站均引用本零件的 XYZ 特征。用 1–12 个 `scans` 拟合，另用 1–4 个 `check_scans` 独立检测，各测站支持位姿或标志点配准。对同一组坐标改名、重排后再次导入会触发重复测站诊断。

拟合使用至多 8000 个有效样点并保留最靠近四角的边界点。球形排除区只作用于拟合测站。区间超出拟合测点凸包、控制网秩不足或检测区内测点不足时，重建会报告原因。报告 `measurements.scan_patches[id]` 的 `fit_rms_height_mm` 是拟合高度残差，`maximum_mm` 和 `rms_mm` 是独立检测样点至有界原生曲面的最短距离。最多取 2048 个检测点，按测站均分上限，报告逐站列出实际检测点数和区间外点数。`worst` 保留原测站的有效点序号及工程坐标，其误差符号以所选高度轴为准。超差的结果可以保存、定位、改型，并可导出 B 样条 STEP。

`scan_cylinder.scans` 引用同一零件内 1 至 16 个不同的 `xyz_import` 特征。每个测站用三轴固定坐标转角 `rotation`（先 X、Y、Z，度）和平移 `translation`（工程坐标，mm），或给出 3 至 32 对非共线的 `landmarks[{local,reference}]`。刚体配准后最大标志点偏差须在 `tolerance_mm` 内。球形 `exclusions[{center,radius}]` 的坐标系为工程坐标。可用 `neighbor_radius_mm` 清理指定半径内少于两个其他拟合用候选点的测点。

输出为按实际观测角度和轴向范围裁剪的解析圆柱面，支持 STEP。每片按原始有效点顺序将第 1、6、11……点留作核验。报告 `measurements.scan_surfaces[id]` 含半径、轴向、轴上一点、角域、轴向范围、配准误差及每片清理数量。`rms_mm` 和 `maximum_mm` 使用保留的独立核验点，`raw_maximum_mm` 包含清理前全部核验点。`worst` 最多给出八个测点的源特征、从 1 起的有效点序号、工程坐标和有符号径向误差。最大偏差超出容差的结果可保存以供复查。 [扫描核验决策](../decisions/0009-scan-validation.md) · [OCCT 有界曲面](https://occt3d.com/dev/doc/refman/html/class_b_rep_builder_a_p_i___make_face.html)

## 线框与曲面

| 命令 | 输入与结果 |
| --- | --- |
| `curve` | 空间点列构成折线或插值样条，可闭合 |
| `curve_projection`、`surface_intersection`、`curve_extend` | 定向将曲线投到带面的目标，求两个带面对象的交线，或按选中端点的切向延伸开放曲线 |
| `surface_extrude`、`surface_revolve`、`surface_loft`、`surface_sweep` | 由连通线框构造曲面。可指定拉伸轴、旋转轴、截面或导向路径 |
| `surface_fill`、`surface_join` | 从闭合线框填面，或缝合边界相连的曲面 |
| `surface_trim`、`surface_offset`、`surface_thicken` | 使用平面分割并选择保留侧，或以 `tool` 曲面切开并用 `witness` 模型坐标定位保留区域。另支持按法向偏置和将连通曲面壳加厚为实体 |
| `surface_extend` | 选择规则 UV 单面的一侧及延伸距离。适用于解析平面、圆柱、圆锥、球面、环面，以及延伸方向非周期的 Bézier 和 B 样条曲面。距离按该边参数中点换算。样条延拓保持源段及边界切向，超出可靠区间、周期闭合、奇点及不规则边界会返回诊断 |

独立线框输出测量 `curve_length`，开放曲面输出测量 `surface_area`。GLB 支持线条和三角面共存。IGES 使用毫米并保留几何根，STL 需要三角化的面。 [OCCT IGES 写入接口](https://occt3d.com/dev/doc/refman/html/class_i_g_e_s_control___writer.html)

从浏览器创建、驱动重建、处理无效输入和交换回读的用例见 [曲线和曲面验收](../quality/product-e2e-requirements.md#曲线和曲面验收覆盖)。

### 对称细分控制笼

`subdivision_cage` 从规则四边形环形笼生成可直接交付 STEP 的闭合实体。沿 X 从小到大给出 2 至 16 个 `stations[{x,half_profile}]`。每个半截面按相同顺序提供 3 至 13 个 `[y,z]` 点，从 Y=0 的顶点经正 Y 侧回到底点。对称面为 Y=0。端面保留给定的截面位置。

`crease_columns` 按从零起的半截面列号，在该列及其镜像生成纵向硬折痕。`refinements[{span,column,displacement}]` 指定相邻截面之间的一个半笼格和工程坐标系中的中心位移，单位为 mm。原格及镜像格各分成四片。位移为零时加密前后表面重合。移动新中心时，其相邻切向控制点一同移动，格子外边保持原边界和切平面。规则光滑区用均匀三次 B 样条的 Bézier 分片表示。缝合侧面及两端后，检查流形、闭壳与正体积。 [Pixar 规则细分片说明](https://github.com/PixarAnimationStudios/OpenSubdiv/blob/dev/documentation/bfr_overview.rst)

`measurements.subdivision_cages[id]` 给出控制点数、基础格数、实际加密格数、侧面片数、折痕边数、镜像位置间距、光滑接缝法向角、折痕两侧法向角范围及三维笼线。`symmetry_gap_mm` 和角度报告均来自实际曲面上的采样。当前输入拓扑为连续环形规则笼，支持整列硬折痕和一层成对局部加密。带分支的任意网格、独立短折痕和多级半锐度需要另外实现。

### 桥接、修复和造型

| 特征 | 输入和输出 |
| --- | --- |
| `surface_join` | `surfaces` 引用上游片体。`tolerance` 是毫米缝合容差。旧文档省略时为 0.000001 mm，新建界面默认 0.001 mm。可用 `angle_tolerance` 在提交前检查接合边切向。不能形成一个有效连接壳时返回几何位置与候选边折线 |
| `surface_heal` | 输入 `fixed`、`moving` 及 `maximum_displacement`。对相同形状的接缝允许平移一张面，对简单平面直边允许在原平面内调整两个端点。提供 `rigid_reference` 可再约束一组固定边与移动边。两条移动边属于同一张面，固定边可来自不同支撑面。求解同一个刚性旋转和平移，检查两组实际边的弧长对应点，使用包围盒的角点计算整张移动面的位移上界。超限时保留上一个已保存修订 |
| `surface_blend` | 两端独立指定边、支撑面和 `g0` 至 `g3`。读取 `tension_first`、`tension_second` 及可选的 `reverse_second`。G0–G2 使用五次跨缝插值，任一端指定 G3 时使用七次 Hermite 跨缝插值及五次沿边拟合。实际接边超过对应位置、角度、曲率或曲率变化率容差时拒绝提交 |
| `surface_fill` | 原有 `curve` 闭环仍可用。`boundaries` 支持按边指定支撑与连续性。内环 `inner_curves`，内部 `passing_points`、`passing_curves` 和毫米 `tolerance` 必须形成可验证的面；不相容的约束返回错误 |
| `surface_boundary`、`surface_extract` | 输出边界线框或单个子面。对于含多面的上游几何，用面内点唯一确定目标 |
| `surface_trim` | `tool` 支持剪切面或位于目标面上的线框。用 `witness` 选择一个区域，`witnesses` 选择多个区域，或 `keep_all` 保留全部分割结果 |
| `surface_untrim`、`surface_remove_faces`、`surface_simplify`、`surface_close` | 恢复底层面的有限参数域，移除指定选点对应的面，合并同几何域子面，或将无开边的连通壳转成一个有效体积。无限解析面保留已有 UV 范围，封体可继续开孔与布尔 |
| `surface_fillet` | 输入缝合壳的一条精确公共边，支持常半径或从 `radius` 到 `end_radius` 的变化。两支撑面均须拥有该边 |
| 带导轨的 `surface_loft`、`surface_sweep` | 放样的 `guides` 需要两条导轨和依序匹配的开口截面，`tolerance` 控制拟合及复核偏差。扫掠可设修正 Frenet、Frenet 或固定副法向，或设线性 `scale`。也可用一条辅助边界导轨配合主路径生成变宽截面，两条导轨需给出相容的截面框架 |
| `curve`、`surface_control_net`、`surface_pole_edit` | 三维线框可创建插值样条、Bézier 和 NURBS。开口插值样条可指定两端切向。直接曲面控制网接受矩形 `poles`、`degrees` 和可选正 `weights`。对未裁切的单张样条面用从 1 开始的 U/V 编号移动一个控制点 |
| `surface_reparameterize` | 对单张 Bézier 或 B 样条面提升次数、插入节点或仿射调整 UV 域。多面源用 `point` 指定面内点。 `u_knots`、`v_knots` 是升序内部比例，`bounds` 给出 U 下界、U 上界、V 下界和 V 上界。保留原三维边及定位。UV 缩放可精确转换直线与样条修剪线，其他修剪线可保留原参数比例或只做控制网细化。 |
| `surface_match` | `first` 为固定支撑的选边，`second` 为待调整面的外边。用 `plane`、`offset`、`keep` 定义替换带，切割边应唯一。按所选 G0–G3 生成替换面并缝合。以新旧匹配带双向边界及内部采样的最大偏差检查 `maximum_deviation`。固定面以及保留区仍使用原几何。 |
| `surface_corner_patch` | `u_min`、`u_max`、`v_min`、`v_max` 分别引用四条开放的支撑面外边，可独立指定 G0–G3。`projection_mode` 默认 `aligned`，将开口按 `plane` 的全局坐标轴投影为轴向矩形。`curved` 使用投影轮廓构造曲边 Coons 参数域，检测边界自交和 Jacobian 退化，按真实支撑面的导数约束七次张量 B 样条。可用 `panels: [u, v]` 在每向均分 1–4 片，分片保持相同曲面导数并输出连通壳。定位超差接缝并保留上次有效修订。原支撑仍可用于缝合。 [OCCT B 样条曲面分割](https://www.occt3d.com/dev/doc/refman/html/class_geom___b_spline_surface.html) |
| `curve.helix` | `curve_type="helix"` 时由半径、每圈节距和圈数生成路径。可指定原点、轴或发布基准轴、起始相位和左旋。节距和半径为正长度，圈数在 (0,128] 内，支持非整圈。 |
| `surface_sweep.scale_stations` | 按路径累计弧长指定 2–32 个比例站。每站包含 `fraction` 和 `scale`，位置从 0 严格递增到 1，比例在 (0,20] 内。站间以三次曲线平滑过渡，比例限定在相邻两站之间。该模式与线性比例及辅助导轨互斥。 |
| `surface_control_net.periodic` | 可按 U、V 分别开启周期控制网，例如圆周方向闭合、轴向开口的套筒使用 `[true,false]`。省略时两向均开口。 |
| `surface_region_deform` | `surface` 引用平面、Bézier 或 B 样条的片体、壳或多区域 STEP 几何。`driver` 为幅值变化轴，`motion` 为与其垂直的移动轴，`amplitude` 为带符号的峰值位移。原面有理控制网的坐标范围映射为 `s∈[0,1]`，位移为 `4×amplitude×s×(1−s)`。每片裁剪区域继承原 UV 内外环和共享拓扑，重复的投影层各自变形。`maximum_deviation` 以整个控制网的解析上界验收，若截面达到上界则报告对应点。可要求变形前后所有共享边通过 G2 或 G3 复核。单面原始样条次数上限 12。 |
| `surface_region_deform.periodic_pole` | 在单张裁剪周期样条面上，传入从 1 开始的 `[u,v]`，按 `motion` 移动该控制点。正权重基函数将全域位移限制在 `abs(amplitude)` 以内。重建保留内外环与周期边的两条参数曲线。在每个周期方向的 17 个位置比较接缝两侧空间位置和偏导数，测量结果保存到 `periodic_seams`。超出位移或连续性容差会拒绝发布。 |

四边补片的可选 `retention` 引用 `sources` 中 2–16 个此前定义的原面，并限制 `maximum_deviation`。原面在同一投影下需覆盖整个开口，投影位置须能解析唯一的原面高度。内核在各边受控阶次归零的共同参数域上拟合原面起伏，固定支撑保留。测量 `panel_retention` 记录新旧面投影法向上的最大采样偏差、位置、均方根及点数。超过限值时拦截保存。
| `surface_corner` | `surface` 引用缝合壳，`point` 定位三条双侧共边的唯一共用顶点，`radius` 指定统一半径。内核同时构造三个沿边圆角与角部过渡，可用壳内连续性检查核对 G1。 |

控制网细化的升次、插节点和仿射重参数化保留三维形状。局部匹配使用精确 B-rep 构造与采样验收，报告口径适用于已测位置。 [达索 ICEM Surf](https://www.3ds.com/products/catia/icem-surf) · [OCCT B 样条曲面接口](https://www.occt3d.com/dev/doc/refman/html/class_geom___b_spline_surface.html)

`SurfaceBoundary` 用 `source` 标识同文档中已有特征。`edge` 复用视口精确边引用。`side` 只用于在外包络的指定坐标极值唯一对应一条边时自动绑定。多面同时拥有边时还需 `support_point` 唯一指定支撑。结果会按新版本重新解析。样本引用失效需重选。 [浏览器曲面工具](../ux/workbench.md#曲面构造和接合检查)

`POST /api/projects/{id}/revisions/{revision}/surface-continuity` 接收 `first`、可选 `second`、毫米 `position_tolerance` 与角度 `angle_tolerance`。可识别短边完全覆盖长边子段的接缝。省略 `second` 时检查一个片体的内部共享边和开边。可设 `curvature_tolerance` 以 `1/mm` 计算曲率差并报告 `g2`。返回各边间距、法向角、曲率差和极值所在的采样点。相同路径附加 `/mesh` 返回所选片体的 GLB。检查基于实际 B-rep 沿边采样，报告值适用于所检查的采样点。斑马纹和反射线基于浏览器渲染网格。

再指定 `curvature_gradient_tolerance` 请求 G3，单位为 `1/mm²`。内核计算第二基本形式的协变导数，在共同的切向坐标系比较，避免底层 UV 比例和法向反转改变判定。报告包括各接缝和总最大差、坐标以及最高通过的连续性等级。支撑面出现奇点或缺少可用三阶导数时返回空的变化率结果。G3 桥接的同名公差默认 `0.0001`，填面支持到 G2。

### 按开口修补片体

`POST /api/projects/{id}/revisions/{n}/surface-continuity` 只传 `first` 时检查该曲面的自由边。报告保留逐条的 `open_boundaries`，另外返回 `openings`。每项包含有共同拓扑顶点的自由边索引 `edges`、能否构成单一闭环 `closed`、总边长 `length_mm` 和包围盒中心 `center_mm`。能唯一定位时还返回一条精确边引用 `edge` 及其在自由边表中的索引 `seed_index`。开口编号只用于展示这次测量结果。圆柱的参数接缝和多张面共享的接边均从自由边表排除。 [开口分组](../../server/vibecatia/surface_openings.py)

`surface_cap` 接受报告的 `edge` 或在视口拾取的一条自由边。默认 `construction="fill"`，按整个闭环构造补片，`continuity` 可选 G0、G1 或 G2。各支撑边都要满足选定的连续性。`tolerance` 是毫米缝合公差，可选 0.000001 至 0.1，默认 0.001。若要恢复被裁掉的原始皮面，使用 `construction="support"`。选中的开口必须完整对应同一张支撑面的一条内裁剪环。曲面的原始参数化和曲率随补片保存。返回的曲面特征已经包含补片和源壳。

补片覆盖已有面、内部穿过其他片体，或缝合会改变其他开边时，重建给出诊断。源零件有多个分离片体时，仅对选中开口所在的连通部分缝合。两个修补特征可以顺序执行，也可从同一源壳分别修补两端，再用 `surface_join` 合并。后者在重建时按共同的源特征识别已经包含的面。抑制一次修补可恢复该处开口。补好最后一处后可用 `surface_close` 生成实体。 [选择性修补工件](../../tests/test_surface_openings.py)

单对象模式也可检查封体后的实体边界。封闭实体即使经过贯穿钻孔，各孔壁仍与端面共享边，报告可返回零条自由边和零个开口。双对象模式仍要求两张曲面或曲面壳。单对象检查支持最多 256 段面边界，双对象每侧最多 64 段。 [封体及钻孔的开口计数](../../tests/test_opening_conversation.py)

### 冻结直边后修复多面接缝

`surface_heal` 的 `fixed` 是独立支撑上的目标边，`moving` 是待修片体的接缝边。指定 `frozen_boundary` 后，这条边必须来自同一待修片体。三条边支持唯一极值或精确三维引用。此模式接受直线及控制多边形单调共线的样条，输入可以是一张面或一个连通的多面壳。移动边须在片体外侧。冻结边也可拾取两张面之间的内部共边，整条定位直线保持原位。一条有界仿射变换同时移动壳中各面，维持共边与孔的连接。片体的其他尺寸会随这次变形而变动。

`maximum_displacement` 是整个待修片体允许的最大移动量，单位为 mm。服务用包围盒八个角点计算保守上界，超限、相互矛盾的边或翻转的变形会阻止保存。选定冻结边和双边刚性对齐互斥。省略这两个条件时沿用原单面修复。抑制带冻结边的修复时恢复原片体。

返回的 `measurements.frozen_boundary_repairs[id]` 包含面数 `face_count`、位移上界 `displacement_bound_mm`、接缝复测 `seam_gap_mm` 和冻结边复测 `frozen_deviation_mm`。需要与固定件缝合时，后续 `surface_join` 使用修补结果和固定件。 [带孔板和折面样件](../../tests/test_frozen_sheet_repair.py)

### 片体短边处理

`surface_simplify` 可指定 `short_edge_length`（毫米或长度参数）及最多 32 个来自同一源面的 `protected_edges`。只允许在阈值内边的端点处合并同几何域的相邻边。冻结边的两个端点均受保护，保留各张支撑面和内环。锐角和无法同域合并的短边可在结果中继续存在。抑制短边处理后输出恢复为源片体。省略 `short_edge_length` 的既有文档沿用同域分面简化行为。

`POST /api/projects/{id}/revisions/{n}/short-edges` 接收 `surface`、`maximum_length_mm` 和可选 `offset`，按实际长度排序，每页最多 25 项。返回总数、实际边长、弧长中点及可唯一解析的精确边引用。`measurements.short_edge_repairs[id]` 返回阈值、操作前后总边数和短边数，以及实际冻结的边数。 [交换样件](../../tests/test_short_sheet_edges.py)

### 曲面内部曲率

`POST /api/projects/{id}/revisions/{revision}/surface-curvature` 接收 `feature` 与每轴 `samples`，范围 7 至 33。以保存的真实裁剪面进行 UV 域分类和二阶导数计算，对若干网格峰值做局部最优化，并在真实裁剪边的二维参数曲线上单独搜索边界峰值。返回主曲率、高斯曲率、平均曲率、面内或边界类别、UV 和三维见证点。每次支持 16 个面、128 条边。报告的方法标志为 `sampled_and_locally_refined`。配套 `/surface-curvature/mesh` 提供固定修订的特征网格与前端叠加。

接缝连续性以 33 个基础位置及局部峰值优化求取位置、法向、曲率和变化率差。边界诊断返回见证点和实际测点数，供浏览器定位并对照设置的公差。该结果是曲面检测的数值证据。

### 三维制造标注

`manufacturing_marks` 保存于零件文档。`flatness` 和 `surface_profile` 引用当前输出上的精确平面并指定 `value_mm`。`diameter` 引用完整圆边并由内核计算直径。保存或重建时验证引用与输出关系，返回 `measurements.manufacturing_marks` 和标注坐标。带标注的零件 STEP 以 AP242 写出 XCAF 尺寸及几何公差语义。原生项目包保留可编辑的标注定义。标记适用于受支持的尺寸和公差类型。

`datum` 引用成品平面，`letter` 为零件内唯一的 A–Z，引用字母对应的内部标识为 `id`。`parallelism` 和 `perpendicularity` 引用成品平面及一个基准 ID。`position` 引用可唯一解析到圆柱面的完整圆边，`value_mm` 是公差带直径，`datums` 按优先级指定一至三个基准 ID，`material` 可为 `MMC` 或 `LMC`。基准特征和目标圆柱面都与输出的精确几何绑定。删除仍有引用的基准会返回文档校验错误，失效几何返回标注 ID 以便重绑。AP242 包含基准特征、基准顺序、材料条件及圆柱公差带。 [达索 FTA](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-3d-functional-tolerancing-and-annotations-2-fta_g6WGTlSlT1ii20jkZdd6sQ) · [OCCT AP242 接口](https://github.com/Open-Cascade-SAS/OCCT/wiki/step)

圆柱轴线基准同样使用 `datum`，其 `reference` 为可唯一定位圆柱面的完整圆边。两条以上同心边位于同一支撑面时，`rim.concentric` 保存从小半径到大半径的序号（从 1 开始）和同心边数量。半径可以修改；同心边数量变化时需要重新拾取。普通单圆边继续按原定义重建。

`circular_runout`、`total_runout` 和 `cylindricity` 引用目标圆边所邻接的实际圆柱面。`value_mm` 保存公差值，前两者通过 `datums` 指定单个圆柱轴线基准，圆柱度独立定义。结果保留圆柱半径、轴原点和单位方向。AP242 交付中公差类型、公差值、目标圆柱面和基准要素可由接收端分别读取。 [OCCT STEP 交换](https://occt3d.com/dev/doc/overview/html/occt_user_guides__step.html) · [工程图提取](project-documents.md#引用零件的三维制造标注)

### 铺贴手册与工装坐标下的三维轮廓

`composite_laminate.placement` 将当前铺层与工装关联。输入工装标识 `tool`、毫米配准容差 `tolerance_mm`、三维轮廓弦高 `chord_mm` 和 3 至 16 个具名靶标 `targets`。每个靶标的 `nominal` 可以是模型毫米坐标，也可以引用原生基准点或坐标系原点。实测工装坐标填入 `measured_mm`。按最小二乘求解刚体旋转和平移，测点共线或任一靶标残差超限时会返回建模诊断。

发放轮廓取裁片贴向工装或前一层的接触面。内核先在累计层厚对应的接触面上取出真实四边，再按指定弦高离散。能量铺放会逐件处理分片、搭接与纤维方向。平面展开尺寸用于裁切，三维接触边用于工装定位。文件按分区中保存的铺贴顺序标注裁片、材料、厚度、名义纤维角和坐标。 [主模型](../../server/vibecatia/laminate.py) · [配准和交付实现](../../server/vibecatia/ply_delivery.py)

在 `GET /api/projects/{id}/revisions/{revision}/laminates/{feature}/placement/{artifact}` 中，`book.pdf` 每步一页，含展开图、工装轮廓、起点与纤维方向。`projection.dxf` 在 PLACEMENT 图层写入闭合三维折线，WARP、NORMAL 和 TOOL_TARGET 图层分别记录纤维方向、接触面法向和标靶，图元扩展数据记录版本与件号。`placement.json` 保存同一组轮廓、配准矩阵和内容指纹，可供独立程序读取。材料检查超限时拒绝发放。

把已有的完整 JSON 文件提交到 `POST /api/projects/{id}/laminates/{feature}/placement/check`。服务器与发放修订核对文件内容，再与当前工装位置、裁片顺序及裁片指纹比较。响应区分当前有效、过期、当前撤回以及文件不符；过期结果列出发生变化的裁片。文件中声明的摘要独立于服务器保存的发放依据。当前提供中性交付格式，设备指令适配与实机光学标定分别验收。 [工程样件](../quality/product-e2e-requirements.md)

### 双板模架、顶出与冷却

`mold_tooling.equipment` 可选。选择项目自带的公制夹板系列 `M80-63`、`M100-80`、`M125-100`，或用 `custom` 和 `custom_size_mm` 指定夹板宽深。前两块模仁来自制件与毛坯的布尔运算。夹板、两侧垫块、顶出板、四根导柱及每根平头顶针均为带件号的独立实体。选填 `equipment_member` 可将单件作为该特征的输出。规格的采购料号、供应商公差与互换性需另行确定。

顶针的 `center`、孔路的 `points` 和浇口的 `gate_xy` 均采用模具局部毫米坐标。局部原点为模型原点，Z 沿开模方向。X 取全局 X 在开模法平面上的投影，当与方向余弦绝对值达到 0.99 时改用全局 Y 的投影，Y 由右手规则得到。顶针须以整个端面抵住垂直于顶出方向的制件平面，接触点厚度为轴线从该面到下一处出界的材料长度。报告中的 `tip_mm` 和 `world_point_mm` 为世界坐标，可用于视口定位。

冷却孔从所选模仁的外侧进、出，球形转接连接相邻等径直段。建模器先核实孔腔在模仁内连续、完整，再从实体中扣除它。可选浇注系统连通夹板入口、主浇道、横流道和制件浇口。孔系干涉产生可保存的诊断。接口返回零件对、净距、交叠体积和定位坐标。几何输入无法形成连续实体时，保存返回特征错误。

凸模固定，凹模相对打开 `opening_mm` 后执行顶出。回路报告逐针对照孔轴线距离、针杆及针头完整扫掠体的净距，以及闭模时水路与顶针孔间的钢壁。工程图选择零件的固定修订并启用 `include_tooling_bom` 后，预览、PDF、DXF 均列出该修订实际输出的件号与数量。旧图纸可继续取回原来的模架检查状态。当前样件验证几何连通和间隙，热流、模流分析、供应商采购目录及自动钻孔工艺单独验收。 [几何与交换测试](../../tests/test_mold_equipment.py)

### 复材铺层、直开模组与钻孔工序

在矩形球面支撑上启用 `spherical_drape`。输入铺放起点的归一化 `seed`、每方向的 `samples`、`maximum_shear_deg` 与 `maximum_strain_percent`。每层采用真球壳扇段实体，并按中面半径计算 Lambert 方位等面积裁片。通过逆映射的 Jacobian 求经纬纱的夹角变化和轴向应变，以起点方向经球面平行输运后的切向计算纤维偏转。报告保留每层最大实测值及其空间位置。支撑须避开参数极点，且各裁片位于起点所在半球。超限修订仍可检查模型，该修订的裁片接口返回 409。DXF 保留区域、层号、投影方式、起点和样点峰值。 [铺放剪切量定义](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/acp_ug/acp_compmod_drapeshear.html)

`composite_laminate` 在平面或圆柱支撑上按参数矩形划区，每区保存铺层的材料、厚度和角度。每层可在本区设定 `coverage`，高层覆盖须位于其下一级覆盖内。重算生成各层实体、用料和分区边界的实测纤维角差，报告同区减层厚差、最近间距及坐标。`GET /api/projects/{id}/revisions/{revision}/laminates/{feature_id}/flat.dxf` 下载指定修订的展开。 [达索复材分区设计](https://www.3ds.com/fileadmin/PRODUCTS-SERVICES/CATIA/PDF/120706_composites_brochure.pdf)

在双曲率样条面上，`energy_drape` 引用已有曲线 `guide` 并将导轨投影到所选支撑面。铺放最小化经纬向伸缩、剪切和沿导轨滑移的离散能量，剪切超过 `lock_angle_deg` 时提高刚度。折皱评估采用给定弯曲刚度和波长的局部屈曲模型。结果记录每个三角片的纤维方向、剪切、经纬应变、滑移和折皱幅值，以及各项峰值的空间位置。

`cuts` 按分区、U/V 方向及归一化位置拆分裁片。相邻分区可用 `laps` 增加一条横跨接缝的连续搭接层，接缝两侧均按中面弧长取名义宽度，并报告沿接缝的宽度变化。相邻区在接缝处须有相同铺层高度。DXF 含各片的闭合裁切轮廓，STEP 保留铺层、分片和搭接实体。材料超限时保留报告和几何供检查，当前修订的裁片下载返回 409。 [复材验收](../quality/product-e2e-requirements.md)

独立材料参考 `tests/woven_drape_reference.py` 使用双线性四边形、高斯积分和解析梯度，在解析样条模面上复算两套工艺参数。浏览器用其结果核对纤维偏转、滑移与折皱幅值。

`mold_tooling` 采用给定方向、分型位置及毛坯整合余量，计算真实闭合分型轮廓，并布尔分离凹模和凸模。报告分型周长、面积、实体体积、斜面风险位置和采样行程的开模干涉。模组可作为零件输出导出 STEP。 [CATIA Core & Cavity](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-core-cavity-design-2-ccv_S_tgqe7TTdWm-NwNh7m32A)

`side_pulls` 用抵达毛坯外侧的盒形范围裁出侧抽芯，按输入顺序沿各自的侧向退芯。求解检查退芯时与制件和其他模具实体的重叠，再以退芯后的状态采样凸模、凹模行程。输出全部模具时保留抽芯实体，可单独输出抽芯组件。

`opening_direction` 定义倾斜分型平面的法向及凹模移动的正向，分型坐标是在该归一化方向上的绝对距离。侧抽芯可指定 `direction`，`side` 标识滑块抵达的毛坯出口，`origin` 为截面在出口轴较小坐标处的角点，`size` 在出口轴上的分量为沿该轴的投影长度。其余两个分量给出截面尺寸。内核沿倾斜向量生成实际抽芯槽。

使用 `parting_surface` 引用此前定义的裁剪面或最多 16 面的连通壳，可用原生 B-rep 分割取代坐标平面。分型曲面须覆盖整个毛坯并把零件与毛坯各分成两个闭合部分。沿开模方向解算分型面在产品上的位置，按正负侧分配凸模和凹模。报告含 `parting_surface`、真实分型面数、闭合分型线长度、分型面积和两半模体积。 [OCCT Splitter](https://www.occt3d.com/dev/doc/refman/html/class_b_rep_algo_a_p_i___splitter.html)

开模阶段的 `co_moves` 可让多个部件按同一进度线性平移，各有绝对目标。互锁按阶段起点校验。启用 `continuous_opening` 或配置联动部件时，内核对相对位移的实体扫掠做连续检查。报告含已检查部件对数、首次干涉的进度范围及可定位的实际姿态点。无法创建或检查完整扫掠时记为 `indeterminate`。体积判定使用 1e-6 mm³ 内核容差。 [OCCT 直线扫掠](https://www.occt3d.com/dev/doc/refman/html/class_b_rep_prim_a_p_i___make_prism.html)

`opening_sequence` 记录按顺序执行的 `component` 与绝对 `target_mm`。用滑块标识或 `halves` 引用部件，各部件的目标须递增并最终到达各自行程。每条 `opening_interlock` 使用 `component`、`requires`、`minimum_mm` 指定启动条件。在开始该阶段时校验先行部件的位置。不满足时保留已模拟的位置并报告阻塞。每个执行阶段在实际位姿计算制件及其他模具实体的 B-rep 布尔重叠，记录最深干涉及其位置。 `sampled_clear` 表示指定样点无干涉。

`machining_plans` 保存零件输出、毛坯、夹具、工件零点和多道轴向钻孔的刀具与钻削位置。求解核对钻削构造、夹具和刀柄间隙、应切除量、残留与过切。`GET /api/projects/{id}/revisions/{revision}/machining/{plan_id}.nc` 生成固定修订的 `linuxcnc-drill-v1` 文件，并在碰撞或材料校验失败时返回 409。 [LinuxCNC G 代码](https://linuxcnc.org/docs/html/gcode/g-code.html)

`kind=mill` 工序包含 XY 直线段、加工底面、步深、下刀与切削进给。以 B-rep 刀具及刀柄检查扫掠和余料，支持 `travel_wcs` 检查 G54 刀尖坐标范围。含铣削的方案使用 `linuxcnc-mill-v1`，各层以独立下刀和 `G61` 精确路径交付。行程越限返回 409。

`kind=pocket_mill` 用 `floor` 引用指定成品输出上的朝上水平底面，从成品 B-rep 的直线、圆弧边和内环取得型腔和内岛。`step_down_mm` 是每层最大步深，`step_over_mm` 是连续偏置的间距，`wall_allowance_mm` 是粗加工的侧壁余量。粗加工进给使用 `feed_mm_min`，精加工使用 `finish_feed_mm_min`。步距不超过刀具半径，侧壁余量小于刀具半径。每一深度分别走完同组粗加工轮廓，再走精加工各层。`linuxcnc-pocket-v1` 使用精确直线和圆弧、`G91.1` 增量圆心和 `G61` 路径。服务用刀具及刀柄扫掠检查夹具、用圆弧的极值检查 G54、用成品和毛坯布尔运算核对余料与过切。固定轴加工的工件、圆弧刀路和诊断都绑定零件修订。 [Open CASCADE 平面偏置](https://www.occt3d.com/dev/doc/refman/html/class_b_rep_offset_a_p_i___make_offset.html) · [LinuxCNC 圆弧指令](https://linuxcnc.org/docs/html/gcode/g-code.html)

### XYZAC 曲面型腔与多轴刀姿

`machine` 配置双回转台机床的枢轴、G54 的机床坐标、Y/Z 回转偏置、物理 XYZ 行程、A/C 角度范围、回转进给和毛坯仿真网格。工具使用球头刀并设置球头直径、刀尖至刀柄距离和刀柄外包络。刀表中的刀长补偿与方案的 `length_compensation_mm` 一致。

`surface_pocket` 使用成品曲面上的 `support_point`。通过沿 +Z 的交点找到可加工底面及内岛。内核以圆球、刀轴及成品间隙构造各层粗加工和栅格精加工，保留不可从 +Z 到达的部分。`axis_path` 的各点用模型绝对坐标，A/C 用度。首尾须在安全平面或上方，`cutting` 描述从上一刀姿起的整段去料。

直线刀姿插补时，内核按回转台逆运动学计算物理行程，以姿态区间中的最大刀体位移为上界连续校验轴行程、刀柄与毛坯、刀具与夹具以及非切削接触。去料和过切分别在两级三维网格估计，余料结合成品与毛坯的精确体积。两个网格都须在容差内。报告给出刀柄净距下界、五轴行程区间、两级网格结果和失败位置。 [LinuxCNC XYZAC 运动学](https://linuxcnc.org/docs/stable/html/motion/5-axis-kinematics.html)

`linuxcnc-xyzac-v1` 交付与验证一致的刀姿、固定方案和零件修订。G93 规定 XYZAC 每段的逆时间进给，G61 使用精确路径。采用双回转台的标准轴方向，A/C 按绝对角度插补，G54 只包含 XYZ 平移。程序暂停在换刀处，以同一验算入口刀姿、标定转台、G54 和刀表为继续条件。G92.2 停用已叠加偏置，G97 选择恒定转速。NC 以设置摘要标识预期配置。验证含刀具、刀柄、固定毛坯和夹具包络，实际机床的安装空间、换刀行程及控制器动态参数需要在该机床上独立校验。 [LinuxCNC 坐标系](https://linuxcnc.org/docs/stable/html/gcode/coordinates.html)

## Agent 方案

| 接口 | 行为 |
| --- | --- |
| `POST /api/projects/{id}/agent/proposals` | 接收 `base_revision`、`prompt` 和可选的 `selected_feature`、`selected_face`、`selected_edge`、`draft`、`reply_to`。返回结构化方案以及经过几何执行的候选文档和测量 |
| `GET /api/projects/{id}/agent/proposals/{proposal_id}` | 读取该项目的原需求、已选特征、命令与校验结果 |
| `POST /api/projects/{id}/agent/proposals/{proposal_id}/apply` | 以 `command_id` 确认已保存的候选，复用普通版本校验和提交事务 |

方案的动作可为创建或修改、测量、追问。修改命令覆盖设置参数、增加、修改和删除特征以及设置最终输出。候选需经结构和几何校验，新增或变更的特征与参数必须实际参与最终实体。追问回复需要引用同一基础修订的追问方案。应用后的修订包含 `agent_proposal_id`，可查回产生此次修改的命令和测量结果。

测量方案与修改方案均可填写 `inspections`。原生内核对目标草稿或修改后的候选回读所指几何，在 `measurements.geometric_checks` 提供实际数值、单位和测量线。几何引用无法解析时方案返回诊断。

设计对话中的零件变更可附带「确认保存后导出 STEP」等明确指令。服务端将解析出的格式与方案合并，并按候选几何校验导出条件。下载入口对应实际提交的固定修订。多零件指令的零件规划仍使用各自的目标，同时保留本轮整组的原始尺寸及坐标要求。孔未切入材料时，返回孔心全局坐标和基准法向，供修正方案。

用户在当前修订选中原生孔特征并明确保留孔位或板厚时，变更与比较候选校验孔位置参数及直接拉伸基体的有效厚度。违反条件的候选返回诊断并重新规划。

`compare` 对同一份草稿生成两到三个相互独立的候选。响应中的 `plan.alternatives` 包含子方案 ID、名称及实际几何摘要。读取不同子方案可预览对应模型。`variant_of` 追溯至同组方案，提交必须指定选中子方案 ID 并匹配同一基础修订。一次确认只保存所选方案。

模型服务使用兼容 Chat Completions 的 JSON 输出。模型接口异常会返回明确的不可用状态，当前草稿和手工提交路径仍然有效。 [DeepSeek JSON 输出](https://api-docs.deepseek.com/guides/json_mode/)

## 导出任务

启用 Redis 和 S3 配置后，`GET /api/health` 返回 `queued_exports: true`，工作台使用以下接口。开发环境也可通过修订的实时导出接口直接接收文件。

| 接口 | 行为 |
| --- | --- |
| `POST /api/projects/{id}/revisions/{revision}/export-jobs` | 传入 UUID `command_id` 和 `format`，返回 HTTP 202 与任务。相同命令可安全重试，变更其修订或格式时返回 409 |
| `GET /api/projects/{id}/export-jobs` | 列出项目最近的导出任务 |
| `GET /api/projects/{id}/export-jobs/{job_id}` | 查询单个任务状态及所属修订 |
| `POST /api/projects/{id}/export-jobs/{job_id}/cancel` | 将等待或执行中的任务取消。已结束的任务返回当前状态 |
| `GET /api/projects/{id}/export-jobs/{job_id}/file` | 下载成功的 STEP、IGES、STL 或 GLB。响应含文件名、长度和 `X-Content-SHA256`，未完成时返回 409 |

同一项目任务列表也包含装配和工程图后台导出，任务记录给出文档 ID、类型和固定修订。 [后台文档导出](project-documents.md#后台文档导出)

任务状态为 `queued`、`running`、`succeeded`、`failed` 或 `cancelled`。任务、工件及下载入口继承项目权限。Redis 负责投递，PostgreSQL 保存任务状态、租约和对象引用，SeaweedFS S3 保存导出文件。浏览器刷新或 API 重启后仍可查询已记录任务。 [Linux 服务端部署](../operations/linux.md)

## 阶梯轴外圆、切槽和切断

零件的 `machining_plans` 可保存 `kind: "lathe"`。G54 原点为棒料前端中心，旋转轴平行模型 Z 轴，切削深度向卡盘为正。指定棒料直径、总长、卡爪前伸出长度及卡爪旋转外径。刀架按径向悬伸和轴向宽度建模，刀片为给定宽度的方形端刃。外圆车削按设定径向切深走多个轴向行程；切槽按刀宽覆盖槽底；最后一次径向切断的近端深度决定成品长度。刀尖位于刀片靠卡盘的边缘。

校核沿每段程序的 XZ 运动更新回转截面，同时检查快移穿料、刀片及刀架与旋转卡爪包络的间隙。由实际剩余截面构造切断实体，分别计算与指定成品的余料和过切。可另设两条有统一时基的刀塔中心轨迹及球形包络，在每个重叠时间区间连续求最近距离，报告两刀塔、时刻和位置。该附加校核使用用户给定的时序，所发 NC 面向单通道 XZ 车床。刀尖圆弧补偿、锥面、螺纹和专用双通道后处理需要其他样件。

保存并通过验证后从原有修订加工接口下载 `linuxcnc-lathe-xz-v1`。程序使用 G18 的 XZ 平面和 G7 直径值，G94 毫米每分钟进给、G97 固定转速和 G61 精确路径。空间显示为模型坐标，图中径向位置等于程序 X 的一半。 [LinuxCNC 车床坐标](https://linuxcnc.org/docs/html/lathe/lathe-user.html) · [独立程序回读](../../tests/test_turning.py)

## 二维细部、放置尺寸与空间基准

`layout_view` 可单独构成文档输出。其 `details` 保存细部定义，每个细部有命名圆孔和可选的闭合多边形外框。`instances` 引用细部 ID，并在支撑面的 U、V 坐标中确定放置原点和绕法向的转角。孔心坐标、直径、外框顶点、放置位置和转角均可引用文档参数。支撑面可选全局 XY、XZ、YZ 或已有基准面。长度按毫米解析，转角按度解析。

`datum_point.layout` 记录 `source`、`instance` 和 `hole` 三个稳定 ID，重建时取旋转和平移后的孔心并用支撑面的基变换到三维。使用常规 `datum` 发布后，其他零件可按修订引用该点。改变共享细部会联动所有引用实例，改变单个实例的放置位置只移动该实例。删除已引用的孔会在对应基准报告错误。 [源模型与独立下游零件的回归](../../tests/test_layout_view.py)

`GET /api/projects/{project_id}/revisions/{revision}/layouts/{view_id}.dxf` 使用该修订已求解的布局数据。每个定义写入一个 DXF 块，每个实例写入一个 INSERT。非零 U、V 放置尺寸分别导出线性 DIMENSION，测量方向是布局局部坐标轴。孔保留 CIRCLE，外框保留闭合 LWPOLYLINE。VIBECATIA XDATA 记录项目、修订和原生对象 ID。二维文件使用布局平面坐标，空间坐标及所在平面的方向保存在修订的 `measurements.layouts` 中。

## 分支细分控制笼

`branched_cage` 用毫米坐标 `vertices` 和有向四边形 `quads` 描述一个闭合笼。顶点和面的索引均从零开始。每条棱由两个方向相反的面共享，每个顶点有一圈连通的邻面。支持 8–160 个顶点、6–128 个笼面及最多 12 个固定平面接口。每个接口由名称和笼面号定义。硬折痕引用顶点对，半锐折痕另带大于零且不超过 4 的 `sharpness`。同一段棱只能有一种折痕。固定接口边界自动保持尖锐。

`POST /api/projects/{project}/cage/extrude` 接收草稿特征、笼面号 `quad`、正的 `distance` 和可选的固定端口名称 `interface`，返回扩展后的特征。原面号对应新的末端，四个侧面追加到面表。固定接口、退化法向、重复的端口名和超过拓扑数量限制的输入返回 422。工作台通过已有预览或修订接口重建完整实体。对话也可按有符号坐标轴 `outward` 和邻近点 `near` 定位笼面。规划器读取各笼面实算的中心及朝向，同向候选距离相同时返回歧义。

对话可用 `add_branched_handle` 建立三端手柄。默认接口宽高分别为 10、6 mm，左右和柄端距中心分别为 24、24、26 mm，也可指定这五个尺寸。`set_cage_crease`、`move_cage_vertex`、`extrude_cage_quad` 分别修改一段棱、一个自由顶点和一个笼面。选区 `{kind:"cage_edge",source,vertices}` 按零件和修订校验，保存棱两端和中点坐标。测量字段 `branched_cages` 提供每个接口的面积和中心、非常规顶点价数、每条硬折痕夹角和光滑接缝的最大测量间隙及夹角。 [工程曲面转换](../decisions/0015-branched-subdivision.md)

## 自由曲面桥接的截面对应与张力

`surface_blend` 的 `first`、`second` 引用两条同为开放或同为闭合的边及其支撑面。`coupling_points` 最多有 16 对位置，分别给出两边沿已选配对方向行进的归一化弧长比例。起终点默认为 (0, 0) 和 (1, 1)。内部位置须严格位于端点之间，两列顺序均递增。反转第二条边会改变在其上的量取方向。服务端用单调分段三次插值确定两组对应点之间的配对，并在建立工程样条时显式纳入每个指定截面。

对两条闭合边，可指定 `closing_points`。其中 `first` 和 `second` 各保存一个模型坐标系中的毫米 XYZ。起缝点须落在相应边的位置容差内，后续对应点的比例从该点沿周长量取。省略时沿用两边原有的起点。环带报告含 `periodic:true`，首末截面为同一条起缝，只记录一次。闭合张力可选 `cosine_cycle`，用 `end` 指定半周处的张力，全周后回到起始张力。精确边拾取及其对话快照均返回 `point_on_edge`，可直接用于起缝。 [闭合桥接的建模决策](../decisions/0017-closed-blend-seams.md)

`tension_first` 和 `tension_second` 给出起端张力。`first_law`、`second_law` 可各自指定 `kind` 与末端张力 `end`。`linear` 沿各自边的弧长线性变化，`smoothstep` 使用端点斜率为零的三次 S 形规律。省略规律时张力恒定。测量报告 `coupled_blends` 为每个指定截面及两个端部保存实算的 17 个 XYZ 点，以及横向参数在两端的一阶导数长度。接口继续按各支撑要求检查位置、切向和曲率。 [几何实现](../../server/vibecatia/surface_editing.py) · [STEP 工件](../../tests/test_bridge_coupling.py)

### 按脊线法平面配对

`surface_blend.spine` 取 `{"use":"first"}`、`{"use":"second"}` 或 `{"use":"curve","source":"guide"}`。前两项直接使用已选边界为脊线，后一项关联工程内的曲线特征。每个截面连接该处法平面与两条边界的交点。脊线和两边均开放时，首末法平面须穿过两条边界的端点，截面内每一侧的交点须唯一。设置脊线后须移除手工对应点和张力规律，两侧张力均为 1。

开放的边界可以在 `first_chain`、`second_chain` 中追加支撑段。每个接头必须能唯一投影到脊线法平面。两侧接头共同决定 `patch_ranges`，范围是沿脊线的弧长比例。相邻段上的同一物理端点只计一次，每个分片分别按其两侧的连续性条件校核。作为脊线使用的边链还须在接头具有共同切向。报告另列出各分片接头的截面。 [分段边链工件](../../tests/test_spine_chain.py)

闭合复合边链也可使用脊线，起缝可落在任意支撑段或接头。沿选定的交点分支找到每个接头的脊线位置，`patch_ranges` 从起缝开始按弧长排序。移到支撑段内部可能多出一个分片，首末分片须共享同一条边。 [分段闭合工件](../../tests/test_periodic_spine_chain.py)

脊线和两边均闭合时，可用 `closing_points` 指定同一初始法平面内的两点，确定首次取用的交点。另可设置 `closing_points.plane_anchor` 为 `first` 或 `second`，由指定侧的点确定法平面，另一侧的拾取点选择最近的实际交点。两个原始点都须落在自己的边界上。此模式会返回 `seam_offsets_mm`，依第一边、第二边列出拾取点到实际截面端点的距离。默认要求两点精确共面。省略时从脊线原起点开始，取各边最靠近脊线的交点。随后沿各自边界连续追踪，重建核对每条边均绕行完整一周。初始交点等距、边界不在同一法平面、相邻截面间分支无法唯一追踪或截面中途坍缩时，返回诊断。

脊线桥接报告位于 `coupled_blends[特征名]`，含 `mode:"spine"`。截面的 `spine_ratio` 为沿脊线量取的弧长比例，开放面记录五个截面，周期面从起缝开始每四分之一周记录一次。`spine_point_mm`、`normal`、`section_mm`、`plane_error_mm` 分别给出法平面原点、单位法向、截面实际坐标及截面最大采样离面偏差。边界可以保持 G1、G2 或 G3 条件，重建校验直纹面实际达到的等级。 [开放脊线工件](../../tests/test_spine_blend.py) · [闭合脊线工件](../../tests/test_closed_spine.py)

### 跨支撑面的开放边链

`first_chain`、`second_chain` 各可追加最多 15 段，与原 `first`、`second` 分别组成有序开放边链。每段保存自身的支撑名、精确边或极值侧、可选的面内拾取点及连续等级。相邻段应在位置容差内只有一个共同端点。缺段、重复边、返回既有接头或不能唯一衔接的段会产生诊断。第二侧可按整体方向反向。

对应点及张力按两条链的总弧长计算。任一侧换段的位置会在另一侧找到对应物理位置，形成新的桥接分片。报告 `mode:"chain"`、`patch_ranges` 和 `stations` 保存分片的第一侧弧长区间及可定位的实际截面。旧的单边特征沿用原建模路径。 [分段工程工件](../../tests/test_blend_chain.py)

### 跨支撑面的闭合边链

两侧按顺序走回各自起点时，系统按闭合轮廓建立环带。一侧可是一条完整圆边，另一侧由多段组成。由两段构成一圈时，两段可共用两个端点，第一段的原生边方向给出初始走向。若一侧有缺口、选中重合段、或在绕完一圈前返回先前接头，检查会指出对应问题。

`closing_points` 可以落在本侧任一段或其接头。省略时从各自第一段的起点出发。两侧以各自起缝为弧长零点，沿给定次序建立对应。自动方向会比较两圈的走向，显式指定的方向若使两条平行平面轮廓反绕会产生诊断。环带张力可用恒定值或 `cosine_cycle`。报告中的 `periodic:true` 表示桥接壳首尾共边，`patch_ranges` 保留各张曲面的参数区间，起缝截面在 `stations` 中出现一次。 [分瓣接管回读](../../tests/test_closed_blend_chain.py)

### 两条开放边之间的可展直纹面

`surface_blend.developable` 启用可展配对。`start` 与 `end` 可分别取 `both`、`free_first` 或 `free_second`，默认 `both`。释放端允许该侧沿原始修剪边向内取用一段。两侧固定时，端点、端点切线和母线须能定义共同的切平面。第二边方向可自动推断或显式反向。输入可为单条曲线或准确定位的支撑边，保存时校核请求的连续性。此模式使用单位张力。复合边链、闭合边界、脊线配对及手工弧长点各有单独的契约。

`max_gaussian_per_mm2` 是成品曲面绝对高斯曲率的允许上界，单位 mm⁻²，范围 1e-12 至 0.01，默认 1e-7。发布的 `coupled_blends[id]` 中 `mode` 为 `developable`，`gaussian_bound_per_mm2` 是对整张输出曲面求得的保守上界。五条可定位母线以 `section_mm` 保存，两端的比例相对于各自原始有向边的完整弧长，因此可用于量取被裁短的部分。 [计算与适用范围](../decisions/0022-developable-ruled-sheets.md)

圆柱或圆锥面若绕轴闭合，可给 `surface_develop.seam_point` 一个材料表面上的 XYZ 毫米坐标或三个长度参数。该点与圆柱轴或圆锥轴确定切开母线，`point` 仍负责选中源面。相贯孔被切缝完整穿过时，展开后出现在两侧切口；其余孔保持独立内环。`seam_point_mm` 记录实际见证点，`source_inner_loops` 记录源面拓扑内环数。模型历史中的轮廓和切缝按修订保存。 [闭合套筒 STEP](../guides/examples/perforated-sleeve.step)

已有裁剪板和导入模型可新建 `surface_develop` 特征。指定上游 `surface`、可选的面内毫米见证点 `point`、0.001 至 1 mm 的 `flat_tolerance_mm`。多面来源必须指定唯一面。计算现有平面、开放圆柱面、圆锥面或经曲率检查的直纹多项式 B 样条面的实际修剪环。保存到 `developed_faces[id]` 的 `outline` 和 `inner_contours` 以毫米给出，外圈逆时针、各孔顺时针。报告包含净面积、各环的三维及二维折线长度和弦偏差估计上界。下载使用同一修订的 `GET …/developable/{feature_id}/flat.dxf`。不满足条件时预览给出具体原因。 [样件与公差检查](../../tests/test_trimmed_development.py)

在 `developable` 中提供 `flat_tolerance_mm` 可生成该开放直纹面的平面下料轮廓。公差为 0.001 至 1 mm，省略时只生成三维面。保存的 `coupled_blends[id].flat_pattern` 包含毫米坐标的闭合外轮廓 `outline`、三条参考母线 `rulings`、三维板面积与下料面积（mm²）、两边的三维及二维折线长度、最大边长差、弦上采样偏差与基于控制多边形的弦偏差上界（mm）。轮廓经过自交和面积检查。结果以该几何面作为展开基准，材料厚度和回弹需要独立的工艺输入。

`GET /api/projects/{id}/revisions/{revision}/developable/{feature_id}/flat.dxf` 按访问身份读取该修订的展开轮廓；未启用展开的修订返回 404。毫米 DXF 在 `CUT` 图层保存一条闭合折线，三条定位母线单列于 `RULINGS`。工程图中的 `flat_pattern` 视图可用 `flat_feature` 引用该特征，随图纸源修订重建。 [展开方法与精度](../decisions/0023-developed-cutting-patterns.md)

## 混合零件中的嵌套几何集

确认过的对话变更会记录移动特征、目标集合和当时的前插成员。下一条消息引用“刚才移动的曲面”时可以区分被移动的对象和用于定位顺序的另一个成员。

零件可保存 `geometry_sets`，每项包含稳定的 `id`、显示名 `name`、集合类型 `kind`、可选上级 `parent` 和直接成员序列 `members`。一个特征可以被任意后续特征引用，树上只归属于一个集合。省略集合的旧零件仍按原特征历史重建。普通集合保存组织关系，有序集合的直接成员同时约束构建顺序；各级集合可独立命名和嵌套。

`POST /api/projects/{project}/geometry-sets/preview` 接收当前零件文档和一次编辑。`define_geometry_set` 可建立、重命名或调整上级。`move_geometry_member` 按特征 ID 移动，`destination` 为空时返回根节点，`before` 可指定目标集中的前插位置。重排时，同时满足建模依赖和有序集的先后约束，可同时重建的节点优先沿用旧历史顺序。预览回传候选文档、位置改变的成员及其下游特征、引用的发布接口和制造标注。层级循环、成员重复、特征缺失或顺序与依赖矛盾会返回 422。应用预览后经正常修订接口重建持久化，项目包按修订记录完整集合树。 [几何集模型与依赖算法](../../server/vibecatia/geometry_sets.py)
