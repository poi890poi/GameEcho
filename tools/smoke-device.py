"""Exercise debug-app import integrity, replay, cancellation, and SoC rejection."""
import argparse
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'host'))
from gameecho_device import test_device
spec = importlib.util.spec_from_file_location('gameecho', ROOT / 'host/gameecho.py')
ge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ge)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb'); parser.add_argument('--serial', required=True)
    parser.add_argument('--apk', required=True); parser.add_argument('--output-dir', default='artifacts/device-smoke')
    args = parser.parse_args()
    receipt = {}
    try:
        with test_device(args.adb, args.serial, receipt):
            try:
                run_tests(args)
            finally:
                ge.Adb(args.adb, args.serial).run('shell', 'am force-stop ' + ge.APP)
    finally:
        output = Path(args.output_dir); output.mkdir(parents=True, exist_ok=True)
        ge.write_json(output / 'cleanup.json', receipt)
        print('Display cleanup:', receipt)


def run_tests(args):
    output = Path(args.output_dir); output.mkdir(parents=True, exist_ok=True)
    adb = ge.Adb(args.adb, args.serial)
    profile = output / 'demo.json'
    subprocess.run([sys.executable, str(ROOT / 'host/gameecho.py'), 'demo', '--output', str(profile)], check=True)
    # Force CRLF to exercise the Windows transfer regression on every host OS.
    raw = profile.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
    profile.write_bytes(raw)
    result = output / 'success.json'
    ge.replay(argparse.Namespace(adb=args.adb, serial=args.serial, apk=args.apk, profile=str(profile), output=str(result)))
    success = json.loads(result.read_text())
    transferred = adb.run('exec-out', 'run-as ' + ge.APP + ' cat files/profile.json', stdout=subprocess.PIPE).stdout
    assert transferred == raw, 'Profile transport changed bytes'
    assert success['profile_sha256'] == hashlib.sha256(raw).hexdigest()
    assert success['complete'] and len(success['cpu']) == 2
    assert all(len(w['bins']) == 25 for w in success['cpu'])
    assert success['missing_gpu_intervals'] == 0

    def launch(data):
        adb.run('shell', 'am force-stop ' + ge.APP)
        adb.run('shell', '-T', "run-as {} sh -c 'rm -f files/latest-result.json && base64 -d > files/profile.json'".format(ge.APP), input=base64.b64encode(data))
        adb.run('shell', 'am start -W -n ' + ge.APP + '/.MainActivity --ez load_private_profile true --ez autorun true')

    launch(raw)
    time.sleep(2)
    adb.run('shell', 'input keyevent KEYCODE_HOME')
    cancellation = None
    for _ in range(20):
        time.sleep(0.5)
        try:
            cancellation = json.loads(adb.text('exec-out', 'run-as ' + ge.APP + ' cat files/latest-result.json'))
            break
        except (subprocess.CalledProcessError, ValueError):
            pass
    assert cancellation and not cancellation['complete'] and cancellation['cancelled'], 'Backgrounding must cancel and mark incomplete'
    ge.write_json(output / 'cancelled.json', cancellation)

    incompatible = json.loads(raw); incompatible['kind'] = 'pmu-synthetic'; incompatible['soc'] = 'intentionally-incompatible-test-soc'
    launch(json.dumps(incompatible).encode('utf-8'))
    time.sleep(1)
    ui_path = '/data/local/tmp/gameecho-smoke-ui.xml'
    try:
        adb.run('shell', 'uiautomator dump ' + ui_path)
        ui = adb.text('exec-out', 'cat ' + ui_path)
        assert 'SoC mismatch' in ui, 'Expected visible SoC rejection'
    finally:
        adb.run('shell', 'rm -f ' + ui_path)
    try:
        adb.text('shell', 'run-as ' + ge.APP + ' test -e files/latest-result.json')
    except subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError('Rejected profile must not produce a completed run')
    # Return to a usable imported demo without starting additional work.
    adb.run('shell', 'am force-stop ' + ge.APP)
    adb.run('shell', '-T', "run-as {} sh -c 'base64 -d > files/profile.json'".format(ge.APP), input=base64.b64encode(raw))
    adb.run('shell', 'am start -W -n ' + ge.APP + '/.MainActivity --ez load_private_profile true')
    summary = {'profile_transport_integrity': 'pass', 'synthetic_replay': 'pass', 'background_cancellation': 'pass', 'soc_rejection': 'pass',
               'workers': len(success['cpu']), 'nominal_instructions': success['nominal_instructions'],
               'deadline_misses': success['deadline_misses'], 'gpu_frames': len(success['gpu']['frames']),
               'scope': 'Replay plumbing only; no rooted PMU capture or performance/power equivalence claim.'}
    ge.write_json(output / 'summary.json', summary)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
