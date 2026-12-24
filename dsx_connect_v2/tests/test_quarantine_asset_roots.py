"""Shared profiles resolve quarantine independently for every protected asset."""
import pytest
from dsx_connect_v2.jobs.contracts import RemediationRequested
from shared.protection.filters import ProtectionFilter
from shared.protection.quarantine import resolve_quarantine_directory
from dsx_connect_v2.control_plane.config_models import QuarantineTargetConfig


def request(root, source, platform='sharepoint', preserve=False):
    return RemediationRequested(job_id='job',job_item_id='job_item_abc123',
        integration_id='integration',scope_id='scope',object_identity=source,
        protected_asset_root=root,protected_asset_platform=platform,
        content_source={'mode':'original','locator':'spitem://tenant/drive/item'},
        scan_result={'verdict':'Malicious'},
        remediation_plan={'action':'quarantine','quarantineTarget':{
            'path':'di-quarantine','preserve_relative_path':preserve}})


@pytest.mark.parametrize('drive',['support-cases-drive','professional-services-drive'])
def test_shared_profile_uses_each_library_root_and_roundtrips_queue(drive):
    root=f'sharepoint://tenant/{drive}/'
    message=request(root,root+'staging/bad.pdf')
    restored=RemediationRequested.from_envelope(message.as_envelope())
    assert restored.protected_asset_root==root
    action=restored.as_connector_remediation_request()
    assert action.destination['path']=='di-quarantine'
    assert action.destination['filename']=='bad.pdf_abc123'
    assert action.details['protected_asset_root']==root
    assert not action.details['quarantine_target']['preserve_relative_path']
    selection=ProtectionFilter({'protection_filter':'**'})
    assert not selection.allows('di-quarantine/bad.pdf_abc123')
    assert selection.allows('staging/bad.pdf')
    assert selection.allows('staging/di-quarantine/unrelated.pdf')


@pytest.mark.parametrize(('root','identity','platform','expected'),[
    ('sharepoint://tenant/drive/team','sharepoint://tenant/drive/team/staging/bad.pdf','sharepoint','team/di-quarantine'),
    ('onedrive://tenant/drive/team','onedrive://tenant/drive/team/staging/bad.pdf','onedrive','team/di-quarantine'),
    ('bucket/team','bucket/team/staging/bad.pdf','gcs','team/di-quarantine'),
    ('bucket/team','bucket/team/staging/bad.pdf','aws_s3','team/di-quarantine'),
    ('container/team','container/team/staging/bad.pdf','azure_blob_storage','team/di-quarantine'),
    ('/mnt/team','/mnt/team/staging/bad.pdf','filesystem','/mnt/team/di-quarantine'),
])
def test_folder_assets_resolve_against_asset_not_staging_or_connector(root,identity,platform,expected):
    action=request(root,identity,platform).as_connector_remediation_request()
    assert action.destination['path']==expected


def test_preserve_relative_path_appends_source_parent_once():
    action=request('bucket/team','bucket/team/staging/sub/bad.pdf','gcs',preserve=True).as_connector_remediation_request()
    assert action.destination['path']=='team/di-quarantine/staging/sub'
    assert action.details['quarantine_target']['preserve_relative_path'] is False
    assert action.details['preserve_relative_path'] is True


@pytest.mark.parametrize('path',['../escape','x/../../escape','/absolute','s3://other/target','x\\escape','x/./hold','%2e%2e/escape','x?path=outside','x#fragment'])
def test_quarantine_cannot_escape_asset(path):
    with pytest.raises(ValueError):QuarantineTargetConfig(path=path)
    with pytest.raises(ValueError):resolve_quarantine_directory('bucket/team',path,platform='gcs')


def test_quarantine_rejects_source_from_another_asset():
    message=request('sharepoint://tenant/support/','sharepoint://tenant/services/staging/bad.pdf')
    with pytest.raises(ValueError):message.as_connector_remediation_request()


def test_job_service_snapshots_the_asset_root_per_assignment():
    from types import SimpleNamespace
    from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate
    from dsx_connect_v2.control_plane.repository import InMemoryControlPlaneRepository
    from dsx_connect_v2.control_plane.service import ControlPlaneService
    from dsx_connect_v2.jobs.service import JobService
    from dsx_connect_v2.jobs.repository import InMemoryJobRepository
    from dsx_connect_v2.jobs.bus import InMemoryJobBus
    from dsx_connect_v2.jobs.models import ContentSource, RemediationRequest
    cp=ControlPlaneService(InMemoryControlPlaneRepository())
    cp.create_integration(IntegrationCreate(integration_id='sp',platform='sharepoint',platform_key='tenant',display_name='SP'))
    service=JobService(InMemoryJobRepository(),InMemoryJobBus(),control_plane=cp)
    shared_profile={'policy_id':'shared','malicious_verdict':{'action':'quarantine','quarantine_target':{'path':'di-quarantine'}}}
    for name in ['support','services']:
        root=f'sharepoint://tenant/{name}/'
        cp.create_scope(ProtectedScopeCreate(scope_id=name,integration_id='sp',scope_type='path',
            resource_selector=root,display_name=name,mode="monitor",post_scan_policy=shared_profile))
        envelope=service._build_remediation_requested(
            job=SimpleNamespace(job_id='job',integration_id='sp',scope_id=name),
            job_item=SimpleNamespace(job_item_id='item',object_identity=root+'staging/file.pdf',
                content_source=ContentSource(),scan_stage=SimpleNamespace(result={'verdict':'Malicious'})),
            payload=RemediationRequest(remediation_plan={'action':'quarantine','targetPath':'di-quarantine'}))
        assert envelope.payload['protected_asset_root']==root
        assert envelope.payload['protected_asset_platform']=='sharepoint'
        assert cp.get_scope_or_404(name).post_scan_policy==shared_profile


def test_two_filesystem_assets_sharing_profile_move_into_their_own_quarantine(tmp_path,monkeypatch):
    import asyncio
    from connectors.filesystem import filesystem_connector as fs
    from shared.models.connector_models import ScanRequestModel
    from dsx_connect_v2.workers.connector_actions import build_legacy_connector_action_payload
    monkeypatch.setattr(fs.config,'asset',str(tmp_path))
    for name in ['support','services']:
        root=tmp_path/name
        source=root/'staging'/'bad.pdf'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'harmless quarantine test')
        message=request(str(root),str(source),'filesystem')
        message.content_source.locator=str(source)
        payload=build_legacy_connector_action_payload(message,
            connector_action=message.as_connector_action_request(),connector_url='http://filesystem')
        result=asyncio.run(fs.item_action_handler(ScanRequestModel(**payload)))
        assert result.status.value=='success'
        destination=root/'di-quarantine'/'bad.pdf_abc123'
        assert destination.read_bytes()==b'harmless quarantine test'
        assert not source.exists()
        assert not (root/'staging'/'di-quarantine').exists()
        assert not ProtectionFilter().allows('di-quarantine/bad.pdf_abc123')


def test_filesystem_quarantine_rejects_symlink_escape(tmp_path,monkeypatch):
    import asyncio
    from connectors.filesystem import filesystem_connector as fs
    from shared.models.connector_models import ScanRequestModel
    root=tmp_path/'asset';root.mkdir()
    outside=tmp_path/'outside';outside.mkdir()
    (root/'di-quarantine').symlink_to(outside,target_is_directory=True)
    source=root/'file.pdf';source.write_bytes(b'keep me')
    monkeypatch.setattr(fs.config,'asset',str(root))
    message=request(str(root),str(source),'filesystem')
    action=message.as_connector_remediation_request()
    result=asyncio.run(fs.item_action_handler(ScanRequestModel(location=str(source),metainfo=str(source),
        requested_action={'type':action.action,'destination':action.destination,'details':action.details})))
    assert result.status.value=='error'
    assert source.read_bytes()==b'keep me'
    assert not list(outside.iterdir())


def test_scoped_quarantine_failure_is_not_reported_as_stub_success(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from dsx_connect_v2.workers.remediation_worker import build_remediation_executor
    async def fail(*args,**kwargs):raise RuntimeError('connector unavailable')
    monkeypatch.setattr('dsx_connect_v2.workers.remediation_worker.execute_connector_item_action',fail)
    service=SimpleNamespace(control_plane=object(),repo=SimpleNamespace(get_job_item=lambda key:None))
    message=request('bucket/team','bucket/team/file.pdf','gcs')
    with pytest.raises(RuntimeError,match='connector unavailable'):
        asyncio.run(build_remediation_executor(service)(message))


@pytest.mark.parametrize('verdict',['Benign','Malicious','Not Scanned'])
def test_quarantine_tags_keep_actual_scan_verdict_and_separate_policy_reason(verdict):
    message=request('bucket/team','bucket/team/file.pdf','gcs')
    message.scan_result.verdict=verdict
    message.remediation_plan.remediation_plan.update(tag=True,policyReason='blocked_file_type:pdf')
    action=message.as_connector_remediation_request()
    assert action.tags['dsxa_verdict']==verdict
    assert action.tags['policy_reason']=='blocked_file_type:pdf'


def test_policy_reason_reaches_the_remediation_plan():
    import asyncio
    from dsx_connect_v2.jobs.models import PolicyHandoffRequest
    from dsx_connect_v2.workers.policy_engine import stub_policy_engine
    handoff=PolicyHandoffRequest(job_id='j',job_item_id='i',object_identity='bucket/file.pdf',
      scan_result={'verdict':'Benign','file_info':{'file_type':'PDFFileType'}},
      policy_context={'resolved_policy':{'verdict_actions':{'non_compliant':'quarantine'},
        'non_compliance':{'blocked_file_types':['pdf'],'quarantine_target':{'path':'di-quarantine'}}}})
    result=asyncio.run(stub_policy_engine(handoff))
    assert result.remediation.details['remediation_plan']['policyReason']=='blocked_file_type:pdf'
