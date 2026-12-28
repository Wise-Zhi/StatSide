# Install StatSide in SPSS on Windows

[English quick start](../README.md#quick-start) · [Upgrade or remove](#upgrade-or-remove) · [中文说明](#中文说明) · [升级与撤销](#升级与撤销)

**v0.2.1 public pre-release · Windows x64.** Use a licensed copy of IBM SPSS Statistics with its Python 3 components. [Live checks](evidence.md#when-the-provider-cannot-answer) used SPSS 27. Other versions need verification.

1. If you have an existing registration, [check the upgrade steps](#upgrade-or-remove) first. StatSide leaves conflicting registrations in place.
2. Paste the [installation block](install.sps) into a blank SPSS Syntax Editor. Select everything from `BEGIN PROGRAM Python3.` through `END PROGRAM.` and press **Ctrl+R**. Stay online and keep SPSS open until you see the result.
3. After registration, save your work and restart SPSS if prompted. For later sessions, start SPSS yourself. In a new syntax window, type `STATSIDE.` including the period. Select **only that line** and press **Ctrl+R**. Enter `1` for the Syntax Editor (recommended) or `2` for the terminal.

**Both views require a working online model and a valid API key for AI chat.** Choose a provider and confirm the model in setup or with `/model`. Enter your key only in setup. If the key is rejected, quota runs out or the connection fails, StatSide refuses to run the analysis. There is no offline mode. SPSS computes the statistics locally. [Review data sharing and potential charges](../README.md#privacy-and-interpretation) before opening research data.

## What runs

The block checks the SHA-256 digest of the [v0.2.1 installer](https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.2.1/docs/install-0.2.1.py) before running it. The installer verifies selected files from the [tagged source](https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.2.1.zip) and the pinned uv wheel and executable. It prepares a private Python 3.12 environment using `uv.lock` and runs a local self-test without your research data or API key. The first download can take several minutes and use hundreds of MB.

- Keep `%LOCALAPPDATA%\StatSide\0.2.1` in place while registered. Setup registers `STATSIDE.py` and `STATSIDE.xml` in `%LOCALAPPDATA%\IBM\SPSS\Statistics\<major version>\extensions` for the current user and SPSS version.
- If a download or verification fails, check access to GitHub, Python releases and PyPI. Keep the verification steps intact. [Manual source setup](../README.md#from-source) is an alternative if your institution restricts downloads from SPSS.

## Upgrade or remove

Close StatSide and back up the existing registration. Use the original installation method for each SPSS profile. Leave unfamiliar or modified extensions in place until you identify them.

- **Installed in SPSS.** Open the matching installation block for [v0.1.2](https://github.com/Wise-Zhi/StatSide/blob/v0.1.2/docs/install.sps), [v0.2.0](https://github.com/Wise-Zhi/StatSide/blob/v0.2.0/docs/install.sps) or [v0.2.1](install.sps). Change only `setup["main"]("install")` to `setup["main"]("unregister")` in a copy. Run the entire block online in that SPSS version. After successful removal, restart SPSS. To upgrade, run the unmodified [v0.2.1 block](install.sps).
- **Registered from source.** Exit SPSS and run `uv run --locked statside --unregister` in the original project folder before switching installations.

Unregistering keeps data, settings and the runtime. Remove a version folder only after all SPSS profiles using it are unregistered. Update any custom menu shortcuts after upgrading.

The [v0.1.2 installer](install-0.1.2.py) used `%LOCALAPPDATA%\StatSide\0.1.2`. That installation was tested with SPSS 27 and its bundled Python 3.8.2.

## 中文说明

**v0.2.1 公开预发布版 · Windows x64**。需要已授权的 IBM SPSS Statistics 和随附的 Python 3 组件。[联网实测](evidence.md#中文核验说明)使用 SPSS 27，其他版本仍需验证。

1. 已有注册时先看[升级与撤销](#升级与撤销)。安装程序遇到冲突会停止，保留原注册。
2. 新建空白 SPSS 语法窗口，粘贴[首页安装语法](../README.zh-CN.md#第一次使用)。从 `BEGIN PROGRAM Python3.` 到 `END PROGRAM.` 全部选中，按 **Ctrl+R**。保持联网，等 SPSS 显示安装结果。
3. 注册成功后，如提示重启，请先保存工作并重启 SPSS。以后使用时，请自行启动 SPSS。在新语法窗口输入 `STATSIDE.`，保留英文句点。**只选中这一行**，按 **Ctrl+R**。推荐输入 `1` 留在语法编辑器，也可输入 `2` 打开独立终端。

**两种界面的 AI 对话都需要可用的在线模型和有效的 API Key。** 首次设置时或用 `/model` 选择服务并确认模型。只在设置流程中填写密钥。密钥无效、额度耗尽或未连接模型时拒绝分析，没有离线模式。统计量由本机 SPSS 计算。使用研究数据前，请先了解[数据传输和计费](usage.md#模型与数据)。

安装语法校验 [v0.2.1 安装脚本](install-0.2.1.py)的 SHA-256 后再执行。脚本核验指定源码文件和 uv，准备独立的 Python 3.12 环境并运行本机自检。自检无需研究数据或密钥。首次下载可能需要几分钟，流量可达数百 MB。

- 程序位于 `%LOCALAPPDATA%\StatSide\0.2.1`，注册期间请勿移动。安装程序在当前用户所用的 SPSS 版本下注册 `STATSIDE.py` 和 `STATSIDE.xml`。
- 下载或校验失败时，请检查能否访问 GitHub、Python 发布站点和 PyPI。保留校验步骤。若所在机构限制 SPSS 下载，可按[源码说明](../README.zh-CN.md#从源码运行)手动注册。

### 升级与撤销

先退出 StatSide，备份已有注册。按原安装方式撤销注册。遇到来源不明或自行修改过的扩展，请先确认其用途。

- **在 SPSS 中安装的版本**请使用原版本的安装语法。打开 [v0.1.2 存档](https://github.com/Wise-Zhi/StatSide/blob/v0.1.2/docs/install.sps)、[v0.2.0 存档](https://github.com/Wise-Zhi/StatSide/blob/v0.2.0/docs/install.sps)或 [v0.2.1 安装语法](install.sps)，在副本中只把 `setup["main"]("install")` 改为 `setup["main"]("unregister")`。在对应版本的 SPSS 中联网运行整段语法，撤销成功后重启 SPSS。升级时再运行未经修改的 [v0.2.1 安装语法](install.sps)。
- **从源码注册的版本**请先退出 SPSS，在原项目目录运行 `uv run --locked statside --unregister`，再切换安装方式。

撤销注册会保留程序、数据和设置。只有所有使用该目录的 SPSS 版本都撤销注册后，才可手动移除对应版本目录。升级后请更新自定义菜单指向的文件。

[v0.1.2 安装脚本](install-0.1.2.py)使用的目录为 `%LOCALAPPDATA%\StatSide\0.1.2`。该版安装实测环境为 SPSS 27 和随附的 Python 3.8.2。
