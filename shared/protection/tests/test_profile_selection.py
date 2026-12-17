import pytest
from shared.protection.filters import ProtectionFilter, relative_path


def test_profile_rules_and_quarantine_always_excluded():
    f = ProtectionFilter({'protection_filter':'+ **\n- *.tmp',
                          'malicious_verdict':{'quarantine_target':{'path':'hold'}}})
    assert f.allows('folder/ok.tmp')  # First matching rule wins, as in rsync.
    assert not f.allows('hold/a.pdf')
    assert f.allows('parent/hold/a.pdf')  # Different folder, not root quarantine.
    assert f.allows('hold-report.pdf')
    assert f.allows('holding/a.pdf')


def test_default_and_multiple_quarantine_targets_are_literal_folders():
    assert not ProtectionFilter().allows('di-quarantine/a.txt')
    f = ProtectionFilter({'protection_filter':'+ **',
        'non_compliance':{'quarantine_target':{'path':'quarantine[1]'}},
        'not_scanned':{'quarantine_target':{'path':'other/hold'}}})
    assert not f.allows('quarantine[1]/x')
    assert not f.allows('other/hold/x')
    assert f.allows('quarantine1/x')
    assert f.allows('x',repository_path='bucket/other/hold/x')  # Matching path is asset-relative.


def test_rsync_relative_file_selection():
    f = ProtectionFilter({'protection_filter':'+ */\n+ *.pdf\n- *'})
    assert f.allows('one/two/a.pdf')
    assert not f.allows('one/two/a.txt')
    assert not f.allows('di-quarantine/a.pdf')


@pytest.mark.parametrize(('scope','identity','payload','platform','expected'),[
    ('bucket/prefix','bucket/prefix/sub/file.txt',{'path':'prefix/sub/file.txt'},'gcs','sub/file.txt'),
    ('container/prefix','sub/file.txt',{'path':'prefix/sub/file.txt'},'azure_blob_storage','sub/file.txt'),
    ('/scan/root','file.txt',{'path':'/scan/root/sub/file.txt'},'filesystem','sub/file.txt'),
    ('sharepoint://tenant/drive/folder','sharepoint://tenant/drive/folder/sub/a%20b.pdf',{'path':'spitem://tenant/drive/id'},'sharepoint','sub/a b.pdf'),
    ('onedrive://tenant/drive/','onedrive://tenant/drive/sub/a.pdf',{},'onedrive','sub/a.pdf'),
    ('project = ENG','jira://cloud/attachment/id',{'protectionPath':'ENG-1/a.pdf'},'jira','ENG-1/a.pdf'),
    ('project = ENG','jira://cloud/attachment/id',{'attribution':{'jira_issue_key':'ENG-1','file_name':'a.pdf'}},'jira','ENG-1/a.pdf'),
])
def test_provider_relative_paths(scope,identity,payload,platform,expected):
    assert relative_path(scope,identity,payload,platform=platform) == expected


def test_opaque_graph_handle_is_not_treated_as_a_file_path():
    with pytest.raises(ValueError,match='unavailable'):
        relative_path('sharepoint://tenant/drive/','spitem://tenant/drive/id',{},platform='sharepoint')


def test_profile_overrides_default_but_not_deployment_restriction():
    from shared.protection.filters import resolve_selection_policy, EffectiveSelection
    default = {'policy': {'protection_filter': '- *.txt'}}
    inherited = EffectiveSelection(resolve_selection_policy(default, {}))
    overridden = EffectiveSelection(resolve_selection_policy(default, {'protection_filter': ''}), '- private/***')
    assert not inherited.allows('report.txt')
    assert overridden.allows('report.txt')
    assert not overridden.allows('private/report.txt')
    assert not overridden.allows('di-quarantine/report.txt')
