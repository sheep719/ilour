# 已确认决策（2026-12-10）

| 议题 | 决策 | 约束 |
|---|---|---|
| 用途 | 非商业研究 | 遵守 DeepAnima License v1.2 与本项目 `LICENSE`；不复制参考项目源码；不得商业化 |
| 平台 | 不接入微信/QQ 等腾讯系平台 | CI 扫描源代码中的腾讯系 SDK 名称；仅 Web/CLI/通用协议适配器 |
| 部署 | Docker Compose 基线 | `docker compose up` 为默认路径，保留本机直接运行 |
| 模型 | API 与本地均可使用 | LLM 网关统一 OpenAI 兼容协议，配置切换远程供应商 / 本地 vLLM / Ollama |
| 范围 | 独立客户端纳入 | Phase 7 交付 PWA（Electron 壳可选），计入验收 |
| 开源代码复用（2026-12-10 新增） | 合规开源代码可直接使用，博采众长 | MIT/Apache-2.0/BSD 代码可直接引入；**单一项目贡献占比 ≤ 30%**；每处复用须在 `THIRD_PARTY.md` 登记来源/许可证/文件/改动；保留原版权声明；KouriChat 两仓库仍只参考语义不复制源码（Non-Commercial 红线不变）；AGPL/LGPL/有门槛/品牌条款项目仍禁止 |

### 博采众长的可执行规则（S2 起生效）

1. **多来源**：每个模块至少参考 2 个不同合规项目；禁止整模块取自单一项目。
2. **比例上限**：任一上游项目向本仓库贡献的代码行数不超过本仓库源码总行数的 30%，由 `tools/check_attribution.py` 检查。
3. **逐处登记**：每次引入代码片段必须在 `THIRD_PARTY.md` 记录：项目名、URL、版本/commit、许可证、引入文件、修改说明。
4. **版权保留**：引入文件的许可证文本存入 `third_party/licenses/`，源码注释保留原作者版权行。
5. **红线不变**：KouriChat 两仓库（DeepAnima Non-Commercial）仍然只参考架构与语义，不复制源码；AGPL/LGPL/带营收门槛或品牌条款项目不进入主代码。

变更上述任一决策需更新本文件与 `01-technical-design.md`，并重新跑合规检查。
