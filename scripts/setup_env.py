"""One-click local environment checker and installer for AutoDL + Colab GPU Monitor."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
VENV_PYTHON = ROOT / '.venv' / 'Scripts' / 'python.exe'
REQUIREMENTS = ROOT / 'requirements.txt'


def run_cmd(cmd, *, cwd=None, timeout=180, capture=True):
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=capture,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=timeout,
    )


def ensure_windows_venv(check_only=False):
    """Ensure .venv exists and has required Python packages installed."""
    print('\n[1/4] 检查 Windows Python 与虚拟环境 (.venv)...')
    created = False
    if not VENV_PYTHON.is_file():
        if check_only:
            print('  [提示] 未找到 .venv 虚拟环境（运行 一键配置环境.bat 可自动创建）')
            return False
        print('  -> 未检测到 .venv，正在自动创建虚拟环境...')
        res = run_cmd([sys.executable, '-m', 'venv', str(ROOT / '.venv')], cwd=ROOT, timeout=120, capture=False)
        if res.returncode != 0 or not VENV_PYTHON.is_file():
            print('  [FAIL] 创建 .venv 失败，请确认本机已正确安装 Python 3.10+。')
            return False
        created = True
        print('  [OK] 虚拟环境 .venv 创建完成')
    else:
        print(f'  [OK] 已检测到虚拟环境：{VENV_PYTHON}')

    # Verify core dependency (requests)
    probe = run_cmd([str(VENV_PYTHON), '-c', 'import requests'], cwd=ROOT, timeout=30)
    if probe.returncode == 0 and not created:
        print('  [OK] Python 依赖已就绪 (requests 可用)')
        return True

    if check_only:
        print('  [提示] .venv 缺少必要依赖（requests），运行 一键配置环境.bat 可自动安装')
        return False

    if REQUIREMENTS.is_file():
        print(f'  -> 正在安装依赖 ({REQUIREMENTS.name})...')
        res = run_cmd([str(VENV_PYTHON), '-m', 'pip', 'install', '-r', str(REQUIREMENTS)],
                      cwd=ROOT, timeout=300, capture=False)
    else:
        print('  -> 正在安装核心依赖 (requests)...')
        res = run_cmd([str(VENV_PYTHON), '-m', 'pip', 'install', 'requests'],
                      cwd=ROOT, timeout=180, capture=False)

    if res.returncode != 0:
        print('  [FAIL] 依赖安装失败，请检查网络或代理设置后重试。')
        return False
    print('  [OK] Python 依赖安装完成')
    return True


def check_wsl_ready():
    """Return True if WSL is installed and has a working default Linux distro."""
    print('\n[2/4] 检查 WSL Linux 环境（仅 Colab 抢卡需要）...')
    if shutil.which('wsl.exe') is None and shutil.which('wsl') is None:
        print('  [提示] 未检测到 wsl.exe（当前系统未启用 WSL）')
        return False
    try:
        res = run_cmd(['wsl.exe', '-e', 'sh', '-lc', 'uname -s'], timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f'  [提示] WSL 检测失败：{exc}')
        return False
    if res.returncode == 0 and 'Linux' in (res.stdout or ''):
        print('  [OK] WSL Linux 默认发行版可正常运行')
        return True
    detail = ((res.stderr or '') + '\n' + (res.stdout or '')).strip()
    print('  [提示] WSL 未安装默认 Linux 发行版或尚未初始化。')
    if detail:
        print(f'    详情：{detail.splitlines()[0]}')
    return False


def ensure_wsl_colab_cli(check_only=False):
    """Ensure google-colab-cli (`colab`) is installed and reachable in WSL login shell."""
    print('\n[3/4] 检查 WSL 中的 Google Colab CLI (`colab`)...')
    check_script = 'command -v colab && colab --help >/dev/null'
    try:
        probe = run_cmd(['wsl.exe', '-e', 'sh', '-lc', check_script], timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f'  [FAIL] 检测 colab 命令失败：{exc}')
        return False

    if probe.returncode == 0:
        colab_path = (probe.stdout or '').strip().splitlines()[0]
        print(f'  [OK] Colab CLI 已就绪：{colab_path}')
        return True

    if check_only:
        print('  [提示] WSL 中尚未安装 colab 命令（google-colab-cli）')
        return False

    print('  -> 未检测到 colab 命令，正在 WSL 中自动安装 uv 与 google-colab-cli...')
    install_script = (
        'set -e\n'
        'export PATH="$HOME/.local/bin:$PATH"\n'
        'if ! command -v uv >/dev/null 2>&1; then\n'
        '  echo "  -> 正在安装 uv..."\n'
        '  curl -LsSf https://astral.sh/uv/install.sh | sh\n'
        '  export PATH="$HOME/.local/bin:$PATH"\n'
        'fi\n'
        'echo "  -> 正在通过 uv 安装 google-colab-cli..."\n'
        'uv tool install --upgrade google-colab-cli\n'
        'if [ -f "$HOME/.profile" ]; then\n'
        '  grep -q \'.local/bin\' "$HOME/.profile" || printf \'\\nexport PATH="$HOME/.local/bin:$PATH"\\n\' >> "$HOME/.profile"\n'
        'else\n'
        '  printf \'export PATH="$HOME/.local/bin:$PATH"\\n\' > "$HOME/.profile"\n'
        'fi\n'
    )
    try:
        res = run_cmd(['wsl.exe', '-e', 'sh', '-lc', install_script], timeout=300, capture=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f'  [FAIL] 自动安装失败：{exc}')
        return False
    if res.returncode != 0:
        print('  [FAIL] 自动安装 google-colab-cli 失败。')
        print('    如处于代理网络，请确认 WSL 能访问 GitHub / PyPI 后重试。')
        return False

    verify = run_cmd(['wsl.exe', '-e', 'sh', '-lc', check_script], timeout=20)
    if verify.returncode == 0:
        colab_path = (verify.stdout or '').strip().splitlines()[0]
        print(f'  [OK] Colab CLI 安装并验证成功：{colab_path}')
        return True
    print('  [FAIL] 安装完成但在登录 Shell 中仍找不到 colab，请检查 WSL 的 ~/.profile PATH 设置。')
    return False


def print_summary(venv_ok, wsl_ok, colab_ok):
    print('\n[4/4] 本地环境配置汇总')
    print('=' * 60)
    print(f'  AutoDL 抢卡环境 (.venv)      : {"[OK] 已就绪" if venv_ok else "[FAIL] 未就绪"}')
    print(f'  WSL Linux 环境 (Colab 依赖)  : {"[OK] 已就绪" if wsl_ok else "[提示] 未安装/未初始化"}')
    print(f'  Google Colab CLI (`colab`)   : {"[OK] 已就绪" if colab_ok else "[提示] 未安装"}')
    print('=' * 60)
    if venv_ok and wsl_ok and colab_ok:
        print('  全部环境已完善！接下来您可以：')
        print('    1. 直接双击根目录「启动控制台.bat」打开网页控制台')
        print('    2. 如首次使用 Colab 抢卡，请在 WSL 中运行一次 `colab list` 完成 Google 账号授权')
    elif venv_ok and not wsl_ok:
        print('  AutoDL 抢卡已经可以正常使用（直接双击「启动控制台.bat」）。')
        print('  如需使用 Colab 抢卡，请以管理员身份打开 PowerShell 执行：')
        print('    wsl --install')
        print('  安装并重启电脑后，再双击一次「一键配置环境.bat」即可自动装好 Colab CLI。')
    elif venv_ok and wsl_ok and not colab_ok:
        print('  AutoDL 抢卡已经可以正常使用；Colab CLI 安装未完成，请检查 WSL 网络/代理后重新运行本脚本。')
    else:
        print('  请先安装 Python 3.10+（勾选 Add Python to PATH），再重新双击「一键配置环境.bat」。')
    print('=' * 60)


def main(argv=None):
    parser = argparse.ArgumentParser(description='一键完善 AutoDL + Colab 抢卡本地环境')
    parser.add_argument('--check-only', action='store_true', help='仅检测当前环境状态，不执行安装')
    args = parser.parse_args(argv)

    print('=' * 60)
    print('  AutoDL + Colab 抢卡工具 · 一键完善本地环境')
    print('=' * 60)

    venv_ok = ensure_windows_venv(check_only=args.check_only)
    wsl_ok = check_wsl_ready()
    colab_ok = ensure_wsl_colab_cli(check_only=args.check_only) if wsl_ok else False
    print_summary(venv_ok, wsl_ok, colab_ok)
    return 0 if venv_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
