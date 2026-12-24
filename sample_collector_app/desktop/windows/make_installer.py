"""Generate WiX v4 source from a PyInstaller onedir build, including every runtime file.

One component per file, with deterministic IDs and GUIDs, keeps MSI repair and
major upgrades stable as the Python dependency tree changes.
"""
import argparse
import hashlib
from pathlib import Path
import re
import uuid
import xml.etree.ElementTree as ET

NS = 'http://wixtoolset.org/schemas/v4/wxs'
UPGRADE_CODE = '8475279E-4F6E-487D-B267-26A35A10FD7A'
COMPONENT_NAMESPACE = uuid.UUID('dceddaef-71d4-4ae0-b330-953bc7f66ed4')
ET.register_namespace('', NS)


def generate(payload: Path, output: Path, version: str, icon: Path):
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('MSI version must be major.minor.patch')
    major, minor, build = map(int, version.split('.'))
    if major > 255 or minor > 255 or build > 65535:
        raise ValueError('MSI version exceeds Windows Installer limits')
    if not (payload / 'Sample Collector.exe').is_file():
        raise ValueError('Missing Sample Collector.exe in PyInstaller output')

    def add(parent, tag, **attrs):
        return ET.SubElement(parent, f'{{{NS}}}{tag}', attrs)

    root = ET.Element(f'{{{NS}}}Wix')
    package = add(root, 'Package', Name='Sample Collector', Manufacturer='Deep Instinct',
                  Version=version, UpgradeCode=UPGRADE_CODE, Scope='perMachine', Language='1033')
    add(package, 'MajorUpgrade', DowngradeErrorMessage='A newer Sample Collector is already installed.')
    add(package, 'MediaTemplate', EmbedCab='yes')
    add(package, 'Icon', Id='AppIcon', SourceFile=str(icon.resolve()))
    add(package, 'Property', Id='ARPPRODUCTICON', Value='AppIcon')
    program_files = add(package, 'StandardDirectory', Id='ProgramFiles64Folder')
    install = add(program_files, 'Directory', Id='INSTALLFOLDER', Name='Sample Collector')
    menu = add(package, 'StandardDirectory', Id='ProgramMenuFolder')
    feature = add(package, 'Feature', Id='Main', Title='Sample Collector', Level='1')
    directories = {Path('.'): install}
    for path in sorted(payload.rglob('*')):
        if not path.is_file():
            continue
        relative = path.relative_to(payload)
        parent = Path('.')
        for part in relative.parts[:-1]:
            child = parent / part
            if child not in directories:
                ident = hashlib.sha256(child.as_posix().encode()).hexdigest()[:24]
                directories[child] = add(directories[parent], 'Directory', Id='D' + ident, Name=part)
            parent = child
        key = relative.as_posix()
        ident = hashlib.sha256(key.encode()).hexdigest()[:24]
        component = add(directories[parent], 'Component', Id='C' + ident,
                        Guid=str(uuid.uuid5(COMPONENT_NAMESPACE, key)), Bitness='always64')
        file = add(component, 'File', Id='F' + ident, Source=str(path.resolve()), KeyPath='yes')
        if key == 'Sample Collector.exe':
            add(file, 'Shortcut', Id='StartMenuShortcut', Directory='ProgramMenuFolder',
                Name='Sample Collector', Advertise='yes', WorkingDirectory='INSTALLFOLDER',
                Icon='AppIcon')
        add(feature, 'ComponentRef', Id='C' + ident)
    ET.indent(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(output, encoding='utf-8', xml_declaration=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--icon', type=Path, required=True)
    args = parser.parse_args()
    generate(args.payload, args.output, args.version, args.icon)
