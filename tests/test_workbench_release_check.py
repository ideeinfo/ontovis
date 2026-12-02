from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from apps.api.user_sessions import COOKIE
from tools.check_workbench_13002 import BrowserCheck, PASSWORD_ENV, USERNAME_ENV, signed_in
from tools.check_workbench_release import (RECEIPT, SOURCE_RELEASE_ENV, SOURCE_SERVICES, build_identity,
    candidate, load_evidence_case, promote, record)


class WorkbenchBrowserReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.dist = self.root/'dist'
        (self.dist/'assets').mkdir(parents=True)
        (self.dist/'index.html').write_text('<script src="/assets/index.js"></script>')
        (self.dist/'assets/index.js').write_text('console.info("synthetic workbench")')
        self.output = self.root/'checks'
        self.release = 'a'*40
        self.marker = self.root/'activation-ran'
        self.source_command = self.root/'source-probe'
        self.command = [sys.executable,'-c','import os,sys; from pathlib import Path; '
                        'Path(sys.argv[1]).write_text(os.environ[sys.argv[2]])',str(self.marker),SOURCE_RELEASE_ENV]

    def promote(self):
        return promote(self.dist,self.release,self.output,self.command,self.source_command)

    def test_public_login_pins_both_releases_before_using_the_account(self):
        frontend, backend = 'a'*40, 'b'*40
        origin = 'https://release-check.invalid'

        def response(payload, headers=b''):
            return Mock(returncode=0, stdout=b'HTTP/1.1 200 OK\r\n'+headers+b'\r\n'+json.dumps(payload).encode())

        for served_front, served_back, expected_back, ok in (
            (frontend, frontend, None, True), (frontend, backend, backend, True),
            (frontend, backend, None, False), (frontend, frontend, backend, False),
            (backend, backend, backend, False),
        ):
            with self.subTest(served_front=served_front, served_back=served_back, expected_back=expected_back):
                replies = [
                    response(dict(status='ok',frontendRelease=served_front,backendRelease=served_back)),
                    response(dict(state='signedOut',sessionRevision=1)),
                    response(dict(state='active',sessionRevision=2),
                             f'Set-Cookie: {COOKIE}={uuid4().hex}; Secure; HttpOnly\r\n'.encode()),
                    response(dict(state='signedOut')),
                ]
                with patch.dict('os.environ',{USERNAME_ENV:'fixture',PASSWORD_ENV:uuid4().hex}), \
                        patch('tools.check_workbench_13002.subprocess.run',side_effect=replies) as request:
                    if ok:
                        with signed_in(origin,frontend,expected_back) as cookies:
                            self.assertEqual(len(cookies),1)
                    else:
                        with self.assertRaisesRegex(RuntimeError,'expected frontend and backend'):
                            with signed_in(origin,frontend,expected_back):
                                self.fail('Entered the rejected deployment')
                paths=['/health','/api/session','/api/session/login','/api/session/logout'] if ok else ['/health']
                self.assertEqual(len(request.call_args_list),len(paths))
                for call,path in zip(request.call_args_list,paths):
                    self.assertEqual(call.kwargs['input'].splitlines()[0],f'url = "{origin}{path}"'.encode())

    def test_independent_browser_closes_on_failure_while_the_conversation_stays_open(self):
        browser = BrowserCheck('unused', self.output, 'chrome')
        with patch.object(browser, 'call') as cli:
            with browser.session('models'):
                with self.assertRaisesRegex(ValueError, 'failed check'):
                    with browser.session('model-info'):
                        self.assertEqual(browser.sessions, {'models', 'model-info'})
                        raise ValueError('failed check')
                self.assertEqual(browser.sessions, {'models'})
            browser.close()
        self.assertEqual([call.args[:2] for call in cli.call_args_list],
                         [('models','open'), ('model-info','open'), ('model-info','close'), ('models','close')])

    def test_cleanup_closes_other_browsers_and_can_retry_a_failed_close(self):
        browser = BrowserCheck('unused', self.output, 'chrome')
        browser.sessions.update(('manager', 'viewer'))
        def close(role, *args, **kwargs):
            if role == 'manager':
                raise RuntimeError('close failed')
        with patch.object(browser, 'call', side_effect=close):
            with self.assertRaisesRegex(RuntimeError, 'close failed'):
                browser.close()
        self.assertEqual(browser.sessions, {'manager'})
        with patch.object(browser, 'call') as retry:
            browser.close()
        retry.assert_called_once_with('manager','close',timeout=20)
        self.assertFalse(browser.sessions)

    def inventory(self, release):
        return {service:dict(health='healthy',release=release) for service in SOURCE_SERVICES}

    def receipt(self, **overrides):
        value = dict(mode='candidate',release=self.release,passed=True,**build_identity(self.dist),
                     results={'13002':{'tested':True},'assistantModelUsage':{'tested':True},
                              'analysisSaveRecovery':{'tested':True},'fixedEvidenceAccess':{'tested':True},
                              'imageryRecovery':{'tested':True},'cockpitNavigation':{'tested':True}})
        record(self.output/'candidate',{**value,**overrides})

    def test_failed_or_unrelated_receipts_never_run_activation(self):
        for bad in ({'passed':False},{'release':'b'*40},
                    {'results':{'13002':{'tested':True},'assistantModelUsage':{'tested':True},
                                'analysisSaveRecovery':{'tested':True},'fixedEvidenceAccess':{'tested':True}}}):
            self.receipt(**bad)
            with self.assertRaises(RuntimeError):
                self.promote()
            self.assertFalse(self.marker.exists())

    def test_asset_change_blocks_activation_even_when_index_matches(self):
        self.receipt()
        (self.dist/'assets/index.js').write_text('console.info("other build")')
        with self.assertRaisesRegex(RuntimeError,'differs'):
            self.promote()
        self.assertFalse(self.marker.exists())

    def test_matching_build_can_run_activation(self):
        self.receipt()
        source = 'b'*40
        with patch('tools.check_workbench_release.source_probe',
                   side_effect=[self.inventory(source),dict(sourceRelease=source,compatible=True),self.inventory(source)]):
            value = self.promote()
        self.assertEqual(build_identity(self.dist)['distSha256'],value['distSha256'])
        self.assertEqual(self.marker.read_text(),source)

    def test_failed_browser_run_replaces_a_previous_pass(self):
        self.receipt()
        browser = Mock()
        with patch('tools.check_workbench_release.cockpit_navigation',side_effect=RuntimeError('simulated failure')):
            with self.assertRaisesRegex(RuntimeError,'simulated failure'):
                candidate(browser,self.release,self.dist,self.output/'candidate')
        browser.close.assert_called_once_with()
        receipt = json.loads((self.output/'candidate'/RECEIPT).read_text())
        self.assertFalse(receipt['passed'])
        with self.assertRaises(RuntimeError):
            self.promote()
        self.assertFalse(self.marker.exists())

    def test_source_change_rechecks_compatible_runtime_before_activation(self):
        self.receipt()
        before,later = 'b'*40,'c'*40
        with patch('tools.check_workbench_release.source_probe',side_effect=[
            self.inventory(before),dict(sourceRelease=before,compatible=True),self.inventory(later),
            dict(sourceRelease=later,compatible=True),self.inventory(later),
        ]) as probe:
            self.assertEqual(self.promote()['sourceRelease'],later)
        checks = [entry.args[2] for entry in probe.call_args_list if entry.args[1]=='compatibility']
        self.assertEqual(checks,[before,later])
        self.assertEqual(self.marker.read_text(),later)
        checked = json.loads((self.output/'preflight'/RECEIPT).read_text())
        self.assertTrue(checked['passed'])
        self.assertEqual(checked['runtimeChecks'],[self.inventory(before),self.inventory(later),self.inventory(later)])

    def test_mixed_source_or_failed_compatibility_leaves_activation_untouched(self):
        self.receipt()
        source = 'b'*40
        mixed = self.inventory(source)
        mixed['ontobase-api']['release'] = 'c'*40
        for replies in ([mixed], [self.inventory(source),dict(sourceRelease=source,compatible=False),self.inventory(source)]):
            with patch('tools.check_workbench_release.source_probe',side_effect=replies):
                with self.assertRaises(RuntimeError):
                    self.promote()
            self.assertFalse(self.marker.exists())
            self.assertFalse(json.loads((self.output/'preflight'/RECEIPT).read_text())['passed'])

    def evidence_case(self):
        uid = lambda index: str(UUID(int=index))
        cards = [dict(kind='document',pageNumber=page,documentId=uid(index),contentVersionId=uid(index+10),
                      knowledgeReleaseId=uid(index+20),sourceSha256='b'*64)
                 for index,page in enumerate((53,9),1)]
        cards.extend(dict(kind='drawing',pageNumber=page,drawingUid=f'Demo-PDS:drawing:{page}',contentSha256='c'*64)
                     for page in (89,189,228))
        cards.append(dict(kind='work_order',orderId='DEMO-SYNTHETIC-008',orderRevision=6))
        for index,card in enumerate(cards,40):
            card.update(cardId=f'card-{index}',evidenceRefId=uid(index),sourceRevision='d'*64)
        return dict(analysisSessionId=uid(10),analysisRevision=3,contentSha256='e'*64,datasetRevision='f'*64,cards=cards)

    def test_13001_manifest_preserves_source_pins(self):
        case = self.evidence_case()
        path = self.root/'13001.json'
        path.write_text(json.dumps(case))
        self.assertEqual(load_evidence_case(path),case)

    def test_13001_manifest_rejects_different_pages_and_duplicate_references(self):
        path = self.root/'13001.json'
        case = self.evidence_case()
        case['cards'][0]['pageNumber'] = 54
        path.write_text(json.dumps(case))
        with self.assertRaisesRegex(RuntimeError,'both manual pages'):
            load_evidence_case(path)
        case['cards'][0]['pageNumber'] = 53
        case['cards'][0]['evidenceRefId'] = case['cards'][1]['evidenceRefId']
        path.write_text(json.dumps(case))
        with self.assertRaisesRegex(RuntimeError,'13001'):
            load_evidence_case(path)
