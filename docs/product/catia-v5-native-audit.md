# CATIA V5 原生设计能力复核

2026-11-28。对照基线为 VibeCATIA 的 `ea4e4e3` 和 Linux 镜像 `37ceb76bed9d`，验收范围是 E01–E67 的工程样件。在该版本中，安装板可打沉孔、装配可算配合、工程图可出剖视，“三块板合装钻孔，底板攻丝，阶梯剖视出图”的完整任务仍有缺口。首轮复核据此新增了 27 组待验收任务。下文按版本列出后续已交付部分。 [验收记录](../quality/implementation-status.md) · [场景与判据](../quality/product-e2e-requirements.md#v5-原生能力复核的验收场景)

浏览器对话的验收还包括设计中断后续写。E02A–E 把同一份零件、总装和图纸放入草稿，检查跨窗口恢复、选区随修订更新及真实模型只修改目标工位。几何能力覆盖仍按下表的各工作台和实际工件核对。 [中断恢复判据](../quality/product-e2e-requirements.md)

达索的 Healing Assistant 还覆盖全局与局部接合、几何间隙检查、小边处理和变形约束。VibeCATIA 的 E42A–D 针对其中的开口定位与填补，另外验收在选中开口后让 AI 继续修改、从原支撑面恢复裁剪窗口以及 STEP 回读。E42E/F 的小边处理验收覆盖按弧长阈值清理同域短边，并保留指定的定位边。E42H/I 针对一种多面整体修复，使用直线接缝和一条冻结定位边控制连通壳的变形，并限制整个片体的位移。多条独立冻结边、任意曲线接缝的局部变形，以及分支自由边自动分区仍需独立工件。 [达索 Healing Assistant](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-healing-assistant-1-ha1_NHm37FoeQi2lRkMawdIUKg) · [局部修补契约](../reference/model-api.md#按开口修补片体)

## 基线与口径

九组机械设计缺口表保存 `ea4e4e3` 的首轮结果；专项工作台表按后续已验收工件更新。E68–E76 的首个工程样件均已通过浏览器验收，包括倾斜草图、螺纹和变半径圆角、中性文件特征识别、同源夹具工作位、装配孔、生产图纸、自由曲面、512 实例大装配及跨文档对话。E71 已验证按数值设置工作位，也验证了外部止挡面驱动内部夹爪。[各版实测记录](../quality/implementation-status.md)

E77 后续已完成平面折线驱动的矩形空心型材、斜切、指定焊长的内角焊缝、切割清单及图纸更新。空间分支节点、其他型材截面和其他焊接工艺需各自样件验收。 [焊接机架实测](../quality/implementation-status.md#矩形型材焊接机架)

E78 已验证中性 STEP 等厚直壁件的壁与折弯识别、局部展开打孔、折回、展开图交付及局部变厚诊断。E78A/B/C 扩展至有厚度的圆柱卷壁，分别量测成形内外径、中性层下料、关联圆边以及修改 K 因子后的旧修订。E78D/E 增加跨起缝的矩形贯穿窗口，要求在旧、新两版的切割文件和成形体中独立核对位置。E78F/G/H/I 增加光滑圆锥台料斗，核对法向板厚、两道实际料口、精确圆弧下料，以及跨轮对话中两次三维拾取的顺序和关联。E78J/K/L 增加整圆外缘及孔口曲边翻边，分别验证成形几何、等厚体积毛坯和仅生成成形件。方圆过渡、折线压弯料斗、沿非圆边的法兰及任意形状的卷壁开口仍需独立工件。 [卷壁实测](../quality/implementation-status.md#卷壁的成形实体与中性层下料) [折弯板实测](../quality/implementation-status.md#从中性-step-识别折弯并局部展开加工) · [展开验收场景](../quality/product-e2e-requirements.md) · [达索钣金参数与关联图纸](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-sheetmetal-design-1-sm1_IUknWOluSS6nOdchWlXrgQ)

E79 已验证两片 XYZ 扫描配准、清理、定位坏区、重拟合圆柱面、STEP 交付和项目包恢复。E79C/D 扩展至矩形投影域上的双曲率外板，第三测站的点号能定位到偏差位置。扫描网格修补、自动分片、带悬垂的多片自由曲面仍待开发。 [圆柱扫描](../quality/implementation-status.md#两片扫描的配准拟合与交付) · [双曲率外板](../quality/implementation-status.md#双曲率扫描外板与第三测站)

E80 已验证规则四边形笼的镜像造型、局部加密和截面挤出。E80C/D 的三叉手柄有四个五价顶点，能单独调整一段棱的硬折痕或半锐度，从一个自由笼面挤出第四分支。修订保存控制笼，STEP 交付封闭实体。开口笼、混合面拓扑和非常规顶点处的曲率连续性仍需独立工件。 [规则手柄](../quality/implementation-status.md#对称细分控制笼手柄) · [分叉手柄](../quality/implementation-status.md#三叉手柄的局部折痕和第四分支)

E81 已验证齿数驱动的传动副、拆装次序、中途干涉、反向转出的净距与扫掠体 STEP 回读。E81C/D 已验证可转动翻盖、导销和抽屉的同步维修轨迹。E81E/F 扩展到偏心锥阀芯和平行转轴，真实对话继承所选阀芯，在后续消息中反向原有检修轨迹。锥面的斜轴旋转、任意自由曲面的旋转包络和齿面物理接触仍需独立工程样件和实现。 [齿轮传动](../quality/implementation-status.md#齿轮减速与拆装扫掠体) · [协同拆装](../quality/implementation-status.md#翻盖导销和抽屉的同步维修) · [偏心阀芯](../quality/implementation-status.md#偏心锥阀芯的拆装轨迹)

E82 已比较两种矩形截面宽度、三种厚度的六个支架，在应力限制下选出最低质量可行项。验证包括规则重跑、超限与建模失败诊断、独立配置，以及对话连续建立试验并采用获选配置。跨零部件的规则集、连续变量优化和有限元驱动的目标函数仍待开发。 [支架试验实测](../quality/implementation-status.md#支架截面的六组设计试验)

E76D–H 补充跨修订的对话引用修复和视口边线拾取。按原序逐项核对 B-rep、NURBS 材料点、装配实例和图纸尺寸，被删除或更换的对象由用户在新修订中重选。[跨修订验收](../quality/product-e2e-requirements.md)

E76C 在零件工作台选中曲面后将其交给设计对话。先查询实测面积，再引用上一轮的面生成下料文件。零件修订、所属特征、投影点和法向用于复核引用。 [工作台选面](../quality/implementation-status.md#从零件工作台把非平面带入连续对话)

E83 已验证零件的圆柱轴线基准、圆跳动、全跳动和圆柱度，以及语义 AP242、工程图关联提取和失效引用修复。组合基准轴、锥面跳动和斜视图提取仍需用例。 [阶梯轴实测](../quality/implementation-status.md#阶梯轴的三维和二维制造标注)

E84 已验证带加强筋的薄壁壳体、双板模架、两根顶针、导柱、转弯冷却孔和浇注通路。首件含 13 个可在 STEP 中单独识别的实体。模架可以按指定件号输出，工程图明细关联零件修订。 [模架实测](../quality/implementation-status.md#薄壁壳体模架与顶出校核)

E85 已验证三层曲面铺贴的逐层 PDF、带纤维方向和靶标的三维 DXF，以及车间投影数据校验。工装重新定位后，可以区分整体配准变更和单层裁片改动。 [铺贴交付实测](../quality/implementation-status.md#三层铺贴手册与工装配准)

E86 已验证空间线束在钉板上的等长展开、分支摆向与接头联动。 [钉板实测](../quality/implementation-status.md#空间线束的等长钉板)

E87 已验证矩形薄梁的壳网格、弯曲模态与阻尼扫频，修改零件后可复现原修订结果。 [薄梁实测](../quality/implementation-status.md#薄梁的壳模态与谐响应)

E88 已验证阶梯轴外圆、开槽、切断和卡爪干涉修复，支持从历史修订独立回读车削程序。 [车削实测](../quality/implementation-status.md#阶梯轴车削与卡爪干涉)

E89 已验证从空白二维布局放置复用细部、由实例孔驱动空间基准及其他零件的钻孔、回读带尺寸的 DXF。 [二维布局实测](../quality/implementation-status.md#独立二维布局驱动空间定位)

E90 已验证壳体双材质、版本化摄像机和灯光、Linux 产品图像导出及真实对话变更。 [壳体实测](../quality/implementation-status.md#壳体的双材质外观评审)

E91 已验收两种人体尺寸下的阀门维修可达性与视线，能区分臂长、关节限位、首次运动碰撞和视线遮挡。 [维修姿态实测](../quality/implementation-status.md#两种臂长下的阀门维修与视线)

E92 已验收企业目录发布、安装孔实测选型、修订固定的原生螺钉和 BOM 主动升级。 [紧固件实测](../quality/implementation-status.md#机柜安装板的企业紧固件选型)

E93 已验收按实例批准外形、接口和标注后生成供应商包，独立收件方用公开接口完成配合，内部完整包可继续改型。 [交付包实测](../quality/implementation-status.md#带公开配合面和公差的供应商包)

E94 已验证骨架、主面及修边的嵌套集合，同一导线驱动两个曲面。调整有序成员前可查看影响，循环会被拦截，合法移动后的面、边及发布接口可从接收工程重新定位。E68–E94 共 27 组首件均有工程验收记录。仍待验证的命令和适用工件，见下列各领域的具体边界。 [混合零件实测](../quality/implementation-status.md#骨架主面和修边几何集)

本轮从达索公开的 V5 产品目录反查七个领域，核对本地文档模型、内核操作、浏览器入口、对话选区、测试源码及运行中服务的 OpenAPI。P1/P2/P3 在官方目录里是产品层级，本文的“优先”只表示对 VibeCATIA 用户主流程的影响。各版本、配置和选件的命令集合不同，本轮按工程任务对标，未计算整个品牌的功能覆盖率。产品继续独立部署在 Linux 上，全部验收使用自建样件、自有项目包及中性文件。 [V5 产品范围](https://www.3ds.com/products/catia/catia-v5) · [独立产品边界](../decisions/0007-standalone-cad-exchange.md)

| 官方产品领域 | 本轮重点反查的能力 |
| --- | --- |
| [机械设计][mechanical] | Sketcher、Part Design、特征识别、装配、关联与交互制图、FTA、焊接与型材、薄壁成型件、钣金、模具与复材 |
| [曲面与造型][style] | GSD 线框和曲面、FreeStyle/ICEM、细分造型、扫描重建、外观渲染和白车身专项 |
| [数字样机与知识工程][synthesis] | 空间检查、运动副、拆装、轻量化、人体工学、规则与参数优化 |
| [设备与系统][systems] | 电气、管路、二维示意与三维布置、制造展平、风管、线槽、设备占位及工厂布置 |
| [工程分析][analysis] | 零件和装配分析、壳与实体网格、模态与动态响应 |
| [制造加工][machining] | 钻铣、曲面多轴、车削、多滑板及机床定义与验证 |
| [数据基础与交换][infra] | 中性精确几何、可编辑工程历史、结构和属性的选择性交付 |

连续设计对话另设可复现工件。E42B 用同一根矩形管从开口检查走到补片、封体和 STEP 交付，通过历史视图核对三次修订。E42G 在同名母件、子件曲面之间切换，检查回复对应的零件和修订。行业曲面覆盖程度仍按下方专项逐项验收。 [连续对话验收表](../quality/product-e2e-requirements.md#发布场景)

## 工程试用范围与排期估算

2026-11-28 估算，按一条开发与验证线持续推进。当前本地工作台已经可以试用具体验收过的工件。面向机械设计人员的试用版按再投入约 3–6 个月估算，范围包括零件、自由曲面、装配、工程图，以及从连续对话到中性交付的完整修改流程。排期的主要不确定性是新工件上的几何失效、跨文档引用变化和真实模型的规划错误。每次扩展适用范围，都需要在相应操作和中性文件中重新量测。

| 验收对象 | 进入工程试用前要验证的任务 |
| --- | --- |
| 零件与曲面 | 用独立来源的模型验证导入、识别、尺寸改型和重新导出。曲面覆盖跨多支撑的闭合边链、接缝两侧的连续性和歧义输入后的修复。 |
| 装配与图纸 | 在同源子装配的多个实例间选定目标，改型后核对配合、运动干涉、关联工程图、尺寸及明细。对复杂曲面运动件分别验证碰撞和净距，保留可重现的旧修订。 |
| 连续对话与交付 | 机械设计人员用自己的措辞和非预制工件，完成从视口选面或边、跨轮修改到 STEP 或图纸交付。在 Linux 部署上用两种浏览器复查执行结果、失败恢复和项目重开；收集试用中出现的工件回归。 |

覆盖 CATIA V5 大部分原生工作台是多年规模的开发目标。行业曲面、加工、仿真、复合材料、线束等专项还需要各自的目标零件、容差和交付验证；尚无依据给出覆盖这些工作台的可靠完工日。功能清单和样件编号用于跟踪能力范围，工期按剩余工件的复杂度修订。 [专项差距](#专项工作台与其余差距) · [逐版本实测](../quality/implementation-status.md)

## 首轮复核的九组机械设计缺口

E68 的斜面长圆槽及椭圆现已通过独立 STEP 量测和双浏览器改型验收。 [样件和支持范围](../quality/implementation-status.md#斜面长圆槽椭圆和选区自动标注)

E74 的螺旋变截面与带孔周期曲面已有浏览器和中性文件回读证据，包含重新编辑、越限回退和跨接缝偏导数复核。 [样件和支持范围](../quality/implementation-status.md#螺旋线分站扫掠及带孔周期面)

E70 已通过无历史板件的孔与矩形盲腔识别。双浏览器完成分离和相交两种布局，真实模型也从 STEP 出发，先改孔，再在下一轮只改腔深。 [识别样件及测量](../quality/implementation-status.md#无历史-step-板件的孔和矩形盲腔)

| 验收组 | 用户要完成的任务 | 基线 `ea4e4e3` 的实现与缺口 |
| --- | --- | --- |
| E68 草图 | 在斜面上创建长圆槽，保留相切，自动补齐剩余驱动尺寸 | 已有点吸附、自动水平/垂直、手工相切和自由度反馈。求解草图的独立图元只有线、圆、弧、样条。缺长圆槽预定义轮廓、原生椭圆和选区自动标注。 [草图契约](../../server/vibecatia/model.py) · [交互](../../web/src/SketchEditor.tsx) · [达索零件设计][pd] |
| E69 零件细节 | 在选中面建有底孔深、有效螺纹深及螺距的螺孔，将孔标注交给制图 | 已有盲孔、贯穿孔、柱形沉孔、锥形沉孔和标准螺钉参数。`Holes` 仅表示几何与孔座。普通实体边圆角也只有一个尺寸，曲面过渡中已有的变半径能力无法作为实体边圆角使用。 [零件契约](../../server/vibecatia/model.py) · [标准件](../../server/vibecatia/standard_parts.py) · [达索零件设计][pd] |
| E70 无历史实体再设计 | 收到 STEP 后，把原有孔和型腔识别为可独立改尺寸的本地特征 | 当前可回读 B-rep、选取真实几何并在导入特征之后追加操作。未找到将已有孔、型腔识别并重构为带依赖的原生特征树的用户入口。 [导入](../../server/vibecatia/source_import.py) · [交换 E2E](../../web/e2e/exchange.spec.ts) · [达索 FR1][fr1] |
| E71 柔性子装配 | 装入同一只夹具两次，左夹具张开 10 mm，右夹具张开 30 mm，各自受上级配合驱动 | 已有层级、复用、刚体变换、配合和机构。求解先完成子装配，再放置整体。实例没有内部自由度覆盖。修改源定义或移动整个实例，都无法表示这两个独立工作位。 [实例模型](../../server/vibecatia/assembly_model.py) · [求解顺序](../../server/vibecatia/assembly.py) · [V5 装配认证范围][cert] |
| E72 装配级加工 | 从总装选三块板同钻，一次定义上板沉孔、中板通孔、下板攻丝，并指定受影响实例 | 装配文档有实例、配合、机构、路线和标注，缺装配级切除特征、作用对象清单及向零件传递的选择。已有发布基准和零件内开孔可参与上下文设计。 [装配契约](../../server/vibecatia/assembly_model.py) · [达索装配设计][assembly] |
| E73 生产图纸 | 让剖切线跨过错位的孔，生成阶梯剖视；对斜面生成真形辅助视图 | 当前七种视图可制作普通投影、剖视、局部放大、展开等。剖视用 XY 平面及高度，缺多段剖切线、按斜面定向的辅助视图、局部剖和断裂视图。现有 PDF/DXF 交付流程可复用。 [视图定义](../../server/vibecatia/drawing_model.py) · [实际投影](../../server/vibecatia/drawing.py) · [达索制图][gdr] |
| E74 线框与自由曲面 | 用可改节距的螺旋线驱动扫掠，或跨周期接缝调整有孔外壳并验形 | 缝合、修复、G2/G3 桥接、控制网和四边补片已有专项。空间曲线由点列、Bézier、样条或 NURBS 定义，缺参数化螺旋线及任意截面规律的自适应扫掠。区域变形代码明确拒绝 U/V 周期 B 样条，限制针对这一操作。 [曲面构造](../../server/vibecatia/model.py) · [区域变形](../../server/vibecatia/surface_region_deform.py) · [达索 GSD][gsd] |
| E75 大装配与简化表示 | 只加载装配外形，定位并精确编辑一个深层实例，同时保持全装 BOM | E29 使用 120 个叶实例。每个装配文档最多 64 个直接实例，服务在遍历中累计全部展开组件，超过 256 个就拒绝。缺可保存的轻量/精确表示切换和外包络交付，这是可打开的装配规模与数据表达的功能限制。 [装配装载](../../server/vibecatia/assembly_api.py) · [E29 样件](../../web/e2e/assembly-occurrences.spec.ts) · [达索 DMU Optimizer][dmo] |
| E76 跨文档连续对话 | 一条消息同时指向零件面、装配中指定夹具和图纸尺寸，下一轮只改其中一个 | 已有真实面、边、点和组件选区，消息固定修订，装配命中可解析叶实例路径。单条消息只能带一个零件或一个装配的显式选区，无图纸尺寸选区。此项源于 VibeCATIA 的 AI 产品要求。 [消息契约](../../server/vibecatia/conversation.py) · [真实对话用例](../../web/e2e/conversation-geometry.spec.ts) |

建议首个贯穿件采用“双夹具三层钻模”。从选面建孔、装配内分配工作位，一直做到两页图纸及工程包回读，优先覆盖 E69、E71、E72、E73、E76。这里每个建模动作都会改变下游可量测的孔、装配位置或图纸内容。 [验收场景](../quality/product-e2e-requirements.md#v5-原生能力复核的验收场景)

## 专项工作台与其余差距

中栏列出已用工程件验证的操作，右栏列出仍需实现或须扩大验收范围的任务。

| 验收组与领域 | 已验证的工件与能力 | 仍待覆盖的工件与能力 |
| --- | --- | --- |
| E77 结构型材与焊接 | 平面骨架驱动矩形空心型材、斜切、指定焊长的内角焊缝和出图切长表。 [焊接机架](../quality/implementation-status.md#矩形型材焊接机架) | 空间分支接头、更多截面族和焊接工艺。 [机械产品目录][mechanical] · [Weld Design][weld] |
| E78 钣金生产 | 中性 STEP 等厚三壁件识别折弯，局部展平打孔、折回及交付展开图。 [折弯板](../quality/implementation-status.md#从中性-step-识别折弯并局部展开加工) | 圆柱卷壁的参数化展开与折回已有 E78A/B/C。E78D/E 验证卷板上跨起缝的矩形切口。光滑圆锥台料斗采用法向板厚和中性层扇形展开。整圆外缘及孔口翻边可检查板厚、圆环弯曲面和自由边周长变化。折线压弯料斗、方圆过渡、非圆边法兰、错台和曲线窗口仍需制造工件。 [钣金实现](../../server/vibecatia/sheet_metal.py) · [Sheetmetal Production][sh1] · [航空钣金][asl] |
| E79 扫描逆向 | 多站 XYZ 配准、去飞点、圆柱与双曲率面拟合、独立测站偏差定位和 STEP 交付。 [外板](../quality/implementation-status.md#双曲率扫描外板与第三测站) | 扫描三角网格修补、自动分片及带悬垂的多面重建。 [导入格式](../../server/vibecatia/source_import.py) · [达索扫描与曲面重建][scan] |
| E80 细分造型 | 规则笼可局部加密与截面挤出。三叉手柄可编折痕、移动顶点和挤出第四分支，STEP 为封闭实体。 [分支笼](../quality/implementation-status.md#三叉手柄的局部折痕和第四分支) | 开口控制笼、混合面拓扑和非常规顶点处的曲率连续性。 [曲面模型](../../server/vibecatia/model.py) · [造型目录][style] |
| E81 数字样机与机构 | 传动、多个组件协同拆装、干涉与净距、偏心阀芯的扫掠体回读。 [维修轨迹](../quality/implementation-status.md#偏心锥阀芯的拆装轨迹) | 锥面的斜轴旋转包络、任意曲面旋转件和齿面物理接触。 [运动副契约](../../server/vibecatia/inspection_model.py) · [Fitting Simulator][fitting] · [Kinematics][kin] |
| E82 知识工程 | 参数规则、配置、离散支架试验和最低质量可行项选取。 [支架试验](../quality/implementation-status.md#支架截面的六组设计试验) | 跨零部件规则集、连续变量优化及有限元驱动的目标。 [知识工程实现](../../server/vibecatia/knowledge.py) · [Knowledge Expert][kwe] · [Product Engineering Optimizer][peo] |
| E83 三维制造标注 | 轴上的圆跳动、全跳动、圆柱度、AP242 语义与工程图关联提取，含修复失效引用。 [阶梯轴](../quality/implementation-status.md#阶梯轴的三维和二维制造标注) | 组合基准轴、锥面跳动及斜向视图提取。 [零件标注](../../server/vibecatia/model.py) · [总装标注](../../server/vibecatia/assembly_model.py) · [达索 FTA][fta] |
| E84 成型件和模具 | 首件通过。壳体与功能筋、公制双板模架、平头顶针、冷却孔、浇道与版本明细已验证 | 供应商标准件库、导套/回程机构、多级顶出、热流道和叠层模具仍需专门样件。 [模架的可用范围](../reference/model-api.md#双板模架顶出与冷却) · [机械产品目录][mechanical] · [Mold Tooling Design][mold] |
| E85 复材制造 | 首件通过。已生成与修订关联的贴合轮廓、铺贴手册和工装坐标，能检查旧车间文件 | 多台投影仪拼接、设备专有格式和实机光学误差仍需独立验收。 [中性交付契约](../reference/model-api.md#铺贴手册与工装坐标下的三维轮廓) · [Composites Laser Projection][laser] |
| E86 设备与系统 | 已验收树状空间线束的等长制造展平、钉板图、端子接线表、重叠修复和修订交付 | 多芯共路、闭环线束、风管、线槽、PCB 布置及工厂空间预留仍需行业样件。 [钉板验收](../quality/implementation-status.md#空间线束的等长钉板) · [设备目录][systems] · [Harness Flattening][harness] |
| E87 工程分析 | 已验收等厚矩形板的壳中面、二次单元、模态与线性阻尼谐响应。另有实体静力和装配接触样件 | 任意曲壳、多支承、多材料、多工况间耦合仍需各自的网格、求解与测量样件。 [分析输入](../../server/vibecatia/analysis_model.py) · [专项接触](../../server/vibecatia/nonlinear_contact_model.py) · [分析目录][analysis] |
| E88 制造加工 | 已验收阶梯轴单通道 XZ 车削、卡爪干涉、双刀塔轨迹的连续间隙与排程。已有钻铣、指定机型的曲面五轴程序及回读 | 双通道机床专用同步后处理、通用机床运动链定义和跨机型验证仍缺样件。 [车削模型](../../server/vibecatia/turning.py) · [加工目录][machining] |
| E89 独立二维设计 | 已验收独立布局、参数化孔组与多边形、细部复用、放置尺寸、三维关联基准和修订版 DXF | 任意二维曲线细部、多视图间的投影与约束传播仍须单独验收。 [独立布局](../../server/vibecatia/layout_view.py) · [达索 V5 二维布局](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-2d-layout-for-3d-design-1-lo1_KAyWcJZCSOqMzIeVHGwqcw) |
| E90 外观评审 | 已验收装配双材质、局部平面绑定、灯光与相机持久化、可复现的 Linux 图像导出 | 贴图、环境反射、阴影和全局光照、动画及复杂材质仍需专项样件。 [图像计算](../../server/vibecatia/appearance.py) · [实时渲染](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/real-time-rendering-2-rtr_ua9zJx-JQzig60EL7LbqPA) |
| E91 人体工学 | 已验收两组自定义尺寸的单臂限位、连续伸手碰撞、视场与 B-rep 遮挡验证 | 全身多节段姿态、舒适度及力量、动作规划仍需独立工程样件。 [姿态计算](../../server/vibecatia/ergonomics.py) · [原生人体姿态分析范围](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/human-posture-analysis-2-hpa_Zef1pXjOT8qTT4uLdkTgXA) |
| E92 标准件与企业目录 | 已验收带分类和版次的企业内六角紧固件目录、B-rep 实测孔段选型、固化源件与 BOM 升级 | 更多零件族、多级配套件组合、供应商外部目录同步仍需专项验证。 [企业目录](../../server/vibecatia/enterprise_catalog.py) · [达索装配设计][assembly] |
| E93 供应商交换 | 已验收原生外形特征的显式批准、逐实例公开字段和独立接收工程配合 | 成组基准依赖的复合公差、装配上下文加工后的交付和开口内部细节的自动判别仍需专项。 [项目包](../reference/project-package.md) · [Product Data Filtering][df1] |
| E94 混合模型结构与工程复用 | 已验收命名嵌套几何集、有序集直接成员重排、受影响特征及发布引用预览、循环拒绝和工程包恢复 | 子集合与直接成员混排、按阶段替换上游曲面及其中间状态管理仍需独立样件。 [几何集决策](../decisions/0014-hybrid-geometry-sets.md) · [达索 GSD][gsd] |

行业目录还有白车身连接及模板、铸锻件优化、船体分舱与通道、波导、管吊架等独立产品。现有零件、布管及装配样件没有验证这些专项。其需求仍须以相应行业的可交付工件细化，E68–E94 是本轮可定义验收的工作包。 [机械设计][mechanical] · [造型目录][style] · [设备目录][systems]

### 下一轮机械与自由曲面工件

| 功能 | 工件和验收进度 |
| --- | --- |
| 扫描点重建双曲率外板 | 已验证两站拟合、第三站独立检测、修正一个局部飞点、边界裁剪及双三次 STEP 回读。工件可取 XY、XZ 或 YZ 任一基准平面。 |
| 有分支的细分造型 | 已验证选中单段笼棱并在后续对话调整折痕，保留三个固定端口。独立 STEP 回读检查共享边、光滑接缝和分叉顶点附近的法向。旧版可恢复，再从指定面挤出第四端口。 |
| 多组件协同拆装 | 已验证三件装配、两段维修过程，定位相撞实例、段号和段内进度。纠正导销后复查整段净距下界，回读原修订仍能定位碰撞。 |

这三组扩展工件均已有手工操作、真实模型对话和独立几何或轨迹验证。E74C/D 验证了两条开放支撑边上不同弧长位置的人工对应、两侧分别变张力、G2 接合、缝合和 STEP 回读。E74E/F/G 扩展至闭合单边，在偏心接管上验证了从三维视口拾取起缝点、单独移动一端、周期张力和圆管交付；独立椭圆工件验证了跨参数起点的弧长对应。开放边的脊线配对见 E74H/I，跨支撑面的开放边链已由 E74L/M/N 验收。 [开放边实测](../quality/implementation-status.md#按弧长配对的变张力桥接) · [闭合边实测](../quality/implementation-status.md#偏心接管的闭合桥接) · [原生桥接工作流](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-t-Surfaces-Blend.htm) · [分支笼适用条件](../decisions/0015-branched-subdivision.md) · [拆装轨迹计算条件](../decisions/0011-rigid-service-paths.md)

## 本轮验证证据

E74H/I 验证了开放单边之间的脊线配对，可使用第一边、第二边或另一条曲线为脊线。E74J/K 已在闭合脊线上追踪一圈交点，覆盖偏心圆环和起伏的空间样条。直脊线、弯曲脊线、轴向与径向截线、退化诊断、支撑连续性和连续对话回改均有工件。E74L/M/N 已验证四段独立支撑、错开和对齐接头、开放复合边链及逐段 G2。E74O/P 已验证两个闭合复合边链之间的偏心接管，支撑段内可拾取或移动起缝，整圈分片共享截面边。E74Q/R/S 已验证两条开放单边之间的可展直纹面，包括端部释放、整面绝对高斯曲率上界、替换边界和 STEP 交付。E74T/U 已验证开放可展板的二维轮廓、分层下料 DXF 和关联工程图。对话可拾取三维板面并直接说“这个面”，换边后新旧修订的 DXF 可分别回读。导入的双孔开放卷板现支持按实际内外环出下料图，两处非圆孔已通过解析坐标和 DXF 回读。E74X/Y 可在闭合圆筒上拾取切缝，把它移到穿过两个孔的母线并分别交付新旧 DXF；圆锥扇环另有几何回归。E74Z/AA 已在两条开放复合边链之间沿共同脊线建面，换弯脊线后按实际法平面重新定位各支撑接头。E74AB/AC 已在 Chromium 和 Firefox 验证沿周期脊线连接两圈分段侧板、移动起缝并恢复。偏心圆和起伏空间脊线已有独立 STEP 回读，可复核全周分段和首尾共边。自交边界的奇异分支仍需独立工件。 [分段接管实测](../quality/implementation-status.md#沿闭合脊线缝合五张分段侧板) · [分段侧板实测](../quality/implementation-status.md#沿共同脊线桥接两侧分段边界) [闭合套筒实测](../quality/implementation-status.md#带孔闭合卷筒的指定切缝) [带孔板实测](../quality/implementation-status.md#已有面上的双孔卷板下料) [下料实测](../quality/implementation-status.md#可展锥面板的二维下料) [可展板实测](../quality/implementation-status.md#分别释放两端的可展板) · [分瓣接管](../quality/implementation-status.md#两圈五瓣的偏心接管) · [开放直纹桥接](../quality/implementation-status.md#脊线法平面驱动的直纹桥接) · [闭合脊线](../quality/implementation-status.md#闭合脊线上的偏心接管)

- 在基线 `ea4e4e3` 查询服务的公开 OpenAPI，并在当时的 Linux 镜像内运行验证器。六组有效输入均获接受。带孔螺距、阶梯剖视、柔性实例、螺旋曲线、同轮双文档选区、65 个直接实例的六组对照输入当时均被拒绝。后续版本的支持范围按 E68–E76 的工件和交付物核对。 [后续验收](../quality/implementation-status.md)
- Windows 开发环境实跑 40 条既有回归，覆盖约束曲线草图、实体特征、曲面构造/修复、装配定位及图纸回读。隔离 Linux Compose 上，Chromium 与 Firefox 分别通过 E29、E40、E62A/B，共 6 条。E29 查找 120 个叶实例中的重复件并检验超限反馈，E40 修复接缝并量测连续性，E62 验证工程包复原、改型与重出图。 [装配用例](../../web/e2e/assembly-occurrences.spec.ts) · [缝合用例](../../web/e2e/surfaces.spec.ts) · [工程包用例](../../web/e2e/cad-depth.spec.ts)
- 基线版本的 Playwright 收集 16 个文件、226 个浏览器测试项，含同场景的两个浏览器版本。该次复核时 E68–E94 尚在测试设计阶段。复验采用既有镜像与独立 QA 数据库和桶，结束后应用健康正常。QA 启停前后 Docker 镜像 36.49 GB、构建缓存 11.83 GB，C 盘可用空间约 37.021 GB 和 37.019 GB。 [后续各版 Linux 运行记录](../quality/implementation-status.md)

[mechanical]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/mechanical-design-solutions__WVQK5C9Rw-Yaii1sggq7A
[style]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/shape-design-styling-solutions_6L3TYOZdS4Sw9kPtvq5JWg
[synthesis]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/product-synthesis-solutions_fOcpbazWS1OqiDOKZcaKXA
[systems]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/equipment-systems-engineering-solutions_XduAm0M1QRq0wycj3y-g7A
[analysis]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/analysis-solutions_1WaSA7vvS1qbL9D4vj89yA
[machining]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/machining-solutions_pARYeZIrSs-VBqSX2HcbaQ
[infra]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/infrastructure-solutions_5k5PwKX1TDOo6l8WbhWv9A
[pd]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-part-design-2-pdg_wUklCUysT4GXL-WVU4ZrWQ
[cert]: https://www.3ds.com/edu/skills/certification/other-solutions
[fr1]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-part-design-feature-recognition-1-fr1_jiTxzxRqSfah2CnHSpa9mQ
[assembly]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-assembly-design-2-asd_Lx2jW-oPR9qcb3gZNgrKhw
[gdr]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-generative-drafting-2-gdr_zMnLy9wbSG6u6Euasa7Phg
[gsd]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-generative-shape-design-2-gsd_vgfymamHROiaVx-Nf0Ghhg
[dmo]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/dmu-optimizer-2-dmo_0NkuJp9QQ7-Sa77583n9qA
[weld]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-weld-design-1-wd1_-AUYFGDhQ7ubVvuHzco8Bg
[sh1]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-sheetmetal-production-1-sh1_4Zwml64aQ7qbNP9hHIYsSQ
[asl]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-aerospace-sheetmetal-design-asl_OsCcwnwBQ0CIkRiAMo4n6g
[scan]: https://www.3ds.com/fileadmin/PRODUCTS-SERVICES/CATIA/PDF/CATIA-ICEM-Shape-Design-Brochure.pdf
[fitting]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/dmu-fitting-simulator-2-fit__iTuXWGbQ4SPbGz7nx-Qeg
[kin]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/dmu-kinematics-simulator-2-kin_5TFJgAkXQbuBy3zwMAj1dg
[kwe]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-knowledge-expert-1-ke1_aDM19tBjT0G0mookEL7lJw
[peo]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-product-engineering-optimizer-2-peo_jR1Dtn5-TKGEWh-WqPuX2w
[fta]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-3d-functional-tolerancing-and-annotations-2-fta_g6WGTlSlT1ii20jkZdd6sQ
[mold]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-mold-tooling-design-2-mtd_Ot9rlE_9TgiOTiOrXI7h5A
[laser]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-composites-laser-projection-2-cla_FYZfkY2ISQmt4h_joigbUg
[harness]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-electrical-harness-flattening-2-ehf_7rsbQTVuQvGZlk-OWA0iMg
[df1]: https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-product-data-filtering-1-df1_Ixdj8HZTTYaRgrm7UM7lQg
