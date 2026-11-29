import sys
from pathlib import Path
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
import gameecho_device as device


class CleanupTests(unittest.TestCase):
    def test_sleep_is_explicit_and_off_is_verified(self):
        with patch.object(device,'shell',side_effect=['','mScreenState=ON','mScreenState=OFF']) as sh, patch.object(device.time,'sleep'):
            result=device.display_off('adb','phone')
            self.assertTrue(result['verified'])
            self.assertEqual(sh.call_args_list[0][0][2],'input keyevent KEYCODE_SLEEP')

    def test_failure_also_runs_cleanup(self):
        with patch.object(device,'display_off',return_value={'verified':True}) as cleanup:
            with self.assertRaisesRegex(ValueError,'test failed'):
                with device.test_device('adb','phone'):raise ValueError('test failed')
            cleanup.assert_called_once_with('adb','phone')

    def test_dozing_is_not_mislabeled_off(self):
        with patch.object(device,'shell',return_value='mScreenState=DOZE_SUSPEND'), patch.object(device.time,'sleep'):
            with self.assertRaisesRegex(RuntimeError,'not verified'):device.display_off('adb','phone')

    def test_cleanup_failure_is_preserved_in_receipt(self):
        receipt = {}
        with patch.object(device, 'display_off', side_effect=RuntimeError('disconnected')):
            with self.assertRaisesRegex(RuntimeError, 'disconnected'):
                with device.test_device('adb', 'phone', receipt): pass
        self.assertFalse(receipt['verified'])
        self.assertEqual(receipt['error'], 'disconnected')

    def test_capture_cli_sleeps_after_collector_failure(self):
        import gameecho_unrooted as capture
        with patch.object(sys, 'argv', ['capture', '--serial', 'phone', '--package', 'game.test', '--output', 'unused']), \
                patch.object(capture, 'capture', side_effect=ValueError('collector failed')), \
                patch.object(capture, 'device_shell') as home, \
                patch.object(device, 'display_off', return_value={'verified': True}) as off:
            with self.assertRaises(SystemExit): capture.main()
        home.assert_called_once_with('adb', 'phone', 'input keyevent KEYCODE_HOME')
        off.assert_called_once_with('adb', 'phone')
