"""Draft preview requests must not show stale results after editing rules."""
from pathlib import Path
import shutil
import subprocess
import pytest


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is required')
def test_selection_preview_uses_draft_and_discards_stale_response(tmp_path):
    html = (Path(__file__).resolve().parents[1] / 'dsx_connect_v2/ui/operator_console.html').read_text()
    code = html[html.index('    let selectionTestGeneration = 0'):html.index('    document.getElementById("test-file-selection").addEventListener')]
    script = tmp_path / 'selection.cjs'
    script.write_text('''const assert = require('node:assert/strict');
const nodes = new Map();
const document = {getElementById(id){if(!nodes.has(id)) nodes.set(id,{value:'',innerHTML:'',textContent:'',disabled:false});return nodes.get(id);}};
const endpoints = {policies:'/policies'};
let resolveResponse, calls=[];
function fetchJson(url, options){calls.push({url,options});return new Promise(resolve=>resolveResponse=resolve);}
function currentDefaultPolicy(){return {protection_filter:'- *.txt'};}
function escapeHtml(value){return String(value).replaceAll('<','&lt;');}
''' + code + '''
(async()=>{
 document.getElementById('selection-test-scope').value='scope';
 const stale = testFileSelection();
 assert.equal(calls[0].url,'/policies/test-selection');
 assert.deepEqual(JSON.parse(calls[0].options.body),{scope_id:'scope',definition:{protection_filter:'- *.txt'}});
 invalidateSelectionTest('Rules changed');
 assert.equal(calls[0].options.signal.aborted,true);
 resolveResponse({samples:[{path:'old.txt',included:true}],included:1,excluded:0});
 await stale;
 assert.equal(document.getElementById('selection-test-results').innerHTML,'');
 assert.equal(document.getElementById('selection-test-status').textContent,'Rules changed');
 const fresh = testFileSelection();
 resolveResponse({samples:[{path:'a.pdf',included:true}],included:1,has_more:true});
 await fresh;
 const result=document.getElementById('selection-test-results').innerHTML;
 assert.ok(result.includes('Selected') && result.includes('a.pdf'));
 assert.ok(document.getElementById('selection-test-status').textContent.includes('not an exhaustive test'));
 assert.equal(document.getElementById('test-file-selection').disabled,false);
})().catch(e=>{console.error(e);process.exitCode=1});
''')
    result = subprocess.run(['node',str(script)],capture_output=True,text=True,timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
