# 0003 复用 VibeFlow 基础设施

**状态** 采纳。已核对本机服务与维护任务，VibeCATIA 接入待验收。

**日期** 2026-11-26

## 背景

VibeFlow 已有 PostgreSQL、Redis、SeaweedFS S3、Linux 容器工具链与 Docker 维护经验。VibeCATIA 的 B/S 应用需要相同的数据库、二进制对象存储、后台队列和部署能力。

## 决定

优先复用现有服务实例及运维流程。PostgreSQL 使用 VibeCATIA 独立数据库、应用角色和迁移。对象产物使用 VibeCATIA 专用 S3 桶及身份。Redis 使用独立队列和作业键空间，已提交修订与任务最终状态由 PostgreSQL 管理。应用镜像、Web 路由和业务逻辑按产品独立发布。

本机复用现有 Docker 主机级计划任务，Linux 部署采用相同的可再生缓存清理边界。

## 影响与重审条件

共享服务的上限和故障会影响两个项目。完成访问隔离、应用联调和独立恢复后进入正式使用。当目标 Linux 主机无法访问共享实例，或容量和访问隔离需要独立部署时，沿用相同版本的服务接口和运维规则单独部署。 [资源清单与验收](../operations/infrastructure-reuse.md)
