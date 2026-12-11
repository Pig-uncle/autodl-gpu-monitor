"""Colab GPU allocation, usage inspection, and keep-alive via WSL Colab CLI."""
import copy
import re
import shlex
import subprocess
import threading
import time


GPU_MODELS = ('T4', 'L4', 'G4', 'H100', 'A100')
RETRY_SECONDS = 5
ALLOCATE_TIMEOUT = 120
KEEPALIVE_INTERVAL = 60
_VALID_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_ANSI_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_KEEPALIVE_START_CODE = """
import os, subprocess, sys
pid_file = '/tmp/gpu_monitor_keepalive.pid'
if os.path.exists(pid_file):
    try:
        old_pid = int(open(pid_file).read().strip())
        os.kill(old_pid, 0)
    except (OSError, ValueError):
        pass
    else:
        print(f'keepalive running pid={old_pid}')
        raise SystemExit(0)
loop_code = '''import os, time
with open('/tmp/gpu_monitor_keepalive.pid', 'w') as fh:
    fh.write(str(os.getpid()))
try:
    import torch
except Exception:
    torch = None
while True:
    try:
        if torch is not None and torch.cuda.is_available():
            x = torch.ones((64, 64), device='cuda')
            _ = (x @ x).sum().item()
            del x
        else:
            _ = sum(i * i for i in range(1000))
    except Exception:
        pass
    time.sleep(30)
'''
proc = subprocess.Popen(
    [sys.executable, '-c', loop_code],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    start_new_session=True,
    close_fds=True,
)
print(f'keepalive started pid={proc.pid}')
""".strip()
_KEEPALIVE_STOP_CODE = """
import os, signal
pid_file = '/tmp/gpu_monitor_keepalive.pid'
if os.path.exists(pid_file):
    try:
        pid = int(open(pid_file).read().strip())
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    try:
        os.remove(pid_file)
    except OSError:
        pass
print('keepalive stopped')
""".strip()


class ColabMonitor:
    def __init__(self, log_dir, allocate_timeout=ALLOCATE_TIMEOUT,
                 keepalive_interval=KEEPALIVE_INTERVAL):
        self.log_dir = log_dir
        self.allocate_timeout = allocate_timeout
        self.keepalive_interval = keepalive_interval
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.process = None
        self.keepalive_stop = threading.Event()
        self.keepalive_thread = None
        self.auto_keepalive = True
        self.usage_info = None
        self.status = {'platform': 'colab', 'phase': 'idle', 'message': '等待开始',
                       'attempts': 0, 'started_at': None, 'result': None, 'logs': []}
        self.keepalive_status = {
            'active': False, 'phase': 'idle', 'session': None,
            'gpu_model': None, 'remote_pid': None, 'last_ping_at': None,
            'message': '尚未开启后台保活',
        }

    def snapshot(self):
        with self.lock:
            data = copy.deepcopy(self.status)
            data['active'] = bool(self.thread and self.thread.is_alive())
            keepalive = copy.deepcopy(self.keepalive_status)
            keepalive['active'] = bool(self.keepalive_thread and self.keepalive_thread.is_alive())
            keepalive['auto'] = self.auto_keepalive
            data['keepalive'] = keepalive
            data['auto_keepalive'] = self.auto_keepalive
            data['usage'] = copy.deepcopy(self.usage_info)
            return data

    def set_auto_keepalive(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('自动保活开关参数无效')
        with self.lock:
            self.auto_keepalive = enabled
        return enabled

    def log(self, text):
        line = {'time': time.strftime('%H:%M:%S'), 'text': str(text)}
        with self.lock:
            self.status['message'] = line['text']
            self.status['logs'].append(line)
            self.status['logs'] = self.status['logs'][-300:]
        self.log_dir.mkdir(exist_ok=True)
        with (self.log_dir / 'monitor.log').open('a', encoding='utf-8') as stream:
            stream.write(f"{time.strftime('%Y-%m-%d')} {line['time']} {line['text']}\n")

    def phase(self, phase):
        with self.lock:
            self.status['phase'] = phase

    def start(self, config):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError('自动任务正在运行，请先停止后再修改配置')
            self.stop_event.clear()
            self.auto_keepalive = bool(config.get('colab_keep_alive', True))
            self.status.update(platform='colab', phase='checking', attempts=0,
                               started_at=time.time(), result=None, logs=[])
            self.thread = threading.Thread(
                target=self._run,
                args=(copy.deepcopy(config['colab_gpu_models']), 'auto'),
                name='colab-gpu-monitor', daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        with self.lock:
            process = self.process
            idle = not (self.thread and self.thread.is_alive())
            if idle and self.status['phase'] not in {'success', 'error'}:
                self.status['phase'] = 'stopped'
        if process and process.poll() is None:
            process.terminate()
        if idle and self.status['phase'] == 'stopped':
            self.log('Colab 自动抢卡已停止。')

    @staticmethod
    def _strip_ansi(text):
        return _ANSI_RE.sub('', text)

    @staticmethod
    def _wsl_shell(script):
        return ['wsl.exe', '-e', 'sh', '-lc', script]

    @staticmethod
    def _wsl_command(model=None, session=None):
        if model is None:
            return ['wsl.exe', '-e', 'sh', '-lc',
                    'command -v colab >/dev/null 2>&1 && colab --help >/dev/null']
        if model not in GPU_MODELS:
            raise ValueError('Colab GPU 型号无效')
        command = (f'COLUMNS=200 COLAB_CLI_ASSIGN_RETRIES=0 exec colab new '
                   f'--session {shlex.quote(session)} --gpu {model}')
        return ['wsl.exe', '-e', 'sh', '-lc', command]

    def _preflight(self):
        try:
            result = subprocess.run(self._wsl_command(), capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError('无法启动 WSL，请确认已安装并可正常运行。') from exc
        if result.returncode:
            raise ValueError('WSL 中未找到可运行的 Colab CLI。请先在 WSL 执行 colab 登录并确认命令可用。')
        self.log('WSL 与 Colab CLI 检查通过；不会在预检中申请 GPU。')

    @classmethod
    def _unavailable(cls, output):
        text = cls._strip_ansi(output).lower()
        variants = (re.sub(r'\s+', ' ', text), re.sub(r'[\r\n]+', '', text))
        tokens = (
            'serviceunavailable', 'service unavailable',
            'badgateway', 'bad gateway',
            'gatewaytimeout', 'gateway timeout',
            'readtimeout', 'read timed out',
        )
        return any(
            'allocation refused (precondition failed)' in item
            or ('backend rejected accelerator' in item
                and ('quota' in item or 'entitlement' in item))
            or any(token in item for token in tokens)
            for item in variants
        )

    @classmethod
    def _failure_message(cls, output):
        text = cls._strip_ansi(output).strip()
        lowered = text.lower()
        variants = (re.sub(r'\s+', ' ', lowered), re.sub(r'[\r\n]+', '', lowered))
        if any(term in item for item in variants for term in (
                'oauth', 'credential', 'unauthorized', 'authentication', 'not logged in')):
            message = 'Colab 登录状态异常，请在 WSL 中重新登录 Colab CLI。'
        else:
            message = 'Colab CLI 申请失败，已停止以避免误判。'
        safe = re.sub(r'(?i)(bearer\s+)[^\s,;]+', r'\1[redacted]', text)
        safe = re.sub(r'(?i)(authorization|token)\s*[:=]\s*[^\s,;]+',
                      r'\1=[redacted]', safe)
        safe = re.sub(r'\b(?:ya29\.|1//)[A-Za-z0-9._~-]+', '[redacted]', safe)
        detail = safe[-500:].strip()
        return f'{message} CLI 输出：{detail}' if detail else message

    def _run_command(self, cmd, timeout, stdin_text=None, stop_event=None,
                     track_process=False):
        stdin_mode = subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL
        try:
            process = subprocess.Popen(
                cmd, stdin=stdin_mode,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding='utf-8', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as exc:
            raise ValueError(f'启动 WSL 中的 Colab CLI 失败：{exc}') from exc
        if stdin_text is not None:
            try:
                process.stdin.write(stdin_text)
                process.stdin.close()
            except OSError:
                pass
        chunks = []

        def drain():
            try:
                for chunk in iter(lambda: process.stdout.read(4096), ''):
                    chunks.append(chunk)
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        if track_process:
            with self.lock:
                self.process = process
        timed_out = False
        cancelled = False
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if stop_event is not None:
                    if stop_event.wait(0.25):
                        cancelled = True
                        process.terminate()
                        break
                else:
                    time.sleep(0.1)
                if time.monotonic() >= deadline:
                    timed_out = True
                    process.terminate()
                    break
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        finally:
            reader.join(timeout=2)
            try:
                if process.stdout:
                    process.stdout.close()
            except OSError:
                pass
            if track_process:
                with self.lock:
                    self.process = None
        output = ''.join(list(chunks))
        return process.returncode, output, timed_out, cancelled

    def _allocate(self, model):
        session = f'gpu-monitor-{model.lower()}-{int(time.time())}'
        returncode, output, timed_out, cancelled = self._run_command(
            self._wsl_command(model, session), self.allocate_timeout,
            stop_event=self.stop_event, track_process=True)
        if returncode == 0:
            return session, output
        if cancelled or self.stop_event.is_set():
            return None, output
        if timed_out:
            self.log(f'Colab {model} 单次申请超时（{self.allocate_timeout} 秒），跳过并继续下一型号。')
            return False, output
        if self._unavailable(output):
            return False, output
        raise ValueError(f'申请 {model}：{self._failure_message(output)}')

    @classmethod
    def _parse_usage_and_sessions(cls, output):
        clean = cls._strip_ansi(output)
        rc_match = re.search(r'__COLAB_RC__:(\d+):(\d+)', clean)
        usage_rc = int(rc_match.group(1)) if rc_match else 0
        sessions_rc = int(rc_match.group(2)) if rc_match else 0
        body = clean[:rc_match.start()] if rc_match else clean
        if '__COLAB_SESSIONS__' in body:
            usage_text, sessions_text = body.split('__COLAB_SESSIONS__', 1)
        else:
            usage_text, sessions_text = body, ''

        balance_m = re.search(r'Current balance:\s*([0-9]+(?:\.[0-9]+)?)', usage_text)
        rate_m = re.search(r'Usage rate:\s*([0-9]+(?:\.[0-9]+)?)', usage_text)
        count_m = re.search(r'Active assignments:\s*(\d+)', usage_text)
        if usage_rc != 0 or not (balance_m and rate_m and count_m):
            raise ValueError(f'查询 Colab 用量失败：{cls._failure_message(usage_text)}')

        if sessions_rc != 0 and 'no active sessions' not in sessions_text.lower():
            raise ValueError(f'查询 Colab 机器失败：{cls._failure_message(sessions_text)}')

        sessions = []
        pattern = re.compile(
            r'^\[([^\]]+)\]\s+([^\s|]+)\s*\|\s*Hardware:\s*([^|]+?)\s*\|\s*'
            r'Shape:\s*([^|]+?)\s*\|\s*Variant:\s*(.+)$'
        )
        for raw_line in sessions_text.splitlines():
            match = pattern.match(raw_line.strip())
            if not match:
                continue
            name, endpoint, hardware, shape, variant = [part.strip() for part in match.groups()]
            sessions.append({
                'session': name,
                'endpoint': endpoint,
                'hardware': hardware,
                'shape': shape,
                'variant': variant,
                'managed': name != '?',
            })
        return {
            'balance': float(balance_m.group(1)),
            'rate_hourly': float(rate_m.group(1)),
            'assignments_count': int(count_m.group(1)),
            'sessions': sessions,
            'updated_at': time.time(),
        }

    def query_usage(self):
        script = (
            "COLUMNS=200 colab usage; u_rc=$?; "
            "printf '\\n__COLAB_SESSIONS__\\n'; "
            "COLUMNS=200 colab sessions; s_rc=$?; "
            "printf '\\n__COLAB_RC__:%s:%s\\n' \"$u_rc\" \"$s_rc\""
        )
        _, output, timed_out, _ = self._run_command(self._wsl_shell(script), timeout=30)
        if timed_out:
            raise ValueError('查询 Colab 计算单元与机器超时。')
        info = self._parse_usage_and_sessions(output)
        with self.lock:
            self.usage_info = copy.deepcopy(info)
        return info

    def stop_session(self, session, endpoint=None):
        if not isinstance(session, str) or not session.strip():
            raise ValueError('会话名称无效')
        session = session.strip()
        if session != '?' and not _VALID_ID_RE.fullmatch(session):
            raise ValueError('会话名称格式无效')
        if endpoint is not None:
            if not isinstance(endpoint, str) or not _VALID_ID_RE.fullmatch(endpoint.strip()):
                raise ValueError('endpoint 格式无效')
            endpoint = endpoint.strip()
        if session == '?' and not endpoint:
            raise ValueError('未记录名称的会话需要提供 endpoint')

        with self.lock:
            active_ka = self.keepalive_status.get('session')
            ka_running = bool(self.keepalive_thread and self.keepalive_thread.is_alive())
        if ka_running and session != '?' and active_ka == session:
            self.stop_keepalive(remote=False)

        if session != '?':
            cmd = self._wsl_shell(f'COLUMNS=200 exec colab stop -s {shlex.quote(session)}')
        else:
            py_cmd = (
                'PY=$(sed -n "1s/^#!//p" "$(command -v colab)"); '
                'exec "$PY" -c "import sys; from colab_cli.common import state; '
                f'state.client.unassign(sys.argv[1])" {shlex.quote(endpoint)}'
            )
            cmd = self._wsl_shell(py_cmd)
        returncode, output, timed_out, _ = self._run_command(cmd, timeout=30)
        if timed_out:
            raise ValueError('停止 Colab 机器超时。')
        if returncode != 0:
            raise ValueError(f'停止 Colab 机器失败：{self._failure_message(output)}')
        self.log(f'Colab 会话 {session if session != "?" else endpoint} 已停止释放。')

    def _exec_session(self, session, code, timeout=30):
        cmd = self._wsl_shell(
            f'COLUMNS=200 exec colab exec -s {shlex.quote(session)} --timeout 15'
        )
        return self._run_command(cmd, timeout=timeout, stdin_text=code)

    def _ensure_remote_keepalive(self, session):
        returncode, output, timed_out, _ = self._exec_session(
            session, _KEEPALIVE_START_CODE, timeout=45
        )
        if timed_out:
            raise ValueError('发送 Colab 保活心跳超时。')
        clean = self._strip_ansi(output)
        if returncode != 0:
            lowered = clean.lower()
            if 'not found' in lowered or 'lost' in lowered:
                return 'gone', None
            raise ValueError(self._failure_message(clean))
        pid_match = re.search(r'keepalive\s+(?:started|running)\s+pid=(\d+)', clean)
        pid = int(pid_match.group(1)) if pid_match else None
        return 'ok', pid

    def _session_kernel_state(self, session):
        cmd = self._wsl_shell(f'COLUMNS=200 exec colab status -s {shlex.quote(session)}')
        returncode, output, timed_out, _ = self._run_command(cmd, timeout=20)
        if timed_out:
            return 'unknown'
        clean = self._strip_ansi(output).lower()
        if 'not found' in clean:
            return 'gone'
        if returncode != 0:
            return 'unknown'
        if 'status: busy' in clean:
            return 'busy'
        if 'status: idle' in clean:
            return 'idle'
        return 'unknown'

    def start_keepalive(self, session, gpu_model=None):
        if not isinstance(session, str) or not _VALID_ID_RE.fullmatch(session.strip()):
            raise ValueError('无效的 Colab 会话名称，无法开启保活')
        session = session.strip()
        self.stop_keepalive(remote=False)
        with self.lock:
            self.keepalive_stop = threading.Event()
            stop_event = self.keepalive_stop
            self.keepalive_status.update(
                active=True, phase='starting', session=session, gpu_model=gpu_model,
                remote_pid=None, last_ping_at=None,
                message=f'正在为会话 {session} 启动后台 while 1 保活…',
            )
            self.keepalive_thread = threading.Thread(
                target=self._keepalive_loop, args=(session, stop_event),
                name='colab-keepalive', daemon=True,
            )
            self.keepalive_thread.start()

    def stop_keepalive(self, remote=True):
        with self.lock:
            stop_event = self.keepalive_stop
            thread = self.keepalive_thread
            session = self.keepalive_status.get('session')
            was_running = bool(thread and thread.is_alive())
            stop_event.set()
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3)
        if remote and session and was_running:
            try:
                self._exec_session(session, _KEEPALIVE_STOP_CODE, timeout=20)
            except Exception:
                pass
        with self.lock:
            self.keepalive_status.update(
                active=False, phase='stopped', remote_pid=None,
                message='后台保活已停止。',
            )
        if was_running:
            self.log(f'Colab 会话 {session} 后台保活已停止。')

    def _finish_keepalive_state(self, phase, message):
        with self.lock:
            self.keepalive_status.update(
                active=False, phase=phase, remote_pid=None, message=message,
            )

    def _keepalive_loop(self, session, stop_event):
        retry_delay = min(5.0, max(0.05, self.keepalive_interval))
        pid = None
        last_err = None
        for attempt in range(3):
            if stop_event.is_set():
                return
            try:
                state, pid = self._ensure_remote_keepalive(session)
            except Exception as exc:
                last_err = exc
                if attempt < 2 and not stop_event.wait(retry_delay):
                    continue
                if not stop_event.is_set():
                    self._finish_keepalive_state('error', f'后台保活启动失败：{last_err}')
                    self.log(f'Colab 会话 {session} 保活启动失败：{last_err}')
                return
            if state == 'gone':
                self._finish_keepalive_state('stopped', '会话已失效或已释放，保活已停止。')
                return
            break

        with self.lock:
            self.keepalive_status.update(
                active=True, phase='running', remote_pid=pid,
                last_ping_at=time.time(),
                message=f'后台 while 1 保活运行中（每 {int(self.keepalive_interval)} 秒心跳，不阻塞内核）。',
            )
        self.log(f'Colab 会话 {session} 已开启后台 while 1 保活（PID {pid or "?"}）。')

        failures = 0
        while not stop_event.wait(self.keepalive_interval):
            try:
                kstate = self._session_kernel_state(session)
                if kstate == 'gone':
                    self._finish_keepalive_state('stopped', '会话已失效或已释放，保活自动停止。')
                    self.log(f'Colab 会话 {session} 已停止，后台保活结束。')
                    return
                if kstate == 'busy':
                    failures = 0
                    with self.lock:
                        self.keepalive_status.update(
                            active=True, phase='running', last_ping_at=time.time(),
                            message='内核忙碌中（用户任务运行中），跳过本次保活心跳。',
                        )
                    continue
                state, pid = self._ensure_remote_keepalive(session)
                if state == 'gone':
                    self._finish_keepalive_state('stopped', '会话已失效或已释放，保活自动停止。')
                    return
                failures = 0
                with self.lock:
                    self.keepalive_status.update(
                        active=True, phase='running', remote_pid=pid,
                        last_ping_at=time.time(),
                        message=f'后台 while 1 保活运行中（每 {int(self.keepalive_interval)} 秒心跳，不阻塞内核）。',
                    )
            except Exception as exc:
                if stop_event.is_set():
                    return
                failures += 1
                if failures >= 5:
                    self._finish_keepalive_state('error', f'后台保活连续失败（{failures} 次）：{exc}')
                    self.log(f'Colab 会话 {session} 保活连续失败已停止：{exc}')
                    return
                with self.lock:
                    self.keepalive_status.update(
                        active=True, phase='running',
                        message=f'保活心跳临时异常（第 {failures}/5 次重试）：{exc}',
                    )

    def _run(self, models, keep_alive=False):
        try:
            self._preflight()
            while not self.stop_event.is_set():
                for model in models:
                    if self.stop_event.is_set():
                        return
                    with self.lock:
                        self.status['attempts'] += 1
                    self.phase('new')
                    self.log(f'尝试申请 Colab {model}；CLI 内部重试已设为 0。')
                    result, output = self._allocate(model)
                    if result is None:
                        return
                    if result is False:
                        self.log(f'Colab {model} 当前不可分配，跳过并继续下一型号。')
                        continue
                    with self.lock:
                        self.status['result'] = {
                            'source': 'colab', 'gpu_model': model, 'session': result}
                    self.phase('success')
                    self.log(f'Colab {model} 已申请成功，会话 {result}；任务已停止。')
                    should_keepalive = (
                        self.auto_keepalive if keep_alive == 'auto' else bool(keep_alive)
                    )
                    if should_keepalive:
                        self.start_keepalive(result, gpu_model=model)
                    return
                if not self.stop_event.is_set():
                    self.phase('waiting')
                    self.log(f'本轮型号均不可分配，{RETRY_SECONDS} 秒后按配置顺序重试。')
                    self.stop_event.wait(RETRY_SECONDS)
        except Exception as exc:
            self.phase('error')
            self.log(str(exc))
        finally:
            if self.stop_event.is_set() and self.snapshot()['phase'] not in {'success', 'error'}:
                self.phase('stopped')
