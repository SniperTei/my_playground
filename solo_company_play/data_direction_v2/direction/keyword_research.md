# 关键词调研报告（第 1 步验证，D4 决策书后续）

调研日期：2026-11-18｜方法：三轮公开网络调研（日/韩/英三语市场）

## 结论：首发工具 = AI Token 计数器 + API 成本计算器（日韩英三语版）

## 五候选打分表（搜索量 × 开发量 × 变现路径）

| # | 候选 | 搜索量 | 开发量 | 变现 | 竞争 | 总分 |
|---|------|--------|--------|------|------|------|
| 1 | **AI Token 计数器/API 成本计算（三语）** | ★★★ 增长中 | 低（tiktoken 浏览器端） | AdSense + 潜在订阅 | **分散的小站，无巨头** | **9/10** |
| 2 | 手取り計算/실수령액 계산기（薪资计算） | ★★★★ | 中（税制年年变，维护重） | CPC 高（金融词） | 强 + YMYL 信任门槛 | 6.5/10 |
| 3 | 和暦西暦変換/만나이 계산기（年龄/年号） | ★★★ 稳定 | 极低 | CPC 低 | 中（Naver 有官方计算器） | 6/10 |
| 4 | 文字数カウント/글자수세기（字数统计） | ★★★★ | 极低 | **CPC 低** | 拥挤 | 5.5/10 |
| 5 | ふりがな変換（注音假名） | ★★ 仅日本 | 中（NLP 依赖） | CPC 中 | 小 | 5.5/10 |

## 为什么是 Token 计数器

1. **需求真实且在增长**：日/英市场已有多个小站在排名（moji-tool、Exp-b、Nook、miniwebtool、OpenReplay、OCXLY、Jform）——有需求、无巨头的标准信号
2. **痛点对日韩用户特别痛**：日文/韩文 ≈ 1 字 1 token，同样内容比英文多烧 1.5~2 倍费用；韩国市场目前主要是英文工具，**韩语本地化版本是空位**
3. **差异化与你的能力完全匹配**：三语 UI + 各模型（GPT/Claude/Gemini）单价按 JPY/KRW/USD 本币显示 + "哪些词烧 token"分析——现有工具都只做英文
4. **开发量低**：tiktoken/分词器可跑在浏览器端，无后端成本，静态站即可
5. **indie hacker 社区验证过"克隆+SEO超越"打法**（Jacky Chou 案例）

## 关键风险与对策（重要发现）

**单页工具站过不了 AdSense 审核**——内容不足是工具站被拒的主因。
对策：首发就带内容层（FAQ/使用方法/博客式说明页，你能写三语）+ 隐私政策/关于/联系页。
这正好把你"三语本地化"从卖点变成护城河：竞争者大多只有英文。

## 站点结构（首发两周，每周 10h）

```
域名（一个工具站，非单页）
├── / 旗舰：Token Counter（三语切换，GPT/Claude/Gemini，本币价格）
├── /blog 或 /guides 内容层（每语言 3~5 篇：token 是什么/日韩文为何费token/省钱技巧）
│   └── 这是 AdSense 审核必需 + SEO 流量入口
├── /privacy /about /contact（审核必需）
└── 后续扩展：글자수세기/文字数カウント（流量页）、手取り計算（高 CPC 页）
```

## 自行验证搜索量的工具（下一步动手前花 1 小时确认）

| 市场 | 工具 | 费用 |
|------|------|------|
| JP | [aramakijake.jp](https://aramakijake.jp)、[ラッコキーワード](https://rakko.tools)、[Google Keyword Planner](https://ads.google.jp) | 免费 |
| KR | [네이버 광고 키워드도구](https://keywordtool.naver.com)、[PLUSZERO](https://keywordsearch.pluszero.co.kr/naver)、[loword](https://loword.co.kr) | 免费 |
| EN | Google Keyword Planner（范围值）、Google Trends | 免费 |

## 本周行动清单

1. 用上表工具确认「トークン数 計算」「토큰 계산기」「token counter」三语搜索量（Keyword Planner 免费账户显示区间即可）
2. 注册域名（约 60 元/年，预算内）
3. 开发旗舰页：浏览器端 tiktoken + 三语 UI + 价格表
4. 每语言写 3 篇指南内容（AdSense 审核铺垫）
5. 上线后 4 周观察期（finance_agent 建议的止损线）：无自然流量则复盘选品

## 主要来源

- [moji-tool プロンプトトークンカウンター](https://moji-tool.com/prompt_token_counter)
- [OpenReplay LLM token counter](https://openreplay.com/tools/llm-token-counter)
- [miniwebtool AI Token Counter](https://miniwebtool.com/ai-token-counter)
- [Jform AI 토큰 계산기](https://www.jform.net.kr/ai-token-calculator)
- [superkts 만나이 계산기](https://superkts.com/cal/man_age)
- [네이버 데이터랩](https://datalab.naver.com)
- [Indie Hackers: AI side business SEO](https://www.indiehackers.com/post/how-to-build-a-profitable-ai-driven-side-business-in-2025-even-without-a-tech-background-79e0a17b29)
- [AdSense 必备页面（티스토리）](https://daily222.tistory.com/9)
