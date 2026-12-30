# RSS 追更订阅

作者　一颗糖

[使用说明](src/README.md) · [蜜柑历史订阅导出工具](mikan-export-v0.1.5.html)

在 TgtoDrive 的「实用工具 → 我的插件」导入发行 ZIP。升级时保留原插件和持久卷，插件 ID 为 mikan-rss。

## 开发与验证

使用 Python 3.13、Node.js、Playwright 和 Chrome。确保 Node.js 可以加载 playwright。在仓库根目录直接运行源码测试，参数 src 指向插件目录。

~~~sh
python -B -X utf8 test_rss_zip.py src
python -B -X utf8 test_rss_v012.py src
python -B -X utf8 test_rss_v013.py src
python -B -X utf8 test_rss_v016.py src
node test_rss_page.cjs src
node test_mikan_export.cjs
~~~

明确要求打包后才运行 build_rss_zip.py。构建脚本从 src 按清单打包到 dist，解压后运行 Python 测试和页面测试。仅在全部通过后交付。

## 版本与回退

v0.0.1 至 v0.1.5 的标签依据原始交付 ZIP 逐版恢复，仅包含当时发布的插件文件和仓库配置。SHA256SUMS 记录原包摘要。重新压缩时文件时间可能导致 ZIP 摘要变化。

可用 git worktree add --detach local/restore-v0.1.5 v0.1.5 单独查看旧版。恢复源码前先保存当前改动，再用 git restore --source=v0.1.5 -- src 并测试、提交。回退代码不会回退运行数据库，降级前应备份持久卷并核实兼容性。
