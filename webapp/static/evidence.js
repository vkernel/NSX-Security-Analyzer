/* Shared read-only evidence UI. Raw values always enter the DOM as text. */
(() => {
  const make=(tag,text)=>{const node=document.createElement(tag);if(text!=null)node.textContent=text;return node;};
  window.evidenceState=(container,message,retry)=>{
    const state=make('div');state.className='evidence-state';state.setAttribute('role','status');state.append(make('p',message));
    if(retry){const button=make('button','Retry');button.type='button';button.onclick=retry;state.append(button);}
    container.replaceChildren(state);
  };
  window.technicalEvidence=(raw)=>{
    if(typeof raw!=='string')raw=JSON.stringify(raw,null,2) ?? 'Not recorded';
    const block=make('div');block.className='code-block technical-viewer';
    let json=false;try{JSON.parse(raw);json=true;}catch{}
    const toolbar=make('div');toolbar.className='code-toolbar';
    const lines=raw.split('\n'),list=make('ol');list.className='code-lines';list.tabIndex=0;list.setAttribute('aria-label','Read-only '+(json?'JSON':'text')+' with line numbers');
    toolbar.append(make('span',(json?'JSON':'Text')+' · '+lines.length+' lines · Read only'));
    const action=(label,fn)=>{const button=make('button',label);button.type='button';button.onclick=()=>fn(button);toolbar.append(button);return button;};
    action('Copy',async button=>{try{
      if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(raw);
      else{const field=make('textarea',raw);field.readOnly=true;field.style.cssText='position:fixed;opacity:0';block.append(field);field.select();try{if(!document.execCommand('copy'))throw new Error('Copy unavailable');}finally{field.remove();button.focus();}}
      button.textContent='Copied';}catch{button.textContent='Copy unavailable';}setTimeout(()=>button.textContent='Copy',2000);});
    const wrap=action('Wrap',button=>{const active=block.classList.toggle('wrap');button.setAttribute('aria-pressed',String(active));});wrap.setAttribute('aria-pressed','false');
    const expand=action('Expand',button=>{const active=block.classList.toggle('expanded');button.textContent=active?'Reduce':'Expand';button.setAttribute('aria-pressed',String(active));});expand.setAttribute('aria-pressed','false');
    let position=0;const more=make('button','Show more lines');more.type='button';
    const render=()=>{const end=Math.min(position+200,lines.length);for(;position<end;position++){
      const li=make('li'),line=lines[position];
      if(json && line.length<20000){const pattern=/"(?:\\.|[^"\\])*"\s*:|"(?:\\.|[^"\\])*"|\b(?:true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;let offset=0;for(const match of line.matchAll(pattern)){li.append(document.createTextNode(line.slice(offset,match.index)));const token=make('span',match[0]);token.className=match[0].endsWith(':')?'json-key':match[0].startsWith('"')?'json-string':'json-value';li.append(token);offset=match.index+match[0].length;}li.append(document.createTextNode(line.slice(offset)||' '));}
      else li.textContent=line||' ';list.append(li);
    }more.hidden=position===lines.length;more.textContent='Show next '+Math.min(200,lines.length-position)+' lines';};
    more.onclick=render;block.append(toolbar,list,more);render();return block;
  };
  window.enhanceTechnicalEvidence=container=>{
    container.querySelectorAll('.code-block:not(.technical-viewer)').forEach(block=>{const lines=block.querySelectorAll('.code-lines li');if(lines.length)block.replaceWith(window.technicalEvidence(Array.from(lines,li=>li.textContent).join('\n')));});
    container.querySelectorAll('pre').forEach(pre=>pre.replaceWith(window.technicalEvidence(pre.textContent)));
  };
  // Preserve DOM nodes/listeners so returning retains expanded sections and pagination.
  window.openRelatedEvidence=async(body,query,label)=>{
    const dialog=body.closest('dialog'),heading=dialog.querySelector('h2'),nodes=Array.from(body.childNodes),title=heading.textContent,scroll=dialog.scrollTop;
    const membershipSource=body.querySelector('.evidence-membership-source select')?.value||'saved';
    const previousRequest=dialog.reportRequest, previousGeneration=body.evidenceGeneration, previousPending=dialog.tagPending,previousWide=dialog.classList.contains('evidence-firewall-wide');
    const previousBack=dialog.querySelector('.evidence-back');if(previousBack)previousBack.hidden=true;
    const token={};dialog.reportRequest=token;
    const back=make('button','← Back to '+title.replace(/ —.*$/,''));back.type='button';back.className='evidence-back';
    const restore=()=>{if(dialog.tagPending!==previousPending)dialog.tagPending?.abort();dialog.tagPending=previousPending;dialog.reportRequest=previousRequest;body.evidenceGeneration=previousGeneration;body.replaceChildren(...nodes);heading.textContent=title;dialog.classList.toggle('evidence-firewall-wide',previousWide);back.remove();if(previousBack)previousBack.hidden=false;dialog.scrollTop=scroll;};
    back.onclick=restore;dialog.querySelector('.dialog-heading').after(back);heading.textContent=label;
    const open=async()=>{window.evidenceState(body,'Loading evidence…');try{
      const record=await window.reportData(null,{op:'resolve',...query});if(!dialog.open||dialog.reportRequest!==token)return;
      const button=make('button');button.className='detail-button';button.dataset.title=label;button.dataset.evidenceView=record.view;
      button.dataset.membershipSource=membershipSource;
      button.dataset[record.view==='tags'?'tagRow':'evidenceRow']=record.id;
      button.hidden=true;document.querySelector('main').append(button);button.click();dialog.addEventListener('close',()=>button.remove(),{once:true});back.addEventListener('click',()=>button.remove(),{once:true});
    }catch(error){if(dialog.open&&dialog.reportRequest===token)window.evidenceState(body,error.message,open);}};
    dialog.addEventListener('close',()=>back.remove(),{once:true});await open();
  };
  document.addEventListener('click',event=>{const button=event.target.closest('.detail-button');if(button){const dialog=document.getElementById('detail-dialog');if(dialog)dialog.membershipInitialSource=button.dataset.membershipSource||null;}},true);
})();

/* One table vocabulary for reference drawers: names first, quiet identities, explicit states. */
(() => {
  const make=(tag,text)=>{const node=document.createElement(tag);if(text!=null)node.textContent=text;return node;};
  window.evidenceBadge=(value,kind='state')=>{
    // Raw state values (NOT_COLLECTED, not_collected) read as sentence case; actions and markers keep their spelling.
    const raw=value==null?'Not recorded':String(value).replaceAll('_',' ');
    const text=kind==='state'&&/^[A-Z ]+$|^[a-z ]+$/.test(raw)?raw.charAt(0).toUpperCase()+raw.slice(1).toLowerCase():raw,badge=make('span',text);badge.className='evidence-status';
    const key=text.toUpperCase();
    badge.dataset.tone=kind==='action'&&key==='ALLOW'?'positive':kind==='action'&&['DROP','REJECT'].includes(key)?'negative':['DISABLED','PARTIAL','UNAVAILABLE','NOT COLLECTED'].includes(key)?'warning':'neutral';
    return badge;
  };
  window.evidenceObject=(body,item,query)=>{
    const value=typeof item==='string'?{path:item}:item||{},label=value.name||value.display_name||value.tag||(value.path?.startsWith('/infra/')?value.path.split('/').pop():value.path)||'Not recorded',root=make('div');root.className='evidence-object';
    if(query){const link=make('button',label);link.type='button';link.className='evidence-object-link';link.onclick=()=>window.openRelatedEvidence(body,query,label);root.append(link);}
    else root.append(make('span',label));
    if(value.path&&value.path!==label){const path=make('code',value.path);path.className='evidence-path';path.title=value.path;root.append(path);}
    return root;
  };
  window.networkAttachmentCell=item=>{
    const root=make('div');root.className='evidence-attachments';
    for(const via of item.via||[]){const entry=make('dl');entry.className='evidence-attachment';
      for(const [label,value] of [['Interface',via.interface_id],['Port',via.port_path],['Segment',via.segment_path]]){
        const term=make('dt',label+' '),description=make('dd'),code=make('code',value||'Not recorded');code.className='evidence-path';description.append(code);entry.append(term,description);
      }root.append(entry);}
    if(!root.children.length)root.append(make('span','Direct VM association'));
    return root;
  };
  window.ipReferenceCell=item=>{
    const root=make('div');root.className='evidence-reference-lines';
    for(const [index,match] of (item.ip_matches||[]).entries()){
      const line=make('div');line.append(make('span',match.ip+' → '+match.entry));
      for(const path of match.via_groups||[]){const code=make('code','Via '+path);code.className='evidence-path';line.append(code);}
      if(index<3)root.append(line);
      else{let more=root.querySelector('details');if(!more){more=make('details');more.append(make('summary','More IP matches'));root.append(more);}more.append(line);}
    }
    if(item.ip_matches_truncated)root.append(make('small','Additional IP matches omitted here; inspect the saved group definition for all entries.'));
    if(item.ip_checked_at)root.append(make('small','Saved '+(window.workspaceTimeText?window.workspaceTimeText(item.ip_checked_at):item.ip_checked_at)));
    return root;
  };
  const memberNotes=new Map([
    ['VMs linked through effective member ports and saved interface attachments; not direct VM members.',''],
    ['VM members from direct associations for the collected visible VM inventory; default enforcement point.','Collected VM inventory; default enforcement point.'],
    ['NSX reads are not atomic. Membership changes during collection can affect this list.','Membership may change during collection.'],
    ['Some VM identities or association lookups are incomplete; missing members remain unknown.','Some VM lookups are incomplete; missing members are unknown.'],
    ['Detailed lists are retrieved separately from collection. Collected identities are retained; missing members remain unknown.','Detailed list not collected; missing members are unknown.']
  ]);
  window.evidenceTable=({title,columns,load,current=()=>true,wide=false,compactMembership=false,countLabel='confirmed',empty='No relationships recorded in this snapshot.'})=>{
    const root=make('section'),heading=make('h3',title),status=make('p'),coverage=make('p'),content=make('div'),failure=make('div'),pager=make('nav'),previous=make('button','Previous'),next=make('button','Next');
    coverage.className=compactMembership?'evidence-note evidence-member-metadata':'evidence-note';coverage.hidden=true;
    root.className='evidence-table-section';status.className='evidence-table-status';status.setAttribute('role','status');content.className='evidence-table-content';pager.className='evidence-pagination';pager.setAttribute('aria-label',title+' pages');previous.type=next.type='button';previous.setAttribute('aria-label','Previous '+title.toLowerCase());next.setAttribute('aria-label','Next '+title.toLowerCase());pager.append(previous,next);pager.hidden=true;root.append(heading,status,content,pager);
    root.insertBefore(coverage,content);
    failure.hidden=true;root.insertBefore(failure,content);
    let loaded=false,busy=false,version=0,page=0,reloadPending=false,hasNext=false;
    async function render(target=page){
      if(busy||!current())return;busy=true;const token=++version;root.setAttribute('aria-busy','true');failure.hidden=true;status.textContent='Loading '+title.toLowerCase()+'…';previous.disabled=next.disabled=true;
      try{
        const data=await load(target);if(token!==version||!current())return;page=target;loaded=true;
        const scroll=make('div'),table=make('table'),caption=make('caption',title),head=make('thead'),labels=make('tr'),rows=make('tbody');scroll.className='evidence-table-scroll';scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',title+' table');table.className='evidence-table'+(wide?' evidence-firewall-table':'')+(columns.some(column=>[window.networkAttachmentCell,window.ipReferenceCell].includes(column.cell))?' evidence-network-table':'');
        const shown=columns.filter(column=>!column.visible||column.visible(data));
        for(const column of shown){const th=make('th',column.label);th.scope='col';if(column.width)th.style.width=column.width;labels.append(th);}head.append(labels);
        // Optional group headings (columns.groups) start a new row group with full-width header rows.
        let group=rows,previousItem=null;
        for(const item of data.items){const headings=columns.groups?.(item,previousItem)||[];previousItem=item;
          if(headings.length){group=make('tbody');group.className='evidence-row-group';for(const heading of headings){const tr=make('tr'),th=make('th');tr.className='evidence-group-row';tr.dataset.level=heading.level;th.scope='rowgroup';th.colSpan=shown.length;th.append(heading.content);tr.append(th);group.append(tr);}table.append(group);}
          const row=make('tr');for(const column of shown){const td=make('td'),value=column.cell(item);td.dataset.label=column.label;if(value?.nodeType)td.append(value);else td.textContent=value==null?'Not recorded':String(value);row.append(td);}group.append(row);}
        const states={complete:'Complete',partial:'Partial',configured:'Configured',not_applicable:'Not applicable',unavailable:'Unavailable',not_collected:'Not collected',not_supported:'Not supported'};
        const missing=data.status&&data.status!=='complete';
        if(!data.items.length){const row=make('tr'),td=make('td',data.empty_message||(data.status==='not_applicable'?'This member category does not apply to the saved definition.':missing?(data.source==='current_nsx'?'Membership is not established. Refresh to check current NSX.':data.status==='not_collected'?(data.notes?.length?'Member list was not collected; see the collection notes.':'Member identities were not collected in this snapshot. Run a new collection.'):'No member identities saved for this category; membership is not established.'):empty));td.colSpan=shown.length;td.className='evidence-table-empty';row.append(td);rows.append(row);}
        table.prepend(caption,head,rows);scroll.append(table);content.replaceChildren(scroll);status.textContent=data.items.length?`${page*25+1}–${page*25+data.items.length} shown · Page ${page+1}`:'No entries recorded';hasNext=!!data.has_next;pager.hidden=!page&&!hasNext;previous.disabled=!page;next.disabled=!hasNext;
        if(data.status){const total=data.saved_count??data.items.length,unit=total===1&&['matches','references'].includes(countLabel)?(countLabel==='matches'?'match':'reference'):countLabel;
          const count=data.loaded_count!=null?`${data.loaded_count} loaded${data.reported_count!=null?' · '+data.reported_count+' reported by NSX':data.can_continue?' · more available':''}`:data.status==='partial'?total+' '+unit+'; total unknown':'';status.textContent=(states[data.status]||data.status)+(count?' · '+count:'')+' · '+status.textContent;status.dataset.membershipStatus=data.status;}
        const notes=compactMembership?[...new Set((data.notes||[]).map(note=>memberNotes.has(note)?memberNotes.get(note):note))]:(data.notes||[]);
        const repeatCount=compactMembership&&(data.loaded_count!=null||data.status==='partial');
        const counts=repeatCount?(data.loaded_count==null&&data.reported_count!=null?data.reported_count+' reported by NSX':''):data.saved_count!=null?`${data.saved_count} ${data.source==='current_nsx'?'confirmed':'saved'}${data.reported_count!=null?' · '+data.reported_count+' reported by NSX':''}`:'';
        coverage.textContent=[data.source==='current_with_saved_references'?'Current VM associations + saved attachment/IP evidence':data.source==='current_with_saved_network'?'Current VM associations + saved attachments':data.source==='current_nsx'?'Current NSX':data.source==='saved_snapshot'?'Saved snapshot':'',data.stale?'Stale observation':'',counts,data.checked_at?(['current_nsx','current_with_saved_network','current_with_saved_references'].includes(data.source)?'Checked ':'Collected ')+(window.workspaceTimeText?window.workspaceTimeText(data.checked_at):data.checked_at):'',...notes].filter(Boolean).join(' · ');coverage.hidden=!coverage.textContent;
      }catch(error){if(current()){status.textContent='Unable to load '+title.toLowerCase()+(loaded?'; showing the previous loaded page.':'');const targetNode=loaded?failure:content;targetNode.hidden=false;window.evidenceState(targetNode,error.message,()=>render(target));}}
      finally{busy=false;root.removeAttribute('aria-busy');previous.disabled=!page;next.disabled=!hasNext;if(reloadPending){reloadPending=false;if(!root.closest('[hidden]'))render(0);}}
    }
    previous.onclick=()=>render(page-1);next.onclick=()=>render(page+1);
    return {panel:root,wide,show:()=>{if(!loaded)render();},reload:()=>{version++;loaded=false;if(busy)reloadPending=true;else if(!root.closest('[hidden]'))render(0);}};
  };
  window.membershipSource=(body,subject,{automatic=false,initialSource=null}={})=>{
    const panel=make('div'),label=make('label','Membership evidence '),select=make('select'),check=make('button','Check current NSX'),note=make('p');
    panel.className='evidence-membership-source';note.className='evidence-note';note.hidden=true;note.setAttribute('role','status');select.setAttribute('aria-label','Membership evidence');check.type='button';if(automatic)check.textContent='Refresh';
    for(const [value,text] of [['saved','Saved snapshot'],['current','Current NSX']]){const option=make('option',text);option.value=value;select.append(option);}label.append(select);panel.append(label,check,note);
    select.value=body.closest('dialog')?.membershipInitialSource||initialSource||(automatic?'current':'saved');
    const tables=[],changes=[],generation=body.evidenceGeneration;
    let prepared=null,cache=null,reading=null;
    const current=()=>body.evidenceGeneration===generation&&body.closest('dialog')?.open;
    const url=()=>{const value=new URL('memberships/',location.href.split('#')[0].split('?')[0]);value.search=new URLSearchParams(subject);return value;};
    const request=async(section,page,refresh=false,ifNeeded=false,pagingSession=null)=>{
      const target=url();target.searchParams.set('page',page);if(section)target.searchParams.set('section',section);
      if(pagingSession)target.searchParams.set('paging_session',pagingSession);
      const response=await fetch(target,{method:refresh?'POST':'GET',credentials:'same-origin',headers:refresh?{'X-CSRFToken':document.querySelector('#interface-csrf input')?.value||''}:{Accept:'application/json'},...(refresh?{body:new URLSearchParams({...subject,page,section,...(ifNeeded?{refresh_mode:'if_needed'}:{}),...(pagingSession?{paging_session:pagingSession,...(refresh?{refresh_mode:'continue'}:{})}:{})})}:{})});
      if(response.redirected)throw Error('Your session has expired. Reload to sign in.');const result=await response.json();if(!response.ok)throw Error(result.error||'Membership lookup failed.');return result;
    };
    select.onchange=()=>{note.textContent=select.value==='current'?'Cached current observations are separate from this saved snapshot. Use '+(automatic?'Refresh':'Check current NSX')+' to check again.':'';note.hidden=!note.textContent;changes.forEach(fn=>fn());tables.forEach(table=>table.reload());};
    const observe=result=>{cache=result.page>0&&cache?{...result,page:0,items:cache.items,has_next:result.loaded_count>25||result.can_continue}:result;if(current()){check.disabled=result.can_refresh===false;check.title=result.can_refresh===false?'Operator access is required to refresh NSX membership.':'';}};
    const completedMessage=result=>result.paging_session&&result.can_continue?'More members will load as you browse.':result.status==='complete'?'Membership check completed.':'Current check is incomplete; missing memberships remain unknown.';
    const prepare=()=>prepared||(prepared=(async()=>{
      const result=await request('',0);observe(result);
      if(!current())return;
      if((result.stale||result.status!=='complete')&&result.can_refresh){
        check.disabled=true;note.hidden=false;note.textContent='Checking current NSX membership…';
        reading=request('',0,true,true);
        // Existing positive evidence is useful immediately, even while stale.
        // A cold/empty cache still waits so unknown membership cannot look empty.
        const background=result.items.length>0;
        const refreshed=(async()=>{
          try{observe(await reading);if(current()&&select.value==='current'){
            note.hidden=false;note.textContent=completedMessage(cache);
            if(background){changes.forEach(fn=>fn());tables.forEach(table=>table.reload());}
          }}catch(error){if(current()&&select.value==='current'){note.hidden=false;note.textContent=error.message;}}
          finally{reading=null;if(current())check.disabled=cache?.can_refresh===false;}
        })();
        if(!background)await refreshed;
      }else if(result.can_refresh===false&&(result.stale||result.status!=='complete')){note.hidden=false;note.textContent='An operator must refresh membership. Cached results may be incomplete or unavailable.';}
    })().catch(error=>{prepared=null;throw error;}));
    check.onclick=async()=>{if(reading)return;check.disabled=true;note.hidden=false;note.textContent='Checking current NSX membership…';reading=request('',0,true);try{const result=await reading;if(!current())return;observe(result);prepared=Promise.resolve();select.value='current';note.textContent=completedMessage(result);changes.forEach(fn=>fn());tables.forEach(table=>table.reload());}catch(error){if(current())note.textContent=error.message;}finally{reading=null;if(current())check.disabled=cache?.can_refresh===false;}};
    return {panel,register:table=>tables.push(table),onChange:fn=>changes.push(fn),load:async(section,page,saved)=>{
      if(select.value!=='current')return saved();
      if(automatic)await prepare();
      // Refresh already returned this page; do not download it a second time.
      if(!section&&page===0&&cache)return cache;
      let result=await request(section,page,false,false,subject.kind==='group'?cache?.paging_session:null);
      if(subject.kind==='group'&&!section){
        if(result.needs_more){
          if(!result.can_refresh)throw Error('An operator must load more group members. Previously loaded pages remain available.');
          result=await request(section,page,true,false,result.paging_session);
          if(result.needs_more)throw Error('More NSX pages are required. Retry to continue; previously loaded pages remain available.');
        }
        observe(result);
        if(result.paging_session&&current()&&select.value==='current'){note.hidden=false;note.textContent=completedMessage(result);}
      }
      return result;
    },isCurrent:()=>select.value==='current'};
  };
  window.evidenceCategories=(entries,exportIdentity)=>{
    const root=make('div'),nav=make('nav');root.className='evidence-reference-tables';root.dataset.evidenceSection='relationships';root.dataset.evidenceActivate='';nav.className='evidence-category-tabs';nav.setAttribute('aria-label','Reference categories');root.append(nav,...entries.map(entry=>entry.panel));let visible=false,selected=0;
    if(exportIdentity&&window.referenceExportControl)root.prepend(window.referenceExportControl(exportIdentity,entries,()=>selected));
    const size=()=>root.closest('dialog')?.classList.toggle('evidence-firewall-wide',visible&&!!entries[selected].wide);
    window.WorkspaceTabs(nav,entries,{onSelect:index=>{selected=index;if(visible){size();entries[index].show();}}});
    root.addEventListener('evidence-visible',()=>{visible=true;size();entries[selected].show();});return root;
  };
  // Saved rule configuration per reference row; matched entries are marked where they occur.
  window.firewallRuleFieldCell=(body,field,{none='Any'}={})=>{
    const root=make('div');root.className='evidence-reference-lines evidence-rule-field';
    if(!field?.recorded){root.append(make('span','Not recorded'));return root;}
    if(field.origin==='policy')root.append(make('small','From policy'));
    if(field.excluded){const negated=window.evidenceBadge('NOT','marker');negated.dataset.tone='warning';negated.title='Negated selection: every endpoint except these entries';root.append(negated);}
    if(field.any){root.append(make('span',none));return root;}
    const entries=field.items.map(entry=>{
      const line=make('div'),label=entry.known?make('button',entry.name):make('span',entry.name);line.className='evidence-field-entry';label.title=entry.path;
      if(entry.known){label.type='button';label.className='evidence-object-link';label.onclick=()=>window.openRelatedEvidence(body,{path:entry.path},entry.name);}
      line.append(label);
      if(entry.matched){line.dataset.matched='true';const mark=make('span','✓');mark.className='evidence-match-mark';mark.setAttribute('aria-hidden','true');const spoken=make('span',' (matched)');spoken.className='visually-hidden';line.append(mark,spoken);}
      return line;
    });
    root.append(...entries.slice(0,3));
    const hidden=entries.slice(3),omitted=field.total-field.items.length;
    if(hidden.length){const more=make('button','+'+(field.total-3)+' more');more.type='button';more.className='evidence-more';
      more.onclick=()=>{more.replaceWith(...hidden,...(omitted>0?[make('small',omitted+' more in the rule record')]:[]));hidden[0].querySelector('button,span')?.focus?.();};root.append(more);}
    return root;
  };
  window.firewallReferenceColumns=(body,inspect)=>{
    const lines=values=>{const root=make('div');root.className='evidence-reference-lines';for(const value of values)root.append(make('span',value));return root;};
    const field=(name,options)=>item=>window.firewallRuleFieldCell(body,item.rule_fields?.[name],options);
    const columns=[
      {label:'Category',width:8,cell:item=>item.nsx_order?.category||item.category||'Not recorded'},
      {label:'Name',width:12,cell:item=>{const root=make('div'),label=item.name||item.path?.split('/').pop()||'Not recorded',button=make('button',label);root.className='evidence-object evidence-rule-name';
        button.type='button';button.className='evidence-object-link';button.title=item.path||'';button.setAttribute('aria-label','Inspect references for '+label);button.onclick=()=>inspect(item,button);root.append(button);
        const order=item.nsx_order,context=order?(order.rule_sequence!=null?'Rule sequence '+order.rule_sequence:'Rule sequence not recorded'):[item.policy_name,item.category].filter(Boolean).join(' · ');if(context)root.append(make('small',context));return root;}},
      {label:'ID',width:4,cell:item=>item.rule_id},
      {label:'Sources',width:10,cell:field('sources')},
      {label:'Destinations',width:10,cell:field('destinations')},
      {label:'Services',width:9,cell:field('services')},
      {label:'Context profiles',width:8,visible:data=>data.items.some(item=>item.show_context_profiles),cell:field('context_profiles',{none:'None'})},
      {label:'Applied to',width:9,cell:field('applied_to',{none:'DFW'})},
      {label:'Action',width:6,cell:item=>window.evidenceBadge(item.action,'action')},
      {label:'State',width:7,cell:item=>window.evidenceBadge(item.disabled===true?'Disabled':item.disabled===false?'Enabled':null)},
      {label:'Matched in',width:8,cell:item=>{const root=lines(item.matched_fields||[]),direct=new Set((item.field_matches||[]).map(match=>match.group.path)),indirect=(item.matched_groups||[]).filter(group=>!direct.has(group.path));
        for(const group of indirect.slice(0,3)){const entry=make('div'),link=make('button',group.name||group.path);entry.className='evidence-firewall-match';link.type='button';link.className='evidence-object-link';link.title=group.path;link.onclick=()=>window.openRelatedEvidence(body,{path:group.path},group.name||group.path);entry.append(make('small','Field not retained'),link);root.append(entry);}
        if(indirect.length>3||item.groups_truncated)root.append(make('small','More groups in rule inspection'));
        if(!root.children.length)root.append(make('span','Not retained'));return root;}},
      {label:'Reason / limits',width:9,cell:item=>{const root=lines([item.reference_reason||'Not retained',item.network_checked_at?'Attachment collected '+(window.workspaceTimeText?window.workspaceTimeText(item.network_checked_at):item.network_checked_at):'',item.field_note].filter(Boolean));if(item.ip_matches?.length)root.append(window.ipReferenceCell(item));return root;}}
    ].map(column=>({...column,width:column.width+'%'}));
    columns.groups=window.firewallReferenceGroups;
    return columns;
  };
  // Configured NSX order: category, then policy. Counts and "continued" span all pages.
  window.firewallReferenceGroups=(item,previous)=>{
    const order=item.nsx_order;if(!order)return [];
    const before=previous?.nsx_order,count=value=>value+' '+(value===1?'reference':'references');
    // The first row of every page repeats its headings; the server says whether they continue.
    const sameCategory=!!before&&before.category===order.category,samePolicy=sameCategory&&before.policy_key===order.policy_key;
    const heading=(level,title,details,continued)=>{const content=make('span');content.className='evidence-group-heading';content.append(make('strong',title));
      for(const detail of [...details,continued?'continued from the previous page':''].filter(Boolean))content.append(make('small',detail));return {level,content};};
    const headings=[];
    if(!sameCategory)headings.push(heading('category',order.category_known?order.category:'Category: '+order.category,[count(order.category_count)],!before&&order.category_continued));
    if(!samePolicy)headings.push(heading('policy','Policy: '+(order.policy||'Not recorded'),[order.policy_sequence!=null?'Policy sequence '+order.policy_sequence:'Order not recorded',count(order.policy_count)],!before&&order.policy_continued));
    return headings;
  };
  // Both direct inventory selection and related-object navigation use this renderer.
  window.objectReferenceTables=(body,row)=>{
    if(!['group','custom_service'].includes(row?.kind)||!row.path||!window.reportData||!document.querySelector('[data-server-table]'))return;
    const dialog=body.closest('dialog'),generation={};body.evidenceGeneration=generation;
    const current=()=>body.evidenceGeneration===generation&&dialog?.open;
    const load=(section,page)=>window.reportData(null,{op:'object-references',path:row.path,section,page});
    const inspect=item=>window.openRelatedEvidence(body,{path:item.path},item.name||item.path);
    const firewall=window.evidenceTable({title:'Firewall references',wide:true,current,load:page=>load('firewall',page),
      columns:window.firewallReferenceColumns(body,inspect)});
    const objects=window.evidenceTable({title:'Other referencing objects',current,load:page=>load('objects',page),
      columns:[{label:'Object',cell:item=>window.evidenceObject(body,item,item.navigable===false?null:{path:item.path})}]});
    body.querySelectorAll('[data-evidence-section="relationships"]').forEach(node=>node.remove());
    const note=make('p','Saved configuration references only. Collection coverage applies; references do not establish effective policy or observed traffic.');note.className='evidence-note';note.dataset.evidenceSection='relationships';
    // Saved renderers can restore References just before opening the dialog.
    const deferred=table=>({...table,show:()=>queueMicrotask(table.show)});
    body.append(note,window.evidenceCategories([{...deferred(firewall),label:'Firewall rules',exportSection:'firewall'},{...deferred(objects),label:'Other objects',exportSection:'objects'}],{view:'inventory',path:row.path}));
  };
  window.objectMembershipTables=(body,row)=>{
    if(row?.kind!=='group'||!row.path||!window.reportData||!document.querySelector('[data-server-table]'))return;
    const generation=body.evidenceGeneration,dialog=body.closest('dialog');
    const current=()=>body.evidenceGeneration===generation&&dialog?.open;
    const source=window.membershipSource(body,{kind:'group',path:row.path});
    const columns=[{label:'Member',cell:item=>window.evidenceObject(body,{...item,path:item.vm_path||item.path},item.vm_path?{path:item.vm_path,view:'vms'}:null)},
      {label:'Identity',cell:item=>item.external_id||item.id||item.identity}];
    const categoriesList=[['virtual-machines','VMs',row.network_membership_version===1?'Direct VM members':'Resolved VM members'],
      ...(row.network_membership_version===1?[['network-virtual-machines','Attached VMs','VMs through member ports']]:[]),
      ['ip-addresses','IP addresses','IP members'],['logical-ports','Ports','Resolved port members'],['logical-switches','Segments','Resolved segment members']];
    // Antrea/Kubernetes groups resolve to pods; lead with them and keep the other lists for completeness.
    if(row.container_membership)categoriesList.unshift(['pods','Pods','Pod members']);
    const podColumns=[{label:'Pod',cell:item=>window.evidenceObject(body,item,null)},
      {label:'Namespace',cell:item=>item.namespace_name||item.namespace||'Not recorded'},
      {label:'Cluster',cell:item=>{const value=make('code',item.cluster_name||item.container_cluster_id||item.cluster_id||'Not recorded');value.className='evidence-member-identity';return value;}}];
    const entries=categoriesList.map(([section,label,title])=>{
      const saved=page=>window.reportData(null,{op:'group-members',path:row.path,section,page});
      const attachedColumns=[{label:'VM / identity',cell:item=>{
        const object=columns[0].cell(item),identity=make('code',item.external_id||item.id||item.identity||'Not recorded');identity.className='evidence-member-identity';object.append(identity);return object;
      }},{label:'Network attachment',cell:window.networkAttachmentCell}];
      const table=window.evidenceTable({title,columns:section==='network-virtual-machines'?attachedColumns:section==='pods'?podColumns:columns,current,compactMembership:true,empty:section==='network-virtual-machines'?'No verified VM attachment links were saved.':section==='pods'?'NSX returned no pods. NSX lists Antrea pods only for groups used in firewall rules, so this does not show that the group is empty.':'NSX returned no members for this category.',load:page=>section==='virtual-machines'?source.load('',page,()=>saved(page)):saved(page)});
      if(section==='virtual-machines'){table.panel.prepend(source.panel);source.register(table);}
      return {...table,label,show:()=>queueMicrotask(table.show)};
    });
    if(row.container_membership){
      const callout=make('div');callout.className='evidence-callout';callout.dataset.evidenceSection='members';callout.setAttribute('role','note');
      callout.append(make('strong',row.container_membership==='antrea'?'Antrea group':'Kubernetes member criteria'),
        make('p','Members are Kubernetes pods. VM, IP, port and segment lists do not show whether this group is empty; the Pods list shows pods NSX reported during collection.'));
      body.append(callout);
    }
    const note=make('p',row.network_membership_version===1?'VMs: direct membership · Attached VMs: saved interface links.':'VMs: saved or current NSX · IPs, ports and segments: saved evidence only; not VM membership.');note.className='evidence-member-help';note.dataset.evidenceSection='members';
    const categories=window.evidenceCategories(entries);categories.dataset.evidenceSection='members';categories.querySelector('nav').setAttribute('aria-label','Member categories');
    body.append(note,categories);
  };
  // Existing group/service snapshots keep their evidence and links, but use the same table surface.
  window.referenceListTables=root=>{
    for(const details of root.querySelectorAll('details[data-evidence-section="relationships"]')){
      const list=details.querySelector(':scope > ul');if(!list)continue;
      const section=make('section'),title=details.querySelector(':scope > summary')?.textContent||'References',heading=make('h3',title),scroll=make('div'),table=make('table'),caption=make('caption',title),head=make('thead'),row=make('tr'),th=make('th','Referencing object'),rows=make('tbody');section.className='evidence-table-section';section.dataset.evidenceSection='relationships';scroll.className='evidence-table-scroll';scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',title+' table');table.className='evidence-table';th.scope='col';row.append(th);head.append(row);
      for(const item of [...list.children]){const row=make('tr'),cell=make('td');cell.append(...item.childNodes);cell.querySelectorAll('code').forEach(code=>code.classList.add('evidence-path'));row.append(cell);rows.append(row);}
      table.append(caption,head,rows);scroll.append(table);section.append(heading,...[...details.children].filter(child=>child.tagName!=='SUMMARY'&&child!==list),scroll);details.replaceWith(section);
    }
  };
})();
