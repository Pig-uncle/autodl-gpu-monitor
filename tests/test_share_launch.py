import sys
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import share_main

class LaunchTests(TestCase):
 def test_direct_entry_runs_single_foreground_server(self):
  with patch('ui.main') as run, patch('share_main.webbrowser.open') as opened, patch.object(sys,'argv',['app.exe']):
   share_main.main();run.assert_called_once();opened.assert_not_called();self.assertEqual(sys.argv,['app.exe','--port','18765'])
 def test_bat_entry_matches_direct(self):
  with patch('ui.main') as run, patch('share_main.webbrowser.open') as opened, patch.object(sys,'argv',['app.exe','--serve']):
   share_main.main();run.assert_called_once();opened.assert_not_called();self.assertEqual(sys.argv,['app.exe','--port','18765'])
 def test_colab_entry_selects_colab_platform(self):
  with patch('ui.main') as run, patch('share_main.webbrowser.open') as opened, patch.object(sys,'argv',['app.exe','--colab']):
   share_main.main();run.assert_called_once();opened.assert_not_called();self.assertEqual(sys.argv,['app.exe','--port','18765','--colab'])
 def test_autodl_entry_selects_autodl_platform(self):
  with patch('ui.main') as run, patch('share_main.webbrowser.open') as opened, patch.object(sys,'argv',['app.exe','--autodl']):
   share_main.main();run.assert_called_once();opened.assert_not_called();self.assertEqual(sys.argv,['app.exe','--port','18765','--autodl'])
 def test_colab_entry_can_skip_browser_for_background_validation(self):
  with patch('ui.main') as run, patch('share_main.webbrowser.open') as opened, patch.object(sys,'argv',['app.exe','--colab','--no-browser']):
   share_main.main();run.assert_called_once();opened.assert_not_called();self.assertEqual(sys.argv,['app.exe','--port','18765','--colab','--no-browser'])
 def test_same_service_reused(self):
  error=OSError(98,'address in use')
  with patch('ui.main',side_effect=error),patch('share_main.inspect',return_value=True),patch('share_main.choose_duplicate_action',return_value='1'),patch('share_main.webbrowser.open') as opened,patch.object(sys,'argv',['app.exe']):
   share_main.main();opened.assert_called_once_with(share_main.URL)
 def test_duplicate_choice_restart_shuts_down_and_starts_again(self):
  error=OSError(98,'address in use')
  with patch('ui.main',side_effect=[error,None]) as run,patch('share_main.inspect',return_value=True),patch('share_main.choose_duplicate_action',return_value='2'),patch('share_main.request_shutdown',return_value=True) as stop,patch.object(sys,'argv',['app.exe']):
   share_main.main();stop.assert_called_once();self.assertEqual(run.call_count,2)
 def test_duplicate_choice_shutdown_stops_existing_service(self):
  error=OSError(98,'address in use')
  with patch('ui.main',side_effect=error) as run,patch('share_main.inspect',return_value=True),patch('share_main.choose_duplicate_action',return_value='3'),patch('share_main.request_shutdown',return_value=True) as stop,patch('share_main.webbrowser.open') as opened,patch.object(sys,'argv',['app.exe']):
   share_main.main();stop.assert_called_once();opened.assert_not_called();run.assert_called_once()
 def test_unknown_service_not_opened(self):
  error=OSError(98,'address in use')
  with patch('ui.main',side_effect=error),patch('share_main.inspect',return_value=False),patch('share_main.webbrowser.open') as opened,patch.object(sys,'argv',['app.exe']):
   with self.assertRaises(SystemExit): share_main.main()
   opened.assert_not_called()
 def test_other_errors_not_misreported_as_port_conflicts(self):
  with patch('ui.main',side_effect=OSError(5,'permission denied')),patch.object(sys,'argv',['app.exe']):
   with self.assertRaises(OSError): share_main.main()

if __name__=='__main__':main()
