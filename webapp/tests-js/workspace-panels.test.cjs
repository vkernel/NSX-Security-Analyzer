const {test}=require('node:test');const assert=require('node:assert/strict');const {JSDOM}=require('jsdom');const fs=require('node:fs');const path=require('node:path');
function setup(extra=''){const d=new JSDOM(`<main>${extra}<form id="edit" method="post"><details data-section-panel><summary>Edit component</summary><input name="scope" value="Application"><button type="submit">Save</button></details></form><a data-record-panel href="/finding/1">Finding</a><div id="saved-approval-sections"><details><summary>Members</summary><p>One</p></details><details><summary>References</summary><p>Two</p></details></div></main>`,{url:'https://example.test/list',runScripts:'outside-only'});d.window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};d.window.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new d.window.Event('close'));};d.window.confirm=()=>false;d.window.eval(fs.readFileSync(path.join(__dirname,'../static/workspace-tabs.js'),'utf8'));d.window.eval(fs.readFileSync(path.join(__dirname,'../static/workspace-panels.js'),'utf8'));return d;}
test('section drawer preserves field association, edited values and focus',()=>{const dom=setup(),d=dom.window.document,summary=d.querySelector('summary');summary.click();const dialog=d.querySelector('.workspace-panel'),input=dialog.querySelector('input');assert.equal(dialog.open,true);assert.equal(input.form.id,'edit');input.value='Changed';assert.equal(new dom.window.FormData(d.getElementById('edit')).get('scope'),'Changed');dialog.querySelector('header button:last-child').click();assert.equal(d.querySelector('details input').value,'Changed');assert.equal(d.querySelector('details input').getAttribute('form'),null);assert.equal(d.activeElement,summary);dom.window.close();});
test('evidence categories show one section without deleting other content',()=>{const dom=setup(),d=dom.window.document,root=d.getElementById('saved-approval-sections');assert.equal(root.querySelectorAll('details:not([hidden])').length,1);root.querySelectorAll('button')[1].click();assert.equal(root.querySelectorAll('details')[1].hidden,false);assert.equal(root.querySelectorAll('details')[0].hidden,true);dom.window.close();});
test('modified clicks keep normal navigation and regular click opens one record frame',()=>{const dom=setup(),d=dom.window.document,a=d.querySelector('[data-record-panel]');a.dispatchEvent(new dom.window.MouseEvent('click',{bubbles:true,ctrlKey:true,cancelable:true}));assert.equal(d.querySelector('.workspace-panel').open,false);a.click();assert.equal(d.querySelectorAll('[data-workspace-frame]').length,1);assert.equal(d.querySelector('[data-workspace-frame]').src,'https://example.test/finding/1');dom.window.close();});

 test('component validation restores controls before focusing the invalid field',()=>{const dom=setup(`<nav class="workspace-steps"><a href="#policy-components">Components</a></nav><section class="naming-editor"><form method="post"><div class="form-grid"><input name="policy_name"></div><h3 id="policy-components">Components</h3><p>Help</p><div data-naming-components><fieldset class="naming-component"><details><summary>Component</summary><input name="components-0-scope" required></details></fieldset></div><button data-add-component type="button">Add</button><p data-component-status></p></form></section>`),d=dom.window.document;d.querySelector('[data-step=components]').click();d.querySelector('.naming-component summary').click();const field=d.querySelector('[name="components-0-scope"]');assert.equal(field.closest('dialog').open,true);field.dispatchEvent(new dom.window.Event('invalid',{cancelable:true}));assert.equal(field.closest('dialog'),null);assert.equal(field.closest('details').open,true);assert.equal(d.querySelector('[data-naming-components]').hidden,false);dom.window.close();});

test('component summary tracks sidebar edits and keeps edited values in the draft',()=>{
 const dom=setup(`<section class="naming-editor"><form method="post"><div class="form-grid"></div><h3 id="policy-components">Components</h3><p>Help</p><input name="components-TOTAL_FORMS" value="1"><div data-naming-components><fieldset class="naming-component"><details><summary>Old summary</summary><input name="components-0-field" value="Location"><select name="components-0-source"><option value="tag">Tag</option><option value="fixed">Fixed</option></select><input name="components-0-scope" value="Location"><input name="components-0-literal"><input name="components-0-ORDER" value="1"></details></fieldset></div><button data-add-component type="button">Add</button><p data-component-status></p></form></section>`),d=dom.window.document;
 dom.window.eval(fs.readFileSync(path.join(__dirname,'../static/naming-policy.js'),'utf8'));
 d.querySelector('[data-step=components]').click();
 const row=d.querySelector('.naming-component'),summary=row.querySelector('summary'),form=row.closest('form');summary.click();
 assert.ok(row.closest('dialog'));
 const edit=(key,value,type='input')=>{const input=row.querySelector(`[name$="-${key}"]`);input.value=value;input.dispatchEvent(new dom.window.Event(type,{bubbles:true}));};
 edit('field','VDI user');edit('scope','VDI_Gebruiker');
 assert.equal(summary.textContent,'VDI user · Tag scope: VDI_Gebruiker');
 edit('source','fixed','change');edit('literal','SZ-TRD_VDI00-C-P0_VDI-DC_POL');
 assert.equal(summary.textContent,'VDI user · Fixed text: SZ-TRD_VDI00-C-P0_VDI-DC_POL');
 assert.equal(new dom.window.FormData(form).get('components-0-literal'),'SZ-TRD_VDI00-C-P0_VDI-DC_POL');
 d.querySelector('.workspace-panel footer button').click();
 assert.equal(row.closest('form'),form);assert.match(summary.textContent,/Fixed text: SZ-/);
 dom.window.close();
});

test('explicit policy sections keep components, guidance and save controls in document order',()=>{
 const dom=setup(`<nav class="workspace-steps"><a href="#policy-scope">Scope</a><a href="#policy-components">Components</a></nav><section class="naming-editor"><form method="post"><div data-policy-scope><div class="form-grid"><input name="name"></div></div><div data-policy-components><h3 id="policy-components">Components</h3><p>Component guidance</p><div data-naming-components><fieldset class="naming-component"><details><summary>Application</summary><input name="scope" required></details></fieldset></div><button data-add-component type="button">Add</button></div><div class="form-actions"><button>Save</button></div></form></section>`),d=dom.window.document;
 d.querySelector('[data-step=components]').click();assert.equal(d.querySelector('[data-policy-scope]').hidden,true);assert.equal(d.querySelector('[data-policy-components]').hidden,false);assert.equal(d.querySelector('.naming-editor form').lastElementChild.className,'form-actions');assert.equal(d.querySelectorAll('.workspace-steps').length,1);dom.window.close();
});

// Simulate the record frame finishing a navigation to a page with the given markup.
function frameLoad(dom,html,url){const frame=dom.window.document.querySelector('[data-workspace-frame]');const page=new JSDOM(html,{url});
 Object.defineProperty(frame,'contentDocument',{configurable:true,get:()=>page.window.document});Object.defineProperty(frame,'contentWindow',{configurable:true,get:()=>page.window});
 frame.dispatchEvent(new dom.window.Event('load'));return page;}

test('closing a record panel refreshes the review task list in place',async()=>{
 const dom=setup('<div id="review-results"><p>Old task</p></div>'),w=dom.window,d=w.document;const replaced=[];
 w.RefreshRegion={replace:(root,fresh)=>{replaced.push(root.id);root.replaceChildren(...fresh.childNodes);}};
 w.fetch=async()=>({ok:true,redirected:false,text:async()=>'<main><div id="review-results"><p>Next task</p></div></main>'});
 d.querySelector('[data-record-panel]').click();d.querySelector('.workspace-panel header button:last-child').click();
 await new Promise(resolve=>setTimeout(resolve,10));
 assert.deepEqual(replaced,['review-results']);assert.equal(d.getElementById('review-results').textContent,'Next task');dom.window.close();
});

test('a review decision that ends the queue closes the panel and keeps its notice',()=>{
 const dom=setup('<div class="notice success">Stale notice</div><div id="review-results" data-review-board></div>'),w=dom.window,d=w.document;let refreshed=0;
 d.addEventListener('workspace-panel-closed',()=>refreshed++);
 d.querySelector('[data-record-panel]').click();const dialog=d.querySelector('.workspace-panel');assert.equal(dialog.open,true);
 frameLoad(dom,'<main><h1>Finding</h1><form method="post"></form></main>','https://example.test/finding/2');
 assert.equal(dialog.open,true,'the next task stays in the panel');assert.equal(dialog.querySelector('h2').textContent,'Finding');
 frameLoad(dom,'<main><div class="notice success">All tasks in Assigned to me are done.</div><div data-review-board></div></main>','https://example.test/list');
 assert.equal(dialog.open,false);assert.equal(refreshed,1);
 assert.deepEqual([...d.querySelectorAll('main > .notice')].map(n=>n.textContent),['All tasks in Assigned to me are done.']);dom.window.close();
});
