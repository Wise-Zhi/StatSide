# StatSide · SPSS 统计助手

> **请复查旧版做过的子样本分析。** 早期版本可能漏掉“只看女生”等条件。新版识别到无法保证的筛选条件时会暂停。需要子样本时，请先打开只含目标个案的数据副本。[问题复现和核对方法](docs/sample-checks.md#哪些人进入了分析)

[English](README.md) · [下载预览源码](https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.1.2.zip) · [在 SPSS 中安装](#第一次使用) · [使用指南](docs/usage.md) · [示例报告](sample/示例报告.docx) · [验证方法](validation/README.md)

在 **SPSS 语法编辑器**里用中文或英文提问。确认计分规则后，本机 SPSS 执行分析。你可以查看语法、对照原表，再导出 Word 报告和可复跑的语法。

**0.1.2 源码预览版**适用于 Windows x64，已在 SPSS 27 实测。完整分析需要已授权的 IBM SPSS Statistics 和它自带的 Python 3 组件。常见分析可离线使用，也可连接自选模型。StatSide 是独立项目，与 IBM 没有隶属关系。

![SPSS 27 语法编辑器中提问，指定 Welch 检验和女生减男生的顺序](docs/syntax-editor.png)

*SPSS 27 实机截图。Demo.sav 是随附模拟数据的副本。这里未连接模型，输入 `/check` 可[查看所用检验行和组别顺序](docs/syntax-check.png)。*

对照这道题的 [中文 Word](sample/welch-zh.docx) 与 [英文 Word](sample/welch-en.docx)。[双语回放测试](tests/test_walkthrough.py)从提问开始，使用保存的 SPSS 27 输出，检查组序、检验行、语法和导出正文。详见[功能与验证范围](docs/evidence.md)。

## 第一次使用

**在 SPSS 里安装一次。** 新建语法窗口，复制下面的[安装语法](docs/install.sps)，从 `BEGIN PROGRAM` 到 `END PROGRAM.` 全部选中，按 **Ctrl+R**。程序会下载并核验[安装脚本](docs/install-0.1.2.py)，下载对应版本的源码、独立 Python 环境及依赖，在本机注册命令。首次安装需要联网，请等几分钟，看到安装结果后再继续。

```spss
BEGIN PROGRAM Python3.
import hashlib, urllib.request
url = "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.1.2/docs/install-0.1.2.py"
pin = "74e5a65b6a64b4d738c2db3b2de70d4b6f9b4dc5d70224610673e54492f8dc45"
with urllib.request.urlopen(url, timeout=60) as response:
    code = response.read(65537)
if hashlib.sha256(code).hexdigest() != pin:
    raise RuntimeError("StatSide download could not be verified")
setup = {"__name__": "statside_setup"}
exec(compile(code, "StatSide setup", "exec"), setup)
setup["main"]("install")
END PROGRAM.
```

采用这种方式无需手动下载 ZIP 或操作 PowerShell。[安装、升级与撤销说明](docs/installation.md#中文说明) · [从源码注册](#从源码运行)

1. 注册成功后，在 SPSS 打开练习数据或研究数据副本。若安装提示需要重启，请保存工作后再重启 SPSS。
2. 在空白语法窗口输入 `STATSIDE.`，末尾是英文句点。只选中这一行，按 **Ctrl+R**。
3. 在 `>` 后输入 `1` 留在语法编辑器，或输入 `2` 打开独立终端。首次设置模型时选**跳过**即可离线使用。
4. 确认计分、缺失值、样本和组序。筛选条件未解决时，[`/check` 会停下并提示不要沿用旧结果](docs/syntax-blocked.png)。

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
| `/check` | 查看原问题、原表名称、预计人数和原表人数，以及可用的组序和检验行说明 |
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

## 版本与许可 · Release and license

[版本说明](CHANGELOG.md) · [开发与打包](docs/development.md) · [反馈问题](https://github.com/Wise-Zhi/StatSide/issues)

本版公开源码供查阅，尚未指定项目级许可证。反馈时请用模拟数据，移除密钥、真实答卷、路径和身份信息。
