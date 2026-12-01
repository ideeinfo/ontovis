import type {CanvasSnapshot,ProjectScope} from './analysisCanvas.ts';
import {validateSnapshot} from './analysisCanvas.ts';
import type {DraftReceipt} from './analysisDraftState';
import type {FixedDocumentTarget} from './FixedDocumentPreview';
import type {EquipmentConfigurationTarget} from './equipmentApi';
export const TASK_PROTOCOL='ontovis-engineering-tasks-v1';
export type TaskCandidate={key:string;kind:string;title:string;identifier:string;version:string|number;state?:string;faultCode?:string;instanceCount?:number;simulated:boolean;reason:string;
 selector?:Record<string,unknown>;configuration?:string|null;configurationRevision?:string|null;representation?:string|null;
 scenes?:{title:string;instanceCount:number;sceneId?:string;sceneRevision?:string|null}[];moreScenes?:boolean;
 configurationId?:string|null;deviceCode?:string|null;installation?:string;modelCount?:number;
 showDrawings?:boolean;
 documentPreview?:FixedDocumentTarget;processingKind?:string;resultState?:string;completedUnits?:number;totalUnits?:number};
export type AssistantModelTarget={modelAssetId:string;modelVersionId:string;title:string};
export function adoptedModelTarget(row:TaskCandidate):AssistantModelTarget|null {
  if(row.kind!=='adopted_model'||!row.identifier||typeof row.version!=='string'||!row.version)return null;
  return {modelAssetId:row.identifier,modelVersionId:row.version,title:row.title};
}
export function equipmentConfigurationTarget(row:TaskCandidate):EquipmentConfigurationTarget|null {
 if(!['equipment_configuration','adopted_model'].includes(row.kind)||!row.configurationId||!row.configurationRevision)return null;
 if(row.kind==='equipment_configuration'&&(!row.identifier||typeof row.version!=='string'||!row.version))return null;
 return {configurationId:row.configurationId,configurationRevision:row.configurationRevision,
   ...(row.kind==='equipment_configuration'?{device:{entityUid:row.identifier,entityRevision:String(row.version)}}:{})};
}
export type TaskReceipt={operationId:string;state:'applied_draft'|'saved';saveRequested?:boolean;analysisSessionId:string;analysisRevision:number;snapshotSha256:string;items:{kind:string;status:string;identifier?:string;cardId?:string;label?:string;sourceKind?:string;resultKey?:string;sourceVersion?:string|number;historyDirection?:'undo'|'redo';restoredFrom?:string;simulated?:boolean}[]};
export type SelectedEvidenceRead={evidenceRefId:string;kind:string}&(
 {state:'complete';sourceKey:string;metadataOnly:boolean}|
 {state:'budget_limited'|'policy_excluded'|'unavailable';reason:string}
);
export type EditReview={target:'card'|'group'|'relation'|'result'|'instruction'|'refresh';message:string;legacyGap?:string};
export type EngineeringTask={mode:'workbench'|'cockpit_query';baseDigest:string;plan:{intent:'query'|'edit';queries:{tool:string;query:string;faultCode:string}[];actions:{kind:string;targets:string[];text:string;x:number|null;y:number|null}[]};
 results:TaskCandidate[];graphs:{kind:'engineering'|'knowledge';graph:Record<string,unknown>}[];trace:{tool:string;state:string;count?:number;total?:number;nextCursor?:number|string|null;query?:string;reason?:string;truncated?:boolean;scope?:string}[];
 reads:number;selectedReads?:SelectedEvidenceRead[];receipts:TaskReceipt[];execution:string;disposition?:boolean;editReview?:EditReview;linkedAnchorRef?:string|null};

export function assistantEditReview(task:EngineeringTask|undefined,gaps:{text:string;refs:string[]}[]=[]):EditReview|undefined{
 if(task?.editReview?.target==='refresh')return task.editReview;
 if(!task||task.plan.intent!=='edit'||task.plan.actions.length||task.receipts.length)return;
 if(task.editReview)return task.editReview;
 const legacyCardPrompts=[
  '请选中目标卡片，或补充卡片、分组或连线的准确名称。',
  '请选中要编辑的卡片，或补充目标名称和具体修改。',
 ];
 const legacyGap=gaps.find(row=>!row.refs.length&&legacyCardPrompts.includes(row.text));
 if(legacyGap)return {target:'card',message:'',legacyGap:legacyGap.text};
}

export type PreparedTask={operationId:string;baseDigest:string;snapshot:CanvasSnapshot;receipts:TaskReceipt['items'];wantsSave:boolean;analysis:DraftReceipt;baseline:CanvasSnapshot|null;alreadyApplied?:boolean};
export async function snapshotDigest(raw:string){return [...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw)))].map(n=>n.toString(16).padStart(2,'0')).join('');}
export function checkedTaskSnapshot(current:CanvasSnapshot,prepared:PreparedTask,scope:ProjectScope,baseJson:string){
 if(JSON.stringify(current)!==baseJson)throw new Error('画布已变化，请重新发送操作指令；当前修改已保留。');
 const errors=validateSnapshot(prepared.snapshot,scope);if(errors.length)throw new Error(errors[0]);
 if(prepared.alreadyApplied)throw new Error('此操作已有执行回执，未重复应用。需要再次修改时请发送新指令。');
 return structuredClone(prepared.snapshot);
}
export const taskActionNames:Record<string,[string,string]>={add_results:['加入检索资料','Add results'],remove_cards:['删除资料卡','Remove cards'],add_note:['添加待核验笔记','Add note'],arrange:['整理布局','Arrange'],rename:['修改画布名称','Rename'],save:['保存画布','Save'],set_window:['调整趋势时间','Change trend window'],add_relation:['添加假设关联','Add hypothesis relation'],move_card:['移动资料卡','Move card'],resize_card:['调整资料卡大小','Resize card']};
Object.assign(taskActionNames,{update_note:['修改笔记','Edit note'],append_note:['补充笔记','Append to note'],rename_card:['修改卡片名称','Rename card'],copy_card:['复制卡片','Copy card'],pin_cards:['固定卡片','Pin cards'],unpin_cards:['取消固定','Unpin cards'],group_cards:['分组资料','Group materials'],rename_group:['修改分组名称','Rename group'],ungroup:['解除分组','Ungroup'],update_relation:['修改关联依据','Edit relation reason'],remove_relations:['移除手工关联','Remove manual relations'],add_support:['添加支持关联','Add supporting relation'],add_contradiction:['添加反证关联','Add contradicting relation'],add_reference:['添加参考关联','Add reference relation'],replace_source:['更新资料版本','Update source version'],undo:['撤销上一步修改','Undo last change'],redo:['重做上一步修改','Redo last change'],restore_revision:['恢复历史到草稿','Restore revision to draft'],reset_card_view:['重置资料视图','Reset material view']});
export function canApplyFreshTask(task:EngineeringTask|undefined,fresh:boolean,hasUnsaved:boolean){
 if(!fresh||!task||task.mode!=='workbench'||task.plan.intent!=='edit'||!task.plan.actions.length||task.receipts.length)return false;
 if(hasUnsaved&&task.plan.actions.some(a=>a.kind==='save'))return false;
 if(task.plan.actions.some(a=>['restore_revision','replace_source'].includes(a.kind)))return false;
 if(task.plan.actions.some(a=>a.kind==='add_results'&&!a.targets.length))return false;
 return true;
}

export function isTaskAddition(task:EngineeringTask|undefined,keys:string[]){
 return keys.length>0||task?.plan.actions.length===1&&task.plan.actions[0].kind==='add_results';
}

const internalNames=/^(?:[\w.-]+:OBJ:[\w.-]+|(?:entity:|r)?[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}(?::\d+)?|[a-f\d]{32,64})$/i;
export function taskMaterialName(title:string|undefined,en:boolean){
 const name=title?.trim();
 return name&&!internalNames.test(name)?name:en?'Name not recorded':'名称未登记';
}

export function equipmentResultContext(row:TaskCandidate,en:boolean){
 const labels=[row.installation,row.deviceCode]
  .map(value=>value?.trim()).filter(value=>value && value!==row.identifier && !internalNames.test(value));
 return [en?'Installed equipment':'安装设备',...new Set(labels)].join(' · ');
}

export function taskResultReceipt(receipts:TaskReceipt[],row:TaskCandidate){
 return receipts.flatMap(receipt=>receipt.items).find(item=>item.kind==='add_results'&&
  (item.resultKey?item.resultKey===row.key:item.identifier===row.identifier&&item.sourceVersion===row.version));
}
