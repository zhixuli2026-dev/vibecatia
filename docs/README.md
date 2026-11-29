# VibeCATIA 文档目录

从 [产品与技术设计](product-design.md) 了解首版范围和里程碑。进入具体实现时，按下表找到当前规则。文档随项目代码版本管理。

| 位置 | 记录内容 | 当前入口 |
| --- | --- | --- |
| `docs/product-design.md` | 产品边界、模块覆盖、总体架构、质量目标和发布计划 | [产品与技术设计](product-design.md) |
| `docs/product/` | 产品任务、功能需求、现状复核与对标 | [产品形态与功能需求](product/product-review-and-requirements.md) · [CATIA 功能对标](product/catia-benchmark.md) · [V5 原生能力复核与遗漏](product/catia-v5-native-audit.md) |
| `docs/ux/` | 连续设计对话、工作台、选取、确认与交互验收 | [连续设计对话](ux/design-conversation.md) · [现有工作台交互](ux/workbench.md) |
| `docs/operations/` | 构建、部署、升级、回滚和运维诊断 | [Linux 部署](operations/linux.md) · [基础设施复用](operations/infrastructure-reuse.md) |
| `docs/decisions/` | 有长期影响的架构决策与替代关系 | [0001 Linux 优先](decisions/0001-linux-first.md) · [0002 浏览器与服务端架构](decisions/0002-browser-server.md) · [0003 复用 VibeFlow 基础设施](decisions/0003-vibeflow-infrastructure.md) · [0004 固定源修订](decisions/0004-versioned-document-sources.md) · [0005 持久化 CAD 任务](decisions/0005-persistent-cad-tasks.md) · [0007 独立 CAD 和文件交换](decisions/0007-standalone-cad-exchange.md) · [0008 深层装配实例](decisions/0008-assembly-occurrences.md) |
| `docs/architecture/` | 几何运行时、文档模型、事务和模块依赖 | [文档、几何与任务运行架构](architecture/runtime.md) · [持久化设计对话](decisions/0006-durable-design-conversations.md) |
| `docs/reference/` | 记录建模命令、项目格式、Web API 和错误码等接入契约 | [建模输入与接口](reference/model-api.md) · [装配与工程图接口](reference/project-documents.md) · [线弹性静力分析](reference/static-analysis.md) · [原生项目包](reference/project-package.md) · [设计对话接口](reference/design-conversations.md) |
| `docs/guides/` | 将来记录可重复执行的开发流程和用户任务 | [开发环境运行](guides/development.md) |
| `docs/quality/` | 回归样件、功能矩阵、产品端到端测试和发布验收 | [产品级 E2E 测试需求](quality/product-e2e-requirements.md) · [首发验收矩阵](quality/acceptance-matrix.md) · [实现与验收记录](quality/implementation-status.md) |

测站追溯、配准和独立核验见 [0009 扫描核验决策](decisions/0009-scan-validation.md)。镜像控制笼、局部加密和工程曲面转换见 [0010 细分控制笼](decisions/0010-subdivision-cage.md)。

装配传动关系、维修件拆装顺序和连续扫掠体的计算边界见 [0011 装配传动与拆装轨迹](decisions/0011-rigid-service-paths.md)。

支架设计试验的重建、选优及版本记录见 [0012 固定修订的设计试验](decisions/0012-reproducible-design-experiments.md)。

圆柱制造标注的中性交付、工程图更新与重新绑定见 [0013 关联制造标注](decisions/0013-associative-manufacturing-annotations.md)。

混合零件中普通和有序几何集的顺序、稳定选区以及项目包兼容，见 [0014 混合几何集](decisions/0014-hybrid-geometry-sets.md)。

分叉手柄、局部半锐折痕和 STEP 曲面转换见 [0015 分支细分控制笼](decisions/0015-branched-subdivision.md)。

桥接面的弧长位置、对应截面及变张力见 [0016 桥接截面对应](decisions/0016-blend-correspondence.md)，闭合边起缝、周期张力及中性文件回读见 [0017 闭合桥接](decisions/0017-closed-blend-seams.md)。

以直线或曲线控制开放直纹桥接的截面方向见 [0018 脊线法平面](decisions/0018-spine-plane-bridges.md)。

偏心接管的闭合脊线和两侧交点追踪见 [0019 闭合脊线](decisions/0019-closed-spine-tracking.md)。

跨不同支撑面的连续边界、接头配对和分片见 [0020 桥接边链](decisions/0020-supported-edge-chains.md)。

闭合边链的起缝、方向和整圈缝合验证见 [0021 分瓣接管](decisions/0021-closed-composite-rails.md)。

可展直纹面的端部释放、母线求解和整面高斯曲率校核见 [0022 可展面](decisions/0022-developable-ruled-sheets.md)。[可导入的曲面样件](guides/examples/duct-surfaces.vibecatia)

开放可展板的平面轮廓、长度公差、下料文件及图纸关联见 [0023 可展板下料](decisions/0023-developed-cutting-patterns.md)。

圆柱卷壁的中性层长度、平板实体与修订交付见 [0024 卷壁下料](decisions/0024-rolled-wall-blanks.md)。锥形料斗的料口、法向厚度与圆弧交付见 [0025 锥形料斗展开](decisions/0025-conical-hopper-patterns.md)。圆周翻边的成形、等体积毛坯和材料适用范围见 [0026 圆周翻边](decisions/0026-circular-flange-stock.md)。

对话中修复旧版几何与文档引用的决定见 [0027 跨修订选区](decisions/0027-conversation-reference-repair.md)。

未发送消息的私有草稿、工程修订校验和跨窗口恢复见 [0028 对话草稿](decisions/0028-conversation-composer-drafts.md)。

开口定位、按原曲面修补和同源壳合并见 [0029 曲面开口](decisions/0029-shell-opening-repair.md)。短边阈值及冻结边见 [0030 片体短边处理](decisions/0030-short-sheet-edges.md)。

追问壳体开口、比较模型修订，以及从子零件历史视图继续对话见 [0031 开口计数的文档与修订](decisions/0031-revision-aware-shell-inspection.md)。

多面片体的冻结边修复、位移证明及交换文件验收见 [0032 冻结边的片体修复](decisions/0032-frozen-boundary-repair.md)。

## 变更如何入档

1. 在实现差异中找到影响读者的行为。改了产品范围、UI 操作、命令、文件格式或部署条件，就在同一 PR 更新对应正文、示例和验收用例。
2. 用领域规范描述当前做法。其他文档链接到规范，涉及同一指标或参数时引用同一条定义。规范随功能演进，ADR 保留当时的选择和原因。
3. 有兼容成本、长期依赖或跨模块影响的决定写 ADR。文件名用递增编号和主题。记录状态、日期、背景、决定、备选、影响和重审条件。替换时在新旧文档中互相链接。
4. 用可复现证据记录功能回归和几何疑难问题。保留提交版本、运行环境、脱敏样件或固定输入、步骤、预期、实测与产物位置。明确标注规划中的命令和未跑的用例。
5. 发版说明提炼影响用户的改动、迁移步骤和已知限制，链接到对应指南或决策。每篇文档新增或搬移时更新目录并检查相对链接。

## 写作约定

文件名用小写短横线，正文用中文，类名、文件格式、参数名和命令保留原拼写。设计目标、候选方案、已实现行为及已验收结果用文字明确标识。时间、单位、硬件、发行版和版本号随结果记录。

能写入现有规范的内容在原位置补充。一次性排查放在对应 issue 或 PR，具备复现价值的结论再同步到长期文档。
