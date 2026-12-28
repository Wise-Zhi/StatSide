# Which cases did SPSS use?

[中文说明](#哪些人进入了分析) · [StatSide](../README.md)

**If you used an earlier preview with a subgroup request, check the saved syntax and the intended cases before using the result.** Re-run uncertain analyses on a separate file containing only those cases. A new installation cannot repair existing reports.

## A reproducible failure

On the [synthetic survey](../sample/焦虑问卷_模拟.sav), the question `只看女生，焦虑和社会支持有关系吗` asks for a correlation among women. The [original offline parser](https://github.com/Wise-Zhi/StatSide/blob/c32801b/src/statside/ai.py#L334-L372) picked the two scores and Pearson correlation. It did not encode the requested restriction. The [syntax builder](https://github.com/Wise-Zhi/StatSide/blob/c32801b/src/statside/plan.py#L474-L496) had no selection to apply. The [old review command](https://github.com/Wise-Zhi/StatSide/blob/c32801b/src/statside/display.py#L31-L62) summarized the resulting table. A model was unnecessary to reproduce the error.

| SPSS 27 calculation | Valid pairs | Pearson r | At two decimals |
| --- | ---: | ---: | ---: |
| [All available cases](../tests/oms_scope/pairs_all.xml) | 323 | −0.342063 | −.34 |
| [Women only](../tests/oms_scope/pairs_female.xml) | 175 | −0.344608 | −.34 |

We ran both analyses directly in SPSS 27. The second calculation provides a reference for this example. StatSide does **not** automatically apply a free-text subgroup filter. These are simulated responses. No participant data are needed to reproduce the comparison.

In an earlier SPSS 27 session without a model, we asked for a Welch test, inspected `/check` and the syntax, and exported a Word report. We then asked for a correlation limited to female respondents. StatSide stopped. [The next `/check`](editor-blocked-en.png) withheld the earlier result. `/paper` and Word export also stopped, leaving the first report unchanged. This checks one sequence on one synthetic dataset. It does not estimate performance across user questions.

## What to do

1. For a subgroup, open a separate copy containing only the intended cases. Check the value labels and original rows in SPSS. Keep your original data intact.
2. Confirm scoring, reverse items and missing codes. Check filters, weights and split files. An existing setting can change the analysis even when StatSide adds no filter.
3. In [v0.2.0](../README.md#quick-start), use a working online model and a valid API key. If StatSide recognizes a restriction it cannot apply, it asks you to resolve it. An explicit request to use the full sample starts a different analysis. Only choose it when that is your intent.
4. Read the sample statement next to the result. Use `/check` to inspect the question, table names, expected and reported counts, and the selected t-test row and order when available. Use `show the syntax` to inspect the commands.

The expected counts use a snapshot of the opened data and the configured scoring, exclusions and missing-value rules. The observed counts come from saved SPSS output. For example, [after three exclusions](../tests/oms_scope/dirty_cleaned.xml) the modified test survey has 323 rows left but only 147 + 173 = 320 valid anxiety scores. Checking the total number of rows alone would miss an [old result](../tests/oms_scope/dirty_all.xml) with 148 + 175 = 323 scores.

`/check` does not rerun SPSS, inspect subsequent edits to the Viewer, prove that the same individuals were selected or certify that a method is appropriate. Sample checks can miss unfamiliar phrasing. A model can also misunderstand an instruction. Verify custom syntax and any result without comparable counts in the Viewer. The [tests](../tests/test_sample_audit.py) include interrupted requests, earlier-result reuse, changed reports and deliberately incorrect model proposals. Simulated model calls test the program's handling of those proposals. They say nothing about error rates for a real provider.

## 哪些人进入了分析

**如果用早期预览版做过限定样本的分析，请在引用前复查。** 查看保存的语法和实际参与者。无法确认时，用只包含目标个案的数据副本重新分析。升级不会自动纠正旧 Word 文件。

以随附的模拟问卷为例，用户问“只看女生，焦虑和社会支持有关系吗”。旧版离线规则认出了两项分数和相关分析，漏掉“只看女生”。SPSS 收到的命令没有筛选条件。旧版 `/check` 再次展示了这份输出，无法识别这个遗漏。整个过程没有调用大模型。

在 SPSS 27 中直接运行两次作为对照，全体有效数据有 323 对，女生有 175 对。两次的相关系数保留两位小数都显示为 −.34。上表链接到两份 SPSS 原表。

- 需要子样本时，请另存只包含目标个案的副本，在 SPSS 中确认编码、人数、筛选、加权和拆分状态。保留原始数据。当前版本无法保证把任意自然语言条件转换为筛选命令。
- [v0.2.0](../README.zh-CN.md#第一次使用) 的 AI 提问需要可用的在线模型和有效的 API Key。识别到无法执行的筛选条件时，StatSide 会暂停分析。只有本来就想分析全体时，才明确写“用全样本”并重述问题。不要用这句话代替筛选。
- 看首答里的有效人数。输入 `/check` 核对原问题、原表、预计人数与输出人数。独立样本 t 检验还要核对选行和相减方向。输入 `看语法` 查看命令。
- 预计人数从打开数据时的副本按计分、剔除和缺失值规则计算。另一份清理示例剔除 3 人后保留 323 人，其中只有 320 人有完整的焦虑分数。仅凭保留人数无法确认分析样本。
- `/check` 读取分析时的记录，不会重新执行 SPSS。人数一致不能证明是同一批人，也不能证明方法合适。复杂表述可能未被识别。自定义语法或缺少可比较人数时，请查看 SPSS 原表。

我们曾在 SPSS 27 中测试未连接模型的早期版本。先做 Welch 检验，核对结果和语法，导出 Word。接着要求只看女生的相关分析。程序停止后，[再次输入 `/check`](syntax-blocked.png) 不会显示上一题的数字。`/paper` 和 Word 导出也会停下，之前的文件保持不变。这只验证了一份模拟数据上的一组操作。

## Reproduction

From the source directory, run `uv run --locked python -m pytest -q tests/test_sample_audit.py tests/test_subset_guard.py tests/test_offline_intent.py tests/test_server.py`. These local audit tests use saved outputs and synthetic data. They do not measure live model performance. [Fixture notes](../tests/oms_scope/README.md) explain the SPSS runs.
