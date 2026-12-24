import pathlib
import logging
import sys
import uuid
from abc import abstractmethod, ABC

from fastapi import FastAPI
from starlette.requests import Request

tags_metadata = [
    {'name': 'aws scan', 'description': 'Methods to scan AWS S3 buckets'},
    {'name': 'aws util', 'description': 'Helper methods for AWS S3 upload'},
    {'name': 'config', 'description': 'Methods to view and edit configurations'},
    {'name': 'scan', 'description': 'Methods for file scanning'},
    {'name': 'monitor', 'description': 'Methods for monitoring folders and scanning files copied into the folder'},
    {'name': 'results', 'description': 'Methods to retrieve results'}
]

working_path = pathlib.Path().cwd()
root_path = str(pathlib.Path(__file__).parent)
static_path = pathlib.Path(f'{root_path}/static')
template_path = pathlib.Path(f'{root_path}/templates')
conf_path = pathlib.Path(f'{working_path}/conf')

# how to get access to celery instance
def get_celery(request: Request):
    return request.app.celery


class DPAProxyScanID:
    used_ids = []

    @staticmethod
    def generate_or_use(dpa_proxy_scan_id=None):
        if dpa_proxy_scan_id and dpa_proxy_scan_id != '':
            if dpa_proxy_scan_id not in DPAProxyScanID.used_ids:
                DPAProxyScanID.used_ids.append(dpa_proxy_scan_id)
        else:
            dpa_proxy_scan_id = str(uuid.uuid1()).replace('-', '')
            DPAProxyScanID.used_ids.append(dpa_proxy_scan_id)
        return dpa_proxy_scan_id
