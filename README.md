# StatSide · SPSS 统计助手

[English](#quick-start) · [下载 0.1.2 源码](https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.1.2.zip) · [安装](#从源码运行) · [使用指南](docs/usage.md) · [示例报告](sample/示例报告.docx) · [验证方法](validation/README.md)

在 **SPSS 语法编辑器**里用中文或英文提问。确认计分规则后，本机 SPSS 执行分析。你可以查看语法、对照原表，再导出 Word 报告和可复跑的语法。

Ask about the active dataset in the SPSS Syntax Editor. Run analyses in local SPSS, inspect the syntax and output, and export a Word report. [Get started in English](#quick-start).

**0.1.2 源码预览版**适用于 Windows x64，已在 SPSS 27 实测。完整分析需要已授权的 IBM SPSS Statistics 和它自带的 Python 3 组件。常见分析可离线使用，也可连接自选模型。StatSide 是独立项目，与 IBM 没有隶属关系。

![SPSS 27 语法编辑器中提问，指定 Welch 检验和女生减男生的顺序](docs/syntax-editor.png)

*SPSS 27 实机截图。R2.sav 是随附模拟数据的副本。这里未连接模型，输入 `/check` 可[查看所用检验行和组别顺序](docs/syntax-check.png)。*

## 第一次使用

1. [下载源码 ZIP](https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.1.2.zip)，解压后[从源码注册一次](#从源码运行)。注册不会启动 SPSS。本版不提供 Windows 安装包，请跳过 `install.ps1`。
2. 自己打开 SPSS。安装时已开着的 SPSS 需先保存工作再重启。在空白语法窗口输入 `STATSIDE.`，选中这一行，按 **Ctrl+R**。末尾是英文句点。
3. 在 `>` 后输入 `1` 留在语法编辑器，或输入 `2` 打开独立终端，按回车确认。首次设置 AI 服务时可以选**跳过**，无须 API Key。

同一版本支持中英文。首次显示跟随 Windows，之后可以直接换一种语言提问，或输入 `用英文回答`、`请用中文回复`。离线模式也能用中英文问常见量表，遇到重名可按提示指定量表编号。变量名、值标签和 SPSS 原表名保持原样，便于查找。

以后可用 `STATSIDE EDITOR.` 或 `STATSIDE TERMINAL.` 直达。也可[绑定 SPSS 菜单](spss_menu/README.md)。在聊天中用 `/view` 切换，两边共用同一会话。

## 试着问一个问题

打开[模拟数据](sample/焦虑问卷_模拟.sav)，对照[练习问卷](src/statside/sample/zh/练习问卷.docx)确认焦虑量表的反向题是 Q3、Q7。以下是语法编辑器中的一段示例。不要把聊天记录当成 SPSS 命令执行。

```text
▌ 你  焦虑和社会支持有关系吗

● AI  焦虑越高，社会支持越低
      └ r(321) = −.34  ·  p < .001
```

语法窗口用竖条标记提问，圆点标记回答。两种标记只出现在助手的聊天里，正常使用不会调整其他 SPSS 窗口的配色。这里有 326 份模拟答卷，3 份在 Q5 缺答。参加这次相关分析的是 323 对有效分数。可在[练习步骤](docs/usage.md)中核对样本量和组别顺序。

模拟答卷由[示例脚本](sample/make_sample.py)生成。[中文](sample/make_sample.py)和[英文](sample/make_english.py)题目仅供演示与测试，未经本项目量表验证，请勿直接用于研究或诊断。

| 输入 | 会发生什么 |
| --- | --- |
| `焦虑和社会支持有关系吗` | 查看相关系数、显著性及结果写法 |
| `男生和女生的焦虑有差别吗` | 查看独立样本 t 检验和效应量 |
| `比较焦虑总分，用 Welch 检验，女生减男生` | 按指定行和方向报告均差、置信区间和 t 值 |
| `/check` | 核对最近一次分析涉及的 SPSS 原表、组别和选行说明 |
| `/paper` | 展开已经做过的分析及其完整写法，包括组均值 |
| `看语法` | 展开最近一次分析使用的 SPSS 语法 |
| `写报告` | 在数据旁生成 Word，已有报告可更新或另存 |
| `做个复现包` | 选择是否带上报告，导出含数据、语法和结果的 ZIP |
| `/model`、`/resume`、`/new`、`/undo` | 选模型、续聊、新建会话或退回一步 |

支持 `.sav`、`.zsav`、`.xlsx` 和 `.csv`。常用模板覆盖描述统计、信度、相关、独立样本和配对样本 t 检验、单因素方差分析、卡方与线性回归。常规模板由程序读取 SPSS 输出并填写统计量。连接模型后，模型可帮助理解问题、解释结果或拟写其他语法。运行自拟语法前请审阅，模型的解释也需核对。

<details>
<summary>可选的独立终端 · 查看两轮问答</summary>

![StatSide 终端展示模拟问卷上的相关分析和独立样本 t 检验](docs/terminal.png)

这是实际 Windows 终端回放留存的 SPSS 27 输出。使用项目内的模拟问卷，未连接在线模型。终端支持 Ctrl 加滚轮调整字号。

</details>

## 先了解数据会去哪里

- **离线模式**使用本地规则识别常见问法。连接云端服务后，问题、上下文、变量名、题目、类别、统计输出、当前文件名、同目录部分文件名、获准读取的文档和助手生成的报告正文都可能发送给服务方。打开数据时，自动识别量表名称也可能调用模型并计费。建议在单独的文件夹中使用脱敏副本。详见[模型与数据](docs/usage.md#模型与数据)。
- **先在副本上试用**。常用分析可能在当前数据集中添加计分列或标记列。导出的复现包包含数据，分享前请检查个人信息。
- **统计结果以查看器为准**。请核对缺失值、反向题、样本量、检验前提和模型生成的语法。对没有把握的结果，先请熟悉该方法的人复核。
- **当前验证范围**以 SPSS 27 的中英文输出为主。其他版本的兼容情况、模型接入和卸载说明见[使用指南](docs/usage.md)。

## 从源码运行

如果这台电脑从未启动过 SPSS，请先手动打开一次再退出。安装 [uv](https://docs.astral.sh/uv/) 后，将源码解压到准备长期保留的文件夹，在项目根目录打开 PowerShell。源码使用 Python 3.12。

```powershell
uv sync --locked --python 3.12
uv run --locked statside --self-test
uv run --locked statside --register
```

第二行做离线自检。第三行只在当前用户已有的 SPSS 扩展目录中注册命令，遇到其他安装或自定义同名文件会停止。之后自己打开 SPSS，运行 `STATSIDE.` 即可，不必每次都开终端。

保留源码和虚拟环境。移动、升级或移除源码前，在原目录执行 `uv run --locked statside --unregister` 撤销注册。仅临时体验时可省略第三行，打开 SPSS 后执行 `uv run --locked statside`。

[开发与打包](docs/development.md)包含自动化测试、安装包构建、旧侧边栏和扩展菜单的说明。反馈问题时请用模拟数据复现，避免在公开 Issue 中上传 API Key、真实答卷、聊天记录或未经处理的日志。

## Quick start

[Download the v0.1.2 source ZIP](https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.1.2.zip) · [Source setup](#from-source) · [Example data](src/statside/sample/en/practice_data.sav)

StatSide works with an active IBM SPSS Statistics session on Windows x64. Ask a question in English or Chinese, check how items will be scored, and inspect the syntax and output behind the answer. Local SPSS runs the statistical procedures. A separate terminal is optional.

This is an independent 0.1.2 preview. Full analyses require a licensed local copy of SPSS with its Python 3 components. Most recorded tests cover Chinese and English output from SPSS 27. Other versions need live testing. StatSide is not affiliated with IBM.

For an independent-samples t test, you can specify the row and direction. With the English practice data, try `Compare anxiety by gender using Welch's t test, Female minus Male.` Use `/check` to verify the group order and row. With no row specified, the existing Levene-based default applies.

One version handles both languages. Conversation starts in the last language used or the Windows display language on first use. Ask in either language or type `Reply in English` or `用中文回答`. Offline matching supports a small set of common Chinese and English scale names and bilingual labels such as `Team cohesion / 团队凝聚力`. If a name is ambiguous, use the scale ID or the exact variable name. Names of fields and output tables follow the original data and Viewer.

### Get started

1. Extract the ZIP and register once [from source](#from-source). Registration leaves SPSS closed. This preview ships without a Windows installer. Skip `install.ps1`.
2. Open SPSS yourself. If it was already running, save your work and restart it. In a blank syntax window type `STATSIDE.` including the period, select the line and press **Ctrl+R**.
3. At the `>` prompt enter `1` for the SPSS Syntax Editor or `2` for the separate terminal and press Enter. On first use, choose an AI provider. **Skip** uses the local rules and requires no API key.
4. Use the practice data or a disposable copy of your file. Check the scoring key, missing values and group order before reporting results.

`STATSIDE EDITOR.` and `STATSIDE TERMINAL.` go directly to a view. Run `STATSIDE.` again to return to an existing conversation. Use `/view` to switch without losing your draft. To open the assistant from another SPSS window, assign [spss_menu/StatSide.sps](spss_menu/StatSide.sps) from your source folder to a command syntax menu item in **View → Menu Editor**. Only run actual syntax commands. Never execute a chat transcript as syntax.

### Try the practice survey

The [English example](src/statside/sample/en/practice_data.sav) includes [a questionnaire](src/statside/sample/en/questionnaire.docx). Check the scoring instructions first. The [simulated responses](sample/make_sample.py) and [practice items](sample/make_english.py) are for software testing only. This project has not validated the questionnaire for research or diagnosis.

| Type | What to inspect |
| --- | --- |
| `Are anxiety and social support related?` | Direction, correlation and p value |
| `Do men and women differ in anxiety?` | Independent-samples t test and effect size |
| `/check` | Recent SPSS table names, group sizes and row selection when available |
| `show syntax` | The commands for the latest analysis |
| `/paper` | Full result wording, including group means |
| `/model` | Provider and model settings, including the option to skip |
| `/help` | Available commands |

The Syntax Editor marks your questions with `▌ You` and responses with `● AI`. Both use the current SPSS theme. Starting the assistant leaves other syntax windows and their color settings unchanged. The optional terminal supports Ctrl plus the mouse wheel for zoom. See [a real terminal window](docs/terminal.png) replaying recorded results from the Chinese practice survey.

### Privacy and interpretation

- Provider requests may include the conversation, labels, response categories, statistical output, the active filename, nearby data and document names, selected document contents and text of a report generated by the assistant. The assistant can read its own report and update an unchanged copy without a separate confirmation. Automatic scale naming may contact the provider when a dataset opens. Use a dedicated folder with de-identified copies and check institutional restrictions first.
- Local copies, chat files, converted datasets and Word backups may contain readable information. Generated replication ZIP files include data. Inspect them before sharing. Enter provider credentials only in the designated setup step, preferably in the separate terminal.
- Some procedures add score or indicator columns to the active dataset. Back it up first. Check the assumptions and chosen test row against the analysis plan. Inspect generated syntax, the original SPSS Viewer and all report values. Replaying an output cannot establish that a statistical method is appropriate.

### From source

Open SPSS once to create your user profile, then exit it. Install [uv](https://docs.astral.sh/uv/) on Windows and run these commands from the project root.

```powershell
uv sync --locked --python 3.12
uv run --locked statside --self-test
uv run --locked statside --register
```

The self-test runs offline. The last command registers this environment in your existing SPSS profiles. It stops if it finds a conflicting extension. Keep the project and its environment in place. Open SPSS yourself and run `STATSIDE.` whenever you need it. Before moving, updating or removing the project, run `uv run --locked statside --unregister` in the original folder. To try it without registering, skip the last line and run `uv run --locked statside` after opening SPSS.

Run `uv run --locked --with scipy==1.17.1 python validation/run.py all` for the numerical checks against the supplied synthetic data and recorded SPSS output. These checks require neither SPSS nor a live model. See the [validation guide](validation/README.md) for scope and limitations.

## 版本与许可 · Release and license

[版本说明](CHANGELOG.md) · [开发与打包](docs/development.md) · [反馈问题](https://github.com/Wise-Zhi/StatSide/issues)

本版公开源码供查阅，尚未指定项目级许可证。反馈时请用模拟数据，移除密钥、真实答卷、路径和身份信息。

This source preview has no project-wide license yet. Please reproduce issues with synthetic data and remove credentials, local paths and identifying details.
