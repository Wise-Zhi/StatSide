# StatSide · SPSS 统计助手

> **Windows 源码预览版**　要试用方向键和历史切换，请[下载本分支](https://github.com/Wise-Zhi/StatSide/archive/refs/heads/preview/spss27-editor-focus.zip)，按[从源码运行](#从源码运行)准备环境并自检。已有日常安装时，可以跳过注册，打开 SPSS 后在解压目录运行 `uv run --locked statside --editor`。下方的 SPSS 在线安装语法仍安装 v0.2.1。

> **请复核旧版报告。** 旧版部分分析可能漏掉筛选、分组等条件。请核对保存的语法和各组实际纳入的个案，范围不明时重新分析。

[English](README.md) · [在 SPSS 中安装](#第一次使用) · [下载 v0.2.1 源码](https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.2.1.zip) · [使用指南](docs/usage.md) · [示例报告](sample/示例报告.docx) · [验证方法](validation/README.md)

**AI 对话必须联网。** 请先选择可用的在线模型并配置有效的 API Key。在 **SPSS 语法编辑器**或独立终端里用中文或英文提问，模型帮助理解问题，本机 SPSS 计算统计量。你可以查看语法、对照原表，再导出 Word 报告和可复跑的语法。

**v0.2.1 公开预发布版 · Windows x64**。完整分析需要已授权的 IBM SPSS Statistics 和随附的 Python 3 组件。[联网实测](docs/evidence.md#中文核验说明)使用 SPSS 27，其他版本仍需验证。StatSide 是独立项目，与 IBM 没有隶属关系。

![SPSS 27 语法编辑器中提问，指定 Welch 检验和女生减男生的顺序](docs/syntax-editor.png)

*早期版本的 SPSS 27 实机截图。Demo.sav 是随附模拟数据的副本。输入 `/check` 可[查看所用检验行和组别顺序](docs/syntax-check.png)。*

对照这道题的 [中文 Word](sample/welch-zh.docx) 与 [英文 Word](sample/welch-en.docx)。[双语回放测试](tests/test_walkthrough.py)旨在用保存的 SPSS 27 输出核对问句、组序、检验行、语法和导出正文。详见[功能与验证范围](docs/evidence.md)。

## 第一次使用

下面的安装语法适用于已发布的 v0.2.1。预览版请按[源码说明](#从源码运行)操作。

**在 SPSS 里安装一次。** 已注册过 StatSide 的用户请先看[升级与撤销说明](docs/installation.md#升级与撤销)。安装程序遇到冲突会停止，不会自动覆盖已有注册。

在 SPSS 新建空白语法窗口，粘贴下面的[安装语法](docs/install.sps)。从 `BEGIN PROGRAM Python3.` 到 `END PROGRAM.` 全部选中，按 **Ctrl+R**。

```spss
BEGIN PROGRAM Python3.
import hashlib, urllib.request
url = "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.2.1/docs/install-0.2.1.py"
pin = "34948f2bcf8da2a72210813acc8857d004c4fb8565c3a838c153ff630c49c75d"
with urllib.request.urlopen(url, timeout=60) as response:
    code = response.read(65537)
if hashlib.sha256(code).hexdigest() != pin:
    raise RuntimeError("StatSide download could not be verified")
setup = {"__name__": "statside_setup"}
exec(compile(code, "StatSide setup", "exec"), setup)
setup["main"]("install")
END PROGRAM.
```

请保持联网，等 SPSS 显示安装结果。安装语法会下载并核验 [v0.2.1 安装脚本](docs/install-0.2.1.py)，再下载源码、准备独立的 Python 环境并注册命令。首次安装可能需要几分钟，无需手动解压 ZIP 或打开 PowerShell。[安装详情](docs/installation.md#中文说明) · [手动从源码注册](#从源码运行)

1. 注册成功后，如提示重启，请先保存工作并重启 SPSS。以后使用时，请自行启动 SPSS。打开练习数据或已脱敏的研究数据副本。
2. 在空白语法窗口输入 `STATSIDE.`，末尾是英文句点。只选中这一行，按 **Ctrl+R**。
3. 在 `>` 后，**推荐输入 `1` 留在语法编辑器**，也可输入 `2` 打开独立终端。选择在线服务，在设置中填写 API Key 并确认模型。旧版没有配置密钥的用户，请在首次设置时或用 `/model` 重新配置。
4. 确认计分、缺失值、样本和组序。筛选条件未解决时，[`/check` 会停下并提示不要沿用旧结果](docs/syntax-blocked.png)。

**未连接可用的在线模型时，StatSide 拒绝分析，没有离线模式。** 未配置模型、密钥无效或额度用完时，请用 `/model` 检查配置或向服务方确认额度。[断网时](docs/network-zh.png)，StatSide 提示“网络异常，未完成本次分析。请检查网络后重试。”[核对、语法和导出](docs/network-hold-zh.png)不会沿用上一题的数字。如果 SPSS 已产生部分输出，请重新分析并核对后再引用。

**谁在回答？** 语法编辑器和终端里，**AI** 标出模型参与的回答，**StatSide** 标出打开数据、确认计分、核对原表和连接异常等程序提示。

执行已确认的方案、重跑或批量分析前，若本轮还没有收到模型回复，StatSide 会向所选模型发一条固定的简短请求来检查可用性。该请求不含问卷或提问内容，可能产生少量 API 费用。

同一版本支持中英文。首次显示跟随 Windows，之后可以直接换一种语言提问，或输入 `用英文回答`、`请用中文回复`。遇到重名可按提示指定量表编号。变量名、值标签和 SPSS 原表名保持原样，便于查找。

以后可用 `STATSIDE EDITOR.` 或 `STATSIDE TERMINAL.` 直达。也可[绑定 SPSS 菜单](spss_menu/README.md)。在聊天中用 `/view` 切换，两边共用同一会话。

## 试着问一个问题

**以下改动尚未发布。** 在线安装仍指向 v0.2.1，该版只对部分[相关分析提供范围确认](docs/sample-checks.md#如何确认相关分析的范围)。本分支还会核对独立样本与配对样本 t 检验、单因素方差分析、线性回归、卡方检验、描述统计和信度分析中可识别的筛选、分组和变量。

试问「按年级分别比较男女焦虑总分，做独立样本 t 检验」。[核对预览](docs/sample-checks.md#逐组核对)里的变量、组别和选入人数。符合原意时再输入 `确认范围`。在线模型根据原问题和变量说明独立复核，理解不一致就暂停。本机 SPSS 负责统计计算。用 `/check` 对照查看器，核实有效人数、检验行和谁减谁，再复核导出的 Word。

打开[模拟数据](sample/焦虑问卷_模拟.sav)，对照[练习问卷](src/statside/sample/zh/练习问卷.docx)确认焦虑量表的反向题是 Q3、Q7。以下是语法编辑器中的一段示例。不要把聊天记录当成 SPSS 命令执行。

```text
/* 你  焦虑和社会支持有关系吗 */

    ● AI  焦虑越高，社会支持越低
            └ r(321) = −.34  ·  p < .001
```

**语法编辑器预览版**　在 `>` 后输入，按 Enter 发送。新菜单默认不选中任何项。按 ↑ 或 ↓ 移动，按 Enter 确认，按 Esc 取消选中。已发出的问题使用 SPSS 注释色，`● AI` 和 `● StatSide` 分别表示模型回答和程序提示。若问题颜色太浅，可输入 `/view plain` 切换到正文色，用 `/view color` 恢复。其他语法窗口的配色保持不变。

**切换聊天**　左栏可跳到当前文档的不同标题。输入 `/resume` 打开历史，或用 `/resume 焦虑` 搜索。按 ↑ 或 ↓ 选聊天，再按 Enter。另一份数据的历史会先打开只读预览。核对当前文件和目标文件后，选中“切换到…并继续”并按 Enter，或输入 `/switch`。选“返回原聊天”或输入 `0` 不会切换数据。恢复旧聊天不会自动重跑分析或授权导出。

这里有 326 份模拟答卷，3 份在 Q5 缺答。参加这次相关分析的是 323 对有效分数。可在[练习步骤](docs/usage.md)中核对样本量和组别顺序。

模拟答卷由[示例脚本](sample/make_sample.py)生成。[中文](sample/make_sample.py)和[英文](sample/make_english.py)题目仅供演示与测试，未经本项目量表验证，请勿直接用于研究或诊断。

| 输入 | 会发生什么 |
| --- | --- |
| `焦虑和社会支持有关系吗` | 查看相关系数、显著性及结果写法 |
| `男生和女生的焦虑有差别吗` | 查看独立样本 t 检验和效应量 |
| `比较焦虑总分，用 Welch 检验，女生减男生` | 按指定行和方向报告均差、置信区间和 t 值 |
| `/check` | 查看原问题、原表名称、预计人数和原表人数，以及可用的组序和检验行说明 |
| `/clean` | 开发版预览。让在线模型检查当前数据，确认后另存副本和可复跑的语法 |
| `/paper` | 展开已经做过的分析及其完整写法，包括组均值 |
| `看语法` | 展开最近一次分析使用的 SPSS 语法 |
| `写报告` | 在数据旁生成 Word，已有报告可更新或另存 |
| `做个复现包` | 选择是否带上报告，导出含数据、语法和结果的 ZIP |
| `/model`、`/resume`、`/new`、`/undo` | 选模型、续聊、新建会话或退回一步 |

预览版导出 Word 前会列出拟采用的记录和样本数。核对清单再确认保存。报告只使用当前会话中选定且能复核的结果。需要另开聊天时输入 `/new`。

支持 `.sav`、`.zsav`、`.xlsx` 和 `.csv`。常用模板覆盖描述统计、信度、相关、独立样本和配对样本 t 检验、单因素方差分析、卡方与线性回归。常规模板由程序读取 SPSS 输出并填写统计量。在线模型可帮助理解问题、解释结果或拟写其他语法。运行自拟语法前请审阅，模型的解释也需核对。

<details>
<summary>可选的独立终端 · 查看两轮问答</summary>

![StatSide 终端展示模拟问卷上的相关分析和独立样本 t 检验](docs/terminal.png)

这是 Windows 终端回放模拟问卷的 SPSS 27 留存输出，用于核对结果。终端支持 Ctrl 加滚轮调整字号。

</details>

### 在开发版里试用清洗

试问 `/clean 只查 age 里面 999 和 95 各有几个人，不要修改。` 查过手册后，可以接着说「手册确认 999 表示缺失，只把 age 的 999 改成系统缺失，保留 95」。核对列名、规则和影响行数。单独输入 `/clean apply` 才会请求生成新副本和语法。输入 `/clean cancel` 退出。

SPSS 继续使用原数据。分析清洗结果时，请自行打开 `cleaned.sav`。副本保留原始字段，语法含本机路径，分享前要检查。在线模型会收到提问、近期清洗对话、可见字段名称与标签、所查汇总信息。即使只发送汇总，小样本或特殊编码也可能敏感。请按问卷手册复核模型建议。[查看支持范围和复跑步骤](docs/usage.md#核对数据并生成清洗副本)。公开的 v0.2.1 安装包暂不含此功能。

## 先了解数据会去哪里

- **在线服务**可能收到你的提问、对话上下文、变量名、题目、类别、统计输出、当前文件名、同目录部分文件名、获准读取的文档和助手生成的报告正文。打开数据时，自动识别量表名称也可能调用模型并计费。请只在设置流程中输入密钥，在单独的文件夹中使用脱敏副本。详见[模型与数据](docs/usage.md#模型与数据)。
- **先在副本上试用**。常用分析可能在当前数据集中添加计分列或标记列。导出的复现包包含数据，分享前请检查个人信息。
- **统计结果以查看器为准**。请核对缺失值、反向题、样本量、检验前提和模型生成的语法。对没有把握的结果，先请熟悉该方法的人复核。
- **当前验证范围**以 SPSS 27 的中英文输出为主。其他版本的兼容情况、模型接入和卸载说明见[使用指南](docs/usage.md)。

## 从源码运行

若从未启动过 SPSS，请先打开一次再退出。安装 [uv](https://docs.astral.sh/uv/)，将[预览版源码](https://github.com/Wise-Zhi/StatSide/archive/refs/heads/preview/spss27-editor-focus.zip)解压到准备长期保留的文件夹，在项目根目录打开 PowerShell。源码使用 Python 3.12。前两行准备环境并自检，第三行按需注册。

```powershell
uv sync --locked --python 3.12
uv run --locked statside --self-test
uv run --locked statside --register
```

首次下载依赖需要联网。第二行在本机自检，无需模型或密钥。第三行只在当前用户已有的 SPSS 扩展目录中注册命令，遇到其他安装或自定义同名文件会停止。之后自己打开 SPSS，运行 `STATSIDE.` 即可，不必每次都开终端。

保留源码和虚拟环境。移动、升级或移除源码前，在原目录执行 `uv run --locked statside --unregister` 撤销注册。仅临时体验时可省略第三行，打开 SPSS 后执行 `uv run --locked statside`。

[开发与打包](docs/development.md)包含自动化测试、安装包构建、旧侧边栏和扩展菜单的说明。反馈问题时请用模拟数据复现，避免在公开 Issue 中上传 API Key、真实答卷、聊天记录或未经处理的日志。

## 如何核验

**模型复核有时会给出不同判断。** 用同一份模拟问卷，在三个新会话里都问「用全样本分别比较不同年级的焦虑总分和社会支持总分，做单因素方差分析」。DeepSeek Flash 给出了相同方案，一次在执行前叫停，两次通过。三次试验不足以估计失败率。看到“未运行”时，请核实分组变量和各项因变量。若已知观测是独立的还是重复测量，可补充说明。请勿把旧结果当作这次的答案。

[Windows 自动测试](.github/workflows/tests.yml)使用模拟问卷和留存的 SPSS 原表，并用 [R 独立复算](validation/r_reference.R)大一学生的 Welch 检验（女生减男生）和所有年级女生的 Spearman 相关。日常使用 StatSide 无需安装 R。语法编辑器、中文输入法和数据集切换仍需在真实 SPSS 中检验。详见[核验说明](validation/README.md)。

## 版本与许可 · Release and license

[版本说明](CHANGELOG.md) · [开发与打包](docs/development.md) · [反馈问题](https://github.com/Wise-Zhi/StatSide/issues)

StatSide 尚未指定项目级开源许可证。反馈时请用模拟数据，移除密钥、真实答卷、路径和身份信息。
