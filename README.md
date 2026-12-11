# AutoDL + Colab GPU 监控与自动抢卡

基于 [Jiayi-Fu/autodl-gpu-monitor](https://github.com/Jiayi-Fu/autodl-gpu-monitor) 的 Windows 本地网页控制台，支持 **AutoDL 自动开机 / 抢新卡 / 克隆实例** 与 **Google Colab（WSL CLI）自动抢卡、用量监控与后台保活**。界面标识：[Pig-uncle](https://github.com/Pig-uncle)。

---

## 界面预览

### 1. 统一控制台与新手 4 步上手向导
AutoDL 与 Colab 同页管理；顶部内置交互式 **`STEP 1 → STEP 4` 新手向导**（实时显示完成状态，点击任意步骤自动滚动定位），左侧配置按步骤分区卡片化，右侧实时任务与日志吸顶跟随：

![主界面总览与新手 4 步向导](docs/images/01-dashboard-guide.png)

### 2. 防重复租赁保护与一键核对指引
当工具检测到上次新租记录或下单状态待核对时，会自动暂停新租并在右侧弹出醒目的**琥珀色预警卡片**，列出旧实例信息、**解除前 3 项核对清单**，支持**一键查询云端实例实时状态**，防止重复扣费：

![防重复租赁核对指引卡片](docs/images/02-order-guard.png)

### 3. Google Colab（WSL CLI）显卡点亮排序、用量监控与自动保活
* **点击点亮 / 熄灭**：蓝色高亮卡片为本次参与抢卡的显卡（如 `A100`、`H100`、`L4`），灰暗卡片为未启用（如 `T4`、`G4`）。
* **拖动调整优先级**：直接拖拽卡片即可决定 `#1 → #2 → #3` 的申请顺序；每轮按顺序申请，无卡型号自动跳过。
* **用量与后台保活**：实时查看剩余计算单元（CU）、当前消耗速率和运行中会话；支持抢卡成功后自动开启后台轻量保活心跳（不阻塞用户内核），也可一键开启/停止保活或停止释放机器。

![Google Colab 显卡点亮排序与后台保活](docs/images/03-colab-keepalive.png)

---

## 主要功能一览

- **AutoDL 自动开机与抢新卡**：
  - 支持「只开机」「只抢新机器」「先开机再抢新机器」「两路同步抢」四种策略。
  - 支持按显卡型号、卡数、地区、数据盘扩容容量、费用上限筛选；支持按量 / 包日 / 包周 / 包月计费。
  - 支持克隆已有实例系统盘，并可选同步复制数据盘；支持一键「检查原实例」「检查克隆源」。
  - 支持一次性定时开始（按本机时区）。
  - 支持微信扫码与手机号短信登录，实时显示账号名称、ID、余额与代金券。
  - 支持在「历史租用记录与模板」中分页查看 AutoDL 实际账单、查询实例状态并一键恢复历史参数模板。
  - 支持 AutoDL 官方微信公众号成功通知（仅使用本机保存的开发者 Token）。
- **Google Colab（WSL CLI）抢卡与管理**：
  - 自定义拖拽排序 GPU 列表（T4 / L4 / G4 / H100 / A100），支持点击点亮启停。
  - 支持查询剩余 CU 余额、消耗速率、运行中会话，支持网页内一键停止释放。
  - 支持抢卡成功后自动后台保活，支持随时手动启停。
- **人性化终端启动与重复启动菜单**：
  - 终端启动清晰显示控制台网址与 1→4 步操作指引。
  - 重复双击 `启动控制台.bat` 时自动检测到运行中的服务，弹出交互菜单：
    - 输入 **`1`**：直接打开网页控制台（保持原服务运行）
    - 输入 **`2`**：重启服务并打开网页（优雅关闭旧服务后重启）
    - 输入 **`3`**：关闭后台运行的服务并退出
    - 输入 **`0`**：取消并退出
- **一键完善本地环境**：提供 `一键配置环境.bat`（`scripts/setup_env.py`），自动创建 `.venv`、安装 Python 依赖、检测 WSL，并在 WSL 中自动安装 `uv` 与 `google-colab-cli`。
- **自动检查更新**：启动时及每 24 小时检查 GitHub Releases 新版本，支持正式版与预发布版频道切换。

---

## 快速开始

### 方式一：直接下载 Releases 打包版（最简单，无需安装 Python）

1. 前往 [Releases 页面](https://github.com/Pig-uncle/autodl-gpu-monitor/releases) 下载最新的 `AutoDL-GPU-Monitor-Windows-vX.Y.Z.zip`。
2. 解压后双击 **`启动控制台.bat`**（或 `AutoDL-Monitor.exe`），浏览器会自动打开 `http://127.0.0.1:18765`。
3. 跟着网页顶部的 **「新手 4 步上手向导」** 登录、配置并点击开始即可。

> **从旧版升级**：先停止任务并关闭旧窗口，将新版解压到新目录，把旧目录中的 `config.local.json` 和 `.local` 文件夹复制到新版目录，即可完整保留登录状态、抢卡配置与历史记录。

### 方式二：从源码运行（含一键配置本地环境）

需要 Windows 10/11 与 Python 3.10+（安装时勾选 `Add Python to PATH`）。

#### 第 1 步：一键完善本地环境（首次使用推荐）
双击根目录的 **`一键配置环境.bat`**（或运行 `python scripts\setup_env.py`），脚本会自动完成：
1. 创建 `.venv` 虚拟环境并安装 `requirements.txt` 依赖（AutoDL 模式依赖）。
2. 检测本机 WSL Linux 环境（仅 Colab 模式需要；未安装 WSL 时 AutoDL 仍可正常使用，并给出 `wsl --install` 安装指引）。
3. 自动在 WSL 中安装 `uv` 与 `google-colab-cli`（`colab` 命令），并配置 `~/.profile` 环境变量。
4. 打印环境自检汇总（只检测不安装可加参数 `--check-only`）。

#### 第 2 步：启动控制台
双击根目录的 **`启动控制台.bat`**，按终端提示在浏览器中操作即可。
- 抢卡期间请保持**最初的黑色控制台窗口**开启（可以最小化；关闭窗口会停止监控，只关闭网页标签页不会停止任务）。
- 重复双击 `启动控制台.bat` 时，可按提示输入 `1 / 2 / 3 / 0` 打开网页、重启或关闭服务。

---

## Colab 抢卡使用说明

1. 通过 `一键配置环境.bat`（或在 WSL 中执行 `uv tool install google-colab-cli`）确认 `colab --help` 可用。
2. 首次使用前，在 WSL 终端中运行一次 `colab list`（或 `colab new`）完成 Google 账号 OAuth 授权。
3. 在网页底部的「Google Colab（WSL CLI 抢卡）」卡片中：
   - **点击**各 GPU 卡片以点亮或关闭；
   - **拖动**卡片调整 `#1 → #2 → #3` 的申请顺序；
   - 按需勾选「抢卡成功后自动开启后台保活」；
   - 点击 **「开始 Colab 抢卡」**。
4. 申请成功后可通过 `colab ssh -s 会话名称` 连接；不再使用时可在网页直接点 **「停止释放」**。

---

## 克隆已有实例与微信通知说明

- **克隆已有实例**：在「新机器创建方式」选择「克隆已有实例」并填写克隆源 UUID。源实例需先在 AutoDL 控制台关机（程序不会自动关机），仅可在同地区且芯片/架构匹配的机器上克隆；勾选「同时复制数据盘」时，额外数据盘容量不得小于源实例已扩容容量。建议先点「检查克隆源」。
- **AutoDL 官方微信通知**：在 AutoDL [账号安全](https://www.autodl.com/console/center/account/safe) 绑定微信，在 [开发者 Token 页面](https://www.autodl.com/console/center/settings/token) 获取同一账号的 Token，填入网页「微信通知（AutoDL 官方）」保存后可点击「发送测试通知」验证（详见 [官方文档](https://www.autodl.com/docs/msg/)）。

---

## 打包 Windows 版本

在 Windows 中安装依赖与 PyInstaller 后运行：

```powershell
python -m pip install -r requirements.txt pyinstaller
.\build_windows.bat
```

打包产物位于 `dist\AutoDL-Monitor`，分享时请将整个目录打包，**切勿包含本机运行产生的 `.local` 或 `config.local.json`**。

---

## 隐私与安全声明

- 服务仅监听本机回环地址 `127.0.0.1`，不对外网暴露。
- AutoDL 登录凭证（`.local/auth.json`）、开发者 Token（`.local/wechat-notification.json`）、配置文件（`config.local.json`）、日志和下单记录均仅保存在本地并已被 `.gitignore` 忽略，**切勿将包含 `.local` 或 `config.local.json` 的文件夹分享给他人**。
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
