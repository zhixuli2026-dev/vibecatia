# 开发环境运行

需要 Python 3.14、uv、Node.js 24 和 VibeCATIA 的专用 PostgreSQL 数据库。开发环境通过进程环境提供 `VIBECATIA_DATABASE_URL` 和 `VIBECATIA_ACCESS_TOKENS`。前者是 PostgreSQL 连接地址，后者是身份到访问令牌的 JSON 映射。为每个身份生成不同的随机令牌。数据库角色需要访问自己的库，迁移时还需要相应的建表权限。

在仓库根目录安装依赖并执行迁移。

```sh
uv sync --locked --no-install-project
uv run --locked --directory server python -m vibecatia.migrate
npm --prefix web ci
```

启动 API，另开终端启动开发服务器。将访问令牌输入浏览器工作台。

```sh
uv run --locked uvicorn vibecatia.api:create_app --factory --app-dir server --host 127.0.0.1 --port 8100
npm --prefix web run dev
```

也可以构建 Web 资源，通过 API 进程同源服务页面与接口。把 `VIBECATIA_WEB_ROOT` 设置为 `web/dist` 的绝对路径，再用上面的命令启动 API。

```sh
npm --prefix web run build
```

## 配置自然语言建模

将 `VIBECATIA_MODEL_BASE_URL` 设置为现有模型服务的 Chat Completions 基础地址，将 `VIBECATIA_MODEL_NAME` 设置为部署选用的模型。需要认证时，由部署环境注入 `VIBECATIA_MODEL_API_KEY`。工作台会把当前草稿、用户描述和选中特征发送给该服务。手工工具可独立使用。

在项目右侧打开 Agent，输入零件要求或选中特征后的修改要求。需要补充信息时直接回答追问。Agent 生成的建模方案提供计算后的尺寸和体积，可在视口预览。确认后点击「应用并保存」。已提交修订旁的「方案」按钮用于查看原需求及实际执行命令。

如需运行真实模型集成测试，配置上述模型环境和专用的 `VIBECATIA_TEST_DATABASE_URL` 后运行以下命令。

```sh
uv run --locked pytest tests/test_agent_live.py -q
```

## 验证建模闭环

在工作台新建项目，从安装板模板开始。先预览并保存，再把孔径从 6 mm 改成 8 mm，重新预览和保存。下载当前修订的 STEP。打开已保存项目，检查孔径，再从修订历史恢复第一版。也可从矩形或圆形草图、拉伸及打孔工具手工创建模型。

`uv run --locked pytest -q` 执行几何测试。设置 `VIBECATIA_TEST_DATABASE_URL` 指向专用的临时 PostgreSQL 库后，同一命令还会执行迁移及 API 用例。该测试会在库中创建测试项目。 [接口与模型契约](../reference/model-api.md)

## 运行浏览器 E2E

按 Linux 部署流程启动隔离应用，配置专用数据库、队列和桶。将 `VIBE_TEST_URL` 设为隔离工作台的完整地址，通过环境变量 `VIBE_TEST_OWNER` 注入该环境的测试令牌。用回环 HTTP 或同源 HTTPS 运行浏览器。有真实模型服务的环境可设置 `VIBE_E2E_REAL_MODEL=1` 执行实际模型场景。

在 `web` 运行以下命令。

```sh
npm ci
npx playwright install --with-deps chromium firefox
npm run test:e2e
```

用 `npm run test:e2e -- -g 'E33|E34|E35|E36|E37|E39'` 复验线框曲面与首屏三维视图。测试建项目、修改几何及下载文件均使用应用的正常入口。运行后回收隔离数据库、队列和对象桶。 [产品级测试规范](../quality/product-e2e-requirements.md)

用 `npm run test:e2e -- -g 'E4[0-4]|E4[6-9]|E5[0-2]'` 复验曲面修复和工程工作台扩展。设置 `VIBE_E2E_REAL_MODEL=1` 后运行 `npm run test:e2e -- -g 'E38|E45|E07 E09 E13' --project=chromium`，覆盖真实模型的曲面交付与完整装配主链。

用 `npm run test:e2e -- -g 'E53|E55'` 在双浏览器复验 G3 桥接和通用多闭环。配置真实模型的隔离工作台并设置 `VIBE_E2E_REAL_MODEL=1`，用 `npm run test:e2e -- -g 'E54|E56' --project=chromium` 复验相应的连续对话。

用 `npm run test:e2e -- -g 'E57F|E60D|E67B'` 复验双边刚性修复、总装 AP242 与发布规则。设置 `VIBE_E2E_REAL_MODEL=1` 后用 `npm run test:e2e -- -g 'E59C|E59D' --project=chromium` 验证在连续对话中继承接触输入，以及将三维选中的总装面作为止挡面。

用 `npm run test:e2e -- -g 'E23|E24|E62'` 验收中性文件和原生项目包。E62A/E62B 由应用创建工程并通过浏览器导出、恢复和编辑，采用解析几何核对当前与旧版本。 [原生历史验收](../reference/project-package.md#原生历史验收)

用 `npm run test:e2e -- -g 'E57[GIJK]'` 复验裁剪边拾取、冲突焦点、曲边开口分片、联动偏差和缝合交付。用 `pytest tests/test_surface_operations.py -k 'four_boundary_corner or curved_projected or joint_surface_edit'` 独立回读 STEP 点位和三阶导数。配置真实模型并设置 `VIBE_E2E_REAL_MODEL=1` 后用 `npm run test:e2e -- -g E57I --project=chromium` 检查四条精确边跨轮对话与两版交付。

用 `npm run test:e2e -- -g 'E65[ABC]'` 复验直开模具、侧抽芯和斜向互锁。用 `pytest tests/test_engineering_depth.py -k 'oblique_mold or planar_mold'` 独立回读 STEP 与体积。

用 `npm run test:e2e -- -g 'E64[ABCD]'` 复验精确圆柱展开、减层、球面和样条模面铺放。用 `pytest tests/test_engineering_depth.py -k spherical_laminate` 核对解析剪切角和球壳体积。用 `pytest tests/test_energy_drape.py` 回读 DXF、STEP 和实体搭接。独立材料参考可用 `python tests/woven_drape_reference.py` 复算。

用 `npm run test:e2e -- -g 'E60[DEHIJ]'` 对照继承的零件标注、总装实例标注、复合公差框与具名标注视图。用 `pytest tests/test_engineering_depth.py -k 'occurrence_pmi or ap242'` 核对原生交换几何与语义。真实模型任务设置 `VIBE_E2E_REAL_MODEL=1` 后运行 `npm run test:e2e -- -g E60F --project=chromium`。

用 `npm run test:e2e -- -g 'E66[ABCD]'` 复验钻孔、手工铣削、固定轴有岛型腔与多轴曲面型腔。开启真实模型后运行 `npm run test:e2e -- -g E66E --project=chromium`，核对连续对话选面、只改步深及两版 NC。Linux 原生几何以 `pytest tests/test_engineering_depth.py -k automatic_pocket` 验证平面型腔，以 `pytest tests/test_multi_axis_cam.py` 验证解析曲面、刀路复算及样点间物理轴越程。用 `python tests/machining_curve_reference.py --nc <文件>` 可独立回读曲面样件已交付的 NC。

用 `npm run test:e2e -- -g 'E67[ABCDF]'` 复验会签、版本化规则、联合发布及批次生效。E67C 在两个项目分别审核，推进其中一个图纸基线后验证整组冻结回滚。E67D 用不同访问身份验证两个项目的生效区间，并发冻结后比较实际交付文件。E67F 从浏览器更新两级发布基准、装配和图纸，独立核对联合清单、两份 ZIP 和原生项目包中的固定依赖。

稳定规划回归使用 `node web/e2e/model-fixture.mjs`。同一隔离网络内运行时配置 `VIBE_E2E_FIXTURE_BIND=0.0.0.0`，无需向网络外映射端口。应用的 `VIBECATIA_MODEL_BASE_URL` 指向该服务的 `/v1`，并设置 `VIBECATIA_MODEL_NAME=vibecatia-fixture`。运行 Playwright 时设 `VIBE_E2E_FIXTURE_MODEL=1`。多成员用例另读 `VIBE_TEST_EDITOR`、`VIBE_TEST_VIEWER`，身份名可用相应的 `_NAME` 变量设置。

E19 需要启动脚本下发 `VIBE_TEST_COMPOSE`，指向名称包含随机标识的隔离 Compose 项目。测试只操作该项目的导出 worker，校对同一 API 端口，并对本次中断的任务加快租约到期。该用例按单个 worker 运行。

E18 在模型夹具中复现响应超时及错误几何。另在未配置模型服务的隔离环境设置 `VIBE_E2E_NO_MODEL=1`，用 `npm run test:e2e -- -g E18` 验证同一条对话与手工建模如何续接。

用 `npm run test:e2e -- -g E27` 复验 Linux 联合归档。测试需要已启动的 `vibecatia-qa-<12 位随机十六进制>` 隔离 Compose，专用 PostgreSQL 数据库、S3 桶、Redis 队列及拥有者和查看者身份。设置 `VIBE_E2E_PG_CLIENT_DIR` 指向与源数据库兼容且可挂载的 `bin/pg_dump`、`bin/pg_restore` 和 `lib/` 目录，`VIBE_E2E_NGINX_IMAGE` 指向本机可用的 Nginx 镜像。宿主 OpenSSL 生成临时 HTTPS 证书。按需在 Windows 设置 `VIBE_E2E_WSL_DISTRO` 以使用指定的 WSL Linux 环境。测试在同一镜像的独立目标库、桶和队列运行浏览器读回，结束后回收该次生成的临时资源。 [联合备份与恢复](../operations/linux.md#任务与数据恢复)

## 运行后台导出

根据 `.env.example` 将 Redis、S3 和应用数据库变量配置到 API 与 worker 进程。数据库迁移完成后，开新终端启动 worker。开发机使用宿主可访问的服务地址，Compose 使用共享网络里的服务地址。

```sh
uv run --locked --directory server python -m vibecatia.export_worker
```

用浏览器保存零件，选择 STEP、IGES、STL 或 GLB 后点击导出。在「导出任务」等待成功并下载。刷新并重新打开项目可查看任务及下载入口。等待和执行中的任务可取消。

将 `VIBECATIA_TEST_DATABASE_URL`、`VIBECATIA_EXPORT_QUEUE` 及 S3 桶指向专用的联调资源，运行 `uv run --locked pytest tests/test_exports_live.py -q`。测试验证应用进程重启、租约恢复、对象读取、权限及 STEP 几何回读。 [配置及部署](../operations/linux.md)

## 导入 STEP 后继续建模

配置 S3 后，从工作台工具栏选择「导入 STEP」。有效实体将加入当前草稿并进入三维预览。点击「保存修订」，然后添加打孔等原生特征并保存下一版。从任务列表下载加工后的 STEP，从模型树选中的导入特征下载源文件。刷新页面并重开项目可恢复原始文件和后续修改。 [中性格式源文件接口](../reference/model-api.md#中性格式源文件)

用「线框与曲面」将 30 mm 直线沿 Y 拉伸 20 mm，按 YZ 面在 15 mm 处分割，保存并导出 IGES。将该文件导入另一项目，复测曲面面积并加厚为实体。用「导入 DXF」上传模型空间内带孔的闭合轮廓，复核单位换算，拉伸并从导出的 STEP 检查孔半径。 `uv run --locked pytest tests/test_surface_operations.py tests/test_neutral_sources.py -q` 执行相应内核测试。

## 复验静力分析

保存 100 × 10 × 10 mm 悬臂梁。打开「结构分析」，选该实体，固定 `-X`，在 `+X` 面施加 `[0, 0, -20]` N，弹性模量设为 210,000 MPa，分别运行 8 mm 和 5 mm 网格。理论端部位移约 0.03810 mm。对照下载的位移、应力、网格节点及求解器指纹，在零件改成 120 mm 后验证旧结果仍对应原来的 100 mm 修订。Linux 开发环境有 `gmsh` 和 `ccx` 时运行 `uv run --locked pytest tests/test_static_analysis.py -q`。 [分析输入与版本](../reference/static-analysis.md)

## 约束草图和面基准

打开「约束草图」，绘制或输入轮廓点后闭合轮廓。依次添加固定点、水平、垂直及尺寸约束，点击「求解草图」检查自由度。应用草图后拉伸、预览并保存。重开项目后从模型树进入「编辑约束草图」可修改已有尺寸。

保存零件后，用「拾取外侧面」选取轴对齐的面。使用检查器中的「在面绘制草图」，绘制并拉伸后保存。改变基础实体的尺寸并重建，检查新特征继续贴合源实体指定方向的外侧面。 [约束和面引用契约](../reference/model-api.md#修订与工件)

## 用公式驱动尺寸

从安装板模板开始，在「参数定义」新建 2 `inch` 的 `stock-width`，再选中已有的宽度参数并设置公式 `[stock-width] + 2 * cm`。预览宽度应为 70.8 mm。把坯料改为 3 `inch` 后，重新预览应为 96.2 mm。把坯料单位改为 `deg` 会产生量纲诊断，当前已保存修订仍可打开。 [参数语法](../reference/model-api.md#参数单位和公式)
