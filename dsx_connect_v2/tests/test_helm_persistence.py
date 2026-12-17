"""Deployment safety for single-writer persistent lab services."""
import shutil
import subprocess
from pathlib import Path
import pytest
import yaml

@pytest.mark.skipif(shutil.which('helm') is None, reason='helm unavailable')
def test_persistent_services_use_single_writer_and_explicit_resources():
    chart = Path(__file__).resolve().parents[1] / 'deploy/helm'
    rendered = subprocess.check_output(['helm', 'template', 'dsx-connect', str(chart),
        '--set', 'postgresql.enabled=true,postgresql.persistence.enabled=true,rabbitmq.enabled=true,rabbitmq.persistence.enabled=true',
        '--set', 'api.resources.requests.cpu=100m,postgresql.resources.requests.cpu=100m,rabbitmq.resources.requests.cpu=250m'], text=True)
    deployments = {d['metadata']['name']: d for d in yaml.safe_load_all(rendered) if d and d['kind'] == 'Deployment'}
    for component in ('api', 'postgres', 'rabbitmq'):
        d = deployments['dsx-connect-' + component]
        assert d['spec']['template']['spec']['containers'][0]['resources']['requests']['cpu']
        if component != 'api':
            assert d['spec']['strategy']['type'] == 'Recreate'
            assert 'persistentVolumeClaim' in d['spec']['template']['spec']['volumes'][0]
    assert deployments['dsx-connect-rabbitmq']['spec']['template']['spec']['hostname'] == 'dsx-connect-rabbitmq'
