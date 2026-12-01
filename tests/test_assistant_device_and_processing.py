from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from apps.api.assistant_tasks import ProjectTools, replay_equipment_context, validate_plan
from apps.api.authority import PreviewError


def identifier():
    return str(uuid4())


class AssistantDeviceAndProcessingTests(unittest.TestCase):
    def setUp(self):
        self.engineering=SimpleNamespace(prefix='/api/v1/projects/P',project_code='P',connection_id='source-a',_request=Mock())
        self.tools=ProjectTools(SimpleNamespace(reader=self.engineering),Mock(),['object','document'],('Private Project',))
        self.a=dict(displayName='Machine 1',entityUid='e1',entityRevision='r4',equipmentState='active')
        self.b=dict(displayName='Machine 2',entityUid='e2',entityRevision='r3',equipmentState='active')
        self.context=dict(installationContextId='install',hierarchyRevision='install:r3')
        self.document=dict(title='Manual',documentId=identifier(),contentVersionId=identifier(),
            kind='pdf',versionNumber=4,availability='available')
        self.photo=dict(title='Private Photo',documentId=identifier(),contentVersionId=identifier(),
            kind='photo',versionNumber=2,availability='available')

    def ask(self, name, term):
        return self.tools.query(dict(tool=name,query=term,faultCode='',orderId=''))

    def test_unique_installed_equipment_uses_confirmed_context_and_fixed_material_versions(self):
        with patch('apps.api.assistant_device_materials.EquipmentReader') as reader:
            service=reader.return_value
            service.catalogue.return_value=dict(items=[self.a],nextCursor=None)
            service.resolve.return_value={'e1':dict(item=self.a,context=self.context)}
            service.material_devices.return_value=dict(items=[self.document,self.photo],revision=5,nextCursor=None)
            self.ask('equipment_materials','Machine 1')
        service.material_devices.assert_called_once_with(dict(entityUid='e1',expectedEntityRevision='r4',
            installationContextId='install',expectedHierarchyRevision='install:r3',limit=6))
        self.assertEqual(3,self.tools.reads)
        self.assertEqual(['equipment_material_scope','document'],[row['kind'] for row in self.tools.results])
        doc=self.tools.results[1]
        self.assertEqual(self.document['contentVersionId'],doc['documentPreview']['contentVersionId'])
        self.assertEqual(self.document['contentVersionId'],doc['selector']['contentVersionId'])
        self.assertEqual(4,doc['version'])
        self.assertNotIn('Private Photo',str(self.tools.sources))
        self.assertNotIn(self.document['documentId'],str(self.tools.sources))
        answer=self.tools.catalogue_answer()
        self.assertEqual([['E1'],['E2']],[entry['refs'] for entry in answer['observations']])
        self.assertIn('1 份可查看固定原文',answer['observations'][-1]['text'])

    def test_ambiguous_equipment_and_changed_revision_never_open_material_catalogue(self):
        with patch('apps.api.assistant_device_materials.EquipmentReader') as reader:
            service=reader.return_value
            service.catalogue.return_value=dict(items=[self.a,self.b],nextCursor=None)
            self.ask('equipment_materials','Machine')
            service.resolve.assert_not_called()
            service.catalogue.return_value=dict(items=[self.a],nextCursor=None)
            service.resolve.return_value={'e1':dict(item={**self.a,'entityRevision':'latest'},context=self.context)}
            with self.assertRaises(PreviewError) as changed:
                self.ask('equipment_materials','Machine 1')
            self.assertEqual('ENGINEERING_CHANGED',changed.exception.code)
            service.material_devices.assert_not_called()

    def test_replay_equipment_search_reads_the_registered_cabinet_and_drawings(self):
        from apps.api import simulated_faults
        replay=simulated_faults.identity('13002')
        event=dict(datasetId=replay['datasetId'],datasetRevision=replay['datasetRevision'],eventId=replay['datasetId']+'-event-1')
        context=dict(event,sourceConnectionId=simulated_faults.SOURCE_ID)
        fixed=[({'sourceKind':'alarm'},event)]
        question='这台设备有哪些图纸和说明书'
        self.assertEqual(replay_equipment_context(context,fixed,question),replay)
        self.assertIsNone(replay_equipment_context(context,[],question))
        self.assertIsNone(replay_equipment_context(context,fixed,'Machine 2有哪些图纸'))
        target=dict(displayName='Unit 1 CN1',entityUid='registered-cabinet',entityRevision='cabinet:r1',**self.context)
        self.tools.reader.simulation_target_lookup=Mock(return_value=target)
        self.tools.allowed.add('drawing')
        with (patch('apps.api.assistant_device_materials.EquipmentReader') as reader,
              patch('apps.api.related_drawings.RelatedDrawingsReader') as drawings):
            reader.return_value.material_devices.return_value=dict(items=[],revision=1,nextCursor=None)
            drawings.return_value.resolve.return_value=dict(items=[{'title':'Cabinet drawings'}],total=50)
            self.tools.query(dict(tool='equipment_materials',query=replay['primaryRds'],faultCode=''),replay=replay,drawings=True)
        reader.return_value.catalogue.assert_not_called()
        self.tools.reader.simulation_target_lookup.assert_called_once_with(replay)
        self.assertEqual(drawings.return_value.resolve.call_args[0][0]['entityUid'],'registered-cabinet')
        self.assertEqual(self.tools.results[0]['identifier'],'registered-cabinet')
        self.assertTrue(self.tools.results[0]['showDrawings'])
        self.assertTrue(any('50 张关联图纸' in line['text'] for line in self.tools.catalogue_answer()['observations']))

    def test_processing_progress_keeps_result_state_separate_and_omits_unavailable_titles_and_traces(self):
        doc=identifier()
        version=identifier()
        row=dict(title='Engineering manual',id=identifier(),kind='document_generation',state='completed',
                 result_state='pending_review',source_available=True,document_id=doc,version_id=version,
                 completed_units=81,total_units=81,summary=dict(error='private exception',model='private binding'))
        removed={**row,'id':identifier(),'source_available':False,'title':'Removed document'}
        photo={**row,'id':identifier(),'kind':'photo','title':'Hidden photo'}
        self.engineering._request.return_value=dict(items=[row,removed,photo,*[{**photo,'id':identifier()} for _ in range(3)]],next_cursor=6)
        self.ask('processing_tasks','Engineering manual')
        self.engineering._request.assert_called_once_with('GET','/api/v1/projects/P/processing-tasks?q=Engineering+manual&cursor=0&limit=6')
        self.assertEqual(1,self.tools.reads)
        result,unavailable=self.tools.results
        self.assertEqual(('completed','pending_review',81,81),
            tuple(result[key] for key in ('state','resultState','completedUnits','totalUnits')))
        self.assertEqual(version,result['documentPreview']['contentVersionId'])
        self.assertNotIn('documentPreview',unavailable)
        evidence=str(self.tools.sources)+str(self.tools.results)
        for value in ('Hidden photo','Removed document','private binding','private exception'):
            self.assertNotIn(value,evidence)
        self.assertTrue(self.tools.trace[0]['truncated'])
        answer=self.tools.catalogue_answer()
        self.assertEqual([],answer['hypotheses'])
        self.assertEqual([],answer['nextSteps'])
        self.assertEqual(['E1'],answer['observations'][0]['refs'])
        self.assertTrue(answer['gaps'])

    def test_negotiate_each_tool_and_reject_provider_mutation(self):
        for kind in ('equipment_materials','processing_tasks'):
            plan=dict(intent='query',queries=[dict(tool=kind,query='Machine 1',faultCode='',orderId='')],actions=[])
            with self.assertRaises(PreviewError):
                validate_plan(plan)
            self.assertEqual(plan,validate_plan(plan,**{kind:True}))
            with self.assertRaises(PreviewError):
                validate_plan({**plan,'intent':'edit'},**{kind:True})

    def test_live_queue_reads_past_fifty_and_detects_a_shift_even_at_a_hidden_photo(self):
        from apps.api import assistant_processing as processing
        jobs=[dict(title=f'资料 {i}',id=identifier(),kind='photo' if i%6==5 else 'document_generation',
                   state='queued',result_state='not_formed',source_available=True) for i in range(65)]
        def request(method,path):
            self.assertEqual('GET',method)
            query=parse_qs(urlsplit(path).query)
            self.assertEqual(['检修 & 资料'],query['q'])
            start,size=int(query['cursor'][0]),int(query['limit'][0])
            return dict(items=jobs[start:start+size],next_cursor=start+size if start+size<len(jobs) else None)
        self.engineering._request.side_effect=request
        def read(cursor=0,boundary=None):
            return processing.page(self.engineering,{'document'},'检修 & 资料',cursor,boundary)
        first=current=read()
        rows=current['items'].copy()
        while current['nextCursor'] is not None:
            current=read(current['nextCursor'],current['nextBoundary'])
            rows.extend(current['items'])
        self.assertEqual([row['id'] for row in jobs if row['kind']!='photo'],[row['identifier'] for row in rows])
        self.assertNotIn(jobs[5]['id'],str(first))
        jobs.insert(0,{**jobs[0],'id':identifier()})
        with self.assertRaises(PreviewError) as shifted:
            read(first['nextCursor'],first['nextBoundary'])
        self.assertEqual((409,'PROCESSING_TASK_LIST_CHANGED'),(shifted.exception.status,shifted.exception.code))
        self.assertEqual(jobs[0]['id'],read()['items'][0]['identifier'])
        self.engineering._request.reset_mock()
        for cursor,boundary in [(True,None),(6,None),(0,'a'*64),(6,'/other')]:
            with self.assertRaises(PreviewError):
                read(cursor,boundary)
        self.engineering._request.assert_not_called()

    def test_live_detail_limits_source_fields_to_the_authorized_kind_and_pinned_source(self):
        from apps.api.assistant_processing import detail
        task_id=identifier()
        source=dict(title='检修手册',id=task_id,domain='document_generation',kind='document_generation',state='completed',
                    result_state='pending_review',source_available=True,document_id=identifier(),version_id=identifier(),
                    updated_at='2026-12-01T14:00:00+00:00',submitted_by='private-actor',
                    actions={'retry':True},summary={'model':'private-binding'})
        self.engineering._request.return_value={'item':source}
        row=detail(self.engineering,{'document'},'document_generation',task_id)
        self.assertEqual(dict(ontobaseConnectionId='source-a',projectCode='P',domain='document_generation'),row['processingTarget'])
        self.assertEqual(source['version_id'],row['documentPreview']['contentVersionId'])
        self.assertEqual(source['updated_at'],row['updatedAt'])
        self.assertNotIn('private-',str(row))
        self.assertNotIn('actions',row)
        source.update(source_available=False,submitted_at='not a date')
        removed=detail(self.engineering,{'document'},'document_generation',task_id)
        self.assertNotIn('检修手册',str(removed))
        self.assertNotIn('documentPreview',removed)
        self.assertNotIn('processingTarget',removed)
        self.assertNotIn('submittedAt',removed)
        source['id']=identifier()
        with self.assertRaises(PreviewError) as mismatched:
            detail(self.engineering,{'document'},'document_generation',task_id)
        self.assertEqual(502,mismatched.exception.status)
        self.engineering._request.reset_mock()
        for allowed,kind in [({'document'},'photo'),({'photo'},'photo'),({'document'},'../../sources')]:
            with self.assertRaises(PreviewError):
                detail(self.engineering,allowed,kind,task_id)
        self.engineering._request.assert_not_called()
