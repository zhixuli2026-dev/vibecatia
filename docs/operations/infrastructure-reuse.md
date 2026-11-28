# VibeFlow 基础设施复用

VibeCATIA 复用 VibeFlow 的 PostgreSQL、SeaweedFS S3 和 Redis 服务，在同一基础设施上使用独立的数据库、存储桶及队列。服务配置从部署环境注入。Windows 开发机上的 Docker 定时维护由现有任务统一负责。

## 本机核对结果

2026-11-26 在本机 Docker Desktop 的 Linux 引擎中确认，VibeFlow 的 S3 工程环境运行 PostgreSQL 16、Redis 7 和 SeaweedFS 4.52。三者均报告健康，并与现有 API 连接在同一个 Compose 网络。PostgreSQL 通过就绪检查，Redis 在现有 API 配置的端口响应。SeaweedFS 的对象写入和恢复有 VibeFlow 隔离验收记录，VibeCATIA 的独立桶和身份仍待接入验证。

2026-11-27 使用该共享服务完成导出联调。测试使用独立 PostgreSQL 库及角色、Redis 逻辑库内的独立队列和独立 SeaweedFS 桶。S3 测试使用现有服务身份，VibeCATIA 专属身份的桶级权限及联合恢复仍待验证。测试结束后已回收专用联调资源。 [实现与验收记录](../quality/implementation-status.md)

2026-11-28 的 E27 已在隔离 Linux 部署上恢复 PostgreSQL 和 S3 联合快照，经 HTTPS 从 Chromium、Firefox 分别复查两版模型、草稿、查看者权限和不可变 STEP 文件的 SHA-256。专用桶级身份在正式环境中的授权范围仍需单独验证。 [恢复工件](../../web/e2e/release.spec.ts) · [备份与恢复](linux.md)

| 资源 | 复用方式 | VibeFlow 参考 |
| --- | --- | --- |
| PostgreSQL | 共用实例。为 VibeCATIA 分配数据库和应用角色，使用独立 Alembic 迁移。项目、文档修订、访问关系、任务状态和对象引用以该库为准。开发、联调和生产分别配置 | `platform/docs/database.md`、`platform/docs/FF-J13-postgres-adoption.md` |
| SeaweedFS S3 | 共用 S3 服务。VibeCATIA 使用独立桶和限定该桶的应用身份，保存源模型、原生项目资源和交付文件。按项目、修订和产物类别组织对象。按目标服务验证读写、分页、校验和及需要使用的签名链接 | `platform/server/app/storage.py`、`platform/docs/N7-01-recompute-postgres-s3.md` |
| Redis 与 ARQ | 复用 Redis 服务和 API 投递、worker 执行的模式。为 VibeCATIA 划分逻辑库、队列和作业键，按实际 Redis 权限验证隔离。任务最终状态写入 PostgreSQL | `platform/server/app/services/distributed_queue.py`、`platform/docs/docker-deployment-acceptance.md` |
| Docker Compose 与 Nginx | 复用 Web/API/worker 拆分、健康检查和反向代理配置模式。VibeCATIA 使用自己的 Compose 项目、站点入口和应用镜像。由部署配置连接共享服务 | `platform/infra/docker-compose.prod.yml`、`platform/infra/nginx-web.conf` |
| Linux 分析运行时 | Gmsh 沿用 Debian 包。在同架构且运行库兼容时，可从已有 VibeFlow 镜像复制已编译的 CalculiX 2.23，VibeCATIA worker 在自己的工作目录和任务队列中执行 | `platform/infra/Dockerfile.calculix`、`platform/docs/linux-calculix-deployment.md`、`platform/docs/linux-gmsh-deployment.md` |

SSO、账号体系及 VibeFlow 的算例工作流各有自己的数据约定。VibeCATIA 的项目、鉴权、CAD 特征和几何模型仍由本产品维护。两套产品的服务部署及数据恢复分别验证。 [PostgreSQL 独立数据库](https://www.postgresql.org/docs/current/sql-createdatabase.html) · [Redis ACL](https://redis.io/docs/latest/operate/oss_and_stack/management/security/acl/) · [SeaweedFS S3 API](https://github.com/seaweedfs/seaweedfs/wiki/Amazon-S3-API)

## 接入验收

1. 在共享服务上配置 VibeCATIA 的测试数据库、桶和队列身份。使用同一套 Web API 与 CAD worker 跑通建库迁移、上传模型、投递建模任务和交付下载。
2. 大文件先写入对象存储并校验内容，再提交引用它的数据库记录。终态任务的未引用临时产物可由维护任务对账。验证服务重启后，数据库修订仍能对应到正确的对象内容。
3. 在独立环境按数据库快照和对象清单联合恢复，回读源文件及提交产物。检查 VibeCATIA 身份的权限范围，以及原 VibeFlow 项目、队列和文件的存取是否正常。
4. 正式 Linux 主机按实际部署确认网络可达、服务版本、容量和备份恢复方式。本机 Docker 状态用作开发接入的依据。

## 本地 Docker 定时维护

本机已启用 Windows 计划任务 `VibeFlow-Docker-Space-Maintenance`，每天北京时间 03:00、09:00、15:00、21:00 检查，共用同一 Docker 引擎的 VibeCATIA 开发构建也在它的维护范围内。该任务调用 `vibeflow_reverse/platform/scripts/maintain-docker-space.ps1`。这台机器继续使用这一项主机级任务。

C 盘可用空间低于 25 GiB 且没有进行中的 Docker 构建时，脚本回收超过 24 小时的可再生构建缓存和超过 72 小时的悬空镜像。运行容器、持久卷、恢复备份和保留标签的回退镜像继续保留。构建和部署前后记录 `docker system df` 及宿主盘可用空间，分别报告 Docker 回收量与宿主盘实际释放量。 [Docker 回收说明](https://docs.docker.com/engine/manage-resources/pruning/)

2026-11-26 21:00 任务正常完成，因磁盘空间满足阈值而跳过回收。本轮检查时 C 盘可用约 35.52 GiB，Docker 报告 9.62 GB 构建缓存。相应的既有维护记录在 `vibeflow_reverse/platform/docs/docker-space-maintenance.md`。

2026-11-28 复核时，主机任务 `VibeFlow-Docker-Space-Maintenance` 状态为 Ready，21:00 运行退出码为 0，下次计划时间为 11 月 29 日 03:00。VibeCATIA 沿用这一项主机任务。

正式 Linux 主机可用 [systemd 计时器](../../deploy/systemd/vibecatia-docker-space.timer) 承接同样的主机级维护。已有相同策略的主机沿用现有任务。新主机将脚本安装为 `/usr/local/sbin/vibecatia-docker-space`，将 `.service` 和 `.timer` 安装到 `/etc/systemd/system/`，用 `systemctl enable --now vibecatia-docker-space.timer` 启用。计时器按主机时间在 03:00、09:00、15:00 和 21:00 检查。脚本验证当前 Docker 连接属于本机，并按 Docker 数据目录实际可用空间决定是否回收，默认仍为 25 GiB。

应用临时作业目录和对象的清理由应用维护处理，仅回收已结束任务的临时目录及经核对无引用的临时对象。SeaweedFS 的自动生命周期规则在目标服务上验证后，只应用于明确划定的临时前缀。 [S3 生命周期过滤规则](https://docs.aws.amazon.com/AmazonS3/latest/userguide/intro-lifecycle-rules.html)
