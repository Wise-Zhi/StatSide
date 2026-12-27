# What StatSide does and how to verify it

[English overview](../README.md) · [中文说明](../README.zh-CN.md) · [使用指南](usage.md) · [Windows tests](https://github.com/Wise-Zhi/StatSide/actions/workflows/tests.yml)

StatSide 0.1.2 is an independent Windows assistant for researchers who work in IBM SPSS Statistics. The user opens SPSS, runs `STATSIDE.` and chooses the Syntax Editor or a separate terminal. Both views use a local helper process. One installation supports questions in English and Chinese. Full analyses require a licensed local SPSS installation with its Python 3 components. Live checks focused on SPSS 27.

## One question, two reports

> Compare anxiety by gender using Welch's t test, Female minus Male.

> 比较焦虑总分，用 Welch 检验，女生减男生

Use a copy of the [English](../src/statside/sample/en/practice_data.sav) or [Chinese](../sample/焦虑问卷_模拟.sav) practice survey. These files contain the same synthetic responses. Confirm Q3 and Q7 as reverse-scored. Three of 326 responses have a missing item, leaving 323 complete anxiety scores.

The [recorded SPSS table](../tests/spss27/sav_ttest.xml) orders males before females. The question asks for the opposite direction. The two groups have 175 female and 148 male responses. For the requested Welch row, the expected female-minus-male difference is 1.191, 95% CI [−0.438, 2.820], *t*(319.663) = 1.438, *p* = .151. Changing the order reverses the signs of the estimate and *t*. It also reverses and negates the interval endpoints. The two-sided *p* value alone cannot tell you which group came first.

| What to inspect | Evidence |
| --- | --- |
| English SPSS 27 session | [Question](editor-en.png), [row check](editor-check-en.png), [syntax](editor-syntax-en.png) and [full editor window](editor-en-full.png). The Word body matched the replay after accounting for the dataset name `Demo.sav`. |
| English offline replay | [Editor transcript](editor-en.txt), [terminal question](terminal-en.png) and [row check](check-en.png) |
| What a user sees in SPSS 27 | [Question](syntax-editor.png) and [row check](syntax-check.png) from the Chinese offline example |
| What the same question produces on replay | [English Word](../sample/welch-en.docx) and [中文 Word](../sample/welch-zh.docx) with scoring, results and the syntax appendix |
| Unresolved subgroup request in SPSS 27 | [English](editor-blocked-en.png) and [中文](syntax-blocked.png). The editor summarizes the request locally and withholds the previous result. [Compare the two SPSS sample sizes](sample-checks.md). |
| How the prompt reaches the report | [English and Chinese walkthrough test](../tests/test_walkthrough.py) using the saved SPSS output |
| How to recompute the statistics | [Validation procedure and limits](../validation/README.md) and [validation script](../validation/run.py) |

## Inspect the implementation

| User question | Source and checks |
| --- | --- |
| How does SPSS launch the assistant? | [Extension](../src/statside/worker/STATSIDE.py), [source registration](../src/statside/calling.py), [registration tests](../tests/test_calling.py) |
| Does it work on the active dataset? | [SPSS connection](../src/statside/spss.py) and [worker](../src/statside/worker/spss_worker.py) read snapshots and submit syntax. Back up your data because some commands add variables. |
| How do offline and connected modes differ? | [Local handling](../src/statside/desk.py), [model providers](../src/statside/connect.py) and [model tools](../src/statside/agent.py). Inspect the [privacy notes](../README.md#privacy-and-interpretation) before connecting. |
| How are group order and test row retained? | [Contrast parsing](../src/statside/contrast.py), [row and direction tests](../tests/test_contrasts.py) and [conflicting follow-up tests](../tests/test_contrast_session.py) |
| What is exported? | [Result extraction](../src/statside/results.py), [Word generation](../src/statside/report.py), [replication ZIP](../src/statside/package.py) and [package checks](../tests/test_free.py). The ZIP contains data. Review it before sharing. |

## Reproduce the offline checks

Install [uv](https://docs.astral.sh/uv/) on Windows x64 and run from the project root. The initial dependency setup can require a connection. These checks use no provider key.

```powershell
uv sync --locked --python 3.12 --dev
uv run --locked python -m pytest -q tests/test_walkthrough.py tests/test_contrasts.py tests/test_contrast_session.py
uv run --locked --with scipy==1.17.1 python validation/run.py all
```

The walkthrough uses a simulated window and recorded SPSS output. It checks the human-language question, submitted syntax, selected row, group order, response and Word text. The independent calculations use the same underlying practice responses. Passing these checks provides no estimate of accuracy on unseen requests, reliability across SPSS versions, cloud model quality or comparative usability. A live test still requires opening SPSS, running the commands, and inspecting the original Viewer.

## 中文核验说明

用同一份模拟数据，核对反向题后输入上面的中文问题。输入 `/check` 检查第二行和女生减男生的顺序，再输入「看语法」和「写报告」。对照原始输出、Word 和语法附录。SPSS 按原组码顺序执行，报告按要求换向。中英文示例由留存表回放生成。上面的测试覆盖两个指定问法，不能据此推算陌生问题的出错率。
