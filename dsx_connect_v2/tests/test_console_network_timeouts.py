"""Execute the console request helper against hung/aborted network responses."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for console JavaScript tests')
def test_console_timeout_and_filter_cancellation(tmp_path):
    html = (Path(__file__).resolve().parents[1]/'dsx_connect_v2/ui/operator_console.html').read_text()
    fetch = html[html.index('    async function fetchJson('):html.index('    function escapeHtml(')]
    cancel = html[html.index('    function cancelProtectedAssetsRequest('):html.index('    async function loadProtectedAssetsData(')]
    reload = html[html.index('    function reloadProtectedAssetsFromFilters('):html.index('    async function loadNextProtectedAssetsPage(')]
    script = tmp_path/'network-check.cjs'
    script.write_text('const assert = require("node:assert/strict");\n'+fetch+'\n'+cancel+'\n'+reload+'''
let state = {protectedAssets:[{coverage_state:'unprotected'}],protectedAssetsLoaded:true};
let document = {getElementById(){return {textContent:''}}};
function renderProtectedAssets(){}
let protectedAssetsRequest = 4;
let aborted = false;
let protectedAssetsAbortController = {abort(){aborted=true}};
let protectedAssetsPollTimer = null;
let protectedFilterReloadTimer = null;
function stopRefreshCountdown(){}
function updateProtectedFilterIndicators(){}
function clearBulkSelection(){}
function resetProtectedPagination(){}
function loadProtectedAssets(){throw new Error('Debounce should not have elapsed')}
function showProtectedAssetsError(){}
(async()=>{
  // DNS/VPN black hole: abort a fetch that never receives headers.
  global.fetch = (url,options) => new Promise((resolve,reject)=>{
    assert.equal(options.timeoutMs,undefined);
    options.signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true});
  });
  await assert.rejects(fetchJson('/assets',{timeoutMs:20}),e=>e.name==='TimeoutError' && /VPN/.test(e.message));
  // A superseded filter request remains an abort, not a timeout/error message.
  const caller = new AbortController();
  const pending = fetchJson('/assets',{timeoutMs:100,signal:caller.signal});
  caller.abort();
  await assert.rejects(pending,e=>e.name==='AbortError');
  // Timeout remains active while the response body is stalled too.
  global.fetch = async(url,options)=>({ok:true,status:200,json:()=>new Promise((resolve,reject)=>{
    options.signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true});
  })});
  await assert.rejects(fetchJson('/assets',{timeoutMs:20}),e=>e.name==='TimeoutError');
  // A successful request isn't affected by a timer after it has returned.
  global.fetch = async()=>({ok:true,status:200,json:async()=>({assets:[]})});
  assert.deepEqual(await fetchJson('/assets',{timeoutMs:20}),{assets:[]});
  // Typing cancels old work immediately, before the debounce fires.
  reloadProtectedAssetsFromFilters({debounce:true});
  assert.equal(state.protectedAssets.length,0);
  assert.equal(state.protectedAssetsLoaded,false);
  assert.equal(aborted,true);
  assert.equal(protectedAssetsRequest,5);
  assert.equal(protectedAssetsAbortController,null);
  clearTimeout(protectedFilterReloadTimer);
  console.log('timeouts, body timeouts, supersession, and immediate typing cancellation passed');
})().catch(error=>{console.error(error);process.exitCode=1});
''')
    result = subprocess.run([shutil.which('node'),str(script)],capture_output=True,text=True,timeout=10)
    assert result.returncode == 0,result.stdout+result.stderr
