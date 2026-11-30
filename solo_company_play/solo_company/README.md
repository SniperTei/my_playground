# solo_company v2

AutoGen 多 Agent 自由对话模拟经营系统。4 个虚拟高管（PM / Growth / CFO / CTO）
围绕你的真实产品组合（req_agent / oneline_books / football_assistant，均零收入）
自由讨论如何赚到第一笔收入，产出待确认的决策；你（老板）逐日推进：
开日 → 看对话流 → 确认/编辑/否决决策 → 结算 → 收日报。

技术栈：AutoGen AgentChat v0.4（SelectorGroupChat）+ DeepSeek + FastAPI + SSE + SQLite 复式账本。
继承 v1（LangGraph，归档于 commit `2bb8797`）三个概念：BudgetGuard token 熔断、
复式账本（幂等 ref_id）、force-decision 兜底（no_decision 占位）。

## 快速开始

```bash
cd solo_company
uv sync
# 容器根需要 .env：DEEPSEEK_API_KEY=sk-...
# 容器根需要 context.md：创始人画像（Agent 讨论的决策依据）

uv run uvicorn app.main:app --port 8643
# 打开 http://127.0.0.1:8643
```

## 工作流

1. **状态盘** 填写今日议程 → 开新营业日 → 开始讨论
2. **对话流** SSE 实时看 4 个 Agent 自由对话，直到出现 `DECISION:` 收敛
3. **决策清单** 逐条 确认 / 编辑后确认 / 否决；不满意可带反馈重开一轮（≤3 轮）
4. **结算收日** → 已确认决策确定性执行（涉钱动作入复式账本）→ 生成日报

## 决策动作空间（封闭枚举）

`set_price` / `build_feature` / `marketing_seo` / `pause_product` /
`book_expense` / `record_revenue` / `no_op`

Agent 无写权限：讨论只产出 pending 决策，用户确认后才由 EXECUTORS 确定性执行。
`record_revenue` 仅用于记录真实收款——不要虚构收入。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/days` | 建日 `{agenda}` |
| GET | `/api/days` / `/api/days/{d}` | 列表 / 详情 |
| POST | `/api/days/{d}/start` | 202 后台讨论（重复 409） |
| GET | `/api/days/{d}/stream` | SSE（先回放 DB 再推增量；event: message/decision/done/error） |
| GET | `/api/days/{d}/messages` / `/decisions` | 发言 / 决策列表 |
| POST | `/api/days/{d}/decisions/{id}` | `{action: confirm/edit/reject, params?, note?}` |
| POST | `/api/days/{d}/discuss-more` | `{feedback}` 重开一轮 |
| POST | `/api/days/{d}/close` | 结算收日 |
| GET | `/api/company` / `/api/ledger` | 状态盘 / 账本 |

## 测试

```bash
uv run pytest                                  # mock 全绿（ReplayChatCompletionClient 回放）
SOLO_SMOKE=1 uv run pytest tests/test_smoke_real.py   # 真实 DeepSeek 单日冒烟
uv run python scripts/smoke_debug.py           # 真实跑一天并打印 transcript（观察用）
```

## 设计要点

- **状态机**：`agenda_ready → discussing → extracting → awaiting_confirm → closable → reported`；
  崩溃恢复：启动时 `discussing → stalled`，可「恢复讨论」（transcript 回灌）或放弃
- **终止三重保险**：`TextMentionTermination("DECISION") | MaxMessage(16) | TokenUsageTermination`
- **每天新建 team**：不用 AutoGen save_state；跨日上下文 = 昨日日报摘要 + 已确认决策
- **预算熔断**：日 60k / 全局 600k token（BudgetGuard，超限即停）
- **账本**：复式记账（accounts/transactions/postings），`ref_id = day-{d}-decision-{id}` 幂等
- 初始资本 2000 元（`company_meta`），种子科目 cash/founder_equity/product_income/
  seo_expense/infra_expense/misc_expense

## 已知约束

- 只用 `deepseek-chat`（禁 deepseek-reasoner，`<think>` 污染 transcript）
- DeepSeek `json_output` 仅支持 json_object；决策提取 regex 失败才走 LLM 兜底
- selector 服从性不稳时可在 `app.state.selector_func` 注入启发式路由
