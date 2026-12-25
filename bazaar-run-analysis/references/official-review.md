# 官网抓取分析

在统一页面的「抓取分析」填写局号、官网战绩链接或分享链接。默认填入本机最近结算的局号。页面通过本机后台服务读取 BazaarPlusPlus，成功后覆盖 `数据\官网复盘.json`。页面立即显示结果，现有归档任务会将它写回统一 HTML。当前账号尚未登录时，官网返回的状态会显示在表单下方。

从技能目录也可运行以下命令。`latest` 取官网列表中最近结算的一局，指定局号或链接时只查该局。

~~~powershell
& "$HOME\巴扎精通录\.venv\Scripts\python.exe" -X utf8 -B .\scripts\dashboard.py fetch latest
& "$HOME\巴扎精通录\.venv\Scripts\python.exe" -X utf8 -B .\scripts\dashboard.py fetch https://bazaarplusplus.com/r/分享码
& "$HOME\巴扎精通录\.venv\Scripts\python.exe" -X utf8 -B .\scripts\dashboard.py fetch 完整局号 --file 官网评价.json
~~~

个人复盘使用专用 Chrome 的已有登录会话，分享链接使用站方公开接口。用户主动要求登录时可加 `--login`。只有用户明确要求用当前官网标签页时才加 `--active-tab`，它会临时切换日常浏览器的页面。后台更新使用专用会话或站方分享，保留用户正在使用的窗口。

逐条遍历官网评价的 `c` 数组，列出全部 `dw < 0` 的步骤，按跌幅降序、同幅按日和小时排序。同小时多步分别保留，小时显示为 `h+1`。实选和已评分的 AI 一选使用同屏下标 `p`、`r`。起点为 `wr`，终点按站方口径限制在 0% 至 100%，另列原始跌幅。缺失变化值的步骤单计。站方标签、可对应具体步骤的理由和原始链接随结果保留。选项缺中文名时保留站方 ID，玩家战的下跌不推断为操作失误。
