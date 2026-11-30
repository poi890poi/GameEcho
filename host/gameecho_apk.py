"""Local APK evidence inventory. Static markers are never runtime workload metrics."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
import struct
import zipfile

MARKERS = [b'UnityMain', b'UnityGfxDeviceW', b'UnityPlayer', b'il2cpp_init',
           b'Il2cpp', b'vkQueueSubmit', b'vkQueuePresentKHR', b'eglSwapBuffers',
           b'glDrawElements', b'AThermal_getThermalHeadroom',
           b'AThermal_getCurrentThermalStatus', b'APerformanceHint',
           b'PerformanceHintManager', b'GameStateService', b'Swappy', b'FMOD']
# Require a real delimiter: a chunk boundary must not manufacture a shorter version.
VERSION = re.compile(rb'\b20[0-9]{2}\.[0-9]+\.[0-9]+[abfp][0-9]+(?=[^A-Za-z0-9_])')


def sha_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''): h.update(block)
    return h.hexdigest()


def scan(stream, limit, chunk_size=1024 * 1024):
    """Bounded streaming scan with overlap for markers spanning chunk boundaries."""
    seen, versions, tail, count, header = set(), set(), b'', 0, b''
    while count < limit:
        block = stream.read(min(chunk_size, limit - count))
        if not block: break
        header = (header + block)[:20]
        count += len(block); data = tail + block
        seen.update(m.decode('ascii') for m in MARKERS if m in data)
        versions.update(v.decode('ascii') for v in VERSION.findall(data))
        tail = data[-128:]
    machine = None
    if len(header) >= 20 and header[:4] == b'\x7fELF' and header[5] in (1, 2):
        machine = struct.unpack(('<' if header[5] == 1 else '>') + 'H', header[18:20])[0]
    return {'scanned_bytes': count, 'literal_markers': sorted(seen),
            'version_markers': sorted(versions), 'elf_machine': machine}


def inspect_apk(path, scan_limit=512 * 1024 * 1024):
    path = Path(path)
    result = {'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha_file(path),
              'native_libraries': [], 'dex_markers': [], 'asset_header_markers': [],
              'boot_config': {}, 'interpretation': 'Static presence only; not proof of active code or dynamic work'}
    with zipfile.ZipFile(str(path)) as archive:
        entries = archive.infolist()
        result['entry_count'] = len(entries)
        result['uncompressed_bytes'] = sum(e.file_size for e in entries)
        assets = [e for e in entries if e.filename.startswith('assets/')]
        result['assets'] = {'count': len(assets), 'bytes': sum(e.file_size for e in assets),
                            'extensions': dict(collections.Counter(Path(e.filename).suffix for e in assets))}
        for entry in entries:
            name = entry.filename
            if name.endswith('.so') or name.endswith('.dex'):
                with archive.open(entry) as stream: evidence = scan(stream, scan_limit)
                evidence.update(entry=name, bytes=entry.file_size,
                                scan_complete=evidence['scanned_bytes'] == entry.file_size)
                result['native_libraries' if name.endswith('.so') else 'dex_markers'].append(evidence)
            elif name.endswith('/globalgamemanagers') or name.endswith('/global-metadata.dat'):
                with archive.open(entry) as stream: data = stream.read(256)
                result['asset_header_markers'].append({'entry': name,
                    'version_markers': sorted(set(v.decode('ascii') for v in VERSION.findall(data))),
                    'mhy_header': data.startswith(b'MHY\0')})
            elif name.endswith('/boot.config'):
                with archive.open(entry) as stream: data = stream.read(16384)
                allowed = {'wait-for-native-debugger', 'gfx-enable-gfx-jobs',
                           'gfx-enable-native-gfx-jobs', 'scripting-runtime-version'}
                result['boot_config'][name] = dict(line.split('=', 1) for line in
                    data.decode('utf-8', errors='replace').splitlines()
                    if '=' in line and line.split('=', 1)[0] in allowed)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', required=True, help='Local directory containing APK splits')
    parser.add_argument('--output', required=True, help='Use ignored artifacts/ for generated evidence')
    args = parser.parse_args()
    paths = sorted(Path(args.directory).glob('*.apk'))
    if not paths: parser.error('No APKs in the supplied directory')
    output = Path(args.output)
    if output.exists(): parser.error('Output exists; preserve evidence and use a fresh path')
    result = {'version': 1, 'kind': 'static-apk-evidence', 'apks': [inspect_apk(p) for p in paths],
              'unmeasured': ['active graphics API', 'dynamic instruction counts', 'thread task dependencies',
                             'memory access patterns', 'DRAM bandwidth', 'GPU work', 'power and energy']}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(output.resolve()), 'apk_count': len(paths),
                      'native_library_count': sum(len(p['native_libraries']) for p in result['apks'])}))


if __name__ == '__main__': main()
