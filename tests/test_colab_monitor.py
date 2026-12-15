import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import monitor
from colab_monitor import ColabMonitor
import ui


class ColabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.worker = ColabMonitor(Path(self.temp.name))

    def tearDown(self):
        self.worker.stop_event.set()
        self.worker.stop_keepalive(remote=False)
        self.temp.cleanup()

    def test_config_validates_custom_gpu_order_without_autodl_instance(self):
        config = monitor.validate_config({
            'platform': 'colab', 'colab_gpu_models': ['l4', 'T4'],
        })
        self.assertEqual(config['colab_gpu_models'], ['L4', 'T4'])
        for models in ([], ['RTX 4090'], ['T4', 't4']):
            with self.subTest(models=models), self.assertRaises(ValueError):
                monitor.validate_config({
                    'platform': 'colab', 'colab_gpu_models': models,
                })

    def test_assignment_sets_zero_cli_retries(self):
        command = self.worker._allocate_command('A100', 'gpu-monitor-a100-1')
        self.assertEqual(command[-5:], ['new', '--session', 'gpu-monitor-a100-1', '--gpu', 'A100'])
        with patch.object(self.worker, '_run_command', return_value=(0, 'ready', False, False)) as run_cmd:
            self.worker._allocate('A100')
        self.assertEqual(run_cmd.call_args.kwargs['extra_env'], {'COLAB_CLI_ASSIGN_RETRIES': '0'})

    def test_custom_order_skips_unavailable_gpu_and_stops_on_success(self):
        self.worker._preflight = Mock()
        self.worker._allocate = Mock(side_effect=[(False, ''), ('session-1', '')])
        self.worker._run(['L4', 'T4', 'A100'])
        self.assertEqual([call.args[0] for call in self.worker._allocate.call_args_list],
                         ['L4', 'T4'])
        self.assertEqual(self.worker.snapshot()['phase'], 'success')
        self.assertEqual(self.worker.snapshot()['result']['session'], 'session-1')

    def test_complete_round_waits_retry_seconds_and_can_be_cancelled(self):
        self.worker._preflight = Mock()
        self.worker._allocate = Mock(return_value=(False, ''))
        waits = []

        def stop_after_wait(seconds):
            waits.append(seconds)
            self.worker.stop_event.set()
            return True

        self.worker.stop_event.wait = stop_after_wait
        self.worker._run(['T4', 'L4'])
        self.assertEqual(waits, [5])
        self.assertEqual(self.worker._allocate.call_count, 2)
        self.assertEqual(self.worker.snapshot()['phase'], 'stopped')

    def test_only_known_capacity_errors_are_skipped(self):
        self.assertTrue(self.worker._unavailable(
            'Allocation refused (precondition failed)'))
        self.assertTrue(self.worker._unavailable(
            'Backend rejected accelerator A100: no quota'))
        self.assertTrue(self.worker._unavailable(
            'ColabRequestError: Failed to issue request POST '
            'https://colab.research.google.com/tun/m/assign?nbh=1&variant=GPU&accelerator=L4: '
            'ServiceUnavailable'))
        self.assertTrue(self.worker._unavailable(
            '\r\n'.join('L4: Service Unavailable')))
        self.assertTrue(self.worker._unavailable('502 Bad Gateway'))
        self.assertTrue(self.worker._unavailable('504 Gateway Timeout'))
        self.assertTrue(self.worker._unavailable('ReadTimeout: HTTPSConnectionPool'))
        self.assertTrue(self.worker._unavailable(
            "[colab] Creating session 'gpu-monitor-g4-1'...\n"
            "[colab] Backend returned HTTP 503 while allocating G4. If this is a newly entitled "
            "or first-time Colab account, open https://colab.research.google.com/ once in a browser "
            "to accept the Colab Terms of Service. Otherwise, capacity for this runtime may be "
            "temporarily unavailable; wait and retry, try another accelerator, or check `colab sessions`."
        ))
        self.assertTrue(self.worker._unavailable('[colab] Backend returned HTTP 502 while allocating A100.'))
        self.assertTrue(self.worker._unavailable('[colab] Backend returned HTTP 504 while allocating H100.'))
        self.assertTrue(self.worker._unavailable(
            '[colab] Allocation request for G4 timed out. Run `colab sessions` to check.'
        ))
        self.assertFalse(self.worker._unavailable('OAuth credentials are invalid'))
        self.assertFalse(self.worker._unavailable('Public API access denied; Backend returned HTTP 503'))

    def test_transient_network_errors_are_detected_and_retried(self):
        samples = [
            "ConnectionError: ('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))",
            "SSLError: HTTPSConnectionPool(host='colab.research.google.com', port=443): "
            "Max retries exceeded (Caused by SSLError(SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING] "
            "EOF occurred in violation of protocol')))",
            'ProxyError: Unable to connect to proxy',
            '\r\n'.join('RemoteDisconnected'),
        ]
        for text in samples:
            with self.subTest(text=text[:40]):
                self.assertTrue(self.worker._transient_network_error(text))
        self.assertFalse(self.worker._transient_network_error('OAuth credentials are invalid'))
        self.assertFalse(self.worker._transient_network_error('OAuth ConnectionError unauthorized'))
        self.assertFalse(self.worker._transient_network_error('Invalid accelerator option'))

    def test_allocate_skips_on_transient_network_disconnect_without_stopping(self):
        self.worker._preflight = Mock()
        disconnect_out = (
            "ConnectionError: ('Connection aborted.', "
            "RemoteDisconnected('Remote end closed connection without response'))"
        )
        with patch.object(
            self.worker, '_run_command',
            side_effect=[(1, disconnect_out, False, False), (0, 'ready', False, False)],
        ):
            self.worker._run(['G4', 'A100'], keep_alive=False)
        snap = self.worker.snapshot()
        self.assertEqual(snap['phase'], 'success')
        self.assertEqual(snap['result']['gpu_model'], 'A100')
        logs = [row['text'] for row in snap['logs']]
        self.assertTrue(any('网络/代理连接中断' in text for text in logs))
        self.assertFalse(any('G4 当前不可分配' in text for text in logs))

    def test_allocate_drains_large_output_without_deadlock(self):
        script = 'import sys; print("x" * 20000); print("Service Unavailable"); sys.exit(1)'
        with patch.object(self.worker, '_allocate_command', return_value=[sys.executable, '-c', script]):
            result, output = self.worker._allocate('L4')
        self.assertIs(result, False)
        self.assertGreater(len(output), 20000)

    def test_allocate_times_out_and_skips_model(self):
        worker = ColabMonitor(Path(self.temp.name), allocate_timeout=0.3)
        script = 'import time; time.sleep(5)'
        with patch.object(worker, '_allocate_command', return_value=[sys.executable, '-c', script]):
            result, _ = worker._allocate('L4')
        self.assertIs(result, False)
        self.assertIn('超时', worker.snapshot()['message'])

    def test_cli_error_redacts_credentials(self):
        message = self.worker._failure_message(
            'OAuth credentials rejected; token=secret ya29.private')
        self.assertIn('重新登录', message)
        self.assertNotIn('secret', message)
        self.assertNotIn('private', message)

    def test_autodl_and_colab_configs_are_saved_independently(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = ui.App()
            autodl = monitor.validate_config({
                **monitor.DEFAULTS, 'platform': 'autodl',
                'instance_uuid': 'instance-123',
            }, allow_missing_instance=True)
            colab = monitor.validate_config({
                'platform': 'colab', 'colab_gpu_models': ['L4', 'T4'],
            }, allow_missing_instance=True)
            with patch.object(ui, 'CONFIG_PATH', root / 'config.local.json'), \
                    patch.object(ui, 'LOCAL', root / '.local'):
                app.save_config('autodl', autodl)
                app.save_config('colab', colab)
                self.assertEqual(app.config('autodl')['instance_uuid'], 'instance-123')
                self.assertEqual(app.config('colab')['colab_gpu_models'], ['L4', 'T4'])
                self.assertEqual(json.loads((root / 'config.local.json').read_text())['platform'],
                                 'autodl')
                self.assertEqual(json.loads((root / '.local' / 'colab-config.json').read_text())['platform'],
                                 'colab')

    def test_legacy_colab_config_migrates_without_losing_autodl_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = monitor.validate_config({
                'platform': 'colab', 'colab_gpu_models': ['A100', 'L4'],
                'instance_uuid': 'instance-legacy',
            }, allow_missing_instance=True)
            path = root / 'config.local.json'
            path.write_text(json.dumps(legacy), encoding='utf-8')
            app = ui.App()
            with patch.object(ui, 'CONFIG_PATH', path), \
                    patch.object(ui, 'LOCAL', root / '.local'):
                self.assertEqual(app.config('colab')['colab_gpu_models'], ['A100', 'L4'])
                self.assertEqual(app.config('autodl')['instance_uuid'], 'instance-legacy')

    def test_task_status_exposes_both_platforms_and_only_one_can_start(self):
        class Worker:
            def __init__(self, platform):
                self.platform = platform
                self.active = False

            def snapshot(self):
                return {'platform': self.platform, 'active': self.active,
                        'phase': 'running' if self.active else 'idle',
                        'attempts': 0, 'message': '', 'logs': [], 'result': None}

            def start(self, _config):
                self.active = True

            def stop(self):
                self.active = False

        app = ui.App()
        app.monitor = Worker('autodl')
        app.colab_monitor = Worker('colab')
        status = app.task_status()
        self.assertEqual(set(status['tasks']), {'autodl', 'colab'})
        app.start_task({'platform': 'autodl'})
        with self.assertRaisesRegex(ValueError, '已有平台正在运行'):
            app.start_task({'platform': 'colab'})
        self.assertEqual(app.task_status()['active_platform'], 'autodl')
        app.stop_task('autodl')
        app.start_task({'platform': 'colab'})
        self.assertEqual(app.task_status()['active_platform'], 'colab')

    def test_colab_api_does_not_require_autodl_login_or_uuid(self):
        with tempfile.TemporaryDirectory() as directory:
            app = ui.App()
            handler_type = ui.make_handler(app)
            handler = handler_type.__new__(handler_type)
            body = json.dumps({
                'platform': 'colab', 'colab_gpu_models': ['L4', 'T4'],
            }).encode()
            handler.server = SimpleNamespace(server_port=8765)
            handler.headers = {
                'Host': '127.0.0.1:8765',
                'Origin': 'http://127.0.0.1:8765',
                'Content-Type': 'application/json',
                'Content-Length': str(len(body)),
            }
            handler.path = '/api/start'
            handler.rfile = io.BytesIO(body)
            handler.send = Mock()
            with patch.object(ui, 'CONFIG_PATH', Path(directory) / 'config.json'), \
                    patch.object(ui, 'LOCAL', Path(directory) / '.local'), \
                    patch.object(ui, 'load_authorization', return_value=''), \
                    patch.object(app, 'start_task') as start:
                handler.do_POST()
            self.assertEqual(handler.send.call_args.args[0], {'ok': True})
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0]['colab_gpu_models'], ['L4', 'T4'])

    def test_colab_keep_alive_config_validation(self):
        default_cfg = monitor.validate_config({'platform': 'colab', 'colab_gpu_models': ['L4']})
        self.assertIs(default_cfg['colab_keep_alive'], True)
        disabled_cfg = monitor.validate_config({
            'platform': 'colab', 'colab_gpu_models': ['L4'], 'colab_keep_alive': False,
        })
        self.assertIs(disabled_cfg['colab_keep_alive'], False)
        with self.assertRaises(ValueError):
            monitor.validate_config({
                'platform': 'colab', 'colab_gpu_models': ['L4'], 'colab_keep_alive': 'yes',
            })

    def test_query_usage_parses_balance_rate_and_sessions(self):
        usage_out = (
            '\n[colab] A new version of Colab CLI is available: 0.8.1\n'
            'Current balance: 761.53 compute units\n'
            'Usage rate: 12.32/hr\n'
            'Active assignments: 2\n'
        )
        sessions_out = (
            '[gpu-monitor-a100-1] gpu-a100-s-1 | Hardware: A100 | Shape: Standard | Variant: GPU\n'
            '[?] gpu-l4-s-2 | Hardware: L4 | Shape: Standard | Variant: GPU\n'
        )
        with patch.object(self.worker, 'auth_status', return_value={'logged_in': True, 'email': 'u@example.com'}), \
                patch.object(self.worker, '_run_command', side_effect=[
                    (0, usage_out, False, False),
                    (0, sessions_out, False, False),
                ]):
            info = self.worker.query_usage()
        self.assertAlmostEqual(info['balance'], 761.53)
        self.assertAlmostEqual(info['rate_hourly'], 12.32)
        self.assertEqual(info['assignments_count'], 2)
        self.assertEqual(len(info['sessions']), 2)
        self.assertEqual(info['sessions'][0]['session'], 'gpu-monitor-a100-1')
        self.assertTrue(info['sessions'][0]['managed'])
        self.assertEqual(info['sessions'][1]['session'], '?')
        self.assertFalse(info['sessions'][1]['managed'])
        self.assertEqual(self.worker.snapshot()['usage']['assignments_count'], 2)

    def test_query_usage_handles_empty_sessions(self):
        usage_out = (
            'Current balance: 100.00 compute units\n'
            'Usage rate: 0.00/hr\n'
            'Active assignments: 0\n'
        )
        sessions_out = '[colab] No active sessions found on server.\n'
        with patch.object(self.worker, 'auth_status', return_value={'logged_in': True, 'email': None}), \
                patch.object(self.worker, '_run_command', side_effect=[
                    (0, usage_out, False, False),
                    (1, sessions_out, False, False),
                ]):
            info = self.worker.query_usage()
        self.assertEqual(info['sessions'], [])
        self.assertEqual(info['assignments_count'], 0)

    def test_stop_session_validates_and_stops_named_or_orphan(self):
        with self.assertRaises(ValueError):
            self.worker.stop_session('bad;rm -rf /')
        with self.assertRaises(ValueError):
            self.worker.stop_session('?')
        with patch.object(self.worker, '_run_command', return_value=(0, 'stopped', False, False)) as run_cmd:
            self.worker.stop_session('gpu-monitor-l4-1')
        self.assertEqual(run_cmd.call_args.args[0][-3:], ['stop', '-s', 'gpu-monitor-l4-1'])
        with patch.object(self.worker, '_run_command', return_value=(0, 'ok', False, False)) as run_cmd:
            self.worker.stop_session('?', endpoint='gpu-l4-s-2')
        self.assertEqual(run_cmd.call_args.args[0][-2:], ['--unassign', 'gpu-l4-s-2'])

    def test_session_url_extracts_colab_link(self):
        sample = '[colab] Opening...\nhttps://colab.research.google.com/notebooks/empty.ipynb#datalabBackendUrl=ep1\n'
        with patch.object(self.worker, 'auth_status', return_value={'logged_in': True}), \
                patch.object(self.worker, '_run_command', return_value=(0, sample, False, False)) as run_cmd:
            res = self.worker.session_url('gpu-monitor-a100-1')
        self.assertEqual(run_cmd.call_args.args[0][-3:], ['url', '-s', 'gpu-monitor-a100-1'])
        self.assertEqual(res['session'], 'gpu-monitor-a100-1')
        self.assertTrue(res['url'].startswith('https://colab.research.google.com/'))
        orphan = self.worker.session_url('?', endpoint='gpu-a100-s-1')
        self.assertIn('gpu-a100-s-1', orphan['url'])
        self.assertTrue(orphan['url'].startswith('https://colab.research.google.com/'))

    def test_colab_auth_ui_endpoints(self):
        app = ui.App()
        handler_type = ui.make_handler(app)

        def make_handler(path, payload=None):
            h = handler_type.__new__(handler_type)
            h.server = SimpleNamespace(server_port=8765)
            h.path = path
            h.send = Mock()
            if payload is None:
                h.headers = {'Host': '127.0.0.1:8765'}
            else:
                body = json.dumps(payload).encode()
                h.headers = {
                    'Host': '127.0.0.1:8765',
                    'Origin': 'http://127.0.0.1:8765',
                    'Content-Type': 'application/json',
                    'Content-Length': str(len(body)),
                }
                h.rfile = io.BytesIO(body)
            return h

        with patch.object(app.colab_monitor, 'auth_status', return_value={'logged_in': True, 'email': 'u@example.com'}):
            h = make_handler('/api/colab-auth?refresh=1')
            h.do_GET()
            self.assertTrue(h.send.call_args.args[0]['logged_in'])

        with patch.object(app.colab_monitor, 'start_auth', return_value={'auth_url': 'https://accounts.google.com/o/oauth2/auth'}):
            h = make_handler('/api/colab-auth/start', {})
            h.do_POST()
            self.assertIn('accounts.google.com', h.send.call_args.args[0]['auth_url'])

        with patch.object(app.colab_monitor, 'complete_auth', return_value={'logged_in': True, 'email': 'u@example.com'}) as comp:
            h = make_handler('/api/colab-auth/complete', {'code': '4/abc'})
            h.do_POST()
            comp.assert_called_once_with('4/abc')

        with patch.object(app.colab_monitor, 'session_url', return_value={'session': 'gpu-monitor-l4-1', 'url': 'https://colab.research.google.com/notebooks/empty.ipynb'}) as url_fn:
            h = make_handler('/api/colab-session-url', {'session': 'gpu-monitor-l4-1', 'endpoint': 'ep-l4'})
            h.do_POST()
            url_fn.assert_called_once_with('gpu-monitor-l4-1', endpoint='ep-l4')
            self.assertIn('colab.research.google.com', h.send.call_args.args[0]['url'])

        with patch.object(app.colab_monitor, 'start_drivemount', return_value={'active': True, 'phase': 'mounting', 'session': 'gpu-monitor-l4-1'}) as dm_start:
            h = make_handler('/api/colab-drivemount/start', {'session': 'gpu-monitor-l4-1', 'path': '/content/drive'})
            h.do_POST()
            dm_start.assert_called_once_with('gpu-monitor-l4-1', mount_path='/content/drive')
            self.assertTrue(h.send.call_args.args[0]['ok'])

        with patch.object(app.colab_monitor, 'continue_drivemount', return_value={'active': True, 'phase': 'authorizing'}) as dm_cont:
            h = make_handler('/api/colab-drivemount/continue', {})
            h.do_POST()
            dm_cont.assert_called_once()
            self.assertTrue(h.send.call_args.args[0]['ok'])

        with patch.object(app.colab_monitor, 'cancel_drivemount', return_value={'active': False, 'phase': 'cancelled'}) as dm_cancel:
            h = make_handler('/api/colab-drivemount/cancel', {})
            h.do_POST()
            dm_cancel.assert_called_once()
            self.assertTrue(h.send.call_args.args[0]['ok'])

    def test_drivemount_interactive_auth_and_continue(self):
        import time
        script = (
            "import sys\n"
            "print('[colab] Mounting Google Drive to /content/drive on gpu-monitor-a100-1...', flush=True)\n"
            "print('[colab] REQUIRED: Google Drive Authorization needed.\\nPlease visit:\\n\\nhttps://accounts.google.com/o/oauth2/auth?test=1\\n', flush=True)\n"
            "sys.stdout.write('Press Enter after you have granted access... ')\n"
            "sys.stdout.flush()\n"
            "sys.stdin.readline()\n"
            "print('[colab] Credentials propagated. Resuming mount...', flush=True)\n"
            "print('Mounted at /content/drive', flush=True)\n"
        )
        with patch.object(self.worker, 'auth_status', return_value={'logged_in': True}), \
                patch.object(self.worker, '_colab_command', return_value=[sys.executable, '-c', script]):
            self.worker.start_drivemount('gpu-monitor-a100-1', mount_path='/content/drive')
            for _ in range(100):
                dm = self.worker.snapshot()['drivemount']
                if dm['phase'] == 'awaiting_auth':
                    break
                time.sleep(0.03)
            dm = self.worker.snapshot()['drivemount']
            self.assertEqual(dm['phase'], 'awaiting_auth')
            self.assertEqual(dm['auth_url'], 'https://accounts.google.com/o/oauth2/auth?test=1')
            self.worker.continue_drivemount()
            for _ in range(100):
                dm = self.worker.snapshot()['drivemount']
                if not dm['active']:
                    break
                time.sleep(0.03)
            dm = self.worker.snapshot()['drivemount']
            self.assertEqual(dm['phase'], 'success')
            self.assertIn('/content/drive', dm['message'])
            self.assertEqual(
                self.worker.snapshot()['mounted_drives']['gpu-monitor-a100-1']['path'],
                '/content/drive',
            )
            reloaded = ColabMonitor(Path(self.temp.name))
            self.assertEqual(
                reloaded.snapshot()['mounted_drives']['gpu-monitor-a100-1']['path'],
                '/content/drive',
            )

    def test_mounted_drives_hydrate_from_history_and_prune(self):
        hist_dir = Path(self.temp.name) / 'colab_hist'
        hist_dir.mkdir()
        (hist_dir / 'gpu-monitor-a100-1.jsonl').write_text(
            '\n'.join([
                json.dumps({'event_type': 'automation', 'op': 'drivemount', 'path': '/content/drive'}),
                json.dumps({'event_type': 'automation_result', 'op': 'drivemount',
                            'outputs': [{'text': 'Drive already mounted at /content/drive; ...\n'}]}),
            ]) + '\n',
            encoding='utf-8',
        )
        (hist_dir / 'gpu-monitor-l4-2.jsonl').write_text(
            '\n'.join([
                json.dumps({'event_type': 'automation', 'op': 'drivemount', 'path': '/content/drive'}),
                json.dumps({'event_type': 'automation_result', 'op': 'drivemount',
                            'outputs': [{'output_type': 'error', 'ename': 'ValueError', 'evalue': 'mount failed'}]}),
            ]) + '\n',
            encoding='utf-8',
        )
        usage_out = 'Current balance: 500.00 compute units\nUsage rate: 12.00/hr\nActive assignments: 2\n'
        sessions_out = (
            '[gpu-monitor-a100-1] ep-1 | Hardware: A100 | Shape: Standard | Variant: GPU\n'
            '[gpu-monitor-l4-2] ep-2 | Hardware: L4 | Shape: Standard | Variant: GPU\n'
        )
        with patch.object(self.worker, 'auth_status', return_value={'logged_in': True}), \
                patch.object(ColabMonitor, '_colab_history_dir', return_value=hist_dir), \
                patch.object(self.worker, '_run_command', side_effect=[
                    (0, usage_out, False, False),
                    (0, sessions_out, False, False),
                ]):
            info = self.worker.query_usage()
        self.assertIn('gpu-monitor-a100-1', info['mounted_drives'])
        self.assertNotIn('gpu-monitor-l4-2', info['mounted_drives'])

        with patch.object(self.worker, '_run_command', return_value=(0, 'stopped', False, False)):
            self.worker.stop_session('gpu-monitor-a100-1')
        self.assertNotIn('gpu-monitor-a100-1', self.worker.snapshot()['mounted_drives'])

        self.worker._record_mounted_drive('gpu-monitor-stale-9', '/content/drive')
        with patch.object(self.worker, 'auth_status', return_value={'logged_in': True}), \
                patch.object(ColabMonitor, '_colab_history_dir', return_value=hist_dir), \
                patch.object(self.worker, '_run_command', side_effect=[
                    (0, 'Current balance: 500.00 compute units\nUsage rate: 0.00/hr\nActive assignments: 0\n', False, False),
                    (1, '[colab] No active sessions found on server.\n', False, False),
                ]):
            self.worker.query_usage()
        self.assertEqual(self.worker.snapshot()['mounted_drives'], {})

    def test_drivemount_remote_mount_error_not_marked_mounted(self):
        import time
        script = "print('ValueError: mount failed', flush=True)\n"
        with patch.object(self.worker, 'auth_status', return_value={'logged_in': True}), \
                patch.object(self.worker, '_colab_command', return_value=[sys.executable, '-c', script]):
            self.worker.start_drivemount('gpu-monitor-l4-fail', mount_path='/content/drive')
            for _ in range(100):
                if not self.worker.snapshot()['drivemount']['active']:
                    break
                time.sleep(0.02)
        snap = self.worker.snapshot()
        self.assertEqual(snap['drivemount']['phase'], 'error')
        self.assertNotIn('gpu-monitor-l4-fail', snap['mounted_drives'])

    def test_run_starts_keepalive_when_enabled(self):
        self.worker._preflight = Mock()
        self.worker._allocate = Mock(return_value=('gpu-monitor-a100-99', ''))
        with patch.object(self.worker, 'start_keepalive') as start_ka:
            self.worker._run(['A100'], keep_alive=True)
        start_ka.assert_called_once_with('gpu-monitor-a100-99', gpu_model='A100')

    def test_keepalive_loop_skips_busy_and_stops_when_gone(self):
        worker = ColabMonitor(Path(self.temp.name), keepalive_interval=0.05)
        try:
            with patch.object(worker, '_ensure_remote_keepalive', return_value=('ok', 4242)), \
                    patch.object(worker, '_session_kernel_state', side_effect=['idle', 'busy', 'gone']):
                worker.start_keepalive('gpu-monitor-a100-1', gpu_model='A100')
                worker.keepalive_thread.join(timeout=2)
            ka = worker.snapshot()['keepalive']
            self.assertFalse(ka['active'])
            self.assertEqual(ka['phase'], 'stopped')
            self.assertIn('保活自动停止', ka['message'])
        finally:
            worker.stop_keepalive(remote=False)

    def test_keepalive_survives_busy_timeouts_and_recovers_when_task_ends(self):
        worker = ColabMonitor(Path(self.temp.name), keepalive_interval=0.02)
        exec_results = [
            (0, '', True, False),
            (1, 'TimeoutError: timed out', False, False),
            (0, '', True, False),
            (0, '', True, False),
            (0, '', True, False),
            (0, '', True, False),
            (0, 'keepalive started pid=8888\n', False, False),
        ]
        status_results = ['idle'] * len(exec_results) + ['gone']
        try:
            with patch.object(worker, '_session_kernel_state', side_effect=status_results), \
                    patch.object(worker, '_exec_session', side_effect=exec_results):
                worker.start_keepalive('gpu-monitor-a100-busy', gpu_model='A100')
                worker.keepalive_thread.join(timeout=3)
            logs = [row['text'] for row in worker.snapshot()['logs']]
            self.assertTrue(any('内核忙碌中' in text for text in logs))
            self.assertTrue(any('任务结束，已自动恢复后台 while 1 保活（PID 8888）' in text for text in logs))
            self.assertEqual(worker.snapshot()['keepalive']['phase'], 'stopped')
        finally:
            worker.stop_keepalive(remote=False)

    def test_keepalive_supports_multiple_sessions_concurrently(self):
        import time
        worker = ColabMonitor(Path(self.temp.name), keepalive_interval=10)
        try:
            with patch.object(worker, '_session_kernel_state', return_value='idle'), \
                    patch.object(worker, '_ensure_remote_keepalive', side_effect=[('ok', 101), ('ok', 202)]), \
                    patch.object(worker, '_exec_session', return_value=(0, 'keepalive stopped', False, False)):
                worker.start_keepalive('gpu-monitor-a100-1', gpu_model='A100')
                worker.start_keepalive('gpu-monitor-l4-2', gpu_model='L4')
                for _ in range(50):
                    snap = worker.snapshot()
                    if snap['keepalive']['count'] == 2 and all(
                        v['remote_pid'] is not None for v in snap['keepalives'].values()
                    ):
                        break
                    time.sleep(0.02)
                snap = worker.snapshot()
                self.assertEqual(snap['keepalive']['count'], 2)
                self.assertEqual(set(snap['keepalive']['sessions']), {'gpu-monitor-a100-1', 'gpu-monitor-l4-2'})
                self.assertIn('已同时保活 2 台机器', snap['keepalive']['message'])

                worker.stop_keepalive(session='gpu-monitor-a100-1', remote=True)
                snap_after = worker.snapshot()
                self.assertEqual(snap_after['keepalive']['count'], 1)
                self.assertEqual(snap_after['keepalive']['sessions'], ['gpu-monitor-l4-2'])
                self.assertTrue(snap_after['keepalives']['gpu-monitor-l4-2']['active'])
        finally:
            worker.stop_keepalive(remote=False)

    def test_keepalive_stop_executes_remote_cleanup(self):
        worker = ColabMonitor(Path(self.temp.name), keepalive_interval=10)
        try:
            with patch.object(worker, '_session_kernel_state', return_value='idle'), \
                    patch.object(worker, '_ensure_remote_keepalive', return_value=('ok', 1234)), \
                    patch.object(worker, '_exec_session', return_value=(0, 'keepalive stopped', False, False)) as exec_mock:
                worker.start_keepalive('gpu-monitor-l4-1', gpu_model='L4')
                for _ in range(40):
                    if worker.snapshot()['keepalive']['phase'] == 'running':
                        break
                    import time
                    time.sleep(0.02)
                self.assertEqual(worker.snapshot()['keepalive']['remote_pid'], 1234)
                worker.stop_keepalive(remote=True)
            self.assertFalse(worker.snapshot()['keepalive']['active'])
            exec_mock.assert_called_once()
        finally:
            worker.stop_keepalive(remote=False)

    def test_ui_colab_usage_and_keepalive_endpoints(self):
        app = ui.App()
        handler_type = ui.make_handler(app)
        sample_usage = {'balance': 500.0, 'rate_hourly': 5.0, 'assignments_count': 1, 'sessions': [], 'updated_at': 1.0}

        def make_handler(path, payload=None):
            h = handler_type.__new__(handler_type)
            h.server = SimpleNamespace(server_port=8765)
            h.path = path
            h.send = Mock()
            if payload is None:
                h.headers = {'Host': '127.0.0.1:8765'}
            else:
                body = json.dumps(payload).encode()
                h.headers = {
                    'Host': '127.0.0.1:8765',
                    'Origin': 'http://127.0.0.1:8765',
                    'Content-Type': 'application/json',
                    'Content-Length': str(len(body)),
                }
                h.rfile = io.BytesIO(body)
            return h

        with patch.object(app.colab_monitor, 'query_usage', return_value=sample_usage):
            get_h = make_handler('/api/colab-usage')
            get_h.do_GET()
            self.assertEqual(get_h.send.call_args.args[0]['balance'], 500.0)

        with patch.object(app.colab_monitor, 'stop_session') as stop_sess, \
                patch.object(app.colab_monitor, 'query_usage', return_value=sample_usage):
            post_h = make_handler('/api/colab-stop-session', {'session': 'gpu-monitor-l4-1', 'endpoint': 'ep1'})
            post_h.do_POST()
            stop_sess.assert_called_once_with('gpu-monitor-l4-1', endpoint='ep1')
            self.assertTrue(post_h.send.call_args.args[0]['ok'])

        with patch.object(app.colab_monitor, 'start_keepalive') as start_ka:
            ka_start_h = make_handler('/api/colab-keepalive/start', {'session': 'gpu-monitor-l4-1', 'gpu_model': 'L4'})
            ka_start_h.do_POST()
            start_ka.assert_called_once_with('gpu-monitor-l4-1', gpu_model='L4')
            self.assertTrue(ka_start_h.send.call_args.args[0]['ok'])

        with patch.object(app.colab_monitor, 'stop_keepalive') as stop_ka:
            ka_stop_h = make_handler('/api/colab-keepalive/stop', {})
            ka_stop_h.do_POST()
            stop_ka.assert_called_once_with(session=None, remote=True)
            self.assertTrue(ka_stop_h.send.call_args.args[0]['ok'])

        with patch.object(app.colab_monitor, 'stop_keepalive') as stop_ka:
            ka_stop_one = make_handler('/api/colab-keepalive/stop', {'session': 'gpu-monitor-l4-1'})
            ka_stop_one.do_POST()
            stop_ka.assert_called_once_with(session='gpu-monitor-l4-1', remote=True)
            self.assertTrue(ka_stop_one.send.call_args.args[0]['ok'])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(ui, 'CONFIG_PATH', root / 'config.local.json'), \
                    patch.object(ui, 'LOCAL', root / '.local'):
                ka_auto_h = make_handler('/api/colab-keepalive/auto', {'enabled': False})
                ka_auto_h.do_POST()
                self.assertEqual(ka_auto_h.send.call_args.args[0], {'ok': True, 'auto_keepalive': False})
                self.assertFalse(app.colab_monitor.snapshot()['auto_keepalive'])
                self.assertFalse(app.config('colab')['colab_keep_alive'])

    def test_keepalive_startup_retries_transient_error(self):
        worker = ColabMonitor(Path(self.temp.name), keepalive_interval=0.05)
        try:
            with patch.object(worker, '_ensure_remote_keepalive', side_effect=[ValueError('booting'), ('ok', 777)]), \
                    patch.object(worker, '_session_kernel_state', side_effect=['idle', 'idle', 'gone']):
                worker.start_keepalive('gpu-monitor-l4-1', gpu_model='L4')
                worker.keepalive_thread.join(timeout=2)
            self.assertEqual(worker.snapshot()['keepalive']['phase'], 'stopped')
            self.assertTrue(any('PID 777' in row['text'] for row in worker.snapshot()['logs']))
        finally:
            worker.stop_keepalive(remote=False)

    def test_dynamic_auto_keepalive_respected_by_run(self):
        self.worker._preflight = Mock()

        def alloc_and_flip(_model):
            self.worker.set_auto_keepalive(True)
            return 'gpu-monitor-a100-7', ''

        self.worker.set_auto_keepalive(False)
        self.worker._allocate = Mock(side_effect=alloc_and_flip)
        with patch.object(self.worker, 'start_keepalive') as start_ka:
            self.worker._run(['A100'], keep_alive='auto')
        start_ka.assert_called_once_with('gpu-monitor-a100-7', gpu_model='A100')


if __name__ == '__main__':
    unittest.main()
