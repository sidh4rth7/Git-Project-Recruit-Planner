// Hosted adaptation of the Python scheduling kernel. All calendar writes here
// are explicitly simulated; no external API credentials are present.
export const DEMO_NOW = Date.parse('2026-12-14T09:00:00+05:30');
const FRIDAY = '2026-12-18';
const GRID = 15 * 60_000;
const clone = value => JSON.parse(JSON.stringify(value));
const overlap = (a,b) => a.start < b.end && b.start < a.end;
const contains = (a,b) => a.start <= b.start && b.end <= a.end;
const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
export const slot = hour => ({start:Date.parse(`${FRIDAY}T${String(hour).padStart(2,'0')}:00:00+05:30`),end:Date.parse(`${FRIDAY}T${String(hour+1).padStart(2,'0')}:00:00+05:30`)});
const empty = value => {if(!value)throw new Error('Required input is missing.');return value;};
export function seed() {
  return {schema:1,csrf:crypto.randomUUID(),clock:DEMO_NOW,configVersion:1,deadline:Date.parse('2026-12-18T18:00:00+05:30'),
    panels:[{id:'dev',name:'Dev',windows:[10,11,14].map(slot),qualified:true},{id:'maya',name:'Maya',windows:[10,11,14].map(slot),qualified:false},{id:'raj',name:'Raj',windows:[10,11,14].map(slot),qualified:false}],
    applications:'ABCDEF'.split('').map((id,i)=>({id,name:['Aarav','Bina','Charan','Diya','Esha','Farhan'][i],candidate:'candidate-'+id.toLowerCase(),
      round:i<3?2:1,attempt:id+(i<3?'-r2':'-r1'),generation:1,
      state:i<3?'ready':id==='D'?'hold':id==='E'?'awaiting_feedback':'rejected',attended:i>=3,
      waitingSince:Date.parse('2026-12-11T09:00:00+05:30'),epoch:0,
      windows:({A:[10,11],B:[10],C:[14],D:[10,11,14],E:[10,11,14],F:[10,11,14]})[id].map(slot),
      history:i<3?[{attempt:id+'-r1',round:1,state:'complete',outcome:'advance',attended:true}]:[],decisionId:null})),
    bookings:{},remote:{},operations:[],proposals:[],decisions:[],audit:[],busy:[],fault:null,lastCheck:null};
}
const eligible = app => ['ready','scheduled','reschedule_review'].includes(app.state);
const people = (app,choice) => [app.candidate,choice.panel];
function collides(app,choice,other,existing) {
  return (app.candidate===other.candidate || choice.panel===existing.panel) && overlap(choice,existing);
}
function options(state,app, {panels=state.panels,ignorePending=false}={}) {
  const failed={};
  const fail=key=>failed[key]=(failed[key]||0)+1;
  if(!ignorePending && state.operations.some(op=>op.application===app.id&&['pending','uncertain'].includes(op.state)))return {choices:[],failed:{operation_uncertain:1}};
  if(app.windows===null)return {choices:[],failed:{candidate_availability_unknown:1}};
  if(state.clock>=state.deadline)return {choices:[],failed:{deadline_passed:1}};
  const qualified=panels.filter(p=>app.round===1||p.qualified);
  if(!qualified.length)return {choices:[],failed:{no_qualified_interviewer:1}};
  const choices=[];
  for(const window of app.windows) {
    for(let start=Math.ceil(Math.max(window.start,state.clock)/GRID)*GRID;start+60*60_000<=Math.min(window.end,state.deadline);start+=GRID) {
      const interval={start,end:start+60*60_000};
      // The configured five-day employer hours are 09:00–18:00 IST.
      const local=new Date(start+330*60_000),endLocal=new Date(interval.end+330*60_000);
      if(local.getUTCDay()===0||local.getUTCDay()===6||local.getUTCHours()<9||endLocal.getUTCHours()>18||local.toISOString().slice(0,10)!==endLocal.toISOString().slice(0,10)) {fail('outside_employer_hours');continue;}
      for(const panel of qualified) {
        if(panel.windows===null){fail('interviewer_availability_unknown');continue;}
        if(!panel.windows.some(w=>contains(w,interval))){fail('interviewer_unavailable');continue;}
        const choice={panel:panel.id,...interval};
        if(state.busy.some(b=>people(app,choice).includes(b.person)&&overlap(b,choice))){fail('calendar_conflict');continue;}
        const fixed=Object.values(state.bookings).filter(b=>b.application!==app.id&&b.status!=='cancelled'&&!state.applications.some(a=>a.id===b.application&&eligible(a)));
        if(fixed.some(b=>b.people.some(p=>people(app,choice).includes(p))&&overlap(b,choice))){fail('existing_booking_conflict');continue;}
        choices.push(choice);
      }
    }
  }
  const unique=[...new Map(choices.map(c=>[`${c.start}:${c.panel}`,c])).values()];
  if(!unique.length&&!Object.keys(failed).length)fail('insufficient_duration_or_candidate_window');
  return {choices:unique.sort((a,b)=>a.start-b.start||a.panel.localeCompare(b.panel)),failed};
}
export function objective(state, assignments) {
  const apps=state.applications.filter(eligible).sort((a,b)=>a.waitingSince-b.waitingSince||a.id.localeCompare(b.id));
  let moved=0,swapped=0;
  for(const app of apps){const old=state.bookings[app.attempt],c=assignments[app.id];if(old&&old.status!=='cancelled'){if(!c||c.start!==old.start||c.end!==old.end)moved++;if(c&&c.panel!==old.panel)swapped++;}}
  return [-Object.keys(assignments).length,moved,swapped,...apps.map(a=>assignments[a.id]?0:1),...apps.flatMap(a=>assignments[a.id]?[assignments[a.id].start,assignments[a.id].panel]:[Number.MAX_SAFE_INTEGER,'~'])];
}
const less=(a,b)=>{for(let i=0;i<a.length;i++){if(a[i]!==b[i])return a[i]<b[i];}return false;};
export function firstFit(state) {
  const assignments={},apps=state.applications.filter(eligible).sort((a,b)=>a.waitingSince-b.waitingSince||a.id.localeCompare(b.id));
  for(const app of apps){const choice=options(state,app).choices.find(c=>!apps.some(other=>assignments[other.id]&&collides(app,c,other,assignments[other.id])));if(choice)assignments[app.id]=choice;}
  return assignments;
}
function recovery(state,app,assignments){
  if(!app.windows)return [];
  const apps=Object.fromEntries(state.applications.map(a=>[a.id,a]));
  const candidates=[];
  for(const panel of state.panels){
    if(panel.windows===null)continue;
    const qualified=app.round===1||panel.qualified;
    const panels=clone(state.panels),edited=panels.find(p=>p.id===panel.id);
    if(qualified)edited.windows=[...edited.windows,...app.windows];else edited.qualified=true;
    for(const choice of options(state,app,{panels}).choices.filter(c=>c.panel===panel.id)){
      if(qualified&&panel.windows.some(w=>contains(w,choice)))continue;
      if(Object.entries(assignments).some(([id,c])=>collides(app,choice,apps[id],c)))continue;
      const old=state.bookings[app.attempt];
      candidates.push({type:qualified?'restore_interval':'confirm_qualification',panel:panel.id,...choice,preservesTime:!!old&&old.start===choice.start&&old.end===choice.end,changes:1,gain:1});
    }
  }
  return candidates.sort((a,b)=>Number(b.preservesTime)-Number(a.preservesTime)||Number(a.type!=='restore_interval')-Number(b.type!=='restore_interval')||a.start-b.start||a.panel.localeCompare(b.panel)).slice(0,3);
}
export function solve(state,budget=100_000){
  if(!Number.isInteger(budget)||budget<1)throw new Error('Search budget must be a positive integer.');
  const apps=state.applications.filter(eligible),byId=Object.fromEntries(apps.map(a=>[a.id,a])),all=Object.fromEntries(apps.map(a=>[a.id,options(state,a)]));
  const ordered=[...apps].sort((a,b)=>all[a.id].choices.length-all[b.id].choices.length||a.waitingSince-b.waitingSince||a.id.localeCompare(b.id));
  let best=firstFit(state),score=objective(state,best),nodes=0,exhausted=false;
  const selected={};
  function visit(index){
    if(nodes>=budget){exhausted=true;return;}nodes++;
    if(Object.keys(selected).length+ordered.length-index<Object.keys(best).length)return;
    if(index===ordered.length){const next=objective(state,selected);if(less(next,score)){best=clone(selected);score=next;}return;}
    const app=ordered[index],old=state.bookings[app.attempt];
    const choices=[...all[app.id].choices].sort((a,b)=>Number(!!old&&a.start!==old.start)-Number(!!old&&b.start!==old.start)||Number(!!old&&a.panel!==old.panel)-Number(!!old&&b.panel!==old.panel)||a.start-b.start||a.panel.localeCompare(b.panel));
    for(const choice of choices){if(!Object.entries(selected).some(([id,c])=>collides(app,choice,byId[id],c))){selected[app.id]=choice;visit(index+1);delete selected[app.id];}}
    visit(index+1);
  }
  visit(0);
  const blocked={};
  for(const app of apps.filter(a=>!best[a.id])){
    const {choices,failed}=all[app.id];
    const reason=failed.operation_uncertain?'operation_uncertain':failed.candidate_availability_unknown?'candidate_availability_unknown':failed.interviewer_availability_unknown?'interviewer_availability_unknown':failed.deadline_passed?'deadline_passed':choices.length?'capacity_conflict':'no_feasible_interval';
    const nextAction=reason==='operation_uncertain'?'Reconcile the uncertain operation before planning again.':reason==='candidate_availability_unknown'?'Request explicit candidate windows and timezone.':reason==='interviewer_availability_unknown'?'Restore calendar access and refresh availability.':reason==='deadline_passed'?'The recruiter must explicitly extend the planning horizon.':'Review the checked recovery options or request a new overlapping window.';
    blocked[app.id]={application:app.id,name:app.name,round:app.round,reason,failed,nextAction,waitingDays:Math.max(0,Math.floor((state.clock-app.waitingSince)/86_400_000)),alternatives:recovery(state,app,best)};
  }
  return {assignments:best,blocked,scheduled:Object.keys(best).length,eligible:apps.length,optimal:!exhausted,nodes,moved:score[1],panelSwaps:score[2]};
}
function fingerprint(state){return JSON.stringify({configVersion:state.configVersion,panels:state.panels,busy:state.busy,deadline:state.deadline,apps:state.applications.map(a=>({id:a.id,attempt:a.attempt,epoch:a.epoch,windows:a.windows}))});}
function log(state,action,entity,details={}){state.audit.unshift({id:crypto.randomUUID(),at:Date.now(),action,entity,details});state.audit=state.audit.slice(0,200);}
function proposal(state,id){return empty(state.proposals.find(p=>p.id===id));}
function verify(state,p,version,realNow){
  if(p.version!==version)throw new Error('The version does not match the reviewed preview.');
  if(p.expiresAt<=realNow)throw new Error('This proposal expired. Build and approve a fresh preview.');
  if(p.fingerprint!==fingerprint(state))throw new Error('Inputs changed. Build and approve a fresh preview.');
}
const eventIdentity = attempt => 'recruit-'+attempt.toLowerCase().replace(/[^a-z0-9]/g,'');
function reserveConflict(state,app,choice){
  for(const booking of Object.values(state.bookings)){
    if(booking.id===app.attempt||booking.status==='cancelled')continue;
    if(booking.people.some(p=>people(app,choice).includes(p))&&overlap(booking,choice))return true;
  }
  for(const op of state.operations.filter(o=>['pending','uncertain'].includes(o.state)&&o.attempt!==app.attempt)){
    if(op.people.some(p=>people(app,choice).includes(p))&&overlap(op.target,choice))return true;
    if(op.before&&op.before.people.some(p=>people(app,choice).includes(p))&&overlap(op.before,choice))return true;
  }
  return false;
}
function finalize(state,op){
  const event=state.remote[op.eventId],app=state.applications.find(a=>a.id===op.application);
  if(op.action==='cancel'){
    if(event&&event.status!=='cancelled')throw new Error('Cancellation is not confirmed remotely.');
    if(state.bookings[op.attempt])state.bookings[op.attempt].status='cancelled';
    op.state='succeeded';op.receipt={eventId:op.eventId,status:'cancelled',verifiedAt:Date.now()};return;
  }
  if(!event||event.status==='cancelled'||event.attempt!==op.attempt||!same(event.choice,op.target))throw new Error('The observed event differs from the approved target. Review it before retrying.');
  const conflict=state.busy.some(b=>op.people.includes(b.person)&&overlap(b,op.target));
  const valid=app&&app.attempt===op.attempt&&eligible(app)&&app.epoch===op.epoch;
  const status=!valid||conflict?'review_required':'confirmed';
  state.bookings[op.attempt]={id:op.attempt,application:op.application,people:op.people,...op.target,status,eventId:op.eventId,etag:event.etag,changes:(op.before?.changes||0)+Number(op.action==='move'),reason:!valid?'human_decision_changed':conflict?'external_collision':null};
  if(valid)app.state='scheduled';
  op.state=status==='confirmed'?'succeeded':'review_required';op.receipt={eventId:op.eventId,etag:event.etag,status,verifiedAt:Date.now()};
}
export function perform(input,action,body={},actor='recruiter',realNow=Date.now()){
  const state=clone(input);
  if(action==='preview'){
    const result=solve(state),rows=[];
    for(const [id,choice]of Object.entries(result.assignments)){
      const app=state.applications.find(a=>a.id===id),before=state.bookings[app.attempt]||null;
      rows.push({application:id,name:app.name,attempt:app.attempt,round:app.round,...choice,before,
        action:!before?'book':before.status==='confirmed'&&before.start===choice.start&&before.end===choice.end&&before.panel===choice.panel?'keep':'move'});
    }
    for(const booking of Object.values(state.bookings)){
      const app=state.applications.find(a=>a.id===booking.application);
      if(app&&booking.status!=='cancelled'&&booking.status!=='completed'&&(['withdrawn','rejected'].includes(app.state)||app.attempt!==booking.id))rows.push({application:app.id,name:app.name,attempt:booking.id,round:app.round,panel:booking.panel,start:booking.start,end:booking.end,before:booking,action:'cancel'});
    }
    state.lastCheck=realNow;
    const p={...result,rows:rows.sort((a,b)=>a.start-b.start||a.application.localeCompare(b.application)),id:'plan-'+crypto.randomUUID().slice(0,8),version:(state.proposals[0]?.version||0)+1,configVersion:state.configVersion,fingerprint:fingerprint(state),createdAt:realNow,expiresAt:realNow+15*60_000,approvedBy:null,receipts:[]};
    state.proposals.unshift(p);state.proposals=state.proposals.slice(0,30);log(state,'preview_created',p.id,{version:p.version});return {state,message:'Preview ready. Review each change before approving.'};
  }
  if(action==='approve'){
    const p=proposal(state,body.id);verify(state,p,body.version,realNow);p.approvedBy=actor;p.approvedAt=realNow;log(state,'proposal_approved',p.id,{version:p.version,actor});return {state,message:'This exact proposal version is approved.'};
  }
  if(action==='apply'){
    const p=proposal(state,body.id);verify(state,p,body.version,realNow);if(p.approvedBy!==actor)throw new Error('Direct recruiter approval is required.');
    for(const row of p.rows){
      const old=state.operations.find(o=>o.proposal===p.id&&o.attempt===row.attempt);
      if(old)continue;
      if(!same(state.bookings[row.attempt]||null,row.before))throw new Error('A booking changed after this preview. Build a new version.');
      if(row.action==='cancel')continue;
      const app=state.applications.find(a=>a.id===row.application);
      if(!app||!eligible(app)||!options(state,app).choices.some(c=>same(c,{panel:row.panel,start:row.start,end:row.end})))throw new Error('An approved interview is no longer eligible or feasible.');
    }
    p.receipts=[];
    for(const row of p.rows){
      let op=state.operations.find(o=>o.proposal===p.id&&o.attempt===row.attempt);
      if(op&&op.state==='succeeded'){
        const booking=state.bookings[row.attempt];
        p.receipts.push({application:row.application,state:row.action==='cancel'||booking?.status==='confirmed'?'succeeded':'review_required',receipt:op.receipt,replayed:true});continue;
      }
      if(op&&['uncertain','pending','review_required'].includes(op.state)){p.receipts.push({application:row.application,state:op.state,error:'Reconcile outstanding operations or review a fresh preview.'});continue;}
      if(row.action==='keep'){p.receipts.push({application:row.application,state:'kept'});continue;}
      const app=state.applications.find(a=>a.id===row.application),target={panel:row.panel,start:row.start,end:row.end};
      if(row.action!=='cancel'&&reserveConflict(state,app,target)){p.receipts.push({application:row.application,state:'blocked',error:'Candidate or interviewer is reserved by another booking.'});continue;}
      const remoteId=eventIdentity(row.attempt),observed=state.remote[remoteId],expected=row.before?.observedRemote?.etag??row.before?.etag;
      if(observed&&observed.status!=='cancelled'&&expected!==observed.etag){p.receipts.push({application:row.application,state:'review_required',error:'Remote event version changed. Reconcile and build a new preview.'});continue;}
      op={id:op?.id||crypto.randomUUID(),proposal:p.id,application:row.application,attempt:row.attempt,epoch:app.epoch,action:row.action,target,eventId:remoteId,before:row.before,people:[app.candidate,row.panel],state:'pending'};
      const existing=state.operations.findIndex(o=>o.id===op.id);if(existing>=0)state.operations[existing]=op;else state.operations.push(op);
      const fault=state.fault?.application===app.id?state.fault.type:null;if(fault)state.fault=null;
      if(fault==='before_write'){op.state='failed';op.error='Simulated API unavailable before write.';p.receipts.push({application:app.id,state:'failed',error:op.error});continue;}
      if(row.action==='cancel')state.remote[remoteId]={...observed,status:'cancelled',etag:(observed?.etag||0)+1};
      else state.remote[remoteId]={id:remoteId,attempt:row.attempt,choice:target,status:'confirmed',etag:(observed?.etag||0)+1};
      if(fault==='timeout_after_write'){op.state='uncertain';op.error='Simulated timeout after the event was written. Reconcile before retrying.';p.receipts.push({application:app.id,state:'uncertain',error:op.error});continue;}
      if(fault==='external_collision')state.busy.push({id:crypto.randomUUID(),person:row.panel,start:row.start,end:row.end,label:'Simulated manual calendar conflict'});
      finalize(state,op);p.receipts.push({application:app.id,state:op.state,receipt:op.receipt});
    }
    log(state,'proposal_applied',p.id,{receipts:p.receipts.map(r=>({application:r.application,state:r.state}))});
    return {state,message:p.receipts.every(r=>['kept','succeeded'].includes(r.state))?'Approved plan applied. Every item has a confirmed receipt.':'The batch finished partially. Review the receipts and reconcile uncertain items.'};
  }
  if(action==='reconcile'){
    let recovered=0;
    for(const op of state.operations.filter(o=>['pending','uncertain'].includes(o.state))){const remote=state.remote[op.eventId];if(remote&&((op.action==='cancel'&&remote.status==='cancelled')||same(remote.choice,op.target))){finalize(state,op);recovered++;}else if(!remote){op.state='failed';op.error='No remote event exists. The approved operation may retry.';}else op.state='review_required';}
    for(const b of Object.values(state.bookings).filter(b=>!['completed','cancelled'].includes(b.status))){const remote=state.remote[b.eventId];if(!remote||remote.etag!==b.etag||!same(remote.choice,{panel:b.panel,start:b.start,end:b.end})){b.status='review_required';b.reason='remote_event_changed';b.observedRemote=remote||null;}}
    state.lastCheck=realNow;log(state,'events_reconciled','ai-engineer',{recovered});return {state,message:`Reconciliation finished. ${recovered} operation${recovered===1?'':'s'} recovered without duplicate events.`};
  }
  if(action==='disrupt'||action==='restore'||action==='qualify'){
    const dev=state.panels.find(p=>p.id==='dev');
    if(action==='disrupt')dev.windows=dev.windows.filter(w=>w.start!==slot(11).start);
    if(action==='restore'&&!dev.windows.some(w=>w.start===slot(11).start))dev.windows.push(slot(11));
    if(action==='qualify')state.panels.find(p=>p.id==='maya').qualified=true;
    state.configVersion++;log(state,'recruiter_constraint_change','ai-engineer',{action,version:state.configVersion});return {state,message:action==='disrupt'?'Dev’s Friday 11:00 availability was removed. Build a recovery plan.':action==='restore'?'Dev’s 11:00 interval was restored. Build and approve a fresh plan.':'Maya’s system-design qualification is confirmed by the recruiter. Build and approve a fresh plan.'};
  }
  if(action==='fault'){
    if(!['before_write','timeout_after_write','external_collision'].includes(body.type)||!state.applications.some(a=>a.id===body.application))throw new Error('Choose a valid simulated failure and application.');
    state.fault={type:body.type,application:body.application};log(state,'demo_fault_armed',body.application,{type:body.type});return {state,message:'Failure armed for the next applicable booking. This is a simulated API fault.'};
  }
  if(action==='clock'){
    state.clock=body.after?Date.parse('2026-12-18T18:00:00+05:30'):DEMO_NOW;
    state.configVersion++;log(state,'demo_clock_changed','clock');return {state,message:body.after?'Demo clock moved to Friday 18:00 IST. Attendance can now be recorded.':'Demo clock restored to Monday 09:00 IST.'};
  }
  if(action==='attendance'){
    const app=empty(state.applications.find(a=>a.id===body.application)),booking=state.bookings[app.attempt];
    if(app.state!=='scheduled'||booking?.status!=='confirmed')throw new Error('Attendance requires a confirmed scheduled interview.');
    if(!['attended','no_show','cancelled'].includes(body.outcome))throw new Error('Choose a valid attendance outcome.');
    if(body.outcome!=='cancelled'&&state.clock<booking.end)throw new Error('The interview has not ended. Use the demo clock control to move to Friday evening.');
    app.attended=body.outcome==='attended';app.state=app.attended?'awaiting_feedback':'reschedule_review';app.epoch++;
    booking.status=app.attended?'completed':'review_required';booking.reason=body.outcome;log(state,'attendance_recorded',app.id,{outcome:body.outcome});return {state,message:app.attended?'Attendance recorded. The hiring team must still enter feedback.':'The same round remains open for an explicitly approved reschedule.'};
  }
  if(action==='decision'){
    const app=empty(state.applications.find(a=>a.id===body.application)),outcome=body.outcome;
    if(!['advance','hold','resume','reject','withdraw'].includes(outcome))throw new Error('Choose a valid human decision.');
    const id=empty(body.decisionId);if(typeof id!=='string'||id.length>100)throw new Error('Decision ID must contain at most 100 characters.');
    const payload={id,application:app.id,attempt:body.attempt||app.attempt,outcome,corrects:body.corrects||null};
    const replay=state.decisions.find(d=>d.id===id);
    if(replay){if(!same(replay.payload,payload))throw new Error('This decision ID already exists with different content.');return {state,message:'Identical decision replayed. No transition was repeated.'};}
    if(payload.corrects){
      const old=state.decisions.find(d=>d.id===payload.corrects);
      if(!old||!same(old.payload.application,app.id)||old.payload.attempt!==payload.attempt||(!app.history.some(h=>h.attempt===payload.attempt&&h.decisionId===payload.corrects)&&app.decisionId!==payload.corrects))throw new Error('A correction must reference the latest decision for that attempt.');
      if(app.attempt!==payload.attempt){
        if(app.attended)throw new Error('A dependent interview already took place. Manual review is required.');
        const prior=empty(app.history.find(h=>h.attempt===payload.attempt));app.round=prior.round;app.attempt=prior.attempt;app.attended=prior.attended;app.history=app.history.filter(h=>h.attempt!==prior.attempt);
      }
    }else if(payload.attempt!==app.attempt)throw new Error('Decision attempt does not match the current round.');
    if(['withdrawn','rejected','complete'].includes(app.state)&&!payload.corrects)throw new Error('This application is closed. Append a correction to reverse a recorded decision.');
    if(['advance','hold','reject'].includes(outcome)&&!app.attended)throw new Error('Record attendance before entering interview feedback.');
    if(outcome==='resume'&&app.state!=='hold')throw new Error('Only an on-hold application can be resumed.');
    if(app.decisionId&&!payload.corrects&&!['resume','withdraw'].includes(outcome)&&state.decisions.find(d=>d.id===app.decisionId)?.payload.outcome!=='resume')throw new Error('Append a correction referencing the previous decision ID.');
    app.epoch++;app.decisionId=id;
    if(outcome==='advance'){
      if(app.round===2)app.state='complete';
      else {app.history.push({attempt:app.attempt,round:app.round,state:'complete',attended:true,outcome,decisionId:id});app.round=2;app.generation++;app.attempt=app.id+'-r2-g'+app.generation;app.state='ready';app.attended=false;app.waitingSince=state.clock;app.decisionId=null;}
    }else app.state=outcome==='hold'?'hold':outcome==='resume'?'awaiting_feedback':outcome==='reject'?'rejected':'withdrawn';
    if(['withdrawn','rejected'].includes(app.state))for(const b of Object.values(state.bookings).filter(b=>b.application===app.id&&b.status!=='completed'&&b.status!=='cancelled')){b.status='review_required';b.reason='application_closed';}
    state.decisions.push({id,payload,at:realNow,actor});log(state,'human_decision',app.id,{id,outcome,corrects:payload.corrects});return {state,message:outcome==='advance'&&app.state==='complete'?'Interviews complete. Final hiring remains a human decision.':'Human decision recorded. Any affected calendar change needs a new approved preview.'};
  }
  if(action==='reset')return {state:seed(),message:'Fictional demo reset. Your new workspace is saved to the server.'};
  throw new Error('Unknown workbench action.');
}
export function view(state){
  const planning=solve(state),counts={ready:0,scheduled:0,awaiting_feedback:0,hold:0,blocked:0,closed:0,complete:0};
  const applications=state.applications.map(app=>{
    const booking=state.bookings[app.attempt]||null;
    const category=['withdrawn','rejected'].includes(app.state)?'closed':app.state==='complete'?'complete':app.state==='hold'?'hold':app.state==='awaiting_feedback'?'awaiting_feedback':planning.blocked[app.id]||booking?.status==='review_required'?'blocked':app.state==='scheduled'?'scheduled':'ready';
    counts[category]++;return {...app,category,booking,blocker:planning.blocked[app.id]||null};
  });
  const latest=state.proposals[0]||null;
  return {clock:state.clock,configVersion:state.configVersion,csrf:state.csrf,panels:state.panels,applications,counts,planning,proposal:latest?{...latest,fingerprint:undefined}:null,
    proposals:state.proposals.slice(0,8).map(p=>({id:p.id,version:p.version,approvedBy:p.approvedBy,createdAt:p.createdAt,scheduled:p.scheduled})),
    operations:state.operations.map(o=>({id:o.id,application:o.application,state:o.state,action:o.action,error:o.error,receipt:o.receipt})),audit:state.audit.slice(0,40),decisions:state.decisions,fault:state.fault,lastCheck:state.lastCheck,
    baseline:Object.keys(firstFit({...state,bookings:{},operations:[],applications:state.applications.map(a=>({...a,state:a.id<='C'?'ready':a.state}))})).length,
    mode:'Hosted simulation',integrations:{google:false,ollama:false,mcp:false},eventCount:Object.values(state.remote).filter(e=>e.status!=='cancelled').length};
}
