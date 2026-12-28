# What StatSide does and how to verify it

[English overview](../README.md) · [中文说明](../README.zh-CN.md) · [使用指南](usage.md) · [Windows tests](https://github.com/Wise-Zhi/StatSide/actions/workflows/tests.yml)

StatSide is an independent assistant for IBM SPSS Statistics. [Install the v0.2.1 pre-release in SPSS](../README.md#quick-start) on Windows x64, then run `STATSIDE.` yourself. Choose `1` for the Syntax Editor (recommended) or `2` for the terminal. Both views support English and Chinese. AI chat requires a working online model and a valid API key. If the model is unavailable, analysis pauses without falling back to local rules. A licensed local SPSS installation with Python 3 computes the statistics. Live checks used SPSS 27.

## Checking the requested sample in v0.2.1

A pooled analysis can be internally consistent and still answer the wrong question. Earlier versions could accept a plan for one full-sample correlation when separate groups were requested. A check against that plan would correctly count 323 pairs without noticing that the question asked for two results. Recheck earlier reports against the original data.

For [supported correlation requests](sample-checks.md#confirm-the-scope-of-a-correlation), check the local preview first. Only after confirmation does the model receive the question and variable descriptions for a separate interpretation. A disagreement stops execution. The program checks group membership rules, counts and unrounded coefficients against the data and reads the reported statistics from SPSS. This check cannot validate every possible interpretation of free text.

On 2026-12-28, an automated test drove the SPSS 27 Syntax Editor on Windows with DeepSeek (`deepseek-flash`) and synthetic data. On the code used for this release, the 16 original questions yielded 26 estimates that matched independent calculations. Twelve questions required scope confirmation. The test also checked the generated syntax, `/check` and 16 Word files. This was a regression test on known questions. [Simulated incorrect plans](../tests/test_pooled_guard.py) and [follow-up checks](../tests/test_followup_scope.py) are separate tests.

Two additional synthetic sets initially produced six unnecessary refusals across eleven questions. After revisions, ten questions ran and one unspecified group triggered a clarification. The reruns do not measure accuracy on new questions. Some earlier test launches timed out or ended unexpectedly. The underlying cause is unresolved. Recheck the data after an interruption before using any result.

## When the provider cannot answer

In an earlier v0.2.0 Windows test on 2026-12-28, StatSide used DeepSeek (`deepseek-flash`) and IBM SPSS Statistics 27 with the bundled synthetic questionnaire. The [correlation](connected-zh.png) used 323 complete pairs. [Checking the Viewer](connected-check-zh.png) and exporting a Word report confirmed the same result.

We then changed only this test profile to an unreachable endpoint with a dummy key and requested a Welch test. No group comparison appeared in the Viewer. The original Word file was unchanged after an export attempt. In a second, fresh session, [the connection error](network-zh.png) left the Viewer without statistical tables, and [review, syntax and Word export](network-hold-zh.png) returned no result. These screenshots show the Chinese interface.

If connectivity breaks after SPSS has run, a partial table can remain in the Viewer. The Syntax Editor and terminal show progress until the model finishes. StatSide flags an interrupted turn and excludes that turn from later reports. [Automated failure checks](../tests/test_connection_policy.py) and [interrupted workflows](../tests/test_incomplete_turn.py) use simulated provider errors and saved SPSS tables. These tests include short first questions after a restart, a model repeating an unrelated number from an earlier question, and reconnection after a data change. Accuracy of online interpretation requires separate testing.

## One question, two reports

> Compare anxiety by gender using Welch's t test, Female minus Male.

> 比较焦虑总分，用 Welch 检验，女生减男生

Use a copy of the [English](../src/statside/sample/en/practice_data.sav) or [Chinese](../sample/焦虑问卷_模拟.sav) practice survey. These files contain the same synthetic responses. Confirm Q3 and Q7 as reverse-scored. Three of 326 responses have a missing item, leaving 323 complete anxiety scores.

The [recorded SPSS table](../tests/spss27/sav_ttest.xml) orders males before females. The question asks for the opposite direction. The two groups have 175 female and 148 male responses. For the requested Welch row, the expected female-minus-male difference is 1.191, 95% CI [−0.438, 2.820], *t*(319.663) = 1.438, *p* = .151. Changing the order reverses the signs of the estimate and *t*. It also reverses and negates the interval endpoints. The two-sided *p* value alone cannot tell you which group came first.

| What to inspect | Evidence |
| --- | --- |
| Earlier English SPSS 27 session | [Question](editor-en.png), [row check](editor-check-en.png), [syntax](editor-syntax-en.png) and [full editor window](editor-en-full.png). The Word body matched the replay after accounting for the dataset name `Demo.sav`. |
| Earlier English replay | [Editor transcript](editor-en.txt), [terminal question](terminal-en.png) and [row check](check-en.png) |
| Earlier Chinese SPSS 27 session | [Question](syntax-editor.png) and [row check](syntax-check.png) |
| What the same question produces on replay | [English Word](../sample/welch-en.docx) and [中文 Word](../sample/welch-zh.docx) with scoring, results and the syntax appendix |
| Earlier subgroup check in SPSS 27 | [English](editor-blocked-en.png) and [中文](syntax-blocked.png). The editor withheld the previous result. [Compare the two SPSS sample sizes](sample-checks.md). |
| How the prompt reaches the report | [English and Chinese walkthrough test](../tests/test_walkthrough.py) using the saved SPSS output |
| How to recompute the statistics | [Validation procedure and limits](../validation/README.md) and [validation script](../validation/run.py) |

## Inspect the implementation

| User question | Source and checks |
| --- | --- |
| How does SPSS launch the assistant? | [Installation block](install.sps), [v0.2.1 installer](install-0.2.1.py), [extension](../src/statside/worker/STATSIDE.py), [source registration](../src/statside/calling.py) and [registration tests](../tests/test_calling.py) |
| Does it work on the active dataset? | [SPSS connection](../src/statside/spss.py) and [worker](../src/statside/worker/spss_worker.py) read snapshots and submit syntax. Back up your data because some commands add variables. |
| How do questions reach the online model? | [Chat session](../src/statside/desk.py), [model providers](../src/statside/connect.py) and [model tools](../src/statside/agent.py). Read the [privacy notes](../README.md#privacy-and-interpretation) before connecting. |
| How are group order and test row retained? | [Contrast parsing](../src/statside/contrast.py), [row and direction tests](../tests/test_contrasts.py) and [conflicting follow-up tests](../tests/test_contrast_session.py) |
| What is exported? | [Result extraction](../src/statside/results.py), [Word generation](../src/statside/report.py), [replication ZIP](../src/statside/package.py) and [package checks](../tests/test_free.py). The ZIP contains data. Review it before sharing. |

## Reproduce the offline checks

Install [uv](https://docs.astral.sh/uv/) on Windows x64 and run from the project root. The initial dependency setup can require a connection. These local verification scripts use no provider key. The screenshots and replays document earlier runs. Verifying a live model connection requires a separate test.

```powershell
uv sync --locked --python 3.12 --dev
uv run --locked python -m pytest -q tests/test_walkthrough.py tests/test_contrasts.py tests/test_contrast_session.py
uv run --locked --with scipy==1.17.1 python validation/run.py all
```

The walkthrough uses a simulated window, a fixed model response and recorded SPSS output. It is designed to check the question, submitted syntax, selected row, group order, response and Word text. The independent calculations use the same underlying practice responses. Passing these checks provides no estimate of accuracy on unseen requests, reliability across SPSS versions, cloud model quality or comparative usability. A live test still requires opening SPSS, running the commands, and inspecting the original Viewer.

## 中文核验说明

v0.2.1 增加了[相关分析范围确认](sample-checks.md#如何确认相关分析的范围)。旧版有时按模型提交的全样本方案核对人数，漏掉了用户要求的分组。即使合并样本有 323 对有效分数，也不能回答“男女分别是多少”。请复核此前导出的报告。

2026 年 12 月 28 日在 Windows 上用自动输入脚本操作 SPSS 27 语法编辑器，接入 DeepSeek（`deepseek-flash`）。发布代码的原 16 道回归题使用模拟问卷，12 题先确认范围，26 项统计结果与独立计算一致，并核对了原表、语法、`/check` 和 16 份 Word。另两组共 11 道补测题，首次完整测试误拦 6 道。修订后 10 道完成，1 道因组别不明而追问。同题复测无法估计新问题的正确率。早期测试中还遇到过启动超时和异常退出，原因尚未完全查清。

[v0.2.1 预发布版](../README.zh-CN.md#第一次使用)的 AI 对话需要可用的在线模型和有效的 API Key。统计量由本机 SPSS 计算。以下截图来自较早的 v0.2.0 测试。2026 年 12 月 28 日在 Windows 上用 SPSS 27 和 DeepSeek（`deepseek-flash`）测试模拟问卷。[相关分析](connected-zh.png)使用 323 对有效分数，[查看器](connected-check-zh.png)与 Word 报告的结果一致。

将测试配置改为不可达的服务地址并使用测试密钥后，Welch 请求没有生成组间比较表，导出尝试也未改写原报告。新会话[连接失败](network-zh.png)后，[核对、语法和 Word 导出](network-hold-zh.png)均未返回结果。若在 SPSS 已开始计算后断线，查看器可能保留部分表格。请重新分析并核对后再引用。旧版截图和本地回放只用于核对特定示例。

用同一份模拟数据，核对反向题后输入上面的中文问题。输入 `/check` 检查第二行和女生减男生的顺序，再输入「看语法」和「写报告」。对照原始输出、Word 和语法附录。SPSS 按原组码顺序执行，报告按要求换向。中英文示例由留存表回放生成。回放测试针对两个指定问法，不能据此推算陌生问题的出错率。
