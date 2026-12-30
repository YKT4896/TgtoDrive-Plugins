# v0.1.10 功能对照

基线为 [AniNest 735aa0f](https://github.com/1010323691/AniNest/tree/735aa0fd1cf0799e2a08636cbab131a1a0f2fcfd/src/features) 资源库模式和本地 aed3e38。按功能对照实现，保留原插件布局、样式和原生控件，不引入桌面代码与静态资源。

| 原版页面及组件 | 插件入口和验收要点 |
| --- | --- |
| discovery / discovery-page、hero | 发现番剧，季度和搜索共用海报网格，资料来源可切换 |
| schedule / schedule-page | 新番日历按星期筛选、追番日历看已订阅节目 |
| anime / anime-page、mobile-detail、summary | 简介展开原名、日期、评分、关联作品，手机单列详情 |
| anime / episode-grid、subscription-panel | 剧集管理、季集修正、范围、选源与等待、锁定、订阅来源 |
| library / library-page、library-item-page | 追更墙、筛选、批量、归档、库存核对和分集状态 |
| download / download-page、held-downloads | 任务中心，TTD 受理、115 暂存、整理、异常重试 |
| settings / settings-page、mobile-settings、data、notification、enhance、sync | 追更设置、资源站、备份、缺集提醒、资源筛选、手动同步及定时检查 |
| mode / mode-setup、onboarding、source-alert | 新手设置，检查连接、保存位置、站点、预设及失败重试 |
| auth、login-guide、online、danmaku、player、updater、whats-new | 账号、播放、弹幕、桌面更新不在追番插件范围，使用 TTD 管理安装和更新 |

后端对照 providers/bangumi、bangumi_data、sites、subscription、scheduler。以编号关联，严防不同季度误合并。只通过 TTD.call 访问后端，TTD 库存、离线任务与整理沿用已验证路径。
