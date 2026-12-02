import {useEffect, useRef, useState} from 'react';
import {ApiError, cancelled, failureMessage} from './api';
import {Btn, Modal} from './Primitives';
import type {SceneApi} from './sceneApi';
import type {MergedSceneBinding, SceneMergedBindings, SceneObjectContext} from './sceneEngineeringTypes';

export class SceneBindingIdentityChanged extends ApiError {
  readonly sceneId:string;
  readonly revision?:string;
  constructor(sceneId:string, revision?:string) {
    super(409,'IDENTITY_CHANGED');
    this.sceneId=sceneId;
    this.revision=revision;
  }
}

type Target = {pair:MergedSceneBinding; revision:string};
type Result = {list:SceneMergedBindings} | {detail:SceneObjectContext} | {error:unknown};

export function SceneMergedBindingReview({client, issue, en}:{client:SceneApi; issue:SceneBindingIdentityChanged; en:boolean}) {
  const [open,setOpen]=useState(false);
  const [target,setTarget]=useState<Target|null>(null);
  const [result,setResult]=useState<Result|null>(null);
  const [attempt,setAttempt]=useState(0);
  const button=useRef<HTMLButtonElement>(null);
  const title=en?'Review linked equipment':'核对关联设备';
  useEffect(()=>{
    if (!open) return;
    const abort=new AbortController();
    const read=target
      ? client.mergedBindingDetail(issue.sceneId,target.revision,target.pair,abort.signal).then(detail=>({detail}))
      : client.mergedBindings(issue.sceneId,issue.revision,abort.signal).then(list=>({list}));
    void read.then(value=>{if (!abort.signal.aborted) setResult(value);})
      .catch(error=>{if (!abort.signal.aborted && !cancelled(error)) setResult({error});});
    return ()=>abort.abort();
  },[client,issue,open,target,attempt]);
  function list() {setResult(null);setTarget(null);setAttempt(value=>value+1);}
  const detail=result&&'detail' in result?result.detail:null;
  const labels=detail?.item.identifiers?.map(item=>item.value).filter(Boolean)??[];
  return <>
    <button ref={button} type="button" className="ov-btn" onClick={()=>{list();setOpen(true);}}>{title}</button>
    {open&&<Modal title={title} description={en?'Check the source record before updating the scene.':'请核对来源记录，再决定是否更新场景。'}
      onClose={()=>{setOpen(false);setResult(null);setTarget(null);}}
      onCloseAutoFocus={event=>{event.preventDefault();button.current?.focus();}}>
      {!result&&<p role="status">{en?'Checking current source records…':'正在核对当前来源记录…'}</p>}
      {result&&'error' in result&&<><p role="alert">{failureMessage(result.error,en?'en':'zh')}</p>
        <Btn onClick={list}>{en?'Check again':'重新核对'}</Btn></>}
      {result&&'list' in result&&(result.list.items.length?<><p>{en?'Original links awaiting review':'待复核的原关联'}</p>
        <ul className="sw-merged-bindings">{result.list.items.map(pair=><li key={pair.originalUid}>
          <span>{en?'Original equipment':'原设备'} · {pair.originalName}</span>{' '}
          <Btn onClick={()=>{setResult(null);setTarget({pair,revision:result.list.sceneRevision});}}>
            {en?'View current equipment':'查看合并后设备'} · {pair.currentName}
          </Btn></li>)}</ul></>:<p>{en?'No confirmed successor is available for these links.':'当前可读记录中没有可确认的合并目标。'}</p>)}
      {detail&&<><h3>{detail.item.displayName}</h3><dl className="cw-kv">
        <dt>{en?'Installation':'安装范围'}</dt><dd>{detail.context?.displayName}</dd>
        {!!labels.length&&<><dt>{en?'Designations':'位号及标识'}</dt><dd>{[...new Set(labels)].join(' · ')}</dd></>}
      </dl><Btn onClick={list}>{en?'Back to linked equipment':'返回关联设备'}</Btn></>}
    </Modal>}
  </>;
}
