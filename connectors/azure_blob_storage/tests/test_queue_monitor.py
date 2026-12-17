import base64
import json
from types import SimpleNamespace
import pytest
from connectors.azure_blob_storage.queue_monitor import AzureQueueMonitor, blob_event, InvalidEvent

RESOURCE = '/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/account'

def event(key='staging/report.pdf', ident='event-1'):
    return {'id':ident,'topic':RESOURCE,'eventType':'Microsoft.Storage.BlobCreated',
            'data':{'url':'https://account.blob.core.windows.net/lg-test-01/'+key,'contentLength':607}}

class Queue:
    def __init__(self, messages=()):self.messages=messages;self.deleted=[];self.sent=[]
    async def receive_messages(self, **kwargs):
        assert kwargs['visibility_timeout']==300
        for n, e in enumerate(self.messages):yield SimpleNamespace(content=e, id=str(n))
    async def delete_message(self,message):self.deleted.append(message.id)
    async def send_message(self,content,**kwargs):self.sent.append(content)

async def scopes():
    return [{'enabled':True,'mode':'monitor','resource_selector':'lg-test-01/staging',
             'protection_policy':{'protection_filter':'*.pdf'},'scope_id':'scope'}]

@pytest.mark.asyncio
async def test_queue_selection_dedup_and_restart(tmp_path):
    sent=[]
    async def enqueue(requests):sent.extend(requests);return SimpleNamespace(status='success')
    q=Queue([json.dumps(event()),base64.b64encode(json.dumps([event()]).encode()).decode(),
             json.dumps(event('staging/di-quarantine/old.pdf','q')),json.dumps(event('other/report.pdf','outside')),
             json.dumps(event('staging/report.txt','filter'))]);poison=Queue()
    m=AzureQueueMonitor(q,poison,scopes,enqueue,tmp_path,account='account',resource_id=RESOURCE)
    assert await m.poll_once()==1
    assert len(sent)==1 and sent[0].scan_source=='connector_monitor'
    assert sent[0].location=='azblob://lg-test-01/staging/report.pdf'
    assert len(q.deleted)==5 and poison.sent==[]
    m.close()
    q2=Queue([json.dumps(event())]);m=AzureQueueMonitor(q2,poison,scopes,enqueue,tmp_path,account='account',resource_id=RESOURCE)
    assert await m.poll_once()==0 and len(sent)==1
    m.close()

@pytest.mark.asyncio
async def test_enqueue_failure_keeps_message_for_retry_and_poison_is_preserved(tmp_path):
    async def fail(requests):return SimpleNamespace(status='error')
    q=Queue([json.dumps(event())]);p=Queue();m=AzureQueueMonitor(q,p,scopes,fail,tmp_path,account='account',resource_id=RESOURCE)
    with pytest.raises(RuntimeError):await m.poll_once()
    assert q.deleted==[]
    assert m.db.execute('SELECT count(*) FROM processed').fetchone()[0]==0
    q.messages=['not json',json.dumps({**event(), 'topic':'other'})]
    assert await m.poll_once()==0 and len(p.sent)==2 and len(q.deleted)==2
    m.close()

def test_foreign_account_rejected():
    e=event();e['data']['url']='https://other.blob.core.windows.net/lg-test-01/staging/a.pdf'
    with pytest.raises(InvalidEvent):blob_event(e,'account',RESOURCE)


def test_azure_monitor_config_accepts_environment(monkeypatch):
    from connectors.azure_blob_storage.config import AzureBlobStorageConnectorConfig
    monkeypatch.setenv('DSXCONNECTOR_MONITOR', 'true')
    monkeypatch.setenv('DSXCONNECTOR_AZURE_EVENT_QUEUE', 'events')
    config = AzureBlobStorageConnectorConfig(_env_file=None)
    assert config.monitor is True and config.azure_event_queue == 'events'
