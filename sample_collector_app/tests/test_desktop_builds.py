"""Version guards prevent mismatched app and installer releases."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_version', ROOT / 'desktop/release_version.py')
release_version = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_version)


class DesktopVersionTests(unittest.TestCase):
    def fixture(self, directory, version='1.2.3', runtime='1.2.3'):
        root = Path(directory)
        (root / 'sample_collector_app/webapps').mkdir(parents=True)
        (root / 'pyproject.toml').write_text(f'[project]\nversion = "{version}"\n')
        (root / 'sample_collector_app/__init__.py').write_text(f'__version__ = "{runtime}"\n')
        (root / 'sample_collector_app/webapps/version.py').write_text(f'SE_TOOLS_VERSION = "{runtime}"\n')
        return root

    def test_repository_versions_match(self):
        self.assertRegex(release_version.resolve_version(), r'^\d+\.\d+\.\d+$')

    def test_rejects_runtime_version_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.fixture(directory, runtime='1.2.2')
            with self.assertRaisesRegex(ValueError, 'Version mismatch'):
                release_version.resolve_version(root)

    def test_rejects_versions_windows_installer_cannot_represent(self):
        for version in ['1.2.3rc1', '256.1.0', '1.256.0', '1.2.65536']:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                root = self.fixture(directory, version=version)
                with self.assertRaises(ValueError):
                    release_version.resolve_version(root)

    def test_accepts_windows_installer_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.fixture(directory, version='255.255.65535', runtime='255.255.65535')
            self.assertEqual(release_version.resolve_version(root), '255.255.65535')
