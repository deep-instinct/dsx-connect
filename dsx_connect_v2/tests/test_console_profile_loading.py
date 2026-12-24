"""Profile requests must not wait for unrelated startup requests."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is required')
def test_profiles_load_while_unrelated_startup_is_stalled(tmp_path):
    html = (Path(__file__).resolve().parents[1] / 'dsx_connect_v2/ui/operator_console.html').read_text()
    code = html[html.index('    function importAssignedPolicyProfiles()'):html.index('    function setConnectorDrawerOpen(')]
    script = tmp_path / 'profiles.cjs'
    script.write_text('''const assert = require('node:assert/strict');
const state = {activeTab:'dashboard',activeAssetsTab:'connectors',selectComparisonOnLoad:false,policyCatalog:[{policy_id:'local',definition:{protection_filter:'- *.exe'}}]};
const endpoints = {policies:'/policies'};
const status = {textContent:''};
const document = {getElementById:()=>status};
let releaseProfile, releaseDashboard, requests=0, rendered=0;
function fetchJson(url) { assert.equal(url,'/policies?include_assignments=false'); requests++; return new Promise(resolve=>releaseProfile=resolve); }
function renderPolicies(){rendered++;}
function cloneValue(v){return JSON.parse(JSON.stringify(v));}
function normalizePolicyCatalogEntry(v){return v;}
let saved=0;
function savePolicyCatalog(){saved++;}
function renderPolicyBaseOptions(){}
function loadDashboard(){return new Promise(resolve=>releaseDashboard=resolve);}
async function loadDsxaStatus(){}
async function loadOverview(){}
async function loadConnectors(){}
async function loadApplications(){}
async function loadScanResults(){}
async function loadProtectedAssets(){}
''' + code + '''
(async()=>{
 const startup = refreshAll();
 const shared = loadPolicies();
 assert.equal(requests,1,'Profile requests should be deduplicated');
 releaseProfile({policies:[{policy_id:'test',display_name:'Assigned profile',definition:{protection_filter:'+ /dsx-connect/***\\n- *'}}]});
 await shared;
 assert.equal(rendered,1,'Profiles must render before dashboard resolves');
 assert.equal(policiesLoaded,true);
 assert.equal(status.textContent,'');
 assert.equal(state.policies[0].policy_id,'test');
 assert.equal(state.policyCatalog.length,2);
 assert.equal(state.policyCatalog[1].display_name,'Assigned profile');
 assert.equal(saved,1);
 assert.notEqual(state.policyCatalog[1].definition,state.policies[0].definition);
 state.policies=[{policy_id:'local',definition:{protection_filter:'changed'}},{policy_id:'test'}];
 importAssignedPolicyProfiles();
 assert.equal(state.policyCatalog.length,2,'Assigned profiles must not duplicate');
 assert.equal(state.policyCatalog[0].definition.protection_filter,'- *.exe','Local edits must survive refresh');
 assert.equal(saved,1);
 releaseDashboard();
 await startup;
 assert.equal(requests,1);
})().catch(e=>{console.error(e);process.exitCode=1});
''')
    result = subprocess.run(['node', str(script)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
