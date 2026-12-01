import {displayText} from './displayText';
import {lazy,memo,Suspense,useEffect,useState} from 'react';
import {ChevronUp,ExternalLink,RefreshCw} from 'lucide-react';
import {Btn,IconBtn} from './Primitives';
import {WorkOrderProgressDialog} from './WorkOrderProgressDialog';
import {HistoricalWorkOrder} from './HistoricalWorkOrder';
import {WorkOrderRecords} from './WorkOrderRecords';
import {WorkOrderAttachmentView} from './WorkOrderAttachments';
import {WorkOrderAnalysisView} from './WorkOrderAnalysisView';
import type {FixedAttachment} from './workOrderWorkflow';
import {WorkOrderPhotoViewport} from './WorkOrderPhotoViewport';
import {objectCategory,objectLocationLabel} from './objectCatalog';
import {trendDomain,trendSegments,type SimulatedTrend} from './simulatedAlarms';
import {AnalysisSources,type EvidenceDetail,type EvidenceSource,type SourceAnchor,type Recommendation} from './analysisSources';
import type {CanvasCard,CardView,ImageView,ModelView} from './analysisCanvas';
import {ApiError,type WorkbenchApi} from './api';
import type {ProjectModelVersion} from './resourceTypes';
import type {FixedDocument} from './equipmentApi';
import './workOrders.css';
import './dataAlarms.css';
import './analysisMaterials.css';
const ModelCard=lazy(()=>import('./AnalysisModelCard').then(module=>({default:module.AnalysisModelCard})));
const EvidenceViewer=lazy(()=>import('./AnalysisEvidenceViewer').then(module=>({default:module.AnalysisEvidenceViewer})));
export const materialNames={object:'工程对象',drawing:'图纸',document:'文档',photo:'照片',model3d:'三维模型',trend:'趋势',alarm:'故障报警',work_order:'工单',analysis:'分析记录'};
export function AnalysisTrend({trends,en,cursor,onCursor}:{trends:SimulatedTrend[];en:boolean;cursor?:number|null;onCursor?:(value:number|null)=>void}){
  const [localCursor,setLocalCursor]=useState<number|null>(null),position=cursor===undefined?localCursor:cursor;
  const domain=trendDomain(trends),first=trends[0],span=first?Date.parse(first.timeTo)-Date.parse(first.timeFrom):0;
  const markers=first?.dataset?[30,150].map(second=>(Date.parse(first.dataset!.timeFrom)+second*1000-Date.parse(first.timeFrom))/span).filter(value=>value>=0&&value<=1):[];
  const change=(value:number|null)=>{setLocalCursor(value);onCursor?.(value);};
  return <div className="ac-trend" data-canvas-inner>
    <svg className="da-chart" viewBox="0 0 720 225" role="img" aria-label={en?'Trends with quality gaps':'趋势对照，保留质量断点'}
      onPointerMove={event=>{const rect=event.currentTarget.getBoundingClientRect();change(Math.max(0,Math.min(1,((event.clientX-rect.left)/rect.width*720-40)/640)));}} onPointerLeave={()=>change(null)}>
      <line x1="40" y1="30" x2="40" y2="190"/><line x1="40" y1="190" x2="680" y2="190"/>
      <text x="34" y="35" textAnchor="end">{domain[1].toFixed(1)}</text><text x="34" y="190" textAnchor="end">{domain[0].toFixed(1)}</text>
      {trends.flatMap((row,index)=>trendSegments(row,domain,row.unit==='1').map((points,part)=><polyline key={`${index}:${part}`} points={points} data-series={index}/>))}
      {markers.map((value,i)=><line key={i} className="da-cursor" x1={40+value*640} x2={40+value*640} y1="25" y2="190"/>)}
      {position!==null&&<line className="ac-trend-cursor" x1={40+position*640} x2={40+position*640} y1="25" y2="190"/>}
      <text x="40" y="215">0 s</text><text x="680" y="215" textAnchor="end">{Math.round(span/1000)} s</text>
    </svg><small>{en?'Alarm occurrence / recovery · Quality gaps are not interpolated':'虚线为发生/恢复 · 质量异常处保持断点'}</small>
    {trends.map((trend,i)=>{const time=Date.parse(trend.timeFrom)+(Date.parse(trend.timeTo)-Date.parse(trend.timeFrom))*(position||0),sample=position===null?null:trend.samples.reduce<(typeof trend.samples)[number]|null>((best,item)=>!best||Math.abs(Date.parse(item.sourceTime)-time)<Math.abs(Date.parse(best.sourceTime)-time)?item:best,null);
      return <p key={i} data-series={i}>{en?trend.metricId:({sensor_temperature:'传感器温度',reference_temperature:'独立参照温度',supply_voltage:'供电电压',device_feedback:'状态反馈',overcurrent:'过流信号'} as Record<string,string>)[trend.metricId]||trend.metricId} · {trend.unit==='degC'?'°C':trend.unit}{sample&&<output> · {sample.value??'—'} · {sample.quality} · {new Date(sample.sourceTime).toLocaleTimeString(en?'en-GB':'zh-CN',{timeZone:'UTC'})} UTC</output>}<br/><small>{trend.timeFrom} — {trend.timeTo} · UTC</small></p>;})}
  </div>;
}
type Props={card:CanvasCard;sources:AnalysisSources;en:boolean;active:boolean;onActivate:()=>void;onDeactivate:()=>void;onOpen:()=>void;onRelated?:(value:EvidenceSource)=>void;onPage?:(page:number,value:EvidenceSource)=>void;onTrend?:(id:string,value:SimulatedTrend)=>void;onAvailability?:(id:string,state:string)=>void;full?:boolean;viewOnly?:boolean;onView?:(view:CardView)=>void;cursor?:number|null;onCursor?:(value:number|null)=>void;anchor?:SourceAnchor|null;onAddMaterial?:(item:Recommendation)=>void;onUpdateWorkOrder?:(item:Recommendation)=>Promise<boolean>;
  onRecommendPhotos?:(entityUid:string,title:string)=>void;onAdoptDocumentVersion?:(source:EvidenceSource,version:FixedDocument,page:number)=>Promise<boolean>};
const refKey=(card:CanvasCard)=>card.source?.id+':'+card.source?.revision;
const FIXED_ACCESS_CHECK_MS=15000;
export const AnalysisSourceCard=memo(function AnalysisSourceCard({card,sources,en,active,onActivate,onDeactivate,onOpen,onRelated,onPage,onTrend,onAvailability,onView,cursor,onCursor,anchor,onAddMaterial,onUpdateWorkOrder,onRecommendPhotos,onAdoptDocumentVersion,full=false,viewOnly=false}:Props){
  const [detail,setDetail]=useState<EvidenceDetail|null>(null),[image,setImage]=useState<{url:string;original:boolean}|null>(null),[error,setError]=useState(false),[retry,setRetry]=useState(0),[slow,setSlow]=useState(false),[authorized,setAuthorized]=useState(''),[cancelled,setCancelled]=useState(false);
  const [original,setOriginal]=useState(false),[imagePending,setImagePending]=useState(false),[progressOpen,setProgressOpen]=useState(false);
  const [imageError,setImageError]=useState(false),[imageRetry,setImageRetry]=useState(0);
  const [orderAttachment,setOrderAttachment]=useState<FixedAttachment|null>(null),[orderBasis,setOrderBasis]=useState(false);
  useEffect(()=>{setProgressOpen(false);setOrderAttachment(null);setOrderBasis(false);},[refKey(card)]);
  const authorizationKey=refKey(card)+':'+active+':'+retry;
  const ref=card.source!;
  const fullPhoto=full&&card.kind==='photo';
  const inlinePhoto=!full&&card.kind==='photo';
  const checkFixedAccess=full&&['document','drawing','work_order'].includes(card.kind)
    &&detail?.availability==='available'&&authorized===authorizationKey;
  useEffect(()=>sources.observeUnavailable(ref,value=>{
    setDetail(value);setImage(null);setOrderAttachment(null);setOrderBasis(false);setProgressOpen(false);
    onAvailability?.(ref.id,value.availability);
  }),[sources,ref.id,ref.revision]);
  useEffect(()=>{
    if(!checkFixedAccess)return;
    let checking=false;
    const check=()=>{
      if(checking||document.hidden)return;
      checking=true;
      void sources.detail(ref).catch(()=>{}).finally(()=>{checking=false;});
    };
    const timer=window.setInterval(check,FIXED_ACCESS_CHECK_MS);
    document.addEventListener('visibilitychange',check);
    return()=>{window.clearInterval(timer);document.removeEventListener('visibilitychange',check);};
  },[sources,ref.id,ref.revision,checkFixedAccess]);
  useEffect(()=>{let live=true;setDetail(null);setAuthorized('');setImage(null);setError(false);setSlow(false);setCancelled(false);setImagePending(false);setImageError(false);
    const timer=setTimeout(()=>{if(live)setSlow(true);},3000);
    void sources.detail(ref,active&&card.kind==='photo').then(value=>{if(live){setDetail(value);setAuthorized(authorizationKey);onAvailability?.(ref.id,value.availability);if(value.source?.samples)onTrend?.(card.id,value.source as SimulatedTrend);}}).catch(()=>{if(live){setError(true);onAvailability?.(ref.id,'unavailable');}}).finally(()=>clearTimeout(timer));
    return()=>{live=false;clearTimeout(timer);};
  },[sources,ref.id,ref.revision,retry,active,card.kind]);
  useEffect(()=>{let live=true;const abort=new AbortController();if(cancelled||authorized!==authorizationKey||!active||detail?.availability!=='available'||!['photo','drawing','document'].includes(card.kind)||full&&['drawing','document'].includes(card.kind))return;
    setImagePending(true);setImageError(false);setSlow(false);
    const timer=setTimeout(()=>{if(live)setSlow(true);},3000);
    void sources.file(ref,detail.source,abort.signal,card.kind==='photo'&&!original?'preview':'original',undefined,fullPhoto?'foreground':'background',
      card.kind==='photo'?{ticket:detail.photoTicket}:undefined)
      .then(url=>{if(live)setImage({url,original});})
      .catch(problem=>{
        if(!live)return;
        if(!fullPhoto){setError(true);return;}
        if(problem instanceof ApiError&&[401,403,404,409,410].includes(problem.status)){
          const availability=problem.status===401||problem.status===403?'restricted':'changed';
          setImage(null);setDetail({...detail,availability,reason:problem.code});onAvailability?.(ref.id,availability);
        }else setImageError(true);
      }).finally(()=>{clearTimeout(timer);if(live){setImagePending(false);setSlow(false);}});
    return()=>{live=false;abort.abort();clearTimeout(timer);};
  },[active,sources,detail,ref.id,retry,card.kind,authorized,authorizationKey,cancelled,full,original,imageRetry]);
  function cancelImage(){setCancelled(true);setImagePending(false);setSlow(false);}
  function retryImage(){
    if(fullPhoto){setCancelled(false);setImageError(false);setImageRetry(value=>value+1);}
    else setRetry(value=>value+1);
  }
  const value=detail?.source;
  const unavailableReason=card.kind==='photo'&&detail?.reason==='SOURCE_CHANGED'
    ?(en?'The saved photo source has changed.':'照片来源已变化，无法读取保存时的照片。'):detail?.reason;
  if(error||detail&&detail.availability!=='available')return <div className="ac-source-state" role="status"><strong>{detail?.availability==='restricted'?(en?'Access removed':'资料访问已撤销'):(en?'Source temporarily unavailable':'资料暂时不可用')}</strong><small>{displayText(unavailableReason)}</small><Btn onClick={()=>setRetry(v=>v+1)}><RefreshCw size={13}/>{en?'Retry':'重试'}</Btn></div>;
  if(!value)return <div className="ac-source-state" role="status">{slow?(en?'The source is slow. You can continue with other cards.':'来源读取较慢，可继续操作其他卡片。'):(en?'Loading source…':'正在读取资料…')}<Btn onClick={()=>setRetry(v=>v+1)}>{en?'Retry':'重新读取'}</Btn></div>;
  if(full&&['drawing','document'].includes(card.kind))return <Suspense fallback={<p role="status">{en?'Loading viewer…':'正在载入查看器…'}</p>}><EvidenceViewer key={refKey(card)} card={card} source={value} sources={sources} en={en}
    anchor={anchor} onAdd={onAddMaterial} onRecommendPhotos={onRecommendPhotos} onAdoptVersion={viewOnly?undefined:onAdoptDocumentVersion}/></Suspense>;
  const asset=['photo','drawing','document'].includes(card.kind);
  const photoLocationChanged=card.kind==='photo'&&value.anchorUnavailableReason==='PHOTO_LOCATION_CHANGED';
  const selector=photoLocationChanged?(value.currentPhotoSelector??null):(anchor?.selector??value.selector??null);
  const locationNote=selector
    ?(en?'Current annotation · Location needs review':'当前标注 · 位置待核对')
    :(en?'Saved photo · Location needs review':'保存时的照片 · 位置标注待核对');
  const imageStatus=cancelled?(en?'Loading cancelled':'已取消加载'):imageError?(en?'Image could not load':'图片读取失败'):
    slow?(en?'Image transfer is slow.':'图片传输较慢。'):
    original?(en?'Loading full resolution…':'正在加载原尺寸图片…'):(en?'Loading image…':'正在载入图片…');
  return <div className={`ac-source ac-source-${card.kind}`} data-canvas-inner>
    {(!viewOnly||fullPhoto)&&<div className="ac-source-toolbar"><small>{card.historical?(en?'Historical reference':'历史参考'):en?'Fixed source':'固定来源'}{value.versionNumber?' · v'+value.versionNumber:''}</small>
      {fullPhoto&&<Btn onClick={()=>{setCancelled(false);setImageError(false);setOriginal(v=>!v);}}>{original?(en?'Fast preview':'快速预览'):(en?'Full resolution':'查看原尺寸')}</Btn>}
      {!full&&<div className="ac-preview-controls">{active&&<IconBtn label={displayText((en?'Collapse preview: ':'收起预览：')+card.title)} onClick={onDeactivate}><ChevronUp size={14}/></IconBtn>}<Btn onClick={onOpen}><ExternalLink size={13}/>{en?'Expand':'展开查看'}</Btn></div>}</div>}
    {card.kind==='photo'&&<small>{photoLocationChanged?locationNote:
      value.sourceType==='project_document'?(en?'Project photo · no object location claimed':'项目照片 · 未声明对象定位'):value.photoPurpose==='field_record'?(en?'Device field photo':'本机现场照片'):(en?'Shared object location photo':'共享对象定位照片')}</small>}
    {fullPhoto&&image&&(imagePending||cancelled||imageError)&&<div className="ac-source-toolbar">
      <small role="status">{imageStatus}</small>
      {imagePending?<Btn onClick={cancelImage}>{en?'Cancel':'取消加载'}</Btn>:<Btn onClick={retryImage}>{en?'Retry image':'重试图片'}</Btn>}
    </div>}
    {card.kind==='model3d'&&anchor?.referenceKind&&<p className="ac-reference-notice" role="status">{anchor.referenceKind==='name_candidate'?(en?'Viewing a matching-name candidate; no active object binding is established.':'当前查看同名构件候选，尚未建立该对象的有效绑定。'):(en?'Viewing a historical binding from a recycled scene.':'当前按回收站场景中的历史绑定定位，仅作参考。')}</p>}
    {card.kind==='object'&&<><strong>{displayText(value.item?.displayName||card.title)}</strong><p>{value.item?.identifiers?.filter(i=>i.role==='primary').map(i=>i.value).join(' · ')}</p>
      <p>{en?'Engineering category':'工程分类'}：{objectCategory({objectKind:value.item?.objectKind||'unknown',classification:value.item?.classification},en?'en':'zh')}</p>
      <p><small>{en?'Object scope':'对象范围'}：{value.item?.objectScope==='definition'?(en?'Project definition':'项目定义'):value.item?.objectScope==='installation'?(en?'Installed object':'安装对象'):value.item?.objectScope==='unclassified'?(en?'Definition / installation scope not specified':'定义/安装范围未标注'):value.item?.objectScope||'—'}</small></p>
      {onRelated&&<Btn onClick={()=>onRelated(value)}>{en?'Related materials':'推荐相关资料'}</Btn>}</>}
    {card.kind==='alarm'&&<><span className="ad-badge">{en?'Test alarm':'测试报警'}</span><p>{displayText(value.dataset?.presetCause)}</p><dl>{value.items?.map(row=><div key={row.sourceRevision}><dt>{row.state==='active'?(en?'Occurred':'发生'):(en?'Recovered':'恢复')}</dt><dd>{new Date(row.sourceTime).toLocaleString(en?'en-GB':'zh-CN')} · {en?row.severity:row.severity==='critical'?'严重':'警告'}</dd></div>)}</dl></>}
    {card.kind==='trend'&&value.samples&&<><span className="ad-badge">{en?'Test data · fixed window':'测试数据 · 固定时间窗'}</span><AnalysisTrend trends={[value as SimulatedTrend]} en={en} cursor={cursor} onCursor={onCursor}/></>}
    {progressOpen&&card.kind==='work_order'&&<WorkOrderProgressDialog api={sources.api} before={value} en={en} keepHistory={!!card.historical} canLoad={!!onUpdateWorkOrder} onLoad={onUpdateWorkOrder} onClose={()=>setProgressOpen(false)}/>}
    {card.kind==='work_order'&&<>
      {!viewOnly&&<Btn onClick={()=>setProgressOpen(true)}>{en?'Order progress':'工单进展'}</Btn>}
      {value.workflow&&value.orderId&&value.orderRevision&&value.snapshotSha256?<WorkOrderRecords
        key={value.orderId+':'+value.orderRevision} orderId={value.orderId} revision={value.orderRevision}
        state={value.state||''} workflow={value.workflow} simulated={value.sourceKind==='simulated'}
        en={en} compact={!full} onOpenAttachment={full?setOrderAttachment:undefined}/>:
        <HistoricalWorkOrder source={value} en={en} full={full}/>}
      {full&&value.workflow?.attachments.filter(item=>!item.recordId).map(item=><Btn key={item.attachmentId}
        onClick={()=>setOrderAttachment(item)}>{displayText(item.title)} · v{item.versionNumber}</Btn>)}
      {full&&value.workflow?.adoptedAnalysis&&<Btn onClick={()=>setOrderBasis(true)}>
        {en?'Analysis used for treatment':'当时的处置依据'} · r{value.workflow.adoptedAnalysis.analysisRevision}</Btn>}
      {orderAttachment&&value.orderId&&value.orderRevision&&value.snapshotSha256&&<WorkOrderAttachmentView
        api={sources.api} order={{orderId:value.orderId,orderRevision:value.orderRevision,snapshotSha256:value.snapshotSha256}}
        item={orderAttachment} en={en} onClose={()=>setOrderAttachment(null)}/>}
      {orderBasis&&value.workflow?.adoptedAnalysis&&<WorkOrderAnalysisView api={sources.api}
        fixed={value.workflow.adoptedAnalysis} en={en} canShare={false} canEdit={false} onClose={()=>setOrderBasis(false)}/>}
    </>}
    {viewOnly&&card.kind==='document'&&<small>{en?'Page ':'第'}{value.pageNumber||1}{en?'':'页'} / {value.pageCount||1}</small>}
    {!viewOnly&&card.kind==='document'&&<label className="ac-page">{en?'Page':'页码'}<input type="number" min={1} max={value.pageCount||1} aria-label={en?'Document page':'文档页码'} value={value.pageNumber||1} onChange={event=>{const page=Number(event.target.value);if(page>=1&&page<=(value.pageCount||1))onPage?.(page,value);}}/><span>/ {value.pageCount}</span>{value.newerVersionAvailable&&<small>{en?'Newer version available; this card retains its selected version.':'已有新版，此卡保持所选版本。'}</small>}</label>}
    {!viewOnly&&card.kind==='document'&&!!value.outline?.length&&<select aria-label={en?'Document section':'文档章节'} value={value.outline.find(row=>row.page===value.pageNumber)?.page||''} onChange={event=>onPage?.(Number(event.target.value),value)}><option value="" disabled>{en?'Go to section':'定位章节'}</option>{value.outline.map((row,i)=><option key={i} value={row.page}>{displayText(row.title)}</option>)}</select>}
    {!active&&card.kind==='drawing'&&<small>{en?'Objects, ports and drawing references':'展开查看对象、端口与图纸引用'}</small>}{!active&&card.kind==='document'&&<small>{value.knowledgeNodeId?(en?'Published knowledge graph and source evidence':'已发布知识图谱与对应原文'):(en?'Document pages and knowledge graph':'展开查看全文、目录与知识图谱')}</small>}
    {card.kind==='photo'&&active&&!value.selector&&!photoLocationChanged&&(!inlinePhoto||value.sourceType!=='project_document')&&<small>{en?'Whole image; no object region provided':'显示整图；来源未提供对象区域'}</small>}
    {asset&&(active?(image?<div className="ac-photo-view"><WorkOrderPhotoViewport embedded key={ref.id+':'+image.original}
      showControls={!inlinePhoto} focusZoom={card.kind==='photo'?undefined:null} focusFraction={full ? .35 : .2}
      initialView={anchor||viewOnly&&!full?undefined:card.view as ImageView|undefined} onViewChange={viewOnly?undefined:onView}
      image={image.url} decodedImage={sources.decodedImage(image.url)}
      selector={selector} label={displayText(card.title)}
      regionLabel={card.kind==='photo'?objectLocationLabel(value.item,en?'en':'zh'):undefined} en={en} onError={()=>setError(true)}/></div>
      :<div className="ac-source-state" role="status">{imageStatus}<Btn onClick={retryImage}>{en?'Retry':'重试'}</Btn>{!cancelled&&!imageError&&<Btn onClick={cancelImage}>{en?'Cancel':'取消加载'}</Btn>}</div>)
      :<Btn className="ac-open-media" onClick={onActivate}>{en?'Open '+materialNames[card.kind]:'打开'+materialNames[card.kind]}</Btn>)}
    {card.kind==='model3d'&&(active?<Suspense fallback={<p role="status">{en?'Loading viewer…':'正在载入查看器…'}</p>}><ModelCard full={full} componentKeys={anchor?.componentKeys} minimal={viewOnly&&!full} api={sources.api as WorkbenchApi} version={value as ProjectModelVersion} en={en} initialView={anchor?undefined:card.view as ModelView|undefined} onView={onView}/></Suspense>:<><p>{displayText(value.displayName||card.title)}</p><Btn onClick={onActivate}>{en?'Activate 3D':'启用三维查看'}</Btn></>)}
  </div>;
},(a,b)=>a.card.id===b.card.id&&a.card.kind===b.card.kind&&a.card.title===b.card.title&&a.card.historical===b.card.historical&&a.viewOnly===b.viewOnly
  &&a.card.source?.id===b.card.source?.id&&a.card.source?.revision===b.card.source?.revision&&a.sources===b.sources&&a.en===b.en&&a.active===b.active&&a.full===b.full&&a.cursor===b.cursor&&a.anchor===b.anchor&&!!a.onAddMaterial===!!b.onAddMaterial&&a.onUpdateWorkOrder===b.onUpdateWorkOrder);
