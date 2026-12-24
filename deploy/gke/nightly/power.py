"""Pause/resume application replicas only; never deletes workloads or volumes."""
import json
import os
from pathlib import Path
import ssl
import sys
import time
import urllib.request

NAMESPACES = ('deepinstinct', 'dsx-connect', 'dsx-connect-bench')
SAVED = 'dsx-connect.io/nightly-replicas'
BASE = 'https://kubernetes.default.svc'
SERVICE_ACCOUNT = Path('/var/run/secrets/kubernetes.io/serviceaccount')


def api(path, patch=None):
    headers = {'Authorization': 'Bearer ' + (SERVICE_ACCOUNT / 'token').read_text().strip()}
    if patch is not None:
        headers['Content-Type'] = 'application/merge-patch+json'
    request = urllib.request.Request(BASE + path, headers=headers,
        data=json.dumps(patch).encode() if patch is not None else None,
        method='PATCH' if patch is not None else 'GET')
    with urllib.request.urlopen(request, context=ssl.create_default_context(cafile=str(SERVICE_ACCOUNT / 'ca.crt')), timeout=30) as response:
        return json.load(response)


def inventory():
    result = []
    for namespace in NAMESPACES:
        for kind in ('deployments', 'statefulsets'):
            path = f'/apis/apps/v1/namespaces/{namespace}/{kind}'
            for item in api(path)['items']:
                result.append((path + '/' + item['metadata']['name'], item))
    return result


def storage(item):
    name = item['metadata']['name']
    return any(word in name for word in ('postgres', 'rabbitmq'))


def update(path, item, action):
    annotations = item['metadata'].get('annotations', {})
    replicas = item['spec'].get('replicas', 1)
    if action == 'pause':
        saved = annotations.get(SAVED, str(replicas))
        patch = {'metadata': {'annotations': {SAVED: saved}}, 'spec': {'replicas': 0}}
    else:
        if SAVED not in annotations:
            return
        patch = {'metadata': {'annotations': {SAVED: None}}, 'spec': {'replicas': int(annotations[SAVED])}}
    api(path, patch)
    print(action, path, 'replicas=', patch['spec']['replicas'], flush=True)


def run(action):
    rows = inventory()
    if action == 'check':
        for path, item in rows:
            api(path + '?dryRun=All', {'spec': {'replicas': item['spec'].get('replicas', 1)}})
            print(path, 'replicas=', item['spec'].get('replicas', 1), 'server dry-run patch OK', flush=True)
        print('Read-only check passed; no workloads changed.', flush=True)
        return
    if action not in ('pause', 'resume'):
        raise ValueError('Expected check, pause or resume')
    # Database/queue stop last and start first. PVCs and all workload resources remain.
    first = [row for row in rows if storage(row[1]) == (action == 'resume')]
    last = [row for row in rows if row not in first]
    for path, item in first:
        update(path, item, action)
    deadline = time.monotonic() + 480
    for path, original in first:
        target = (int(original['metadata'].get('annotations', {}).get(SAVED, original['spec'].get('replicas', 1)))
                  if action == 'resume' else 0)
        while True:
            item = api(path)
            status = item.get('status', {})
            ready = (status.get('readyReplicas', 0) >= target if action == 'resume'
                     else status.get('replicas', 0) == 0)
            if ready:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Workloads did not reach expected state: ' + path)
            time.sleep(5)
    for path, item in last:
        update(path, item, action)
    print(action + ' finished; persistent data retained.', flush=True)


if __name__ == '__main__':
    run(sys.argv[1] if len(sys.argv) > 1 else 'check')
