"""Bounded source handles, full work-order history and explicit simulated data."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
import sqlite3
from unittest.mock import Mock, patch
from uuid import uuid4

from apps.api import simulated_faults as sim
from apps.api.analysis_evidence import validate_descriptor
from apps.api.analysis_source_reader import AnalysisSourceReader
from apps.api.authority import PreviewError
from tests import test_work_orders as orders


class SourceContractTests(unittest.TestCase):
    def test_document_comparison_target_does_not_replace_or_requery_the_fixed_version(self):
        document_id, fixed_id, current_id = (str(uuid4()) for _ in range(3))
        descriptor = dict(documentId=document_id, contentVersionId=fixed_id, sourceSha256='a'*64, pageNumber=3)
        document = dict(name='Synthetic versioned PDF', status='active', kind='manual', current_version_id=current_id)
        version = dict(source_sha256='a'*64, preview_kind='pdf', page_count=6, version_number=1)
        prefix = '/api/v1/projects/P/documents/' + document_id
        responses = {prefix: {'item': document}, prefix+'/versions/'+fixed_id: {'item': version},
                     prefix+'/versions/'+fixed_id+'/navigation': {'outline': []}}
        read = Mock(side_effect=lambda _, path: responses[path])
        authorize = Mock()
        source = AnalysisSourceReader(SimpleNamespace(prefix='/api/v1/projects/P', _request=read),
                                      None, None, authorize, 'owner')
        result = source.read('document', descriptor)
        self.assertEqual(result['currentContentVersionId'], current_id)
        self.assertTrue(result['newerVersionAvailable'])
        self.assertEqual({key: result[key] for key in descriptor}, descriptor)
        self.assertEqual([call.args[1] for call in read.call_args_list], list(responses))
        self.assertEqual(authorize.call_count, 2)
        for target in (None, fixed_id):
            document['current_version_id'] = target
            result = source.read('document', descriptor)
            self.assertFalse(result['newerVersionAvailable'])
            self.assertNotIn('currentContentVersionId', result)
        document['status'] = 'recycled'
        with self.assertRaises(PreviewError):
            source.read('document', descriptor)

    def test_browser_catalogue_can_include_one_fixed_replay_without_changing_plain_catalogue(self):
        self.assertEqual(sim.browser_catalogue('Demo-PDS', {}), sim.catalogue('Demo-PDS'))
        for code in sim.PROFILES:
            body={'includeDetail':True, 'datasetId':'SIM-PDS-'+code}
            value=sim.browser_catalogue('Demo-PDS',body);item=sim.identity(code)
            self.assertEqual(value['initialDetail'],sim.detail('Demo-PDS',{key:item[key] for key in ('datasetId','datasetRevision')}))
            self.assertEqual(len(value['items']),8)
        self.assertEqual(sim.browser_catalogue('Demo-PDS',{'includeDetail':True})['initialDetail']['dataset']['faultCode'],'13001')
        for body in ({'includeDetail':False},{'includeDetail':1},{'datasetId':'SIM-PDS-13001'},
                     {'includeDetail':True,'datasetId':'unknown'},{'includeDetail':True,'url':'https://outside.invalid'}):
            with self.assertRaises(PreviewError):sim.browser_catalogue('Demo-PDS',body)
        with self.assertRaises(PreviewError):sim.browser_catalogue('B',{'includeDetail':True})

    def test_browser_detail_is_versioned_project_scoped_and_contains_all_replay_signals(self):
        for code, count in (('13001', 5), ('13004', 3), ('13033', 3), ('13035', 3), ('13058', 3)):
            item=sim.identity(code);body={key:item[key] for key in ('datasetId','datasetRevision')}
            value=sim.detail('Demo-PDS',body)
            self.assertEqual(value,sim.detail('Demo-PDS',body));self.assertEqual(len(value['alarms']),2)
            self.assertEqual(len(value['trends']),count)
            self.assertTrue(all(len(row['samples'])==181 for row in value['trends']))
            self.assertFalse(value['dataset']['engineeringConfirmation'])
            for project,change in (('B',body),('Demo-PDS',{**body,'url':'https://outside.invalid'}),
                ('Demo-PDS',{**body,'datasetRevision':'changed'})):
                with self.assertRaises(PreviewError):sim.detail(project,change)

    def test_simulated_fault_lifecycle_and_deterministic_history_have_separate_identity(self):
        result=sim.catalogue('Demo-PDS');self.assertEqual(len(result['items']),8)
        self.assertEqual(result['sourceKind'],'simulated');self.assertEqual(result['mode'],'replay')
        for item in result['items']:
            first=sim.alarms(item['datasetId']);self.assertEqual(first,sim.alarms(item['datasetId']))
            active,cleared=first['items'];self.assertEqual(active['sourceEventId'],cleared['sourceEventId'])
            self.assertEqual((active['state'],cleared['state']),('active','cleared'))
            self.assertLess(active['sequence'],cleared['sequence']);self.assertNotEqual(active['sourceRevision'],cleared['sourceRevision'])
            self.assertEqual(active['acknowledgement'],'unknown');self.assertFalse(active['engineeringConfirmation'])
            self.assertTrue(all('X91' in row['reason'] for row in result['negativeCases'] if row['faultCode'] in ('13001','13002')))

    def test_quality_gap_is_null_and_never_interpolated_or_measured(self):
        value=sim.trend('SIM-PDS-13004','device_feedback',sim.START,sim.END)
        self.assertEqual(len(value['samples']),181)
        self.assertEqual(value['samples'][90]['quality'],'bad');self.assertIsNone(value['samples'][90]['value'])
        self.assertEqual([value['samples'][i]['value'] for i in (0,30,149,150)],[0,1,1,0])
        self.assertEqual(value['sourceKind'],'simulated');self.assertEqual(value['mode'],'replay')
        for row in value['samples']:self.assertLess(row['sourceTime'],row['receivedAt'])

    def test_recurrence_preserves_original_version_and_has_its_own_event_and_window(self):
        original=sim.identity('13001'); recurrence=sim.identity('13001',recurrence=True)
        expected=sim.digest({'epoch':sim.EPOCH,'faultCode':'13001','profile':sim.PROFILES['13001'],'start':sim.START,'end':sim.END})
        self.assertEqual(original['datasetRevision'],expected)
        self.assertNotEqual(original['datasetId'],recurrence['datasetId'])
        self.assertNotEqual(original['datasetRevision'],recurrence['datasetRevision'])
        a=sim.alarms(original['datasetId'])['items'][0]; b=sim.alarms(recurrence['datasetId'])['items'][0]
        self.assertNotEqual(a['sourceEventId'],b['sourceEventId']); self.assertLess(a['occurredAt'],b['occurredAt'])
        detail=sim.detail('Demo-PDS',{k:recurrence[k] for k in ('datasetId','datasetRevision')})
        self.assertEqual(detail['trends'][0]['samples'][0]['sourceTime'],recurrence['timeFrom'])
        self.assertIsNone(detail['trends'][0]['samples'][90]['value'])

    def test_other_projects_unknown_faults_versions_and_times_are_rejected(self):
        for call in (lambda:sim.catalogue('B'),lambda:sim.identity('13999'),lambda:sim.dataset('SIM-PDS-13004','bad'),
                     lambda:sim.trend('SIM-PDS-13004','arbitrary',sim.START,sim.END),
                     lambda:sim.trend('SIM-PDS-13004','overcurrent',sim.END,sim.START)):
            with self.assertRaises(PreviewError):call()

    def test_temperature_bias_branches_keep_independent_reference_and_cross_page_gap(self):
        for code, expected in (('13001', 72), ('13002', -18)):
            dataset='SIM-PDS-'+code
            sensor=sim.trend(dataset,'sensor_temperature',sim.START,sim.END)
            reference=sim.trend(dataset,'reference_temperature',sim.START,sim.END)
            self.assertEqual(sensor['samples'][50]['value'],expected)
            self.assertAlmostEqual(reference['samples'][50]['value'],23.9)
            self.assertEqual(sensor['unit'],'degC');self.assertIsNone(sensor['samples'][90]['value'])
            self.assertIn('X91',sensor['dataset']['retainedEvidenceGap'])
            self.assertFalse(sensor['dataset']['wholeFaultDiagnosisComplete'])

    def test_photo_purpose_is_retained_in_fixed_device_source_and_old_descriptors_still_read(self):
        context={'item':{'entityUid':'unit7-cabinet','entityRevision':'object:1'},
            'context':{'installationContextId':str(uuid4()),'hierarchyRevision':'tree:1'}}
        current = context['item'] | {'installationContextId':context['context']['installationContextId']}
        reader=SimpleNamespace(context_for_object=Mock(return_value=context),current_object=Mock(return_value=current))
        source=AnalysisSourceReader(reader,None,None,lambda:None,'owner')
        photo={'evidenceRef':'photo:field','sourceRevision':'a'*64,'contentVersionId':str(uuid4()),
            'sourceSha256':'b'*64,'selector':{'displayRevision':'c'*64},'displayAvailability':'available','photoPurpose':'field_record'}
        source.photos.resolve=Mock(return_value={'items':[photo]})
        descriptor=source.resolve('photo',{'entityUid':'unit7-cabinet','expectedEntityRevision':'object:1',
            'evidenceRef':'photo:field','photoPurpose':'field_record'})
        self.assertEqual(descriptor['photoPurpose'],'field_record')
        self.assertEqual(source.read('photo',descriptor)['photoPurpose'],'field_record')
        self.assertEqual(source.read('photo',descriptor)['item'],context['item'])
        reader.current_object.assert_called_with('unit7-cabinet','object:1')
        self.assertEqual(source.photos.resolve.call_args.args[0]['expectedHierarchyRevision'], 'tree:1')
        self.assertEqual(source.photos.resolve.call_args.args[0]['entityUid'],'unit7-cabinet')
        self.assertEqual(source.photos.resolve.call_args.args[0]['photoPurpose'],'field_record')
        old={k:v for k,v in descriptor.items() if k!='photoPurpose'}
        validate_descriptor('photo',old)
        with self.assertRaises(PreviewError):validate_descriptor('photo',descriptor|{'installationContextId':None,'expectedHierarchyRevision':None})

    def test_photo_annotation_metadata_uses_the_same_versioned_selection_and_denies_revoked_or_changed_identity(self):
        item={'entityUid':'sensor','entityRevision':'object:1','displayName':'Source display',
            'objectKind':'device','classification':{'code':'BTA','nameZh':'温度变送器','nameEn':'Temperature transmitter'},
            'identifiers':[{'role':'primary','value':'+CN1-1B4'}],'privateServerPath':'must not be returned'}
        reader=SimpleNamespace(current_object=Mock(return_value=item | {'installationContextId':None}))
        authorize=Mock();source=AnalysisSourceReader(reader,None,None,authorize,'owner')
        photo={'evidenceRef':'photo:sensor','sourceRevision':'a'*64,'contentVersionId':str(uuid4()),
            'sourceSha256':'b'*64,'selector':{'displayRevision':'c'*64}}
        descriptor={'entityUid':'sensor','expectedEntityRevision':'object:1','installationContextId':None,'expectedHierarchyRevision':None,
            'evidenceRef':'photo:sensor','expectedSourceRevision':'a'*64,'expectedContentVersionId':photo['contentVersionId'],
            'expectedSourceSha256':'b'*64,'expectedDisplayRevision':'c'*64}
        original=deepcopy(photo);source.photos.resolve=Mock(return_value={'items':[photo]})
        result=source.read('photo',descriptor)
        self.assertEqual(result['item'],{key:value for key,value in item.items() if key!='privateServerPath'})
        self.assertEqual(photo,original);self.assertGreaterEqual(authorize.call_count,2)
        reader.current_object.assert_called_once_with('sensor','object:1')
        for status,code in ((409,'ENGINEERING_CHANGED'),(403,'NOT_FOUND_OR_FORBIDDEN')):
            reader.current_object.side_effect=PreviewError(status,code)
            with self.assertRaises(PreviewError) as raised:source.read('photo',descriptor)
            self.assertEqual(raised.exception.code,code)
        reader.current_object.side_effect=None
        photo['sourceRevision']='d'*64
        with self.assertRaises(PreviewError):source.read('photo',descriptor)
        reader.current_object.return_value=item | {'installationContextId':str(uuid4())}
        with self.assertRaises(PreviewError) as changed:source.read('photo',descriptor)
        self.assertEqual(changed.exception.code,'NOT_FOUND_OR_FORBIDDEN')

    def test_saved_photo_can_show_the_current_location_without_replacing_the_reference(self):
        from apps.api.analysis_preview import relationships
        version = str(uuid4())
        selection = {'entityUid':'cabinet','expectedEntityRevision':'object:1',
                     'installationContextId':None,'expectedHierarchyRevision':None}
        descriptor = {**selection, 'evidenceRef':'photo:cabinet','expectedContentVersionId':version,
                      'expectedSourceRevision':'a'*64,'expectedSourceSha256':'b'*64,'expectedDisplayRevision':'c'*64}
        location = {'kind':'image_bbox','coordinateSpace':'oriented_display_normalized','regionKind':'label_region',
                    'renditionId':'saved-display','displayRevision':'c'*64,
                    'bbox':{'x':.72,'y':.18,'width':.05,'height':.01}}
        photo = {'evidenceRef':'photo:cabinet','sourceRevision':'d'*64,'contentVersionId':version,
                 'sourceSha256':'b'*64,'selector':location}
        item = {'entityUid':'cabinet','entityRevision':'object:1'}
        reader = SimpleNamespace(detail=Mock(return_value={'item':item}),
                                 current_object=Mock(return_value=item | {'installationContextId':None}))
        source = AnalysisSourceReader(reader, None, None, lambda:None, 'owner', allow_retained_photo_image=True)
        source.photos.resolve = Mock(return_value={'items':[photo]})
        image = {'content':b'fixed bytes','sha256':'c'*64}
        def read_image(body):
            if body['expectedSourceRevision'] != photo['sourceRevision']:
                raise PreviewError(409, 'SOURCE_CHANGED')
            return image
        source.photos.content = Mock(side_effect=read_image)

        result = source.read('photo', descriptor)
        self.assertIsNone(result['selector'])
        self.assertEqual(result['currentPhotoSelector'], location)
        self.assertEqual(result['anchorUnavailableReason'], 'PHOTO_LOCATION_CHANGED')
        expected = descriptor | {'expectedSourceRevision':'d'*64}
        for representation in (None, 'full_resolution_avif'):
            with self.subTest(representation=representation):
                request = expected if representation is None else expected | {'representation': representation}
                self.assertEqual(source.content('photo', descriptor, photo_representation=representation), image)
                source.photos.content.assert_called_with(request)
        self.assertEqual(descriptor['expectedSourceRevision'], 'a'*64)
        fixed = [({'evidenceRefId':'device', 'sourceKind':'object'}, selection),
                 ({'evidenceRefId':'photo', 'sourceKind':'photo'}, descriptor)]
        value = relationships(source, fixed, None)
        self.assertEqual([(row['fromRef'],row['toRef'],row['kind'],row['anchor']) for row in value['items']],
                         [('device','photo','photo_association',None)])
        self.assertEqual(value['gaps'], [{'evidenceRefId':'photo', 'reason':'PHOTO_LOCATION_CHANGED'}])

        for changed in ({'evidenceRef':'photo:another'}, {'contentVersionId':str(uuid4())},
                        {'sourceSha256':'e'*64}, {'selector':None}, {'selector':{'displayRevision':'f'*64}}):
            with self.subTest(changed=changed):
                source.photos.resolve.return_value = {'items':[photo | changed]}
                source.photos.content.reset_mock()
                with self.assertRaises(PreviewError):
                    source.read('photo', descriptor)
                self.assertEqual(relationships(source, fixed, None)['items'], [])
                with self.assertRaises(PreviewError):
                    source.content('photo', descriptor)
                source.photos.content.assert_called_once_with(descriptor)

        for error in (PreviewError(403,'FORBIDDEN'), PreviewError(409,'CONTENT_CHANGED')):
            with self.subTest(code=error.code):
                source.photos.resolve.reset_mock()
                source.photos.content.side_effect = error
                with self.assertRaises(PreviewError) as raised:
                    source.content('photo', descriptor)
                self.assertEqual(raised.exception.code, error.code)
                source.photos.resolve.assert_not_called()

    def test_recommended_photo_and_drawing_cannot_register_a_changed_source_revision(self):
        context={'item':{'entityUid':'sensor','entityRevision':'r1'},'context':None}
        reader=SimpleNamespace(context_for_object=Mock(return_value=context))
        source=AnalysisSourceReader(reader,None,None,lambda:None,'owner')
        row={'evidenceRef':'fixed','sourceRevision':'a'*64,'contentSha256':'b'*64,'availability':'available',
            'contentVersionId':str(uuid4()),'sourceSha256':'b'*64,'selector':{'displayRevision':'c'*64},'displayAvailability':'available'}
        selection={'entityUid':'sensor','expectedEntityRevision':'r1','evidenceRef':'fixed','expectedSourceRevision':'a'*64}
        source.photos.resolve=Mock(return_value={'items':[row]})
        with patch('apps.api.analysis_source_reader.SceneEvidenceReader') as drawings:
            drawings.return_value.resolve.return_value={'items':[row]}
            for kind in ('photo','drawing'):
                self.assertEqual(source.resolve(kind,selection)['expectedSourceRevision'],'a'*64)
                with self.assertRaises(PreviewError) as error:source.resolve(kind,selection|{'expectedSourceRevision':'d'*64})
                self.assertEqual(error.exception.code,'SOURCE_CHANGED')
                with self.assertRaises(PreviewError):source.resolve(kind,selection|{'expectedSourceRevision':'not-a-hash'})

    def test_descriptors_reject_urls_owner_fields_and_false_versions(self):
        value={'modelAssetId':str(uuid4()),'modelVersionId':str(uuid4()),'contentRevision':'fixed:1','sha256':'a'*64}
        validate_descriptor('model',value)
        for key in ('url','ownerId','sourceKind','sourceBody'):
            with self.assertRaises(PreviewError):validate_descriptor('model',{**value,key:'client value'})
        with self.assertRaises(PreviewError):validate_descriptor('model',{**value,'sha256':'bad'})
        with self.assertRaises(PreviewError):validate_descriptor('work_order',{'orderId':'A','orderRevision':True,'snapshotSha256':'a'*64})


class FullWorkOrderHistoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture=orders.WorkOrderTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.fixture.seed();self.orders=self.fixture.orders

    def reference(self):
        return self.orders.capture({'orderId':'DEMO-PDS-WO-001','expectedOrderRevision':1},'synthetic-admin',lambda:None)

    def test_capture_keeps_complete_order_events_rules_and_investigation_after_change(self):
        ref=self.reference();before=self.orders.fixed_snapshot(ref)
        self.fixture.action(self.fixture.first(),'accept')
        self.assertEqual(self.orders.fixed_snapshot(ref),before)
        self.assertEqual(before['state'],'open');self.assertEqual(len(before['events']),1)
        self.assertIn('investigation',before);self.assertIn('targets',before);self.assertIn('diagnosis',before)
        self.assertEqual(self.orders.capture({'orderId':before['orderId'],'expectedOrderRevision':2},'synthetic-admin',lambda:None)['orderRevision'],2)

    def test_capture_authorization_failure_rolls_back_without_revising_order(self):
        calls=[]
        def guard():
            calls.append(1)
            if len(calls)==2:raise PreviewError(403,'FORBIDDEN')
        with self.assertRaises(PreviewError):self.orders.capture({'orderId':'DEMO-PDS-WO-001','expectedOrderRevision':1},'synthetic-admin',guard)
        with self.orders.library.connect() as db:self.assertEqual(db.execute('select count(*) from work_order_snapshots').fetchone()[0],0)
        self.assertEqual(self.fixture.first()['orderRevision'],1)

    def test_missing_history_and_changed_hash_do_not_return_current_order(self):
        ref=self.reference()
        for body in ({**ref,'orderRevision':2},{**ref,'snapshotSha256':'b'*64}):
            with self.assertRaises(PreviewError):self.orders.fixed_snapshot(body)
        with self.orders.library.connect() as db:
            for sql in ('update work_order_snapshots set actor=actor','delete from work_order_snapshots'):
                with self.assertRaises(sqlite3.IntegrityError):db.execute(sql)

    def test_fixed_analysis_link_is_idempotent_and_does_not_flow_order_state(self):
        body={'requestId':str(uuid4()),'orderId':'DEMO-PDS-WO-001','expectedOrderRevision':1,
              'analysisSessionId':str(uuid4()),'analysisRevision':1,'analysisSha256':'a'*64}
        check=Mock();first=self.orders.link_analysis(body,'synthetic-admin',lambda:None,check)
        self.assertEqual(self.orders.link_analysis(body,'synthetic-admin',lambda:None,check),first)
        current=self.fixture.first();self.assertEqual((current['state'],current['orderRevision']),('open',2))
        self.assertEqual(current['analysisLinks'][0]['analysisRevision'],1)
        self.assertEqual(len(current['events']),2);self.assertGreaterEqual(check.call_count,4)
        with self.assertRaises(PreviewError):self.orders.link_analysis({**body,'requestId':str(uuid4())},'synthetic-admin',lambda:None,check)
        with self.assertRaises(PreviewError):self.orders.link_analysis(body,'synthetic-admin',lambda:None,lambda:(_ for _ in ()).throw(PreviewError(403,'FORBIDDEN')))


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.reader=SimpleNamespace(project_code='Demo-PDS')
        self.source=AnalysisSourceReader(self.reader,None,None,lambda:None,'synthetic-admin')
        def object_for(rds):
            return {'item':{'entityUid':rds,'entityRevision':'object:1','objectScope':'definition','objectKind':'cabinet' if rds=='=WEC+CN1' else 'device',
                'installationContextId':None,'definitionParentEntityUid':None if rds=='=WEC+CN1' else '=WEC+CN1'},'context':None}
        self.source._rds=Mock(side_effect=object_for)
        self.photo={'evidenceRef':'photo:synthetic','displayAvailability':'not_checked','selector':{'displayRevision':'a'*64}}
        self.source.photos.resolve=Mock(return_value={'items':[self.photo]})
        patcher=patch('apps.api.analysis_source_reader.SceneEvidenceReader');self.drawing=patcher.start();self.addCleanup(patcher.stop)
        self.drawing.return_value.resolve.return_value={'items':[{'availability':'available','evidenceRef':'drawing:synthetic'}]}

    def test_eligible_requires_all_components_parentage_drawing_and_real_photo_region(self):
        value=self.source.qualify('13004');self.assertTrue(value['eligible']);self.assertEqual(len(value['components']),3)
        self.assertEqual(value['locationGranularity'],'source_label');self.assertFalse(value['engineeringConfirmation'])
        self.assertEqual(value['sourceKind'],'simulated');self.assertIsNotNone(value['photo'])
        channel=value['components'][1]
        self.assertEqual(channel['referenceKind'],'module_channel');self.assertEqual(channel['channelAddress'],'IX.1')
        self.assertEqual(channel['selection'],value['components'][2]['selection'])
        self.assertFalse(channel['channelIdentityConfirmed'])

    def test_missing_component_or_wrong_cabinet_is_not_relabelled_complete(self):
        original=self.source._rds.side_effect
        def wrong(rds):
            value=original(rds)
            if rds.endswith('105A3'):value['item']['definitionParentEntityUid']='other-cabinet'
            return value
        self.source._rds.side_effect=wrong
        value=self.source.qualify('13004');self.assertFalse(value['eligible']);self.assertEqual(value['gaps'],['CABINET_MEMBERSHIP_UNRESOLVED'])
        self.source._rds.side_effect=PreviewError(409,'DIAGNOSTIC_OBJECT_UNRESOLVED')
        self.assertFalse(self.source.qualify('13003')['eligible'])

    def test_no_photo_region_or_drawing_is_a_gap(self):
        self.photo['selector']=None
        self.assertFalse(self.source.qualify('13003')['eligible'])
        self.photo['selector']={'displayRevision':'a'*64};self.drawing.return_value.resolve.return_value={'items':[]}
        self.assertFalse(self.source.qualify('13003')['eligible'])

    def test_source_revocation_propagates_without_cached_object_details(self):
        self.source._rds.side_effect=PreviewError(403,'FORBIDDEN')
        with self.assertRaises(PreviewError):self.source.qualify('13004')

    def test_rehearsal_reads_do_not_repeat_photo_qualification_or_hide_missing_evidence_cases(self):
        self.source.qualify=Mock(side_effect=AssertionError('Unnecessary photo prerequisite'))
        dataset=sim.identity('13003')
        selector={'datasetId':dataset['datasetId'],'datasetRevision':dataset['datasetRevision'],'eventId':dataset['datasetId']+'-event-1'}
        descriptor=self.source.resolve('alarm',selector)
        value=self.source.read('alarm',descriptor)
        self.assertEqual(value['mappingKind'],'simulated_reference');self.assertEqual(len(value['items']),2)
        self.source.qualify.assert_not_called()
