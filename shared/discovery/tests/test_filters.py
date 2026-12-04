import pytest
from pydantic import ValidationError

from shared.discovery.filters import DiscoveryFilter, filter_assets
from shared.models.connector_models import AssetDiscoveryItem, AssetDiscoveryResponse
from connectors.framework.base_config import BaseConnectorConfig
from connectors.framework.dsx_connector import DSXConnector


def test_ordering_is_first_match_not_excludes_always_win():
    rules = DiscoveryFilter('+ /approved/***\n- /***')
    assert rules.allows('approved')
    assert rules.allows('approved/sub')
    assert not rules.allows('private')
    assert not DiscoveryFilter('- /***\n+ /approved/***').allows('approved')


def test_ancestors_are_required_and_exclusions_prune_descendants():
    rules = DiscoveryFilter('+ /sites/\n+ /sites/Team/***\n- /***')
    assert rules.allows('sites/Team/Documents')
    assert not rules.allows('sites/HR/Documents')
    assert not DiscoveryFilter('+ /sites/Team/***\n- /***').allows('sites/Team')
    assert not DiscoveryFilter('- private/\n+ **').allows('team/private/Documents')


@pytest.mark.parametrize(('pattern','path','is_dir','expected'), [
    ('- *.tmp', 'one/two/test.tmp', False, False),
    ('- /private/', 'team/private', True, True),
    ('- /private/', 'private', True, False),
    ('- /private/', 'private', False, True),
    ('- /a/*/c/', 'a/b/c', True, False),
    ('- /a/*/c/', 'a/b/deep/c', True, True),
    ('- /a/**/c/', 'a/c', True, False),
    ('- /a/**/c/', 'a/b/deep/c', True, False),
    ('- /a/***', 'a', True, False),
    ('- /a/***', 'a', False, True),
    ('- /team-[0-9]/', 'team-3', True, False),
    ('- /team-[!0-9]/', 'team-x', True, False),
    ('- /Te?m/', 'Team', True, False),
    ('- /Team/', 'team', True, True),
    ('- /Product Management/***', 'Product Management/Documents', True, False),
])
def test_matching(pattern, path, is_dir, expected):
    assert DiscoveryFilter(pattern).allows(path,is_dir=is_dir) is expected


@pytest.mark.parametrize('text', ['bare-pattern','!','merge /tmp/filter','- a**b','- a/***/b', '- [bad', '- ../x', '- a//b', '- a\\b','- []','- x\x00'])
def test_invalid_or_unsupported_rules_fail_configuration(text):
    with pytest.raises(ValidationError):
        BaseConnectorConfig(discovery_filter=text)


def test_empty_rules_comments_and_unmatched_paths():
    rules = DiscoveryFilter('# comment\n\n- /private/***')
    assert rules.allows('public/sub')
    assert DiscoveryFilter().allows('anything')


def test_page_filter_retains_cursor_and_permission_failures():
    response = AssetDiscoveryResponse(asset_type='bucket',assets=[AssetDiscoveryItem(id='private',selector='private')],next_cursor='next')
    page = filter_assets(response,DiscoveryFilter('- /private/***'),lambda a:a.selector)
    assert page.assets == [] and page.next_cursor == 'next'
    error = AssetDiscoveryResponse(asset_type='bucket',status='permission_denied',required_permission='list')
    assert filter_assets(error,DiscoveryFilter('- /***'),lambda a:a.selector).status == 'permission_denied'


@pytest.mark.asyncio
async def test_framework_enforces_rules_for_direct_and_endpoint_handlers():
    connector = DSXConnector.__new__(DSXConnector)
    connector.connector_config = BaseConnectorConfig(discovery_filter='- /private/***')

    @connector.asset_discovery(path=lambda a:a.selector)
    async def inventory(asset_type='bucket',source='all',limit=100,cursor=None):
        return AssetDiscoveryResponse(asset_type=asset_type,source=source,assets=[
            AssetDiscoveryItem(id='private',selector='private'),AssetDiscoveryItem(id='public',selector='public')],next_cursor='next')

    page = await connector.asset_discovery_handler()
    assert [a.selector for a in page.assets] == ['public']
    assert page.assets[0].metadata['discovery_path'] == 'public'
    assert page.next_cursor == 'next'
    assert (await inventory()).assets == page.assets


@pytest.mark.asyncio
async def test_missing_adapter_mapping_does_not_silently_ignore_rules():
    connector = DSXConnector.__new__(DSXConnector)
    connector.connector_config = BaseConnectorConfig(discovery_filter='- /***')
    @connector.asset_discovery
    def inventory():
        pytest.fail('Provider discovery must not run without a mapping')
    page = await inventory()
    assert page.status == 'unsupported' and not page.assets


@pytest.mark.parametrize('text', [
    '- /sites/Team/Archive/***\n+ /sites/\n+ /sites/Team/***\n- /***',
    '+ */\n+ *.pdf\n- *',
    '- Archive/\n- *.tmp',
])
def test_supported_rules_agree_with_rsync_dry_run(tmp_path,text):
    import shutil
    import subprocess
    rsync = shutil.which('rsync')
    if not rsync:
        pytest.skip('rsync is not installed')
    source, target = tmp_path/'source', tmp_path/'target'
    source.mkdir(); target.mkdir()
    files = ['sites/Team/Documents/report.pdf','sites/Team/Documents/draft.tmp',
             'sites/Team/Archive/old.pdf','sites/HR/Documents/private.pdf','top.pdf','top.tmp']
    for name in files:
        path = source/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text('test')
    args = [rsync,'-rni','--out-format=%n']
    for rule in text.splitlines():
        args.extend(['--filter',rule])
    result = subprocess.run([*args,str(source)+'/',str(target)+'/'],check=True,capture_output=True,text=True)
    actual = {line for line in result.stdout.splitlines() if line in files}
    rules = DiscoveryFilter(text)
    assert actual == {name for name in files if rules.allows(name,is_dir=False)}
