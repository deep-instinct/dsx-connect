"""Inline rsync sender-selection rules for protection profiles and connectors.

First match wins, unmatched paths are included, and excluded directories prune
all descendants. No shell commands or external merge files are executed/read.
Bare patterns are documented implicit include selections; explicit rsync rules
retain their ordering and default inclusion. Legacy DSXCONNECTOR_FILTER is unchanged.
"""
from dataclasses import dataclass
from functools import lru_cache
import re
import shlex
import string

from shared.discovery.filters import normalize_path

FILTER_FORMAT = "rsync-filter-v3"

_POSIX_CLASSES = {
    'alnum': 'A-Za-z0-9', 'alpha': 'A-Za-z', 'ascii': r'\x00-\x7f',
    'blank': ' \t', 'cntrl': r'\x00-\x1f\x7f', 'digit': '0-9',
    'graph': r'\x21-\x7e', 'lower': 'a-z', 'print': r'\x20-\x7e',
    'punct': re.escape(string.punctuation), 'space': ' \t\r\n\v\f',
    'upper': 'A-Z', 'xdigit': 'A-Fa-f0-9',
}


@lru_cache(maxsize=2048)
def _glob(pattern):
    out, i = [], 0
    has_wildcard = any(c in pattern for c in '*?[')
    while i < len(pattern):
        ch = pattern[i]
        if ch == '\\' and has_wildcard:
            i += 1
            if i == len(pattern):
                raise ValueError('trailing_filter_escape')
            out.append(re.escape(pattern[i]))
        elif ch == '*':
            end = i
            while end < len(pattern) and pattern[end] == '*':
                end += 1
            if end-i >= 2:
                if end < len(pattern) and pattern[end] == '/':
                    out.append('(?:.*/)?')
                    end += 1
                else:
                    out.append('.*')
            else:
                out.append('[^/]*')
            i = end
            continue
        elif ch == '?':
            out.append('[^/]')
        elif ch == '[':
            j = i + 1
            negate = j < len(pattern) and pattern[j] in '!^'
            if negate:
                j += 1
            chars = []
            if j < len(pattern) and pattern[j] == ']':
                chars.append(r'\]')
                j += 1
            while j < len(pattern) and pattern[j] != ']':
                if pattern.startswith('[:', j):
                    end = pattern.find(':]', j+2)
                    if end < 0 or pattern[j+2:end] not in _POSIX_CLASSES:
                        raise ValueError('invalid_posix_character_class')
                    chars.append(_POSIX_CLASSES[pattern[j+2:end]])
                    j = end + 2
                elif pattern[j] == '\\':
                    j += 1
                    if j == len(pattern):
                        raise ValueError('invalid_filter_character_class')
                    chars.append(re.escape(pattern[j]))
                    j += 1
                else:
                    chars.append(pattern[j] if pattern[j] == '-' else re.escape(pattern[j]))
                    j += 1
            if j == len(pattern) or not chars:
                raise ValueError('invalid_filter_character_class')
            out.append('(?!/)[%s%s]' % ('^' if negate else '', ''.join(chars)))
            i = j
        else:
            out.append(re.escape(ch))
        i += 1
    try:
        return re.compile(''.join(out) + r'\Z', re.DOTALL)
    except re.error as exc:
        raise ValueError('invalid_filter_pattern') from exc


def _matches(path, pattern, is_dir):
    if pattern.endswith('/***') and is_dir and _matches(path, pattern[:-4] + '/', True):
        return True
    if pattern.endswith('/'):
        if not is_dir:
            return False
        pattern = pattern[:-1]
    anchored = pattern.startswith('/')
    pattern = pattern.lstrip('/')
    expression = _glob(pattern)
    if anchored:
        return bool(expression.fullmatch(path))
    if '/' not in pattern and '**' not in pattern:
        return bool(expression.fullmatch(path.rsplit('/', 1)[-1]))
    # Unanchored slash patterns match trailing path components in rsync.
    parts = path.split('/')
    return any(expression.fullmatch('/'.join(parts[n:])) for n in range(len(parts)))


@dataclass(frozen=True)
class FilterRule:
    include: bool
    pattern: str
    negate: bool = False
    files_only: bool = False

    def matches(self, path, is_dir):
        if self.files_only and is_dir:
            return False
        matched = _matches(path, self.pattern, is_dir)
        return not matched if self.negate else matched


def _append_rule(rules, text):
    if text in {'!', 'clear'}:
        rules.clear()
        return
    match = re.fullmatch(r'(include|exclude|hide|show|protect|risk|[+\-HSPR])([^ _]*)([ _])(.*)', text, re.DOTALL)
    if not match:
        raise ValueError('use_rsync_filter_rules_or_filter_arguments')
    action, modifiers, _, pattern = match.groups()
    modifiers = modifiers.lstrip(',')
    if any(c not in '!srpx' for c in modifiers):
        raise ValueError('unsupported_rsync_filter_modifier')
    if not pattern or len(pattern) > 2048:
        raise ValueError('invalid_filter_pattern')
    _glob(pattern.rstrip('/').lstrip('/'))
    # Protection chooses the sender's file list; receiver/xattr rules do not
    # participate in file selection and have no deletion side-effects here.
    if action in {'P', 'R', 'protect', 'risk'} or 'x' in modifiers or ('r' in modifiers and 's' not in modifiers):
        return
    rules.append(FilterRule(action in {'+', 'include', 'S', 'show'}, pattern, '!' in modifiers))


def _parse_arguments(text, rules):
    tokens = shlex.split(text, posix=True)
    i = 0
    while i < len(tokens):
        token = tokens[i]
        value = None
        if token in {'--include', '--exclude', '--filter', '-f'}:
            i += 1
            if i == len(tokens):
                raise ValueError('filter_argument_requires_value')
            value = tokens[i]
            option = token
        elif any(token.startswith(name+'=') for name in ('--include', '--exclude', '--filter')):
            option, value = token.split('=', 1)
        elif token.startswith('-f') and len(token) > 2:
            option, value = '-f', token[2:]
        else:
            raise ValueError('unsupported_rsync_argument_use_filter_options_only')
        if option == '--include':
            _append_rule(rules, '+ ' + value)
        elif option == '--exclude':
            _append_rule(rules, '- ' + value)
        else:
            _append_rule(rules, value)
        i += 1


def _append_implicit_include(rules, pattern):
    """Expand documented bare selection without treating * as recursive.

    Permit only ancestor directories needed to reach matching files. These
    traversal rules do not include files, and file rules do not open directories.
    """
    if not pattern or len(pattern) > 2048 or pattern.startswith(('-', '+')):
        raise ValueError('invalid_filter_pattern')
    if not any(c in pattern for c in '*?['):
        pattern = '/' + pattern.strip('/') + '/***'
    elif '/' in pattern or pattern == '*':
        pattern = '/' + pattern.lstrip('/')
    _glob(pattern.rstrip('/').lstrip('/'))
    parts = pattern.lstrip('/').split('/')
    if '/' not in pattern and '**' not in pattern:
        # Filename patterns, e.g. *.pdf, may occur at any depth.
        rules.append(FilterRule(True, '*/'))
    else:
        for depth in range(1, len(parts)):
            rules.append(FilterRule(True, '/' + '/'.join(parts[:depth]) + '/'))
        if parts[-1] in {'**', '***'}:
            rules.append(FilterRule(True, pattern + '/'))
    rules.append(FilterRule(True, pattern, files_only=True))


def _implicit_tokens(line):
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace += ','
    lexer.whitespace_split = True
    lexer.commenters = ''
    return list(lexer)


class ConnectorFilter:
    """Compile inline rsync filter rules or copied filter option arguments."""
    def __init__(self, text=''):
        if not isinstance(text, str) or len(text) > 65536 or '\x00' in text:
            raise ValueError('invalid_filter')
        lines = [line for line in text.replace('\\\n', '').splitlines() if line.strip() and not line.startswith('#')]
        rules = []
        implicit = False
        if lines and (lines[0].lstrip().startswith(('--', '-f')) or (lines[0].startswith(("'", '"')) and shlex.split(lines[0])[0].startswith(('--', '-f')))):
            _parse_arguments('\n'.join(lines), rules)
        else:
            for line in lines:
                if re.match(r'^(include|exclude|hide|show|protect|risk|[+\-HSPR])([^ _]*)([ _])', line) or line in {'!', 'clear'}:
                    _append_rule(rules, line)
                    if line in {'!', 'clear'}:
                        implicit = False
                else:
                    for pattern in _implicit_tokens(line):
                        _append_implicit_include(rules, pattern)
                        implicit = True
            if implicit:
                rules.append(FilterRule(False, '*'))
        if len(rules) > 256:
            raise ValueError('too_many_filter_rules')
        self.rules = tuple(rules)

    def _decision(self, path, is_dir):
        return next((rule.include for rule in self.rules if rule.matches(path, is_dir)), True)

    def allows(self, path, *, is_dir=False):
        path = normalize_path(path)
        if not path:
            return True  # The virtual transfer root is always traversable.
        parts = path.split('/')
        for depth in range(1, len(parts)):
            if not self._decision('/'.join(parts[:depth]), True):
                return False
        return self._decision(path, is_dir)


@lru_cache(maxsize=256)
def compiled_filter(text=''):
    return ConnectorFilter(text)
