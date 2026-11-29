# Linux 服务端部署

VibeCATIA 的应用和几何工作进程部署在 Linux 上。用户通过浏览器访问同一个 Web 入口。Ubuntu 24.04 LTS x86_64 是首批服务器验证环境。 [Ubuntu 发布周期](https://ubuntu.com/about/release-cycle)

## 单机部署

首阶段在一台 Linux 主机部署 Web 应用和 CAD 工作进程。应用 Compose 负责本产品的服务与工作目录，通过部署配置连接 VibeFlow 的 PostgreSQL、SeaweedFS S3 和 Redis。与共享服务的联通及独立资源配置在目标环境验收。 [基础设施复用](infrastructure-reuse.md)

仓库根目录提供 `Dockerfile`、`compose.yaml` 和 `.env.example`。应用镜像编译浏览器资源并安装锁定的 Python 环境。同一镜像运行迁移、API、导出 worker。启动前在现有共享服务配置数据库和角色、专用 S3 桶及身份、Redis 队列和权限。复制环境模板到 `.env` 并填入实际值，令牌和密钥由部署方保存。

```sh
docker compose --env-file .env config --quiet
docker compose --env-file .env up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8100/api/health
```

API 和 worker 在成功执行迁移后启动。API 默认绑定宿主回环端口，与宿主 HTTPS 入口连接。可用 `VIBECATIA_HTTP_PORT` 调整回环端口，或在有经批准的镜像仓库时用 `VIBECATIA_PYTHON_IMAGE` 和 `VIBECATIA_NODE_IMAGE` 设置基础镜像。

本机 Linux 容器验收使用已有 Debian Trixie `python:3.11-slim` 基础层。镜像构建用 uv 安装 Python 3.14.3，应用、迁移和几何进程均使用项目的 3.14 虚拟环境。正式部署时记录实际基础镜像及应用镜像摘要。 [实现与验收记录](../quality/implementation-status.md#共享基础设施与修订导出)

反向代理允许 STEP、IGES 和 DXF 上传 25 MiB，项目包上传 256 MiB。中性格式和项目包的几何进程时限分别为 45 秒和 120 秒，代理响应等待时间需要涵盖传输、重建和对象写入。源文件通过 PostgreSQL 项目引用和 S3 不可变对象共同保留，备份时将 `sources/` 下的原件与对应数据库记录一起恢复。 [原生项目包](../reference/project-package.md)

Web 静态资源和 API 共用一个站点入口，通过 HTTPS 对用户提供服务。CAD 进程由服务管理，接收已授权的任务输入并返回计算结果。 [Docker Compose 单机部署文档](https://docs.docker.com/compose/how-tos/production/)

[Nginx 站点模板](../../deploy/nginx/vibecatia.conf) 与 Compose 的回环端口配套。按正式主机填写站点域名、证书路径和实际 API 端口。用 `nginx -t` 检查后重载，浏览器通过同一 HTTPS 地址读取前端及 `/api/health`。模板允许 256 MiB 项目包并为较长几何请求保留响应时限。 [Nginx 反向代理](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)

`VIBECATIA_ACCESS_TOKENS` 配置身份和访问令牌的映射。项目所有者可以从这些身份中选取编辑者和查看者。变更成员和个人草稿需要 PostgreSQL 已完成相应迁移，回滚与恢复应保留原有身份名称，以便数据库的成员及草稿记录继续正确绑定。 [成员与草稿接口](../reference/project-documents.md#成员权限与个人草稿)

| 部署单元 | 职责 |
| --- | --- |
| Web 应用 | 提供前端资源、项目接口、Agent 接口、访问校验、文件上传下载及任务状态 |
| CAD 工作进程 | 在无头 Linux 环境完成几何、网格、约束求解、文件交换、出图和分析。绑定锁定版本的 Python、OCCT 和相关求解器 |
| PostgreSQL | 保存 VibeCATIA 的项目、权限、修订、对象引用和任务最终状态。用专用数据库和应用角色接入共享实例 |
| SeaweedFS S3 | 专用桶保存源文件和交付产物。可再生预览由保存的修订重建 |
| Redis | 使用 VibeCATIA 的作业队列和键空间向 CAD 工作进程投递任务 |
| 工作目录 | 提供求解和转换所需的临时空间。按任务终态和文件归属清理 |
| 模型服务 | 由服务端配置，提供自然语言理解和工具规划。模型服务故障时，Web 应用仍提供手工建模和文件功能 |

## 任务与数据恢复

建模与导出任务记录项目、基础修订、输入和结果状态。浏览器可查询任务状态。任务取消或工作进程退出时，服务端记录结果并清理临时产物，保留已提交修订。服务重启后，重新打开项目可看到最近已保存的修订及仍可查询的任务状态。服务端重新校验项目访问权限和修订，才允许下载结果或应用候选。

后台队列支持零件、装配与工程图候选预览、按修订导出和线弹性静力求解。API 保存任务后投递，worker 扫描待处理任务和已过期租约。每次领取任务所得租约和执行 ID 约束结果写入，过期执行无法覆盖后续结果。Linux worker 使用独立进程组计算，取消任务时终止本次进程组并清理工作目录。写入 S3 并核对长度和校验字段后才提交完成状态。并发争用失败时删除该次执行的对象。确认保存时再次检查基础修订并校验几何。 [后台预览任务](../reference/project-documents.md#后台预览任务) · [导出任务](../reference/model-api.md#导出任务) · [线弹性静力分析](../reference/static-analysis.md)

在专用数据库和桶配置下运行 `python -m vibecatia.artifact_maintenance`，核对至少 48 小时前写入的预览、导出和分析工件。运行结果列出检查数量与可以清理的数量。任务与项目需在数据库存在，路径和格式需匹配，清理对象须脱离当前运行与已提交结果。为此命令增加 `--apply` 后按同一规则执行清理。源文件、当前任务、已完成文件和归档另有保留规则。

Linux 镜像从 Debian 安装 Gmsh。CalculiX 2.23 默认按固定源代码摘要构建，已有同架构、兼容发行版的 VibeFlow 镜像时可设置 `VIBECATIA_CALCULIX_IMAGE` 复用其中的 `/usr/local/bin/ccx`。构建时测试两条命令可运行。分析报告记录每次实际使用的版本与二进制 SHA-256。 [VibeFlow 基础设施复用](infrastructure-reuse.md)

装配有限形变接触使用同一作业数据库、Redis 队列和 S3 存储，通过 `contact-fe` 类型的文档任务持久化。单次求解在两个网格上运行，进程组总时限为 240 秒。升级或回退时让 API 与 worker 同步使用理解该任务输入的镜像，切换前查看在途求解。 [装配有限形变接触](../reference/static-analysis.md#装配有限形变接触)

板材拉伸成形同样走独立的文档任务租约并交付 ZIP。默认 CalculiX 构建启用外部本构接口，随镜像部署固定的 Hill48 材料库。复用其他 Linux 求解器镜像时，板材成形要求其 CalculiX 启用相同的外部材料接口。在工作进程内完成求解，用户输入只设置材料参数和模具尺寸。 [板材拉伸成形](../reference/static-analysis.md#板材拉伸成形)

构建镜像时会用实际安装的求解器和材料库计算一个单轴试样，并检查材料状态变量输出。主机曾缓存的 `vibeflow/api:linux-calculix-v1-20261118` 能报告版本 2.23，但无法通过该试样。保持默认构建参数即可使用工程内支持外部材料的版本。Linux 回归还会分别检查轧向与横向试样的屈服反力和塑性应变比。

系统归档包括 VibeCATIA 的 PostgreSQL 快照、S3 对象清单和内容。Linux 管理环境安装与数据库兼容的 `pg_dump`、`pg_restore` 及项目锁定的 Python 环境。以下命令从环境读取 `VIBECATIA_DATABASE_URL` 和 `VIBECATIA_S3_*`，`verify` 可离线执行。

```sh
python -m vibecatia.backup create /srv/backups/vibecatia/2026-11-27
python -m vibecatia.backup verify /srv/backups/vibecatia/2026-11-27
python -m vibecatia.backup restore /srv/backups/vibecatia/2026-11-27
```

`create` 用同一个数据库快照读取对象清单并执行 `pg_dump`，流式复制由数据库引用的源文件及完成工件，核对 SHA-256。归档由 `database.dump`、`manifest.json` 和按 SHA-256 存放的 `objects/` 组成。归档目录包含项目与私有草稿。将其保存到受控的备份位置。

恢复时给命令注入目标数据库和存储桶配置，先将可信归档恢复到空的专用数据库和桶，再启动目标环境的 API 与 worker。数据库恢复使用单事务。命令核对恢复后仍引用同一对象清单，把快照中的执行中任务改回待处理。目标使用独立 Redis 队列，worker 从数据库恢复任务。核验项目、源文件 SHA-256、图纸和交付文件后再接入工作入口。 [pg_dump 同步快照](https://www.postgresql.org/docs/current/app-pgdump.html) · [pg_restore 单事务](https://www.postgresql.org/docs/current/app-pgrestore.html)

发布记录包括应用、内核、项目格式和部署镜像版本。升级时验证现有项目迁移、浏览器访问和 STEP 导出。需要回滚时，用兼容版本启动应用并按迁移方案恢复对应数据快照。

对话草稿使用迁移 `0030_conversation_drafts`。升级时先运行 Compose 的 `migrate` 服务，为原有设计任务增加两个可空字段。已有任务可直接继续。历史消息和工程修订保留原编号。数据库整库归档包含已同步的私有草稿，尚留在标签页里的文字在下一次同步后进入归档范围。 [草稿契约](../reference/design-conversations.md#未发送消息)

联合发布使用迁移 `0024_release_groups`。升级时让 API、迁移和导出 worker 使用含该迁移的同一镜像。带 `part_trace` 的新发布记录和任务要求 API 及 worker 支持该字段。回退时检查目标镜像的发布契约，并保留可读取这些记录的镜像。 [联合发布与交付清单](../reference/project-documents.md)

升级到 `0027_scan_attachments` 后，已有项目可使用同一数据库、S3 桶和备份任务保存 XYZ 测点。API 与导出 worker 应同时升级。回退到旧约束前，先检查是否已存在 XYZ 对话附件。旧约束拒绝包含此类附件的数据库；迁移不会删除附件或源文件。 [扫描源文件](../reference/model-api.md#扫描配准和圆柱拟合)

## 部署与浏览器验收

在 Chromium 和 Firefox 进入工作台，点「查看安装板样件」，核对等轴、俯视、右视能改变画面。客户端需要 WebGL 2，浏览器报告三维视图不可用时，检查硬件加速后按「重试三维视图」。样件 GLB 来自 `GET /api/design/sample/mesh`，Linux 服务仍通过 CAD 进程生成。 [浏览器 E2E](../quality/product-e2e-requirements.md#测试入口与证据)

| 范围 | 验收内容 |
| --- | --- |
| Linux 部署 | 启动服务，确认浏览器可打开站点、数据库迁移成功、队列可投递、S3 可上传读回、用户可打开其项目 |
| 浏览器功能 | 在支持 WebGL 2 的 Chromium 和 Firefox 环境，从登录、建模到下载文件跑通。记录实际浏览器版本和渲染环境 |
| 计算与交付 | 服务执行几何重建、约束求解、图纸生成和 STEP 回读。导出对应选定的修订 |
| 网络与异常 | 页面刷新、连接中断后恢复已保存状态。工作进程故障或任务取消后，保留有效修订并提供可解释的任务状态 |
| 数据与权限 | 账号只能访问其有权限的项目、任务和导出产物。备份需通过实际恢复后的项目打开与导出验证 |

功能用例见 [产品设计](../product-design.md#功能验收)，浏览器操作见 [工作台交互设计](../ux/workbench.md)。开发机和部署主机的定时清理边界见 [Docker 定时维护](infrastructure-reuse.md#本地-docker-定时维护)。

迁移 `0028_shell_frequency` 允许在原有分析队列提交壳频率任务。升级 API 和 worker 后，两种结构分析共用现有的租约、队列与 S3 项目前缀。已保存静力运行沿用原输入格式。 [壳分析接口](../reference/static-analysis.md#矩形薄梁壳动力学)
