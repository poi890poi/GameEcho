import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
import gameecho_apk as apk


class ApkEvidenceTests(unittest.TestCase):
    def test_markers_across_chunk_boundaries_and_scan_limit(self):
        data = b'prefix UnityMain\0 2017.4.30f1\0 vkQueueSubmit\0'
        found = apk.scan(io.BytesIO(data), len(data), chunk_size=8)
        self.assertIn('UnityMain', found['literal_markers'])
        self.assertIn('2017.4.30f1', found['version_markers'])
        limited = apk.scan(io.BytesIO(data), 3, chunk_size=8)
        self.assertEqual(limited['scanned_bytes'], 3)
        self.assertEqual(limited['literal_markers'], [])
        split_version = apk.scan(io.BytesIO(b'2017.4.30f12\0'), 100, chunk_size=11)
        self.assertEqual(split_version['version_markers'], ['2017.4.30f12'])

    def test_inventory_labels_static_evidence_and_does_not_extract(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / 'test.apk'
            with zipfile.ZipFile(str(p), 'w') as z:
                z.writestr('lib/arm64-v8a/libtest.so', b'UnityMain\0eglSwapBuffers\0')
                z.writestr('assets/bin/Data/globalgamemanagers', b'\0' * 20 + b'2017.4.30f1\0')
                z.writestr('assets/bin/Data/boot.config', 'wait-for-native-debugger=0\nprivate-token=secret')
                z.writestr('../outside.txt', 'must not extract')
            result = apk.inspect_apk(p, scan_limit=10)
            self.assertFalse(result['native_libraries'][0]['scan_complete'])
            self.assertEqual(result['boot_config']['assets/bin/Data/boot.config'], {'wait-for-native-debugger': '0'})
            self.assertEqual(list(Path(directory).iterdir()), [p])
            self.assertIn('Static presence only', result['interpretation'])
