# 一颗糖的 TgtoDrive 插件合集

这里集中发布我为 TgtoDrive（TTD）制作的免费插件。每款插件都有独立的使用教程、源码和安装包。

[插件目录](#插件目录) · [安装指南](#安装指南) · [提建议或反馈问题](https://github.com/YKT4896/TgtoDrive-Plugins/issues/new/choose)

## 插件目录

点击插件名查看使用教程，点击版本号下载安装包。首次使用整理增强时，请先预览文件名和回送目录。

| 分类 | 插件与教程 | 主要用途 | 版本与下载 |
| --- | --- | --- | --- |
| 影视整理 | [整理增强](plugins/media-rescue/) | 检测 115 未识别影片，页面内检测、预览、确认执行；支持自定义命名模板、批量确认与撤销改名。 | [0.1.0 ZIP](https://github.com/YKT4896/TgtoDrive-Plugins/releases/download/media-rescue-v0.1.0/media-rescue-v0.1.0.zip) |
| 番剧订阅 | [番剧追更](plugins/rss-follow/src/README.md) | 通过资源站和备用 RSS 追番，核对库存、筛选资源并转存到 115。 | [0.1.21 ZIP](https://github.com/YKT4896/TgtoDrive-Plugins/releases/download/rss-follow-v0.1.21/rss-follow-v0.1.21.zip) |

首次使用番剧追更，请在「资源管理 → 批量导入」添加资源站或 RSS。只想查看结果时，选择「同步订阅」。升级请保留原插件和持久卷。

## 安装指南

任选一种方式安装即可。

### 从插件市场安装

1. 在 TgtoDrive 打开 **实用工具 → 我的插件 → 插件市场 → 来源设置**。
2. 新增来源，在仓库栏粘贴下面这一行，分支填 `main`，目录文件填 `plugins.json`。

   ```text
   YKT4896/TgtoDrive-Plugins
   ```

3. 保存并刷新。选中该来源，核对插件名称、作者和依赖，确认信任后安装。

### 手动导入 ZIP

1. 从上方插件目录下载对应的 ZIP，保留压缩包原样。绿色 Code 按钮下载的是整个仓库，无法直接导入。
2. 打开 **实用工具 → 我的插件 → 导入插件**，选择下载的文件，确认信任后按插件教程完成设置。

## 反馈与安全

[提交问题或建议](https://github.com/YKT4896/TgtoDrive-Plugins/issues/new/choose)时，请遮住截图和日志中的私人订阅链接、令牌、Cookie 及网盘信息。

[浏览源码目录](plugins/) · [查看市场索引](plugins.json)

本合集由一颗糖独立维护，与 TgtoDrive 官方无关。请遵守相关服务条款，仅处理有权使用的内容。
