"""Observable, cancellable scan preparation for the single-process API.

Jobs remain durable once submitted. Preparation is process-local; an API restart
interrupts unfinished enumeration rather than automatically resubmitting work.
"""
import asyncio
import logging
from datetime import datetime, timezone
from threading import Event, Lock

from fastapi import HTTPException


class ScanPreparations:
    def __init__(self):
        self._lock = Lock()
        self._runs = {}
        self._tasks = set()

    def snapshot(self, scope_id, request_id=None):
        with self._lock:
            run = self._runs.get(scope_id)
            if run is None or (request_id and run['request_id'] != request_id):
                return None
            return dict(run['status'])

    def start(self, scope_id, request_id, run):
        with self._lock:
            previous = self._runs.get(scope_id)
            if previous and previous['request_id'] == request_id:
                return dict(previous['status'])
            if previous and previous['status']['state'] in {'preparing','submitting'}:
                raise HTTPException(409, 'A scan is already being prepared for this scope.')
            # Retain one status per scope; bound completed history, never evict work.
            if len(self._runs) >= 1000:
                for key, value in list(self._runs.items()):
                    if value['status']['state'] not in {'preparing','submitting'}:
                        del self._runs[key]
                        break
                else:
                    raise HTTPException(503, 'Too many scans are being prepared. Try again later.')
            entry = {'request_id':request_id,'cancel':Event(),'status':{
                'request_id':request_id,'scope_id':scope_id,'state':'preparing',
                'started_at':datetime.now(timezone.utc).isoformat(),'pages':0,'objects':0,
                'cancel_requested':False,'job_id':None,
            }}
            self._runs[scope_id] = entry
            initial = dict(entry['status'])
        def progress(pages, objects):
            with self._lock:
                entry['status'].update(pages=pages,objects=objects)
        def before_submit():
            with self._lock:
                if entry['cancel'].is_set():
                    raise HTTPException(409, 'scan_preparation_cancelled')
                entry['status']['state'] = 'submitting'
        async def prepare():
            try:
                result = await run(progress, entry['cancel'].is_set, before_submit)
                with self._lock:
                    entry['status'].update(state='accepted',job_id=result.job.job_id,job_state=result.job.state)
            except asyncio.CancelledError:
                entry["cancel"].set()
                with self._lock:
                    entry['status'].update(state='interrupted',message='Scan preparation was interrupted. Check scan status before retrying.')
                raise
            except Exception as exc:
                logging.getLogger(__name__).warning("Scan preparation failed for scope %s (%s)", scope_id, type(exc).__name__)
                with self._lock:
                    entry['status'].update(state='cancelled' if entry['cancel'].is_set() else 'failed',
                        message='Scan preparation cancelled.' if entry['cancel'].is_set() else 'Scan preparation did not finish successfully. Check scan status before retrying.')
            finally:
                with self._lock:
                    entry['status']['finished_at'] = datetime.now(timezone.utc).isoformat()
        task = asyncio.create_task(prepare())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return initial

    def cancel(self, scope_id, request_id):
        with self._lock:
            entry = self._runs.get(scope_id)
            if not entry or entry['request_id'] != request_id:
                raise HTTPException(404, 'Scan preparation not found.')
            if entry['status']['state'] == 'submitting':
                raise HTTPException(409, 'The scan is being submitted. Cancel the scan job once it appears.')
            if entry['status']['state'] == 'preparing':
                entry['cancel'].set()
                entry['status']['cancel_requested'] = True
            return dict(entry['status'])


preparations = ScanPreparations()
