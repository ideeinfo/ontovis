"""HTTP boundary for project tasks and server-authorized draft receipts."""
import copy
import json
from uuid import uuid4
from .assistant_store import require,identifier,digest,encoded
from .assistant_tasks import PROTOCOL,snapshot,draft_history,ProjectTools,contextual_addition,turn_requests
from .assistant_drawings import drawing_context, checked_drawing_results
from .assistant_alarm_materials import alarm_material_add, checked_additions
from .assistant_transport import call_source


def lookup_scope(body, board):
    edit,_=turn_requests(body['question'])
    drawing,_,linked,compound=contextual_addition(edit)
    related=alarm_material_add(edit)
    if not drawing and not related and not linked:
        return body,drawing,compound,related,linked
    kinds={'alarm','object','drawing'}
    if related:kinds.add('document')
    if linked:kinds.update(linked.kinds)
    expanded=drawing_context(body,board,kinds=kinds)
    return {**expanded,'evidenceRefIds':list(dict.fromkeys(body['evidenceRefIds']+expanded['evidenceRefIds']))},drawing,compound,related,linked


def handle(action,body,sessions,row,sid,project,actor,access,runtime,service,prepare,project_reader,authorize,prefix):
    if action=='task-start':
        fields={'protocol','mode','snapshotJson','analysisSessionId','expectedAnalysisRevision','evidenceRefIds','requestId','question',
            'conversationId','expectedConversationVersion','parentRunId','expectedPolicyRevision','expectedAccessRevision','expectedServiceRevision','taskId'}
        require(fields<=set(body)<=fields|{'historyJson','preferSelectedEvidence','focusCardIds'}
                and body['protocol']==PROTOCOL and body['mode'] in ('workbench','cockpit_query')
                and type(body.get('preferSelectedEvidence',False)) is bool)
        identifier(body['analysisSessionId']);identifier(body['requestId'])
        require(type(body['expectedAnalysisRevision']) is int and 0<=body['expectedAnalysisRevision']<=1000)
        require(type(body['question']) is str and 0<len(body['question'].strip())<=1000 and '\0' not in body['question'])
        require(body['taskId'] in ('analysis','query','work_order'))
        ids=body['evidenceRefIds'];require(type(ids) is list and all(type(item) is str for item in ids) and len(set(ids))==len(ids))
        for item in ids:identifier(item)
        board,_=snapshot(body,sessions.connection_id,project)
        focused=body.get('focusCardIds',[])
        require(type(focused) is list and len(focused)<=50 and all(type(item) is str for item in focused)
                and len(focused)==len(set(focused)) and set(focused)<={card['id'] for card in board['cards']})
        history=draft_history(body,sessions.connection_id,project)
        if body['expectedAnalysisRevision']==0:
            require(not ids and all(c['kind']=='analysis' for b in [board,*history.values()] for c in b['cards'])
                    and all(not b['context']['objectIds'] for b in [board,*history.values()]))
        else:
            require(set(ids)<=set(c.get('source',{}).get('id') for c in board['cards']))
            with analysis_store(sessions,project) as store:
                detail=store.detail(actor,body['analysisSessionId'],lambda:authorize(True),revision=body['expectedAnalysisRevision'])
                require(detail.get('lifecycle')=='active','ANALYSIS_TRASHED',409)
                from .analysis_canvas import validate_handles
                with store.connection.transaction(readonly=True) as cursor:
                    for item in [board,*history.values()]:validate_handles(cursor,body['analysisSessionId'],item,store.schema_version)
        policy=runtime.store.policy(project);require(policy['policy']['enabled'],'ASSISTANT_POLICY_DISABLED',409)
        selected=service(body['taskId']);require(selected.get('canRun'),selected.get('reason') or 'ASSISTANT_RUN_FORBIDDEN',403)
        require(body['expectedAccessRevision']==access['accessRevision'] and body['expectedPolicyRevision']==policy['revision']
            and body['expectedServiceRevision']==selected['serviceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
        settings=selected['settings'];policy={**policy,'policy':{**policy['policy'],
            'parallel':min(policy['policy']['parallel'],settings['readParallel'])}}
        def invoke(data,cancelled,deadline):
            authorize(True);latest=service(body['taskId'])
            require(latest.get('canRun') and latest['serviceRevision']==selected['serviceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
            source_body={**data,'expectedServiceRevision':selected['sourceServiceRevision']}
            if selected.get('configuration'):source_body['configuration']=selected['configuration']
            value=call_source(row.authority,prefix+'/analyze',source_body,cancelled,deadline)
            require(value.get('serviceRevision')==selected['sourceServiceRevision'] and value.get('purpose')=='ontovis_analysis','ASSISTANT_CONFIGURATION_CHANGED',409)
            authorize(True);require(service(body['taskId'])['serviceRevision']==selected['serviceRevision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
            return value
        lookup_body,*_=lookup_scope(body,board)
        return runtime.start(dict(project=project,owner=actor,sid=sid,private=(project,access.get('projectName'))),body,policy,selected,
                             lambda guard:prepare(guard,lookup_body),authorize,invoke)

    record=runtime.store.run(project,actor,body.get('runId'));original=json.loads(record['input_json'])
    require(original.get('protocol')==PROTOCOL and record['state'] in ('complete','partial') and record['result_json'],
            'ASSISTANT_TRANSFER_UNAVAILABLE',409)
    result=json.loads(record['result_json']);task=result['task']
    authorize(True)
    require(runtime.store.policy(project)['revision']==record['policy_revision'],'ASSISTANT_POLICY_CHANGED',409)
    selected=service(original['taskId'])
    require(selected.get('canRun') and selected['serviceRevision']==record['service_revision'],'ASSISTANT_CONFIGURATION_CHANGED',409)
    if action=='task-page' and ('processingTasks' in body or 'processingTask' in body):
        from . import assistant_processing
        require(any(trace['tool']=='processing_tasks' and trace['state']=='complete' for trace in task['trace']),
                'ASSISTANT_TOOL_NOT_ALLOWED',403)
        allowed=runtime.store.policy(project)['policy']['allowedKinds']
        reader=project_reader(authorize).reader
        if 'processingTasks' in body:
            options=body['processingTasks']
            require(set(body)=={'runId','processingTasks'} and type(options) is dict
                    and set(options)=={'query','cursor','boundary'})
            value=assistant_processing.page(reader,allowed,options['query'],options['cursor'],options['boundary'])
        else:
            target=body['processingTask']
            require(set(body)=={'runId','processingTask'} and type(target) is dict and set(target)=={'kind','id'})
            value=assistant_processing.detail(reader,allowed,target['kind'],target['id'])
        authorize(True)
        require(runtime.store.policy(project)['revision']==record['policy_revision'],'ASSISTANT_POLICY_CHANGED',409)
        return value
    if action=='task-page' and 'modelUsage' in body:
        fields={'query','sceneName','page','expectedSnapshotRevision'}
        usage=body['modelUsage']
        require(set(body)=={'runId','modelUsage'} and type(usage) is dict and fields<=set(usage)<=fields|{'sceneTarget'})
        require(any(trace['tool']=='adopted_models' and trace['state']=='complete' for trace in task['trace'])
                and 'model' in runtime.store.policy(project)['policy']['allowedKinds'],'ASSISTANT_TOOL_NOT_ALLOWED',403)
        require(all(type(usage[key]) is str and len(usage[key])<=200 and '\0' not in usage[key] for key in ('query','sceneName')))
        expected=usage['expectedSnapshotRevision'];page=usage['page']
        require(type(page) is int and 1<=page<=10000)
        require(expected is None or type(expected) is str and len(expected)==64)
        require(page==1 or expected is not None)
        browse=dict(sceneName=usage['sceneName'].strip(),page=page,expectedSnapshotRevision=expected)
        if 'sceneTarget' in usage:
            target=usage['sceneTarget']
            require(expected is not None and type(target) is dict and set(target)=={'configurationId','modelVersionId','cursor'})
            identifier(target['configurationId']);identifier(target['modelVersionId'])
            cursor=target['cursor'];require(cursor is None or type(cursor) is str and 0<len(cursor)<=8192)
            browse['sceneTarget']=target
        reader=project_reader(authorize)
        require(callable(reader.adopted_model_listing),'MODEL_UNAVAILABLE',503)
        result=reader.adopted_model_listing(usage['query'].strip(),browse=browse)
        authorize(True)
        return result
    if action in ('task-source','task-source-preview','task-source-content'):
        candidate='resultKey' in body
        key='resultKey' if candidate else 'sourceKey'
        require({'runId',key}<=set(body)<={'runId',key,'options'} and type(body[key]) is str)
        selector='selector' if candidate else 'descriptor'
        rows=task['results'] if candidate else json.loads(record['sources_json'])
        source=next((row for row in rows if row['key']==body[key]),None)
        kinds=('object','drawing','document','photo') if candidate else ('document','drawing')
        require(source and source.get(selector) and source['kind'] in kinds,'NOT_FOUND_OR_FORBIDDEN',404)
        kind=source['kind']
        require(kind in runtime.store.policy(project)['policy']['allowedKinds'],'ASSISTANT_TOOL_NOT_ALLOWED',403)
        if candidate:
            edit,_=turn_requests(original['question'])
            require(not contextual_addition(edit)[2] or task.get('linkedAnchorRef'),'ASSISTANT_LINKED_MATERIALS_CHANGED',409)
        _,reader=prepare(authorize,original)
        descriptor=reader.resolve(kind,source[selector]) if candidate else copy.deepcopy(source[selector])
        options=body.get('options',{})
        require(type(options) is dict)
        if action=='task-source':
            require(not options)
            value=dict(kind=kind,source=reader.read(kind,descriptor),
                revision=source.get('sourceRevision') or source.get('retrievalRevision') or digest(descriptor))
            if candidate and kind=='document':
                value['anchor']={'pageNumber':descriptor['pageNumber']}
                if descriptor.get('knowledgeNodeId'):value['anchor']['nodeId']=descriptor['knowledgeNodeId']
        elif action=='task-source-preview':
            from .analysis_preview import preview
            require(kind in ('document','drawing'))
            value=preview(reader,kind,descriptor,options)
        else:
            require(kind in ('document','drawing','photo') and (
                not options or kind=='document' and set(options)=={'pageNumber'} and type(options['pageNumber']) is int))
            value=reader.content(kind,{**descriptor,**options})
        authorize(True)
        return value
    if action=='task-page':
        require(set(body)=={'runId','traceIndex'})
        index=body['traceIndex'];require(type(index) is int and 0<=index<len(task['trace']))
        trace=task['trace'][index];require(trace['tool']=='work_orders' and trace.get('nextCursor') is not None)
        _,reader=prepare(authorize,original)
        value=reader.orders.assistant_search(dict(q=trace['filters']['query'],faultCode=trace['filters']['faultCode'],
            orderId=trace['filters'].get('orderId',''),cursor=trace['nextCursor'],limit=6,snapshotRevision=trace['snapshotRevision']))
        require(len(task['results'])+len(value['items'])<=50,'ASSISTANT_RESULT_LIMIT',409)
        for item in value['items']:
            task['results'].append(dict(key='R'+str(len(task['results'])+1),kind='work_order',title=item['title'],identifier=item['orderId'],
                version=item['orderRevision'],state=item['state'],faultCode=item['faultCode'],simulated=item['sourceKind']=='simulated',
                reason='同故障代码 '+trace['filters']['faultCode'] if trace['filters']['faultCode'] else '项目工单检索',
                selector=dict(orderId=item['orderId'],expectedOrderRevision=item['orderRevision'])))
        trace.update(nextCursor=value['nextCursor'],count=trace['count']+len(value['items']))
        authorize(True);runtime.store.update(record['id'],record['state'],result=result)
        return runtime.store.public(runtime.store.run(project,actor,record['id']))

    require(task['mode']=='workbench','ASSISTANT_QUERY_ONLY',403)
    from . import assistant_canvas_tasks as operations
    keys=body.get('selectedKeys')
    require(type(keys) is list and len(keys)<=operations.MAX_CANVAS_CARDS and all(type(k) is str for k in keys)
            and len(set(keys))==len(keys))
    require(not any(not row.get('selector') and row['key'] in keys for row in task['results']),
            'ASSISTANT_TOOL_NOT_ALLOWED',403)
    selection=digest(sorted(keys));prior=operations.load(runtime.store.library,record['id'],selection)
    if action=='task-ack':
        require(set(body)=={'runId','selectedKeys','snapshotJson','savedRevision'})
        require(prior is not None,'NOT_FOUND_OR_FORBIDDEN',404)
        prepared=json.loads(prior['prepared_json']);board,_=snapshot(body,sessions.connection_id,project)
        require(board==prepared['snapshot'],'ASSISTANT_DRAFT_CHANGED',409)
        saved=body['savedRevision'];require(saved is None or type(saved) is int and 1<=saved<=1000)
        if saved is not None:
            with analysis_store(sessions,project) as store:
                detail=store.detail(actor,prepared['analysis']['analysisSessionId'],lambda:authorize(True))
                require(detail['analysisRevision']==saved and detail['snapshot']==board,'ANALYSIS_CHANGED',409)
        receipt=dict(operationId=prepared['operationId'],state='saved' if saved is not None else 'applied_draft',saveRequested=prepared['wantsSave'],
            analysisSessionId=prepared['analysis']['analysisSessionId'],analysisRevision=saved or prepared['analysis']['analysisRevision'],
            snapshotSha256=digest(board),items=prepared['receipts'])
        receipt=operations.acknowledge(runtime.store.library,record['id'],selection,receipt)
        with runtime.lock:
            latest=runtime.store.run(project,actor,record['id'])
            result=json.loads(latest['result_json'])
            receipts=result['task']['receipts']
            result['task']['receipts']=[r for r in receipts if r['operationId']!=receipt['operationId']]+[receipt]
            runtime.store.update(record['id'],latest['state'],result=result)
        return dict(receipt=receipt,run=runtime.store.public(runtime.store.run(project,actor,record['id'])))

    fields={'runId','selectedKeys','snapshotJson'}
    has_canvas=set(body)==fields|{'analysisSessionId','expectedAnalysisRevision'}
    require(has_canvas or set(body)==fields)
    board,base=snapshot(body,sessions.connection_id,project)
    choices=task['results'];plan=copy.deepcopy(task['plan'])
    if keys:
        require(set(keys)<=set(r['key'] for r in choices),'ASSISTANT_TARGET_AMBIGUOUS',409)
        plan=dict(intent='edit',queries=[],actions=[dict(kind='add_results',targets=keys,text='',x=None,y=None)])
    analysis_id=record['analysis_id']
    started_revision=original['expectedAnalysisRevision']
    revision=started_revision or int(analysis_id!=original['analysisSessionId'])
    if has_canvas:
        identifier(body['analysisSessionId'])
        expected=body['expectedAnalysisRevision']
        matches_current=body['analysisSessionId']==analysis_id and expected==revision
        matches_unbound=started_revision==0 and body['analysisSessionId']==original['analysisSessionId'] and expected==0
        require(type(expected) is int and (matches_current or matches_unbound),'ASSISTANT_DRAFT_CHANGED',409)
    # A pure addition can use the current draft of the same owned canvas
    # revision. Other plans still depend on the exact snapshot they targeted.
    changed=base!=task['baseDigest']
    if changed:
        require(has_canvas and len(plan['actions'])==1 and plan['actions'][0]['kind']=='add_results',
                'ASSISTANT_DRAFT_CHANGED',409)
    if revision==0:
        require(all(c['kind']=='analysis' for c in board['cards']) and not board['context']['objectIds'])
    if prior and prior.get('ack_json'):
        return {**json.loads(prior['prepared_json']),'alreadyApplied':True}
    execution_body={**original,'analysisSessionId':analysis_id,'expectedAnalysisRevision':revision}
    lookup_body,drawing_scope,compound_add,related,linked=lookup_scope(execution_body,board)
    if linked:
        require(task.get('linkedAnchorRef'),'ASSISTANT_LINKED_MATERIALS_CHANGED',409)
    if not drawing_scope:
        require(plan['intent']=='edit' and plan['actions'],'ASSISTANT_TOOL_NOT_ALLOWED',403)
    fixed,reader=prepare(authorize,lookup_body)
    allowed=set(runtime.store.policy(project)['policy']['allowedKinds'])
    present={}
    if drawing_scope:
        choices=checked_drawing_results(reader,fixed,board,execution_body,drawing_scope,allowed,plan,choices,compound=compound_add)
    if related or linked:
        present=checked_additions(reader,fixed,board,execution_body,allowed,set(selected['settings'].get('tools',())),plan,choices,
                                  linked=linked,anchor_ref=task.get('linkedAnchorRef'))
    operations.validate_draft_plan(board,plan,choices,fixed,draft_history(original,sessions.connection_id,project),
                                   revision,record['id'],sessions.connection_id,project,present=present)
    from .analysis_canvas import validate_handles
    # A retained preparation is not a grant to use a now-stale source version.
    def checked_preparation(prior):
        require(prior['base_digest']==base,'ASSISTANT_DRAFT_CHANGED',409)
        prepared=json.loads(prior['prepared_json'])
        for candidate in choices:
            if any(a['kind'] in ('add_results','replace_source') and (candidate['key'] in a['targets'] or candidate['identifier'] in a['targets']) for a in plan['actions']):
                reader.resolve(candidate['kind'],candidate['selector'])
        with analysis_store(sessions,project) as store:
            identity=prepared['analysis'];current=store.detail(actor,identity['analysisSessionId'],lambda:authorize(True))
            require(current['analysisRevision']==identity['analysisRevision'] and current.get('lifecycle')=='active','ANALYSIS_CHANGED',409)
            from .analysis_evidence import AnalysisEvidence
            evidence=AnalysisEvidence(store)
            original_ids={c['source']['id'] for c in board['cards'] if c.get('source')}
            for card in prepared['snapshot']['cards']:
                if not card.get('source') or card['source']['id'] in original_ids:continue
                ref,fixed=evidence.descriptor(actor,dict(analysisSessionId=identity['analysisSessionId'],evidenceRefId=card['source']['id']),lambda:authorize(True))
                require(ref['sourceKind'] in runtime.store.policy(project)['policy']['allowedKinds'],'ASSISTANT_TOOL_NOT_ALLOWED',403)
                reader.read(ref['sourceKind'],fixed)
        authorize(True)
        return prepared
    if prior:return checked_preparation(prior)
    with runtime.lock:
        prior=operations.load(runtime.store.library,record['id'],selection)
        if prior:return checked_preparation(prior)
        with analysis_store(sessions,project) as store:
            baseline=None
            if revision==0:
                baseline=copy.deepcopy(board);baseline.update(cards=[],relations=[])
                baseline['context']={k:v for k,v in board['context'].items() if k in ('objectIds','timeFrom','timeTo','timezone')}
                created=store.write(actor,access['role'],'create',dict(requestId=operations.operation_id(record['id'],'container'),snapshot=baseline),lambda:authorize(True))
                analysis_id=created['analysisSessionId'];revision=created['analysisRevision']
                # Bind the formerly unsaved conversation to its new private container.
                with runtime.store.library.connect() as db:
                    db.execute('update assistant_conversations set analysis_id=?,analysis_revision=? where id=?',
                        (analysis_id,revision,record['conversation_id']))
                    db.execute('update assistant_runs set analysis_id=? where id=? or id in (select run_id from assistant_conversation_turns where conversation_id=?)',
                        (analysis_id,record['id'],record['conversation_id']))
            current=store.detail(actor,analysis_id,lambda:authorize(True))
            require(current['analysisRevision']==revision and current.get('lifecycle')=='active','ANALYSIS_CHANGED',409)
            if changed:
                with store.connection.transaction(readonly=True) as cursor:
                    validate_handles(cursor,analysis_id,board,store.schema_version)
            if started_revision==0 and baseline is None:
                baseline=current['snapshot']
            from .analysis_evidence import AnalysisEvidence
            evidence=AnalysisEvidence(store)
            def register(candidate,index):
                require(candidate['kind'] in runtime.store.policy(project)['policy']['allowedKinds'],'ASSISTANT_TOOL_NOT_ALLOWED',403)
                if candidate['key'] in present:
                    return present[candidate['key']]
                return evidence.register(actor,dict(analysisSessionId=analysis_id,expectedAnalysisRevision=revision,
                    requestId=operations.operation_id(record['id'],'register:'+candidate['key']),sourceKind=candidate['kind'],selector=candidate['selector']),
                    lambda:authorize(True),reader.resolve)
            def descriptor(card):
                return evidence.descriptor(actor,dict(analysisSessionId=analysis_id,evidenceRefId=card['source']['id']),lambda:authorize(True))[1]
            def special(kind,action,candidate,index):
                if kind in ('undo','redo'):
                    history=draft_history(original,sessions.connection_id,project)
                    require(kind in history,'ASSISTANT_HISTORY_EMPTY',409)
                    return copy.deepcopy(history[kind])
                if kind=='restore_revision':
                    import re
                    require(re.fullmatch(r'r?[1-9][0-9]{0,3}',action['text']) is not None)
                    target=int(action['text'].removeprefix('r'));require(target<revision,'ANALYSIS_CHANGED',409)
                    return copy.deepcopy(store.detail(actor,analysis_id,lambda:authorize(True),revision=target)['snapshot'])
                if kind=='set_window':
                    dates=action['text'].split('|')
                    for card in candidate['cards']:
                        if card['kind']!='trend' or card.get('historical'):continue
                        fixed=descriptor(card);fixed.update(timeFrom=dates[0],timeTo=dates[1])
                        ref=register(dict(kind='trend',key='trend:'+str(index)+':'+card['id'],selector=fixed),index)
                        card['source'].update(id=ref['evidenceRefId'],revision=ref['sourceRevision'])
                    return candidate
                require(kind=='replace_source' and len(action['targets'])==2,'ASSISTANT_TARGET_AMBIGUOUS',409)
                aliases={'C'+str(i+1):c['id'] for i,c in enumerate(board['cards'])}
                card=next((c for c in candidate['cards'] if c['id']==aliases.get(action['targets'][0])),None)
                require(card and card.get('source') and not card.get('historical'),'ASSISTANT_TARGET_AMBIGUOUS',409)
                matches=[r for r in choices if action['targets'][1] in (r['key'],r['identifier'])]
                require(len(matches)==1,'ASSISTANT_TARGET_AMBIGUOUS',409);row=copy.deepcopy(matches[0])
                require(row['kind']==('model' if card['kind']=='model3d' else card['kind']),'ASSISTANT_SOURCE_MISMATCH',409)
                fixed=descriptor(card);identity={'work_order':'orderId','object':'entityUid','document':'documentId','photo':'documentId','model':'modelAssetId'}.get(row['kind'])
                require(identity and identity in fixed and fixed[identity]==row['selector'].get(identity),'ASSISTANT_SOURCE_MISMATCH',409)
                if row['kind']=='document':row['selector']['pageNumber']=fixed['pageNumber']
                ref=register(row,index);card['source'].update(id=ref['evidenceRefId'],revision=ref['sourceRevision'])
                card.pop('view',None)
                return candidate
            updated,receipts,wants_save=operations.build(board,plan,choices,register,record['id'],sessions.connection_id,project,special=special)
            with store.connection.transaction(readonly=True) as cursor:validate_handles(cursor,analysis_id,updated,store.schema_version)
            authorize(True)
            value=dict(operationId=operations.operation_id(record['id'],'batch:'+selection),baseDigest=base,snapshot=updated,receipts=receipts,
                wantsSave=wants_save,analysis={k:current[k] for k in ('analysisSessionId','analysisRevision','contentSha256','lifecycle','lifecycleRevision') if k in current},
                baseline=baseline)
            operations.retain(runtime.store.library,record['id'],selection,base,value)
            return value


class analysis_store:
    def __init__(self,sessions,project):self.sessions,self.project,self.store=sessions,project,None
    def __enter__(self):
        from .analysis_drafts import AnalysisDrafts
        require(self.sessions.analysis_store_id is not None,'ANALYSIS_NOT_ENABLED',503)
        require(self.sessions.analysis_slots.acquire(timeout=5),'ANALYSIS_BUSY',503)
        try:
            self.store=AnalysisDrafts(self.sessions.analysis_database_url,self.sessions.connection_id,self.project)
            require(self.store.store_id==self.sessions.analysis_store_id,'ANALYSIS_STORE_SCOPE_MISMATCH',409)
            return self.store
        except Exception:
            if self.store:self.store.close()
            self.sessions.analysis_slots.release();raise
    def __exit__(self,*exc):
        self.store.close();self.sessions.analysis_slots.release()
