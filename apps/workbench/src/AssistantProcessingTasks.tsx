import {useEffect,useMemo,useState} from 'react';
import {ExternalLink} from 'lucide-react';
import {ApiError,failureMessage,type WorkbenchApi} from './api';
import {ASSISTANT_ROOT} from './assistantApi';
import type {TaskCandidate} from './assistantTasks';
import {displayText} from './displayText';
import type {FixedDocumentTarget} from './FixedDocumentPreview';
import {Btn,Modal} from './Primitives';
import {processingTaskLink,type NativeProcessingTarget} from './ontobaseLinks';

const processingLabels:Record<string,[string,string]>={
 drawing_batch:['图纸处理批次','Drawing processing batch'],drawing_recognition:['图纸识别','Drawing recognition'],
 drawing_import:['图纸导入','Drawing import'],document_batch:['资料导入批次','Document import batch'],
 document_source:['原文处理','Source processing'],document_generation:['知识生成','Knowledge generation'],
 photo:['照片关联','Photo association'],knowledge_import:['知识导入','Knowledge import'],knowledge_release:['知识发布','Knowledge release'],
 queued:['排队中','Queued'],running:['处理中','Running'],awaiting_input:['等待输入','Awaiting input'],completed:['处理已完成','Processing complete'],
 failed:['处理失败','Processing failed'],cancelled:['已取消','Cancelled'],unknown:['状态待确认','Status unconfirmed'],
 not_formed:['结果尚未形成','Result unavailable'],applied:['已应用','Applied'],pending_review:['结果待复核','Result pending review'],
 available:['结果可查看','Result available'],source_ready:['原文已准备','Source ready'],published:['已发布','Published'],
 superseded:['已被新版本替代','Superseded'],withdrawn:['已撤回','Withdrawn'],
};

export type ProcessingTarget={kind:string;id:string};
type Row=Pick<TaskCandidate,'title'|'identifier'|'documentPreview'|'completedUnits'|'totalUnits'>&{
 processingKind:string;state:string;resultState:string;submittedAt?:string;updatedAt?:string;completedAt?:string;
 processingTarget?:NativeProcessingTarget;
};
type Cursor={cursor:number;boundary:string|null};
type QueuePage={items:Row[];cursor:number;nextCursor:number|null;nextBoundary:string|null};
type View={query:string;pages:Cursor[];target?:ProcessingTarget};
const FIRST:Cursor={cursor:0,boundary:null};

export function ProcessingStatus({row,en}:{row:TaskCandidate|Row;en:boolean}){
 const label=(value?:string)=>processingLabels[value??'']?.[en?1:0];
 return <><small>{label(row.processingKind)}</small>
  <p>{label(row.state)} · {label(row.resultState)}{row.totalUnits!==undefined?' · '+row.completedUnits+'/'+row.totalUnits:''}</p></>;
}

export function AssistantProcessingTasks({api,runId,initialQuery,initialTarget,trigger,en,onClose,onViewDocument}:{
 api:WorkbenchApi;runId:string;initialQuery:string;initialTarget?:ProcessingTarget;trigger:HTMLButtonElement;en:boolean;
 onClose:()=>void;onViewDocument:(target:FixedDocumentTarget)=>void;
}){
 const t=(zh:string,english:string)=>en?english:zh;
 const scoped=useMemo(()=>api.assistantScope(),[api,runId]);
 const [query,setQuery]=useState(initialQuery);
 const [view,setView]=useState<View>({query:initialQuery,pages:[FIRST],target:initialTarget});
 const [response,setResponse]=useState<{view:View;value:Row|QueuePage}|null>(null);
 const [failure,setFailure]=useState<{view:View;error:unknown}|null>(null);
 useEffect(()=>{
  const controller=new AbortController();
  const body=view.target?{processingTask:view.target}:{processingTasks:{query:view.query,...view.pages[view.pages.length-1]}};
  void scoped.request<Row|QueuePage>(ASSISTANT_ROOT+'/task-page',{runId,...body},controller.signal).then(value=>{
   if(!controller.signal.aborted)setResponse({view,value});
  }).catch(error=>{if(!controller.signal.aborted)setFailure({view,error});});
  return ()=>controller.abort();
 },[scoped,runId,view]);
 const value=response?.view===view?response.value:null;
 const error=failure?.view===view?failure.error:null;
 const page=value&&'items' in value?value:null, row=value&&'identifier' in value?value:null;
 const nativeLink=row&&processingTaskLink(row.processingTarget,row.identifier);
 const changed=error instanceof ApiError&&error.code==='PROCESSING_TASK_LIST_CHANGED';
 function search(){setView({query:query.trim(),pages:[FIRST]});}
 return <Modal title={view.target?t('任务最新状态','Current task status'):t('资料处理任务','Processing tasks')}
  description={t('查看本项目在 OntoBase 中的处理任务和结果状态','View this project’s OntoBase processing and result statuses')}
  onClose={onClose} onCloseAutoFocus={event=>{event.preventDefault();if(trigger.isConnected)trigger.focus();}}>
  <section className="as-processing-browser" aria-busy={!value&&!error}>
   {view.target?<Btn onClick={()=>setView({...view,target:undefined})}>{t('返回任务列表','Back to tasks')}</Btn>:
    <form className="as-usage-filters" onSubmit={event=>{event.preventDefault();search();}}>
     <label>{t('资料名称','Material name')}<input maxLength={200} value={query} onChange={e=>setQuery(e.currentTarget.value)}/></label>
     <Btn type="submit">{t('搜索','Search')}</Btn>
    </form>}
   {!value&&!error&&<p role="status">{t('正在查询 OntoBase…','Reading from OntoBase…')}</p>}
   {!!error&&<div role="alert" className="as-usage-error">
    <span>{changed?t('翻页期间任务顺序已变化，请从第一页查看。','The queue order changed. Reload from the first page.'):failureMessage(error,en?'en':'zh')}</span>
    <Btn onClick={()=>changed?search():setView({...view})}>{changed?t('回到第一页','Reload first page'):t('重新读取','Retry')}</Btn>
   </div>}
   {page&&<>
    <small role="status">{t('第 '+view.pages.length+' 页','Page '+view.pages.length)}</small>
    {!page.items.length&&<p>{t('本页没有可查看的匹配任务。','No available matching tasks on this page.')}</p>}
    {page.items.map(item=><article className="as-processing-row" key={item.processingKind+':'+item.identifier}>
     <div><strong>{displayText(item.title)}</strong><ProcessingStatus en={en} row={item}/></div>
     <Btn aria-label={t('查看最新状态','View current status')+' · '+displayText(item.title)}
      onClick={()=>setView({...view,target:{kind:item.processingKind,id:item.identifier}})}>{t('查看最新状态','View current status')}</Btn>
    </article>)}
    <div className="as-usage-pager" role="group" aria-label={t('任务翻页','Task pages')}>
     <Btn disabled={view.pages.length===1} onClick={()=>setView({...view,pages:view.pages.slice(0,-1)})}>{t('上一页','Previous')}</Btn>
     <Btn disabled={page.nextCursor===null} onClick={()=>{if(page.nextCursor!==null)setView({...view,pages:[...view.pages,{cursor:page.nextCursor,boundary:page.nextBoundary}]});}}>{t('下一页','Next')}</Btn>
    </div>
   </>}
   {row&&<article className="as-processing-detail">
    <strong>{displayText(row.title)}</strong><ProcessingStatus en={en} row={row}/>
    <dl>{([[t('提交时间','Submitted'),row.submittedAt],[t('最近更新','Last updated'),row.updatedAt],
     [t('完成时间','Completed'),row.completedAt]] as const).map(([label,stamp])=>stamp&&
      <div key={label}><dt>{label}</dt><dd><time dateTime={stamp}>{new Date(stamp).toLocaleString(en?'en-GB':'zh-CN')}</time></dd></div>)}</dl>
    {row.documentPreview&&<Btn onClick={()=>onViewDocument(row.documentPreview!)}>{t('查看固定原文','View fixed source')}</Btn>}
    {nativeLink&&<a className="ov-btn" href={nativeLink} target="_blank" rel="noopener noreferrer">
     <ExternalLink size={14}/>{t('在 OntoBase 处理中心打开','Open in OntoBase Processing Center')}</a>}
   </article>}
  </section>
 </Modal>;
}
