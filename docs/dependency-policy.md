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

## CI 检查

`.github/workflows/ci.yml` 调用 `tools/check_policy.py`：

1. 扫描提交内容中的非工程类表述；
2. 扫描源代码中的腾讯系 SDK 名称；
3. 检查依赖文件中的禁止许可证关键词。
