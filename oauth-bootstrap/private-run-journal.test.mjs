import test from'node:test';import assert from'node:assert/strict';import{mkdtemp,rm,readFile,writeFile}from'node:fs/promises';import{join}from'node:path';import{tmpdir}from'node:os';import{createHash}from'node:crypto';import{createPrivateRunJournal,inspectPrivateRunJournal}from'./private-run-journal.mjs';import{runJournaledFatherJob}from'./journaled-father-job.mjs';
const hash=x=>createHash('sha256').update(x).digest('hex');
async function fixture(){const root=await mkdtemp(join(tmpdir(),'ZZ-journal-')),raw='ZZfixedconfig',env={FATHER_PRIVATE_JOURNAL_DIRECTORY:join(root,'ZZ-private'),GITHUB_RUN_ID:'999001',GITHUB_RUN_ATTEMPT:'1',FATHER_RUNNER_RELEASE_JSON:raw,FATHER_RUNNER_RELEASE_SHA256:hash(raw)};return{root,env};}
test('fsynced private journal survives close, excludes repeated invocation, refuses tamper',async()=>{const{root,env}=await fixture();try{const j=await createPrivateRunJournal(env);await Promise.all([j.append({stage:'pre_write',receipt:{blob:'a'.repeat(40),tree:null,commit:null,ref_update_attempted:false}}),j.append({stage:'execute_attempt',receipt:{execute_attempted:true}})]);await j.close();const r=await inspectPrivateRunJournal(env);assert.equal(r.events.length,3);assert.equal(r.retry_allowed,false);await assert.rejects(createPrivateRunJournal(env));const raw=await readFile(j.path,'utf8');await writeFile(j.path,raw.replace('execute_attempted":true','execute_attempted":false'));await assert.rejects(inspectPrivateRunJournal(env));}finally{await rm(root,{recursive:true,force:true});}});
test('journal rejects raw provider/token data and partial last line',async()=>{const{root,env}=await fixture();try{const j=await createPrivateRunJournal(env);await assert.rejects(j.append({stage:'readback',receipt:{access_token:'ZZsecret'}}));await assert.rejects(j.close());const raw=await readFile(j.path,'utf8');await writeFile(j.path,raw.slice(0,-1));await assert.rejects(inspectPrivateRunJournal(env));}finally{await rm(root,{recursive:true,force:true});}});
test('journaled wrapper rejects invalid config before execution',async()=>{const{root,env}=await fixture();try{await assert.rejects(runJournaledFatherJob(env,new Uint8Array([1]),new Uint8Array([2])));await assert.rejects(inspectPrivateRunJournal(env));await assert.rejects(runJournaledFatherJob(env,new Uint8Array([1]),new Uint8Array([2])));}finally{await rm(root,{recursive:true,force:true});}});

for(const receipt of [{}, {created_id:null}, {created_id:'union-999001'}, {created_id:'profile-999001',retry_allowed:false}]){
 test('local acknowledgment rejects a noncanonical private receipt',async()=>{
  const{root,env}=await fixture();
  try{
   const j=await createPrivateRunJournal(env);
   await assert.rejects(j.append({stage:'execute_acknowledged',receipt}));
   await assert.rejects(j.close());
   assert.equal((await inspectPrivateRunJournal(env)).events.length,1);
  }finally{await rm(root,{recursive:true,force:true});}
 });
}
