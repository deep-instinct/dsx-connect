"""Exercise mixed eligibility and partial failure in bulk monitoring changes."""
from pathlib import Path
import shutil
import subprocess
import pytest

@pytest.mark.skipif(shutil.which('node') is None, reason='Node required')
def test_bulk_monitoring_partial_results(tmp_path):
    html = (Path(__file__).resolve().parents[1] / 'dsx_connect_v2/ui/operator_console.html').read_text()
    helper = html[html.index('    async function setSelectedMonitoring('):html.index('    async function stopSelectedScans(')]
    script = tmp_path / 'bulk.cjs'
    script.write_text('const assert=require("node:assert/strict");\n' + helper + '''
function bulkAssetKey(a){return a.selector}
const row=(selector,scope,coverage='protected',on=false)=>({selector,matching_scope_id:scope,coverage_state:coverage,monitoring_configured:on,monitoring_supported:true});
let rows=[row('a','s'),row('same-scope','s'),row('already','on','protected',true),row('unprotected',null,'unprotected'),row('disabled','d','disabled'),row('failure','bad')];
rows.push({...row('unsupported','unsupported'),monitoring_supported:false});
let state={bulkBusy:false,protectedAssets:rows,bulkSelected:Object.fromEntries(rows.map(a=>[a.selector,a]))};
let calls=[],alerts=[],renders=0;
function updateScanSelection(){}
function renderProtectedAssets(){renders++}
function showOperationResult(s){alerts.push(s)}
async function loadProtectedAssets(){}
function showProtectedAssetsError(){throw Error('unexpected refresh failure')}
async function fetchJson(url,options){
 assert.equal(state.bulkBusy,true);calls.push({url,...options});
 if(url.endsWith('/bad'))throw Error('offline');
 return {scope_id:url.split('/').pop(),enabled:true,mode:JSON.parse(options.body).mode};
}
(async()=>{
 await setSelectedMonitoring(true);
 assert.equal(calls.length,2); // One call per unique eligible scope, including the failure.
 assert.deepEqual(JSON.parse(calls[0].body),{mode:'monitor'});
 assert.equal(state.bulkSelected.a.monitoring_configured,true);
 assert.equal(state.bulkSelected['same-scope'].monitoring_configured,true);
 assert.equal(state.bulkSelected.failure.monitoring_configured,false);
 assert.equal(alerts[0].summary,'1 scopes updated · 4 assets skipped · 1 failed');
 assert.match(alerts[0].failures[0],/failure: offline/);
 assert.equal(state.bulkBusy,false);
 calls=[];
 state.bulkSelected={a:state.bulkSelected.a};
 await setSelectedMonitoring(false);
 assert.deepEqual(JSON.parse(calls[0].body),{mode:'full_scan'});
 assert.equal(state.bulkSelected.a.monitoring_configured,false);
 state.bulkBusy=true;calls=[];
 await setSelectedMonitoring(true);assert.equal(calls.length,0);
 assert.equal(renders,2);
})().catch(e=>{console.error(e);process.exitCode=1});
''')
    result = subprocess.run([shutil.which('node'), str(script)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
