# RSS 追更订阅

作者　一颗糖

[使用说明](src/README.md) · [蜜柑历史订阅导出工具](mikan-export-v0.1.5.html)

在 TgtoDrive 的「实用工具 → 我的插件」导入发行 ZIP。升级时保留原插件和持久卷，插件 ID 为 mikan-rss。

## v0.1.7 源码更新

个人 RSS 免登录追番。沿用已有记录，支持蜜柑新旧公开单集页、Public API v1、订阅内封面及周播信息。停止蜜柑账号同步，保留旧会话清除入口。海报只使用蜜柑来源，库存匹配只查 TTD 已有数据，115 严格预检改为本地核对，不主动查询 TMDB。自检增加当日请求分类计数。

后台分批检查订阅和 115 移交。侧栏遇到 PLUGIN_BUSY 时保留上次结果，自动重试读取。库存核对使用 TTD 的完整季内缺号，按有效已播对照补充明确集号，支持分批核对。配置路径见[自动同步和核对](src/README.md#自动同步和核对)。

源码验证覆盖 Python 3.13 的 112 项测试、Chrome 四种屏宽模拟交互和蜜柑导出模拟。已使用蜜柑公开单集验证新版解析和封面地址获取。尚未联调真实 TTD、Emby、115 或个人 RSS。OpenAPI 未完整定义官方已播对照的逐季字段，无法识别时不据此推算集号。

v0.1.7 发布包已完成解压回归，112 项 Python 测试和四种屏宽的 Chrome 模拟交互通过。安装包 117,452 字节，SHA-256 见 [SHA256SUMS](SHA256SUMS)。

## v0.1.6 源码更新

新增新手设置、追更方式、脱敏自检、偏好模板及备份、改名预览、紧凑视图和任务时间线。批量偏好按字段更新，跨页筛选分批提交，核对与继续改名分开。归档和隐藏不删除去重记录。仅记录真实发生过的阶段，TTD 整理和 Emby 入库分别展示。

本次直接针对源码验证，Python 3.13 共 102 项测试通过。Chrome 在 360、1280、1680、2100 像素宽度通过模拟交互测试，包含 515 条任务分批中止。蜜柑导出模拟通过。尚未连接用户实际 TTD、蜜柑、115 或 Emby 环境。已通过 v0.1.6 ZIP 解压回归，发布包摘要见 SHA256SUMS。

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
