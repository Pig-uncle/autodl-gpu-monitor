import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
import setup_env


class SetupEnvTests(TestCase):
    def test_check_only_reports_ready_when_venv_wsl_and_colab_present(self):
        ok_proc = SimpleNamespace(returncode=0, stdout='Linux\n/home/u/.local/bin/colab\n', stderr='')
        with patch.object(setup_env, 'VENV_PYTHON', Path(__file__)), \
             patch('setup_env.shutil.which', return_value='wsl.exe'), \
             patch('setup_env.run_cmd', return_value=ok_proc):
            self.assertEqual(setup_env.main(['--check-only']), 0)

    def test_wsl_missing_skips_colab_install_but_succeeds_for_autodl(self):
        ok_proc = SimpleNamespace(returncode=0, stdout='', stderr='')
        with patch.object(setup_env, 'VENV_PYTHON', Path(__file__)), \
             patch('setup_env.shutil.which', return_value=None), \
             patch('setup_env.run_cmd', return_value=ok_proc) as run_mock:
            self.assertEqual(setup_env.main(['--check-only']), 0)
            self.assertEqual(run_mock.call_count, 1)

    def test_colab_cli_auto_installs_when_missing_in_wsl(self):
        responses = [
            SimpleNamespace(returncode=1, stdout='', stderr='not found'),  # probe fails
            SimpleNamespace(returncode=0, stdout='installed', stderr=''),  # install succeeds
            SimpleNamespace(returncode=0, stdout='/home/u/.local/bin/colab\n', stderr=''),  # verify succeeds
        ]
        with patch('setup_env.run_cmd', side_effect=responses) as run_mock:
            self.assertTrue(setup_env.ensure_wsl_colab_cli(check_only=False))
            self.assertEqual(run_mock.call_count, 3)


if __name__ == '__main__':
    main()
