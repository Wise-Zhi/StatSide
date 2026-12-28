# Install StatSide in SPSS on Windows

[English quick start](../README.md#quick-start) · [中文说明](#中文说明)

## What runs

**This source checkout is unreleased.** Follow [source setup](../README.md#from-source) on Windows x64 with licensed SPSS and its Python 3 components. Registration is per user and per SPSS version. Earlier live checks focused on SPSS 27. Other versions need verification.

Downloading dependencies requires internet access. The installation self-test runs locally without a model, key or research data. Open SPSS and run `STATSIDE.` in a new syntax window. Choose `1` for the editor or `2` for the terminal.

**AI chat requires an online model.** If you previously used StatSide without a key, configure the provider, API key and model in setup or with `/model`. If setup is incomplete, the key is rejected, the quota runs out or the connection fails, analysis pauses. StatSide does not switch to local rules. SPSS computes the statistics on your computer.

## Troubleshooting and removal

- **Existing command.** A different or modified registration is left alone. Back it up and unregister it using the original installation before switching. For a source checkout, run `uv run --locked statside --unregister` in the original project directory. Do not use the source and in-SPSS installations at once.
- **Source setup.** If dependencies fail to download, check access to the required Python packages. Keep the checkout and its environment in place while registered.

### Existing v0.1.2 installations only

The [installation block](install.sps) downloads the [v0.1.2 installer](install-0.1.2.py) from GitHub and checks its SHA-256 digest. The installer verifies selected source files and the pinned uv wheel and executable, sets up Python 3.12, runs a local self-test and registers two extension files. The original installation was tested on SPSS 27 with Python 3.8.2. This block cannot install the unreleased changes.

- **Installation directory.** The runtime is in `%LOCALAPPDATA%\StatSide\0.1.2`. Do not move it. Each SPSS profile uses `%LOCALAPPDATA%\IBM\SPSS\Statistics\<major version>\extensions\STATSIDE.py` and `STATSIDE.xml`.
- **Remove a v0.1.2 registration.** Close StatSide. In the [installation block](install.sps), change only `setup["main"]("install")` to `setup["main"]("unregister")`. Run the whole block again, then restart SPSS. This fetches the same checked installer and keeps your runtime, data and settings. Remove the version folder manually only after all profiles using it are unregistered. Keep your research files elsewhere.

## 中文说明

**当前源码尚未发布。** 在 Windows x64 上使用已授权的 SPSS 和随附的 Python 3 组件，按[源码说明](../README.zh-CN.md#从源码运行)注册。注册按用户和 SPSS 版本分别进行。以往实测以 SPSS 27 为主，其他版本尚待验证。

首次下载依赖需要联网。安装自检在本机运行，无需研究数据、模型或密钥。打开 SPSS 后，在空白语法窗口运行 `STATSIDE.`。输入 `1` 留在语法编辑器，输入 `2` 切换到终端。

**AI 对话必须连接在线模型。** 旧版无密钥的用户请在首次设置时或用 `/model` 重新配置服务、API Key 和模型。未配置、Key 错误、额度用完或断网时暂停分析，不会转用本地规则。统计量由本机 SPSS 计算。

- **旧版冲突。** 检测到不同版本或自定义的同名扩展时会停止。请先备份原注册，按原安装方式撤销。源码版可在原目录运行 `uv run --locked statside --unregister`。不要混用两套注册。
- **源码安装。** 如依赖下载失败，请检查能否访问所需的 Python 软件源。注册期间请保留源码目录和虚拟环境。

### 仅适用于已安装的 v0.1.2

[旧版安装语法](install.sps)从 GitHub 下载并校验 [v0.1.2 安装脚本](install-0.1.2.py)。脚本核验指定源码文件和 uv，准备 Python 3.12 环境，运行本机自检并注册两个扩展文件。旧版安装实测环境为 SPSS 27 和随附的 Python 3.8.2。该语法无法安装当前未发布的改动。

- **撤销 v0.1.2 注册。** 退出 StatSide。将[旧版安装语法](install.sps)中最后的 `setup["main"]("install")` 改为 `setup["main"]("unregister")`，联网运行整个代码块，再重启 SPSS。撤销只处理该版本拥有的注册文件，保留程序、数据和设置。
- **运行目录。** 程序位于 `%LOCALAPPDATA%\StatSide\0.1.2`。注册期间请勿移动。只有所有使用它的 SPSS 版本都撤销注册后，才可手动移除该版本目录。
