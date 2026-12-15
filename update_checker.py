"""Check the project's public GitHub Releases from the local service."""

import http.client
import json
import re
import threading
import time
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app_version import APP_VERSION
from monitor import atomic_json


REPO = 'Pig-uncle/autodl-gpu-monitor'
RELEASES_API = f'https://api.github.com/repos/{REPO}/releases'
RELEASE_PAGE = f'https://github.com/{REPO}/releases/tag/'
DAILY_INTERVAL = 24 * 60 * 60
CHECK_COOLDOWN = 15
TAG_PATTERN = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')


class Release(NamedTuple):
    version: tuple
    tag: str
    prerelease: bool


def version_number(tag):
    if isinstance(tag, str) and len(tag) <= 32:
        match = TAG_PATTERN.fullmatch(tag)
        if match:
            return tuple(map(int, match.groups()))
    return None


def windows_release(row):
    if not isinstance(row, dict) or row.get('draft') is not False:
        return None
    tag = row.get('tag_name')
    version = version_number(tag)
    prerelease = row.get('prerelease')
    assets = row.get('assets')
    if version is None or type(prerelease) is not bool or not isinstance(assets, list):
        return None
    expected_names = {
        f'AutoDL-GPU-Monitor-Windows-{tag}.zip',
        f'AutoDL-GPU-Monitor-Setup-{tag}.exe',
    }
    for asset in assets:
        if (isinstance(asset, dict) and asset.get('name') in expected_names
                and asset.get('state') == 'uploaded' and type(asset.get('size')) is int
                and asset['size'] > 0):
            return Release(version, tag, prerelease)
    return None


def fetch_releases():
    releases = []
    # Use only the fixed public API. Follow pagination without taking a URL from the response.
    for page in range(1, 11):
        request = Request(f'{RELEASES_API}?per_page=100&page={page}', headers={
            'Accept': 'application/vnd.github+json',
            'User-Agent': f'AutoDL-GPU-Monitor/{APP_VERSION}',
            'X-GitHub-Api-Version': '2022-11-28',
        })
        with urlopen(request, timeout=8) as response:
            rows = json.load(response)
            if not isinstance(rows, list):
                raise ValueError('Unexpected GitHub release list')
            for row in rows:
                release = windows_release(row)
                if release is not None:
                    releases.append(release)
            if 'rel="next"' not in response.headers.get('Link', ''):
                return releases
    raise ValueError('Incomplete GitHub release list')


def retry_delay(error):
    if not isinstance(error, HTTPError) or error.code not in (403, 429):
        return CHECK_COOLDOWN
    headers = error.headers or {}
    delay = 60
    retry_after = headers.get('Retry-After', '')
    if re.fullmatch(r'[0-9]{1,10}', retry_after):
        delay = max(delay, int(retry_after))
    reset = headers.get('X-RateLimit-Reset', '')
    if headers.get('X-RateLimit-Remaining') == '0' and re.fullmatch(r'[0-9]{1,12}', reset):
        delay = max(delay, int(reset) - time.time())
    return delay


class ReleaseChecker:
    def __init__(self, settings_path, fetch=None):
        self._settings_path = settings_path
        self._settings = self._load_settings()
        self._fetch = fetch if fetch is not None else fetch_releases
        self._current_tag = f'v{APP_VERSION}'
        self._current_version = version_number(self._current_tag)
        self._condition = threading.Condition()
        self._thread = None
        self._stopped = False
        self._state = 'idle'
        self._releases = []
        self._next_check = self._manual_after = 0

    def _load_settings(self):
        try:
            saved = json.loads(self._settings_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = None
        if not isinstance(saved, dict):
            saved = {}
        version = saved.get('deferred_version')
        until = saved.get('deferred_until')
        valid_deferral = version_number(version) is not None and type(until) is int and until > 0
        return {'include_prerelease': saved.get('include_prerelease') is True,
                'deferred_version': version if valid_deferral else None,
                'deferred_until': until if valid_deferral else 0}

    def start(self):
        with self._condition:
            if self._thread is None and not self._stopped:
                self._thread = threading.Thread(target=self._run, name='release-checker', daemon=True)
                self._thread.start()

    def stop(self):
        with self._condition:
            self._stopped = True
            self._condition.notify_all()

    def _run(self):
        while True:
            with self._condition:
                while not self._stopped:
                    remaining = self._next_check - time.monotonic()
                    if remaining <= 0:
                        break
                    # Recheck the clock after sleep/resume, even if the OS paused the wait timer.
                    self._condition.wait(min(remaining, 60))
                if self._stopped:
                    return
                self._state = 'checking'
            try:
                releases = self._fetch()
                state, cooldown = 'checked', CHECK_COOLDOWN
            except (OSError, ValueError, http.client.HTTPException) as error:
                releases, state, cooldown = [], 'unavailable', retry_delay(error)
                if isinstance(error, HTTPError):
                    error.close()
            with self._condition:
                if self._stopped:
                    return
                self._state, self._releases = state, releases
                now = time.monotonic()
                self._next_check = now + max(DAILY_INTERVAL, cooldown)
                self._manual_after = now + cooldown
                self._condition.notify_all()

    def _latest(self):
        if self._state != 'checked':
            return None
        include_prerelease = self._settings['include_prerelease']
        return max((r for r in self._releases if r.version > self._current_version
                    and (include_prerelease or not r.prerelease)),
                   key=lambda r: r.version, default=None)

    def _snapshot(self):
        release = self._latest()
        deferred = release and (release.tag == self._settings['deferred_version']
                                and time.time() < self._settings['deferred_until'])
        status = self._state
        if status == 'checked':
            status = 'available' if release else 'current'
        return {'status': status, 'current_version': self._current_tag,
                'include_prerelease': self._settings['include_prerelease'],
                'can_check': status != 'checking' and time.monotonic() >= self._manual_after,
                'new_version': release.tag if release else None,
                'release_url': RELEASE_PAGE + release.tag if release else None,
                'prerelease': release.prerelease if release else False,
                'show_prompt': bool(release and not deferred)}

    def snapshot(self):
        with self._condition:
            return self._snapshot()

    def request_check(self):
        with self._condition:
            if self._state != 'checking' and time.monotonic() >= self._manual_after:
                self._state = 'checking'
                self._next_check = 0
                self._condition.notify_all()
            return self._snapshot()

    def set_channel(self, include_prerelease):
        if type(include_prerelease) is not bool:
            raise ValueError('请选择是否包含预发布版')
        with self._condition:
            if self._settings['include_prerelease'] != include_prerelease:
                settings = {**self._settings, 'include_prerelease': include_prerelease}
                atomic_json(self._settings_path, settings)
                self._settings = settings
            return self._snapshot()

    def defer(self, version):
        with self._condition:
            release = self._latest()
            if release is None or release.tag != version:
                raise ValueError('可更新的版本已变化，请重新查看')
            settings = {**self._settings, 'deferred_version': version,
                        'deferred_until': int(time.time() + DAILY_INTERVAL)}
            atomic_json(self._settings_path, settings)
            self._settings = settings
            return self._snapshot()
