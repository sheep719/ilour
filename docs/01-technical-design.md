# 大语言模型情感陪伴对话系统 — 技术设计与实施路线

> 版本：v0.2（已确认决策，进入实施）  
> 日期：2026-12-10  
> 目标：以 `sheep719/KouriChat`（1.4.3.2）与上游 `KouriChat/KouriChat`（1.5.0.2）为功能与架构参考，整合 GitHub 成熟开源组件，自研一套**功能对齐 KouriChat 完成态**、且可审计可维护的情感陪伴对话系统。  
> 本文分两部分：**第一部分 技术设计**、**第二部分 完成步骤流程**。

---

## 0. 执行摘要

调研后有三个必须先说清的结论，它们直接决定技术路线：

1. **许可证红线**：两个仓库的 `LICENSE` 均为 **DeepAnima License v1.2（Non-Commercial）**——仅供非商业教育/研究，禁止商业性二次开发与竞争性产品，再分发需保留归属与许可全文。因此本方案是**参考架构与功能语义、自研实现**，不复制 KouriChat 源码；若未来有商业计划，必须先向权利方取得授权。README 徽章写的 `FSL` 与实际许可证不一致，以 `LICENSE` 文件为准。
2. **平台红线（已确认）**：你指定的 `sheep719/KouriChat` 仓库标题写明**「禁止接入微信、QQ等腾讯系软件」**；但它的 README 挂满 QQ 群，1.4 代码用 `wxauto/uiautomation` 做微信桌面自动化，1.5 又通过 OpenClaw 网关做微信个人号登录。**这两者互相矛盾**。你已确认**不接入微信**，据此本设计按仓库标题约束执行：**不接入微信/QQ/企业微信等腾讯系平台**，改用通用适配器（Web Chat、CLI、OneBot v11 通用协议、可选 Telegram/Discord）。
3. **"完成状态"要重新定义**：KouriChat 自称已实现的功能里有相当一部分是配置占位或未落地代码（图像生成未实现、图片识别仅透传、语音未接 ASR/TTS、多用户只是单管理员、群聊发送仅 OneBot 侧、长记忆只是 JSONL + 子串匹配、独立客户端不存在）。本方案把"完成"定义为**可验收的功能矩阵**（见第 2 节），用开放组件真正补齐这些缺口，而不是照抄 README。

**已确认的决策（2026-12-10）**：① 用途为非商业研究，严格按 Non-Commercial 许可证执行；② 不接入微信/QQ 等腾讯系平台；③ 部署基线为 **Docker Compose**（同时保留本机直接运行方式）；④ 模型侧 **API 与本地双模式均须支持**（OpenAI 兼容 API / 本地 vLLM、Ollama 统一走同一网关）；⑤ **独立客户端纳入本次完成范围**。

技术路线一句话：**FastAPI + LangGraph 编排 + Mem0/Qdrant 语义记忆 + SillyTavern 风格世界书 + SenseVoice/CosyVoice/Qwen3-VL 多模态 + Vue3 管理台 + PWA/桌面独立客户端 + Docker Compose 单机部署**，全部核心依赖为 MIT/Apache-2.0，源码可审计。

---

# 第一部分 技术设计

## 1. 调研事实基线

### 1.1 两个参考仓库的真实状态

| 维度 | `sheep719/KouriChat`（用户指定） | `KouriChat/KouriChat`（上游） |
|---|---|---|
| 版本 | 1.4.3.2（2025-09-21） | 1.5.0.2（README 标"1.5 重构·开发版"） |
| 形态 | 单体 Python：Flask WebUI + 桌面自动化主循环 | 插件化：cordis-python 内核 + 不公开的 `elixir` wheel |
| 语言/依赖 | Python，openai / Flask / SQLAlchemy / APScheduler / wxauto / fish-audio-sdk | Python ≥3.14，cordis-python / elixir（本地 wheel）/ aiohttp / cryptography / websockets |
| 持久化 | SQLite 单表 `chat_messages` + 文件记忆 | JSONL Store（elixir），无数据库、无向量库、无 embedding |
| 接入 | 微信桌面自动化（wxauto、UIAutomation、点击器） | CLI、OneBot v11（正/反 WS）、OpenClaw 网关（微信个人号） |
| WebUI | Flask + Bootstrap + Jinja2，配置/角色/任务/仪表盘 | aiohttp API + Vue3/Vite/TS，6 个页面 |
| 安全 | 裸 SHA256 密码、局域网免密、无 JWT | scrypt(2^17) + Fernet + 手写 HS256 JWT + 登录限流 + CSP |
| 核心短板 | 微信强绑定、意图识别无限重试、提醒仅内存、无语义记忆、无 ASR | elixir 黑盒、无意图识别/向量检索、图片与语音未实现、群聊发送未落地、人设目录为空 |

### 1.2 从 1.4 继承的"必须复刻"能力

- 消息合并防抖（8s 窗口）、连续消息拼接、按用户/群独立队列；
- 人设 + 核心记忆 + 世界观 + 群聊关系 的 system prompt 装配；
- `$` 分段 + `[happy]/[sad]/[angry]/[love]/[neutral]` 情感表情标签 + 随机发送间隔；
- 两级文件记忆：`short_memory.json`（最近 N 轮）+ `core_memory.json`（每 10 轮 LLM 提炼 50–100 字）；
- 7 种角色内容生成：`/diary /state /letter /list /pyq /gift /shopping`，各自提示词模板；
- 意图识别：提醒（含语音提醒）与联网搜索，few-shot + 独立小模型调用；
- 提醒/定时任务：cron + interval + 主动消息 + 安静时段；
- 图片识别（视觉模型）、TTS、联网搜索与 URL 内容提取；
- WebUI：配置向导、角色编辑、世界书、任务管理、仪表盘、日志、更新管理；
- 自动更新：签名校验、全量备份、SHA256、回滚、公告、延迟重启。

### 1.3 从 1.5 继承的架构优点

- **插件化装配 + 事件总线**：`[[adapters]] → [[plugins]]` 顺序决定订阅顺序，`MessageReceive → Command → Private/Group` 的 relay 链，`stop()` 截断，插件卸载时注销订阅；
- **统一消息段模型**：`Segment(type, data)`，适配器只做入向 emit / 出向 send；
- **会话键隔离**：`session_key(channel, sender)`，私聊按用户、群聊按群收敛；
- **打断机制**：`interject()` 半途插话、`force_stop()` + `/stop` 强制停止、pending 队列补跑；
- **三类记忆 + 窗口压缩**：情绪记忆、长期摘要（超 `max_count` 轮压缩最老轮次）、日记；
- **安全底座**：Fernet 密钥环 + `@secret:` 引用、scrypt 管理员哈希、JWT 吊销表、首次 setup 仅限本机；
- **Web 控制台**：配置热重载 LLM、mock 消息注入、日志环形缓冲、CSP 等安全响应头。

### 1.4 开源组件核实结论（stars 核实于 2026-12-10）

| 缺口 | 推荐组件 | 核实 stars | 许可证 | 集成方式 |
|---|---|---|---|---|
| 语义记忆 | Mem0 / Qdrant | 70,281 / 35,956 | Apache-2.0 / Apache-2.0 | 库 + 自托管向量库 |
| 记忆整理 | LangMem | 1,819 | MIT | 库（与 LangGraph 原生集成） |
| Agent 编排 | LangGraph | 46,066 | MIT | 库，替换不公开 elixir wheel |
| 中文情感 | Mia（权重）/ emotion2vec+（语音） | 未核实 / 1,220 | 权重 Apache-2.0 / 权重 Apache-2.0 | 模型服务；代码许可需另行确认 |
| 角色卡/世界书 | Character Card V2/V3 规范、SillyTavern | 206 / 121 / 36,603 | 无 LICENSE / MIT / AGPL-3.0 | **仅参考字段与触发算法**，不复制代码 |
| 联网抓取 | Crawl4AI | 88,711 | Apache-2.0 | 库，自托管 |
| 搜索后端 | SearXNG | 40,379 | AGPL-3.0 | 独立服务，网络调用，不嵌入主代码 |
| ASR / TTS | SenseVoice / CosyVoice | 9,906 / 24,688 | MIT / Apache-2.0 | 模型服务 |
| 视觉 | Qwen3-VL + vLLM | 20,315 / 98,578 | Apache-2.0 / Apache-2.0 | OpenAI 兼容 API |
| 可观测/评测 | Langfuse（仅 MIT 部分）/ promptfoo | 38,438 / 28,207 | MIT 主体 / MIT | 自托管 + CI |
| 调度 | APScheduler | 7,746 | MIT | 进程内嵌入 |

**明确不引入主代码**：SillyTavern（AGPL）、SearXNG（AGPL）、Firecrawl 自部署（AGPL）、Dify（修改版 Apache，多租户需商业授权）、Fish Speech（年营收 ≥50 万美元需授权）、edge-tts（LGPLv3 + 依赖微软在线服务）、Open WebUI（自定义许可，>50 终端用户品牌限制）、旧 Qwen-VL（非 Apache）、已归档的 AutoGen（CC-BY）。危机干预类开源项目（SHALA 等 star 个位数）**只参考流程，绝不直接用于真实用户**。

---

## 2. 完成态功能矩阵（验收基线）

图例：**继承**=照搬功能语义；**增强**=用开源组件重做；**新增**=KouriChat 没有；**排除**=因平台红线不做；**占位**=KouriChat 只有配置或空实现，本方案必须补真。

| # | 功能 | KouriChat 状态 | 本方案 | 实现载体 |
|---|---|---|---|---|
| 1 | 多用户与鉴权 | 1.4 单管理员；1.5 仅管理员 | 增强 | 用户表 + RBAC + JWT + scrypt |
| 2 | 私聊对话 | 已有 | 继承增强 | Web Chat / CLI / OneBot 适配器 |
| 3 | 群聊与 @ 机器人 | 1.4 有；1.5 仅入向 | 增强 | 群会话 + 自动 @ + 群人设 |
| 4 | 沉浸式角色扮演 | 已有 | 增强 | PersonaCard Schema + 心核/智核 prompt |
| 5 | 对话分段 `$` / `\x1e` | 已有 | 继承 | 输出后处理器 |
| 6 | 情感化表情包 | 已有（本地图） | 增强 | 情绪状态 → 表情选择 → image 段 |
| 7 | emoji 标签 | 1.4 有 | 继承 | `[happy]` 等标签解析 |
| 8 | 短期记忆 | 已有 | 增强 | 会话窗口 + Redis |
| 9 | 核心记忆（提炼） | 已有 | 增强 | Mem0 事实抽取 + 冲突消解 |
| 10 | 长期摘要 / 日记 | 1.5 有 | 增强 | LLM 摘要 + 分层存储 |
| 11 | 语义检索 | **无**（仅子串） | 新增 | Qdrant + rerank |
| 12 | 情绪状态建模 | 隐式（note_emotion） | 新增 | Mia/emotion2vec + VAD 状态向量 |
| 13 | 世界书 / World Info | 1.4 单条占位 | 增强 | 多条目 + 关键词/向量触发 + token 预算 |
| 14 | 7 种角色内容生成 | 1.4 有 | 继承 | 命令 + 提示词模板 |
| 15 | 意图识别 | 1.4 有（独立小模型） | 增强 | 规则 + LLM few-shot，带重试上限 |
| 16 | 提醒 / 定时 / 主动消息 | 1.4 有但重启丢失 | 增强 | DB 持久化 + APScheduler |
| 17 | 联网搜索 / URL 提取 | 1.4 强绑定私有 API | 增强 | Crawl4AI + 可选 SearXNG |
| 18 | 图片识别 | 1.4 有，1.5 未实现 | 占位补真 | Qwen3-VL + vLLM |
| 19 | 图像生成 | **仅配置占位** | 占位补真 | 可选 SD/API，按配置开关 |
| 20 | 语音消息（ASR/TTS） | 1.4 TTS 有，1.5 无 | 占位补真 | SenseVoice + CosyVoice |
| 21 | 语音情感 | 无 | 新增 | emotion2vec+ |
| 22 | 打断 / 停止 | 1.5 有 | 继承 | `interject` / `force_stop` |
| 23 | WebUI 配置向导 | 两版都有 | 增强 | Vue3 控制台 |
| 24 | 角色编辑器 | 1.4 有 | 继承 | 结构化 PersonaCard 编辑 |
| 25 | 仪表盘 / 日志 | 两版都有 | 增强 | Langfuse + OTLP |
| 26 | 密钥加密 | 1.5 有 | 继承 | Fernet + `@secret:` |
| 27 | 自动更新 / 回滚 / 公告 | 1.4 有 | 增强 | 签名 + 备份 + 回滚，去掉静默遥测 |
| 28 | OneBot v11 兼容 | 1.5 有 | 继承（通用协议） | 适配器，不绑定腾讯平台 |
| 29 | 独立客户端 | **不存在** | **纳入** | PWA 优先 + Electron 壳可选，Phase 7 |
| 30 | 危机干预安全层 | 无 | 新增 | 三层管线 + 转介 + 审计 |
| 31 | 评测 / 回归 | 无 | 新增 | promptfoo CI |
| 32 | 微信 / QQ 接入 | 1.4/1.5 实质都有 | **排除** | 按仓库标题红线，不实现 |

---

## 3. 总体架构

### 3.1 分层视图

```text
┌─ 接入层 Adapters ─────────────────────────────────────────────┐
│ Web Chat(WS/SSE) │ CLI │ OneBot v11(通用) │ 可选 Telegram/Discord │
│ 统一 InboundMessage / OutboundMessage / Segment(text,image,audio)│
└───────────────────────┬───────────────────────────────────────┘
                        │ emit
┌───────────────────────▼───────────────────────────────────────┐
│ API / 网关层  FastAPI  · JWT+RBAC  · 限流  · CSP/Origin  · 审计  │
└───────────────────────┬───────────────────────────────────────┘
                        │
┌───────────────────────▼───────────────────────────────────────┐
│ 编排层  LangGraph 状态机（替换 elixir 黑盒）                        │
│ 感知→安全→意图→记忆召回→人格/世界书装配→推理→工具→后处理→发送        │
│ 支持 interject / force_stop / 断点续跑 / pending 队列              │
└───────┬───────────────┬───────────────┬───────────────┬───────┘
        │               │               │               │
┌───────▼──────┐ ┌───────▼──────┐ ┌──────▼───────┐ ┌─────▼────────┐
│ LLM Gateway  │ │ Memory Svc   │ │ Persona/     │ │ Tool/Media   │
│ OpenAI兼容   │ │ Mem0+Qdrant  │ │ WorldInfo    │ │ 意图/提醒/    │
│ 多供应商     │ │ JSONL事件日志 │ │ 7内容生成器   │ │ 搜索/ASR/TTS/ │
│ 重试/降级    │ │ 摘要/日记/VAD │ │ 情绪表情包    │ │ 视觉/图生图   │
└───────┬──────┘ └───────┬──────┘ └──────┬───────┘ └─────┬────────┘
        │               │               │               │
┌───────▼───────────────────────────────────────────────────▼─────┐
│ 数据层  PostgreSQL(用户/会话/消息/提醒/审计) │ Qdrant(向量)         │
│ Redis(缓存/锁/流) │ 对象存储(媒体/JSONL) │ Secrets(Fernet/KMS)     │
└────────────────────────────┬────────────────────────────────────┘
┌────────────────────────────▼────────────────────────────────────┐
│ 运维层  Vue3 控制台 │ APScheduler │ Langfuse/OTel │ promptfoo CI  │
│ Docker Compose │ 签名更新+备份回滚 │ 结构化日志                      │
└─────────────────────────────────────────────────────────────────┘
```

### 3.2 一次消息的完整时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as Adapter
    participant G as API/LangGraph
    participant S as Safety
    participant M as Memory
    participant P as Persona/WorldInfo
    participant L as LLM Gateway
    participant O as 输出后处理
    U->>A: 文本/图片/语音
    A->>G: InboundMessage(Segment[])
    G->>S: 危机/违规审查（规则+分类器+LLM复核）
    alt 命中高危
        S-->>A: 固定转介话术 + 人工告警 + 审计
    else 通过
        G->>G: 意图识别(chat/reminder/search/content/command)
        G->>M: 召回(向量+关键词+时间衰减+重要性)
        G->>P: 装配人设/世界书/关系/情绪
        loop 多步推理
            G->>L: OpenAI 兼容请求（可流式）
            L-->>G: 回复片段/工具调用
            G->>G: 工具执行(搜索/提醒/图片/TTS)
        end
        G->>M: 写入事件日志/事实抽取/情绪更新
        G->>O: 分段 + 表情 + emoji + 打字节奏
        O-->>A: OutboundMessage(Segment[])
        A-->>U: 展示
    end
```

### 3.3 关键设计决策

| 决策 | 选择 | 理由 | 被否方案 |
|---|---|---|---|
| Web 框架 | FastAPI（异步 + WebSocket） | 原生 async、OpenAPI、与 LangGraph 契合 | Flask（1.4，同步）、aiohttp（1.5，手写鉴权） |
| 编排 | LangGraph | MIT、可审计、有状态/断点、与 LangMem 集成 | `elixir` 私有 wheel（黑盒、Python≥3.14 强绑定） |
| 数据库 | PostgreSQL + Qdrant + Redis | 事务/向量/缓存各司其职 | 纯 SQLite + JSONL（无法多用户/语义检索） |
| 记忆 | JSONL 只追加事件日志 + Mem0 + Qdrant | 原始可回溯 + 事实抽取 + 语义召回 | 仅子串匹配（1.5 现状） |
| 平台 | 通用适配器，无腾讯系 | 仓库标题红线 | wxauto / OpenClaw 微信个人号 |
| 搜索 | Crawl4AI + 可选 SearXNG 独立服务 | 许可干净，避免 AGPL 嵌入 | Firecrawl 自部署（AGPL） |
| TTS/ASR | CosyVoice / SenseVoice | Apache-2.0 / MIT，可自托管 | Fish Speech（营收门槛）、edge-tts（LGPL） |
| 前端 | Vue3 + Vite + TS 自研 | 品牌/多租户可控 | Gradio 仅原型；Open WebUI 有品牌条款 |

---

## 4. 核心模块详细设计

### 4.1 消息与事件总线（继承 1.5，开放实现）

- 数据结构：`Segment{type, data}`，type ∈ `text | image | audio | video | at | face | reply | file`；`InboundMessage{msg_id, channel, sender, chat_type, segments, timestamp}`；`OutboundMessage{channel, target, segments}`。
- 事件常量：`MESSAGE_RECEIVE / COMMAND_RECEIVE / MESSAGE_PRIVATE / MESSAGE_GROUP / NOTICE_RECEIVE / REQUEST_RECEIVE`。
- 流转：Adapter `emit(MESSAGE_RECEIVE)` → 安全钩子 → 命令路由（`/` 前缀 + `shlex.split`）→ `relay(COMMAND_RECEIVE)` → `relay(MESSAGE_PRIVATE|GROUP)` → 会话处理。`ctx.stop()` 截断；插件/节点卸载时注销订阅。
- 多用户：事件上下文携带 `user_id / tenant_id`，所有下游查询强制带租户过滤。

### 4.2 会话管理

- `session_key = tenant_id + channel_type + chat_id (+ user_id for private)`；换人设即换记忆命名空间（继承 1.5 的 `key|persona.id` 思路）。
- 消息防抖：每会话一个 asyncio.Queue，8s 窗口合并连续消息（`；` 连接），定时器触发处理。
- 忙时策略：`interject(text)` 插话；`/stop` 或配置词触发 `force_stop()`；启动窗口消息进 pending，结束后补跑。
- 安全性：队列有上限，超时丢弃并提示；防止单用户耗尽 LLM 配额。

### 4.3 LLM Gateway

- 单一 OpenAI 兼容接口，支持 DeepSeek / 硅基流动 / Kouri API / 本地 vLLM / Ollama；配置 `base_url, api_key, model, temperature, max_tokens`。
- 能力：指数退避重试（**上限 3 次**，禁止 1.4 那种 `while True`）、模型优先级与自动降级、`<think>` 段剥离、流式聚合、token/费用计量、失败时裸人设兜底。
- 提示词装配顺序（对应 1.4）：`系统风格(base.md) + 时间/农历/间隔 + 世界观(worldbook) + 人格卡 + 核心记忆 + 会话记忆 + 群聊关系 + 内容生成模板 + 用户输入`。
- 双核可选：保留 1.5 的"心核/智核"人格设定语义，用 LangGraph 的两个节点实现，不依赖 elixir。

### 4.4 记忆系统（核心升级）

四层：

| 层 | 介质 | 内容 | 写入 | 读取 |
|---|---|---|---|---|
| L1 工作记忆 | Redis / 进程内 | 当前窗口 N 轮 | 每轮 | 全量注入 |
| L2 情景日志 | PostgreSQL + JSONL 对象存储 | 原始轮次、工具结果、不可变事件 | 每轮 append | 按 round_id / 时间窗 |
| L3 语义记忆 | Mem0 + Qdrant | 抽取的事实、偏好、约定、关系，带 `user_id/persona_id/valid_from/confidence` | 每轮异步抽取、冲突更新、遗忘 | 向量召回 + 元数据过滤 + rerank |
| L4 摘要/日记 | PostgreSQL 文本 + LLM | 每 N 轮压缩摘要、情绪日记 | 条件触发 | 按相关性与时间注入 |

- 召回打分：`score = w1*向量相似度 + w2*关键词命中 + w3*时间衰减 + w4*重要性 + w5*情绪相关度`，Top-K 后 rerank，受 token 预算约束。
- 冲突消解：新事实覆盖旧事实时写 `superseded_by`，保留时序（借鉴 Graphiti 思路但不引入其依赖）。
- 1.4 的 `core_memory.json` 与 1.5 的 `EmotionMemory/LongTermMemory/DiaryMemory` 全部映射到 L3/L4，行为语义保持一致。
- 记忆隔离：`user_id + persona_id + tenant_id` 三元组；群聊关系从私聊记忆派生。

### 4.5 人格与世界书

- 统一 `PersonaCard` Schema（参考 Character Card V2/V3 字段语义，**不复制规范文本**）：
  `id, name, description, persona, scenario, system_prompt, post_history_instructions, example_dialogues, character_book[], expressions[], tools[], creator_notes, spec_version`。
- 兼容导入：1.4 `avatar.md`（八段式中文标题）与 1.5 `.krp` 目录（`index.toml + heart.prompt + reason.prompt + expressions/index.json + tools/*.py`）都写成转换脚本，统一落到 PersonaCard。
- 世界书（借鉴 SillyTavern 机制，自研实现）：条目含 `keys[], content, order, position, scan_depth, sticky, cooldown, vectorized, token_budget`；按 order 降序注入，递归激活有深度上限，sticky/cooldown 防抖，向量化条目走 Qdrant。
- 7 种内容生成器：命令 `/diary /state /letter /list /pyq /gift /shopping` → 模板文件 → 变量替换（人设名/用户名/中文日期/星期）→ 清洗 `$` 与表情标签 → 持久化到 `special_content/`。

### 4.6 情感与表达

- 情绪状态向量：6 类基础情绪 + VAD（效价/唤醒/支配度），每轮更新，持久化到 `emotion_events` 表。
- 情绪来源：① 文本分类器（Mia 权重）；② 语音情绪（emotion2vec+，经 FunASR 调用 Apache-2.0 权重）；③ LLM 自评 `note_emotion`（继承 1.5），三者加权融合。
- 输出表达：按情绪选择表情包（1.4 的 70+ 情绪类型 / 1.5 的 `send_expression`），整轮自然结束后发送 image 段；被打断则清空待发表情。
- 分段与节奏：`$` 或 `\x1e` 分段，逐段发送，间隔随机（1–3s / 4–8s），emoji 标签解析为系统 emoji；`/diary` 等格式命令保留原始换行。

### 4.7 意图、工具与主动能力

- 意图分类：规则前置（命令、URL、时间词）+ LLM few-shot（提醒/搜索/内容生成/闲聊），**带 3 次重试上限**，输出 JSON Schema 校验。
- 提醒：解析 `target_time + reminder_content`，语音提醒走 TTS；**任务持久化到 DB**（修复 1.4 重启丢失）；APScheduler `cron/interval`；安静时段（默认 22:00–08:00）延迟发送。
- 主动消息：随机间隔 `min_hours~max_hours` 主动问候，与提醒共用发送通道。
- 联网：意图命中 → 提炼 query → SearXNG（可选）→ Crawl4AI 抓取 → LLM 摘要 → 注入 prompt；URL 直接走 `extract_web_content`。所有外部内容标记来源，防止提示注入。
- 自动更新：签名校验（HMAC-SHA256）+ 全量备份 + 断点下载 + SHA256 + 白名单解压 + 回滚 + 公告 + 延迟重启；**去掉 1.4 的静默遥测与云端 monkey-patch**，更新行为对用户透明可关。

### 4.8 多模态

- ASR：音频段 → SenseVoice → 文本 + 情绪标签 → 进入主链；失败回退 faster-whisper。
- TTS：文本清洗（去 emoji/表情标签/控制字符）→ CosyVoice → mp3 → audio 段；edge-tts 仅原型基线。
- 视觉：图片/表情截图 → Qwen3-VL（vLLM OpenAI 兼容端点）→ 描述/OCR → 注入上下文；100MB 上限。
- 图像生成：配置化开关，默认关闭；接入时统一走 OpenAI 兼容图片 API，不绑定特定供应商。

### 4.9 安全、隐私与危机干预

- 认证：管理员首次 setup 仅限本机；密码 scrypt(n=2^17, r=8, p=1)；JWT HS256，TTL 8h，吊销表持久化；登录限流 5 次/15 分钟；`hmac.compare_digest`。
- 密钥：Fernet 本地密钥环，配置里用 `@secret:<name>` 引用；文件权限 0600 / Windows icacls。
- Web 安全：Origin 白名单、CSP、nosniff、X-Frame-Options=DENY、Referrer-Policy、HSTS；静态文件目录穿越防护。
- 数据：用户可导出/删除自己的全部数据；日志脱敏；媒体文件定期清理；不静默上传遥测。
- **危机干预三层管线**（新增，KouriChat 无）：
  1. 规则层：中英文自伤/自杀高危词与否定语境；
  2. 分类器层：中文风险分类模型（自建/微调，不用 star 个位数的原型直接上线）；
  3. LLM 复核层：固定 system prompt 判定 + 输出一致性检查。
  命中后：中断角色扮演，使用固定话术表达关心、提供当地 24h 心理援助热线、明确"我不是专业医疗人员"，写审计日志并可选通知管理员；**绝不给出医疗建议**。上线前必须由专业心理人员评审话术与阈值。
- 未成年人：注册时提示需监护人同意；不针对未成年人做情感依赖强化设计。

### 4.10 管理后台与运维

- 页面（对应 1.4/1.5）：总览（在线状态/会话数/调用量）、配置向导、账号与权限、角色编辑、世界书编辑、任务/提醒、聊天调试（含 mock 注入）、日志、更新管理。
- API：配置读写与热重载（LLM 密钥、人设、世界书）、LLM 连通测试、消息 mock、日志分页、任务 CRUD、更新检查/确认/回滚。
- 可观测：OpenTelemetry 埋点 → Langfuse（仅 MIT 部分）追踪 prompt/token/延迟/工具调用；结构化日志 + 环形缓冲；promptfoo 回归集进 CI。
- 部署：Docker Compose 一键拉起 `app / postgres / qdrant / redis / langfuse(可选) / searxng(可选) / vllm(可选)`；单机先跑通，再考虑水平扩展。

### 4.11 独立客户端（已确认纳入）

- **形态**：PWA 为主交付，复用 Vue3 控制台的聊天界面与组件库，添加 `manifest.webmanifest` + Service Worker（应用壳缓存、断线占位页），可安装到桌面与手机主屏；Electron 壳作为可选打包目标，提供系统托盘与本地文件访问，不作为验收硬条件。
- **通信**：只走后端 `/api` + WebSocket，不直连 LLM/数据库；JWT 存在安全 Cookie 或 `sessionStorage`，与 Web 控制台共用账号与会话，不另建用户体系。
- **能力边界**：文字/图片/语音消息收发、会话列表、人设切换、提醒查看、断线自动重连与未发送队列；配置编辑与敏感操作仍留在管理台。
- **离线策略**：离线时只缓存最近会话与界面壳，消息进入待发送队列；恢复网络后按序重放，去重依靠 `msg_id`。
- **通知**：Web Push 作为增强项（需 HTTPS 与用户授权），一期先做应用内提醒与手动刷新。
- **验收**：PWA 可安装、登录、收发消息、断线重连、消息不重复；Electron 壳可选；不依赖任何腾讯系平台服务。

---

## 5. 数据模型（核心表）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `users` | id, tenant_id, username, password_hash, kdf, role, status, created_at | RBAC |
| `personas` | id, tenant_id, name, card_json, version, active, created_at | PersonaCard |
| `sessions` | id, tenant_id, user_id, persona_id, channel, chat_id, state_json, updated_at | 会话状态 |
| `messages` | id, session_id, role, segments_json, model, tokens, created_at | 原始消息 |
| `memory_facts` | id, tenant_id, user_id, persona_id, fact, embedding_id, confidence, valid_from, superseded_by | 语义事实 |
| `emotion_events` | id, session_id, source, label, vad_json, created_at | 情绪轨迹 |
| `worldbook_entries` | id, persona_id, keys_json, content, order_no, position, scan_depth, sticky, cooldown, vectorized | 世界书 |
| `reminders` | id, user_id, session_id, target_time, content, voice, cron_expr, status, created_at | **持久化**提醒 |
| `tasks` | id, tenant_id, kind, cron_expr, payload_json, enabled, last_run | 定时任务 |
| `audit_logs` | id, actor, action, target, risk_level, detail_json, created_at | 安全/危机审计 |
| `secrets` | name, ciphertext, created_at | Fernet 密文 |
| `app_config` | key, value_json,updated_at | 配置 |

Qdrant payload 至少包含 `tenant_id, user_id, persona_id, kind, source_id, created_at, importance`，用于元数据过滤与租户隔离。

---

## 6. API 设计（节选）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/auth/setup` `/login` `/logout` | 初始化/登录/登出（setup 仅本机） |
| GET | `/api/auth/status` | 登录状态 |
| GET/POST | `/api/sessions` `/api/sessions/{id}/messages` | 会话与消息 |
| WS | `/ws/chat?session_id=` | 流式对话（或 SSE 备选） |
| POST | `/api/chat/mock` | 注入假消息走完整链路（调试） |
| POST | `/api/chat/interject` `/api/chat/stop` | 插话/强制停止 |
| GET/POST | `/api/personas` `/api/personas/{id}` | 角色卡 CRUD |
| GET/POST | `/api/worldbook` `/api/worldbook/{id}` | 世界书条目 |
| GET/POST | `/api/reminders` `/api/tasks` | 提醒/任务 CRUD |
| GET/POST | `/api/settings` `/api/llm/test` `/api/llm/reload` | 配置与热重载 |
| GET | `/api/logs` `/api/dashboard` | 日志分页/仪表盘 |
| GET | `/api/privacy/export` `/api/privacy/delete` | 数据导出/删除 |
| POST | `/api/update/check` `/api/update/confirm` `/api/update/rollback` | 更新管理 |

所有写操作需 JWT + 租户校验；危机命中事件仅管理员可读审计日志。

---

# 第二部分 完成步骤流程

## 7. 实施路线图

```mermaid
flowchart LR
    P0[Phase 0 合规与基线] --> P1[Phase 1 对话闭环 MVP]
    P1 --> P2[Phase 2 人格/记忆/情感]
    P2 --> P3[Phase 3 工具与主动能力]
    P3 --> P4[Phase 4 多模态]
    P4 --> P5[Phase 5 控制面与运维]
    P5 --> P6[Phase 6 安全加固与上线]
    P6 --> P7[Phase 7 独立客户端: 纳入范围]
```

### Phase 0 — 合规与基线确认
**目标**：把三个红线变成书面决策，避免返工。

- [ ] 确认许可证策略：仅研究/非商用，还是需联系 DeepAnima 取得商业授权
- [ ] 确认平台红线：是否严格执行"不接入微信/QQ 等腾讯系软件"
- [ ] 确认部署形态：本地 Windows 挂机 / Linux 服务器 / Docker Compose
- [ ] 确认模型来源：纯 API（DeepSeek/硅基流动/Kouri API）还是本地 vLLM/Ollama
- [ ] 冻结第 2 节功能矩阵作为验收基线
- [ ] 建立仓库、分支规范、CI 基础（注意：不把参考仓库源码直接并入）

**依赖**：无　**验收**：上述 6 项有书面结论　**风险**： licence 误判 → 后期无法商用；平台需求反复。

### Phase 1 — 对话闭环 MVP
**目标**：一条消息从适配器进、LLM 出、分段回到用户。

- [ ] 项目骨架：FastAPI + LangGraph + Pydantic Settings + Docker Compose
- [ ] 消息/段模型、事件总线、命令路由（继承 1.5 语义）
- [ ] LLM Gateway：OpenAI 兼容、重试上限 3、模型降级、`<think>` 剥离
- [ ] Web Chat 适配器（WebSocket）+ CLI 适配器
- [ ] 会话键隔离、消息防抖、打断/停止
- [ ] 基础 system prompt（base.md 语义）+ `$` 分段输出
- [ ] 最小 WebUI：配置 LLM、聊天窗口、日志

**依赖**：Phase 0　**验收**：多轮连续对话、`/stop` 生效、换会话不串记忆、密钥不明文落盘　**风险**：流式与打断并发问题 → 用 asyncio 任务 + 取消令牌。

### Phase 2 — 人格、记忆与情感
**目标**：对齐 1.4 的"像一个人"的核心体验，并补上语义检索。

- [ ] PersonaCard Schema + 1.4 `avatar.md` / 1.5 `.krp` 导入脚本
- [ ] 世界书多条目 + 触发算法（关键词/向量、scan_depth、sticky/cooldown、token 预算）
- [ ] PostgreSQL + JSONL 事件日志；Redis 工作记忆
- [ ] Mem0 + Qdrant 接入：事实抽取、冲突消解、混合召回、rerank
- [ ] 摘要/日记任务（按轮数触发）
- [ ] 情绪状态向量 + Mia 文本分类 + `note_emotion` 融合
- [ ] 表情包选择与发送（整轮结束发送、打断清空）
- [ ] 7 种内容生成命令与模板

**依赖**：Phase 1　**验收**：跨会话记住用户偏好并能语义召回；换人设记忆隔离；`/diary` 等 7 命令产出符合模板；情绪状态随对话变化　**风险**：Mem0 抽取噪声 → 加置信度阈值与人工校正入口。

### Phase 3 — 工具与主动能力
**目标**：补齐 1.4 的意图、提醒、搜索、群聊、多用户。

- [ ] 意图识别（规则 + LLM few-shot，3 次重试上限）
- [ ] 提醒解析 + DB 持久化 + APScheduler cron/interval + 安静时段
- [ ] 主动消息（随机间隔）
- [ ] 联网搜索：SearXNG（可选）+ Crawl4AI + URL 提取 + 来源标注
- [ ] 群聊：群会话、@ 机器人、群人设、关系注入
- [ ] 多用户与 RBAC（管理员/普通用户）
- [ ] OneBot v11 通用适配器（正/反 WS、token、段白名单）

**依赖**：Phase 2　**验收**：提醒重启后仍存在；搜索结果能进入回答并标注来源；群聊 @ 与私聊记忆互不污染；无腾讯系接入代码　**风险**：外部内容提示注入 → 所有检索内容包裹在不可信数据块中。

### Phase 4 — 多模态
**目标**：把 1.4 的"占位功能"做成真功能。

- [ ] ASR：SenseVoice 服务 + faster-whisper 兜底
- [ ] TTS：CosyVoice 服务 + 文本清洗 + audio 段发送
- [ ] 语音情绪：emotion2vec+（Apache-2.0 权重）接入情绪状态
- [ ] 视觉：Qwen3-VL + vLLM，图片/表情截图识别
- [ ] 图像生成：配置化接入（默认关闭）
- [ ] 媒体存储与定期清理

**依赖**：Phase 3　**验收**：语音消息能听懂并回复语音；发图能得到基于内容的回应；语音情绪影响回复语气　**风险**：GPU 资源不足 → 降级为 API 模式并限定并发。

### Phase 5 — 控制面与运维
**目标**：可配置、可观测、可升级。

- [ ] Vue3 控制台 6+ 页面（总览/配置/账号/角色/世界书/任务/调试/日志/更新）
- [ ] 配置热重载（LLM/人设/世界书），密钥 `@secret:` 加密
- [ ] OpenTelemetry + Langfuse（仅 MIT 部分）追踪
- [ ] promptfoo 回归集 + CI
- [ ] 自动更新：签名 + 备份 + SHA256 + 回滚 + 公告（可关闭）
- [ ] Docker Compose 一键部署 + 健康检查 + 备份脚本

**依赖**：Phase 4　**验收**：改配置无需重启；一次 LLM 调用可追踪到 prompt/token/耗时；更新失败可一键回滚　**风险**：Langfuse ee 目录许可混入 → 只启用 MIT 部分。

### Phase 6 — 安全加固与上线
**目标**：敢于面对真实用户。

- [ ] 危机干预三层管线 + 固定转介话术 + 审计 + 人工通知
- [ ] 红队测试：越狱、情感操纵、依赖强化、隐私套取
- [ ] 数据导出/删除、日志脱敏、保留期策略
- [ ] 压力测试与限流（单用户/单租户配额）
- [ ] 专业心理人员评审话术与阈值
- [ ] 部署文档、免责声明、用户协议

**依赖**：Phase 5　**验收**：高危样本 100% 命中且话术合规；无敏感信息明文日志；压测达标　**风险**：误判导致体验受损 → 阈值可配置 + 人工复核开关。

### Phase 7 — 独立客户端（已确认纳入）
- [ ] PWA：复用 Vue3 控制台的聊天界面，支持安装到桌面/手机、离线壳、消息推送占位
- [ ] Electron 壳（可选）：把 PWA 包装成桌面应用，支持系统托盘与本地文件读取
- [ ] 客户端与后端统一走 `/api` + WebSocket，鉴权复用 JWT，不另起账号体系
- [ ] 端到端验证：安装、登录、收发消息、断线重连、本地通知
- [ ] 可选扩展：Telegram / Discord 适配器、多租户计费与配额、本地小模型全离线部署

**依赖**：Phase 5（控制台与 API 稳定）　**验收**：PWA 可安装且登录/聊天/重连正常；不接入任何腾讯系平台　**风险**：PWA 推送需 HTTPS 与浏览器权限 → 先做占位与手动刷新，推送作为增强。

---

## 8. 功能验收清单（上线前逐项打勾）

`□ 多用户  □ 私聊  □ 群聊@  □ 角色扮演  □ 人设导入  □ 世界书  □ 分段  □ 表情包  □ emoji  □ 短期记忆  □ 核心记忆  □ 语义检索  □ 摘要/日记  □ 情绪状态  □ 7内容命令  □ 意图识别  □ 提醒持久化  □ 定时主动消息  □ 联网搜索  □ 图片识别  □ 图像生成  □ ASR  □ TTS  □ 语音情绪  □ 打断/停止  □ Web配置  □ 角色编辑  □ 仪表盘/日志  □ 密钥加密  □ 签名更新/回滚  □ 通用协议适配器  □ 危机干预  □ 评测CI  □ 独立客户端(PWA)`

---

## 9. 风险登记册

| 风险 | 等级 | 缓解 |
|---|---|---|
| DeepAnima 非商用许可限制商业化 | 高 | 仅参考架构、自研实现；商用前取得书面授权 |
| 平台红线理解偏差（微信/QQ） | 已关闭 | 用户已确认不接入微信；全链路禁止腾讯系 SDK/网关 |
| 危机干预误判/漏判 | 高 | 三层管线 + 专家评审 + 审计 + 可关阈值 |
| elixir 黑盒依赖被替换为自研后出现行为差异 | 中 | 用 promptfoo 固化关键对话回归集 |
| Mem0/LLM 抽取噪声污染记忆 | 中 | 置信度阈值 + 冲突时序 + 人工校正 |
| 外部检索内容提示注入 | 中 | 不可信数据块包裹 + 工具权限最小化 |
| AGPL/LGPL 组件误入主代码 | 中 | 依赖准入清单 + CI 许可证扫描 |
| GPU 资源不足 | 中 | API 模式降级 + 并发限制 + 缓存 |
| 多实例 APScheduler 重复触发 | 低 | 单实例调度器或 Redis 分布式锁 |
| 自动更新破坏用户数据 | 中 | 全量备份 + 白名单解压 + 一键回滚 |

---

## 10. 已确认决策与执行基线

| 议题 | 用户决策 | 对设计的约束 |
|---|---|---|
| 用途 | 非商业研究 | 严格遵守 DeepAnima License v1.2；不复制源码；不得商业化；保留归属声明 |
| 平台 | 不接入微信 | 全链路不引入微信/QQ/企业微信 SDK、wxauto、OpenClaw 微信网关；仅 Web/CLI/通用协议适配器 |
| 部署 | Docker Compose | 以 `docker compose up` 为默认部署路径，同时保留本机 `uvicorn` 直跑用于开发 |
| 模型 | API 与本地均可使用 | LLM Gateway 统一 OpenAI 兼容协议，配置切换远程供应商 / 本地 vLLM / Ollama，运行时可热切换 |
| 范围 | 独立客户端纳入 | Phase 7 必须交付 PWA（Electron 壳可选），计入完成态验收清单 |

> 执行基线：以上五项已锁定，后续实现不再重复确认。任何变更按需求变更流程走，并同步更新本文。
