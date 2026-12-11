# AutoDL + Colab GPU 监控与自动抢卡

基于 [Jiayi-Fu/autodl-gpu-monitor](https://github.com/Jiayi-Fu/autodl-gpu-monitor) 的 Windows 本地网页控制台，支持 **AutoDL 自动开机 / 抢新卡 / 克隆实例** 与 **Google Colab（WSL CLI）自动抢卡与后台保活**。界面标识：[Pig-uncle](https://github.com/Pig-uncle)。

## 主要功能

- **统一网页控制台 & 新手 4 步上手向导**：AutoDL 与 Colab 同页管理，顶部提供交互式 `STEP 1 → 4` 进度引导（登录、选策略、填条件、启动监控）。
- **AutoDL 自动开机与抢新卡**：
  - 支持「只开机」「只抢新机器」「先开机再抢新机器」「两路同步抢」四种策略。
  - 支持按显卡型号、卡数、地区、数据盘扩容容量、费用上限筛选，支持按量 / 包日 / 包周 / 包月计费。
  - 支持克隆已有实例系统盘，并可选同步复制数据盘。
  - 支持一次性定时开始（按本机时区）。
  - 支持微信扫码与手机号短信登录，实时显示账号名称、ID、余额与代金券。
  - **防重复租赁核对指引**：下单结果不确定或已有旧新租记录时自动暂停并弹出醒目核对卡片，支持一键查询云端实例状态、分页查看 AutoDL 实际账单和恢复历史模板。
  - 可选 AutoDL 官方微信成功通知（仅使用本机保存的开发者 Token）。
- **Google Colab（WSL CLI）抢卡与保活**：
  - 通过 WSL 中的 `google-colab-cli`（`colab` 命令）按自定义拖拽排序的 GPU 列表（T4 / L4 / G4 / H100 / A100）循环申请，不可用型号自动跳过。
  - 支持查询 Colab 计算单元余额、消耗速率与当前运行会话，支持在网页内一键停止释放会话。
  - 支持抢卡成功后自动开启后台保活心跳（不阻塞用户内核），也可随时手动启停。
- **人性化启动与重复启动控制**：
  - 终端启动清晰显示当前网址和后续操作提示。
  - 重复双击 `启动控制台.bat` 时自动检测到运行中的服务，提供 `1. 直接打开网页 / 2. 重启服务 / 3. 关闭后台服务 / 0. 取消` 交互菜单。
- **一键完善本地环境**：提供 `一键配置环境.bat`（`scripts/setup_env.py`），自动创建 `.venv`、安装 Python 依赖、检查 WSL，并在 WSL 中自动安装 `uv` 与 `google-colab-cli`。
- **检查更新**：自动检测 GitHub Releases 新版本，支持正式版与预发布版频道切换。

## 快速开始（从源码运行）

需要 Windows 10/11 与 Python 3.10+（安装时勾选 `Add Python to PATH`）。

### 1. 一键配置本地环境（首次使用推荐）

直接双击根目录的 **`一键配置环境.bat`**（或在终端运行 `python scripts\setup_env.py`），脚本会自动完成：
1. 创建 `.venv` 虚拟环境并安装 `requirements.txt` 依赖（AutoDL 模式所需）。
2. 检查本机 WSL Linux 环境（仅 Colab 模式需要；如未安装，AutoDL 仍可直接使用，并会给出 `wsl --install` 安装说明）。
3. 在 WSL 中自动安装 `uv` 与 `google-colab-cli`（`colab` 命令），并配置 `~/.profile` 环境变量。
4. 打印环境自检汇总。

> 仅检测当前环境而不安装可运行：`.\.venv\Scripts\python.exe scripts\setup_env.py --check-only`。

### 2. 启动控制台

双击根目录的 **`启动控制台.bat`**，浏览器会自动打开 `http://127.0.0.1:18765`。

- 抢卡期间请保持**最初的黑色控制台窗口**开启（可最小化；关闭窗口会停止本地服务，只关闭浏览器标签页不会停止任务）。
- 如果服务已在运行，再次双击 `启动控制台.bat` 会弹出交互菜单：输入 `1` 打开网页、`2` 重启服务、`3` 关闭后台服务。

## 使用 Releases 打包版

从本仓库的 [Releases](https://github.com/Pig-uncle/autodl-gpu-monitor/releases) 下载 Windows 压缩包，解压后双击 `启动控制台.bat` 或 `AutoDL-Monitor.exe` 即可直接运行（无需配置 Python）。

手动升级时，先等任务结束并关闭旧窗口，将新版解压到新目录，把旧目录中的 `config.local.json` 和 `.local` 复制到新版目录，即可保留登录信息、抢卡设置和历史记录。

## 克隆已有实例说明

在「新机器创建方式」中选择「克隆已有实例」，填写克隆源 UUID，可选择是否同时复制数据盘。源实例必须先在 AutoDL 控制台关机；程序不会自行关机。系统盘始终克隆，新实例只能选择源所在区域且芯片和 CPU 架构须匹配。勾选复制数据盘时，目标额外数据盘容量不得小于源实例当前扩容容量。建议先点「检查克隆源」。

## Colab 抢卡说明

1. 先通过 `一键配置环境.bat` 确认 WSL 与 `google-colab-cli` 已就绪。
2. 首次使用前，在 WSL 终端运行一次 `colab list`（或 `colab new`）完成 Google 账号 OAuth 授权。
3. 在网页底部的「Google Colab（WSL CLI 抢卡）」卡片中点击启停并拖动排序目标 GPU，按需勾选「抢到后自动保活」，点击「开始 Colab 抢卡」。
4. 申请成功后可通过 `colab ssh -s 会话名称` 连接；不需要时可在网页直接点「停止释放」。

## AutoDL 官方微信通知

在 AutoDL [账号安全](https://www.autodl.com/console/center/account/safe) 绑定微信，并在 [开发者 Token 页面](https://www.autodl.com/console/center/settings/token) 获取同一账号的 Token。在网页「微信通知（AutoDL 官方）」中填写、勾选并保存后，可点击「发送测试通知」验证。详见 [AutoDL 官方消息文档](https://www.autodl.com/docs/msg/)。

## 打包 Windows 版本

在 Windows 中安装依赖和 PyInstaller 后运行：

```powershell
python -m pip install -r requirements.txt pyinstaller
.\build_windows.bat
```

打包产物位于 `dist\AutoDL-Monitor`，分享时请打包整个目录，切勿包含本机运行产生的 `.local` 或 `config.local.json`。

## 隐私与安全

- 所有服务仅监听本机回环地址 `127.0.0.1`，不对外网暴露。
- AutoDL 登录凭证（`.local/auth.json`）、开发者 Token（`.local/wechat-notification.json`）、抢卡配置（`config.local.json`）、日志和下单记录均仅保存在本地并已被 `.gitignore` 忽略，**切勿将包含 `.local` 或 `config.local.json` 的文件夹分享给他人**。
- 停止监控不会关闭已运行的云端实例，也不会撤销平台已接受的开机或下单请求；租用与扩容数据盘费用以平台实际账单为准。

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
