import {displayText} from './displayText';
import {useEffect,useId,useMemo,useRef,useState} from 'react';
import {Plus,RefreshCw,Send,Square,ChevronDown,History} from 'lucide-react';
import {AssistantTaskResult} from './AssistantTaskResult';
import {AssistantProcessingTasks,type ProcessingTarget} from './AssistantProcessingTasks';
import type {ModelUsagePage} from './AssistantModelUsage';
import {AssistantSceneViewer} from './AssistantSceneViewer';
import {AssistantModelViewer} from './AssistantModelViewer';
import {AssistantEquipmentConfiguration} from './AssistantEquipmentConfiguration';
import type {EquipmentConfigurationEdit,EquipmentConfigurationTarget} from './equipmentApi';
import {AssistantDeviceMaterials,type DeviceMaterialsTarget} from './AssistantDeviceMaterials';
import {FixedDocumentPreview,type FixedDocumentTarget} from './FixedDocumentPreview';
import type {AssistantSceneEditTarget,AssistantSceneTarget} from './assistantScene';
import type {ModelInfoReceipt,ModelInfoTarget} from './resourceTypes';
import {snapshotDigest,isTaskAddition,canApplyFreshTask,assistantEditReview,TASK_PROTOCOL,type AssistantModelTarget,type PreparedTask} from './assistantTasks';
import {AssistantRetrieval} from './AssistantRetrieval';
import type {SourceAnchor} from './analysisSources';
import {Btn} from './Primitives';
import {ApiError,cancelled,type WorkbenchApi} from './api';
import type {CanvasCard,CanvasSnapshot} from './analysisCanvas';
import type {DraftReceipt} from './analysisDraftState';
import {defaultAssistantEvidence,AssistantApi,ASSISTANT_ROOT,mergeConversationTurns,assistantConversationMatches,assistantEvidenceKey,assistantMessage,assistantSendBlocker,assistantRunActivity,assistantActivityLabel,running,sourceLabels,materialRoles,watchAssistantRun,type AssistantConversation,type AssistantMode,type AssistantPolicyView,type AssistantPollState,type AssistantRun,type AssistantSource} from './assistantApi';
import {AssistantGraph} from './AssistantGraph';
import {AssistantSourceViewer,type AssistantPreviewTarget} from './AssistantSourceViewer';
import {AssistantTurn} from './AssistantTurn';
import {AssistantCardPicker} from './AssistantCardPicker';
import {AssistantWorkOrderDialog} from './AssistantWorkOrderDialog';
import './assistant.css';
import {llmTaskNames,type LlmTask} from './llmSettings';

export function AssistantPanel({api,cards,receipt,en,canAddNote,onFocus,onAddNote,canTransfer=false,preferredOrderId,faultCode,onOpenOrder,onEditScene,onEditEquipment,onEditModelInfo,modelInfoEditing,modelInfoReceipt,initialRunId,queryOnly=false,snapshot,onApplyTask,onHandoff,initialQuestion,onInitialQuestionUsed,hasUnsaved=false,historyJson,focusCardIds=[],onSelectCardTargets,cardTargetLabel,visible=true}:{
 api:WorkbenchApi;cards:CanvasCard[];receipt:DraftReceipt|null;en:boolean;canAddNote:boolean;onFocus:(card:CanvasCard,anchor?:SourceAnchor|null)=>void;
 onAddNote:(text:string)=>void;canTransfer?:boolean;preferredOrderId?:string;faultCode?:string;onOpenOrder?:(id:string,record?:string)=>void;
 onEditScene?:(target:AssistantSceneEditTarget)=>void;onEditEquipment?:(target:EquipmentConfigurationEdit)=>void;onEditModelInfo?:(target:ModelInfoTarget)=>void;
 modelInfoEditing?:boolean;modelInfoReceipt?:ModelInfoReceipt;initialRunId?:string;queryOnly?:boolean;snapshot?:CanvasSnapshot;
 hasUnsaved?:boolean;historyJson?:string;focusCardIds?:string[];onSelectCardTargets?:(ids:string[],focused?:CanvasCard)=>void;
 cardTargetLabel?:(card:CanvasCard)=>string|undefined;visible?:boolean;initialQuestion?:string;onInitialQuestionUsed?:()=>void;
 onHandoff?:(run:AssistantRun)=>void;onApplyTask?:(prepared:PreparedTask,baseJson:string)=>Promise<number|null>;
}){
 const service=useMemo(()=>new AssistantApi(api),[api]);const t=(zh:string,english:string)=>en?english:zh;
 const mode:AssistantMode|null=snapshot?(queryOnly?'cockpit_query':'workbench'):null;
 const [taskId,setTaskId]=useState<LlmTask>(queryOnly?'query':'analysis');
 const available=cards.filter((card,index,all)=>card.source&&all.findIndex(v=>v.source?.id===card.source!.id)===index),inventory=available.map(card=>card.source!.id).join(':');
 const [view,setView]=useState<AssistantPolicyView|null>(null),[selected,setSelected]=useState<string[]>(()=>defaultAssistantEvidence(available));
 const [selectionEditedIn,setSelectionEditedIn]=useState('');
 const [policyError,setPolicyError]=useState<unknown>(null),sendStatusId=useId();
 const [question,setQuestion]=useState(''),[showPrompts,setShowPrompts]=useState(true),[run,setRun]=useState<AssistantRun|null>(null),[error,setError]=useState<unknown>(null),[busy,setBusy]=useState(false),[reload,setReload]=useState(0),[summaries,setSummaries]=useState<AssistantSource[]|null>(null),[pending,setPending]=useState<string|null>(null);
 const [pollState,setPollState]=useState<AssistantPollState>('reading'),[pollReload,setPollReload]=useState(0);
 const [conversations,setConversations]=useState<AssistantConversation[]>([]),[conversation,setConversation]=useState<AssistantConversation|null>(null),[turns,setTurns]=useState<AssistantRun[]>([]),[hasEarlier,setHasEarlier]=useState(false);
 const continuation=conversation&&(!receipt||conversation.analysisSessionId===receipt.analysisSessionId)
  &&assistantConversationMatches(conversation,mode)?conversation:null;
 const [loadingHistory,setLoadingHistory]=useState(false);
 const [contextOpen,setContextOpen]=useState(false),[historyOpen,setHistoryOpen]=useState(false);
 const [cardPickerOpen,setCardPickerOpen]=useState(false);
 const scrollArea=useRef<HTMLDivElement>(null),composerInput=useRef<HTMLTextAreaElement>(null);
 const composing=useRef(false),submitting=useRef<string|null>(null);
 const autoScroll=useRef(true);
 const [transferRun,setTransferRun]=useState<AssistantRun|null>(null);
 const [sourceView,setSourceView]=useState<AssistantPreviewTarget|null>(null);
 const [sceneView,setSceneView]=useState<{target:AssistantSceneTarget;workbench:boolean;trigger?:HTMLButtonElement}|null>(null);
 const [deviceView,setDeviceView]=useState<DeviceMaterialsTarget|null>(null);
 const [processingView,setProcessingView]=useState<{runId:string;context:string;query:string;target?:ProcessingTarget;trigger:HTMLButtonElement}|null>(null);
 const [documentView,setDocumentView]=useState<FixedDocumentTarget|null>(null);
 const [configurationView,setConfigurationView]=useState<{target:EquipmentConfigurationTarget;title:string;context:string;workbench:boolean}|null>(null);
 const [modelView,setModelView]=useState<{target:AssistantModelTarget;context:string;workbench:boolean;trigger:HTMLButtonElement}|null>(null);
 const historyGeneration=useRef(0);
 const automatic=useRef<{runId:string;context:string}|null>(null),applying=useRef(false),applyTaskRef=useRef(onApplyTask);applyTaskRef.current=onApplyTask;
 const draftId=useRef(crypto.randomUUID()),execution=useRef<{runId:string;keys:string[];prepared:PreparedTask;savedRevision:number|null}|null>(null);
 const [executionPending,setExecutionPending]=useState(false);
 const [operationFailure,setOperationFailure]=useState<{runId:string;context:string;error:unknown}|null>(null);
 const latest=useRef<AssistantRun|null>(null);latest.current=run;
 const context=`${api.epoch}:${api.revision}:${receipt?.analysisSessionId}:${receipt?.analysisRevision}:${mode}`;
 const current=useRef(context);current.current=context;
 const alive=useRef(true),scope=useRef<AssistantApi|null>(null);
 useEffect(()=>{alive.current=true;automatic.current=null;setRun(null);setError(null);setPending(null);setSummaries(null);setConversation(null);setConversations([]);setTurns([]);setHasEarlier(false);setLoadingHistory(false);setTransferRun(null);setSourceView(null);setSceneView(null);setDeviceView(null);setDocumentView(null);setProcessingView(null);setModelView(null);setConfigurationView(null);historyGeneration.current++;setQuestion(initialQuestion??'');if(initialQuestion)onInitialQuestionUsed?.();
  setPollState('reading');setShowPrompts(true);setCardPickerOpen(false);setHistoryOpen(false);setContextOpen(false);composing.current=false;
  const fixed=new AssistantApi(api.assistantScope());scope.current=fixed;
  return()=>{alive.current=false;const previous=latest.current;if(running(previous))void fixed.cancel(previous!).catch(()=>{});};
 },[context]);
 useEffect(()=>{setSelected(previous=>previous.filter(id=>available.some(card=>card.source!.id===id)));setSummaries(null);},[inventory]);
 useEffect(()=>{if(!visible)return;setShowPrompts(true);const abort=new AbortController();setView(null);setPolicyError(null);service.policy(abort.signal,mode??undefined,receipt?.analysisSessionId??draftId.current).then(value=>{if(!abort.signal.aborted)setView(value);}).catch(e=>{if(!abort.signal.aborted&&!cancelled(e))setPolicyError(e);});return()=>abort.abort();},[service,context,reload,visible]);
 useEffect(()=>{if(busy||!run||!running(run))return;const abort=new AbortController(),key=context;
  const stop=watchAssistantRun(service,run,abort.signal,value=>{if(current.current===key){setRun(value);setError(null);setPollState('reading');}},
   (e,retrying)=>{if(current.current===key){setError(e);setPollState(retrying?'retrying':'paused');}});
  return()=>{abort.abort();stop();};
 },[run?.runId,run?.state,context,reload,pollReload,busy]);
 useEffect(()=>{if(!receipt)return;const abort=new AbortController(),generation=historyGeneration.current,key=context;
  setLoadingHistory(true);service.conversations(receipt.analysisSessionId,receipt.analysisRevision,abort.signal,mode??undefined).then(async value=>{
   if(abort.signal.aborted||current.current!==key||historyGeneration.current!==generation)return;setConversations(value.items);
   if(initialRunId){const chosen=await api.request<AssistantRun>(ASSISTANT_ROOT+'/status',{runId:initialRunId},abort.signal);
    if(abort.signal.aborted||current.current!==key||historyGeneration.current!==generation)return;
    if(chosen.analysisSessionId!==receipt.analysisSessionId||chosen.analysisRevision!==receipt.analysisRevision)throw new Error(t('分析来源与本轮记录不匹配','Analysis and turn do not match'));
    const head=value.items.find(item=>item.conversationId===chosen.conversationId);
    if(!queryOnly)setTaskId(chosen.taskId??'analysis');setConversation(head??null);setTurns([chosen]);setRun(chosen);setHasEarlier(false);return;
   }
   if(initialQuestion)return;
   const recent=value.items.find(item=>item.analysisSessionId===receipt.analysisSessionId&&assistantConversationMatches(item,mode));
   if(!recent)return;const detail=await service.conversation(recent.conversationId,undefined,abort.signal,receipt.analysisSessionId);
   if(abort.signal.aborted||current.current!==key||historyGeneration.current!==generation)return;
   if(detail.analysisSessionId!==receipt.analysisSessionId||!assistantConversationMatches(detail,mode)
      ||queryOnly&&detail.items.at(-1)?.taskId!=='query')return;
   if(!queryOnly)setTaskId(detail.items.at(-1)?.taskId??'analysis');setConversation(detail);setTurns(detail.items);setRun(detail.items.at(-1)??null);setHasEarlier(detail.hasEarlier);
  }).catch(e=>{if(!abort.signal.aborted&&!cancelled(e)&&historyGeneration.current===generation)setError(e);}).finally(()=>{if(!abort.signal.aborted&&current.current===key&&historyGeneration.current===generation)setLoadingHistory(false);});
  return()=>abort.abort();
 },[service,context,initialRunId]);
 async function openConversation(id:string,earlier=false){if(!receipt)return;const key=context,generation=++historyGeneration.current;setLoadingHistory(true);setError(null);
  try{const detail=await service.conversation(id,earlier?Math.min(...turns.map(r=>r.conversationVersion||1)):undefined,
   undefined,receipt.analysisSessionId);
   if(!alive.current||current.current!==key||historyGeneration.current!==generation)return;
   if(detail.analysisSessionId!==receipt.analysisSessionId||!assistantConversationMatches(detail,mode))return;
   setConversation(detail);setTurns(previous=>earlier?mergeConversationTurns([...detail.items,...previous],null):detail.items);setHasEarlier(detail.hasEarlier);
   if(!earlier){if(!queryOnly)setTaskId(detail.items.at(-1)?.taskId??'analysis');setRun(detail.items.at(-1)??null);setPending(null);setSummaries(null);setQuestion('');}
  }catch(e){if(alive.current&&current.current===key&&historyGeneration.current===generation)setError(e);}finally{if(alive.current&&current.current===key&&historyGeneration.current===generation)setLoadingHistory(false);}
 }
 function newConversation(){autoScroll.current=true;setContextOpen(false);setHistoryOpen(false);setCardPickerOpen(false);historyGeneration.current++;setConversation(null);setTurns([]);setRun(null);setPending(null);setError(null);setQuestion('');setShowPrompts(true);setHasEarlier(false);setLoadingHistory(false);}
 const transcript=mergeConversationTurns(turns,run);
 const latestTurn=transcript.at(-1);
 const earlierTurns=snapshot&&!queryOnly?transcript.slice(0,-1):[];
 useEffect(()=>{if(autoScroll.current&&scrollArea.current)scrollArea.current.scrollTop=scrollArea.current.scrollHeight;},[run?.runId,run?.state,run?.version,loadingHistory]);
 useEffect(()=>{if(cardPickerOpen&&scrollArea.current){autoScroll.current=false;scrollArea.current.scrollTop=0;}},[cardPickerOpen]);
 const selection=()=>({analysisSessionId:receipt!.analysisSessionId,expectedAnalysisRevision:receipt!.analysisRevision,evidenceRefIds:selected});
 async function start(){if((!receipt&&!snapshot)||!view||sendBlocker||composing.current||submitting.current===context)return;
  autoScroll.current=true;const key=context,requestId=crypto.randomUUID(),fixed=scope.current!;submitting.current=key;
  historyGeneration.current++;setLoadingHistory(false);
  setTurns(previous=>mergeConversationTurns(previous,run));setBusy(true);setError(null);setPending(requestId);setSummaries(null);setShowPrompts(false);setCardPickerOpen(false);
  try{const value=await api.request<AssistantRun>(ASSISTANT_ROOT+(snapshot?'/task-start':'/start'),{...(snapshot?{protocol:TASK_PROTOCOL,mode,...(!queryOnly&&historyJson?{historyJson}:{}),
   focusCardIds:focusCardIds.filter(id=>cards.some(card=>card.id===id)),
   ...(receipt&&selected.length&&selectionEditedIn===context?{preferSelectedEvidence:true}:{}),
   snapshotJson:JSON.stringify(snapshot),analysisSessionId:receipt?.analysisSessionId??draftId.current,expectedAnalysisRevision:receipt?.analysisRevision??0,evidenceRefIds:receipt?selected:[]}:selection()),requestId,question:question.trim(),conversationId:continuation?.conversationId??null,expectedConversationVersion:continuation?.version??0,parentRunId:continuation?.headRunId??null,expectedPolicyRevision:view.revision,
    expectedAccessRevision:view.accessRevision,expectedServiceRevision:effectiveService?.serviceRevision,taskId});
    if(!alive.current||current.current!==key){if(running(value))void fixed.cancel(value).catch(()=>{});return;}
    if(!continuation){setTurns([]);setHasEarlier(false);}
    automatic.current={runId:value.runId,context:key};setRun(value);setPending(null);setQuestion('');setPollState('reading');
    if(value.conversationId){const head={conversationId:value.conversationId,title:continuation?.title||value.question||'分析',version:value.conversationVersion||1,headRunId:value.runId,analysisSessionId:value.analysisSessionId,analysisRevision:value.analysisRevision,updatedAt:new Date().toISOString(),mode};setConversation(head);setConversations(items=>[head,...items.filter(v=>v.conversationId!==head.conversationId)].slice(0,20));}
  }catch(e){if(alive.current&&current.current===key){setError(e);if(e&&typeof e==='object'&&'status'in e)setPending(null);}}
  finally{if(submitting.current===key)submitting.current=null;if(alive.current&&current.current===key)setBusy(false);}
 }
 async function inspectRun(){if(!pending&&!run)return;const key=context;setBusy(true);setError(null);try{
  const value=pending?await api.request<AssistantRun>(ASSISTANT_ROOT+'/status',{requestId:pending}):await service.status(run!);
  if(alive.current&&current.current===key){
   const sameConversation=conversation?.conversationId===value.conversationId;
   if(pending){setQuestion('');if(!sameConversation){setTurns([]);setHasEarlier(false);}}
   setRun(value);setPending(null);
   if(value.conversationId)setConversation({conversationId:value.conversationId,title:(sameConversation&&conversation?.title)||value.question||'分析',version:value.conversationVersion||1,headRunId:value.runId,analysisSessionId:value.analysisSessionId,analysisRevision:value.analysisRevision,updatedAt:new Date().toISOString(),mode:value.mode});
   setPollState('reading');setPollReload(v=>v+1);
  }
 }catch(e){if(alive.current&&current.current===key)setError(e);}finally{if(alive.current&&current.current===key)setBusy(false);}}
 async function stop(){if(!run)return;setBusy(true);setError(null);try{setRun(await service.cancel(run));}catch(e){setError(e);}finally{setBusy(false);}}
 async function checkTurn(item:AssistantRun){const key=context;setBusy(true);setError(null);try{const value=await service.status(item);
  if(alive.current&&current.current===key){setTurns(previous=>mergeConversationTurns(previous,value));if(run?.runId===value.runId)setRun(value);}
 }catch(e){if(alive.current&&current.current===key)setError(e);}finally{if(alive.current&&current.current===key)setBusy(false);}}
 async function preview(){if(!receipt)return;const key=context;setBusy(true);setError(null);try{const value=await api.request<{items:AssistantSource[]}>(ASSISTANT_ROOT+'/summary',{...selection(),question:question.trim(),taskId});if(alive.current&&current.current===key)setSummaries(value.items);}catch(e){if(alive.current&&current.current===key)setError(e);}finally{if(alive.current&&current.current===key)setBusy(false);}}
 const focusedEarlier=!!initialRunId&&run?.runId===initialRunId&&!!conversation&&conversation.headRunId!==initialRunId;
 const active=running(run),locked=busy||running(run)||loadingHistory||!!pending||executionPending;
 const effectiveService=view?.services?.[taskId]??view?.service;
 const taskMismatch=!!continuation&&!!run&&(run.taskId??'analysis')!==taskId;
 const sendBlocker=assistantSendBlocker({busy,active,pending:!!pending||executionPending,loadingHistory,focusedEarlier,taskMismatch,hasReceipt:!!receipt,view,policyError,service:effectiveService,selectedCount:selected.length,question,projectTools:!!snapshot});
 const refreshService=()=>{setError(null);setReload(v=>v+1);};
 const canRefreshService=sendBlocker==='ASSISTANT_POLICY_READ_FAILED'||!!view&&view.policy.enabled&&!effectiveService?.enabled;
 const retryQuestion=(item:AssistantRun)=>{setQuestion(item.question??'');setSummaries(null);composerInput.current?.focus();};
 const review=assistantEditReview(run?.result?.task,run?.result?.answer.gaps);
 const canSelectCards=!!onSelectCardTargets&&!queryOnly&&!focusedEarlier;
 const inlineCardPicker=canSelectCards&&review?.target==='card';
 const targetCards=canSelectCards?cards.filter(card=>!card.historical&&(!cardTargetLabel||cardTargetLabel(card)!==undefined)):[];
 const targetCount=targetCards.filter(card=>focusCardIds.includes(card.id)).length;
 const cardPicker=canSelectCards&&onSelectCardTargets?<AssistantCardPicker cards={targetCards} selected={focusCardIds} en={en} locked={locked}
  groups={Object.fromEntries((snapshot?.frames??[]).map(frame=>[frame.id,frame.title]))}
  label={card=>cardTargetLabel?.(card)??card.title} onSelect={onSelectCardTargets}/>:null;
 async function acknowledgeExecution(){const pending=execution.current;if(!pending)return;setBusy(true);setError(null);try{const value=await api.request<{run:AssistantRun}>(ASSISTANT_ROOT+'/task-ack',{runId:pending.runId,selectedKeys:pending.keys,snapshotJson:JSON.stringify(pending.prepared.snapshot),savedRevision:pending.savedRevision});setTurns(previous=>mergeConversationTurns(previous,value.run));setRun(currentRun=>!currentRun||currentRun.runId===value.run.runId?value.run:currentRun);execution.current=null;setExecutionPending(false);}catch(e){setError(e);}finally{setBusy(false);}}
 async function executeTask(item:AssistantRun,keys:string[]){
  if(!snapshot||!applyTaskRef.current||queryOnly||locked||execution.current||applying.current)return;
  const baseJson=JSON.stringify(snapshot),key=context,fixed=scope.current?.api??api;
  applying.current=true;setBusy(true);setError(null);setOperationFailure(null);
  try{
   const addition=isTaskAddition(item.result?.task,keys);
   if(!addition&&await snapshotDigest(baseJson)!==item.result?.task?.baseDigest)throw new ApiError(409,'ASSISTANT_DRAFT_CHANGED');
   const prepared=await fixed.request<PreparedTask>(ASSISTANT_ROOT+'/task-prepare',{runId:item.runId,selectedKeys:keys,snapshotJson:baseJson,
    ...(addition?{analysisSessionId:receipt?.analysisSessionId??draftId.current,expectedAnalysisRevision:receipt?.analysisRevision??0}:{})});
   if(!alive.current||current.current!==key||!applyTaskRef.current)return;
   if(prepared.alreadyApplied){await checkTurn(item);return;}
   const savedRevision=await applyTaskRef.current(prepared,baseJson);
   execution.current={runId:item.runId,keys,prepared,savedRevision};setExecutionPending(true);await acknowledgeExecution();
  }catch(e){if(alive.current&&current.current===key)setOperationFailure({runId:item.runId,context:key,error:e});}
  finally{applying.current=false;if(alive.current)setBusy(false);}
 }
 useEffect(()=>{const fresh=automatic.current;if(!fresh||!run||fresh.runId!==run.runId||fresh.context!==context||locked||queryOnly||!applyTaskRef.current||!['complete','partial'].includes(run.state))return;automatic.current=null;if(canApplyFreshTask(run.result?.task,true,hasUnsaved))void executeTask(run,[]);},[run?.runId,run?.state,busy,loadingHistory,executionPending]);
 async function taskPage(item:AssistantRun,index:number){setBusy(true);setError(null);try{const value=await api.request<AssistantRun>(ASSISTANT_ROOT+'/task-page',{runId:item.runId,traceIndex:index});setTurns(previous=>mergeConversationTurns(previous,value));if(run?.runId===item.runId)setRun(value);}catch(e){setError(e);}finally{setBusy(false);}}
 const metadataCount=available.filter(card=>selected.includes(card.source!.id)&&['drawing','photo','model3d'].includes(card.kind)).length;
 const activity=assistantRunActivity(run,!!pending,busy,pollState);
 const needsCheck=activity==='unconfirmed'||activity==='paused';
 const defaults=[
  t('基于当前画布生成整体处置建议','Generate an overall response plan from this canvas'),
  snapshot&&!queryOnly?t('加入相关的工程对象','Add the related engineering objects'):t('查找当前故障代码的历史工单','Find historical orders for the current fault code'),
  snapshot&&!queryOnly?t('整理画布布局','Arrange the canvas'):t('梳理现有资料能支持哪些结论和缺口','Review what the evidence supports and what is missing'),
 ];
 const recentPrompts=view?.recentPrompts??[];
 const prompts=Array.from(new Set([...recentPrompts,...defaults])).slice(0,3);
 const composer=<div className="as-composer">
  {activity&&<div className="as-run-status" data-activity={activity} data-waiting={needsCheck||undefined}>
   <span className="as-run-status-marker" aria-hidden="true"/>
   <div className="as-run-status-copy" role="status" aria-atomic="true" id={sendStatusId}><strong>{assistantActivityLabel(activity,en)}</strong>
    {activity==='unconfirmed'&&<small>{t('检查运行可避免重复调用。','Check the run to avoid a duplicate call.')}</small>}
   </div>
   {needsCheck&&<Btn disabled={busy} onClick={()=>void inspectRun()}>{t('检查运行','Check run')}</Btn>}
  </div>}
  {showPrompts&&!question&&!activity&&!focusedEarlier&&<div className="as-prompts" role="group" aria-label={t('常用提示词','Suggested prompts')}>
   <small>{recentPrompts.length?t('近期常用','Frequently used recently'):t('试试这样问','Try asking')}</small>
   {prompts.map(prompt=><button type="button" key={prompt} title={prompt} disabled={locked} onClick={()=>{setQuestion(prompt);setShowPrompts(false);setSummaries(null);composerInput.current?.focus();}}>{displayText(prompt)}</button>)}
  </div>}
  <label className="as-question"><span className="as-visually-hidden">{t('继续提问','Continue the conversation')}</span><textarea ref={composerInput} aria-label={t('向分析助手提问','Ask the analysis assistant')} maxLength={1000} disabled={locked||focusedEarlier} value={question} placeholder={t(queryOnly?'查询本项目工单、工程关系或分析资料…':'查询项目资料，或告诉我如何修改当前画布…',queryOnly?'Ask about project orders, graphs or evidence…':'Find project evidence or edit this canvas…')}
   onCompositionStart={()=>{composing.current=true;}} onCompositionEnd={()=>{composing.current=false;}}
   onKeyDown={event=>{
    if(event.key==='Escape'&&!composing.current)setShowPrompts(false);
    if(event.key!=='Enter'||event.shiftKey||composing.current||event.nativeEvent.isComposing||event.nativeEvent.keyCode===229)return;
    event.preventDefault();if(!event.repeat)void start();
   }} onChange={event=>{setQuestion(event.target.value);setSummaries(null);}}/></label>
  <div className="as-compose-actions">{!queryOnly&&<select className="as-task" aria-label={t('助手任务','Assistant task')} value={taskId} disabled={locked} onChange={e=>{setTaskId(e.target.value as LlmTask);newConversation();}}>{(Object.keys(llmTaskNames) as LlmTask[]).map(id=><option value={id} key={id}>{llmTaskNames[id][en?1:0]}</option>)}</select>}<span className="as-compose-spacer"/>{active?<Btn disabled={busy||run?.state==='cancel_requested'} onClick={()=>void stop()}><Square size={14}/>{t('停止','Stop')}</Btn>:<Btn primary disabled={!!sendBlocker} aria-describedby={sendBlocker?sendStatusId:undefined} onClick={()=>void start()}><Send size={14}/>{t('发送','Send')}</Btn>}</div>
  {!activity&&sendBlocker&&sendBlocker!=='ASSISTANT_QUESTION_REQUIRED'&&<p className="ap-caption" role="status" id={sendStatusId}>{assistantMessage(sendBlocker,en)}{canRefreshService&&<button type="button" disabled={locked} onClick={refreshService}>{t('刷新服务','Refresh service')}</button>}</p>}
  {!activity&&sendBlocker==='ASSISTANT_QUESTION_REQUIRED'&&<span className="as-visually-hidden" id={sendStatusId}>{assistantMessage(sendBlocker,en)}</span>}
  <small>{t('回车发送 · Shift + 回车换行','Enter to send · Shift + Enter for a new line')}{snapshot&&!queryOnly&&t(' · 画布修改可撤销',' · Canvas edits can be undone')}</small></div>;
 const renderTurn=(item:AssistantRun)=><div key={item.runId}><AssistantTurn onOpenSource={key=>{const reference=item.sources.find(s=>s.key===key);if(reference)setSourceView({runId:item.runId,reference});}} queryOnly={queryOnly} run={item} cards={cards}
    cardPicker={item.runId===run?.runId&&inlineCardPicker?cardPicker:undefined}
    onContinueEdit={canSelectCards&&!locked&&(item.runId===run?.runId||item.result?.task?.editReview?.target==='refresh')?()=>retryQuestion(item):undefined} en={en} canAddNote={!queryOnly&&!locked&&canAddNote} canCheck={!locked} onRetry={!locked&&!focusedEarlier?()=>retryQuestion(item):undefined} canTransfer={!locked&&canTransfer&&!snapshot?.workflowOrderId} onTransfer={queryOnly||item.result?.task?undefined:()=>setTransferRun(item)} onCheck={()=>void checkTurn(item)} onFocus={onFocus} onAddNote={text=>{try{onAddNote(text);}catch(e){setError(e);}}}/>
   <AssistantTaskResult hasUnsaved={hasUnsaved} run={item} cards={cards} onLocateCard={onFocus} onHandoff={onHandoff?()=>onHandoff(item):undefined} en={en} locked={locked||executionPending}
    operationFailure={operationFailure?.runId===item.runId&&operationFailure.context===context?assistantMessage(operationFailure.error,en):undefined}
    onRetryAddition={()=>retryQuestion(item)} onExecute={!queryOnly&&onApplyTask?keys=>void executeTask(item,keys):undefined}
    onViewProcessing={(query,trigger,target)=>setProcessingView({runId:item.runId,context,query,trigger,target})}
    onViewCandidate={(candidate,trigger)=>setSourceView({runId:item.runId,candidate,trigger})}
    onPage={index=>void taskPage(item,index)} loadModelUsage={(query,signal)=>api.assistantScope().request<ModelUsagePage>(ASSISTANT_ROOT+'/task-page',{runId:item.runId,modelUsage:query},signal)} onViewScene={(target,trigger)=>setSceneView({target,trigger,workbench:item.result?.task?.mode==='workbench'})} onViewDevice={setDeviceView} onViewDocument={setDocumentView} onViewModel={(target,trigger)=>setModelView({target,trigger,context,workbench:item.result?.task?.mode==='workbench'})} onViewConfiguration={(target,title)=>setConfigurationView({target,title,context,workbench:item.result?.task?.mode==='workbench'})}/></div>;
 const loadEarlier=hasEarlier&&conversation&&<Btn disabled={locked} onClick={()=>void openConversation(conversation.conversationId,true)}>{t('载入更早对话','Load earlier turns')}</Btn>;
 return <div className="as-panel">{snapshot&&<div className="as-scope-heading">
  <span>{t('本项目 · 按需检索','This project · search on demand')}</span>
  {canSelectCards?(inlineCardPicker?
   <span>{t(`已选 ${targetCount} 张操作卡片`,`${targetCount} cards selected for editing`)}</span>:
   <button type="button" className="as-target-toggle" aria-expanded={cardPickerOpen} disabled={locked}
    onClick={()=>setCardPickerOpen(open=>!open)}>{t('选择操作卡片','Select cards to edit')}{targetCount>0?' · '+targetCount:''}<ChevronDown size={13}/></button>):
   <span>{queryOnly?t('查询模式','Query only'):t('只读画布','Read-only canvas')}</span>}
 </div>}<div className="as-toolbar"><button type="button" className="as-context-toggle" aria-expanded={contextOpen} onClick={()=>setContextOpen(v=>!v)}>{t('分析用资料','Materials for analysis')} <b>{selected.length}</b>{!!metadataCount&&<small>{t(`${metadataCount}份仅元数据`,`${metadataCount} metadata only`)}</small>}<ChevronDown size={13}/></button><button type="button" aria-label={t('本画布对话','Conversations for this canvas')} title={t('本画布对话','Conversations for this canvas')} aria-expanded={historyOpen} onClick={()=>setHistoryOpen(v=>!v)}><History size={15}/></button><button type="button" disabled={locked} onClick={newConversation}><Plus size={14}/>{t('新对话','New')}</button></div>
  {historyOpen&&<div className="as-history-tools"><div className="as-conversation"><label>{t('本画布对话','Conversations for this canvas')}<select aria-label={t('当前对话','Current conversation')} disabled={locked} value={conversation?.conversationId??''} onChange={e=>e.target.value?void openConversation(e.target.value):newConversation()}><option value="">{t('新对话','New conversation')}</option>{conversations.map(item=><option key={item.conversationId} value={item.conversationId}>{displayText(item.title)}</option>)}{conversation&&!conversations.some(c=>c.conversationId===conversation.conversationId)&&<option value={conversation.conversationId}>{displayText(conversation.title)}</option>}</select></label></div><div className="as-service"><span>{effectiveService?.provider??'—'} · {effectiveService?.modelId||'—'}</span><Btn disabled={locked} onClick={refreshService}><RefreshCw size={13}/>{t('刷新服务','Refresh service')}</Btn></div></div>}
  <div className="as-scroll" ref={scrollArea} onScroll={e=>{const el=e.currentTarget;autoScroll.current=el.scrollHeight-el.scrollTop-el.clientHeight<60;}}>
  {cardPickerOpen&&!inlineCardPicker&&cardPicker&&<section className="as-edit-review as-picker-section">{cardPicker}</section>}
  {loadingHistory&&<p role="status">{t('读取已保存对话…','Loading saved conversation…')}</p>}
  {contextOpen&&<section className="as-sources">
  <div className="as-section-heading"><h4 id="as-materials-title">{t('提供给助手阅读','Materials the assistant can read')}</h4><span>{t('已勾选','Checked')} {selected.length}</span></div>
  {!!metadataCount&&<p className="as-material-hint">{t(`${metadataCount}份图纸、照片或模型仅提供元数据，不包含原图或几何。`,`${metadataCount} drawing, photo or model sources contain metadata only, without images or geometry.`)}</p>}
  <div className="as-materials" role="group" aria-labelledby="as-materials-title">{available.length?available.map(card=>{
   const key=assistantEvidenceKey(card.source!.id,selected),disabled=active||busy;
   return <label className="as-material-row" data-selected={!!key} data-disabled={disabled} key={card.id}><input type="checkbox" aria-label={displayText(card.title+(card.historical?' · '+t('历史参考','Historical reference'):''))} aria-describedby={'as-material-type-'+card.id} checked={!!key} disabled={disabled} onChange={event=>{
    const checked=event.target.checked, id=card.source!.id;
    setSelected(ids=>checked?[...ids,id]:ids.filter(value=>value!==id));setSelectionEditedIn(context);setSummaries(null);
   }}/><span className="as-material-copy"><span className="as-material-meta" id={'as-material-type-'+card.id}>{key&&<span className="as-evidence-key">{key}</span>}<span>{sourceLabels[card.kind==='model3d'?'model':card.kind]?.[en?1:0]||t('资料','Material')}{card.historical?' · '+t('历史参考','Historical reference'):''}</span></span><strong>{displayText(card.title)}</strong><small>{materialRoles[card.kind==='model3d'?'model':card.kind]?.[en?1:0]}</small></span></label>;
  }):<p>{t('可直接检索本项目，无需先向画布加入资料。','Search the project without first adding a card.')}</p>}</div>
  <Btn disabled={!receipt||!selected.length||busy||active} onClick={()=>void preview()}>{t('查看拟发送摘要','Preview outgoing summaries')}</Btn>
  {summaries&&<details open className="as-summaries"><summary>{t('摘要预览 · 未调用模型','Summary preview · no model call')}</summary>{summaries.map(row=><p key={row.key}><strong>{row.key} · {sourceLabels[row.kind]?.[en?1:0]}</strong><span>{displayText(row.summary)}</span></p>)}<AssistantRetrieval sources={summaries} cards={cards} en={en} onFocus={onFocus}/></details>}
  <AssistantGraph service={service} cards={available} receipt={receipt} en={en} onFocus={onFocus}/>
  </section>}
  <div className="as-transcript">{snapshot&&!queryOnly?<>
   {(earlierTurns.length>0||hasEarlier)&&<details className="as-previous-turns" key={conversation?.conversationId}>
    <summary>{t('之前的对话','Earlier turns')}</summary>{loadEarlier}{earlierTurns.map(renderTurn)}
   </details>}
   {latestTurn&&renderTurn(latestTurn)}
  </>:<>{loadEarlier}{transcript.map(renderTurn)}</>}</div>
  {deviceView&&<AssistantDeviceMaterials api={api} target={deviceView} en={en} onClose={()=>setDeviceView(null)}/>}
  {!modelInfoEditing&&modelView?.context===context&&<AssistantModelViewer key={context+':'+modelView.target.modelVersionId}
    api={api} target={modelView.target} en={en} infoReceipt={modelInfoReceipt} onClose={()=>setModelView(null)}
    onCloseAutoFocus={event=>{if(modelView.trigger.isConnected){event.preventDefault();if(!modelView.trigger.closest('[hidden]'))modelView.trigger.focus();}}}
    onEdit={!queryOnly&&modelView.workbench?onEditModelInfo:undefined}/>}
  {configurationView?.context===context&&<AssistantEquipmentConfiguration api={api} key={context+':'+configurationView.target.configurationId} target={configurationView.target} title={displayText(configurationView.title)} en={en} onClose={()=>setConfigurationView(null)}
    onEdit={!queryOnly&&configurationView.workbench&&onEditEquipment?target=>{setConfigurationView(null);onEditEquipment(target);}:undefined}/>}
  {processingView?.context===context&&<AssistantProcessingTasks key={processingView.runId} api={api} runId={processingView.runId}
   initialQuery={processingView.query} initialTarget={processingView.target} trigger={processingView.trigger}
   en={en} onClose={()=>setProcessingView(null)} onViewDocument={setDocumentView}/>}
  {documentView&&<FixedDocumentPreview api={api} item={documentView} en={en} onClose={()=>setDocumentView(null)}/>}
  {sceneView&&<AssistantSceneViewer api={api} target={sceneView.target} en={en} onClose={()=>setSceneView(null)}
    onCloseAutoFocus={event=>{if(sceneView.trigger?.isConnected){event.preventDefault();sceneView.trigger.focus();}}}
    onEdit={!queryOnly&&sceneView.workbench?onEditScene:undefined}/>}
  {sourceView&&<AssistantSourceViewer api={api} {...sourceView} en={en} onClose={()=>setSourceView(null)}/>}
  {!queryOnly&&transferRun&&<AssistantWorkOrderDialog key={`${context}:${transferRun.runId}`} api={api} run={transferRun} cards={cards} en={en} preferredOrderId={preferredOrderId} faultCode={faultCode} enabled={canTransfer&&!locked} onClose={()=>setTransferRun(null)} onOpenOrder={onOpenOrder} onFocus={onFocus}/>}
  {focusedEarlier&&<p className="ap-caption">{t('正在查看工单采纳的历史轮次。','Viewing the historical turn adopted by the work order.')}<Btn disabled={locked} onClick={()=>void openConversation(conversation!.conversationId)}>{t('打开完整对话后继续','Open full conversation to continue')}</Btn></p>}
  {conversation&&!continuation&&!focusedEarlier&&<p className="ap-caption">{t('正在查看存档。发送后将在当前界面开启新对话。','Viewing an archive. Sending starts a conversation in this workspace.')}</p>}
  {executionPending&&<div role="status"><p>{t('草稿已应用，正在等待服务端执行回执；不会重复修改画布。','Draft applied; waiting for the server receipt. Changes will not be repeated.')}</p><Btn disabled={busy} onClick={()=>void acknowledgeExecution()}>{t('核对执行回执','Check execution receipt')}</Btn></div>}
  {!!error&&<div><p role="alert">{assistantMessage(error,en)}</p>{run&&!activity&&<><p className="ap-caption">{t('可检查本次运行，读取已保存的回执。','Check this run to read its saved receipt.')}</p><Btn disabled={busy} onClick={()=>void inspectRun()}>{t('检查运行','Check run')}</Btn></>}</div>}
  </div>
  {!queryOnly&&snapshot?.workflowOrderId&&question.trim()&&onOpenOrder&&canTransfer&&
    <Btn disabled={locked||busy} onClick={()=>onOpenOrder(snapshot.workflowOrderId!,question.trim())}>
      {t('把输入填入工单记录','Use input as a work order record')}
    </Btn>}
  {composer}
 </div>;
}
