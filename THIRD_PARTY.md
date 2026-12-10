# 第三方代码复用登记

> 自 Phase 2 起，凡从外部开源项目引入的代码片段，必须在此逐处登记。
> 规则见 `docs/00-decisions.md`「博采众长的可执行规则」。
> Phase 1 全部为自研实现；Phase 2 起逐处登记如下。

| 引入文件 | 来源项目 | URL | 版本/commit | 许可证 | 复用内容 | 修改说明 |
|---|---|---|---|---|---|---|
| `src/emotion/state.py` `vader_normalize()` | cjhutto/vaderSentiment | https://github.com/cjhutto/vaderSentiment | master (2026-12-10 读取) | MIT | `normalize(score, alpha=15)` 规范衰减函数（约 7 行） | 更名 `vader_normalize`，补充中文注释与版权行；未复制词典与其余算法 |

## 归属声明

- KouriChat（1.4.3.2）与上游 KouriChat（1.5.0.2）：**仅参考架构与功能语义，未复制源码**，见 `NOTICE.md`。
- 所有引入代码的许可证原文存放于 `third_party/licenses/`（引入后创建）。
