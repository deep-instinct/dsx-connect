"""Differential tests: the matcher must select the same files as rsync."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess

import pytest

from shared.connector_filters import ConnectorFilter
from shared.protection.filters import ProtectionFilter

FILES = [
    'root.txt', 'root.pdf', 'literal*.txt', 'file1.txt', 'fileA.txt',
    'dsx-connect/readme.txt', 'dsx-connect/sub/report.pdf',
    'dsx-connect/sub/deeper/item.bin', 'dsx-connect/tmp/skip.txt',
    'other/readme.txt', 'nested/dsx-connect/readme.txt',
    'nested/dsx-connect/tmp/skip.txt', 'scan here/file name.txt',
]
CASES = [
    [],
    ['+ /dsx-connect/***', '- *'],
    ['+ /dsx-connect/***'],  # No implicit fallback exclusion.
    ['- /dsx-connect/tmp/***', '+ /dsx-connect/***', '- *'],
    ['+ /dsx-connect/***', '- /dsx-connect/tmp/***', '- *'],
    ['+ */', '+ *.pdf', '- *'],
    ['+ *.pdf', '- *'],  # Excluded ancestors cannot be reopened.
    ['+ /dsx-connect/**', '- *'],
    ['- tmp/'],
    ['- dsx-connect/tmp/***'],
    ['- /dsx-connect/tmp/***'],
    ['+ /scan here/***', '- *'],
    ['- literal\\*.txt'],
    ['- file[0-9].txt'],
    ['- file[[:digit:]].txt'],
    ['- **/readme.txt'],
    ['- *', '!', '+ /dsx-connect/***', '- *'],
]


@pytest.mark.skipif(shutil.which('rsync') is None, reason='rsync is the compatibility oracle')
@pytest.mark.parametrize('rules', CASES)
def test_inline_rules_and_arguments_match_rsync(rules, tmp_path):
    source, destination = tmp_path/'source', tmp_path/'destination'
    destination.mkdir()
    for relative in FILES:
        target = source/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('test')
    arguments = [value for rule in rules for value in ('-f',rule)]
    result = subprocess.run(['rsync','-rn','--out-format=__FILE__%n',*arguments,
        str(source)+'/',str(destination)+'/'], capture_output=True, text=True,
        env={**os.environ,'LC_ALL':'C'}, timeout=10)
    assert result.returncode == 0, result.stderr
    expected = {line[len('__FILE__'):] for line in result.stdout.splitlines()
                if line.startswith('__FILE__') and line[len('__FILE__'):] in FILES}
    variants = ['\n'.join(rules), shlex.join(arguments),
                shlex.join(['--filter='+rule for rule in rules])]
    if all(rule.startswith(('+ ', '- ')) for rule in rules):
        variants.append(shlex.join([value for rule in rules for value in
            ('--include' if rule[0]=='+' else '--exclude',rule[2:])]))
    for text in variants:
        matcher = ConnectorFilter(text)
        assert {path for path in FILES if matcher.allows(path)} == expected, (text,result.stdout)
        profile = ProtectionFilter({'protection_filter':text})
        assert {path for path in FILES if profile.allows(path)} == expected


@pytest.mark.parametrize('text',[
    '--unknown x', '--include', '--exclude=',
    '--filter="merge /tmp/rules"', '--include-from=/tmp/rules',
    '-f "dir-merge .rsync-filter"', 'rsync -avn /source/ /destination/',
    '--include="unterminated', '- file[abc',
])
def test_unsupported_inputs_fail_explicitly(text):
    with pytest.raises(ValueError):
        ConnectorFilter(text)


def test_rule_order_default_and_folder_root():
    first = ConnectorFilter('+ /dsx-connect/***\n- /dsx-connect/tmp/***\n- *')
    assert first.allows('dsx-connect/tmp/skip.txt')
    assert not first.allows('other/file.txt')
    assert ConnectorFilter('+ /dsx-connect/***').allows('other/file.txt')
    assert not ConnectorFilter('+ /dsx-connect/**\n- *').allows('dsx-connect/file.txt')


@pytest.mark.parametrize(('text','selected'), [
    ('dsx-connect/*', {'dsx-connect/readme.txt'}),
    ('dsx-connect/**', {p for p in FILES if p.startswith('dsx-connect/')}),
    ('dsx-connect', {p for p in FILES if p.startswith('dsx-connect/')}),
    ('*', {p for p in FILES if '/' not in p}),
    ('*.pdf,*.bin', {p for p in FILES if p.endswith(('.pdf','.bin'))}),
    ('"scan here/*"', {'scan here/file name.txt'}),
    ('- /dsx-connect/tmp/***\ndsx-connect/**', {p for p in FILES if p.startswith('dsx-connect/') and '/tmp/' not in p}),
])
def test_documented_implicit_include_selection(text, selected):
    matcher = ConnectorFilter(text)
    assert {p for p in FILES if matcher.allows(p)} == selected
    profile = ProtectionFilter({'protection_filter':text})
    assert {p for p in FILES if profile.allows(p)} == selected


def test_implicit_direct_files_prunes_child_directories():
    matcher = ConnectorFilter('dsx-connect/*')
    assert matcher.allows('dsx-connect', is_dir=True)
    assert not matcher.allows('dsx-connect/sub', is_dir=True)
    assert not matcher.allows('other', is_dir=True)
    assert not matcher.allows('dsx-connect/di-quarantine/old.pdf')
    nested = ConnectorFilter('a/b/*')
    assert nested.allows('a',is_dir=True) and nested.allows('a/b',is_dir=True)
    assert nested.allows('a/b/file.pdf')
    assert not nested.allows('a/b/sub/file.pdf')
