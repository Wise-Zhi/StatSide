# StatSide 0.2.1 · Windows source preview

[Install in SPSS](https://wise-zhi.github.io/StatSide/#install) · [中文安装](https://wise-zhi.github.io/StatSide/zh.html#install) · [Upgrade](https://github.com/Wise-Zhi/StatSide/blob/v0.2.1/docs/installation.md#upgrade-or-remove) · [升级说明](https://github.com/Wise-Zhi/StatSide/blob/v0.2.1/docs/installation.md#升级与撤销)

**Recheck earlier subgroup results before reuse.** A pooled correlation could previously pass a sample-size check even when the question requested separate groups. Updating does not change existing reports.

- Review supported two-variable correlations by group, selected cases or control variables before running them. Type `confirm scope` after checking the preview. If the online model disagrees with it, the analysis stops.
- StatSide checks the question, method, group labels, valid pairs and unrounded coefficient against the data and SPSS output. An unresolved request blocks review and export of prior numbers as a new answer.
- A new Word file can include multiple verified analyses from the current chat under the same settings. Start with `/new` to keep a question in a separate report.

### 中文说明

**请复查旧报告，尤其是要求分组、筛选或控制变量的相关分析。** 旧版可能按合并方案核对人数，即使人数一致也没有回答原问题。升级不会修改已经导出的文件。

- 受支持的两变量相关会先显示分组、样本范围或控制变量。核对后输入 `确认范围`。在线模型理解不一致时暂停执行。
- 程序会核对问题、方法、组别、有效人数和未舍入的相关系数。条件不明确或分析中断时，`/check`、看语法和报告不会把上一题当成本题。
- 另存 Word 仍会汇总本次对话中符合当前设置的分析。若只需要一题的报告，先用 `/new` 开新对话。

Windows x64 source preview. Run `STATSIDE.` in SPSS after installation. AI chat requires an online model and an API key. Local SPSS computes statistics. Tested with licensed SPSS 27 and its Python 3 integration. Other versions remain unverified.

安装后在 SPSS 中单独运行 `STATSIDE.`，选择语法编辑器或终端。AI 对话需要联网和 API Key，统计由本机 SPSS 计算。仅在 Windows 的 SPSS 27 实测。[Verification and limitations · 验证及局限](https://github.com/Wise-Zhi/StatSide/blob/v0.2.1/docs/evidence.md)

## StatSide 0.2.0 · Windows source preview

[Install in SPSS](https://wise-zhi.github.io/StatSide/#install) · [在 SPSS 内安装](https://wise-zhi.github.io/StatSide/zh.html#install) · [Release](https://github.com/Wise-Zhi/StatSide/releases/tag/v0.2.0)

- **AI 对话需要在线模型和有效的 API Key。** 旧版未配置密钥的用户请用 `/model` 重新设置。未配置、密钥无效、额度耗尽、断网或模型不可用时暂停分析，不会改用本地规则。统计仍由本机 SPSS 执行，安装自检和验证脚本仍可在本机运行。
- **AI chat requires an online model and a valid API key.** If you used an earlier version without a key, configure it with `/model`. Analysis pauses if setup is incomplete, the key is invalid, the quota runs out or the model is unreachable. StatSide never switches to local rules. SPSS calculations, the installation self-test and verification scripts still run locally.

- **中断后不沿用上一题。** 模型请求失败后，核对、语法和报告不会把之前的数字当成本题结果。SPSS 查看器可能留下中途产生的表，请重新提问后再引用。打开文件、确认计分和核对原表等操作署名 StatSide。
- **Interrupted requests have no result.** After a model failure, review, syntax and report commands withhold earlier results. Repeat the request before citing a partial table left in the SPSS Viewer. StatSide labels its own file, scoring and review messages.
- **计费提示。** 重跑、手动确认方案等操作会用一条固定短请求检查模型是否可用，可能消耗少量 API 额度。该请求不含问卷或用户问题。
- **API usage.** For reruns and manual plan confirmations, a short model check can consume API credit. This fixed prompt contains no survey data or user question.

- 对话中出现过的数字不再用作核验依据。新聊天的首条请求即使很短，断线状态也会在重启后保留。中途中断时，重新运行并核对后再引用结果。[验证范围](docs/evidence.md)
- Statistical verification excludes chat text. A failed first request remains blocked after restart, even when the question was very short. [Verification notes](docs/evidence.md)

For upgrades, follow the [installation guide](docs/installation.md). 已安装旧版的用户请先阅读[升级说明](docs/installation.md#中文说明)。

# StatSide 0.1.2 · Source preview

[中文安装说明](README.zh-CN.md#从源码运行) · [English setup](README.md#from-source) · [使用指南](docs/usage.md)

## 本次预览

- **可直接从 SPSS 安装。** 在 Windows x64 的 SPSS 语法窗口运行[安装语法](docs/install.sps)，等待注册成功后单独运行 `STATSIDE.`。无需手动解压 ZIP。首次安装需要联网。[安装与撤销](docs/installation.md#中文说明)

- **样本范围修复。** 早期离线规则会漏掉“只看女生”等条件。请复查旧报告。识别到无法执行的筛选时暂停，防止核对、Word 或复现包沿用上一题的结果。常规模板在可比时从数据副本独立计算预计人数，对照 SPSS 表。[案例和局限](docs/sample-checks.md)
- **分析方法修复。** 改进 Spearman、配对检验、回归方向、否定句和未知变量的处理。模型提出的单项常规模板也会检查部分明确的方法冲突。

- 先打开 SPSS，运行 `STATSIDE.`。在语法编辑器里提问，或选择独立终端。两种视图共用会话，同一份程序支持中文和英文。
- 用模拟数据练习反向计分、相关、分组比较和 Word 导出。选择跳过模型设置后，常用分析仍可在本机 SPSS 运行。
- 独立样本 t 检验可以明确指定检验行和相减顺序。输入 `/check` 查看采用的组别和行，输入 `看语法` 回看命令。请在输出查看器中核对。
- [数值核验](validation/README.md)可以在没有 SPSS 或模型密钥的环境中运行。它使用模拟数据和保存的 SPSS 27 原表。

本版面向 Windows x64，实机验收以 SPSS 27 为主。其他版本仍需验证。分发内容为源码和模拟示例。请保留解压目录和虚拟环境。移除前回到原目录运行 `uv run --locked statside --unregister`。

## In this preview

- Start in SPSS with `STATSIDE.` and use the Syntax Editor or the optional terminal. Both share a conversation and support English and Chinese.
- Try scoring, correlations, group comparisons and Word export with the practice data. Common templates work offline with a licensed local SPSS installation.
- Specify a test row and subtraction order for independent-samples t tests. Use `/check` and `show syntax`, then verify the results in the SPSS Viewer.
- The [numerical checks](validation/README.md) use synthetic data and recorded SPSS 27 tables. They need neither a model key nor an SPSS license.

Windows x64. Live checks focused on SPSS 27. Other versions need verification. This release provides source and synthetic examples. Keep the extracted folder and virtual environment. Run `uv run --locked statside --unregister` there before removal.
