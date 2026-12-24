"""An explicit subset of rsync filter rules, independent of repository SDKs.

Ordered +/- rules; first match wins, unmatched paths are included. Ancestor
exclusions prune traversal, so including a child cannot reopen an excluded parent.
Only discovery candidates are matched here; this is not a content filter or IAM.
"""
from dataclasses import dataclass
from fnmatch import fnmatchcase


def normalize_path(path: str) -> str:
    if not isinstance(path, str) or "\\" in path or "\x00" in path:
        raise ValueError("invalid_discovery_path")
    parts = path.strip("/").split("/") if path.strip("/") else []
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("invalid_discovery_path")
    return "/".join(parts)


def _validate_pattern(pattern):
    if not pattern or len(pattern) > 2048 or "\\" in pattern or "\x00" in pattern:
        raise ValueError("unsupported_discovery_pattern")
    parts = pattern.strip("/").split("/")
    if any(p in {"", ".", ".."} for p in parts):
        raise ValueError("invalid_discovery_pattern")
    for index, part in enumerate(parts):
        if "**" in part and part != "**" and not (part == "***" and index == len(parts)-1):
            raise ValueError("globstar_must_be_a_whole_path_component")
        # Reject malformed/ambiguous classes rather than treating them as literals.
        offset = 0
        while offset < len(part):
            if part[offset] == "[":
                end = part.find("]", offset + 1)
                if end < 0 or not part[offset+1:end].lstrip("!"):
                    raise ValueError("invalid_discovery_character_class")
                offset = end
            elif part[offset] == "]":
                raise ValueError("invalid_discovery_character_class")
            offset += 1


@dataclass(frozen=True)
class Rule:
    include: bool
    pattern: str

    def matches(self, path, is_dir):
        pattern = self.pattern
        directory_only = pattern.endswith("/")
        if directory_only and not is_dir:
            return False
        anchored = pattern.startswith("/")
        pattern = pattern.strip("/")
        if "/" not in pattern and not anchored and pattern not in {"**", "***"}:
            return fnmatchcase(path.rsplit("/", 1)[-1], pattern)
        patterns = pattern.split("/")
        paths = path.split("/") if path else []
        if patterns[-1] == "***":
            # foo/*** matches directory foo and everything beneath it.
            if len(paths) == len(patterns)-1 and not is_dir:
                return False
            patterns[-1] = "**"

        previous = [True] + [False] * len(paths)
        for component in patterns:
            current = [False] * (len(paths)+1)
            if component == "**":
                current[0] = previous[0]
                for j in range(1, len(paths)+1):
                    current[j] = previous[j] or current[j-1]
            else:
                for j in range(1, len(paths)+1):
                    current[j] = previous[j-1] and fnmatchcase(paths[j-1], component)
            previous = current
        return previous[-1]



class DiscoveryFilter:
    def __init__(self, text=""):
        if len(text) > 65536:
            raise ValueError("discovery_filter_too_large")
        rules = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if not line.startswith(("+ ", "- ", "include ", "exclude ")):
                raise ValueError("discovery_rules_require_include_or_exclude_prefix")
            action, pattern = line.split(" ", 1)
            pattern = pattern.strip()
            _validate_pattern(pattern)
            rules.append(Rule(action in {"+", "include"}, pattern))
        if len(rules) > 256:
            raise ValueError("too_many_discovery_rules")
        self.rules = tuple(rules)

    def _included(self, path, is_dir):
        return next((r.include for r in self.rules if r.matches(path, is_dir)), True)

    def allows(self, path, *, is_dir=True):
        path = normalize_path(path)
        if not self.rules:
            return True
        parts = path.split("/") if path else []
        # The virtual connector root is always traversable; real ancestors are not.
        for depth in range(1, len(parts)):
            if not self._included("/".join(parts[:depth]), True):
                return False
        return self._included(path, is_dir)


def filter_assets(response, rules, path_mapper):
    """Preserve provider continuation/status even if the page becomes empty."""
    if not rules.rules:
        return response
    assets = []
    for asset in response.assets:
        path = normalize_path(path_mapper(asset))
        if rules.allows(path):
            assets.append(asset.model_copy(update={"metadata": {**asset.metadata, "discovery_path": path}}))
    return response.model_copy(update={"assets": assets})
