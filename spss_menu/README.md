# 在 SPSS 菜单里启动 StatSide

[中文首页](../README.zh-CN.md) · [使用指南](../docs/usage.md) · [升级与撤销](../docs/installation.md#升级与撤销)

[在 SPSS 中安装](../README.zh-CN.md#第一次使用)后，请自行启动 SPSS，在空白语法窗口输入 `STATSIDE.`，只选中这一行，按 **Ctrl+R**。看到两个选项后，推荐输入 `1` 留在语法编辑器，输入 `2` 可打开独立终端。以后也可从数据编辑器或输出查看器的菜单启动。

菜单只负责启动助手。两种视图都需要可用的在线模型和有效的 API Key。旧版未设置密钥时，请用 `/model` 重新配置。未连接模型时拒绝分析，没有离线模式。统计量由本机 SPSS 计算。

## 添加一个菜单项

1. 在希望使用的 SPSS 窗口中点 **视图 → 菜单编辑器**，展开要放置入口的菜单，例如“分析”。
2. 选中新项目下方的菜单项，点**插入项**。名称填 `StatSide`，文件类型选**命令语法文件**。
3. 点**浏览**，选择 `StatSide.sps` 并确认。请按安装方式定位文件。
   - SPSS 内安装使用 `%LOCALAPPDATA%\StatSide\<版本>\spss_menu`。
   - Windows 安装程序使用 `%LOCALAPPDATA%\Programs\statside\menu`。
   - 手动注册使用源码项目的 `spss_menu` 目录。
4. 用模拟数据试点菜单。想直接进入语法编辑器时，可改绑 `Editor.sps`。升级后请检查菜单是否仍指向旧目录。

| 菜单文件 | 等效命令 | 效果 |
| --- | --- | --- |
| [StatSide.sps](StatSide.sps) | `STATSIDE.` | 新会话先在 SPSS 内选界面。已有会话尝试回到原窗口 |
| [Editor.sps](Editor.sps) | `STATSIDE EDITOR.` | 直达语法编辑器 |
| [Terminal.sps](Terminal.sps) | `STATSIDE TERMINAL.` | 直达独立终端 |

SPSS 的自定义工具栏也能运行命令语法文件，可指定同一个 `.sps` 文件。不同窗口和版本可能需要分别配置。仅需运行一个本地命令文件，无须为菜单设置数据转发。调整菜单后请保留安装目录中的文件原样。卸载时在 SPSS 的菜单编辑器或工具栏设置中手工移除自定义项。

参见 [IBM SPSS Statistics 27 Core System User’s Guide，第 191 页起](https://public.dhe.ibm.com/software/analytics/spss/documentation/statistics/27.0/en/client/Manuals/IBM_SPSS_Statistics_Core_System_User_Guide.pdf#page=201) 中的 Menu Editor 与 Customizing Toolbars。
