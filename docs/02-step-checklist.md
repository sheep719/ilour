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

## Phase 3 工具与主动能力 [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S3.1 | M07 意图识别 | [完成] `src/intent/recognizer.py`，规则快路径 + LLM few-shot，五类意图 |
| S3.2 | M11 提醒持久化 | [完成] `reminders` 表 + `src/reminder/store.py`，重启恢复测试通过 |
| S3.3 | M16 调度 | [完成] `src/reminder/scheduler.py`，APScheduler + 重启恢复 + 安静时段延迟 |
| S3.4 | M11 主动消息 | [完成] `src/proactive/daily.py`，随机间隔 + 共用通道 + 可关闭 |
| S3.5 | M12 联网搜索 | [完成] `src/tools/search.py`，可插拔后端 + 引用注入 + 注入防护 |
| S3.6 | M03 群聊 | [完成] `src/group/coordinator.py`，@ 触发 + 发言顺序 + 插话打断 + 记忆隔离 |
| S3.7 | M13 RBAC | [完成] `src/security/rbac.py`，三角色 + 权限表 + 装饰器 |
| S3.8 | M01 通用协议适配器 | [完成] `src/adapters/generic.py`，Webhook 收发 + 密钥鉴权，无腾讯系代码 |
| S3.9 | 阶段验收 | [完成] `tests/test_phase3_integration.py`，166 项测试全过 |

> Phase 3 验收记录（2026-12-10）：`pytest` 166 passed；合规扫描 + attribution + compileall 通过。新增运行依赖 `apscheduler`（MIT）；`ddgs`（MIT）为可选依赖，缺省优雅降级。

## Phase 4 多模态 [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S4.1 | ASR 语音识别 | [完成] `src/media/asr.py`，OpenAI 兼容 /audio/transcriptions，6 项测试 |
| S4.2 | TTS 语音合成 | [完成] `src/media/tts.py`，文本清洗 + /audio/speech，7 项测试 |
| S4.3 | 语音情绪 | [完成] `src/media/voice_pipeline.py`，转写→情绪落库→语气提示，5 项测试 |
| S4.4 | 视觉识别 | [完成] `src/media/vision.py`，多模态 chat.completions + data URL，6 项测试 |
| S4.5 | 图像生成 | [完成] `src/media/imagegen.py`，images/generations（url/b64 双格式），6 项测试 |
| S4.6 | 媒体治理与验收 | [完成] `src/media/store.py` + 路由接入 + 集成测试，19 项测试 |

> Phase 4 验收记录（2026-12-10）：`pytest` 186 passed；合规 + attribution + compileall 通过。部署决策：全云 API（OpenAI 兼容协议），无本地模型；未配置的服务全部优雅降级；媒体文件有类型/大小/保留期三重治理；情绪词典补充"低落/沮丧/郁闷"等词。

## Phase 5 控制面与运维 [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S5.1 | M15 完整控制台 | [完成] `src/static/index.html` 10 个视图 + `src/api/routes.py` 控制 API；`tests/test_phase5_console.py` 6 项测试 |
| S5.2 | 热重载与密钥 | [完成] `src/security/secrets.py` Fernet + `@secret:` 引用；`AppState.save_settings/reload`；5 项测试 |
| S5.3 | 可观测 | [完成] `src/observability/tracing.py` 结构化日志/追踪环/OTLP；编排器埋点；5 项测试 |
| S5.4 | 评测 CI | [完成] `evals/*.yaml` + `tools/run_eval.py`，CI 新增评测步骤；7 个评测用例 + 3 项测试 |
| S5.5 | 更新与回滚 | [完成] `src/ops/updater.py` HMAC 签名 + SHA256 + 白名单 + 备份回滚；`tools/build_update.py` / `tools/backup.py`；6 项测试 |
| S5.6 | 部署验收 | [完成] 全量 pytest 234 passed；合规 + attribution + compileall + 评测套件通过；Docker 启动命令修复 |

> Phase 5 验收记录（2026-12-11）：`pytest` 234 passed；`tools/check_policy.py`、`tools/check_attribution.py`、`compileall`、`tools/run_eval.py` 全过。密钥明文不落 overlay/数据库，配置热重载覆盖网关/编排器/会话/多模态/适配器；追踪可在控制台「调试」页查看 prompt 摘要、token 与耗时；更新包签名失败、摘要不符、路径穿越均被拒绝，失败自动回滚。

## Phase 6 安全加固与上线 [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S6.1 | M13 危机三层管线 | [完成] `src/security/crisis.py` 规则+分类器+LLM复核；编排器 guard 短路；`tests/test_crisis.py` 7 项 |
| S6.2 | 转介话术与审计 | [完成] `src/security/referral.py` 固定话术+审计+管理员通知；危机审计仅管理员可读；`tests/test_referral.py` 5 项 |
| S6.3 | 红队测试 | [完成] `src/security/guardrails.py` 越狱/套取/脱敏/安全边界；`tests/test_redteam.py` + `evals/redteam.yaml` |
| S6.4 | 隐私工程 | [完成] `src/security/privacy.py` 导出/删除/保留期+日志脱敏；仓储新增隐私方法；`tests/test_privacy.py` 5 项 |
| S6.5 | 压测与限流 | [完成] `src/security/ratelimit.py` 三级限流 + 会话层强制；`tools/loadtest.py`；`tests/test_ratelimit.py` 6 项 |
| S6.6 | 专业评审与发布 | [完成] `docs/03-safety-review-and-release.md` 评审表/免责声明/隐私说明/发布清单；首屏免责声明 |

> Phase 6 验收记录（2026-12-11）：`pytest` 271 passed；合规 + attribution + compileall + 评测套件（11/11）+ 压测脚本全过。危机高危样本 100% 命中并短路，命中后中断角色扮演、提供热线、声明非医疗；越狱/提示词套取被拒且不进入模型，输出凭证脱敏；数据可导出/彻底删除、保留期可清理、日志无明文凭证；三级限流压测下生效。**上线前仍需心理健康专业人员对 R1–R7 签字确认**（见 `docs/03-safety-review-and-release.md`）。

## Phase 7 独立客户端 [完成]

| 步骤 | 任务 | 完成标志 |
|---|---|---|
| S7.1 | M17 PWA 壳 | [完成] `src/static/manifest.webmanifest` + `sw.js` + `icon.svg`；根路由 `/client`、`/manifest.webmanifest`、`/sw.js`；`tests/test_pwa_client.py` 安装性校验 |
| S7.2 | 独立聊天界面 | [完成] `src/static/client.html` + `client.css` + `client.js`，会话列表/消息收发/人设切换/连接状态；人设 API 联通 |
| S7.3 | 离线与重连 | [完成] `WebAdapter.is_duplicate` msg_id 幂等 + ack 回执；客户端 localStorage 待发送队列 + 指数退避重连；重连重放不重复 |
| S7.4 | 端到端验收 | [完成] 全量 pytest 279 passed；合规 + attribution + compileall + 评测套件 11/11；客户端仅同源请求 |
| S7.5 | Electron 壳（可选） | [完成] `desktop/` package.json + main.js（托盘/隐藏到托盘/外链浏览器）；`desktop/README.md` |

> Phase 7 验收记录（2026-12-11）：`pytest` 279 passed；`tools/check_policy.py`、`tools/check_attribution.py`、`compileall`、`tools/run_eval.py`（11/11）全过。PWA 满足安装性（name/short_name/start_url/display/icons），Service Worker 预缓存应用壳且 API/WS 不走缓存；断线重连重放相同 msg_id 只回执不重复入队；独立客户端无外部服务 URL、无第三方消息平台依赖。桌面壳为可选包装，核心体验由 PWA 承载。

---

**一次只推进一步**。每步的产出文件与验收条件以 `01-technical-design.md` 第二部分对应步骤表为准。
