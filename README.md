# 大巴扎分析 · bazaar-run-analysis

这是一个在 Windows 上复盘《大巴扎》（The Bazaar）的 Codex 技能。它读取本机战绩，把对局路线、商店选择和每天的攻防表现汇总到一张网页里。想知道换个摆位能不能赢，也可以把阵容放进离线计算器，比较换位前后的伤害、护盾和回血。

**[下载 Windows 版 ZIP](https://github.com/Whenix/bazaar-run-analysis/archive/refs/heads/main.zip)**。解压后直接打开 `BazaarCalc\大巴扎伤害计算器.html`，可以按名称试摆。公开包不含卡图、技能图标和截图识别数据。需要看图或导入截图时，请按下面的步骤安装。

## 安装技能

1. 在 Windows 上安装 Codex 和 64 位 Python 3.11 或更高版本。
2. 在 Bazaar++ 中找到「游戏资产」。如果已经显示「与游戏一致」，可以直接安装。否则先点「重新生成」，等生成完成。
3. 解压整个 ZIP，双击根目录的 `安装.cmd`。首次安装需要联网下载 Python 依赖和自动试算用的 Chromium。安装器会从本机 Bazaar++ 缓存读取图片，按模板 ID 生成带图的离线计算器。
4. 看到「安装完成」后重启 Codex，在新对话中输入「用 $bazaar-run-analysis 打开离线计算器」。也可以直接打开 `%USERPROFILE%\巴扎精通录\BazaarCalc\大巴扎伤害计算器.html`。

技能、归档脚本和计算器配套使用。只复制 `SKILL.md` 会缺少运行文件。安装位置、游戏目录设置和版本更新步骤见[安装说明](安装说明.txt)。

## 自检和更新卡图

遇到缺图、找不到战绩或游戏目录不对时，双击 `%USERPROFILE%\巴扎精通录\BazaarCalc\环境自检.cmd`。它会检查 Python 依赖、游戏目录、战绩库、游戏缓存和计算器图片数量，不会登录、联网或修改战绩。

游戏更新后，先在 Bazaar++ 重新生成游戏资产，再双击 `%USERPROFILE%\巴扎精通录\BazaarCalc\更新卡图.cmd`，重新打开安装目录中的计算器。首次生成后，后续更新只处理有变化的图片和识图数据。没有变化就保留原页面。物品数值和模拟规则随技能版本更新。

安装器读取 `%LOCALAPPDATA%\BazaarPlusPlusInstaller\card-catalog\index.json` 和对应的 WebP 文件。缓存缺失时仍可安装，首次使用无图版时只能手动试摆。个别文件缺失时优先保留上次生成的图片。图片生成后内嵌在本机 HTML 中，断网也能用。

## 保存和对比阵容

在物品图鉴输入 `杜利 射线 武器`，可以同时按英雄、类型和效果筛选。也可以输入商人、物品名、英文名或占格数，例如 `安德 1格`。技能搜索同样支持组合关键词，例如 `杜利 护盾`。

点击摆盘下方的「阵容文件」，即可导出或导入 JSON。文件保存上阵物品、顺序、尺寸、附魔、背包、技能启用状态、快照和战斗设置，不包含卡图、局号和实战时间线。导入会替换当前摆盘，文件损坏时保留原阵容。逐日试摆导出后按普通阵容模拟。

当前页面可连续撤销 30 步。使用 `Ctrl+Z` 撤销，`Ctrl+Y` 或 `Ctrl+Shift+Z` 重做。在输入框里编辑文字时保留浏览器原有快捷键。刷新页面会清空撤销记录。

## 复盘第一局

先用 BazaarPlusPlus 记录一局完整结算，再告诉 Codex「用 $bazaar-run-analysis 更新战绩」。生成的首页在 `%USERPROFILE%\巴扎精通录\大巴扎分析.html`。如果没有找到游戏，把包含 `TheBazaar.exe` 的文件夹路径写入 `%USERPROFILE%\巴扎精通录\游戏目录.txt`，再更新一次。

可以接着这样问。

- 用 $bazaar-run-analysis 复盘最近一局的最后一战，看看我输在伤害还是防御。
- 用 $bazaar-run-analysis 看最近 50 局杜利排位，第 8 天赢下对战通常需要多少 DPS？
- 用 $bazaar-run-analysis 按这张截图试摆，交换左右两件物品，对比击败时间和承伤。

当前版本收录北京时间 2026 年 12 月 22 日 23 时起开局的对局。逐日攻防需要杜利排位回放，十胜阵容图册需要终战开场快照和本机游戏素材。缺少记录时，统计只覆盖可用样本。

在「路线复盘」的对局收录框里输入 `杜利 9胜`，可以继续加核心名、日期或局号片段。只剩一局时按回车即可打开。切到「抓取分析」会带入所选局号，再回到路线时仍是同一局。

在「逐日攻防」选择对照范围和对照方，可以看每天的胜率、攻防中位数、与个人胜场的差值和回放缺失原因。「导出 CSV」会保存当前对照结果，方便用 Excel 比较。

## 看一局是怎么输的

打开「路线复盘」里的「对战速览」，勾选「只看败场」，点某一天回到当天路线。玩家战里可以展开对手上阵物品和双方技能，也能看到我方相较前一天的换位、换件、品级和附魔变化。只有连续两天都有可识别的开场记录才比较实物。

回放完整时，页面列出双方的 DPS、每秒防御、整场防御和我方差值。先看「2 秒内最大净失血」定位血量骤降的时间，再回到战斗记录核对技能和出手。净失血按生命条计算，包含沙暴、自伤和生命上限变化，不能直接当成对手造成的伤害。

## 看十胜阵容怎样成型

在「Meta 图册」搜索 `冲锋枪 护盾 -冰锥`，可筛出同时含有前两个关键词、排除冰锥的阵容。加上 `D12` 可以限定第 12 天拿到十胜的对局。

| 想知道什么 | 从哪里看 |
| --- | --- |
| 终战的十格如何摆放，哪些牌更早上阵 | 点「站位与成型」。初见日取第一次有记录的玩家战开场，可能晚于拿牌日。 |
| 同样的核心还有哪些常用搭配 | 先选核心，再展开「查看常见搭配」。点物品或技能可继续缩小范围。 |
| 哪些十胜局和这一套接近 | 点「找相似」。按非核心物品交并比列出前三局，重复装备逐件计数。 |
| 两套阵容具体差在哪 | 先选「加入对比」，再点另一局的「与 A 对比」，查看各自独有的牌、共同技能及品级和附魔差异。 |

图册只收录十胜局。搭配比例表示筛选后的十胜终盘里有多少局带了这张牌，不代表选到这张牌后的胜率。

## 数据和隐私

战绩库、生成的战报和浏览器登录状态留在本机。生成战绩页后，官网评价服务在 `127.0.0.1:47631` 接收页面请求。查询官网评价会访问 BazaarPlusPlus，个人评价可能需要在专用 Chrome 窗口登录。安装器不会注册计划任务。

提交问题时请用虚构局号和最小示例。请勿上传安装后生成的带图 HTML、游戏资产缓存、战绩数据库、战报、登录信息或含有个人信息的截图。

## 维护和测试

[技能入口](bazaar-run-analysis/SKILL.md)列出了各项分析的用法。[归档程序](bazaar-run-analysis/archive/scripts/)负责收录和发布战报，[计算器源码](BazaarCalc/src/)和[测试样例](BazaarCalc/tests/)用于核对模拟结果。独立 HTML 内嵌了脚本和素材，修改源码后需要另行核对打包页面。

在仓库根目录用 PowerShell 运行下面的命令行测试。Python 用安装器创建的环境，Node.js 需支持 JSON 模块导入属性。

```powershell
$python = "$HOME\巴扎精通录\.venv\Scripts\python.exe"
& $python -X utf8 -B -m unittest discover -s .\bazaar-run-analysis\tests\coach
& $python -X utf8 -B -m unittest discover -s .\bazaar-run-analysis\archive\tests -p test_sync_history.py
node --test .\BazaarCalc\tests\skills.test.mjs
node --test .\bazaar-run-analysis\archive\tests\duel.test.mjs .\bazaar-run-analysis\tests\album\analysis.test.mjs
& $python -X utf8 -B -m unittest discover -s .\bazaar-run-analysis\tests\album -p test_analysis.py
```

以下测试用安装时下载的无头 Chromium 在断网环境中打开本地页面，使用虚构战绩和示例阵容。

```powershell
& $python -X utf8 -B -m unittest discover -s .\BazaarCalc\tests
& $python -X utf8 -B -m unittest discover -s .\bazaar-run-analysis\tests -p test_offline_dashboard.py
& $python -X utf8 -B -m unittest discover -s .\bazaar-run-analysis\archive\tests -p test_archive_picker.py
```

这是非官方玩家工具。计算器中的游戏数据来自游戏缓存和 BazaarPlusPlus。卡图和技能图标由 Bazaar++ 从用户本机的游戏文件生成，游戏内容归 Tempo 所有。
