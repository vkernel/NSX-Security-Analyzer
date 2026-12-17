// Run with Node's test runner and jsdom available through NODE_PATH.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {JSDOM} = require('jsdom');
const source = name => readFileSync(join(__dirname, '../static', name), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));

test('saved members load remotely and switch to live members with change markers', async () => {
  const sections = [{key:'virtual-machines',title:'VMs',remote:true,available:true,items:[],count:2,saved:2,status:'complete',status_text:'complete',notes:['Saved note.']}];
  const dom = new JSDOM(`<div id="saved-approval-sections" data-members-url="/members"></div><script type="application/json" id="approval-saved-sections">${JSON.stringify(sections)}</script>
    <div data-live-evidence="/verify"><form><button>Verify</button></form><p data-live-status></p><progress></progress><p data-live-time></p><div data-live-results></div><button data-live-refresh></button></div>`,
    {runScripts:'outside-only', pretendToBeVisual:true, url:'https://example.test/finding/'});
  const w = dom.window, d = w.document, calls = [];
  w.setTimeout = () => 1; w.AbortSignal.timeout = () => undefined;
  w.fetch = async url => {
    const u = new URL(String(url), 'https://example.test'); calls.push(u.pathname + u.search);
    if (u.pathname === '/members') return {ok:true, json:async () => ({items:[{name:'saved-vm', identity:'/vm/saved'}], count:1, page:0})};
    if (u.pathname === '/verify' && u.searchParams.get('section')) return {ok:true, json:async () => ({items:[{name:'gone', identity:'/vm/gone', _change:'removed'}, {display_name:'new', path:'/vm/new', _change:'added'}], count:2, page:0})};
    if (u.pathname === '/verify') return {ok:true, json:async () => ({status:'succeeded', message:'Completed', finished_at:'2026-12-17T10:00:00Z', requested_at:'2026-12-17T09:59:00Z', stale:false,
      result:{sections:[{key:'virtual-machines', title:'VM members', count:1, retained:1}], member_diff:{'virtual-machines':{compared:true, added:1, removed:1}}}})};
    return {ok:true, text:async () => '<div></div>'};
  };
  w.eval(source('approval-evidence.js')); await tick(); await tick();
  const saved = d.querySelector('#saved-approval-sections details[data-evidence-key="virtual-machines"]');
  assert.equal(saved.querySelector('summary').textContent, 'VMs (2)');
  saved.open = true; saved.dispatchEvent(new w.Event('toggle')); await tick(); await tick();
  assert.match(calls.find(c => c.startsWith('/members')), /section=virtual-machines/);
  assert.match(saved.textContent, /saved-vm/);
  assert.match(saved.textContent, /Saved note\./);
  const buttons = [...saved.querySelectorAll('.member-sources button')];
  assert.deepEqual(buttons.map(b => b.textContent), ['Saved', 'Current (live)']);
  assert.equal(buttons[0].getAttribute('aria-pressed'), 'true');
  buttons[1].click(); await tick(); await tick();
  assert.equal(buttons[1].getAttribute('aria-pressed'), 'true');
  assert.match(saved.textContent, /1 added, 1 removed since collection/);
  const changes = [...saved.querySelectorAll('li .member-change')].map(t => t.textContent);
  assert.deepEqual(changes, ['Removed since collection', 'Added since collection']);
  assert.match(d.querySelector('[data-live-results] summary').textContent, /1 added, 1 removed since collection/);
  dom.window.close();
});

test('a stale live check does not offer the live member switch', async () => {
  const sections = [{key:'virtual-machines',title:'VMs',remote:true,available:true,items:[],count:null,saved:0,status:'not_collected',status_text:'not collected',notes:[]}];
  const dom = new JSDOM(`<div id="saved-approval-sections" data-members-url="/members"></div><script type="application/json" id="approval-saved-sections">${JSON.stringify(sections)}</script>
    <div data-live-evidence="/verify"><form><button>Verify</button></form><p data-live-status></p><progress></progress><p data-live-time></p><div data-live-results></div><button data-live-refresh></button></div>`,
    {runScripts:'outside-only', pretendToBeVisual:true, url:'https://example.test/finding/'});
  const w = dom.window, d = w.document;
  w.setTimeout = () => 1; w.AbortSignal.timeout = () => undefined;
  w.fetch = async url => String(url) === '/verify' ? {ok:true, json:async () => ({status:'succeeded', message:'Done', finished_at:'2026-12-17T10:00:00Z', stale:true,
    result:{sections:[{key:'virtual-machines', title:'VM members', count:0, retained:0}], member_diff:{'virtual-machines':{compared:false, saved_status:'not_collected'}}}})} : {ok:true, text:async () => '<div></div>'};
  w.eval(source('approval-evidence.js')); await tick(); await tick();
  const saved = d.querySelector('#saved-approval-sections details');
  assert.equal(saved.querySelector('summary').textContent, 'VMs (not collected)');
  assert.equal(saved.querySelector('.member-sources').hidden, true);
  assert.match(d.querySelector('[data-live-results] summary').textContent, /saved list incomplete, not compared/);
  dom.window.close();
});
