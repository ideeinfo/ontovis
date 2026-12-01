import type {ModelResourceMetadata} from './modelResourceMetadata';
import type {ModelLifecycleRequest,ModelLifecycleResult,ModelUploadJob} from './resourceTypes';
import {ApiError, type WorkbenchApi} from './api.ts';
import {checkedModelInspection} from './modelInspection.ts';
import type {SceneCheck, SceneCheckRequest, SceneCreateRequest, SceneHead, SceneList, SceneListRequest,
  SceneOpen, SceneReplacementCheckRequest, SceneSave, SceneSaveRequest, SceneLifecycle, SceneLifecycleRequest,
  SceneThumbnailInfo, SceneThumbnailWrite, UploadSceneThumbnailMetadata, LegacySceneEntry, LegacySceneEntryRequest} from './sceneTypes';
import type {CalibrateModelRequest, CancelTerrainRequest, ImportExistingModelRequest, LegacyModelCatalog, ModelInfoRequest, ModelThumbnailInfo, ModelThumbnailReference, ModelUses, ModelUsesRequest,
  ProjectModel, ProjectModelCatalog, ProjectModelsRequest, ProjectModelVersion, ProjectModelWrite,
  TerrainArtifact, TerrainCatalog, TerrainJob, TerrainsRequest, TerrainVersion, UploadModelMetadata, UploadTerrainMetadata, ProjectTurbineCatalog} from './resourceTypes';

import type {MergedSceneBinding, SceneMergedBindings, SceneObjectChildren, SceneObjectContext, SceneObjectDetailRequest, SceneLocation, SceneLocationRequest} from './sceneEngineeringTypes';
import type {ImageryCatalog, ImageryRecord, ImageryUploadResult, ImageryVersion, UploadImageryMetadata, ImageryTransferResult} from './resourceTypes';

const ROOT = '/api/workbench/';

/** Fixed scene/resource paths over the existing session and cancellation boundary. */
export class SceneApi {
  private readonly api: WorkbenchApi;
  constructor(api: WorkbenchApi) {this.api = api;}
  get sessionScope() {return `${this.api.epoch}:${this.api.revision}`;}
  get authorizationScope() {return JSON.stringify([this.api.revision,this.api.project]);}
  get currentProjectCode() {return this.api.project?.projectCode;}

  imagery(q='',signal?:AbortSignal) {return this.api.request<ImageryCatalog>(ROOT+'imagery',{q},signal);}
  imageryVersion(imageryVersionId:string,signal?:AbortSignal) {return this.api.request<ImageryVersion>(ROOT+'imagery/version',{imageryVersionId},signal);}
  uploadImagery(file:Blob,metadata:UploadImageryMetadata,signal?:AbortSignal) {return this.api.uploadImagery<ImageryVersion>(file,metadata,signal);}
  imageryUploadResult(metadata:UploadImageryMetadata,expectedSourceSha256:string,signal?:AbortSignal) {
    return this.api.request<ImageryUploadResult>(ROOT+'imagery/upload-result',{metadata,expectedSourceSha256},signal);
  }
  imageryUploadStart(metadata:UploadImageryMetadata,expectedSourceSha256:string,bytes:number,signal?:AbortSignal) {
    return this.api.request<ImageryTransferResult>(ROOT+'imagery/uploads/start',{metadata,expectedSourceSha256,bytes},signal);
  }
  imageryUploadStatus(uploadId:string,signal?:AbortSignal) {
    return this.api.request<ImageryTransferResult>(ROOT+'imagery/uploads/status',{uploadId},signal);
  }
  imageryUploadChunk(file:Blob,body:{uploadId:string;offset:number;expectedUploadRevision:string;expectedChunkSha256:string},signal?:AbortSignal) {
    return this.api.uploadImageryChunk<ImageryTransferResult>(file,body,signal);
  }
  imageryUploadComplete(uploadId:string,expectedUploadRevision:string,signal?:AbortSignal) {
    return this.api.request<ImageryTransferResult>(ROOT+'imagery/uploads/complete',{uploadId,expectedUploadRevision},signal);
  }
  imageryUploadCancel(uploadId:string,expectedUploadRevision:string,signal?:AbortSignal) {
    return this.api.request<ImageryTransferResult|{state:'cancelled';uploadId:string}>(ROOT+'imagery/uploads/cancel',{uploadId,expectedUploadRevision},signal);
  }
  imageryContent(value:ImageryRecord,signal?:AbortSignal) {
    return this.api.content(ROOT+'imagery/content',{imageryVersionId:value.imageryVersionId,
      expectedContentRevision:value.contentRevision,expectedSha256:value.texture.sha256},
      {mime:'image/png',maxBytes:value.texture.bytes,sha256:value.texture.sha256},signal);
  }

  list(options: SceneListRequest = {}, signal?: AbortSignal) {
    return this.api.request<SceneList>(ROOT + 'scenes', options, signal);
  }
  create(body: SceneCreateRequest, signal?: AbortSignal) {
    return this.api.request<SceneOpen>(ROOT + 'scenes/create', body, signal);
  }
  lifecycle(action:'delete'|'restore',body:SceneLifecycleRequest,signal?:AbortSignal) {
    return this.api.request<SceneLifecycle>(ROOT+'scenes/'+action,body,signal);
  }
  open(sceneId: string, sceneRevision?: string, signal?: AbortSignal) {
    return this.api.request<SceneOpen>(ROOT + 'scenes/open',
      {sceneId, ...(sceneRevision === undefined ? {} : {sceneRevision})}, signal);
  }
  legacyEntry(body:LegacySceneEntryRequest = {}, signal?:AbortSignal) {
    return this.api.request<LegacySceneEntry>(ROOT+'scenes/legacy-migration/entry',body,signal);
  }
  head(sceneId: string, viewingRevision: string, signal?: AbortSignal) {
    return this.api.request<SceneHead>(ROOT + 'scenes/head', {sceneId, viewingRevision}, signal);
  }
  check(body: SceneCheckRequest, signal?: AbortSignal) {
    return this.api.request<SceneCheck>(ROOT + 'scenes/check', {...body,environmentWriteVersion:1,sceneInfoWriteVersion:1}, signal);
  }
  replacementCheck(body: SceneReplacementCheckRequest, signal?: AbortSignal) {
    return this.api.request<SceneCheck>(ROOT + 'scenes/replacement-check', {...body,environmentWriteVersion:1,sceneInfoWriteVersion:1}, signal);
  }
  save(body: SceneSaveRequest, signal?: AbortSignal) {
    return this.api.request<SceneSave>(ROOT + 'scenes/save', {...body,environmentWriteVersion:1,sceneInfoWriteVersion:1}, signal);
  }
  uploadSceneThumbnail(file: Blob, metadata: UploadSceneThumbnailMetadata, signal?: AbortSignal) {
    return this.api.uploadSceneThumbnail<SceneThumbnailWrite>(file, metadata, signal);
  }
  sceneThumbnailContent(sceneId: string, thumbnail: Pick<SceneThumbnailInfo, 'thumbnailRevision' | 'sha256' | 'bytes'>, signal?: AbortSignal) {
    return this.api.content(ROOT + 'scenes/thumbnail/content',
      {sceneId, expectedThumbnailRevision: thumbnail.thumbnailRevision, expectedSha256: thumbnail.sha256},
      {mime: 'image/png', maxBytes: Math.max(thumbnail.bytes || 0, 512 * 1024), sha256: thumbnail.sha256}, signal);
  }
  locate(body:SceneLocationRequest, signal?:AbortSignal) {
    return this.api.request<SceneLocation&{sessionRevision:string}>(ROOT+'scenes/locate',body,signal);
  }
  async mergedBindings(sceneId:string, sceneRevision?:string, signal?:AbortSignal) {
    const result = await this.api.request<SceneMergedBindings>(ROOT+'scenes/merged-bindings',
      {sceneId,...(sceneRevision===undefined?{}:{sceneRevision})},signal);
    if (result.sceneId!==sceneId || !result.sceneRevision || (sceneRevision!==undefined && result.sceneRevision!==sceneRevision)
        || !Array.isArray(result.items)) throw new ApiError(409,'SCENE_CHANGED');
    return result;
  }
  async mergedBindingDetail(sceneId:string, revision:string, pair:MergedSceneBinding, signal?:AbortSignal) {
    const confirmPair = async () => {
      const current = await this.mergedBindings(sceneId,revision,signal);
      const match = current.items.find(item=>item.originalUid===pair.originalUid);
      if (!match || match.currentUid!==pair.currentUid || match.currentRevision!==pair.currentRevision
          || match.installationContextId!==pair.installationContextId) throw new ApiError(409,'IDENTITY_CHANGED');
    };
    await confirmPair();
    const detail = await this.objectContext(pair.currentUid,pair.currentRevision,signal);
    if (detail.item.entityUid!==pair.currentUid || detail.item.entityRevision!==pair.currentRevision
        || detail.context?.installationContextId!==pair.installationContextId) throw new ApiError(409,'IDENTITY_CHANGED');
    await confirmPair();
    return detail;
  }
  objectContext(entityUid:string, expectedEntityRevision?:string, signal?:AbortSignal) {
    return this.api.request<SceneObjectContext>(ROOT+'objects/context',
      {entityUid,...(expectedEntityRevision===undefined?{}:{expectedEntityRevision})},signal);
  }
  objectDetail(body:SceneObjectDetailRequest, signal?:AbortSignal) {
    return this.api.request<SceneObjectContext>(ROOT+'objects/detail',body,signal);
  }
  objectChildren(body:Omit<SceneObjectDetailRequest,'expectedEntityRevision'|'installationContextId'|'expectedHierarchyRevision'>&
    {installationContextId:string;expectedHierarchyRevision:string;cursor?:string|null}, signal?:AbortSignal) {
    return this.api.request<SceneObjectChildren>(ROOT+'objects/children',body,signal);
  }
  models(options: ProjectModelsRequest = {}, signal?: AbortSignal) {
    return this.api.request<ProjectModelCatalog>(ROOT + 'resources/models', options, signal);
  }
  modelLifecycle(action:'delete'|'restore',body:ModelLifecycleRequest,signal?:AbortSignal){
    return this.api.request<ModelLifecycleResult>(ROOT+'resources/model/'+action,body,signal);
  }
  legacyModels(signal?: AbortSignal) {
    return this.api.request<LegacyModelCatalog>(ROOT + 'resources/models/legacy', {}, signal);
  }
  importExistingModel(body: ImportExistingModelRequest, signal?: AbortSignal) {
    return this.api.request<ProjectModelWrite>(ROOT + 'resources/model/import-existing', body, signal);
  }
  model(modelAssetId: string, modelVersionId: string, signal?: AbortSignal) {
    return this.api.request<ProjectModel>(ROOT + 'resources/model', {modelAssetId, modelVersionId}, signal);
  }
  modelContent(version: Pick<ProjectModelVersion, 'modelVersionId' | 'contentRevision' | 'sha256' | 'bytes'>, signal?: AbortSignal) {
    return this.api.content(ROOT + 'resources/model/content', {modelVersionId: version.modelVersionId,
      expectedContentRevision: version.contentRevision, expectedSha256: version.sha256},
    {mime:'model/gltf-binary', maxBytes:version.bytes, sha256:version.sha256}, signal);
  }
  async modelInspection(version:ModelThumbnailReference,signal?:AbortSignal){
    const value=await this.api.request<unknown>(ROOT+'resources/model/inspection',{
      modelVersionId:version.modelVersionId,expectedContentRevision:version.contentRevision,expectedSha256:version.sha256},signal);
    return checkedModelInspection(value,version);
  }
  uploadModel(file: Blob, metadata: UploadModelMetadata, signal?: AbortSignal) {
    return this.api.uploadModel<ProjectModelWrite>(file, metadata, signal);
  }
  startModelUpload(file:Blob,metadata:UploadModelMetadata,signal:AbortSignal) {
    return this.api.uploadModel<ModelUploadJob>(file,{...metadata,processingJobVersion:1},signal);
  }
  modelUploadJob(jobId:string,signal:AbortSignal) {
    return this.api.request<ModelUploadJob>(ROOT+'resources/model/upload-job',{jobId},signal);
  }
  cancelModelUpload(job:ModelUploadJob,signal:AbortSignal) {
    return this.api.request<ModelUploadJob>(ROOT+'resources/model/upload-job/cancel',
      {jobId:job.jobId,expectedJobRevision:job.jobRevision},signal);
  }
  calibrateModel(body: CalibrateModelRequest, signal?: AbortSignal) {
    return this.api.request<ProjectModelWrite>(ROOT + 'resources/model/calibrate', body, signal);
  }
  saveModelInfo(body:ModelInfoRequest,signal?:AbortSignal) {
    return this.api.request<ProjectModelWrite>(ROOT+'resources/model/info/save',body,signal);
  }
  turbineDefinitions(projectCode = this.currentProjectCode, signal?: AbortSignal):Promise<ProjectTurbineCatalog> {
    if(!projectCode)return Promise.resolve({projectCode:'',items:[],pairMap:{},associationBasis:'user_declared',pairingStatus:'unverified'});
    return this.api.request<ProjectTurbineCatalog>('/api/workbench/project-turbine-definitions', {projectCode}, signal);
  }
  modelMetadata(modelAssetId:string,modelVersionId:string,signal?:AbortSignal) {
    return this.api.request<{item:ModelResourceMetadata|null;sessionRevision:string}>(ROOT+'resources/model/metadata',
      {modelAssetId,modelVersionId},signal);
  }
  modelThumbnail(version:ModelThumbnailReference,signal?:AbortSignal) {
    return this.api.request<{thumbnail:ModelThumbnailInfo}>(ROOT+'resources/model/thumbnail',
      {modelVersionId:version.modelVersionId,expectedContentRevision:version.contentRevision,expectedSha256:version.sha256},signal);
  }
  ensureModelThumbnail(version:ModelThumbnailReference,expectedThumbnailRevision:string|null,clientRequestId:string,signal?:AbortSignal) {
    return this.api.request<{thumbnail:ModelThumbnailInfo}>(ROOT+'resources/model/thumbnail/ensure',
      {modelVersionId:version.modelVersionId,expectedContentRevision:version.contentRevision,expectedSha256:version.sha256,
        expectedThumbnailRevision,clientRequestId},signal);
  }
  modelThumbnailContent(version:ModelThumbnailReference,thumbnail:ModelThumbnailInfo,signal?:AbortSignal) {
    return this.api.content(ROOT+'resources/model/thumbnail/content',
      {modelVersionId:version.modelVersionId,expectedContentRevision:version.contentRevision,expectedSha256:version.sha256,
        expectedThumbnailRevision:thumbnail.thumbnailRevision,expectedImageSha256:thumbnail.imageSha256},
      {mime:'image/png',maxBytes:384*1024,sha256:thumbnail.imageSha256||''},signal);
  }
  modelUses(body: ModelUsesRequest, signal?: AbortSignal) {
    return this.api.request<ModelUses>(ROOT + 'resources/uses', {...body, resourceKind:'model'}, signal);
  }
  uploadTerrain(file: Blob, metadata: UploadTerrainMetadata, signal?: AbortSignal) {
    return this.api.uploadTerrain<TerrainJob>(file, metadata, signal);
  }
  terrains(options: TerrainsRequest = {}, signal?: AbortSignal) {
    return this.api.request<TerrainCatalog>(ROOT + 'terrains', options, signal);
  }
  job(jobId: string, signal?: AbortSignal) {
    return this.api.request<TerrainJob>(ROOT + 'terrains/job', {jobId}, signal);
  }
  cancelTerrain(body: CancelTerrainRequest, signal?: AbortSignal) {
    return this.api.request<TerrainJob>(ROOT + 'terrains/job/cancel', body, signal);
  }
  version(terrainVersionId: string, signal?: AbortSignal) {
    return this.api.request<TerrainVersion>(ROOT + 'terrains/version', {terrainVersionId}, signal);
  }
  content(terrainVersionId: string, artifact: TerrainArtifact, signal?: AbortSignal) {
    const maximum = (artifact.artifactId === 'source.tif' ? 256 : 16) * 1024 * 1024;
    if (!Number.isSafeInteger(artifact.bytes) || artifact.bytes <= 0 || artifact.bytes > maximum) {
      return Promise.reject(new ApiError(413, 'TERRAIN_LIMIT_EXCEEDED'));
    }
    return this.api.content(ROOT + 'terrains/content',
      {terrainVersionId, artifactId: artifact.artifactId, expectedSha256: artifact.sha256},
      {mime:'application/octet-stream', maxBytes:artifact.bytes, sha256:artifact.sha256}, signal);
  }
}
