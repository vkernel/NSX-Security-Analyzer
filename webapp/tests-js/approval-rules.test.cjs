const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {JSDOM}=require('jsdom');
function setup(scope='groups',extra=''){
 const scopes=JSON.stringify({unused:'groups',empty_group:'groups',zero_hits:'rules',disabled:'rules',empty_policy:'policies'});
 const kinds=['unused','empty_group','zero_hits','disabled','empty_policy'].map(k=>`<div><label><input type="checkbox" name="finding_kinds" value="${k}">${k}</label></div>`).join('');
 const dom=new JSDOM(`<script type="application/json" id="approval-rule-kind-scopes">${scopes}</script><form data-approval-rule-form><select name="applies_to"><option value="groups">Groups</option><option value="rules">Rules</option><option value="policies">Policies</option></select>${kinds}
 <div data-rule-scope="groups"><input type="checkbox" name="membership_types" value="static" checked><select name="usage"><option value=""></option><option value="unused" selected>u</option></select></div>
 <div data-rule-scope="rules"><input type="checkbox" name="actions" value="DROP"></div>
 <div data-rule-scope="rules policies"><input type="checkbox" name="categories" value="Application"></div>${extra}</form>`,{runScripts:'outside-only'});
 dom.window.document.querySelector('select[name=applies_to]').value=scope;
 dom.window.eval(readFileSync(join(__dirname,'../static/approval-rules.js'),'utf8'));return dom;
}
test('editor shows only conditions for the selected object type',()=>{
 const dom=setup('groups'),d=dom.window.document;
 assert.equal(d.querySelector('[data-rule-scope="groups"]').hidden,false);
 assert.equal(d.querySelector('[data-rule-scope="rules"]').hidden,true);
 assert.equal(d.querySelector('input[value=zero_hits]').closest('div').hidden,true);
 assert.equal(d.querySelector('input[value=unused]').closest('div').hidden,false);
 dom.window.close();
});
test('switching object type clears hidden choices so a rule never keeps an invisible condition',()=>{
 const dom=setup('groups'),w=dom.window,d=w.document,select=d.querySelector('select[name=applies_to]');
 d.querySelector('input[value=unused]').checked=true;
 select.value='rules';select.dispatchEvent(new w.Event('change'));
 assert.equal(d.querySelector('input[name=membership_types]').checked,false);
 assert.equal(d.querySelector('select[name=usage]').value,'');
 assert.equal(d.querySelector('input[value=unused]').checked,false);
 assert.equal(d.querySelector('[data-rule-scope="groups"]').hidden,true);
 assert.equal(d.querySelector('[data-rule-scope="rules policies"]').hidden,false);
 dom.window.close();
});
test('on load a block with saved values or errors stays visible instead of being silently hidden',()=>{
 const dom=setup('rules'),d=dom.window.document;
 assert.equal(d.querySelector('[data-rule-scope="groups"]').hidden,false);
 assert.equal(d.querySelector('input[name=membership_types]').checked,true);
 dom.window.close();
});
