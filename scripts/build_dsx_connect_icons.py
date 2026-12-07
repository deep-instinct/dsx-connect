#!/usr/bin/env python3
"""Build DSX-Connect branding from the approved arrow SVG (requires rsvg-convert).

Run from any directory. ICO and ICNS bundles contain the generated PNG sizes.
"""
from pathlib import Path
import json
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'docs/assets/icons/dsx-connect-v1-slanted-arrows.svg'
DOCS = ROOT / 'docs/assets'
WEB = ROOT / 'dsx_connect_v2/dsx_connect_v2/ui/assets'
DESKTOP = ROOT / 'dsx_connect_v1/desktop/build/icons'
LEGACY = ROOT / 'dsx_connect_v1/app/static/images'


def svg(paths, color='#deff5b', background=None):
    tile = f'<rect width="128" height="128" rx="24" fill="{background}"/>' if background else ''
    transform = 'translate(8 17.625) scale(.875)' if background else 'translate(0 11)'
    shapes = ''.join(f'<path d="{p}"/>' for p in paths)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" role="img" aria-label="DSX-Connect">{tile}<g fill="{color}" transform="{transform}">{shapes}</g></svg>\n'


def render(source, dest, size):
    subprocess.run(['rsvg-convert', '-w', str(size), '-h', str(size), '-o', str(dest), str(source)], check=True)


def ico(dest, images):
    header = struct.pack('<HHH', 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = [], []
    for size, path in images:
        payload = path.read_bytes()
        entries.append(struct.pack('<BBBBHHII', size if size < 256 else 0, size if size < 256 else 0, 0, 0, 1, 32, len(payload), offset))
        data.append(payload)
        offset += len(payload)
    dest.write_bytes(header + b''.join(entries) + b''.join(data))


def main():
    if not shutil.which('rsvg-convert'):
        raise SystemExit('Install librsvg (rsvg-convert) before generating icons.')
    paths = [p.attrib['d'] for p in ET.parse(SOURCE).iter('{http://www.w3.org/2000/svg}path')]
    assert len(paths) == 2
    for directory in [DOCS/'icons', WEB/'icons', DESKTOP, LEGACY]:
        directory.mkdir(parents=True, exist_ok=True)
    plain = svg(paths)
    tile = svg(paths, background='#121c2b')
    for base in [DOCS/'icons', WEB/'icons']:
        for name, content in [('dsx-connect-icon', plain), ('dsx-connect-icon-squircle', tile)]:
            source = base/f'{name}.svg'
            source.write_text(content)
            for size in [16, 32, 48, 64, 128, 180, 192, 256, 512, 1024]:
                render(source, base/f'{name}-{size}.png', size)
        ico(base/'favicon.ico', [(n, base/f'dsx-connect-icon-squircle-{n}.png') for n in [16, 32, 48, 256]])
    for suffix, color in [('', '#deff5b'), ('-white', '#ffffff'), ('-black', '#121c2b'), ('-blue', '#278ddd')]:
        (DOCS/f'dsx-connect-icon{suffix}.svg').write_text(svg(paths, color))
    (DOCS/'dsx-connect-icon-darkbg.svg').write_text(tile)
    shapes = ''.join(f'<path d="{p}"/>' for p in paths)
    (DOCS/'dsx-header-logo.svg').write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 64" role="img" aria-label="DSX-Connect"><g transform="translate(0 7) scale(.46875)" fill="#278ddd">{shapes}</g><text x="72" y="42" font-family="Segoe UI,Arial,sans-serif" font-size="32" fill="#278ddd" font-weight="500">DSX-Connect</text></svg>\n')
    for name in ['dsx-connect-icon.svg', 'dsx-connect-icon-outline.svg']:
        (LEGACY/name).write_text(plain if 'outline' not in name else svg(paths, '#121c2b'))
    render(DOCS/'icons/dsx-connect-icon-squircle.svg', LEGACY/'dsx-connect-icon2.png', 128)
    for size in [16, 32]:
        shutil.copyfile(DOCS/f'icons/dsx-connect-icon-squircle-{size}.png', LEGACY/f'favicon-{size}x{size}.png')
    shutil.copyfile(DOCS/'icons/favicon.ico', LEGACY/'favicon.ico')
    for size in [16, 32, 48, 64, 128, 256, 512, 1024]:
        shutil.copyfile(DOCS/f'icons/dsx-connect-icon-squircle-{size}.png', DESKTOP/f'{size}x{size}.png')
    shutil.copyfile(DOCS/'icons/favicon.ico', DESKTOP/'dsx-connect-desktop.ico')
    chunks = []
    for kind, size in [('icp4',16),('icp5',32),('icp6',64),('ic07',128),('ic08',256),('ic09',512),('ic10',1024),('ic11',32),('ic12',64),('ic13',256),('ic14',512)]:
        payload = (DOCS/f'icons/dsx-connect-icon-squircle-{size}.png').read_bytes()
        chunks.append(kind.encode('ascii') + struct.pack('>I', 8+len(payload)) + payload)
    data = b''.join(chunks)
    (DESKTOP/'dsx-connect-desktop.icns').write_bytes(b'icns' + struct.pack('>I',8+len(data)) + data)
    manifest = json.loads((WEB/'manifest.webmanifest').read_text())
    manifest['icons'] = [{'src':f'/api/v1/ui-static/icons/dsx-connect-icon-squircle-{size}.png', 'sizes':f'{size}x{size}', 'type':'image/png', 'purpose':'any'} for size in [16,32,128,192,512]]
    manifest['theme_color'] = '#121c2b'
    manifest['background_color'] = '#121c2b'
    (WEB/'manifest.webmanifest').write_text(json.dumps(manifest, indent=2)+'\n')

if __name__ == '__main__':
    main()
