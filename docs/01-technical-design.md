# ilour — 大语言模型情感陪伴对话系统技术设计与实施步骤

> 版本：v0.6（模块化重构 + Phase 5/6/7 完成）  
> 日期：2026-12-10  
> 本地仓库：`D:\github_projects\ilour`　远端：`https://github.com/sheep719/ilour.git`  
> 参考：`sheep719/KouriChat` 1.4.3.2 与上游 `KouriChat/KouriChat` 1.5.0.2 的功能语义与架构优点，**自研实现，不复制源码**。  
> 文档结构：**第一部分 技术设计（模块视角）** → **第二部分 完成步骤（步骤视角）** → **第三部分 基线与风控**。

---

# 第一部分 技术设计（模块视角）

## 1. 执行摘要

1. **许可证红线**：两个参考仓库的 `LICENSE` 均为 **DeepAnima License v1.2（Non-Commercial）**，禁止商业性二次开发与竞争性产品；本项目按非商业研究用途实施，不复制源码，保留归属（`NOTICE.md`）。
2. **平台红线（已确认）**：不接入微信/QQ/企业微信等腾讯系平台。KouriChat 1.4 的 `wxauto` 桌面自动化与 1.5 的 OpenClaw 微信网关均不纳入。
3. **"完成态"重新定义**：KouriChat 的"已实现"里有大量配置占位或未落地代码（图像生成、图片识别、语音、多用户、群聊发送、语义记忆、独立客户端）。本方案以第 3 节 **33 项功能矩阵**为验收基线，用开放组件真正补齐。
4. **已确认决策**：非商业研究；不接腾讯系；Docker Compose 为部署基线；API 与本地双模式；独立客户端纳入完成范围。

技术路线：**FastAPI + LangGraph 编排 + Mem0/Qdrant 语义记忆 + 自研世界书 + SenseVoice/CosyVoice/Qwen3-VL 多模态 + Vue3 控制台 + PWA 客户端 + Docker Compose**。核心依赖均为 MIT/Apache-2.0。

---

## 2. 总体架构

### 2.1 分层视图

```text
┌─ L1 接入层 ────────────────────────────────────────────────────┐
│ Web Chat(WS) │ CLI │ OneBot v11 通用协议 │ 可选 Telegram/Discord  │
│ 统一 InboundMessage / OutboundMessage / Segment(text,image,audio) │
└───────────────────────┬───────────────────────────────────────┘
                        │ emit
┌───────────────────────▼───────────────────────────────────────┐
│ L2 API 网关   FastAPI · JWT/RBAC · 限流 · CSP/Origin · 审计      │
└───────────────────────┬───────────────────────────────────────┘
                        │
┌───────────────────────▼───────────────────────────────────────┐
│ L3 编排层   LangGraph 状态机                                     │
│ 感知 → 安全 → 意图 → 记忆 → 人格 → 推理 → 工具 → 后处理 → 发送     │
│ 支持 interject / force_stop / 断点 / pending 队列                │
└───┬───────────┬───────────┬───────────┬───────────┬───────────┘
    │           │           │           │           │
┌───▼───┐ ┌─────▼─────┐ ┌───▼───┐ ┌─────▼─────┐ ┌───▼────┐
│ LLM   │ │ 记忆服务   │ │人格/  │ │ 意图/工具  │ │ 多模态  │
│Gateway│ │Mem0+Qdrant │ │世界书 │ │提醒/搜索   │ │ASR/TTS │
└───┬───┘ └─────┬─────┘ └───┬───┘ └─────┬─────┘ └───┬────┘
    │           │           │           │           │
┌───▼───────────────────────────────────────────────────▼────┐
│ L4 数据层  PostgreSQL │ Qdrant │ Redis │ 对象存储 │ Secrets  │
└───────────────────────────┬─────────────────────────────────┘
┌───────────────────────────▼─────────────────────────────────┐
│ L5 运维层  Vue3 控制台 │ APScheduler │ Langfuse │ CI 合规扫描  │
│ Docker Compose │ 签名更新+备份回滚 │ 结构化日志                  │
└─────────────────────────────────────────────────────────────┘
┌─────────────────────────────────────────────────────────────┐
│ L6 客户端层  PWA（主交付） │ Electron 壳（可选）                │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 一次消息的时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as M01 适配器
    participant B as M03 事件总线
    participant F as M05 编排器
    participant S as M13 安全
    participant M as M08 记忆
    participant P as M09 人格/世界书
    participant L as M06 LLM 网关
    participant O as M10 输出后处理
    U->>A: 文本/图片/语音
    A->>B: emit(MESSAGE_RECEIVE)
    B->>F: relay(PRIVATE/GROUP)
    F->>S: 危机/违规审查
    alt 命中高危
        S-->>A: 固定转介话术 + 审计 + 人工告警
    else 通过
        F->>F: M11 意图识别
        F->>M: 混合召回(向量+关键词+时间+重要性)
        F->>P: 装配人设/世界书/关系/情绪
        loop 多步推理
            F->>L: OpenAI 兼容请求
            L-->>F: 回复片段/工具调用
            F->>F: M11 工具执行
        end
        F->>M: 写事件日志/事实抽取/情绪更新
        F->>O: 分段 + 表情 + emoji + 打字节奏
        O-->>A: OutboundMessage
        A-->>U: 展示
    end
```

---

## 3. 模块总表（模块化核心）

每个模块有单一职责、明确对外接口、明确数据归属，可独立开发、替换和测试。

| ID | 模块 | 职责 | 对外接口 | 依赖 | 阶段 |
|---|---|---|---|---|---|
| M01 | 适配器组 | 平台收发，统一消息段 | `emit(msg)` / `send(out)` | M02 M03 | P1 / P3 / P7 |
| M02 | 消息模型 | `Segment` / `InboundMessage` / `OutboundMessage` | 数据类 + `as_text()` | 无 | P1 ✅ |
| M03 | 事件总线与命令路由 | 订阅/派发/relay/stop，`/` 命令解析 | `subscribe` / `emit` / `relay` | M02 | P1 |
| M04 | 会话管理 | 会话键隔离、防抖、打断、pending 队列 | `submit` / `interject` / `force_stop` | M03 M05 | P1 |
| M05 | 编排器 | LangGraph 状态机，串起所有能力模块 | `run_turn(state)` | M03 M06-M13 | P1→P2 |
| M06 | LLM Gateway | API/本地双模式、重试降级、流式、计量 | `chat(messages)` / `stream_chat()` | 配置 | P1 |
| M07 | Prompt 装配器 | 系统风格/人设/记忆/世界书/关系拼接 | `build_messages(ctx)` | M08 M09 | P1→P2 |
| M08 | 记忆服务 | L1 工作 / L2 日志 / L3 语义 / L4 摘要日记 | `recall` / `write` / `compact` | M14 | P2 |
| M09 | 人格与世界书 | PersonaCard、World Info 触发与注入 | `load` / `resolve_book` | M14 | P2 |
| M10 | 情绪与表达 | 情绪状态向量、表情包、分段节奏 | `update_emotion` / `render` | M08 M09 | P2 |
| M11 | 意图与工具 | 意图分类、提醒、搜索、内容生成、自动更新 | `classify` / `call_tool` | M14 | P3 |
| M12 | 多模态服务 | ASR / TTS / 视觉 / 图像生成 | `transcribe` / `synthesize` / `describe` | M14 | P4 |
| M13 | 安全与危机干预 | 鉴权、密钥、Web 安全、三层危机管线 | `guard` / `check_crisis` | M14 | P1(基础)→P6 |
| M14 | 数据仓储 | PostgreSQL / Qdrant / Redis / 对象存储 | Repository 接口 | 无 | P2 |
| M15 | 管理 API 与控制台 | REST/WS 接口、Vue3 页面、配置热重载 | HTTP API | M03-M13 | P1(最小)→P5 |
| M16 | 运维支撑 | 调度、可观测、更新回滚、CI 合规扫描 | CLI / CI | M15 | P3→P5 |
| M17 | 独立客户端 | PWA 安装、离线壳、断线重连 | 走 M15 的 API/WS | M15 | P7 |

### 2.3 模块依赖图

```mermaid
flowchart TD
    M02[M02 消息模型] --> M03[M03 事件总线]
    M01[M01 适配器] --> M03
    M03 --> M04[M04 会话]
    M04 --> M05[M05 编排器]
    M06[M06 LLM] --> M05
    M07[M07 Prompt] --> M05
    M08[M08 记忆] --> M05
    M09[M09 人格世界书] --> M05
    M10[M10 情绪表达] --> M05
    M11[M11 意图工具] --> M05
    M12[M12 多模态] --> M05
    M13[M13 安全] --> M05
    M08 --> M14[M14 数据仓储]
    M09 --> M14
    M11 --> M14
    M12 --> M14
    M13 --> M14
    M15[M15 管理API控制台] --> M03
    M16[M16 运维] --> M15
    M17[M17 客户端] --> M15
```

**模块边界规则**：

1. 适配器只做协议转换，不写业务逻辑；业务逻辑只在 M05–M13。
2. 所有持久化只经 M14；其他模块不得直连数据库或向量库。
3. M05 编排器只调用模块接口，不感知具体实现；换供应商/换模型不改编排代码。
4. M13 安全钩子在 M05 之前执行，命中危机直接短路，不进入人格与推理。
5. M17 客户端只走 M15 的 API/WS，不直连任何后端资源。

---

## 4. 模块规格

### 4.0 M05 编排器（LangGraph）

- 状态：`{session_key, user_text, history[], intent, recalled[], persona, reply, segments[], error}`。
- 节点：`prepare → guard → intent → recall → prompt → generate → tool → writeback → render → send`。
- 每个节点可独立替换；`guard` 命中即 `END`；`tool` 节点按需执行；`send` 交给 M01。
- 打断：`interject` 通过取消当前 asyncio 任务并把新文本并入 pending；`force_stop` 取消并清空队列。
- 不依赖 `elixir` 私有 wheel，全部源码可审计。

### 4.1 M02/M03 消息与事件总线

- `Segment{type,data}`，type ∈ `text|image|audio|video|at|face|reply|file`；`InboundMessage{msg_id,channel,sender,chat_type,segments,timestamp}`；`OutboundMessage{session_key,channel,segments}`。
- 事件常量：`MESSAGE_RECEIVE / COMMAND_RECEIVE / MESSAGE_PRIVATE / MESSAGE_GROUP / NOTICE_RECEIVE / REQUEST_RECEIVE`。
- 流转：`emit(MESSAGE_RECEIVE)` → 安全钩子 → 命令路由 → `relay(COMMAND_RECEIVE)` → `relay(PRIVATE|GROUP)` → M04。`ctx.stop()` 截断，卸载时注销订阅。
- 多租户：事件上下文携带 `user_id / tenant_id`，下游查询强制过滤。

### 4.2 M04 会话管理

- `session_key = tenant_id + channel_type + chat_id (+ user_id for private)`；换人设即换记忆命名空间。
- 每会话一个 `asyncio.Queue`，8s 防抖窗口合并连续消息（`；` 连接），定时器触发。
- 忙时 `interject(text)`；`/stop` 触发 `force_stop()`；启动窗口消息进 pending，结束后补跑。
- 队列有上限，防单用户耗尽配额。

### 4.3 M06/M07 LLM 网关与 Prompt 装配

- 统一 OpenAI 兼容接口：远程供应商（DeepSeek / 硅基流动 / Kouri API）/ 本地 vLLM / Ollama，配置切换。
- 指数退避重试 **上限 3 次**（禁止 1.4 的 `while True`）、模型降级、`<think>` 剥离、流式聚合、token 计量、失败时裸人设兜底。
- Prompt 顺序：`系统风格 + 时间/农历/间隔 + 世界观 + 人格卡 + 核心记忆 + 会话记忆 + 群聊关系 + 内容模板 + 用户输入`。
- 保留 1.5"心核/智核"语义，用两个 LangGraph 节点实现。

### 4.4 M08 记忆服务

| 层 | 介质 | 内容 | 写入 | 读取 |
|---|---|---|---|---|
| L1 工作 | Redis / 进程内 | 当前窗口 N 轮 | 每轮 | 全量注入 |
| L2 情景 | PostgreSQL + JSONL | 原始轮次、工具结果 | 每轮 append | 按 round_id / 时间窗 |
| L3 语义 | Mem0 + Qdrant | 事实、偏好、约定、关系 | 异步抽取、冲突更新、遗忘 | 向量召回 + 过滤 + rerank |
| L4 摘要 | PG 文本 + LLM | 每 N 轮摘要、情绪日记 | 条件触发 | 按相关性/时间注入 |

- 召回打分：`w1*向量 + w2*关键词 + w3*时间衰减 + w4*重要性 + w5*情绪相关`，Top-K 后 rerank，受 token 预算约束。
- 冲突消解写 `superseded_by`，保留时序（借鉴 Graphiti 思路，不引入依赖）。
- 1.4 `core_memory.json` 与 1.5 `EmotionMemory/LongTermMemory/DiaryMemory` 全部映射到 L3/L4。
- 隔离键：`user_id + persona_id + tenant_id`。

### 4.5 M09 人格与世界书

- `PersonaCard` Schema（参考 Character Card V2/V3 字段语义，**不复制规范文本**）：`id, name, description, persona, scenario, system_prompt, post_history_instructions, example_dialogues, character_book[], expressions[], tools[], creator_notes, spec_version`。
- 导入脚本：1.4 `avatar.md` 八段式标题、1.5 `.krp` 目录（`index.toml + heart.prompt + reason.prompt + expressions/index.json + tools/*.py`）→ 统一 PersonaCard。
- 世界书条目：`keys[], content, order, position, scan_depth, sticky, cooldown, vectorized, token_budget`；按 order 降序注入，递归激活有上限，向量条目走 Qdrant。
- 7 种内容生成：`/diary /state /letter /list /pyq /gift /shopping` → 模板 → 变量替换 → 清洗 → 持久化。

### 4.6 M10 情绪与表达

- 情绪状态：6 类基础情绪 + VAD（效价/唤醒/支配度），每轮更新，落 `emotion_events`。
- 来源融合：① Mia 文本分类；② emotion2vec+ 语音情绪；③ LLM 自评 `note_emotion`。
- 输出：按情绪选表情包，整轮自然结束发 image 段，打断则清空；`$` 或 `\x1e` 分段，间隔 1–3s / 4–8s；emoji 标签解析；格式命令保留换行。

### 4.7 M11 意图与工具

- 意图：规则前置（命令/URL/时间词）+ LLM few-shot（提醒/搜索/内容生成/闲聊），3 次重试上限，JSON Schema 校验。
- 提醒：`target_time + content`，语音提醒走 M12；**DB 持久化**（修复 1.4 重启丢失）；APScheduler `cron/interval`；安静时段 22:00–08:00。
- 主动消息：随机间隔问候，与提醒共用发送通道。
- 联网：SearXNG（可选独立服务）→ Crawl4AI 抓取 → LLM 摘要 → 注入 prompt；URL 直接提取。外部内容包在不可信数据块中，防提示注入。
- 自动更新：HMAC 签名 + 全量备份 + SHA256 + 白名单解压 + 回滚 + 公告 + 延迟重启，去掉静默遥测。

### 4.8 M12 多模态服务

- ASR：SenseVoice → 文本 + 情绪标签，失败回退 faster-whisper。
- TTS：清洗文本 → CosyVoice → mp3 → audio 段；edge-tts 仅原型基线。
- 视觉：Qwen3-VL（vLLM OpenAI 兼容端点）→ 描述/OCR → 注入上下文，100MB 上限。
- 图像生成：配置开关，默认关闭，统一走 OpenAI 兼容图片 API。

### 4.9 M13 安全与危机干预

- 认证：首次 setup 仅本机；scrypt(n=2^17)；JWT HS256 TTL 8h + 吊销表；登录限流 5 次/15 分钟；`compare_digest`。
- 密钥：Fernet 密钥环，配置用 `@secret:<name>` 引用；权限 0600 / icacls。
- Web 安全：Origin 白名单、CSP、nosniff、X-Frame-Options=DENY、HSTS；目录穿越防护。
- 隐私：数据导出/删除、日志脱敏、媒体定期清理、不静默上传遥测。
- **危机干预三层管线**：① 规则关键词 + 否定语境；② 中文风险分类器（自建/微调，不用 star 个位数的原型直接上线）；③ LLM 复核。命中即中断角色扮演，固定话术表达关心、提供当地 24h 热线、声明"我不是专业医疗人员"，写审计日志并可选通知管理员；绝不给出医疗建议；上线前须专业心理人员评审。
- 未成年人：注册提示监护人同意，不做情感依赖强化设计。

### 4.10 M14/M15/M16 数据、管理台与运维

- 数据模型见第 5 节；Qdrant payload 含 `tenant_id, user_id, persona_id, kind, source_id, created_at, importance`。
- 控制台页面：总览、配置向导、账号权限、角色编辑、世界书、任务提醒、聊天调试（mock 注入）、日志、更新管理。
- 管理 API 见第 6 节；配置热重载（LLM/人设/世界书）。
- 可观测：OpenTelemetry → Langfuse（仅 MIT 部分）；结构化日志 + 环形缓冲；promptfoo 回归集进 CI。
- 部署：Docker Compose 拉起 `app / postgres / qdrant / redis / langfuse(可选) / searxng(可选) / vllm(可选)`。

### 4.11 M17 独立客户端

- PWA 主交付：复用 Vue3 聊天界面 + `manifest.webmanifest` + Service Worker（应用壳缓存、断线占位页），可安装到桌面/手机；Electron 壳可选。
- 只走 M15 的 `/api` + WebSocket；JWT 存安全 Cookie 或 `sessionStorage`；与控制台共用账号。
- 能力：文字/图片/语音收发、会话列表、人设切换、提醒查看、断线重连 + 未发送队列；敏感配置留在管理台。
- 离线：缓存最近会话与界面壳，消息入队，恢复后按 `msg_id` 去重重放；Web Push 为增强项。

### 4.12 调研基线（模块选型的依据）

| 维度 | `sheep719/KouriChat` 1.4.3.2 | 上游 `KouriChat/KouriChat` 1.5.0.2 |
|---|---|---|
| 形态 | 单体：Flask + 桌面自动化 | 插件化：cordis-python + 私有 `elixir` wheel |
| 持久化 | SQLite 单表 + 文件记忆 | JSONL，无数据库/向量库/embedding |
| 接入 | 微信桌面自动化 | CLI / OneBot v11 / OpenClaw 微信网关 |
| WebUI | Flask + Bootstrap | aiohttp API + Vue3 |
| 安全 | 裸 SHA256、局域网免密 | scrypt + Fernet + JWT + CSP |
| 短板 | 微信强绑定、提醒仅内存、无语义记忆、无 ASR | elixir 黑盒、无意图/向量、图片语音未实现、人设目录空 |

1.4 继承能力：消息防抖、人设+记忆+世界观装配、`$` 分段与表情、两级记忆、7 种内容生成、意图识别、定时与主动消息、图片识别、TTS、WebUI、自动更新。
1.5 继承优点：插件装配与事件总线、统一消息段、会话键隔离、打断机制、三类记忆与窗口压缩、Fernet/JWT 安全底座、Web 控制台。

**开源组件核实（2026-12-10）**：Mem0 70,281（Apache-2.0）、Qdrant 35,956（Apache-2.0）、LangMem 1,819（MIT）、LangGraph 46,066（MIT）、Mia 权重 Apache-2.0、emotion2vec+ 1,220（权重 Apache-2.0）、Character Card V2/V3 206/121、SillyTavern 36,603（AGPL，仅参考机制）、Crawl4AI 88,711（Apache-2.0）、SearXNG 40,379（AGPL，独立服务）、SenseVoice 9,906（MIT）、CosyVoice 24,688（Apache-2.0）、Qwen3-VL 20,315（Apache-2.0）、vLLM 98,578（Apache-2.0）、Langfuse 38,438（MIT 主体）、promptfoo 28,207（MIT）、APScheduler 7,746（MIT）。

**禁止进入主代码**：SillyTavern / SearXNG / Firecrawl 自部署（AGPL）、Dify（修改版 Apache）、Fish Speech（营收门槛）、edge-tts（LGPLv3）、Open WebUI（品牌条款）、旧 Qwen-VL（非 Apache）、已归档 AutoGen（CC-BY）、以及任何腾讯系 SDK。详情见 `dependency-policy.md`。

---

## 5. 数据模型（M14）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `users` | id, tenant_id, username, password_hash, kdf, role, status, created_at | RBAC |
| `personas` | id, tenant_id, name, card_json, version, active, created_at | PersonaCard |
| `sessions` | id, tenant_id, user_id, persona_id, channel, chat_id, state_json, updated_at | 会话状态 |
| `messages` | id, session_id, role, segments_json, model, tokens, created_at | 原始消息 |
| `memory_facts` | id, tenant_id, user_id, persona_id, fact, embedding_id, confidence, valid_from, superseded_by | 语义事实 |
| `emotion_events` | id, session_id, source, label, vad_json, created_at | 情绪轨迹 |
| `worldbook_entries` | id, persona_id, keys_json, content, order_no, position, scan_depth, sticky, cooldown, vectorized | 世界书 |
| `reminders` | id, user_id, session_id, target_time, content, voice, cron_expr, status, created_at | 持久化提醒 |
| `tasks` | id, tenant_id, kind, cron_expr, payload_json, enabled, last_run | 定时任务 |
| `audit_logs` | id, actor, action, target, risk_level, detail_json, created_at | 安全/危机审计 |
| `secrets` | name, ciphertext, created_at | Fernet 密文 |
| `app_config` | key, value_json, updated_at | 配置 |

## 6. API 设计（M15）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/auth/setup` `/login` `/logout` | 初始化/登录/登出（setup 仅本机） |
| GET | `/api/auth/status` | 登录状态 |
| GET/POST | `/api/sessions` `/api/sessions/{id}/messages` | 会话与消息 |
| WS | `/ws/chat?session_id=` | 流式对话 |
| POST | `/api/chat/mock` | 注入假消息走完整链路 |
| POST | `/api/chat/interject` `/api/chat/stop` | 插话/强制停止 |
| GET/POST | `/api/personas` `/api/worldbook` | 角色卡与世界书 |
| GET/POST | `/api/reminders` `/api/tasks` | 提醒与任务 |
| GET/POST | `/api/settings` `/api/llm/test` `/api/llm/reload` | 配置与热重载 |
| GET | `/api/logs` `/api/dashboard` | 日志与仪表盘 |
| GET | `/api/privacy/export` `/api/privacy/delete` | 数据导出/删除 |
| POST | `/api/update/check` `/confirm` `/rollback` | 更新管理 |

所有写操作需 JWT + 租户校验；危机命中事件仅管理员可读审计日志。

---

# 第二部分 完成步骤（步骤视角）

## 7. 步骤总览

```mermaid
flowchart LR
    P0[Phase 0 合规基线<br/>已完成] --> P1[Phase 1 对话闭环<br/>进行中]
    P1 --> P2[Phase 2 人格记忆情感]
    P2 --> P3[Phase 3 工具主动能力]
    P3 --> P4[Phase 4 多模态]
    P4 --> P5[Phase 5 控制面运维]
    P5 --> P6[Phase 6 安全上线<br/>已完成]
    P6 --> P7[Phase 7 独立客户端<br/>已完成]
```

**每步交付格式统一**：步骤号 → 任务 → 产出（文件/能力）→ 验收条件 → 依赖步骤。下一步必须在上一步验收通过后开始。

---

### Phase 0 — 合规与基线（已完成 ✅）

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S0.1 | 锁定五项决策 | `docs/00-decisions.md` | 五项均有书面结论 | — |
| S0.2 | 写明许可与归属 | `LICENSE` / `NOTICE.md` | 明确非商用、不复制源码、保留归属 | S0.1 |
| S0.3 | 冻结功能矩阵与模块总表 | 本文第 3 节 | 33 项功能、17 个模块可追踪 | S0.1 |
| S0.4 | 建立仓库与 CI | `.github/workflows/ci.yml` / `tools/check_policy.py` | 合规扫描 + compileall 通过 | S0.1 |
| S0.5 | 建立 Docker 基线 | `Dockerfile` / `docker-compose.yml` / `.env.example` | `docker compose config` 通过 | S0.1 |
| S0.6 | 同步远端 | main 分支提交 `f9775ab` | `origin/main` 可访问，工作树干净 | S0.2-S0.5 |

---

### Phase 1 — 对话闭环 MVP（已完成 ✅ 2026-12-10）

目标：一条消息从适配器进、LLM 出、分段回到用户。

> 验收记录：`pytest` 40 passed；合规扫描 + compileall 通过。九步 S1.1–S1.9 全部交付，落地文件见 `src/` 与 `tests/`；网关请求用 `httpx.MockTransport` 完成，无真实密钥依赖。修复记录：本地端点默认端口由 8000 改为 8001 避免与应用冲突；`SettingsConfigDict` 改从 `pydantic_settings` 导入；WebAdapter 路由按 session_key 优先以匹配完整会话键。

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S1.1 | 安装依赖并锁定版本 | `.venv` / `requirements.txt` | `python -c "import fastapi,langgraph"` 成功 | S0.5 |
| S1.2 | 实现 M02 消息模型 | `src/models/message.py` | Segment/Inbound/Outbound 单测通过 | S1.1 |
| S1.3 | 实现 M03 事件总线与命令路由 | `src/core/events.py` / `src/core/router.py` | emit/relay/stop 与 `/` 命令解析单测通过 | S1.2 |
| S1.4 | 实现 M06 LLM 网关双模式 | `src/llm/gateway.py` | API/本地两种端点均能完成一次请求；重试上限 3 | S1.1 |
| S1.5 | 实现 M05 编排器最小图 | `src/orchestrator.py` | prepare→generate→segment 状态机跑通 | S1.3 S1.4 |
| S1.6 | 实现 M04 会话管理 | `src/core/session.py` | 8s 防抖、`/stop` 生效、换会话不串历史 | S1.5 |
| S1.7 | 实现 M01 Web/CLI 适配器 | `src/adapters/web.py` / `cli.py` / `src/api/routes.py` | WebSocket 收发 + CLI 对话各跑通一次 | S1.6 |
| S1.8 | 实现 M15 最小控制台 | `src/static/index.html` | 配置 LLM、聊天窗口、日志三项可用 | S1.7 |
| S1.9 | 端到端验收 | `tests/test_e2e.py` | 多轮连续对话、分段发送、密钥不明文落盘 | S1.8 |

**风险**：流式与打断并发 → 用 asyncio 任务 + 取消令牌；本机 pip 镜像异常 → 用 `--index-url https://pypi.org/simple --proxy http://127.0.0.1:7897`。

---

### Phase 2 — 人格、记忆与情感（已完成 ✅ 2026-12-10）

目标：对齐 1.4"像一个人"的体验，并补上语义检索。

> 验收记录：`pytest` 102 passed；合规 / attribution / compileall 通过。S2.1–S2.10 全部交付：`src/storage/`、`src/persona/`、`src/memory/`、`src/emotion/`、`src/content/` + `src/context.py`（装配进编排器）。人格卡支持 avatar.md 与 .krp 导入；记忆四级（L1 窗口 / L2 情景 / L3 语义混合召回+冲突消解 / L4 摘要日记）；情绪分类+VAD+融合落 emotion_events；表达层分段节奏与打断清空；7 种内容命令。开源复用按"博采众长"规则执行：VADER（MIT）normalize 函数一处，逐处登记于 `THIRD_PARTY.md`，许可证存 `third_party/licenses/`，`tools/check_attribution.py` 校验单一来源 ≤30%。

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S2.1 | 建立 M14 数据仓储 | PostgreSQL / JSONL / Redis 接入 | 会话与消息可持久化重启恢复 | S1.9 |
| S2.2 | 实现 M09 PersonaCard | Schema + `avatar.md`/`.krp` 导入脚本 | 两种旧格式都能导入并生效 | S2.1 |
| S2.3 | 实现 M09 世界书 | 多条目 + 触发算法 | 关键词触发、order 注入、token 预算生效 | S2.2 |
| S2.4 | 实现 M08 记忆 L1/L2 | 工作记忆 + 情景日志 | 按 round_id 与时间窗可取回 | S2.1 |
| S2.5 | 实现 M08 记忆 L3 | Mem0 + Qdrant + 混合召回 | 跨会话记住偏好并可语义召回；冲突写 `superseded_by` | S2.4 |
| S2.6 | 实现 M08 记忆 L4 | 摘要 + 日记 | 超阈值轮数自动压缩；日记可读 | S2.5 |
| S2.7 | 实现 M10 情绪状态 | Mia 分类 + 自评融合 + VAD | 情绪随对话变化并落 `emotion_events` | S2.5 |
| S2.8 | 实现 M10 表达 | 表情包选择 + 分段节奏 | 整轮结束发图，打断清空 | S2.7 |
| S2.9 | 实现 7 种内容生成 | 命令 + 模板 | `/diary` 等 7 命令产出符合模板 | S2.2 |
| S2.10 | 阶段验收 | 回归集 | 换人设记忆隔离；7 命令全部通过 | S2.9 |

**风险**：Mem0 抽取噪声 → 置信度阈值 + 人工校正入口。

---

### Phase 3 — 工具与主动能力（已完成）

目标：补齐 1.4 的意图、提醒、搜索、群聊、多用户。

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S3.1 | 实现 M11 意图识别 | 规则 + LLM few-shot | 五类意图分类正确，重试上限 3 | S2.10 |
| S3.2 | 实现提醒持久化 | `reminders` 表 + 解析 | 重启后提醒仍存在 | S3.1 |
| S3.3 | 实现 M16 调度 | APScheduler cron/interval + 安静时段 | 定时任务按时触发，安静时段延迟 | S3.2 |
| S3.4 | 实现主动消息 | 随机间隔问候 | 与提醒共用发送通道 | S3.3 |
| S3.5 | 实现联网搜索 | SearXNG(可选) + Crawl4AI + URL 提取 | 结果进入回答并标注来源；无提示注入 | S3.1 |
| S3.6 | 实现群聊 | 群会话 + @ 机器人 + 群人设 | 群 @ 与私聊记忆互不污染 | S2.10 |
| S3.7 | 实现多用户 RBAC | 用户表 + 角色权限 | 管理员/普通用户权限隔离 | S2.1 |
| S3.8 | 实现 M01 通用协议适配器 | OneBot v11 正反 WS | 收发消息，无腾讯系接入代码 | S3.6 |
| S3.9 | 阶段验收 | 回归集 | 提醒持久化 + 搜索来源 + 群聊隔离 | S3.8 |

---

### Phase 4 — 多模态（已完成）

目标：把 1.4 的占位功能做成真功能。

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S4.1 | 部署 ASR 服务 | SenseVoice + faster-whisper 兜底 | 语音转文本与情绪标签正确 | S3.9 |
| S4.2 | 部署 TTS 服务 | CosyVoice + 文本清洗 | 回复可发出 audio 段 | S4.1 |
| S4.3 | 接入语音情绪 | emotion2vec+ → M10 | 语音情绪影响回复语气 | S2.7 S4.1 |
| S4.4 | 部署视觉服务 | Qwen3-VL + vLLM | 发图能得到基于内容的回应 | S4.2 |
| S4.5 | 图像生成（可选） | OpenAI 兼容图片 API，默认关 | 开启后可生成并发送图片 | S4.4 |
| S4.6 | 媒体治理 | 对象存储 + 清理策略 | 超限拒绝，过期清理 | S4.5 |

**风险**：GPU 资源不足 → 降级 API 模式并限并发。

---

### Phase 5 — 控制面与运维（已完成 ✅ 2026-12-11）

目标：可配置、可观测、可升级。

> 实现取舍：控制面采用无构建的原生 SPA（9 个控制页 + 聊天页），避免引入前端构建链；OTLP 为可选导出，本地追踪环默认可用；回归集使用 YAML 描述的离线用例（promptfoo 风格），三方可选依赖不进入主代码。验收：`pytest` 234 passed，合规/归属/语法/评测套件全过。

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S5.1 | 实现 M15 完整控制台 | `src/static/index.html` 10 视图 + 控制 API | 总览/配置/账号/角色/世界书/任务/调试/日志/更新可用 | S4.6 |
| S5.2 | 配置热重载与密钥 | `src/security/secrets.py`、`@secret:` 引用、`AppState.save_settings/reload` | 改 LLM 配置无需重启；密钥不明文落盘 | S5.1 |
| S5.3 | 实现 M16 可观测 | `src/observability/` 结构化日志/追踪环/OTLP 导出 | 单次调用可追踪 prompt 摘要/token/耗时 | S5.1 |
| S5.4 | 建立评测 CI | `evals/*.yaml` + `tools/run_eval.py` + CI 步骤 | 离线回归与基线防御用例通过 | S5.3 |
| S5.5 | 实现更新与回滚 | `src/ops/updater.py` + 构建/备份脚本 | 签名/摘要失败拒绝，写入失败自动回滚 | S5.4 |
| S5.6 | 部署验收 | Docker 启动命令修复 + 备份脚本 + 全量验收 | 健康检查端点可用，备份可生成 | S5.5 |

---

### Phase 6 — 安全加固与上线（已完成 ✅ 2026-12-11）

目标：敢于面对真实用户。

> 实现取舍：`src/security/` 下新增 crisis / referral / guardrails / privacy / ratelimit 五个自研模块，无新增第三方依赖。危机规则与本地分类器默认 Always-on，LLM 复核与管理员通知可选且默认关闭；编排器 `guard` 节点在人格/推理前短路高危与越狱输入。评测套件扩展 `guardrail`/`crisis` 两类离线用例。验收：`pytest` 271 passed，评测 11/11，压测限流生效。**上线前仍需心理健康专业人员对 `docs/03-safety-review-and-release.md` 的 R1–R7 签字确认。**

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S6.1 | 实现 M13 危机三层管线 | `src/security/crisis.py` + 编排器 guard 短路 | 高危样本 100% 命中并短路 | S5.6 |
| S6.2 | 固定转介话术与审计 | `src/security/referral.py` + 管理员可读审计 | 命中后中断角色扮演、提供热线、声明非医疗 | S6.1 |
| S6.3 | 红队测试 | `src/security/guardrails.py` + `evals/redteam.yaml` | 越狱/套取/隐私用例有防御或登记 | S6.2 |
| S6.4 | 隐私工程 | `src/security/privacy.py` + 仓储隐私方法 | 导出/删除/保留期，无明文凭证日志 | S6.3 |
| S6.5 | 压测与限流 | `src/security/ratelimit.py` + `tools/loadtest.py` | 三级限流压测下生效 | S6.4 |
| S6.6 | 专业评审与发布 | `docs/03-safety-review-and-release.md` + 首屏免责声明 | 评审表/免责/隐私/发布清单齐备 | S6.5 |

---

### Phase 7 — 独立客户端（已完成 ✅）

| 步骤 | 任务 | 产出 | 验收 | 依赖 |
|---|---|---|---|---|
| S7.1 | PWA 壳 | `src/static/manifest.webmanifest` + `sw.js` + `icon.svg` + 根路由 | 安装性字段齐备，SW 预缓存应用壳 | S5.1 |
| S7.2 | 复用聊天界面 | `src/static/client.html` + `client.css` + `client.js` | 会话列表/收发/人设切换/连接状态可用 | S7.1 |
| S7.3 | 离线与重连 | `WebAdapter.is_duplicate` + ack + localStorage 队列 + 退避重连 | 重连重放相同 msg_id 不重复入队 | S7.2 |
| S7.4 | 端到端验收 | `tests/test_pwa_client.py` + 全量检查 | 279 passed；仅同源请求、无第三方消息平台依赖 | S7.3 |
| S7.5 | Electron 壳（可选） | `desktop/` 包装 + 托盘 | 配置与说明齐备，非硬验收 | S7.4 |

---

## 8. 功能验收清单（上线前逐项打勾）

`□ 多用户  □ 私聊  □ 群聊@  □ 角色扮演  □ 人设导入  □ 世界书  □ 分段  □ 表情包  □ emoji  □ 短期记忆  □ 核心记忆  □ 语义检索  □ 摘要/日记  □ 情绪状态  □ 7内容命令  □ 意图识别  □ 提醒持久化  □ 定时主动消息  □ 联网搜索  □ 图片识别  □ 图像生成  □ ASR  □ TTS  □ 语音情绪  □ 打断/停止  □ Web配置  □ 角色编辑  □ 仪表盘/日志  □ 密钥加密  □ 签名更新/回滚  □ 通用协议适配器  □ 危机干预  □ 评测CI  □ 独立客户端(PWA)`

---

# 第三部分 基线与风控

## 9. 已确认决策与执行基线

| 议题 | 用户决策 | 对设计的约束 |
|---|---|---|
| 用途 | 非商业研究 | 遵守 DeepAnima License v1.2；不复制源码；不得商业化；保留归属 |
| 平台 | 不接入微信 | 全链路不引入微信/QQ/企业微信 SDK、wxauto、OpenClaw 微信网关 |
| 部署 | Docker Compose | `docker compose up` 为默认路径，保留本机 `uvicorn` 直跑 |
| 模型 | API 与本地均可使用 | M06 统一 OpenAI 兼容协议，配置切换远程 / vLLM / Ollama |
| 范围 | 独立客户端纳入 | Phase 7 交付 PWA，Electron 壳可选，计入验收清单 |

## 10. 风险登记册

| 风险 | 等级 | 缓解 | 关联步骤 |
|---|---|---|---|
| DeepAnima 非商用许可限制商业化 | 高 | 仅参考架构、自研实现；商用前取得书面授权 | S0.2 |
| 平台红线理解偏差 | 已关闭 | 已确认不接入；CI 扫描腾讯系 SDK | S0.4 |
| 危机干预误判/漏判 | 高 | 三层管线 + 专家评审 + 审计 + 可关阈值 | S6.1-S6.6 |
| elixir 替换后行为差异 | 中 | promptfoo 固化关键对话回归集 | S5.4 |
| Mem0 抽取噪声污染记忆 | 中 | 置信度阈值 + 人工校正 | S2.5 |
| 外部检索内容提示注入 | 中 | 不可信数据块包裹 + 工具权限最小化 | S3.5 |
| AGPL/LGPL 组件误入主代码 | 中 | 依赖准入清单 + CI 许可证扫描 | S0.4 S5.4 |
| GPU 资源不足 | 中 | API 模式降级 + 并发限制 + 缓存 | S4.1-S4.4 |
| 多实例调度重复触发 | 低 | 单实例调度器或 Redis 锁 | S3.3 |
| 自动更新破坏用户数据 | 中 | 全量备份 + 白名单解压 + 一键回滚 | S5.5 |

## 11. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-10 | 初稿：调研、功能矩阵、架构、7 阶段路线 |
| v0.2 | 2026-12-10 | 锁定五项决策；独立客户端纳入；新增第 4.11 节 |
| v0.3 | 2026-12-10 | **模块化重构**：新增 17 个模块总表与依赖图、模块边界规则、模块规格编号；完成步骤改为编号步骤表（S0.x–S7.x），每步含产出与验收 |
| v0.4 | 2026-12-11 | Phase 5 完成：控制台扩展、密钥环与热重载、追踪与 OTLP、离线评测 CI、签名更新与回滚、部署启动命令修复 |
| v0.5 | 2026-12-11 | Phase 6 完成：危机三层管线与转介审计、运行时护栏、隐私工程、三级限流与压测、安全评审与发布材料 |
| v0.6 | 2026-12-11 | Phase 7 完成：PWA 壳（manifest/SW/图标）、独立聊天界面、msg_id 幂等与离线重连队列、可选桌面壳 |
