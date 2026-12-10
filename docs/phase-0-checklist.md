# Phase 0 检查表（已完成）

目标：把合规与工程基线固化为仓库内的文件与 CI 规则。

- [x] 用途确认为非商业研究 → `LICENSE` / `NOTICE.md` / `docs/00-decisions.md`
- [x] 平台确认为不接入微信/QQ 等腾讯系平台 → `docs/00-decisions.md`，CI 扫描
- [x] 部署基线确认为 Docker Compose → `docker-compose.yml` / `Dockerfile`
- [x] 模型确认为 API + 本地双模式 → `.env.example` 双端点配置
- [x] 独立客户端纳入完成范围 → `docs/01-technical-design.md` 第 4.11 节与 Phase 7
- [x] 功能完成态矩阵冻结 → `docs/01-technical-design.md` 第 2 节（32 项）
- [x] 仓库建立于 `D:\github_projects\ilour`，远端 `https://github.com/sheep719/ilour.git`
- [x] 分支规范：仅使用扁平分支名
- [x] 依赖准入政策 → `docs/dependency-policy.md`
- [x] CI 合规扫描 → `tools/check_policy.py` + `.github/workflows/ci.yml`
- [x] 参考仓库源码未并入本仓库（仅保留设计文档中的事实引用）

Phase 0 验收：以上各项均有仓库内文件可查，CI 扫描脚本可执行。
下一阶段：Phase 1 — 对话闭环 MVP。
