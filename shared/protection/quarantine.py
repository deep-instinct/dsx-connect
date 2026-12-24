"""Protected-asset-relative quarantine targets, independent of profile ownership."""
import posixpath
from urllib.parse import unquote, urlsplit

from shared.discovery.filters import normalize_path


def quarantine_relative_path(value):
    if not isinstance(value, str) or not value or value.startswith('/') or urlsplit(value).scheme:
        raise ValueError('quarantine_path_must_be_relative_to_protected_asset')
    decoded = unquote(value)
    if decoded.startswith('/') or '?' in value or '#' in value:
        raise ValueError('invalid_quarantine_path')
    normalize_path(decoded)
    return normalize_path(value)


def resolve_quarantine_directory(asset_root, target, *, source_relative='', preserve_relative_path=False, platform=''):
    target = quarantine_relative_path(target)
    parsed = urlsplit(asset_root)
    platform = platform.lower()
    if parsed.scheme in {'sharepoint', 'onedrive'}:
        # Canonical Graph selector: scheme://tenant/drive-id/protected-folder.
        parts = unquote(parsed.path).strip('/').split('/', 1)
        if not parsed.netloc or not parts[0]:
            raise ValueError('invalid_protected_asset_root')
        root = parts[1] if len(parts) > 1 else ''
    elif platform == 'filesystem' or (asset_root.startswith('/') and not parsed.scheme):
        root = asset_root.rstrip('/') or '/'
    elif platform in {'gcs','google_cloud_storage','s3','aws_s3','azure_blob','azure_blob_storage'}:
        if parsed.scheme:
            if not parsed.netloc:
                raise ValueError('invalid_protected_asset_root')
            root = unquote(parsed.path).strip('/')
        else:
            parts = asset_root.strip('/').split('/', 1)
            root = parts[1] if len(parts) > 1 else ''
    else:
        raise ValueError('quarantine_asset_root_not_supported')
    if root != '/':
        normalize_path(root)  # Reject traversal and malformed roots too.
    parent = posixpath.dirname(normalize_path(source_relative)) if preserve_relative_path else ''
    return posixpath.join(root, target, parent).rstrip('/')
