# 在 SPSS 菜单里启动 StatSide

[返回首页](../README.md) · [使用指南](../docs/usage.md)

[注册源码版命令](../README.zh-CN.md#从源码运行)后，先在空白语法窗口运行 `STATSIDE.`。能看到两个选项，就可以把这一步放进菜单。以后在数据编辑器或输出查看器中点一下菜单即可调用。

## 添加一个菜单项

1. 在希望使用的 SPSS 窗口中点 **视图 → 菜单编辑器**，展开要放置入口的菜单，例如“分析”。
2. 选中新项目下方的菜单项，点**插入项**。名称填 `StatSide`，文件类型选**命令语法文件**。
3. 点**浏览**，进入保留的源码目录下的 `spss_menu` 文件夹，选择 `StatSide.sps` 并确认。
4. 在模拟数据上试点菜单。在语法窗口的 `>` 后输入 `1` 或 `2` 并按回车。希望固定打开一个视图时，按下表改绑文件即可。

| 菜单文件 | 等效命令 | 效果 |
| --- | --- | --- |
| [StatSide.sps](StatSide.sps) | `STATSIDE.` | 新会话先在 SPSS 内选界面。已有会话尝试回到原窗口 |
| [Editor.sps](Editor.sps) | `STATSIDE EDITOR.` | 直达语法编辑器 |
| [Terminal.sps](Terminal.sps) | `STATSIDE TERMINAL.` | 直达独立终端 |

SPSS 的自定义工具栏也能运行命令语法文件，可指定同一个 `.sps` 文件。不同窗口和版本可能需要分别配置。仅需运行一个本地命令文件，无须为菜单设置数据转发。调整菜单后请保留安装目录中的文件原样。卸载时在 SPSS 的菜单编辑器或工具栏设置中手工移除自定义项。

参见 [IBM SPSS Statistics 27 Core System User’s Guide，第 191 页起](https://public.dhe.ibm.com/software/analytics/spss/documentation/statistics/27.0/en/client/Manuals/IBM_SPSS_Statistics_Core_System_User_Guide.pdf#page=201) 中的 Menu Editor 与 Customizing Toolbars。

## 仓库中的旧入口

以下入口只供维护和兼容性测试。安装程序不会替你启用。主聊天的模型选择、跳过设置和安全检查未必适用于旧入口。

- [open_statside.py](open_statside.py) 是旧侧边栏的脚本入口。需要保留源码目录结构、安装 uv 并能从 SPSS 的环境中找到它。先在工程根目录使用 `.\start.bat --browser` 准备可选依赖，再从 SPSS 的“运行脚本”选择该文件。它会启动一个独立窗口。
- [问AI.spe](../spss_ext/问AI.spe) 是旧版单次提问扩展，使用问答表单，把结果写入查看器。需要先从源码执行 `.\start.bat`，默认虚拟环境位于 `%USERPROFILE%\.statside\venv`。自定义环境时检查 [STATSIDE_ASK.py](../spss_ext/STATSIDE_ASK.py) 所指路径。旧扩展会在本地创建当前数据的临时副本，并单独读取 `STATSIDE_API_KEY`、`STATSIDE_API_URL` 和 `STATSIDE_MODEL`。只在模拟数据上测试。
