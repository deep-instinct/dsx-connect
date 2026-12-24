from pathlib import Path
import shutil,subprocess
import pytest

@pytest.mark.skipif(shutil.which('node') is None,reason='Node unavailable')
def test_menu_matches_selection_protection_capabilities_and_active_jobs(tmp_path):
    html=(Path(__file__).resolve().parents[1]/'dsx_connect_v2/ui/operator_console.html').read_text()
    code=html[html.index('    function selectedActionEligibility('):html.index('    function currentSelectedAssets(')]
    script=tmp_path/'eligibility.cjs'
    script.write_text("const assert=require('node:assert/strict');\n"+code+'''
const connector={integration_id:'gcs',enabled:true,capability_read:true,capability_enumerate:true,capability_monitor:true};
const base={integration_id:'gcs',platform:'gcs',selector:'bucket',coverage_state:'unprotected'};
let r=selectedActionEligibility([base],[connector]);
assert.equal(r.start.length,0);assert.equal(r.stop.length,0);assert.equal(r.enable.length,0);assert.equal(r.disable.length,0);
assert.equal(r.protect.length,1);assert.equal(r.subpath.length,1);
r=selectedActionEligibility([{...base,coverage_state:"partial",protected_subpaths:[{scope_id:"child"}]}],[connector]);
assert.equal(r.protect.length,0);assert.equal(r.subpath.length,1);assert.equal(r.start.length,0);assert.equal(r.enable.length,0);
r=selectedActionEligibility([{...base,protected_subpaths:[{scope_id:"disabled-child",enabled:false}]}],[connector]);assert.equal(r.protect.length,0);
const protectedAsset={...base,coverage_state:'protected',matching_scope_id:'scope',monitoring_supported:true,monitoring_configured:false};
r=selectedActionEligibility([protectedAsset],[connector]);
assert.equal(r.start.length,1);assert.equal(r.enable.length,1);assert.equal(r.protect.length,0);
r=selectedActionEligibility([protectedAsset],[{...connector,capability_monitor:false}]);assert.equal(r.enable.length,0);
const active={...protectedAsset,last_scan:{job_id:'job',state:'running'},monitoring_supported:false,monitoring_configured:true};
r=selectedActionEligibility([base,active],[connector]);
assert.equal(r.start.length,0);assert.equal(r.stop.length,1);assert.equal(r.disable.length,1);assert.equal(r.subpath.length,0);
assert.equal(r.protect.length,1);assert.equal(r.enable.length,0);
r=selectedActionEligibility([protectedAsset],[{...connector,capability_read:false}]);
assert.equal(r.start.length,0);assert.equal(r.subpath.length,0);
r=selectedActionEligibility([{...base,coverage_state:'unknown'}],[connector]);assert.equal(r.protect.length,0);assert.equal(r.subpath.length,0);
r=selectedActionEligibility([protectedAsset],[connector],{scope:{job_id:'new',state:'running'}});assert.equal(r.start.length,0);assert.equal(r.stop.length,1);
r=selectedActionEligibility([{...active,last_scan:{job_id:'j',state:'completed'}}],[connector]);assert.equal(r.stop.length,0);
r=selectedActionEligibility([{...base,coverage_state:'disabled',matching_scope_id:'scope'}],[connector]);assert.equal(r.protect.length,1);assert.equal(r.start.length,0);
r=selectedActionEligibility([base],[]);assert.equal(r.start.length,0);assert.equal(r.protect.length,0);
''')
    result=subprocess.run(['node',str(script)],capture_output=True,text=True)
    assert result.returncode==0,result.stderr


def test_subpath_dialog_uses_console_theme():
    html=(Path(__file__).resolve().parents[1]/'dsx_connect_v2/ui/operator_console.html').read_text()
    assert '<dialog class="scan-confirm-dialog" id="protect-subpath-dialog"' in html

@pytest.mark.skipif(shutil.which('node') is None,reason='Node unavailable')
def test_partial_parent_menu_names_profiles_and_offers_view_instead_of_assignment(tmp_path):
    html=(Path(__file__).resolve().parents[1]/'dsx_connect_v2/ui/operator_console.html').read_text()
    code=html[html.index('    function renderProtectedAssetActionSelect('):html.index('    let subpathViewerAsset =')]
    script=tmp_path/'partial.cjs'
    script.write_text('''const assert=require('node:assert/strict');
const state={policyCatalog:[{policy_id:'pdf',display_name:'PDF quarantine'}]};
const pendingProtectionUpdates=new Set();
const protectionUpdateKey=a=>a.selector;
const escapeHtml=s=>String(s??'');
const policyDisplayName=p=>p.display_name;
const protectedAssetPolicyLabel=a=>'Default Protection Profile';
'''+code+'''
const asset={selector:'bucket',platform:'gcs',coverage_state:'partial',protected_subpaths:[{scope_id:'s',enabled:true,policy_id:'pdf',profile_name:'pdf'}]};
const output=renderProtectedAssetActionSelect(asset);
assert.ok(output.includes('Partially protected — PDF quarantine'));
assert.ok(output.includes('value="view-subpaths"'));
assert.ok(output.includes('value="protect-subpath"'));
assert.ok(!output.includes('value="profile:'));
const disabled=renderProtectedAssetActionSelect({...asset,coverage_state:'unprotected',protected_subpaths:[{scope_id:'s',enabled:false}]});
assert.ok(disabled.includes('Subpath protection configured (disabled)'));
assert.ok(!disabled.includes('value="profile:'));
''')
    result=subprocess.run(['node',str(script)],capture_output=True,text=True)
    assert result.returncode==0,result.stderr
