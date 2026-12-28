# Which cases did SPSS use?

[中文说明](#哪些人进入了分析) · [StatSide](../README.md)

**Review earlier reports before reuse.** Some analyses in earlier versions could omit filters or grouping instructions. Check the saved syntax and the cases included in each group. Re-run uncertain analyses on a separate file containing only those cases. A new installation cannot repair existing reports.

## A reproducible failure

On the [synthetic survey](../sample/焦虑问卷_模拟.sav), the question `只看女生，焦虑和社会支持有关系吗` asks for a correlation among women. The [original offline parser](https://github.com/Wise-Zhi/StatSide/blob/c32801b/src/statside/ai.py#L334-L372) picked the two scores and Pearson correlation. It did not encode the requested restriction. The [syntax builder](https://github.com/Wise-Zhi/StatSide/blob/c32801b/src/statside/plan.py#L474-L496) had no selection to apply. The [old review command](https://github.com/Wise-Zhi/StatSide/blob/c32801b/src/statside/display.py#L31-L62) summarized the resulting table. A model was unnecessary to reproduce the error.

| SPSS 27 calculation | Valid pairs | Pearson r | At two decimals |
| --- | ---: | ---: | ---: |
| [All available cases](../tests/oms_scope/pairs_all.xml) | 323 | −0.342063 | −.34 |
| [Women only](../tests/oms_scope/pairs_female.xml) | 175 | −0.344608 | −.34 |

We ran both analyses directly in SPSS 27. The second calculation provides a reference for this example. StatSide cannot reliably apply every free-text restriction. These are simulated responses. No participant data are needed to reproduce the comparison.

In an earlier SPSS 27 session without a model, we asked for a Welch test, inspected `/check` and the syntax, and exported a Word report. We then asked for a correlation limited to female respondents. StatSide stopped. [The next `/check`](editor-blocked-en.png) withheld the earlier result. `/paper` and Word export also stopped, leaving the first report unchanged. This checks one sequence on one synthetic dataset. It does not estimate performance across user questions.

## Confirm the scope of a correlation

In v0.2.1, some bivariate correlations support a preview of filters, groups or control variables. Start SPSS yourself, open the sample survey and run `STATSIDE.`. Choose the Syntax Editor or terminal and verify scoring and missing codes. You need an online model and a valid API key. StatSide will not run an analysis without a connection. There is no offline mode.

1. Try `Run the correlation between anxiety and social support separately for men and women.` Read the two group labels and the expected valid pairs in each group. For the Chinese SAV these are 148 of 151 men and 175 of 175 women. No analysis has run at this point.
2. If the preview matches your question, follow the prompt and enter `confirm scope` as the next message. The configured model receives the question and field descriptions, including available category labels. StatSide checks its interpretation against the preview. A different interpretation, an expired confirmation or a provider failure stops the analysis.
3. SPSS runs the calculations locally. Use `/check` to verify the groups and valid counts, then enter `show the syntax`. Look for two temporary selections and two correlations. Compare each with the Viewer. Both correlations round to −.34, so the rounded value alone cannot distinguish them.
4. Enter `Write the report`. Compare the exported group labels, counts, results and appendix syntax with the SPSS output and commands. Word combines available results from the current session that share the same settings. For a single question, use `/new` before asking it.

For follow-ups, include the measures and group names again. A short reply such as “And the women?” can trigger a clarification. A request to use the whole sample does not cancel a control variable. To drop a prior adjustment, explicitly request an unadjusted correlation and name both measures. Use `/new` for an unrelated question. If SPSS or its Python connection stops responding, check the Viewer for partial tables and repeat the complete request before citing any result.

Scope confirmation is limited to some clearly specified bivariate correlations. A split produces one analysis per group. Explicitly combined groups produce a single subset analysis. Row ranges depend on the active order. Partial Pearson uses complete cases. Labelled categorical controls use temporary indicators with the displayed reference levels. Confirm only if this coding suits the analysis. New sessions require fresh confirmation. Other filters, cleaning combined with these selections and ambiguous requests may require a separate data copy.

## What to do

1. If you cannot confirm a subgroup, open a separate copy containing only the intended cases. Check the value labels and original rows in SPSS. Keep your original data intact.
2. Confirm scoring, reverse items and missing codes. Check filters, weights and split files. An existing setting can change the analysis even when StatSide adds no filter.
3. In [v0.2.1](../README.md#quick-start), use a working online model and a valid API key. If StatSide recognizes a restriction it cannot apply, it asks you to resolve it. An explicit request to use the full sample starts a different analysis. Only choose it when that is your intent.
4. Read the sample statement next to the result. Use `/check` to inspect the question, table names, expected and reported counts, and the selected t-test row and order when available. Use `show the syntax` to inspect the commands.

The expected counts use a snapshot of the opened data and the configured scoring, exclusions and missing-value rules. The observed counts come from saved SPSS output. For example, [after three exclusions](../tests/oms_scope/dirty_cleaned.xml) the modified test survey has 323 rows left but only 147 + 173 = 320 valid anxiety scores. Checking the total number of rows alone would miss an [old result](../tests/oms_scope/dirty_all.xml) with 148 + 175 = 323 scores.

`/check` does not rerun SPSS, inspect subsequent edits to the Viewer, prove that the same individuals were selected or certify that a method is appropriate. Sample checks can miss unfamiliar phrasing. A model can also misunderstand an instruction. Verify custom syntax and any result without comparable counts in the Viewer. The [tests](../tests/test_sample_audit.py) include interrupted requests, earlier-result reuse, changed reports and deliberately incorrect model proposals. Simulated model calls test the program's handling of those proposals. They say nothing about error rates for a real provider.

## 哪些人进入了分析

**请在引用前复核旧版报告。** 旧版部分分析可能漏掉筛选、分组等条件。请核对保存的语法和各组实际纳入的个案。无法确认时，用只包含目标个案的数据副本重新分析。升级不会自动纠正旧 Word 文件。

以随附的模拟问卷为例，用户问“只看女生，焦虑和社会支持有关系吗”。旧版离线规则认出了两项分数和相关分析，漏掉“只看女生”。SPSS 收到的命令没有筛选条件。旧版 `/check` 再次展示了这份输出，无法识别这个遗漏。整个过程没有调用大模型。

在 SPSS 27 中直接运行两次作为对照，全体有效数据有 323 对，女生有 175 对。两次的相关系数保留两位小数都显示为 −.34。上表链接到两份 SPSS 原表。

- 无法确认子样本范围时，请另存只包含目标个案的副本，在 SPSS 中确认编码、人数、筛选、加权和拆分状态。保留原始数据。当前版本无法保证把任意自然语言条件转换为筛选命令。
- [v0.2.1](../README.zh-CN.md#第一次使用) 的 AI 提问需要可用的在线模型和有效的 API Key。识别到无法执行的筛选条件时，StatSide 会暂停分析。只有本来就想分析全体时，才明确写“用全样本”并重述问题。不要用这句话代替筛选。
- 看首答里的有效人数。输入 `/check` 核对原问题、原表、预计人数与输出人数。独立样本 t 检验还要核对选行和相减方向。输入 `看语法` 查看命令。
- 预计人数从打开数据时的副本按计分、剔除和缺失值规则计算。另一份清理示例剔除 3 人后保留 323 人，其中只有 320 人有完整的焦虑分数。仅凭保留人数无法确认分析样本。
- `/check` 读取分析时的记录，不会重新执行 SPSS。人数一致不能证明是同一批人，也不能证明方法合适。复杂表述可能未被识别。自定义语法或缺少可比较人数时，请查看 SPSS 原表。

我们曾在 SPSS 27 中测试未连接模型的早期版本。先做 Welch 检验，核对结果和语法，导出 Word。接着要求只看女生的相关分析。程序停止后，[再次输入 `/check`](syntax-blocked.png) 不会显示上一题的数字。`/paper` 和 Word 导出也会停下，之前的文件保持不变。这只验证了一份模拟数据上的一组操作。

## 如何确认相关分析的范围

v0.2.1 的部分二变量相关分析可预览筛选条件、分组或控制变量。请自行启动 SPSS，打开模拟问卷，运行 `STATSIDE.`，选择语法编辑器或独立终端，核对计分和缺失值。AI 需要联网和有效的 API Key，未连接模型时拒绝分析，没有离线模式。

1. 输入 `请把男生和女生分开，分别计算焦虑和社会支持的相关。` 确认卡上的分子是预计有效配对数，分母是选入人数。男生为 148/151，女生为 175/175。此时还没有运行检验。
2. 核对无误后，按提示在下一条消息输入 `确认范围`（英文 `confirm scope`）。程序将原问题、变量说明和可用的类别标签发给已配置的模型核对。模型理解不一致、确认失效或网络异常时停止。不要为绕过提示而改成全样本。
3. 统计量由本机 SPSS 计算。用 `/check` 核对原问题、执行方法、范围和人数。输入 `看语法`，检查是否有两次临时筛选和两条相关命令。男生和女生的相关系数保留两位都为 −.34，核对时应查看原表和组别。
4. 输入 `写报告`。导出后，对照 SPSS 原表和命令核实各组人数、结果和附录语法。Word 汇总当前会话中设置相同的可用结果。只需要单题时，请先输入 `/new` 再提问。重新打开会话后，需要重新提问并确认范围。

追问时请写明变量和组别。只说“那女生呢”时，程序可能要求补充。“改用全样本”不会取消之前要求的控制变量。要取消控制，请明确说“计算焦虑与社会支持的普通相关”。新任务可用 `/new`。如果 SPSS 或它的 Python 连接中断，查看器可能只留下部分表格，请重新提出完整问题并核对后再引用。

范围确认仅适用于部分能明确识别的二变量相关问题。分组计算与合在一起计算会产生不同的分析。前后若干份按当前数据顺序取样。偏相关采用完整个案。带值标签的分类控制变量会按预览中的参照组做临时虚拟变量编码。若研究设计要求把年级当作连续变量，请勿确认分类编码。其他复杂限制、同时做答卷剔除的请求或含糊的问法，建议先另存并核实数据副本。

## Reproduction

From the source directory, run `uv run --locked python -m pytest -q tests/test_sample_audit.py tests/test_subset_guard.py tests/test_confirmed_scope.py tests/test_pooled_guard.py tests/test_request_evidence.py tests/test_report_edit_guard.py`. These local audit tests use saved outputs and synthetic data. They do not measure live model performance. [Fixture notes](../tests/oms_scope/README.md) explain the SPSS runs.
