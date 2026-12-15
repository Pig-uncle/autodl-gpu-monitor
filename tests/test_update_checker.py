import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import update_checker as updates


def release(version, *, preview=False, draft=False, uploaded=True):
    return {'tag_name': version, 'draft': draft, 'prerelease': preview,
            'html_url': 'https://example.invalid/untrusted',
            'assets': [{'name': f'AutoDL-GPU-Monitor-Windows-{version}.zip',
                        'state': 'uploaded' if uploaded else 'starter', 'size': 123}]}


def response(rows, link=''):
    stream = io.BytesIO(json.dumps(rows).encode('utf-8'))
    stream.headers = {'Link': link}
    return stream


class GitHubReleaseTests(unittest.TestCase):
    def test_checks_every_page_anonymously_and_requires_a_windows_package(self):
        with patch.object(updates, 'urlopen', side_effect=[
            response([release('v0.2.9'), release('v0.3.0', uploaded=False),
                      release('v0.4.0', draft=True), release('version-five')],
                     '<https://example.invalid/page2>; rel="next"'),
            response([release('v0.2.10', preview=True),
                      {**release('v0.5.0'), 'assets': []}]),
        ]) as get:
            result = updates.fetch_releases()
        self.assertEqual([item.tag for item in result], ['v0.2.9', 'v0.2.10'])
        self.assertGreater(result[1].version, result[0].version)
        for page, call in enumerate(get.call_args_list, 1):
            request = call.args[0]
            self.assertEqual(request.full_url, f'{updates.RELEASES_API}?per_page=100&page={page}')
            self.assertNotIn('Authorization', request.headers)
            self.assertNotIn('Cookie', request.headers)

    def test_accepts_windows_setup_installer_asset(self):
        row = {
            'tag_name': 'v0.4.0', 'draft': False, 'prerelease': False,
            'assets': [{'name': 'AutoDL-GPU-Monitor-Setup-v0.4.0.exe', 'state': 'uploaded', 'size': 456}],
        }
        parsed = updates.windows_release(row)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.tag, 'v0.4.0')


class ReleaseCheckerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = Path(folder.name) / 'update-settings.json'
        version = patch.object(updates, 'APP_VERSION', '0.2.8')
        version.start()
        self.addCleanup(version.stop)

    @staticmethod
    def stop(checker):
        checker.stop()
        checker._thread.join(timeout=2)

    def checker(self, fetch):
        checker = updates.ReleaseChecker(self.settings, fetch)
        checker.start()
        self.addCleanup(self.stop, checker)
        return checker

    def wait_for(self, checker, status):
        with checker._condition:
            self.assertTrue(checker._condition.wait_for(lambda: checker.snapshot()['status'] == status, timeout=3))
        return checker.snapshot()

    def test_stable_by_default_and_preview_opt_in(self):
        fetch = Mock(return_value=[updates.windows_release(release('v0.2.10', preview=True)),
                                   updates.windows_release(release('v0.2.9'))])
        checker = self.checker(fetch)
        selected = self.wait_for(checker, 'available')
        self.assertEqual(selected['new_version'], 'v0.2.9')
        self.assertEqual(selected['release_url'], updates.RELEASE_PAGE + 'v0.2.9')
        self.assertFalse(selected['prerelease'])
        preview = checker.set_channel(True)
        self.assertEqual(preview['new_version'], 'v0.2.10')
        self.assertTrue(preview['prerelease'])
        fetch.assert_called_once()

    def test_older_stable_and_current_preview_do_not_prompt_to_update(self):
        checker = self.checker(lambda: [updates.windows_release(release('v0.2.5')),
                                       updates.windows_release(release('v0.2.8', preview=True))])
        self.assertFalse(self.wait_for(checker, 'current')['show_prompt'])
        self.assertEqual(checker.set_channel(True)['status'], 'current')

    def test_deferring_survives_restart_and_is_specific_to_the_version(self):
        stable = updates.windows_release(release('v0.2.9'))
        preview = updates.windows_release(release('v0.2.10', preview=True))
        checker = self.checker(lambda: [stable])
        self.wait_for(checker, 'available')
        checker.set_channel(True)
        self.assertFalse(checker.defer(stable.tag)['show_prompt'])
        self.stop(checker)

        restarted = self.checker(lambda: [stable])
        state = self.wait_for(restarted, 'available')
        self.assertTrue(state['include_prerelease'])
        self.assertFalse(state['show_prompt'])
        self.assertEqual(state['release_url'], updates.RELEASE_PAGE + stable.tag)
        with patch.object(updates.time, 'time', return_value=updates.time.time() + updates.DAILY_INTERVAL + 1):
            self.assertTrue(restarted.snapshot()['show_prompt'])
        self.stop(restarted)

        newer = self.checker(lambda: [stable, preview])
        self.assertTrue(self.wait_for(newer, 'available')['show_prompt'])
        with self.assertRaisesRegex(ValueError, '版本已变化'):
            newer.defer(stable.tag)

    def test_concurrent_manual_requests_share_an_in_flight_check(self):
        running, release_fetch = threading.Event(), threading.Event()

        def blocked_fetch():
            running.set()
            release_fetch.wait(timeout=2)
            return []

        fetch = Mock(side_effect=blocked_fetch)
        checker = self.checker(fetch)
        try:
            self.assertTrue(running.wait(timeout=2))
            for _ in range(5):
                self.assertEqual(checker.request_check()['status'], 'checking')
        finally:
            release_fetch.set()
        self.wait_for(checker, 'current')
        fetch.assert_called_once()

    def test_automatic_check_runs_at_startup_and_again_after_interval(self):
        checked_twice = threading.Event()

        def mark_check():
            if fetch.call_count >= 2:
                checked_twice.set()
            return []

        fetch = Mock(side_effect=mark_check)
        with patch.multiple(updates, DAILY_INTERVAL=0.05, CHECK_COOLDOWN=0.01):
            checker = self.checker(fetch)
            try:
                self.assertTrue(checked_twice.wait(timeout=2))
            finally:
                self.stop(checker)

    def test_manual_check_refreshes_the_cached_result(self):
        fresh = updates.windows_release(release('v0.2.9'))
        fetch = Mock(side_effect=[[], [fresh]])
        with patch.object(updates, 'CHECK_COOLDOWN', 0):
            checker = self.checker(fetch)
            try:
                self.wait_for(checker, 'current')
                self.assertEqual(checker.request_check()['status'], 'checking')
                self.assertEqual(self.wait_for(checker, 'available')['new_version'], fresh.tag)
                self.assertEqual(fetch.call_count, 2)
            finally:
                self.stop(checker)

    def test_network_and_rate_limit_failures_have_recoverable_status(self):
        for error in (URLError('offline'), HTTPError(updates.RELEASES_API, 429, 'Too many requests', {'Retry-After': '120'}, None)):
            with self.subTest(error=error):
                fetch = Mock(side_effect=error)
                checker = self.checker(fetch)
                self.assertFalse(self.wait_for(checker, 'unavailable')['show_prompt'])
                self.assertFalse(checker.request_check()['can_check'])
                fetch.assert_called_once()
                self.stop(checker)


if __name__ == '__main__':
    unittest.main()
