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
