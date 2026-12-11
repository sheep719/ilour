# ilour — 大语言模型情感陪伴对话系统

非商业研究项目。以 KouriChat 1.4/1.5 的功能语义与架构优点为参考，**自研实现**，不复制其源码。

## 范围与红线

- **用途**：仅限非商业研究，遵守 `LICENSE` 与 `NOTICE.md` 中的归属与许可约束。
- **平台**：不接入微信、QQ、企业微信等腾讯系平台；仅提供 Web Chat、CLI 与通用协议适配器。
- **模型**：API 与本地双模式——统一 OpenAI 兼容协议，可切换远程供应商 / 本地 vLLM / Ollama。
- **部署**：Docker Compose 为默认基线，同时支持本机直接运行。
- **完成范围**：包含独立客户端（PWA 优先，Electron 壳可选）。

## 技术栈

FastAPI · LangGraph · SQLite（仓储接口可替换）· Qdrant（可选）· Mem0（可选）· 无构建前端控制台 · OpenAI 兼容云 API / 本地 vLLM · Fernet 密钥环 · 结构化日志与 OTLP · YAML 评测回归集。

## 目录

```
docs/          技术设计、已确认决策、依赖准入政策、阶段检查表
src/           应用代码（Phase 1 起）
tests/         自动化测试
tools/         合规检查脚本
.github/       CI
```

## 快速开始

```bash
cp .env.example .env
# 填写 EC_LLM_API_KEY（API 模式）或启动本地 vLLM（local 模式）
docker compose up --build
# 或本机运行
python -m venv .venv && .venv/Scripts/python.exe -m pip install -r requirements.txt
uvicorn src.api.app:app --host 0.0.0.0 --port 8000
```

打开 `http://127.0.0.1:8000` 进入控制台。

## 分支规范

只使用扁平分支名（例如 `phase1-skeleton`、`phase2-memory`），不使用带斜杠的分支名。
