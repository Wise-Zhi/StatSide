# 开发、验证与发布

[中文首页](../README.zh-CN.md) · [安装与升级](installation.md#中文说明) · [使用指南](usage.md) · [独立数值复核](../validation/README.md) · [菜单文件](../spss_menu/README.md)

## 离线自检和测试

v0.2.1 公开预发布版支持[直接在 SPSS 中安装](../README.zh-CN.md#第一次使用)。[安装语法](install.sps)校验 [v0.2.1 安装脚本](install-0.2.1.py)后执行。脚本核验指定标签下的源码文件及 uv。开发时也可[从源码运行](../README.zh-CN.md#从源码运行)。

在 Windows x64 安装 [uv](https://docs.astral.sh/uv/)，从仓库根目录进入 PowerShell。源码主程序使用 Python 3.12。由 SPSS 加载的独立脚本需要兼容它附带的 Python，不要在这些脚本里引入主环境的包。

```powershell
uv sync --locked --python 3.12 --dev
uv run --locked statside --self-test
uv run --locked python -m pytest -q
uv run --locked --with scipy==1.17.1 python validation/run.py all
uv build --wheel
```

首次安装依赖时可能需要联网。已有缓存时可以在 `uv sync` 和 `uv run` 后加 `--offline`。自检使用中英文练习数据、问卷、SPSS 语法生成和 Office 文件读写，并检查模型运行组件是否存在。自检不调用模型，也不启动 SPSS。AI 对话需要联网和有效的 API Key，未连接模型时拒绝分析，没有离线模式。自动化测试包括模拟连接、Windows 界面和留存输出回放。图形测试需要 Windows 图形会话。

独立复核工具读取模拟答卷，重算统计值，再与留存的 OMS 表比较。日志和 CSV 写进 `build/validation/`。有效性、数值容差和重采样的范围见[验证说明](../validation/README.md)。这些文件来自同一组模拟答卷。涉及真实 SPSS 的 `tests/check_*.py` 需先审阅脚本，只在隔离的测试账户中使用模拟数据。

## 源码调试

先打开已授权的 SPSS，再执行下方任意一行。首次启动本机助手需读取用户配置。建议在一个独立的测试账户里使用模拟数据和专门的测试设置，不要把服务凭证写到仓库中。

```powershell
uv run --locked statside
uv run --locked statside --editor
uv run --locked statside --terminal
```

第一行在 SPSS 里选界面。另两行分别直达语法编辑器、独立终端。直接运行这三条命令不会自动注册扩展。需要在 SPSS 中调用时，请在源码根目录执行 `uv run --locked statside --register`。它把 `STATSIDE.xml` 和带启动路径的 `STATSIDE.py` 放到当前用户已有的 SPSS 扩展目录，遇到同名冲突时停止。移动或移除源码前在原目录执行 `uv run --locked statside --unregister`。`--ready` 仅用于打包后的程序。

以下 Windows 安装包构建与校验步骤供维护者使用。`install.ps1` 依赖单独发布的安装包。v0.2.1 的 SPSS 内安装使用上述安装语法。测试安装包请使用独立用户配置，避免同名扩展在安装或卸载时被替换或移除。

## 构建安装包

```powershell
uv run --locked python build_exe.py
```

默认产物在 `dist`。构建先制作应用目录，运行离线自检，再生成单文件安装程序与 SHA-256 清单。可以把额外目录作为 `build_exe.py` 的第一个参数。请检查打包目录中 `_internal\licenses\` 的第三方许可材料。自行确认项目源码、图标、示例、二进制依赖与再分发权后再公开发布。

## 校验安装包

将同一发行版本的两个文件下载到同一目录。在该目录中运行以下命令。对照发行说明中单独记录的摘要，确认来源可信。文件散列可以发现文件不一致，不能替代发布者签名。

```powershell
$exe = (Resolve-Path -LiteralPath '.\statside-setup.exe').Path
$expected = ((Get-Content -LiteralPath "$exe.sha256" -Raw).Trim() -split '\s+')[0]
$actual = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
if ($expected -notmatch '^[0-9a-fA-F]{64}$' -or $actual -ne $expected) {
    throw 'Checksum mismatch'
}
$actual
Get-AuthenticodeSignature -LiteralPath $exe | Select-Object Status, StatusMessage
```

如需检查打包内容而不改动开始菜单、扩展目录或卸载项，可在完成上述校验后**用同一个 PowerShell 窗口**继续执行。只解压到新目录，并通过 `--self-test` 验证。直接运行解压后的程序可能会重写当前用户的扩展路径。

```powershell
$dest = Join-Path $env:TEMP ("StatSide check " + [guid]::NewGuid())
$p = Start-Process -FilePath $exe -ArgumentList ('--to "' + $dest + '"') -WindowStyle Hidden -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "Extraction failed $($p.ExitCode)" }
$p = Start-Process -FilePath (Join-Path $dest 'statside.exe') -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "Self-test failed $($p.ExitCode)" }
Get-ChildItem -LiteralPath (Join-Path $dest 'menu')
```

## 在真实 SPSS 中验收

已有实测使用 SPSS 27，其他版本仍需验证。每个声称支持的版本都要记录 Windows、SPSS 版本、语言和显示缩放。保留失败样例及去标识后的输出。以下项目需要单独确认。

1. 在无旧设置的测试账户中打开 SPSS，运行完整安装语法。注册成功后，如提示重启，请先重启 SPSS。手动运行 `STATSIDE.`，输入 `1`，确认进入语法编辑器且未打开独立终端。另测 `2`、`/view`、`STATSIDE EDITOR.`、`STATSIDE TERMINAL.` 和已配置的菜单。
2. 选择可用的在线模型并配置有效的 API Key。用[模拟问卷](../sample/焦虑问卷_模拟.sav)按[练习步骤](usage.md)运行。对照查看器、`/check` 和 `/paper` 检查计分、每组人数、自由度与 p 值。再将报告中的数值定位到原表。
3. 用不同文件夹下的同名语法文件、另一个活动数据集、未保存的数据及已有语法笔记测试。助手不应改写无关文档。用中文输入法测试选字回车、长句、粘贴、切窗和缩放。
4. 将复现包解压到新目录，使用其中的语法和数据重新生成输出。各表的命令、变量、行列、数值和组别都要核对。仅图形、警告及无法解析的结果由人工复核。ZIP 中含数据，禁止直接分享真实受试者材料。
5. 测试重复安装和[从 v0.1.2 或 v0.2.0 升级](installation.md#升级与撤销)。确认冲突注册保持原样，按原方式撤销并重启 SPSS 后再安装新版。另测关闭助手、保留备份与偏好恢复。测试在线服务时，使用专用凭证、非敏感材料和受控额度，分别记录已验证的模型与日期。
6. 用模拟服务检查旧版无密钥设置、无效密钥、额度耗尽和断网。确认需要重新配置或重试时分析暂停，不使用本地规则继续分析，也不把上一题的结果当作本次结果。核对[双语网络提示](usage.md#模型与数据)。
7. 按[范围确认示例](sample-checks.md#如何确认相关分析的范围)检查部分二变量相关的预览。确认后，模拟在线模型与预览不一致，检查分析是否停止。对照本机 SPSS 原表核对 `/check` 和 Word。检查报告是否只汇总当前会话中设置相同的可用结果，单题测试先用 `/new`。

## GitHub 发布

- 仓库只包含源码、合成样本、测试、说明与锁文件。检查 `git status --short` 和 `git diff --cached --check`，逐项检查新增文件与历史提交。忽略规则不会保护已跟踪的文件。
- 新版本使用新标签和独立安装脚本。重新生成源码与安装脚本的校验值，核对安装语法、两份 README 和双语发布页。保留已发布的标签、脚本和校验值，包括 [v0.1.2 安装语法](https://github.com/Wise-Zhi/StatSide/blob/v0.1.2/docs/install.sps)和[原安装脚本](install-0.1.2.py)，以及 [v0.2.0 安装语法](https://github.com/Wise-Zhi/StatSide/blob/v0.2.0/docs/install.sps)和[原安装脚本](install-0.2.0.py)。
- StatSide 尚未指定项目级开源许可证。分发打包程序前请核对内嵌运行时、原生库及其许可文本、源码与重新链接材料。构建脚本收录发行包声明的许可文件，无法自动核实二进制内部的全部依赖。
- 如分发安装包，在 GitHub Releases 的同一个版本上传 `statside-setup.exe` 及 `statside-setup.exe.sha256`。发布页请标明预发布状态、签名情况、实机验收版本及限制。
- [安装脚本](../install.ps1)可以读取 GitHub 格式的 `origin`。也可显式传入 `-Repository '账号/仓库名' -Tag '实际发行标签' -VerifyOnly`，把示例替换成实际地址和标签。该选项只下载并校验，省略才会安装。请先审阅脚本。
- [持续集成配置](../.github/workflows/tests.yml)运行 Windows 测试、自检、离线对照和 wheel 构建。只有远端任务执行成功后才可宣称通过 GitHub CI。

## 目录与可选入口

| 位置 | 用途 |
| --- | --- |
| `src/statside/worker` | SPSS 扩展命令与会话连接脚本 |
| `src/statside/desk.py`、`term.py`、`display.py` | 会话、语法编辑器与独立终端显示 |
| `src/statside/plan.py`、`results.py` | 分析语法、计分、OMS 输出解析 |
| `src/statside/server.py`、`package.py` | 结果缓存、报告和复现包 |
| `tests/spss27`、`validation` | 留存输出与数值对照 |
| `spss_menu`、`spss_ext` | [菜单文件和旧版入口](../spss_menu/README.md) |
| `server` | 中转服务源码，供维护时查阅 |

旧侧边栏仅供兼容性测试。它使用独立进程，需单独检查在线模型设置和数据处理方式。
