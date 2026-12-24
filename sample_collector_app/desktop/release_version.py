"""Read the package version and reject drift before building desktop artifacts."""
import argparse
import ast
import os
from pathlib import Path
import re
import tomllib

APP_ROOT = Path(__file__).resolve().parents[1]


def assignment(path, name):
    for statement in ast.parse(path.read_text()).body:
        if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in statement.targets):
            return ast.literal_eval(statement.value)
    raise ValueError(f'{path}: missing {name}')


def resolve_version(root=APP_ROOT):
    version = tomllib.loads((root / 'pyproject.toml').read_text())['project']['version']
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('Version must be major.minor.patch for MSI compatibility')
    major, minor, patch = map(int, version.split('.'))
    if major > 255 or minor > 255 or patch > 65535:
        raise ValueError('Version exceeds Windows Installer limits')
    for path, name in [('sample_collector_app/__init__.py', '__version__'),
                       ('sample_collector_app/webapps/version.py', 'SE_TOOLS_VERSION')]:
        if assignment(root / path, name) != version:
            raise ValueError(f'Version mismatch: {path} must match pyproject.toml ({version})')
    return version


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--github-output', action='store_true')
    args = parser.parse_args()
    version = resolve_version()
    if args.github_output:
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
            output.write(f'version={version}\n')
    print(version)
