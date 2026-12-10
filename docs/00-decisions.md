# 已确认决策（2026-12-10）

| 议题 | 决策 | 约束 |
|---|---|---|
| 用途 | 非商业研究 | 遵守 DeepAnima License v1.2 与本项目 `LICENSE`；不复制参考项目源码；不得商业化 |
| 平台 | 不接入微信/QQ 等腾讯系平台 | CI 扫描源代码中的腾讯系 SDK 名称；仅 Web/CLI/通用协议适配器 |
| 部署 | Docker Compose 基线 | `docker compose up` 为默认路径，保留本机直接运行 |
| 模型 | API 与本地均可使用 | LLM 网关统一 OpenAI 兼容协议，配置切换远程供应商 / 本地 vLLM / Ollama |
| 范围 | 独立客户端纳入 | Phase 7 交付 PWA（Electron 壳可选），计入验收 |

变更上述任一决策需更新本文件与 `01-technical-design.md`，并重新跑合规检查。
