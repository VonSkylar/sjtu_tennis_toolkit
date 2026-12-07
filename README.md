# 交我办网球场工具集

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Playwright 1.44+](https://img.shields.io/badge/playwright-1.44+-green.svg)](https://playwright.dev/python/)

`sjtu_tennis_toolkit` 是面向上海交通大学“交我办”网球场预约页面的本地工具集。**浏览器插件版与桌面版共用同一套底层核心代码（`extension/`）**——包括界面、场馆与限流规则、学校页面识别探针、空场监控与定时抢场调度器、WebCrypto 接口直连（RSA + AES-GCM 加密提交）以及提示音报警；两种版本只是不同的分发方式，行为完全一致。

## 浏览器插件（Chrome / Edge，Windows / Mac）

扩展在浏览器侧边栏运行，复用当前浏览器的学校登录状态，无需安装 Python 或 Playwright。一次运行一种模式。关闭侧边栏后任务继续，运行期间请保持浏览器和预约标签页打开。

- **定时抢场**：默认使用「接口直连（推荐）」，支持在放场前预热、放场前 30 秒登录态检查、放场后加密直连提交与订单核实跳转；遇人工验证码（1002/1003）或连续 3 次服务器错误（500）时自动切回「页面点击」模式。
- **从源码安装（Chrome / Edge）** 在 GitHub 仓库首页选择 **Code → Download ZIP**，解压后在浏览器扩展管理页加载其中的 `extension/` 文件夹。
- **从 Chrome 网上应用店安装（Chrome）** 有安装权限的 Google 账号可以通过[商店页面](https://chromewebstore.google.com/detail/bmiackkadmpgoimbjlfaghdaicjknpkj)安装，后续由 Chrome 自动更新。

手动安装和更新的完整步骤见[扩展说明](extension/README.md#安装与更新)。

## 桌面版（Windows / Python）

桌面版通过 Playwright 加载共享的 `extension/` 核心，先打开一个无地址栏与标签栏的独立控制器应用窗口（`type: "popup"` / `sidepanel.html?desktop=1`）；点击“开始监控 / 开始抢场 / 打开预约页”时自动弹出独立的学校浏览器窗口用于登录与预约，功能、策略与浏览器插件版完全一致。若仅关闭控制器窗口而学校网页窗口仍开着，任务会在后台继续运行（可在学校窗口工具栏点击扩展图标重新打开侧边栏控制界面）；关闭全部浏览器窗口即可完全停止并退出桌面版。

| 工具 | 适用场景 | 主要行为 | 启动方式 |
| --- | --- | --- | --- |
| 网球场助手 | 独立桌面运行环境 | 直接加载共享核心；独立控制器窗口 + 单独学校网页窗口分离运行 | `启动网球场助手.bat` |

桌面版与 `--api-probe` / `--capture-order` 共用本地浏览器配置目录 `browser_profile/`（按当前工作目录定位，双击根目录 `.bat` 会自动切换到项目根目录）。设置、日限流冷却与最近一次抢场日志保存在该目录的扩展存储中（首次启动会自动迁移旧版 `monitor_state.json`、`rush_state.json` 与 `rate_limit_until.txt`）。由于学校 jAccount 与预约系统的登录态均使用非持久化的会话 Cookie，关闭 Chromium 后仍需在下次启动时登录；同一时刻也**不要同时运行多个 Python 工具**，以免争抢 `browser_profile/` 目录锁。如需复用日常浏览器的长期登录态，建议使用上方的浏览器插件版。程序不会要求或保存 jAccount 密码。

## 安装（桌面版）

要求：

- Windows
- Python 3.11 或更高版本
- Chromium（由 Playwright 安装）

在项目根目录运行：

```powershell
python -m pip install -e .
python -m playwright install chromium
```

也可以使用 `python -m pip install -r requirements.txt` 安装运行依赖（`playwright`）。

## 启动（桌面版与诊断工具）

Windows 用户可以直接双击根目录下的 `启动网球场助手.bat`，也可以使用模块入口：

```powershell
# 启动桌面版（加载共享 extension/ 核心）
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

## 使用说明

### 空场监控

1. 选择东区网球场、胡晓明网球场或两者。胡晓明网球场可进一步选择“只要室外场”（场地1-5、8）、“只要室内场”（场地6、7）或“全部都要”；东区网球场全部为室外场，不受该选项影响。
2. 设置监控日期和时间段。日期支持单日、逗号分隔的多日或日期范围，一次最多监控 8 个不同日期。
3. 设置刷新间隔，最小为 10 秒。
4. 点击“开始监控”，按页面提示完成首次登录。

发现符合条件的空场后，界面会显示红色报警横幅和空场列表卡片，并播放提示音（每轮最多响铃 20 秒后自动停止，也可随时点击“停止报警”提前关闭）。**“唯一符合条件空场自动下单”默认开启**：只有本轮检查恰好找到一个符合条件的空场才会自动提交，出现多个候选时只报警；如果只想接收提醒，开始监控前取消勾选即可。

监控条件修改后会自动保存（若未手填自定义日期，将保持按当天自动滚动计算），点击“恢复默认”可回到初始监控配置。

### 定时抢场

抢场器用于定时尝试预约七天后的场地，支持「接口直连（推荐）」和「页面点击」两种下单方式：

1. 选择场馆、场地范围、优先场地号（1–8）、下单方式和 1–7 个按优先级排序的一小时时段（默认：东区网球场、优先 4 号场、`21:00-22:00` 至 `17:00-18:00` 共 5 个时段、接口直连）。
2. 设置开始抢场时间，格式为 `HH:MM:SS`，默认为 `12:00:00`。
3. 提前点击“开始抢场”并完成登录。接口直连模式会在放场前完成预热与服务器时差估算，并在放场前 30 秒复查登录态；若静默刷新未恢复登录态，会提示尽快重新登录。
4. 到点后优先尝试目标时段及优先场地，再按场地号和备选时段顺序尝试；尝试窗口为开始时间后一分钟。
5. 接口直连遇人工验证码（1002/1003）或连续 3 次服务器错误（500）时，会自动切换为页面点击模式由你继续或完成验证；下单成功后会查询订单核实并自动打开订单详情页，请及时完成支付。

请求过于频繁时，程序会等待 1 秒后再试。提交成功或尝试结束后，预约标签页会保留打开，便于检查订单和页面状态；点击“复制日志”可一键复制完整过程。需要手动中止时点击“停止任务”。

抢场设置修改后会自动保存，目标日期始终按当天自动计算；点击“恢复默认”可立即回到初始配置。

## 项目结构

```text
sjtu_tennis_toolkit/
├── extension/                    # 浏览器插件与桌面版共用的唯一核心实现
│   ├── manifest.json             # 扩展清单与权限声明
│   ├── booking-rules.js          # 场馆、默认值、限流规则与 API 协议单一配置源
│   ├── rules.js                  # 配置校验、北京时间与日期计算
│   ├── route.js                  # 预约页面路由识别
│   ├── probes.js                 # 学校预约网格 DOM 探针
│   ├── api.js                    # WebCrypto + BigInt RSA/AES-GCM 直连客户端与订单核实
│   ├── content.js                # 页面代理（DOM 操作与同源接口调用）
│   ├── controller.js             # 监控与定时抢场核心状态机
│   ├── background.js             # Service Worker 入口
│   ├── offscreen.* / sounds/     # 20 秒自动停止报警音频
│   ├── sidepanel.*               # 共享界面（扩展侧边栏 & 桌面版 ?desktop=1 双栏视图）
│   ├── tests/                    # Node 单元测试与 Chromium 端到端冒烟测试
│   └── tools/                    # 扩展打包与 Chrome 商店发布脚本
├── sjtu_tennis_toolkit/          # 桌面版轻量化外壳与诊断 CLI
│   ├── __main__.py               # 统一命令入口
│   ├── desktop.py                # 启动 Playwright Chromium 并加载 extension/
│   ├── runtime.py                # 共享规则解析、扩展目录定位与旧配置迁移
│   └── api/
│       ├── probe.py              # --api-probe（复用 extension/api.js）
│       └── capture.py            # --capture-order（复用 extension/api.js）
├── tests/                        # Python 桌面启动器、规则解析与发布工具测试
├── pyproject.toml                # Python 项目元数据
├── requirements.txt              # 运行依赖
├── setup.py                      # Wheel 打包时自动内嵌 extension/ 运行时文件
└── 启动网球场助手.bat
```

## 注意事项

- 请合理设置刷新频率。学校系统提示请求次数超过限制后，会记录本地冷却时间并阻止继续请求。
- `browser_profile/` 包含桌面版浏览器缓存、扩展存储与设备信任状态（请勿提交、公开或与他人共享），同一时刻仅限单个桌面进程占用。
- 浏览器插件与桌面版均统一按北京时间（`Asia/Shanghai`）计算放场窗口、日期与倒计时；Python 外壳（`1.0.0`）与扩展核心（`1.1.4`）分别标注版本号。
- 页面结构或加密协议更新后，可通过 `--api-probe` 或 `--capture-order` 核对并更新 [booking-rules.js](extension/booking-rules.js)、[probes.js](extension/probes.js) 与 [api.js](extension/api.js)，双端同时生效。

## 免责声明

本项目仅供学习和校友交流。请遵守学校平台规则并控制请求频率。因使用本工具产生的账号、预约或其他后果由使用者自行承担。
