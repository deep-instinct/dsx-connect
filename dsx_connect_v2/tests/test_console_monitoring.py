"""Check monitoring saves, shared scope rows, and failed-save rollback."""
from pathlib import Path
import shutil
import subprocess
import pytest

@pytest.mark.skipif(shutil.which('node') is None, reason='Node required')
def test_monitoring_toggle(tmp_path):
    html = (Path(__file__).resolve().parents[1] / 'dsx_connect_v2/ui/operator_console.html').read_text()
    helper = html[html.index('    async function setScopeMonitoring('):html.index('    async function scanScope(')]
    script = tmp_path / 'monitor.cjs'
    script.write_text('const assert=require("node:assert/strict");\n' + helper + '''
let state={protectedAssets:[{matching_scope_id:'s'},{matching_scope_id:'s'},{matching_scope_id:'other'}]};
let calls=[],alerts=[],renders=0,fail=false;
function alert(message){alerts.push(message)}
function renderProtectedAssets(){renders++}
async function fetchJson(url,options){
 calls.push({url,...options});
 assert.equal(input.disabled,true);
 if(fail) throw Error('offline');
 return {scope_id:'s',enabled:true,mode:JSON.parse(options.body).mode};
}
let input={checked:true,disabled:false,dataset:{scope:'s'}};
(async()=>{
 await setScopeMonitoring(input);
 assert.equal(calls[0].method,'PATCH');
 assert.deepEqual(JSON.parse(calls[0].body),{mode:'monitor'});
 assert.equal(state.protectedAssets[0].monitoring_configured,true);
 assert.equal(state.protectedAssets[1].monitoring_configured,true);
 assert.equal(state.protectedAssets[2].monitoring_configured,undefined);
 input.checked=false; await setScopeMonitoring(input);
 assert.deepEqual(JSON.parse(calls[1].body),{mode:'full_scan'});
 assert.equal(state.protectedAssets[0].monitoring_configured,false);
 fail=true;input.checked=true;await setScopeMonitoring(input);
 assert.equal(input.checked,false);
 assert.equal(input.disabled,false);
 assert.equal(state.protectedAssets[0].monitoring_configured,false);
 assert.equal(alerts.length,1);assert.equal(renders,3);
})().catch(e=>{console.error(e);process.exitCode=1});
''')
    result = subprocess.run([shutil.which('node'), str(script)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
