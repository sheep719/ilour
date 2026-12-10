# 完成步骤速查表

详细设计见 `01-technical-design.md`。本表只用于执行时快速勾选：**每步通过后才能进入下一步**。

状态：`[完成]` / `[进行中]` / `[未开始]`

## Phase 0 合规与基线 [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S0.1 | 锁定五项决策 | `docs/00-decisions.md` |
| S0.2 | 许可与归属 | `LICENSE` + `NOTICE.md` |
| S0.3 | 冻结功能矩阵与模块表 | 设计文档第 3 节 |
| S0.4 | 仓库与 CI | 合规扫描 + compileall 通过 |
| S0.5 | Docker 基线 | `docker compose config` 通过 |
| S0.6 | 远端同步 | `origin/main` 可访问，工作树干净 |

## Phase 1 对话闭环 MVP [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S1.1 | 安装并锁定依赖 | [完成] `.venv` + `requirements.lock.txt`，import 成功 |
| S1.2 | M02 消息模型 | [完成] `src/models/message.py`，6 项单测通过 |
| S1.3 | M03 事件总线与命令路由 | [完成] `src/core/events.py` / `router.py`，emit/relay/stop 通过 |
| S1.4 | M06 LLM 双模式网关 | [完成] `src/llm/gateway.py`，API/本地各一次请求（mock transport） |
| S1.5 | M05 编排器最小图 | [完成] `src/orchestrator.py`，prepare→generate→segment 跑通 |
| S1.6 | M04 会话管理 | [完成] `src/core/session.py`，防抖 + `/stop` + 会话隔离 + interject |
| S1.7 | M01 Web/CLI 适配器 | [完成] `src/adapters/*` + `src/api/*`，WebSocket 与 CLI 各跑通 |
| S1.8 | M15 最小控制台 | [完成] `src/static/index.html`，配置/聊天/日志三项可用 |
| S1.9 | 端到端验收 | [完成] `tests/test_e2e.py`，40 项测试全过、合规扫描通过 |

> Phase 1 验收记录（2026-12-10）：`pytest` 40 passed；`tools/check_policy.py` 通过；`compileall` 通过。全部网关请求用 `httpx.MockTransport` 完成，无需真实密钥或本地模型。

## Phase 2 人格、记忆与情感 [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S2.1 | M14 数据仓储 | [完成] `src/storage/repository.py`，重启恢复测试通过 |
| S2.2 | M09 PersonaCard | [完成] `src/persona/card.py` + `importer.py`，真实 avatar.md 与 .krp 导入 |
| S2.3 | M09 世界书 | [完成] `src/persona/worldbook.py`，触发/order/预算/sticky/cooldown |
| S2.4 | M08 记忆 L1/L2 | [完成] `src/memory/l1_l2.py`，工作窗口 + 情景日志按 round/时间查询 |
| S2.5 | M08 记忆 L3 | [完成] `src/memory/l3.py`，混合召回 + 冲突 superseded_by |
| S2.6 | M08 记忆 L4 | [完成] `src/memory/l4.py`，阈值压缩 + 日记 |
| S2.7 | M10 情绪状态 | [完成] `src/emotion/state.py`，分类 + VAD + 融合 + 落库 |
| S2.8 | M10 表达 | [完成] `src/emotion/render.py`，分段节奏 + 表情 + 打断清空 |
| S2.9 | 七种内容生成 | [完成] `src/content/generator.py`，7 命令 + 模板 + 持久化 |
| S2.10 | 阶段验收 | [完成] `tests/test_phase2_integration.py`，102 项测试全过 |

> Phase 2 验收记录（2026-12-10）：`pytest` 102 passed；合规扫描 + attribution + compileall 通过。人格/世界书/记忆已接入编排器 `context_provider`，`tests/test_context_assembly.py` 验证其进入 LLM system prompt。开源复用：引入 VADER（MIT）的 `normalize` 函数一处，已登记 `THIRD_PARTY.md` 并保存许可证原文，占比 <30%。

## Phase 3 工具与主动能力 [未开始]

S3.1 意图识别 → S3.2 提醒持久化 → S3.3 调度 → S3.4 主动消息 → S3.5 联网搜索 → S3.6 群聊 → S3.7 RBAC → S3.8 通用协议适配器 → S3.9 阶段验收

## Phase 4 多模态 [未开始]

S4.1 ASR → S4.2 TTS → S4.3 语音情绪 → S4.4 视觉 → S4.5 图像生成（可选）→ S4.6 媒体治理

## Phase 5 控制面与运维 [未开始]

S5.1 完整控制台 → S5.2 热重载与密钥 → S5.3 可观测 → S5.4 评测 CI → S5.5 更新回滚 → S5.6 部署验收

## Phase 6 安全加固与上线 [未开始]

S6.1 危机三层管线 → S6.2 转介话术与审计 → S6.3 红队测试 → S6.4 隐私工程 → S6.5 压测限流 → S6.6 专业评审与发布

## Phase 7 独立客户端 [未开始]

S7.1 PWA 壳 → S7.2 聊天界面 → S7.3 离线与重连 → S7.4 端到端验收 → S7.5 Electron 壳（可选）

---

**一次只推进一步**。每步的产出文件与验收条件以 `01-technical-design.md` 第二部分对应步骤表为准。
