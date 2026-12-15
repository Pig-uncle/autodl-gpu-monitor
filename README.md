# AutoDL + Colab GPU 监控与自动抢卡

基于 [Jiayi-Fu/autodl-gpu-monitor](https://github.com/Jiayi-Fu/autodl-gpu-monitor) 的 Windows 本地桌面与网页控制台，支持 **AutoDL 自动开机 / 抢新卡 / 克隆实例** 与 **Google Colab 自动抢卡、用量监控与多机后台保活**。界面标识：[Pig-uncle](https://github.com/Pig-uncle)。

`v0.4.0` 起提供 **Windows 一键安装程序（`Setup.exe`）**、**无黑框系统托盘常驻**，并**内置原生 Google Colab CLI**——普通 Windows 用户无需配置 Python、WSL 或 Docker，安装即可使用。

---

## 界面预览

### 1. 统一控制台与新手 4 步上手向导
AutoDL 与 Colab 同页管理；顶部内置交互式 **`STEP 1 → STEP 4` 新手向导**（实时显示完成状态，点击任意步骤自动滚动定位），左侧配置按步骤分区卡片化，右侧实时任务与日志吸顶跟随：

![主界面总览与新手 4 步向导](docs/images/01-dashboard-guide.png)

### 2. 防重复租赁保护与一键核对指引
当工具检测到上次新租记录或下单状态待核对时，会自动暂停新租并在右侧弹出醒目的**琥珀色预警卡片**，列出旧实例信息、**解除前 3 项核对清单**，支持**一键查询云端实例实时状态**，防止重复扣费：

![防重复租赁核对指引卡片](docs/images/02-order-guard.png)

### 3. Google Colab 显卡点亮排序、用量监控与多机后台保活
* **免 WSL 开箱即用**：内置 Windows 原生 `google-colab-cli`，网页端直接点击「登录 Google Colab」完成 OAuth 授权。
* **点击点亮 / 熄灭与拖动排序**：点击卡片启停（`T4`、`L4`、`G4`、`H100`、`A100`），拖拽决定 `#1 → #2 → #3` 的申请优先级；无卡型号与临时网络抖动自动跳过并每 5 秒轮询重试。
* **用量、Drive 挂载与多机并发保活**：实时查看剩余计算单元（CU）、消耗速率与运行中机器；支持多台机器同时独立保活（内核忙碌跑任务期间自动等待、任务结束后自动恢复），每台机器支持「浏览器打开」「挂载 Drive」（已挂载显示绿色 `✓ 已挂载 Drive` 标识）与「停止释放」。

![Google Colab 显卡点亮排序与后台保活](docs/images/03-colab-keepalive.png)

---

## 主要功能一览

- **Windows 安装包 + 系统托盘常驻（v0.4.0 新增）**：
  - 提供免管理员权限的 `AutoDL-GPU-Monitor-Setup-vX.Y.Z.exe` 安装向导（桌面快捷方式 + 开始菜单 + 卸载程序）与绿色便携压缩包 `AutoDL-GPU-Monitor-Windows-vX.Y.Z.zip`。
  - 双击图标启动后自动打开网页（`http://127.0.0.1:18765`）并常驻右下角系统托盘，无黑色命令行窗口；左键托盘图标随时打开页面，右键可打开数据/日志目录、重启服务或退出。
  - 覆盖升级安装时自动优雅关闭旧服务并保留原有配置与记录。
- **AutoDL 自动开机与抢新卡**：
  - 支持「只开机」「只抢新机器」「先开机再抢新机器」「两路同步抢」四种策略。
  - 支持按显卡型号、卡数、地区、数据盘扩容容量、费用上限筛选；支持按量 / 包日 / 包周 / 包月计费。
  - 支持克隆已有实例系统盘，并可选同步复制数据盘；支持一键「检查原实例」「检查克隆源」。
  - 支持一次性定时开始（按本机时区）。
  - 支持微信扫码与手机号短信登录，实时显示账号名称、ID、余额与代金券。
  - 支持在「历史租用记录与模板」中分页查看 AutoDL 实际账单、查询实例状态并一键恢复历史参数模板。
  - 支持 AutoDL 官方微信公众号成功通知（仅使用本机保存的开发者 Token）。
- **Google Colab 内置原生 CLI 抢卡与管理**：
  - 无需 WSL 或独立安装 Python，直接内置 Windows 原生 `google-colab-cli`，并在安装目录附带 `colab.cmd` 供命令行使用。
  - 网页端提供「登录 Google Colab」弹窗（打开 Google 授权链接 → 粘贴授权码提交），凭据保存在当前 Windows 系统的凭据管理器中。
  - 支持多台运行中机器同时独立开启/停止后台 `while 1` 保活；任务执行导致内核忙碌时自动跳过阻塞并持续监控，任务结束后自动恢复保活。
  - 每台运行中机器支持「浏览器打开」「挂载 Drive」（网页弹窗引导完成 OAuth 授权，挂载后显示绿色 `✓ 已挂载 Drive` 标识并记录挂载状态）「开启/停止保活」「停止释放」。
- **自动检查更新**：启动时及每 24 小时检查 GitHub Releases 新版本，支持正式版与预发布版频道切换。

---

## 快速开始

### 方式一：安装 Windows 客户端（最简单，推荐）

1. 前往 [Releases 页面](https://github.com/Pig-uncle/autodl-gpu-monitor/releases) 下载：
   - **Windows 安装包（推荐）**：`AutoDL-GPU-Monitor-Setup-vX.Y.Z.exe`（双击安装，无需管理员权限，自动创建桌面快捷方式与开始菜单入口）。
   - **绿色便携包**：`AutoDL-GPU-Monitor-Windows-vX.Y.Z.zip`（解压到任意可写目录，双击 `AutoDL-Monitor.exe` 即可运行）。
2. 启动后浏览器会自动打开 `http://127.0.0.1:18765`，程序常驻任务栏右下角系统托盘。
3. 跟着网页顶部的 **「新手 4 步上手向导」** 或底部 **「Google Colab」** 卡片完成登录、配置并开始。

> **从旧版升级**：安装包覆盖安装会自动关闭旧服务并保留数据；若使用绿色便携包，停止旧程序后把旧目录的 `config.local.json` 和 `.local` 复制到新目录即可保留 AutoDL 登录状态、配置与历史记录（Google Colab 凭据存放在 Windows 凭据管理器中，升级自动沿用）。

### 方式二：从源码运行

需要 Windows 10/11 与 Python 3.12+（安装时勾选 `Add Python to PATH`）。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe share_main.py --tray
```

- 也可双击根目录的 `启动控制台.bat` 以命令行模式启动；重复双击时可按终端提示选择打开网页、重启或关闭服务。

---

## Colab 抢卡使用说明

1. 在网页底部的 **「Google Colab（内置 CLI 抢卡）」** 卡片右上角点击 **「登录 Google Colab」**。
2. 点击 **「1. 打开 Google 授权页面」** 登录 Google 并同意授权，复制页面显示的授权码，粘贴到弹窗输入框后点击 **「提交授权码」**。
3. **点击**各 GPU 卡片以点亮或关闭，**拖动**卡片调整 `#1 → #2 → #3` 申请优先级。
4. 勾选「抢卡成功后自动开启后台保活」（默认开启），点击 **「开始 Colab 抢卡」**。
5. 抢到卡后，可在「运行中机器」列表中点 **「浏览器打开」** 打开 Colab 运行时，点 **「挂载 Drive」** 一键挂载 Google Drive 到 `/content/drive`（挂载成功后按钮变为绿色 `✓ 已挂载 Drive`），或在安装目录运行 `colab.cmd ssh -s 会话名称` 连接；不再使用时点击 **「停止释放」**。

---

## 克隆已有实例与微信通知说明

- **克隆已有实例**：在「新机器创建方式」选择「克隆已有实例」并填写克隆源 UUID。源实例需先在 AutoDL 控制台关机（程序不会自动关机），仅可在同地区且芯片/架构匹配的机器上克隆；勾选「同时复制数据盘」时，额外数据盘容量不得小于源实例已扩容容量。建议先点「检查克隆源」。
- **AutoDL 官方微信通知**：在 AutoDL [账号安全](https://www.autodl.com/console/center/account/safe) 绑定微信，在 [开发者 Token 页面](https://www.autodl.com/console/center/settings/token) 获取同一账号的 Token，填入网页「微信通知（AutoDL 官方）」保存后可点击「发送测试通知」验证（详见 [官方文档](https://www.autodl.com/docs/msg/)）。

---

## 打包 Windows 安装包与便携 ZIP

在 Windows（Python 3.12+，安装 Inno Setup 6）中运行：

```powershell
python -m pip install -r requirements.txt pyinstaller
.\scripts\build_release.ps1
```

或双击 `scripts\build_release.bat`（或根目录 `build_windows.bat`），会在 `release\` 生成：
- `AutoDL-GPU-Monitor-Setup-v<版本>.exe`（Windows 安装包）
- `AutoDL-GPU-Monitor-Windows-v<版本>.zip`（绿色便携压缩包）
- `SHA256SUMS.txt`

推送与 `app_version.py` 一致的标签（如 `v0.4.0`）到 GitHub 时，`.github/workflows/release.yml` 会自动执行全量测试、打包并发布 GitHub Release。打包流程会校验并排除 `.local` 与 `config.local.json`。

---

## 隐私与安全声明

- 服务仅监听本机回环地址 `127.0.0.1`，不对外网暴露。
- AutoDL 登录凭证（`.local/auth.json`）、开发者 Token（`.local/wechat-notification.json`）、配置文件（`config.local.json`）、日志和下单记录均仅保存在本地并已被 `.gitignore` 忽略；Google Colab OAuth 令牌由 Windows 凭据管理器加密保存。**切勿将包含 `.local` 或 `config.local.json` 的文件夹分享给他人**。
- 停止监控不会关闭已运行的云端实例，也不会撤销平台已接受的开机或下单请求；费用以平台实际账单为准。

---

## 运行测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
node tests/test_colab_ui.js
node tests/test_history_ui.js
node tests/test_region_ui.js
node tests/test_update_ui.js
node tests/test_wechat_ui.js
```

## 来源与许可

本项目基于 [Jiayi-Fu/autodl-gpu-monitor](https://github.com/Jiayi-Fu/autodl-gpu-monitor)，保留上游提交历史。上游说明其部分代码参考了 [lemonmindyes/autogpu](https://github.com/lemonmindyes/autogpu)。上游仓库目前未声明开源许可证；本仓库未擅自添加许可证。使用或再次分发上游代码前，请自行确认相关授权。
