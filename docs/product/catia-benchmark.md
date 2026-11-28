# VibeCATIA 与 CATIA 功能对标

2026-11-28 按达索 V5 七个产品领域复核后，E68–E94 共 27 组已完成各自首件验收。下文保留既有规划和各镜像样件的演进记录。已通过的曲面、装配和出图样件均有适用边界，当前边界及新发现以本轮复核为准。 [原生能力复核](catia-v5-native-audit.md) · [新验收场景](../quality/product-e2e-requirements.md#v5-原生能力复核的验收场景)

本次以 CATIA V5 的通用机械设计工作台为主，参考 Dassault Systèmes 的机械设计课程与认证范围。首发目标是覆盖常见机械项目的完整工作流。CATIA V5 的产品组合还包括高级造型、设备与系统工程、制造及专项分析，这些能力另有行业和交付要求。 [CATIA V5 产品范围](https://www.3ds.com/products/catia/catia-v5) · [机械设计产品](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/mechanical-design-solutions__WVQK5C9Rw-Yaii1sggq7A) · [机械设计认证](https://www.3ds.com/edu/skills/certification/professional/mechanical-designer)

首发覆盖按 VibeCATIA 的功能用例和样件计算。下表记录规划，[自由曲面复核](#自由曲面复核)记录当前入口、实测边界及与 CATIA 的差距。产品对标依据达索的产品说明和用户帮助。VibeCATIA 用解析样件、独立计算和交付文件回读进行工程验收。 [独立 CAD 和文件交换](../decisions/0007-standalone-cad-exchange.md)

## 对标发现与首发范围

原规划已有草图、实体、曲面、装配、钣金和工程图。本次把以下环节明确列为首发能力。

- **设计关联。** 支持同一项目内的命名几何引用、装配上下文设计、零件替换及断链修复。上游修改应传播到相关零件、装配和图纸。
- **可复用设计。** 尺寸区分驱动与参考。参数公式支持量纲校验，配置族可切换，特征模板可以绑定新的基准与参数。基础规则可在改动后重新检查。
- **工程交付。** 实体、曲面与装配可编辑，钣金折叠和展开联动，工程图有可更新的视图与标注。文件交换能说明保留的数据、导入问题和可继续编辑的范围。
- **设计验证。** 测量、剖切、干涉、接触、间隙和初步机构行程检查有可定位的结果。基础线弹性静力分析保留计算输入、模型修订和结果。

| CATIA 对标领域 | VibeCATIA 首发功能深度 | 主要补充项与依据 |
| --- | --- | --- |
| Sketcher 与约束 | 平面和选定面上建草图。点、线、矩形、圆、圆弧、样条及构造几何，支持投影、修剪、偏移、镜像和多闭合轮廓。提供水平、竖直、重合、点在对象上、平行、相互垂直、相切、同心、相等、对称与固定等约束 | 驱动尺寸、参考测量、自由度、冲突定位及开口轮廓检查。 [机械设计认证](https://www.3ds.com/edu/skills/certification/professional/mechanical-designer) |
| Part Design | 多实体和基准点、轴、平面、坐标系。拉伸与切除、旋转与旋转切除、扫掠、放样、通孔、盲孔、沉头孔、台阶孔、圆角、倒角、抽壳、拔模、加强筋、阵列、镜像及布尔运算。支持盲深、贯穿及到选定面等终止方式 | 编辑、抑制、回退和安全重排。关联终止面变更后重建，失效时标明受影响特征。 [Part Design](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-part-design-1-pd1_LiaBKg_9TBaRopoMA-13AA) |
| GSD 线框与曲面 | 基准曲线、投影、交线，拉伸、旋转、扫掠、放样、填充、偏移、延伸、分割、裁剪、缝合与加厚。曲面可作为零件特征的输入 | 验证曲线或截面编辑后的关联重建，以及接合处的位置和切向连续性。 [Generative Shape Design](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-generative-shape-design-2-gsd_vgfymamHROiaVx-Nf0Ghhg) |
| 关联设计与发布几何 | 同一项目内可将基准面、轴、孔位或几何接口命名并供其他文档引用。支持固定到某个版本或按明确操作更新引用，查看影响及断链，重绑定或显式断开关联 | 一次修改可沿零件、装配和工程图传播。禁止形成循环依赖。出现非唯一几何引用时停在待修复状态。 [关联设计与 Publications](https://3dswym.3dexperience.3ds.com/post/catia-user-community/the-intelligence-of-relational-design-in-catia-3dexperience_3Oj0E7mFSe6efniC-Ukprg) |
| Assembly Design | 原生零件和外部零件插入多级装配。支持实例复制、替换、固定、重合、同轴、接触、距离、角度，显示欠约束、冲突和自由度。支持受约束拖动和上下文编辑、爆炸图、件号及 BOM 数量汇总 | 按命名接口替换零件并检查配合。区分零件定义和实例变换，保留层级、重用及统计关系。 [Assembly Design](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-assembly-design-2-asd_Lx2jW-oPR9qcb3gZNgrKhw) |
| DMU 空间检查与基础运动 | 选择组件对或子装配，检查干涉、接触、最小间隙。支持长度、角度、孔径和壁厚等测量、剖切、剖切结果查阅、基础几何差异报告。用转动或滑动关节在给定行程检查若干姿态 | 报告具体组件、位置和测量值。基础行程检查以选定姿态的几何结果为验收口径。 [DMU Space Analysis](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/dmu-space-analysis-2-spa_flovf6rkRk6M1du00iqaNA) · [DMU Kinematics](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/dmu-kinematics-simulator-2-kin_5TFJgAkXQbuBy3zwMAj1dg) |
| Sheet Metal | 基板、法兰、折弯、角部和折弯避让、切口和孔。配置厚度、半径、K 因子或折弯补偿表。折叠、展开以及支持的平板切口联动 | 展开输出包含轮廓、切口、折弯线和方向。典型折弯按给定工艺数据核对展开尺寸。 [Sheetmetal Design](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-sheetmetal-design-2-smd_MAPVVMLsQ8yWMETQpqPeCQ) |
| Generative Drafting | 零件和装配的主视、投影、等轴、剖视、局部放大与钣金展开视图。支持图框、比例、中心线、尺寸、孔标注、基础形位公差、基准、粗糙度、件号及明细表，导出 PDF 与 DXF | 保存图纸与模型版本的关联，提示待更新，从原视图更新并保留可解析标注和手工说明。 [Generative Drafting](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-generative-drafting-1-gd1_kuGmLGQBQFWcFzrkm4kQBA) |
| Knowledgeware 与模板 | 单位参数、公式、简单设计规则、检查规则、配置族、材料及密度和标准件。提供项目模板及带命名输入的零件或特征模板 | 用配置或尺寸编辑驱动再生，检查量纲、循环和规则违例。实例化模板时明确关联输入。 [Knowledge Advisor](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-knowledge-advisor-2-kwa_jKbzQs4hTpKtOxtpYIks5Q) · [Knowledge Fundamentals](https://learn.3ds.com/player?aTy=&id=38320&lexType=1&lpId=225864&source=eduspace&tenantId=&tenantURL=&uuid=null) |
| 基础结构分析 | 单零件线弹性静力，记录材料、载荷、约束、网格和修订，输出位移和应力。提供质量、体积及重心检查 | 用可对照的简单样件验证输入、收敛趋势和输出。改动几何或分析输入后标记结果待更新。 [Generative Part Structural Analysis](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-generative-part-structural-analysis-2-gps_VybCKoneR3qBbN7esWY_nQ) |
| CAD 数据交换与项目管理 | 原生项目可保存、自动保存、恢复、移动和继续编辑。STEP 导入导出精确零件和装配，IGES 导入导出曲面和线框，DXF 导入平面草图并导出图纸，STL 和 GLB 用于网格交付 | 回读核对 STEP 的单位、层级、变换、几何和支持的名称及颜色。导入诊断覆盖无效实体、未缝合边及缺失资源。导入实体可追加原生特征。 [STEP 接口](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-step-core-interface-1-st1_TA4xh3-qQdihOyZjCPWCkg) · [IGES 接口](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-iges-interface-1-ig1_tAohJe3oQdWUyDaSVtJLFw) |

交换格式验收以样件记录实际保留的数据。VibeCATIA 通过原生项目包转交可编辑的特征历史及关联图纸，STEP 或 IGES 导入几何及格式所携带的结构和属性。交换验收覆盖在 VibeCATIA 内继续添加特征和重新出图。 [项目与交换格式](../reference/project-package.md)

## 自由曲面复核

2026-11-28，基于下列复核新增缝合公差和定位、分段接缝检查、G2 桥接、受约束补面、开边定位与封体、双导轨和控制网。产品入口和支持的几何条件见曲面契约。原复核样件和结论保留用于说明修订前的行为。 [曲面契约](../reference/model-api.md#桥接修复和造型) · [E40–E52 验收](../quality/product-e2e-requirements.md) · [实施证据](../quality/implementation-status.md)

2026-11-27，核对本地发布镜像 `616e3b51866c` 的特征模型、OpenCASCADE 构造及浏览器入口，参照 CATIA GSD 的工程曲面工具和 ICEM 的 Class A 工具。本轮复跑 E33–E37，Chromium 与 Firefox 共 10 条通过。此前同镜像已在真实模型环境验证 E38 的拾取、修改和交付流程。下面的差距涉及接缝质量、导入几何修复和可约束形状。 [CATIA GSD](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-generative-shape-design-2-gsd_vgfymamHROiaVx-Nf0Ghhg) · [ICEM Surf](https://www.3ds.com/products/catia/icem-surf) · [VibeCATIA 验收记录](../quality/implementation-status.md)

| 工程任务 | VibeCATIA 当前能力 | CATIA 对标差距 |
| --- | --- | --- |
| **缝合相邻片体** | `surface_join` 按特征收集面并调用内核缝合。要求结果只有一个连通区域，生成曲面壳。浏览器能继续加厚有效的连通壳 | 缺少用户可设的合并距离、切向门槛、指定子面、预检与错误边高亮。需要可定位自由边、未缝合边、重叠和多于两个面的共边，解释哪些边成功配对。 [Join](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-t-Operations-Join.htm) |
| **修补已有接缝** | STEP/IGES 可读入 CAD 几何，上传和再生会检查合法性，也可用已有命令重新构造部分面 | 缺少独立的 Healing。用户无法指定允许修补的距离和曲面最大改动量，冻结基准面、保留锐边，并对比修复前后的缝隙与偏差。 [Healing](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-t-Operations-Healing.htm) |
| **两面之间的桥接** | 两条可用曲线能做普通放样，生成片体。`surface_loft` 只接收截面和直纹选项 | 没有独立的 Blend 特征。缺少对两条边及各自支撑面的关联引用、各端 G0/G1/G2 约束、边界方向和配对、张力及可选的修剪支撑面。 [Blend](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-t-Surfaces-Blend.htm) |
| **缺口补面与曲面过渡** | `surface_fill` 接收一条闭合线框，可尝试平面或通用填面。已有实体边圆角 | 缺少逐边指定支撑面与 G1/G2、多个内外环和通过点/曲线。开放片体间的面面过渡、可变半径和三面角部过渡仍缺完整特征。 [Fill](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-t-Surfaces-Fill.htm) · [GSD 过渡工具](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-r-ui-MenuBar.htm) |
| **曲面清理、封闭和混合建模** | 可用基准方向平面或切割面剪切。切割面模式由坐标选择一个保留区域。可延伸规则 UV 单面、偏置、给面或连通壳加厚 | 缺少稳定的边界提取、按曲线剪切或互裁时管理多个结果，以及撤去修剪、删面补洞和面简化特征。还缺可定位开口的封闭检查与原生 Close Surface，将封闭曲面壳填成实体并继续布尔、打孔。 [GSD 操作](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-r-ui-MenuBar.htm) · [Close Surface](https://catiahelp.azurewebsites.net/English/PdgUserMap/pdg-t-SurfaceBasedFeatures-CloseSurface.htm) |
| **复杂造型与可控重建** | 空间曲线为折线或插值样条。放样按输入截面，扫掠为一个截面加一条路径。支持上游参数修改后重建 | 缺少曲线端部连续性与光顺、放样导轨和显式截面配对、扫掠的方向与尺度规律及多导轨约束。Class A 还需要控制点网直接编辑、重参数化、面匹配和偏差限值。 [多截面曲面](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-t-Surfaces-MultiSectionsSurface.htm) · [ICEM Shape Design Center](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-icem-shape-design-center-icm_KdxuUI1HRley97kxCN6w8A) |
| **定量评估光顺和可制造性** | 对两项曲面特征的外边界按近似整边匹配，双向固定取样，以距离和法向角度判定 G0、G1 或断开；可查看结果覆盖层 | 缺少分段接缝匹配、缝合结果内部接缝、G2 曲率、最差区段及局部极值检查。Class A 还需要斑马纹、反射线、曲率梳/曲率图和可复查的质量记录。 [Connect Checker](https://catiahelp.azurewebsites.net/English/GsdUserMap/fss-t-ConnectCheckerAnalysis-Surfaces.htm) · [ICEM Surf](https://www.3ds.com/products/catia/icem-surf) |
| **在视口和对话中使用这些工具** | 视口能拾取曲面和边并在对话固定修订。曲面编辑器的缝合、填面、剪切和连续性等入口主要使用上游特征 ID | 需要把「这两条边和它们的支撑面」保存在特征输入、对话和修订中。对导入的多面片体要允许指定子面。重建时能定位原边或要求重选，不能静默换到邻边。 [曲面编辑器](../../web/src/SurfaceEditor.tsx) · [几何选择契约](../reference/design-conversations.md) |

### 发布镜像的几何复测

隔离 Linux 容器直接调用发布镜像的曲面构造与连续性函数。样件由精确平面及圆弧拉伸面构成。测量使用默认位置容差 0.001 mm 和角度容差 0.1°。 [构造与测量实现](../../server/vibecatia/surface_operations.py) · [测量容差](../../server/vibecatia/inspection_model.py)

| 实测样件 | 观察到的结果 |
| --- | --- |
| 两张 10 × 20 mm 平面，沿 20 mm 边无间隙相接 | 缝合成功，结果是两个面的有效壳。连接检查为 G1 |
| 同样平面的边中间留 0.0001 mm 间隙 | 连接检查在默认位置容差内仍报 G1，缝合拒绝。连接检查的容差与缝合的内核判定需要分别展示和解释 |
| 一侧 20 mm 长边，另一侧是两张面各一条 10 mm 边，位置完全重合 | 三面成功缝合。连续性界面对应状态是「未找到匹配的完整边界」，接口的最小边界距离为 0。现有算法要求两段边近似等长，漏掉一对多接缝 |
| 平面与半径 10 mm 圆柱沿 20 mm 母线相切 | 缝合成功，接合处报告 G1、法向角 0°。跨缝法曲率分别为 0 与 0.1 mm⁻¹，现有接口无法量化这项曲率跳变 |

### 建议新增的端到端验收样件

1. **导入片体缝合和修复。** 导入带受控缝隙、重叠、分段边、反向片及非流形边的 STEP/IGES。分别验证小于和大于设置容差的缝隙，定位失败边。修复仅修改选定片体，实测缝隙和最大形状偏差，冻结的基准面保持原状。
2. **带约束的桥接和补洞。** 从视口拾取两条不共面的边。分别约束 G1 与 G2，验证两端、最差区间及形状无扭转。再用不共面的三边或四边缺口，验证不同边的连续性和补面完整性。
3. **封体、局部修改和交付。** 对修复后壳体先定位剩余开边，补面后生成一个闭合实体。追加孔和布尔操作，测量体积，再导出 STEP 独立回读并复核体积、有效实体数和修订。
4. **多截面造型与修订回归。** 在两条导轨和三个截面上构造外罩，验证导轨偏差及截面对应。更改一个上游截面后重建；去除导轨交点时定位失败且保留上一有效版本。
5. **诊断与持续对话。** 用一对多的接缝验证 G0/G1/G2 区段和最差值位置。将「这条边」与指定支撑面从视口带入对话，修复后回到同一线程检查新版并重开旧版。假定的连续性需由内核复测确认。

### 基线版本的其他核心差距

- **装配和机构。** 已有刚体配合和多级装配。行程检查为一对对象上的单滑动或单转动关节，并在 2–21 个姿态取样。多关节联动、闭环连杆、驱动函数和连续碰撞仍是差距。 [行程输入](../../server/vibecatia/inspection_model.py) · [达索机构设计认证](https://www.3ds.com/edu/skills/certification/associate)
- **工程图与三维标注。** 现有工程图为单页，同一图纸支持至多四个互异类型的视图；关联尺寸覆盖外形宽高和孔径/孔中心坐标。多页、大型图纸上重复剖视、通用边角尺寸以及独立的 3D FTA、语义 PMI 仍需补齐。 [工程图数据模型](../../server/vibecatia/drawing_model.py) · [CATIA 3D FTA](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-3d-functional-tolerancing-and-annotations-2-fta_g6WGTlSlT1ii20jkZdd6sQ)
- **钣金。** 现有模型是等宽板段按顺序折弯，支持孔、避让及工艺补偿。多边分支法兰、翻边间角接、冲压特征和复杂轮廓展开仍缺。 [钣金数据模型](../../server/vibecatia/model.py) · [达索机械设计认证](https://www.3ds.com/edu/skills/certification/professional/mechanical-designer)
- **交换与专业模块。** 独立产品通过 STEP、IGES、DXF 交换几何及工程图，通过自有项目包恢复约束草图、公式、装配配合和工程引用。各专业工作台的功能和工程样件见下文。 [项目与交换格式](../reference/project-package.md)

该基线增加了线性驱动树、平面四杆闭环、保守的整段碰撞检查、多页图纸和投影边尺寸、三类三维制造标注、多边法兰和局部圆形压凸。一般多闭环、非线性动力学、Class A 自由曲面编辑及 G3、材料成形分析分别使用对应的工程验收样件。 [机构、图纸接口](../reference/project-documents.md) · [工程验收](../quality/product-e2e-requirements.md)

## 横跨工作台的功能

**修改和恢复。** 文档树能显示依赖、受影响范围和当前版本。可重算的修改产生新修订，候选失败时保留上一有效版本。重新打开项目后能复现参数、选择引用、装配和图纸结果。

**Agent 和手工协作。** 用同一套原生建模命令执行自然语言与手工操作。首发 Agent 验收覆盖草图和零件创建、多轮局部修改、装配约束、测量、干涉检查、工程图或导出任务，并验证失败恢复。逐项记录 Agent 解析到的目标、依据的修订、已执行命令和几何结果。模型不可用时，浏览器仍可完成手工建模与交付。

**发布和交换。** 首发使用浏览器访问 Linux 服务端。复用 PostgreSQL、S3 和 Redis，项目权限、修订、任务和导出文件保持明确归属。功能验收包括打开、编辑、保存、刷新恢复、权限检查和指定修订下载。 [总体设计](../product-design.md) · [基础设施复用](../operations/infrastructure-reuse.md)

## 首发对标用例

这些用例用于发现工作台边界及跨模块断点，实际执行时按样件补充尺寸、允许误差和第三方回读结果。

| 用例 | 操作与预期 |
| --- | --- |
| 约束与特征重建 | 从参数草图生成安装板和四孔阵列，修改孔距及厚度。驱动尺寸改变几何，参考尺寸随之更新。注入冲突后定位反例，已提交模型仍可打开 |
| 上下文与版本 | 调整电机发布的安装孔位，重建底座、装配配合及工程图。固定版本的实例保持原结果，跟随更新的引用到达目标版本。构造循环引用或命名冲突时可诊断和修复 |
| 替换与 BOM | 用同接口型号替换一个电机实例，保存层级和有效配合。核对 BOM 中的件号、数量和对应实例，未解析配合有定位记录 |
| 规则与模板 | 用同一个支架模板绑定两套安装面和孔距，切换配置并重算。输入错单位、越界或循环表达式时能定位规则，原配置可恢复 |
| 曲面闭合 | 修改外罩的引导曲线，重新放样、裁剪、缝合与加厚。复测局部接合连续性，并核对下游安装边界和有效实体数 |
| 钣金折弯与展开 | 变更板厚和折弯补偿表，在受支持的展开区开孔。复核折叠视图、展开长度、折弯线、折弯方向和 DXF |
| 工程图关联 | 制作带剖视、孔标注、公差、件号和明细表的图纸。上游孔径修改触发更新，稳定锚点保留，失效标注提示重绑，PDF 与 DXF 对应同一修订 |
| 干涉与行程 | 检查两个组件的干涉、接触及有间隙三种位置。以给定转角或行程读取姿态并定位冲突组件与间隙，比较同坐标系下两版实体的新增和移除几何 |
| 静力与结果版本 | 用有参考解的悬臂梁运行静力分析，记录网格与结果差异。修改截面后旧结果仍对应旧版本，新分析按新几何重新运行 |
| 几何交换与再编辑 | 读入带多个层级与变换的 STEP、含未缝合边的 IGES。核对单位和结构、诊断文件问题、追加特征并交换回读 |
| Agent 与恢复 | 用自然语言生成安装板，手工改厚度，再让 Agent 改指定四孔。插入一次过期候选和一次求解失败，检查重新预览、保存恢复与撤销 |

## 专项工作台的演进

开放边支持 G3 桥接和曲率变化率诊断，测量保留最大差值及样点位置。闭环机构联合求解驱动和从动关节，浏览器可定位连续行程中的干涉位置。Class A 裁剪面匹配和区域编辑由 E57 样件验证，空间闭环的区间检查由 E58D 验证。 [Class A 工具](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-icem-shape-design-center-icm_KdxuUI1HRley97kxCN6w8A) · [E53–E67 验收设计](../quality/product-e2e-requirements.md#其余-catia-对标差距的-e2e-设计)

机构可保存反向关键点和分支初值，在新修订重新检查。零件制造标注可导出带顺序基准关系的 AP242。装配关联尺寸同样可执行斜向尺寸与共用角度偏差的最坏公差叠加，失效的发布平面可重绑。滑块接触与热响应可在固定装配修订上复算并下载。 [验收设计](../quality/product-e2e-requirements.md#其余-catia-对标差距的-e2e-设计)

覆盖件工作流支持保留裁剪的样条升次、插节点和精确 UV 重参数化，对单条裁剪边进行偏差受控的局部替换，并构造三个相邻面之间的切向圆角。四边补片支持曲边投影、各裁剪边独立的 G2 或 G3 约束，以及使用共同参数域的多片构造。对已有曲面可按坐标轴施加连续变形场，保留多段裁剪边、孔和投影重叠的曲面，校验全部共享接缝和解析位移上界。主要支撑面类型为平面及非周期有理样条。 [达索曲面细化范围](https://www.3ds.com/products/catia/design-styling/surface-refinement) · [达索多面变形](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-freestyle-optimizer-2-fso_ncGVdW0ARxmIxFcpvAeTmQ) · [E57 验收](../quality/product-e2e-requirements.md)

钣金支持法兰角接、定向板材、回弹估算和椭圆压凸。装配端口可生成管道与分支电缆，按障碍实例复查净距，输出总装管线实体和布线表。平面与圆柱复材可分区铺设、错位减层及展开。直开模可生成分型线、两半模与直线侧抽芯。轴向钻孔与定深铣削可检查残料、过切、装夹冲突及 G54 行程，输出 LinuxCNC 程序。工程图支持成员会签、撤权检查、版本化发布规则、审计与冻结交付。 [E61–E67 验收](../quality/product-e2e-requirements.md) · [达索产品发布](https://3dswym.3dexperience.3ds.com/wiki/3dexperience-platform-user-s-community/enovia-product-release-engineer_AFXG8XI5RP2UjWA2trxaWQ)

管路和分支线束可使用带线号与逻辑端口的连接示意图。每个线号关联总装中实际的实例、端口与路线，交付有固定修订的 SVG 和 JSON。接头、净距或线芯不符合要求时，定位受影响线号并重绑三维几何。 [达索从二维示意图到三维管路](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/3d-piping-3d-design-from-2d-schematic_0VnXEZwXTgSHKHmmKpIAxA) · [E63C / E63D 验收](../quality/product-e2e-requirements.md)

专项样件覆盖板材拉伸成形、管路与分支线束、双曲率复材铺放、自由曲面分型及连续开模、曲面型腔粗精加工与五轴刀姿、跨项目变更及生效配置。旋转多闭环、三维大变形接触和 Class A 多片过渡使用各自的独立验收条件。 [专项验收](../quality/product-e2e-requirements.md#其余-catia-对标差距的-e2e-设计)

模具工作台可用斜向平面或裁剪曲面分型，支持斜退抽芯、分阶段互锁及同阶段多部件的连续平移检查。开模程序显示实际样点与样点间的首次干涉位置。一般旋转闭环为机构工作台的 E58D。 [达索滑块和斜顶运动验证](https://3dswym.3dexperience.3ds.com/post/catia-user-community/watch-the-replay-catia-mold-tooling-designer-mtg-mod-what-s-new-r2025x-fd01_WWzKUPOsTRe0GI9PRBH3Rw) · [模具验收](../quality/product-e2e-requirements.md)

总装 AP242 支持底层零件的语义标注、跨叶实例共面基准、圆柱基准及其材料边界，也支持多目标孔位置度和三行复合公差框。工作台可为同一装配保存不同相机与可见标注，STEP 一并交付。更换来源须重新绑定。单轴接触可由设计对话发起，连续消息引用前次输入，旧消息仍按固定修订下载。三维有限形变接触支持力控夹紧、摩擦滑动、顺序传热、两级网格和应变超限定位，E59E 在双浏览器对照独立的六面体模型。 [达索总装功能标注](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-3d-tolerancing-annotation-designer_y-r0xTSMQkaCwVWHJXyQMw) · [对标验收](../quality/product-e2e-requirements.md)

复材铺层支持双曲率样条模面、导轨约束、经纬向铺放能量、滑移及局部折皱估计。分区切口可输出独立裁片，相邻等高铺层可建立连续的实体搭接。球面铺放支持解析几何应变和纤维偏转。剪切、应变和折皱仅在指定材料与铺放假设下评估，超限位置可定位到具体层和空间位置。 [达索复材制造流程](https://blog.3ds.com/brands/catia/composite-design-to-manufacturing/) · [对标验收](../quality/product-e2e-requirements.md)

固定轴自动型腔加工从选定底面取得内外轮廓，支持带岛轮廓粗加工、侧壁精加工和原生圆弧 NC。曲面型腔工作流从 +Z 方向可达的自由曲面生成球刀粗精加工，可追加 XYZAC 联动刀姿，按实际转台运动学验证行程、刀柄、夹具、余料和过切。当前机床后处理对应 LinuxCNC 的 XYZAC 双回转台。 [E66A–E66E](../quality/product-e2e-requirements.md)

发布会签可为指定装配配置定义日期和序列区间，并用这两个条件解析冻结交付。跨项目共用件升版可发现受直接实例和多级发布基准影响的工程图。各项目采用目标修订并依自己的规则审核，以同一事务冻结。联合清单可核对各项目固定修订、衍生引用链及交付包校验值。跨项目零件分支可按字段合并，派生引用需要用户确认。组间规则将互斥选项解析为实际装配结构，冻结交付保留合并及配置审计记录。 [达索配置管理](https://www.3ds.com/products/enovia/configuration-management) · [对标 E2E](../quality/product-e2e-requirements.md)

非平行转轴的闭环可用区间证明检查两条分支的连续间隙，并定位离散样点之间的干涉。对超限、奇异点和证据不足的区段报告行程范围。 [达索 DMU 运动学](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/dmu-kinematics-simulator-2-kin_5TFJgAkXQbuBy3zwMAj1dg) · [E58D](../quality/product-e2e-requirements.md)

- **高级造型与行业几何。** Class A、复杂自由曲面、模具与冲压、复合材料铺层等按行业场景单独规划。 [CATIA V5 产品范围](https://www.3ds.com/products/catia/catia-v5)
- **3D 工程标注与验证。** 3D FTA、完整 MBD 与语义 PMI、综合公差分析、复杂机构运动及连续扫掠碰撞需要各自的交付样件。 [3D Functional Tolerancing and Annotations](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-3d-functional-tolerancing-and-annotations-2-fta_g6WGTlSlT1ii20jkZdd6sQ) · [Product Synthesis](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/product-synthesis-solutions_fOcpbazWS1OqiDOKZcaKXA)
- **专业仿真与制造。** 装配接触、非线性、热和动力响应、加工刀路、线束和布管属于专业工作流。企业 PLM、配置管理和发布审批另行对标。 [CATIA 分析产品](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/analysis-solutions_1WaSA7vvS1qbL9D4vj89yA) · [CATIA V5 产品范围](https://www.3ds.com/products/catia/catia-v5)
