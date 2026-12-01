"""Explicit project policies and a single bounded, owner-scoped analysis runner."""
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
import json
from threading import BoundedSemaphore, Event, Lock, Thread
import time
from urllib.parse import quote

from .authority import PreviewError
from .assistant_store import AssistantStore, ACTIVE, identifier, require, validate_policy
from .assistant_summaries import summarize, redact, answer_batches
from .assistant_graph import material_summary
from .assistant_retrieval import plan as retrieval_plan, retrieve
from .assistant_conversations import build_history
from .assistant_transport import call_source

@dataclass
class Job:
    sid: str
    project: str
    owner: str
    cancelled: Event = field(default_factory=Event)
    thread: object = None
    stop_code: str = 'ASSISTANT_CANCELLED'
    private: tuple = ()
    configuration_revision: int = 0
    task_id: str = 'analysis'


class AssistantRuntime:
    def __init__(self, library, connection_id):
        self.store=AssistantStore(library,connection_id)
        from .assistant_models import AssistantModels
        self.models=AssistantModels(library,connection_id)
        self.model_slots=BoundedSemaphore(2)
        self.lock=Lock();self.jobs={}

    def close(self):
        with self.lock:
            jobs=list(self.jobs.values())
            for job in jobs:job.cancelled.set()
        for job in jobs:
            if job.thread:job.thread.join(timeout=21)

    def cancel_session(self,sid):
        with self.lock:
            for job in self.jobs.values():
                if job.sid==sid:job.cancelled.set()

    def start(self,row,body,policy,service,prepare,authorize,source_call):
        project,owner=row['project'],row['owner']
        with self.lock:
            try:
                previous=self.store.by_request(project,owner,body['requestId'])
                from .assistant_store import digest
                require(previous['fingerprint']==digest(body),'ASSISTANT_REQUEST_CONFLICT',409)
                return self.store.public(previous)
            except PreviewError as error:
                if error.status!=404:raise
            require(len(self.jobs)<2 and not any(j.project==project and j.owner==owner for j in self.jobs.values()),'ASSISTANT_BUSY',429)
            require(sum(j.project==project and j.task_id==service.get('taskId','analysis') for j in self.jobs.values())<service.get('settings',{}).get('concurrency',2),'ASSISTANT_BUSY',429)
            record,created=self.store.begin(project,owner,body,policy['revision'],service['serviceRevision'])
            if not created:return self.store.public(record)
            job=Job(row['sid'],project,owner,private=tuple(row.get('private',(project,))),
                configuration_revision=service.get('configurationRevision',0),task_id=service.get('taskId','analysis'));self.jobs[record['id']]=job
            thread=Thread(target=self._run,args=(record,job,body,policy,service,prepare,authorize,source_call),daemon=True)
            job.thread=thread;thread.start()
        return self.store.public(record)

    def _run(self,record,job,body,policy,service,prepare,authorize,source_call):
        if body.get('protocol')=='ontovis-engineering-tasks-v1':
            from .assistant_tasks import run
            return run(self,record,job,body,policy,service,prepare,authorize,source_call)
        run_id=record['id'];deadline=time.monotonic()+policy['policy']['seconds'];progress=[];summaries=[]
        def guard(force=False):
            require(not job.cancelled.is_set(),job.stop_code,409)
            require(time.monotonic()<deadline,'ASSISTANT_TIMEOUT',504)
            current=self.store.policy(job.project)['policy']
            require(current['enabled']
                and current['parallel']>=policy['policy']['parallel'] and current['seconds']>=policy['policy']['seconds']
                and set(policy['policy']['allowedKinds'])<=set(current['allowedKinds']), 'ASSISTANT_POLICY_CHANGED',409)
            require(self.store.run(job.project,job.owner,run_id)['state']!='cancel_requested','ASSISTANT_CANCELLED',409)
            authorize(force)
        try:
            guard(True)
            fixed,reader=prepare(guard)
            require(all(ref['sourceKind'] in policy['policy']['allowedKinds'] for ref,_ in fixed),'ASSISTANT_TOOL_NOT_ALLOWED',403)
            plans = retrieval_plan(fixed, body['question'],service.get('settings',{}).get('tools'))
            def one(index,item):
                ref,descriptor=item;guard()
                try:
                    material=retrieve(reader,ref['sourceKind'],descriptor,plans[index],job.private)
                    guard()
                    return {'key':f'E{index+1}','kind':ref['sourceKind'],**material,'evidenceRefId':ref['evidenceRefId'],
                        'sourceRevision':ref['sourceRevision'],'availability':'available'}
                except PreviewError as error:
                    if error.status in (401,403) or error.code.startswith('ASSISTANT_'):raise
                    return {'key':f'E{index+1}','kind':ref['sourceKind'],'evidenceRefId':ref['evidenceRefId'],
                        'sourceRevision':ref['sourceRevision'],'availability':'unavailable','reason':error.code}
            with ThreadPoolExecutor(max_workers=policy['policy']['parallel'],thread_name_prefix='ontovis-evidence') as pool:
                futures=[pool.submit(one,i,item) for i,item in enumerate(fixed)]
                try:
                    for future in as_completed(futures,timeout=max(0.1,deadline-time.monotonic())):
                        item=future.result();summaries.append(item);progress.append({'key':item['key'],'state':item['availability']})
                        guard();self.store.update(run_id,'reading',progress=progress,sources=sorted(summaries,key=lambda r:r['key']))
                finally:
                    for future in futures:future.cancel()
            guard(True);summaries.sort(key=lambda r:int(r['key'][1:]))
            available=[r for r in summaries if r['availability']=='available']
            require(bool(available),'ASSISTANT_NO_EVIDENCE',409)
            records=[]
            if record.get('conversation_id'):
                _,records=self.store.conversation(job.project,job.owner,record['conversation_id'],record['turn_no'])
            self.store.update(run_id,'model',sources=summaries)
            usage={};calls=0;included=0;skipped=[]
            def respond(evidence,aliases):
                nonlocal calls,included,skipped
                from uuid import uuid4
                guard(True)
                batch=[{**r,'key':aliases[r['key']]} for r in available if r['key'] in aliases]
                history,excluded=build_history(records,batch,service['serviceRevision'],job.private)
                if not calls or len(history)>included:
                    included=len(history);skipped=excluded
                value=source_call({'operationId':str(uuid4()) if calls else run_id,'expectedServiceRevision':service['serviceRevision'],
                    'expectedAccessRevision':service['accessRevision'],'question':redact(body['question'],job.private),
                    'evidence':evidence,'history':history},job.cancelled,deadline)
                guard(True)
                require(value.get('serviceRevision')==service['serviceRevision'] and value.get('purpose')=='ontovis_analysis'
                        and value.get('modelCalls')==1 and value.get('engineeringConfirmation') is False,'ASSISTANT_OUTPUT_INVALID',502)
                calls+=1
                for key,count in value.get('usage',{}).items():
                    if key in ('prompt_tokens','completion_tokens','total_tokens') and type(count) is int and 0<=count<=50000:
                        usage[key]=usage.get(key,0)+count
                return value.get('answer')
            answer=answer_batches(available,respond)
            guard(True);self.store.update(run_id,'validating')
            result={'answer':answer,'usage':usage,'modelCalls':calls,'engineeringConfirmation':False,'partial':len(available)!=len(summaries),
                'model':{k:service.get(k) for k in ('taskId','execution','provider','modelId')},
                'context':dict(includedTurns=included,skippedTurns=skipped)}
            guard(True)
            self.store.update(run_id,'partial' if result['partial'] else 'complete',result=result)
        except (PreviewError,FutureTimeout) as error:
            code=job.stop_code if job.cancelled.is_set() else error.code if isinstance(error,PreviewError) else 'ASSISTANT_TIMEOUT'
            state='cancelled' if code=='ASSISTANT_CANCELLED' else 'changed' if code in (
                'ACCESS_CHANGED','SESSION_CHANGED','SESSION_EXPIRED','FORBIDDEN','ASSISTANT_POLICY_CHANGED','ASSISTANT_CONFIGURATION_CHANGED','LLM_CONFIGURATION_CHANGED') else 'failed'
            self.store.update(run_id,state,error=code)
        except Exception:
            self.store.update(run_id,'failed',error='ASSISTANT_INTERNAL_ERROR')
        finally:
            with self.lock:self.jobs.pop(run_id,None)


def request(sessions,sid,path,payload):
    action=path.removeprefix('/api/workbench/assistant/')
    require(action in ('policy','preview','history','publish','rollback','summary','start','status','cancel','graph','conversations','conversation',
                       'work-order-preview','work-order-apply','model-config','model-config-save','model-catalogue','task-start','task-prepare','task-ack','task-page','task-source','task-source-preview','task-source-content'))
    row=sessions.current(sid,authenticated=True,touch=action not in ('policy','status'))
    require(payload.get('expectedSessionRevision')==row.revision,'SESSION_CHANGED',409)
    project=sessions._ref(payload.get('projectRef'));actor=identifier(row.subject_id)
    body={k:v for k,v in payload.items() if k not in ('projectRef','expectedSessionRevision')}
    try:access=sessions._access(sid,row,project)
    except PreviewError:
        if sessions.assistant is not None:sessions.assistant.cancel_session(sid)
        raise
    if sessions.assistant is None:
        with sessions.registry.lock:
            if sessions.assistant is None:sessions.assistant=AssistantRuntime(sessions.shared.library,sessions.connection_id)
    runtime=sessions.assistant
    prefix='/api/v1/projects/'+quote(project,safe='')+'/ontovis-assistant'
    lease=[0.0];lease_lock=Lock()
    def authorize(force=False):
        sessions.guard(sid,row)
        if not force and time.monotonic()-lease[0]<5:return
        with lease_lock:
            if not force and time.monotonic()-lease[0]<5:return
            current=sessions._access(sid,row,project)
            require(current['accessRevision']==access['accessRevision'],'ACCESS_CHANGED',409)
            sessions.guard(sid,row);lease[0]=time.monotonic()
    def source_service(configuration=None):
        value=row.authority.request('POST',prefix+'/profile',configuration) if configuration else row.authority.request('GET',prefix+'/service')
        authorize()
        require(value.get('serviceRef')=='ontobase-qwen-ontovis-v1' and value.get('purpose')=='ontovis_analysis'
            and type(value.get('serviceRevision')) is str and len(value['serviceRevision'])==64
            and value.get('accessRevision')==access['accessRevision'],'ASSISTANT_SERVICE_UNAVAILABLE',502)
        return value
    def inherited_service(configuration=None):
        try:return source_service(configuration)
        except PreviewError as error:
            if error.status in (401,403):raise
            return {'enabled':False,'canRun':False,'reason':error.code}
    def service(task_id='analysis'):
        value=runtime.models.profile(project,task_id,inherited_service)
        permitted=access.get('role')=='admin'
        return {**value,'accessRevision':access['accessRevision'],'canRun':value['canRun'] and permitted,
            'reason':'ASSISTANT_RUN_FORBIDDEN' if value['enabled'] and not permitted else value['reason']}
    def services():
        from .llm_providers import TASKS
        return {task:service(task) for task in TASKS}
    def reply(value):
        sessions.guard(sid,row)
        return {**value,'projectRef':payload['projectRef'],'sessionRevision':row.revision,'accessRevision':access['accessRevision']}
    if action=='model-config':
        require(not body)
        connections=[];connection_error=None
        if access.get('role')=='admin':
            try:
                catalog=row.authority.request('GET',prefix+'/connections');authorize(True)
                require(catalog.get('accessRevision')==access['accessRevision'],'ACCESS_CHANGED',409)
                connections=catalog['items']
            except PreviewError as error:
                if error.status in (401,403):raise
                connection_error=error.code
        default_service=inherited_service()
        return reply({**runtime.models.public(runtime.models.read(project)),'connections':connections,'connectionError':connection_error,
            'defaultService':default_service,'protocol':default_service.get('protocol'),
            'services':services(),'canManage':access.get('role')=='admin'})
    if action in ('policy','history','preview'):
        mode=body.get('mode')
        require(set(body)==({'policy'} if action=='preview' else set()) or
                action=='policy' and {'mode'}<=set(body)<={'mode','analysisSessionId'} and mode in ('workbench','cockpit_query'))
        if 'analysisSessionId' in body:
            identifier(body['analysisSessionId'])
        current=runtime.store.policy(project)
        if action=='preview':current={**current,'policy':validate_policy(body['policy'])}
        try:available=service()
        except PreviewError as error:
            if error.status in (401,403):raise
            available={'enabled':False,'canRun':False,'reason':error.code}
        return reply({**current,'service':available,'services':services(),'canManage':access.get('role')=='admin',
            **({'items':runtime.store.history(project)} if action=='history' else {}),
            **({'recentPrompts':runtime.store.recent_prompts(project,actor,mode,body.get('analysisSessionId'))} if mode else {})})
    require(access.get('role')=='admin','ASSISTANT_RUN_FORBIDDEN',403)
    if action=='model-config-save':
        require(body.get('expectedAccessRevision')==access['accessRevision'],'ACCESS_CHANGED',409)
        def validate_source(configuration,expected_version):
            selected=source_service(configuration)
            require(configuration['connectionId'] is None or selected.get('connectionVersion')==expected_version,'LLM_CONFIGURATION_CHANGED',409)
        value=runtime.models.save(project,actor,body,lambda:authorize(True),validate_source)
        with runtime.lock:
            for job in runtime.jobs.values():
                if job.project==project and job.configuration_revision<value['revision']:
                    job.stop_code='ASSISTANT_CONFIGURATION_CHANGED';job.cancelled.set()
        return reply(value)
    if action=='model-catalogue':
        require(set(body)=={'connectionId','expectedConnectionVersion','expectedRevision','expectedAccessRevision'})
        require(type(body['expectedRevision']) is int and 0<=body['expectedRevision']<2**53)
        require(body['expectedAccessRevision']==access['accessRevision'],'ACCESS_CHANGED',409)
        require(body['expectedRevision']==runtime.models.read(project)['revision'],'LLM_CONFIGURATION_CHANGED',409)
        identifier(body['connectionId']);require(type(body['expectedConnectionVersion']) is int and body['expectedConnectionVersion']>=1)
        authorize(True);require(runtime.model_slots.acquire(blocking=False),'ASSISTANT_BUSY',429)
        try:value=row.authority.request('POST',prefix+'/models',{k:body[k] for k in ('connectionId','expectedConnectionVersion')})
        finally:runtime.model_slots.release()
        authorize(True);require(body['expectedRevision']==runtime.models.read(project)['revision'],'LLM_CONFIGURATION_CHANGED',409)
        return reply(value)
    if action in ('publish','rollback'):
        require(set(body)=={'requestId','expectedRevision','expectedAccessRevision','expectedServiceRevision',
                              'restoreRevision' if action=='rollback' else 'policy'})
        previous=runtime.store.policy(project)['policy']
        enabled=body.get('policy',{}).get('enabled',True)
        try:selected=service()
        except PreviewError as error:
            if enabled or error.status not in (502,503,504):raise
            selected={'serviceRevision':None}
        require(body['expectedAccessRevision']==access['accessRevision'] and
            body['expectedServiceRevision']==selected['serviceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
        result=runtime.store.publish(project,actor,body,lambda:authorize(True))
        current=result['policy']
        if not current['enabled'] or not set(previous['allowedKinds'])<=set(current['allowedKinds']) or any(current[k]<previous[k] for k in ('parallel','seconds')):
            with runtime.lock:
                for job in runtime.jobs.values():
                    if job.project==project:job.stop_code='ASSISTANT_POLICY_CHANGED';job.cancelled.set()
        return reply(result)
    def prepare(guard,input_body=None):
        selected_body=input_body if input_body is not None else body
        require(sessions.analysis_store_id is not None,'ANALYSIS_NOT_ENABLED',503)
        require(sessions.analysis_slots.acquire(timeout=5),'ANALYSIS_BUSY',503)
        store=None
        try:
            from .analysis_drafts import AnalysisDrafts
            from .analysis_evidence import AnalysisEvidence
            store=AnalysisDrafts(sessions.analysis_database_url,sessions.connection_id,project)
            require(store.store_id==sessions.analysis_store_id,'ANALYSIS_STORE_SCOPE_MISMATCH',409)
            if selected_body.get('protocol')=='ontovis-engineering-tasks-v1' and selected_body['expectedAnalysisRevision']==0:
                require(not selected_body['evidenceRefIds'])
                fixed=[]
            else:
                detail=store.detail(actor,selected_body['analysisSessionId'],lambda:guard(),revision=selected_body['expectedAnalysisRevision'])
                require(detail.get('lifecycle')=='active','ANALYSIS_TRASHED',409)
                evidence=AnalysisEvidence(store)
                fixed=[evidence.descriptor(actor,{'analysisSessionId':selected_body['analysisSessionId'],'evidenceRefId':e},lambda:guard()) for e in selected_body['evidenceRefIds']]
        finally:
            if store:store.close()
            sessions.analysis_slots.release()
        return fixed,project_reader(guard)
    def project_reader(guard):
        from .analysis_source_reader import AnalysisSourceReader
        from .scene_engineering import SceneEngineeringReader
        from .work_orders import WorkOrders
        workspace=sessions.registry.lookup(project);require(workspace is not None,'NOT_FOUND_OR_FORBIDDEN',404)
        local=sessions._workspace(workspace)
        orders=WorkOrders(local.library,project)
        engineering=SceneEngineeringReader(row.authority,sessions.connection_id,project,guard)
        scene_listing=None
        adopted_models=None
        equipment_configurations=None
        if local.scenes is not None and local.scenes.project_code==project:
            def scene_listing(query):
                return local.scenes.listing(actor,guard,access_revision=access['accessRevision'],q=query,limit=6)
            def adopted_models(query, **options):
                from .assistant_project_models import catalogue
                return catalogue(engineering,local.equipment_store(),local.scenes,sessions.shared.project_models,
                                 actor,guard,access['accessRevision'],query,**options)
            def equipment_configurations(query):
                from .assistant_project_models import device_catalogue
                return device_catalogue(engineering,local.equipment_store(),guard,query,models=sessions.shared.project_models)
        def simulation_target(dataset):
            from .simulation_targets import resolve_targets
            return resolve_targets(sessions.simulation_targets_path,engineering,[dataset]).get(dataset['datasetId'])
        return AnalysisSourceReader(engineering,sessions.shared.project_models,orders,guard,actor,
            scene_library=local.library,scene_listing=scene_listing,adopted_model_listing=adopted_models,
            equipment_configuration_listing=equipment_configurations,simulation_target_lookup=simulation_target)
    if action in ('task-start','task-prepare','task-ack','task-page','task-source','task-source-preview','task-source-content'):
        from .assistant_task_api import handle
        return reply(handle(action,body,sessions,row,sid,project,actor,access,runtime,service,prepare,project_reader,authorize,prefix))
    if action in ('summary','start','graph'):
        common={'analysisSessionId','expectedAnalysisRevision','evidenceRefIds'}
        start=common|{'requestId','question','expectedPolicyRevision','expectedAccessRevision','expectedServiceRevision'}
        allowed=(start,start|{'conversationId','expectedConversationVersion','parentRunId'})
        require(set(body) in ((common, common|{'question'},common|{'taskId'},common|{'question','taskId'}) if action == 'summary' else (common,) if action == 'graph' else (*allowed,*(fields|{'taskId'} for fields in allowed))))
        identifier(body['analysisSessionId']);require(type(body['expectedAnalysisRevision']) is int and 1<=body['expectedAnalysisRevision']<=1000)
        ids=body['evidenceRefIds'];require(type(ids) is list and ids and all(type(e) is str for e in ids) and len(set(ids))==len(ids))
        for e in ids:identifier(e)
        policy=runtime.store.policy(project)
        if action=='graph':
            require(len(ids)==1)
            fixed,reader=prepare(authorize);ref,descriptor=fixed[0]
            require(ref['sourceKind']=='object','ASSISTANT_TOOL_NOT_ALLOWED',403)
            from .assistant_graph import read_graph
            value=read_graph(reader,descriptor);authorize(True)
            return reply({'graph':value,'evidenceRefId':ref['evidenceRefId'],'modelCalls':0})
        if action=='summary':
            require(type(body.get('question','')) is str and len(body.get('question',''))<=1000)
            fixed,reader=prepare(authorize)
            task_id=body.get('taskId','analysis');require(type(task_id) is str and task_id in runtime.models.public(runtime.models.read(project))['defaults'],'LLM_TASK_INVALID');settings=runtime.models.settings(runtime.models.read(project)['config'],task_id)
            policy={'policy':{**policy['policy'],
                'parallel':min(policy['policy']['parallel'],settings['readParallel'])},'revision':policy['revision']}
            plans=retrieval_plan(fixed,body.get('question',''),settings['tools'])
            def preview(item):
                i,(ref,descriptor)=item
                require(ref['sourceKind'] in policy['policy']['allowedKinds'],'ASSISTANT_TOOL_NOT_ALLOWED',403)
                return {'key':f'E{i+1}','kind':ref['sourceKind'],'evidenceRefId':ref['evidenceRefId'],
                    **retrieve(reader,ref['sourceKind'],descriptor,plans[i],(project,access.get('projectName')))}
            with ThreadPoolExecutor(max_workers=policy['policy']['parallel'],thread_name_prefix='ontovis-summary') as pool:
                result=list(pool.map(preview,enumerate(fixed)))
            authorize(True);return reply({'items':result,'modelCalls':0})
        require(type(body['question']) is str and 0<len(body['question'].strip())<=1000 and '\0' not in body['question'])
        require(policy['policy']['enabled'],'ASSISTANT_POLICY_DISABLED',409)
        task_id=body.get('taskId','analysis');selected=service(task_id)
        settings=selected['settings']
        policy={**policy,'policy':{**policy['policy'],
            'parallel':min(policy['policy']['parallel'],settings['readParallel'])}}
        require(selected.get('canRun') is True,selected.get('reason') or 'ASSISTANT_RUN_FORBIDDEN',409)
        require(type(body['expectedPolicyRevision']) is int and body['expectedPolicyRevision']==policy['revision'] and body['expectedAccessRevision']==access['accessRevision']
            and body['expectedServiceRevision']==selected['serviceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
        def invoke(data,cancelled,deadline):
            authorize(True);latest=service(task_id)
            require(latest['canRun'] and latest['serviceRevision']==selected['serviceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
            source_body={**data,'expectedServiceRevision':selected['sourceServiceRevision']}
            if selected.get('configuration'):source_body['configuration']=selected['configuration']
            value=call_source(row.authority,prefix+'/analyze',source_body,cancelled,deadline)
            require(value.get('serviceRevision')==selected['sourceServiceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
            value['serviceRevision']=selected['serviceRevision']
            authorize(True);require(service(task_id)['serviceRevision']==selected['serviceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
            return value
        return reply(runtime.start({'project':project,'owner':actor,'sid':sid,'private':(project,access.get('projectName'))},body,policy,selected,prepare,authorize,invoke))
    if action=='conversations':
        scope={'analysisSessionId','expectedAnalysisRevision'}
        require(scope<=set(body)<=scope|{'mode'})
        require('mode' not in body or body['mode'] in ('workbench','cockpit_query'))
        prepare_body=body;body={**body,'evidenceRefIds':[],**({'protocol':'ontovis-engineering-tasks-v1'} if body['expectedAnalysisRevision']==0 else {})}
        try:prepare(authorize)
        finally:body=prepare_body
        authorize(True)
        return reply({'items':runtime.store.conversations(project,actor,body['analysisSessionId'],
            body['expectedAnalysisRevision'],body.get('mode'))})

    validation_cache={}
    def visible(record):
        nonlocal body
        if json.loads(record['input_json']).get('protocol')=='ontovis-engineering-tasks-v1':
            original=body;body=json.loads(record['input_json'])
            try:
                # Never trust a stored run as an access grant. Recheck live ownership/lifecycle on every read.
                prepare(authorize)
                return runtime.store.public(record)
            except PreviewError as error:
                return {**runtime.store.public(record,hide=True),'state':'changed','error':error.code}
            finally:body=original
        if record['state'] not in ('complete','partial'):
            # Even a failed turn belongs to a live, authorized analysis revision.
            original=body;body={**json.loads(record['input_json']),'evidenceRefIds':[]}
            try:prepare(authorize)
            except PreviewError as error:return {**runtime.store.public(record,hide=True),'state':'changed','error':error.code}
            finally:body=original
            return runtime.store.public(record)
        selected=service(json.loads(record['input_json']).get('taskId','analysis'));current=runtime.store.policy(project)
        if not current['policy']['enabled'] or selected['serviceRevision']!=record['service_revision']:
            return {**runtime.store.public(record,hide=True),'state':'changed','error':'ASSISTANT_CONFIGURATION_CHANGED'}
        original=body;body=json.loads(record['input_json'])
        try:
            fixed,reader=prepare(authorize)
            require(all(ref['sourceKind'] in current['policy']['allowedKinds'] for ref,_ in fixed),
                'ASSISTANT_POLICY_CHANGED',409)
            from .assistant_store import digest
            previous={v['evidenceRefId']:v for v in json.loads(record['sources_json'])}
            for ref,descriptor in fixed:
                old=previous.get(ref['evidenceRefId'],{})
                selected_plan=old.get('retrieval',{}).get('plan')
                key=digest([ref['sourceKind'],descriptor,selected_plan])
                if key not in validation_cache:
                    validation_cache[key]=(retrieve(reader,ref['sourceKind'],descriptor,selected_plan,(project,access.get('projectName'))) if selected_plan else material_summary(reader,ref['sourceKind'],descriptor,(project,access.get('projectName'))))
                old=previous.get(ref['evidenceRefId'],{});value=validation_cache[key]
                if old.get('summaryHash'):
                    require(old['summaryHash']==value['summaryHash'] and old.get('retrievalRevision')==value.get('retrievalRevision'),
                        'ASSISTANT_HISTORY_SOURCES_CHANGED',409)
        except PreviewError as error:
            return {**runtime.store.public(record,hide=True),'state':'changed','error':error.code}
        finally:body=original
        return runtime.store.public(record)

    if action in ('work-order-preview', 'work-order-apply'):
        fields = {'runId', 'orderId'} if action == 'work-order-preview' else {
            'requestId', 'runId', 'orderId', 'expectedOrderRevision', 'expectedProposalSha256', 'items'}
        require(set(body) == fields)
        record = runtime.store.run(project, actor, body['runId'])
        transfer_policy_revision = runtime.store.policy(project)['revision']
        validated = visible(record)
        require(validated['state'] in ('complete', 'partial') and validated['result'] is not None,
                'ASSISTANT_TRANSFER_UNAVAILABLE', 409)
        require(runtime.store.policy(project)['revision'] == transfer_policy_revision, 'ASSISTANT_POLICY_CHANGED', 409)
        from .assistant_work_orders import proposal
        from .work_orders import WorkOrders
        proposed = proposal(validated)
        workspace = sessions.registry.lookup(project)
        require(workspace is not None, 'NOT_FOUND_OR_FORBIDDEN', 404)
        orders = WorkOrders(sessions._workspace(workspace).library, project)
        if action == 'work-order-preview':
            detail = orders.detail({'orderId': body['orderId']})
            require(not detail.get('workflowVersion'), 'WORK_ORDER_USE_WORKFLOW', 409)
            adopted = [item['sourceItemId'] for transfer in detail.get('assistantTransfers', [])
                       if transfer['runId'] == record['id'] for item in transfer['items']]
            authorize(True)
            return reply({'proposal': proposed, 'order': detail, 'adoptedItemIds': adopted, 'modelCalls': 0})
        # Serialize new references with analysis deletion; fixed revisions never change.
        from .analysis_drafts import AnalysisDrafts, WRITE_LOCK
        require(sessions.analysis_slots.acquire(timeout=5), 'ANALYSIS_BUSY', 503)
        store = None
        try:
            store = AnalysisDrafts(sessions.analysis_database_url, sessions.connection_id, project)
            require(store.store_id == sessions.analysis_store_id, 'ANALYSIS_STORE_SCOPE_MISMATCH', 409)
            with store.connection.transaction() as cursor:
                cursor.execute('select pg_advisory_xact_lock(%s)', (WRITE_LOCK,))
                store._session(cursor, record['analysis_id'], actor, active=True)
                _, fixed = store._revision(cursor, record['analysis_id'], record['analysis_revision'])
                def transfer_guard():
                    authorize(True)
                    store._session(cursor, record['analysis_id'], actor, active=True)
                    require(runtime.store.policy(project)['revision'] == transfer_policy_revision,
                            'ASSISTANT_POLICY_CHANGED', 409)
                    available = service(json.loads(record['input_json']).get('taskId','analysis'))
                    require(available.get('canRun') is True and available['serviceRevision'] == record['service_revision'],
                            'ASSISTANT_CONFIGURATION_CHANGED', 409)
                    current = runtime.store.run(project, actor, record['id'])
                    require(current['version'] == record['version'] and current['state'] in ('complete', 'partial'),
                            'ASSISTANT_RUN_CHANGED', 409)
                value = orders.apply_assistant(body, actor, transfer_guard, proposed, {'contentSha256': fixed[1]})
        finally:
            if store: store.close()
            sessions.analysis_slots.release()
        return reply({**value, 'modelCalls': 0})

    if action=='conversation':
        require('conversationId' in body and set(body)<={'conversationId','beforeTurn','analysisSessionId'})
        head,records=runtime.store.conversation(project,actor,body['conversationId'],body.get('beforeTurn'))
        require('analysisSessionId' not in body or body['analysisSessionId']==head['analysisSessionId'],
                'NOT_FOUND_OR_FORBIDDEN',404)
        # Validate latest turns first and reuse shared source reads.
        items=list(reversed([visible(r) for r in reversed(records)]))
        authorize(True)
        return reply({**head,'items':items,'hasEarlier':bool(records and records[0]['turn_no']>1)})

    require(set(body)==({'runId','expectedVersion'} if action=='cancel' else {'runId'} if 'runId' in body else {'requestId'}))
    record=runtime.store.run(project,actor,body['runId']) if 'runId' in body else runtime.store.by_request(project,actor,body['requestId'])
    if action=='cancel':
        record=runtime.store.cancel(project,actor,record['id'],body['expectedVersion'])
        with runtime.lock:
            job=runtime.jobs.get(record['id'])
            if job:job.cancelled.set()
    result=visible(record);authorize(True);return reply(result)
