# 依赖准入政策

## 允许进入主代码

MIT / Apache-2.0 / BSD 类许可证，且无营收门槛、无品牌保留条款：

FastAPI, uvicorn, httpx, pydantic, pydantic-settings, langgraph, websockets,
pytest, pytest-asyncio, Mem0, Qdrant, LangMem, LangGraph, LlamaIndex, AG2,
Crawl4AI, CosyVoice, SenseVoice, faster-whisper, Qwen3-VL, vLLM, Ollama,
Gradio, APScheduler, promptfoo, OpenTelemetry, Langfuse（仅 MIT 部分）。

## 禁止进入主代码

| 组件 | 原因 |
|---|---|
| SillyTavern / SearXNG / Firecrawl（自部署） | AGPL-3.0 网络使用触发开源义务 |
| Fish Speech | 年营收 ≥50 万美元需授权，需品牌署名 |
| edge-tts | LGPLv3 且依赖未公开的微软在线服务 |
| Open WebUI | 自定义许可，>50 终端用户需品牌授权 |
| Dify | 修改版 Apache，多租户需商业授权 |
| 旧 Qwen-VL | Tongyi Qianwen License，非 Apache |
| microsoft/autogen | CC-BY-4.0 且已归档 |
| wxauto / uiautomation / OpenClaw 微信网关 | 违反平台红线 |

上述项目中仅 SillyTavern 的 World Info 机制、Character Card V2/V3 字段语义可作为设计参考，
不得复制其代码或规范文本。

## 代码级复用规则（博采众长）

运行依赖之外，若直接引入开源**代码片段**（而非仅作依赖安装）：

- 仅允许 MIT / Apache-2.0 / BSD 项目；
- 每个模块至少参考 2 个不同来源，禁止整模块取自单一项目；
- 单一项目贡献代码行数 ≤ 本仓库源码总行数的 **20%**；全部引入合计 ≤ **70%**；
- **禁止照抄**：大面积引入时功能可以一致、代码必须不同（重命名/重排/改写实现）；逐字照抄仅限 ≤10 行微型片段（如单个数学公式），且须登记；
- **只取特色**：仅引入上游最有特色的部分（核心算法/数据结构/机制），通用胶水代码自研；
- 每处引入在 `THIRD_PARTY.md` 登记（含与上游的差异点），许可证原文存 `third_party/licenses/`；
- KouriChat 两仓库只参考语义不复制源码（Non-Commercial）；
- AGPL/LGPL/带营收门槛或品牌条款项目不进入主代码。

Phase 3 拟引入的来源（分散取用，单项目 ≤20%）：意图识别与工具调用循环参考 LangGraph prebuilt 的 ReAct 语义与 AG2 的群聊发言规则（仅语义）；提醒调度参考 APScheduler 的触发器模型与 KouriChat AutoTasker 的"重启不丢"目标（仅语义）；联网搜索参考 LangChain WebSearch 的结果清洗管道语义；均需逐处登记，代码自研或改写。

Phase 2 拟引入的来源（每个模块分散取用）：JSONL 日志格式思路参考 LangMem；混合召回打分思路参考 Mem0；世界书触发语义参考 Character Card World Info 字段（仅语义）；均需逐处登记。

## CI 检查

`.github/workflows/ci.yml` 调用 `tools/check_policy.py` 与 `tools/check_attribution.py`：

1. 扫描提交内容中的非工程类表述；
2. 扫描源代码中的腾讯系 SDK 名称；
3. 检查依赖文件中的禁止许可证关键词；
4. 校验 `THIRD_PARTY.md` 登记的完整性（S2 起启用）。
