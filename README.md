# 交我办网球场工具集

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Playwright 1.44+](https://img.shields.io/badge/playwright-1.44+-green.svg)](https://playwright.dev/python/)

`sjtu_tennis_toolkit` 是面向上海交通大学“交我办”网球场预约页面的本地工具集。浏览器扩展和 Python 工具均提供**空场监控**和**定时抢场**，其中定时抢场默认采用**接口直连（RSA + AES-GCM 加密提交）**，并保留**页面点击**作为备选与验证码/异常回退方案。

## 浏览器插件（Chrome / Edge，Windows / Mac）

扩展在浏览器侧边栏运行，复用当前浏览器的学校登录状态，无需安装 Python、Playwright 或本地服务。一次运行一种模式。关闭侧边栏后任务继续，运行期间请保持浏览器和预约标签页打开。

- **定时抢场**：默认使用「接口直连（推荐）」，支持在放场前预热、放场前 30 秒登录态检查、放场后加密直连提交与订单核实跳转；遇人工验证码或连续 3 次服务器错误时自动切回「页面点击」模式。
- **从源码安装（Chrome / Edge）** 在 GitHub 仓库首页选择 **Code → Download ZIP**，解压后在浏览器扩展管理页加载其中的 `extension/` 文件夹。
- **从 Chrome 网上应用店安装（Chrome）** 有安装权限的 Google 账号可以通过[商店页面](https://chromewebstore.google.com/detail/bmiackkadmpgoimbjlfaghdaicjknpkj)安装，后续由 Chrome 自动更新。

手动安装和更新的完整步骤见[扩展说明](extension/README.md#安装与更新)。

## Python 工具（Windows）

桌面版直接复用 `extension/` 前端界面（本地 HTTP + Chromium 独立窗口），同一窗口内通过顶部标签页切换**空场监控**与**定时抢场**。

| 工具 | 适用场景 | 主要行为 | 启动方式 |
| --- | --- | --- | --- |
| 网球场助手 | 空场监控与定时抢场一体化桌面端 | 复用浏览器扩展同款界面；支持持续监控报警、唯一空场自动下单与定时直连抢场 | `启动网球场助手.bat` |

桌面工具与 `--api-probe` / `--capture-order` 共用同一个本地浏览器配置目录 `browser_profile/`（按当前工作目录定位，双击根目录 `.bat` 会自动切换到项目根目录）。由于学校 jAccount 与预约系统的登录态均使用非持久化的会话 Cookie，Chromium 关闭或重启后该目录只保留缓存、`localStorage`（如 `venue-device-id`）和设备信任标记（`JATrustCookie`），**不会跨进程重启免登录**，每次重新启动 Python 工具仍需在弹出的浏览器内完成一次登录；同一时刻也**不要同时运行多个 Python 工具**，以免争抢 `browser_profile/` 目录锁。如需复用日常浏览器的长期登录态，建议使用上方的浏览器插件版。程序不会要求或保存 jAccount 密码。

## 安装

要求：

- Windows
- Python 3.11 或更高版本
- Chromium（由 Playwright 安装）

在项目根目录运行：

```powershell
python -m pip install -e .
python -m playwright install chromium
```

也可以使用 `python -m pip install -r requirements.txt` 安装运行依赖（含 `playwright`、`cryptography`）。

## 启动

Windows 用户可以直接双击根目录下对应的批处理文件，也可以使用模块入口：

```powershell
# 启动统一桌面窗口（含空场监控 + 定时抢场）
python -m sjtu_tennis_toolkit

# 只读探测学校接口字段（不提交任何订单）
python -m sjtu_tennis_toolkit --api-probe --venue east

# 抓包对比浏览器与我方 ConfirmOrder 载荷（拦截并中止提交，不会真的下单）
python -m sjtu_tennis_toolkit --capture-order --venue east
```

通过 `pip install -e .` 安装后，也可以使用命令行脚本：

```powershell
sjtu-tennis
```

> 说明：旧版的 `--rush` 命令行参数及独立的 `启动网页版监控器.bat` / `启动抢场器.bat` 已被合并，现统一在桌面窗口顶部的「空场监控」与「定时抢场」标签页之间切换。

## 使用说明

### 网页版监控器

1. 选择东区网球场、胡晓明网球场或两者。胡晓明网球场可进一步选择“只要室外场”（场地1-5、8）、“只要室内场”（场地6、7）或“全部都要”；东区网球场全部为室外场，不受该选项影响。
2. 设置监控日期和时间段。日期支持单日、逗号分隔的多日或日期范围，一次最多监控 8 个不同日期。
3. 设置刷新间隔，最小为 10 秒。
4. 点击“开始监控”，按页面提示完成首次登录。

发现符合条件的空场后，窗口内会显示红色报警横幅和空场列表卡片，并播放提示音（每轮最多响铃 20 秒后自动停止，也可随时点击“停止报警”提前关闭）。**“唯一符合条件空场自动下单”默认开启**：只有本轮检查恰好找到一个符合条件的空场才会自动提交，出现多个候选时只报警；如果只想接收提醒，开始监控前取消勾选即可。

监控条件修改后会自动保存至根目录 `monitor_state.json`（若未手填自定义日期，将保持按当天自动滚动计算），点击“恢复默认”可回到初始监控配置。

### 抢场器

抢场器用于定时尝试预约七天后的场地，支持「接口直连（推荐）」和「页面点击」两种下单方式：

1. 选择场馆、场地范围、优先场地号（1–8）、下单方式和 1–7 个按优先级排序的一小时时段（默认：东区网球场、优先 4 号场、`21:00-22:00` 至 `17:00-18:00` 共 5 个时段、接口直连）。
2. 设置开始抢场时间，格式为 `HH:MM:SS`，默认为 `12:00:00`。
3. 提前点击“开始抢场”并完成登录。接口直连模式会在放场前完成预热与服务器时差估算，并在放场前 30 秒复查登录态；若静默刷新未恢复登录态，会自动置前浏览器提示尽快重新登录。
4. 到点后优先尝试目标时段及优先场地，再按场地号和备选时段顺序尝试；尝试窗口为开始时间后一分钟。
5. 接口直连遇人工验证码（1002/1003）或连续 3 次服务器错误（500）时，会自动将浏览器置前并切换为页面点击模式由你继续或完成验证；下单成功后会查询订单核实并自动打开订单详情页，请及时完成支付。

请求过于频繁时，程序会等待 1 秒后再试。提交成功或尝试结束后，浏览器会保留打开，便于检查订单和页面状态；每次接口下单尝试的结果（不含 Cookie）会追加记录到根目录 `rush_log.txt`。需要手动中止时点击“停止任务”。

抢场设置修改后会自动保存至根目录 `rush_state.json`（含场馆、场地范围、场地号、下单方式、开始抢场时间和排序后的时间段），关闭窗口时未保存的改动也会自动落盘，下次打开自动载入。目标日期始终按当天自动计算，不会被记住；点击“恢复默认”可立即回到初始配置，删除项目根目录下的 `rush_state.json` 效果相同。

## 共享配置与跨端同步

Python 工具与浏览器插件共用一份单一配置源 [booking_rules.json](sjtu_tennis_toolkit/booking_rules.json)（包含场馆 ID、开放时段、抢场默认值、学校接口路径、RSA 公钥、状态码分类、限流关键词与轮询间隔），以及一份 DOM 探针定义。修改规则或探针后，在项目根目录运行：

```powershell
python -X utf8 extension/tools/package.py --sync-all
```

即可同步刷新 `extension/booking-rules.js` 与 `extension/probes.js`。

## 项目结构

```text
sjtu_tennis_toolkit/
├── sjtu_tennis_toolkit/
│   ├── api/                  # 加密（RSA/AES-GCM）、载荷构造、API 客户端与探测/抓包工具
│   ├── browser/              # 网页监控、页面点击抢场与接口直连抢场
│   ├── gui/                  # 复用 extension/ 前端的本地 HTTP + Chromium 桌面壳
│   ├── booking_rules.json    # Python 与浏览器插件共用的单一规则与协议配置源
│   ├── alarm.py              # 报警器
│   ├── config.py             # 参数解析、日期和限流状态
│   ├── constants.py          # 共享常量与 DOM 几何参数
│   ├── models.py             # 数据模型
│   ├── monitor_state.py      # 监控器上次设置的读写与校验
│   ├── rush_state.py         # 抢场器上次设置的读写与校验
│   └── __main__.py           # 统一命令入口
├── extension/                # Chrome / Edge 浏览器扩展（含原生 WebCrypto api.js 与打包工具）
├── tests/                    # Python 单元测试
├── pyproject.toml            # Python 项目元数据
├── requirements.txt          # 运行依赖
└── 启动网球场助手.bat
```

## 注意事项

- 请合理设置刷新频率。学校系统提示请求次数超过限制后，工具会记录本地冷却时间并阻止继续请求。
- `monitor_state.json` 与 `rush_state.json` 分别是空场监控与定时抢场器的上次设置记录，可以随时删除以恢复默认。
- `rush_log.txt` 是抢场器的本地下单尝试日志（不含 Cookie），已纳入 `.gitignore`。
- `browser_profile/` 包含本机浏览器缓存与设备信任状态（请勿提交、公开或与他人共享），同一时刻仅限单个 Python 工具进程占用。
- `rate_limit_until.txt` 是运行时生成的本地限流记录，不影响项目代码。
- Python 桌面工具与浏览器插件均统一按北京时间（`Asia/Shanghai`）计算放场窗口、日期与倒计时；Python 工具集（`1.0.0`）与浏览器插件（`1.1.4`）分别独立标注版本号。
- 页面结构或加密协议更新后，可通过 `--api-probe` 或 `--capture-order` 核对并同步更新 `booking_rules.json`。

## 免责声明

本项目仅供学习和校友交流。请遵守学校平台规则并控制请求频率。因使用本工具产生的账号、预约或其他后果由使用者自行承担。
