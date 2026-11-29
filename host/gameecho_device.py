"""Device test cleanup is mandatory, including failed runs."""
from contextlib import contextmanager
import re
import subprocess
import time


def shell(adb, serial, command):
    return subprocess.check_output([adb, '-s', serial, 'shell', command], timeout=20).decode('utf-8', errors='replace')


def display_off(adb, serial):
    shell(adb, serial, 'input keyevent KEYCODE_SLEEP')
    for _ in range(20):
        state = shell(adb, serial, 'dumpsys display')
        matches = re.findall(r'mScreenState=(\w+)', state)
        if matches and all(value == 'OFF' for value in matches):
            return {'verified': True, 'display_states': matches}
        time.sleep(.5)
    raise RuntimeError('Display OFF not verified; observed ' + repr(matches))


@contextmanager
def test_device(adb, serial, cleanup_record=None):
    try:
        yield
    finally:
        try:
            result = display_off(adb, serial)
            if cleanup_record is not None: cleanup_record.update(result)
        except BaseException as exc:
            if cleanup_record is not None:
                cleanup_record.update(verified=False, error=str(exc))
            raise
