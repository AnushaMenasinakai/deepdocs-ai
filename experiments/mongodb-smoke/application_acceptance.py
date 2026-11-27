"""D7 A1-A3 only. Manual unittest entry point; never part of smoke.py.

Runner prerequisites and unexecuted status: application_acceptance.md.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import time
import unittest

from application_fixture import Application, database, environment


class Evidence:
    def __init__(self):
        self.started = time.monotonic()
        self.failed = False
        self.value = dict(mode='application', complete=False, progress=[])

    def checkpoint(self, stage, **fields):
        self.value.update(last_stage=stage, seconds=time.monotonic()-self.started)
        self.value['progress'].append(dict(stage=stage, seconds=self.value['seconds'], **fields))
        self.value['progress'] = self.value['progress'][-128:]
        self.write()

    def write(self):
        # Same-directory replacement: readers see either complete old JSON or
        # complete new JSON. Never serialize exception messages or request data.
        target = Path('/evidence/application.json')
        try:
            with target.with_suffix('.tmp').open('w') as stream:
                json.dump(self.value, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(target.with_suffix('.tmp'), target)
        except OSError:
            self.failed = True
            self.value['complete'] = False
            print('Application evidence write failed: OSError', flush=True)


evidence = None  # spawned application imports must not overwrite parent evidence


def checkpoint(stage, **fields):
    if evidence is not None:
        evidence.checkpoint(stage, **fields)


class ApplicationAcceptance(unittest.TestCase):
    # One authoritative suite-lifetime registry. Never clear it, including after
    # failures: retained handles and sticky provider evidence belong to the suite.
    apps = []
    boundaries = []

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(cls.cleanup_apps, cls.apps)
        cls.config = environment()
        cls.client, cls.db = database(cls.config)
        cls.addClassCleanup(cls.client.close)  # also runs after failed setUpClass
        # Separate fresh database required. Never reuse the primitive fixtures.
        if cls.db.list_collection_names():
            cls.client.close()
            raise RuntimeError('Application acceptance requires an empty owned database')
        from storage_schema import setup_storage_schema
        setup_storage_schema(cls.db)
        cls.db.d7_ownership.insert_one({'_id': cls.config['database'], 'purpose': 'd7-application-only'})
        from lifecycle import fixtures
        cls.pdf = fixtures()[0][0]  # existing generated synthetic PDF utility

    @classmethod
    def tearDownClass(cls):
        # No dropDatabase: runner must reverify container/database ownership.
        assert cls.db.d7_ownership.find_one({'_id': cls.config['database']})['purpose'] == 'd7-application-only'
        cls.client.close()

    def setUp(self):
        # unittest cleanups run even when setUp fails (unlike tearDown).
        self.addCleanup(self.cleanup_apps, self.apps)
        self.require_quiescence()
        self.new_identities()

    def new_identities(self):
        from bson import ObjectId
        from datetime import datetime, timezone
        from security import hash_password
        self.owner, self.other, self.base = ObjectId(), ObjectId(), ObjectId()
        self.password = 'Synthetic-D7-only-password'
        for owner in (self.owner, self.other):
            self.db.users.insert_one({'_id': owner, 'name': 'Synthetic D7',
                'email': str(owner) + '@example.com', 'approved': True, 'enabled': True,
                'password_hash': asyncio.run(hash_password(self.password)),
                'created_at': datetime.now(timezone.utc)})
        self.db.knowledge_bases.insert_one({'_id': self.base, 'owner_id': self.owner,
            'name': 'Synthetic D7', 'description': None,
            'created_at': datetime.now(timezone.utc), 'updated_at': datetime.now(timezone.utc),
            '_document_ids': [], '_document_revision': 0})

    @staticmethod
    def cleanup_apps(apps):
        checkpoint('cleanup_start', owners=len(apps))
        failures = []
        for index, app in enumerate(apps):
            try:
                checkpoint('cleanup_owner_start', owner=index)
                app.release_work()
                app.stop()
            except BaseException as error:
                failures.append((index, app.cleanup_status, type(error).__name__))
                checkpoint('cleanup_owner_failed', owner=index, error_category=type(error).__name__)
            else:
                checkpoint('cleanup_owner_complete', owner=index)
        unresolved = []
        attempts = []
        for index, app in enumerate(apps):
            # Evidence checks are independent too: one damaged handle must not
            # prevent reporting other unresolved owners or provider attempts.
            try:
                if not app.confirmed_stopped():
                    unresolved.append((index, app.process.pid))
            except BaseException as error:
                failures.append((index, 'ownership_check_failed', type(error).__name__))
            try:
                if app.provider_attempts():
                    attempts.append((index, app.provider_attempts()))
            except BaseException as error:
                failures.append((index, 'provider_evidence_unavailable', type(error).__name__))
        checkpoint('cleanup_complete', failed=bool(failures or unresolved or attempts),
                   unresolved=len(unresolved), provider_attempts=bool(attempts))
        if failures or unresolved or attempts:
            raise AssertionError(f'Owned cleanup failures={failures}; unresolved owners={unresolved}; '
                                 f'provider attempts={attempts}; container teardown may be required')

    def require_quiescence(self):
        self.assertTrue(all(a.confirmed_stopped() for a in self.apps),
                        'Scenario/recovery blocked: prior owned writer unresolved')
        self.assertFalse([(i, a.provider_attempts()) for i, a in enumerate(self.apps)
                          if a.provider_attempts()], 'Prior provider attempt blocks acceptance')

    def start(self, boundary=None):
        return Application(self.apps, boundary)

    def login(self, app, owner=None):
        status, body = app.call(method='POST', path='/api/auth/login', data={
            'email': str(owner or self.owner) + '@example.com', 'password': self.password})
        self.assertEqual(status, 200)
        return body['access_token']

    def upload_args(self, token):
        return dict(method='POST', path=f'/api/knowledge-bases/{self.base}/documents',
                    token=token, pdf=self.pdf)

    def document(self):
        return self.db.documents.find_one({'owner_id': self.owner, 'knowledge_base_id': self.base})

    def intent(self):
        return self.db.storage_operation_intents.find_one({'owner_id': self.owner,
            'knowledge_base_id': self.base, 'operation_type': 'upload'})

    def quota(self):
        return self.db.storage_quota_ledger.find_one({'_id': 'pdf_payload_v1'})

    def committed(self):
        doc, intent, ledger = self.document(), self.intent(), self.quota()
        self.assertIsNotNone(doc)
        self.assertIsNotNone(intent)
        self.assertIsNotNone(ledger)
        matches = [e for e in ledger['entries'] if
                   e['document_id'] == doc['_id'] or e['operation_id'] == intent['_id']]
        self.assertEqual(matches, [dict(operation_id=intent['_id'], document_id=doc['_id'],
            owner_id=self.owner, knowledge_base_id=self.base, bytes=len(self.pdf), state='committed')])
        self.assertEqual(intent['stage'], 'published')
        self.assertEqual(intent['quota_state'], 'committed')
        self.assertEqual(intent['reconciliation_status'], 'none')
        for row in (doc, intent):
            self.assertEqual(row['owner_id'], self.owner)
            self.assertEqual(row['knowledge_base_id'], self.base)
        self.assertEqual(intent['document_id'], doc['_id'])
        self.assertEqual(intent['file_id'], doc['_id'])
        self.assertEqual(intent['expected_size'], len(self.pdf))
        self.assertEqual(doc['storage_operation_id'], intent['_id'])
        self.assertEqual(doc['storage_backend'], 'gridfs')
        self.assertEqual(doc['storage_file_id'], doc['_id'])
        self.assertEqual(doc['file_size'], len(self.pdf))
        self.assertEqual(doc['storage_checksum'], intent['checksum'])

    def published_chunks(self):
        doc = self.document()
        chunks = list(self.db.document_chunks.find({'document_id': doc['_id']}))
        self.assertEqual(doc['status'], 'processed')
        self.assertNotIn('_operation', doc)
        self.assertGreater(len(chunks), 0)
        self.assertEqual(len(chunks), doc['chunk_count'])
        for chunk in chunks:
            self.assertEqual(chunk['generation'], doc['chunk_generation'])
            self.assertEqual(chunk['owner_id'], self.owner)
            self.assertEqual(chunk['knowledge_base_id'], self.base)

    def protected_claim(self, claim):
        doc = self.document()
        self.assertEqual(doc['_operation'], claim['_operation'])
        self.assertEqual(doc['_operation_meta'], claim['_operation_meta'])
        meta = doc['_operation_meta']
        self.assertEqual(meta['token'], claim['_operation'])
        self.assertEqual(meta['type'], 'processing')
        self.assertEqual(meta['stage'], 'extraction')
        self.assertEqual(meta['last_acknowledged_stage'], 'claimed')
        self.assertEqual(meta['outcome'], 'in_progress')
        self.assertIsNone(meta['error_category'])
        self.assertNotEqual(doc['status'], 'processed')
        self.assertNotIn('chunk_generation', doc)
        self.assertEqual(self.db.document_chunks.count_documents({'document_id': doc['_id']}), 0)
        self.committed()

    def blocked_processing(self, app, token, claim):
        response = app.call(method='POST', path=f"/api/documents/{claim['_id']}/process", token=token)
        self.assertEqual(response, (409, {'detail': 'A document operation is already in progress. Please retry later.'}))
        self.protected_claim(claim)

    def original(self, identifier):
        from gridfs import GridFSBucket
        meta = self.db['pdf_blobs.files'].find_one({'_id': identifier})
        self.assertEqual(meta['metadata']['owner_id'], self.owner)
        self.assertEqual(meta['metadata']['knowledge_base_id'], self.base)
        with GridFSBucket(self.db, bucket_name='pdf_blobs').open_download_stream(identifier) as stream:
            data = stream.read()
        self.assertEqual(data, self.pdf)
        self.assertEqual(self.intent()['checksum'], hashlib.sha256(data).hexdigest())
        self.assertEqual(self.db['pdf_blobs.files'].count_documents({'_id': identifier}), 1)

    def test_a1_upload_restart_reprocess_owner_isolation(self):
        app = self.start()
        token = self.login(app)
        self.assertEqual(app.call(**self.upload_args(token))[0], 201)
        doc = self.document()
        self.original(doc['_id'])
        self.committed()
        path = f"/api/documents/{doc['_id']}/process"
        self.assertEqual(app.call(method='POST', path=path, token=token)[0], 200)
        first = self.document()['chunk_generation']
        self.published_chunks()
        quota = self.quota()
        app.stop()
        restarted = self.start()
        self.assertNotEqual(app.scratch, restarted.scratch)
        token = self.login(restarted)
        self.assertEqual(restarted.call(method='POST', path=path, token=token)[0], 200)
        self.assertNotEqual(self.document()['chunk_generation'], first)
        self.assertEqual(self.quota(), quota)
        self.committed()
        self.published_chunks()
        self.original(doc['_id'])
        foreign = self.login(restarted, self.other)
        before = self.document()
        for method, endpoint in [('GET', f"/api/documents/{doc['_id']}"),
                                 ('POST', path), ('DELETE', f"/api/documents/{doc['_id']}")]:
            self.assertEqual(restarted.call(method=method, path=endpoint, token=foreign)[0], 404)
        self.assertEqual(self.document(), before)
        self.assertEqual(self.quota(), quota)

    def test_a2_owned_application_interruption_and_reviewed_recovery(self):
        for boundary in ('stored', 'published'):
            with self.subTest(boundary=boundary):
                checkpoint('a2_boundary_start', boundary=boundary)
                # Never erase the registry, including failed startup handles.
                self.require_quiescence()
                if boundary == 'published':
                    self.new_identities()
                first = len(self.apps)
                try:
                    self.interruption_boundary(boundary)
                finally:
                    self.cleanup_apps(self.apps[first:])

    def interruption_boundary(self, boundary):
        from storage_intents import IntentIdentity, IntentConflict
        from gridfs_growth_recovery import review_publication, apply_publication
        app = self.start(boundary)
        app.pipe.send(('begin', self.upload_args(self.login(app))))
        app.receive('begun')
        self.assertTrue(app.entered.wait(15), 'Upload did not reach boundary')
        checkpoint('a2_boundary_reached', boundary=boundary)
        row = self.intent()
        identifier = row['document_id']
        self.original(identifier)

        self.assertEqual(row['quota_state'], 'reserved')
        self.assertEqual(self.document() is not None, boundary == 'published')
        held = self.quota()
        app.stop(abrupt=True)
        checkpoint('a2_writer_stopped', boundary=boundary)
        restarted = self.start()
        self.assertEqual(self.quota(), held)
        identity = IntentIdentity(row['_id'], identifier, self.owner, self.base)
        from datetime import datetime, timezone
        self.db.storage_operation_intents.update_one({'_id': row['_id']},
            {'$set': {'heartbeat_at': datetime(2000, 1, 1, tzinfo=timezone.utc)}})
        with self.assertRaises(IntentConflict):
            review_publication(self.db, identity, maintenance={})
        # The only upload worker was in the joined process. Restart has
        # no dispatched request; no arbitrary heartbeat grants authority.
        evidence = dict(operator='d7_fixture', evidence_id=boundary,
                        writers_stopped=True, inflight_resolved=True)
        restarted.stop()
        self.require_quiescence()
        plan = review_publication(self.db, identity, maintenance=evidence)
        self.assertEqual(apply_publication(self.db, identity,
            review_token=plan['review_token'], maintenance=evidence), 'finalized')
        committed = self.quota()
        plan = review_publication(self.db, identity, maintenance=evidence)
        self.assertEqual(apply_publication(self.db, identity,
            review_token=plan['review_token'], maintenance=evidence), 'already_finalized')
        self.assertEqual(self.quota(), committed)
        self.assertEqual(self.intent()['quota_state'], 'committed')
        self.committed()
        self.original(identifier)
        self.boundaries.append(boundary)
        checkpoint('a2_boundary_complete', boundary=boundary)

    def test_a3_parser_cancellation_retains_lease_until_child_exit(self):
        app = self.start('parser')
        token = self.login(app)
        self.assertEqual(app.call(**self.upload_args(token))[0], 201)
        doc = self.document()
        held = self.quota()
        app.pipe.send(('begin', dict(method='POST', path=f"/api/documents/{doc['_id']}/process", token=token)))
        app.receive('begun')
        self.assertTrue(app.entered.wait(15), 'Real parser did not reach exit barrier')
        claim = self.document()
        app.pipe.send(('cancel',))
        app.receive('cancelled')
        app.pipe.send(('leases',))
        paths = app.receive('leases')
        self.assertTrue(paths)
        self.assertTrue(all(Path(p).is_file() for p in paths))
        self.protected_claim(claim)
        self.blocked_processing(app, token, claim)
        self.assertEqual(self.quota(), held)
        # Shutdown must drain the real parser, not cancel its completion handle.
        app.begin_stop()
        self.assertTrue(app.draining.wait(10), 'Production shutdown did not enter drain')
        self.assertFalse(app.release.is_set())
        self.assertTrue(app.process.is_alive())
        self.assertTrue(all(Path(p).is_file() for p in paths))
        self.protected_claim(claim)
        app.release_work()
        app.stop()
        self.assertTrue(all(not Path(p).exists() for p in paths))
        self.original(doc['_id'])
        self.assertEqual(self.quota(), held)
        self.protected_claim(claim)
        restarted = self.start()
        self.blocked_processing(restarted, self.login(restarted), claim)

    def test_a3_abrupt_owned_parser_exit_is_not_success(self):
        app = self.start('parser_crash')
        token = self.login(app)
        self.assertEqual(app.call(**self.upload_args(token))[0], 201)
        doc = self.document()
        held = self.quota()
        app.pipe.send(('begin', dict(method='POST', path=f"/api/documents/{doc['_id']}/process", token=token)))
        app.receive('begun')
        self.assertTrue(app.entered.wait(15))
        claim = self.document()
        app.pipe.send(('leases',))
        paths = app.receive('leases')
        self.assertTrue(paths)
        self.assertTrue(all(Path(p).is_file() for p in paths))
        app.release_work()  # test child exits 71; production supervisor must reap it
        app.pipe.send(('finish',))
        self.assertEqual(app.receive('result'), (503, {'detail':
            'Processing outcome could not be confirmed. Service review is required.'}))
        self.protected_claim(claim)
        self.blocked_processing(app, token, claim)
        self.assertEqual(self.quota(), held)
        self.original(doc['_id'])
        app.stop()
        self.assertTrue(all(not Path(p).exists() for p in paths))


if __name__ == '__main__':
    import json
    import sys
    import time
    import resource
    class EvidenceResult(unittest.TestResult):
        def __init__(self):
            super().__init__()
            self.rows = []
            self.subtests = []
        def startTest(self, test):
            super().startTest(test)
            checkpoint('test_start', test=test._testMethodName)
        def stopTest(self, test):
            super().stopTest(test)
            checkpoint('test_complete', test=test._testMethodName)
        def addSubTest(self, test, subtest, err):
            super().addSubTest(test, subtest, err)
            self.subtests.append(dict(boundary=subtest.params.get('boundary'),
                                     outcome='passed' if err is None else 'failed'))
            checkpoint('subtest_complete', boundary=subtest.params.get('boundary'),
                       outcome='passed' if err is None else 'failed',
                       error_category=None if err is None else err[0].__name__)
        def addSuccess(self, test):
            super().addSuccess(test)
            self.rows.append({'name': test._testMethodName, 'outcome': 'passed'})
            checkpoint('test_passed', test=test._testMethodName)
        def addFailure(self, test, err):
            super().addFailure(test, err)
            self.rows.append({'name': str(test.id()).split('.')[-1], 'outcome': 'failed'})
            checkpoint('test_failed', error_category=err[0].__name__)
        def addError(self, test, err):
            super().addError(test, err)
            self.rows.append({'name': str(test.id()).split('.')[-1], 'outcome': 'error'})
            checkpoint('test_error', error_category=err[0].__name__)
    started = time.monotonic()
    evidence = Evidence()
    checkpoint('initial_incomplete')
    result = EvidenceResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ApplicationAcceptance).run(result)
    owners = [dict(stopped=a.confirmed_stopped(), provider_attempts=a.provider_attempts())
              for a in ApplicationAcceptance.apps]
    report = dict(mode='application', complete=result.wasSuccessful() and result.testsRun == 4,
        tests=result.rows, boundaries=ApplicationAcceptance.boundaries, subtests=result.subtests,
        failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped),
        owners=owners, seconds=time.monotonic()-started,
        parent_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    for name in ('memory.peak', 'memory.events', 'cpu.stat'):
        path = Path('/sys/fs/cgroup') / name
        if path.is_file():
            value = path.read_text()
            if len(value) <= 4096:
                report.setdefault('cgroup', {})[name] = value
    # Independent topology evidence; no credentials or raw unittest traces serialized.
    if hasattr(ApplicationAcceptance, 'config'):
        try:
            client, db = database(ApplicationAcceptance.config)
            try:
                hello = client.admin.command('hello')
                report.update(mongodb_version=client.admin.command('buildInfo')['version'],
                    replica_members=len(hello.get('hosts', [])), tls_scoped_identity_verified=True)
            finally:
                client.close()
        except Exception:
            report['complete'] = False
    report['complete'] = report['complete'] and not evidence.failed
    evidence.value.update(report)
    checkpoint('suite_complete')
    report['complete'] = evidence.value['complete'] and not evidence.failed
    print('Application acceptance: ' + ('PASS' if report['complete'] else 'FAIL'))
    sys.exit(0 if report['complete'] else 1)
