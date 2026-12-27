# Install StatSide in SPSS on Windows

[English instructions](../README.md#quick-start) · [中文说明](#中文说明) · [Review the installer](install-0.1.2.py)

## What runs

On Windows x64 with licensed SPSS and Python 3 integration, open a new syntax window and run the [complete installation block](install.sps). We tested SPSS 27 with its bundled Python 3.8.2. Other versions need verification. Registration is per user and per SPSS version. This project has no IBM affiliation.

The block downloads a specific installer from GitHub and checks the SHA-256 value in the block before running it. The installer checks the selected source files and a pinned uv wheel and executable. uv installs a separate Python 3.12 environment and resolves build requirements. The project uses `uv.lock` for its runtime dependencies. The first run can download hundreds of megabytes, including a model runtime used by the optional provider integration. Installation uses an internet connection even if you later skip the model.

The installer runs an offline self-test and registers two extension files in the current user's SPSS profile. It does not need to read a research dataset or an API key. It does not start a second copy of SPSS. If in-session activation is unavailable, save your work and restart SPSS. Then run `STATSIDE.` in a new syntax window. Choose `1` for the editor or `2` for the terminal.

## Troubleshooting and removal

- **Existing command.** A different or modified registration is left alone. Back it up and unregister it using the original installation before switching. For a source checkout, run `uv run --locked statside --unregister` in the original project directory. Do not use the source and in-SPSS installations at once.
- **Download or verification failure.** Check that GitHub, Python releases and PyPI are reachable. Use [manual source setup](../README.md#from-source) if your institution blocks remote installation in SPSS. Keep the verification code intact.
- **Installation directory.** The runtime is in `%LOCALAPPDATA%\StatSide\0.1.2`. Do not move it. Each SPSS profile uses `%LOCALAPPDATA%\IBM\SPSS\Statistics\<major version>\extensions\STATSIDE.py` and `STATSIDE.xml`.
- **Remove this registration.** Close StatSide. In the [installation block](install.sps), change only `setup["main"]("install")` to `setup["main"]("unregister")`. Run the whole block again, then restart SPSS. This fetches the same checked installer and keeps your runtime, data and settings. Remove the version folder manually only after all profiles using it are unregistered. Keep your research files elsewhere.

## 中文说明

请在 Windows x64 上打开已授权的 SPSS。新建语法窗口，复制[首页安装代码](../README.zh-CN.md#第一次使用)，从第一行到 `END PROGRAM.` 全部选中后按 **Ctrl+R**。实测环境为 SPSS 27 和它自带的 Python 3.8.2，其他版本尚待验证。项目与 IBM 无隶属关系。

首次安装从 GitHub 和 Python 软件源下载指定版本、独立的 Python 3.12 环境、uv 和项目依赖，可能需要数百 MB 流量。即使之后只使用离线模板，安装也需要联网。代码会校验安装脚本、指定的源码文件和 uv，然后执行离线自检，在当前用户所用的 SPSS 版本下注册命令。安装不需要打开研究数据或填写模型密钥。

- **启动。** 安装不会另开 SPSS。看到注册成功后，在空白语法窗口运行 `STATSIDE.`。输入 `1` 留在语法编辑器，输入 `2` 切换到终端。如提示重启，请先保存工作。
- **旧版冲突。** 检测到不同版本或自定义的同名扩展时会停止。请先备份原注册，按原安装方式撤销。源码版可在原目录运行 `uv run --locked statside --unregister`。不要混用两套注册。
- **网络或校验失败。** 检查 GitHub、Python 发布站点和 PyPI 是否可达。也可使用[手动源码安装](../README.zh-CN.md#从源码运行)。请保留校验步骤。
- **撤销命令。** 退出 StatSide。将[安装语法](install.sps)中最后的 `setup["main"]("install")` 改为 `setup["main"]("unregister")`，联网运行整个代码块，再重启 SPSS。撤销只处理该版本拥有的注册文件，保留程序、数据和设置。
- **运行目录。** 程序位于 `%LOCALAPPDATA%\StatSide\0.1.2`。注册期间请勿移动。只有所有使用它的 SPSS 版本都撤销注册后，才可手动移除该版本目录。
