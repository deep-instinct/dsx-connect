"""Rsync-style protection selection, with quarantine always excluded first."""
from urllib.parse import unquote, urlsplit
import re

from shared.discovery.filters import DiscoveryFilter, normalize_path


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
            _, path = _path(value)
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
        self.rules = DiscoveryFilter(self.policy.get('protection_filter') or '')
        self.quarantine = quarantine_paths(self.policy)

    @property
    def has_rules(self):
        return bool(self.rules.rules)

    def allows(self, path, *, repository_path=None):
        path = normalize_path(path)
        # Literal directory components, never substring/glob matching. This
        # mandatory exclusion precedes user rules and cannot be re-included.
        candidates = [path]
        if repository_path:
            _, full = _path(repository_path)
            candidates.append(full)
        for candidate in candidates:
            parts = candidate.split('/')
            for target in self.quarantine:
                wanted = target.split('/')
                for offset in range(len(parts)-len(wanted)):
                    if parts[offset:offset+len(wanted)] == wanted:
                        return False
        return self.rules.allows(path,is_dir=False)
