"""Documented connector-style protection selection, with quarantine always excluded first."""
from urllib.parse import unquote, urlsplit
import re

from shared.discovery.filters import normalize_path
from shared.connector_filters import ConnectorFilter
from shared.protection.quarantine import quarantine_relative_path


def _path(value):
    value = str(value or '')
    if '://' in value:
        url = urlsplit(value)
        return url, normalize_path(unquote(url.path))
    return None, normalize_path(value)


def relative_path(scope, identity, payload=None, *, platform=''):
    """Derive the protected-root-relative path, never the opaque reader handle.

    Graph identities contain a real path; spitem reader handles do not. Jira
    attachment IDs likewise require the issue/filename supplied by enumeration.
    """
    payload = payload or {}
    if platform.lower() == 'jira':
        candidate = payload.get('protectionPath')
        attribution = payload.get('attribution') or {}
        if not candidate and attribution.get('jira_issue_key') and attribution.get('file_name'):
            candidate = str(attribution['jira_issue_key']) + '/' + str(attribution['file_name'])
        if not candidate and '://' not in identity and '/' in identity and re.fullmatch(r'[A-Z][A-Z0-9_]*-[0-9]+', identity.split('/',1)[0]):
            candidate = identity
        if not candidate:
            raise ValueError('protection_path_unavailable')
        return normalize_path(candidate)
    root_url, root = _path(scope)
    candidates = [identity, payload.get('path'), payload.get('location')]
    for candidate in candidates:
        if not candidate:
            continue
        url, path = _path(candidate)
        if url and (url.scheme in {'spitem', 'custom', 'jira'}):
            continue
        if root_url and url:
            if (root_url.scheme,root_url.netloc) != (url.scheme,url.netloc):
                continue
        elif bool(root_url) != bool(url):
            continue
        if root and path.startswith(root + '/'):
            return path[len(root)+1:]
        if path == root:
            return ''
        if not root:
            return path
    # Blob event paths are account/container-relative without the container name.
    if platform.lower() in {'azure_blob_storage','azure_blob','s3','aws_s3','gcs','google_cloud_storage'}:
        candidate = payload.get('path') or payload.get('location') or identity
        url, path = _path(candidate)
        if url:
            raise ValueError('protection_path_unavailable')
        prefix = root.split('/',1)[1] if '/' in root else ''
        if prefix:
            if not path.startswith(prefix + '/'):
                raise ValueError('object_outside_protected_root')
            path = path[len(prefix)+1:]
        return path
    raise ValueError('protection_path_unavailable')


def quarantine_paths(policy):
    paths = []
    def collect(target):
        if not isinstance(target,dict):
            return
        value = target.get('path') or target.get('prefix') or target.get('target_path')
        if value:
            path = quarantine_relative_path(value)
            if path:
                paths.append(path)
    for section in ('malicious_verdict','non_compliance','not_scanned'):
        data = policy.get(section) or {}
        collect(data.get('quarantine_target') or data.get('quarantineTarget'))
    for plan in (policy.get('remediation_plan_by_verdict') or {}).values():
        if isinstance(plan,dict):
            collect(plan.get('quarantineTarget') or plan.get('quarantine_target'))
    return tuple(dict.fromkeys(paths or ['di-quarantine']))


class ProtectionFilter:
    def __init__(self, policy=None):
        self.policy = policy or {}
        self.rules = ConnectorFilter(self.policy.get('protection_filter') or '')
        self.quarantine = quarantine_paths(self.policy)

    @property
    def has_rules(self):
        return bool(self.rules.rules)

    def _outside_quarantine(self, path, repository_path=None, *, is_dir=False):
        candidate = normalize_path(path)
        # Matching paths are already relative to this protected asset, not to
        # the repository or the source file's parent. Same-named folders deeper
        # elsewhere are not this asset's quarantine destination.
        return not any(candidate.startswith(target + '/') or (is_dir and candidate == target)
                       for target in self.quarantine)

    def allows_directory(self, path, *, repository_path=None):
        return self._outside_quarantine(path, repository_path, is_dir=True)

    def allows(self, path, *, repository_path=None):
        path = normalize_path(path)
        return self._outside_quarantine(path, repository_path) and self.rules.allows(path, is_dir=False)


def resolve_selection_policy(integration_config=None, scope_policy=None):
    """Resolve selection fields only; explicit empty rules override defaults."""
    defaults = (integration_config or {}).get('policy') or {}
    overrides = scope_policy or {}
    return {key: overrides.get(key) if overrides.get(key) is not None else defaults.get(key)
            for key in ('protection_filter', 'malicious_verdict', 'non_compliance',
                        'not_scanned', 'remediation_plan_by_verdict')}


class EffectiveSelection:
    """Independent deployment restriction and protected-root-relative policy."""
    def __init__(self, policy=None, restriction=''):
        self.protection = ProtectionFilter(policy)
        self.restriction = ConnectorFilter(restriction)

    def allows(self, path, *, repository_path=None):
        return (self.restriction.allows(path, is_dir=False)
                and self.protection.allows(path, repository_path=repository_path))

    def traverses(self, path, *, repository_path=None):
        # Directory includes must not admit files directly, but must permit
        # traversal for include-file / exclude-rest rule sets.
        path = normalize_path(path)
        if not self.restriction.allows(path, is_dir=True):
            return False
        if not self.protection.rules.allows(path, is_dir=True):
            return False
        return self.protection.allows_directory(path, repository_path=repository_path)
