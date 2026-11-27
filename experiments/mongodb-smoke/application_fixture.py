"""Opt-in D7 application fixture. Not imported by the existing smoke runner.

Requires a dedicated, network-isolated Linux tester and runner-issued ownership
marker. Never accepts a URI from the caller. No database/container deletion here.
"""
import asyncio
import json
import multiprocessing
import os
from pathlib import Path
import re
import socket
import tempfile
import time
from urllib.parse import quote

BACKEND = Path(__file__).resolve().parents[2] / 'backend'
PROVIDERS = ('gemini', 'qdrant', 'local_model')


def environment():
    if os.environ.get('D7_APPLICATION_ACCEPTANCE') != '1':
        raise RuntimeError('Explicit isolated application acceptance opt-in required')
    config = json.loads(Path('/run/app.json').read_text())
    marker = json.loads(Path('/run/d7-owner.json').read_text())
    name = config['database']
    if (not re.fullmatch(r'dd_smoke_[0-9]+_[0-9]+', name)
            or config['replica'] != name
            or marker != {'database': name, 'replica': name,
                          'purpose': 'd7-application-only', 'network': 'none'}):
        raise RuntimeError('Disposable runner identity mismatch')
    if not Path('/run/ca.crt').is_file():
        raise RuntimeError('Disposable TLS CA missing')
    # Dedicated child environment; do not inherit application secrets or proxies.
    keep = {k: os.environ[k] for k in ('PATH', 'SYSTEMROOT', 'WINDIR') if k in os.environ}
    os.environ.clear()
    os.environ.update(keep)
    os.environ.update(D7_APPLICATION_ACCEPTANCE='1',
        MONGODB_URI=('mongodb://smoke:' + quote(config['password'], safe='') +
            '@localhost:27017/?authSource=' + name + '&replicaSet=' + name +
            '&directConnection=true&tls=true&tlsCAFile=/run/ca.crt&retryWrites=false&retryReads=false'),
        MONGODB_DB_NAME=name, GRIDFS_UPLOAD_ENABLED='true', GROWTH_LIMITS_ENABLED='false',
        PRIVATE_ACCESS_ENABLED='true', GEMINI_USAGE_BUDGETS_ENABLED='false',
        EMBEDDING_PROVIDER='gemini', GEMINI_EMBEDDING_MODEL='gemini-embedding-001',
        EMBEDDING_DIMENSION='768', GEMINI_API_KEY='synthetic-unused',
        QDRANT_URL='https://provider.invalid', QDRANT_API_KEY='synthetic-unused',
        QDRANT_COLLECTION_NAME='synthetic_gemini_768',
        JWT_SECRET_KEY='synthetic-d7-only-signing-key-not-for-deployment',
        HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', PYTHONDONTWRITEBYTECODE='1')
    import dotenv
    dotenv.dotenv_values = lambda *a, **k: {}
    dotenv.load_dotenv = lambda *a, **k: False
    import sys
    sys.path.insert(0, str(BACKEND))
    # Defense in depth, NOT a substitute for the runner's network namespace.
    original = socket.socket.connect
    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            if address[0] not in ('localhost', '127.0.0.1', '::1') or address[1] != 27017:
                raise RuntimeError('Unexpected service connection blocked')
        return original(sock, address)
    socket.socket.connect = connect
    original_ex = socket.socket.connect_ex
    def connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            if address[0] not in ('localhost', '127.0.0.1', '::1') or address[1] != 27017:
                raise RuntimeError('Unexpected service connection blocked')
        return original_ex(sock, address)
    socket.socket.connect_ex = connect_ex
    return config


def database(config):
    from pymongo import MongoClient
    from pymongo.write_concern import WriteConcern
    client = MongoClient(os.environ['MONGODB_URI'], timeoutMS=5000,
                         serverSelectionTimeoutMS=5000, connectTimeoutMS=5000)
    hello = client.admin.command('hello')
    roles = client.admin.command('connectionStatus')['authInfo']['authenticatedUserRoles']
    if (hello.get('setName') != config['replica'] or not hello.get('isWritablePrimary')
            or roles != [{'role': 'readWrite', 'db': config['database']}]):
        client.close()
        raise RuntimeError('Disposable authenticated identity mismatch')
    return client, client.get_database(config['database'], write_concern=WriteConcern('majority'))


async def request(app, method, path, *, token=None, data=None, pdf=None):
    """Existing test_documents ASGI request pattern, with real JWT authorization."""
    raw = json.dumps(data).encode() if data is not None else b''
    kind = b'application/json'
    if pdf is not None:
        kind = b'multipart/form-data; boundary=d7'
        raw = (b'--d7\r\nContent-Disposition: form-data; name="file"; filename="synthetic.pdf"'
               b'\r\nContent-Type: application/pdf\r\n\r\n' + pdf + b'\r\n--d7--\r\n')
    headers = [(b'content-type', kind), (b'content-length', str(len(raw)).encode())]
    if token:
        headers.append((b'authorization', ('Bearer ' + token).encode()))
    messages = []
    sent = False
    async def receive():
        nonlocal sent
        if sent:
            await asyncio.Future()
        sent = True
        return {'type': 'http.request', 'body': raw, 'more_body': False}
    async def send(message):
        messages.append(message)
    await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
        'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
        'query_string': b'', 'root_path': '', 'headers': headers,
        'server': ('test', 80), 'client': ('127.0.0.1', 1234)}, receive, send)
    status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
    body = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return status, json.loads(body) if body else None


def child(pipe, boundary, entered, release, draining, attempts):
    """Owned spawn target; upload barriers wrap actual production operations."""
    try:
        environment()
        with tempfile.TemporaryDirectory(prefix='d7-app-') as scratch:
            tempfile.tempdir = scratch
            os.environ.update(TMPDIR=scratch, TEMP=scratch, TMP=scratch)
            asyncio.run(serve(pipe, boundary, entered, release, draining, attempts, scratch))
    except BaseException as error:
        # Never send provider text, URI, credentials or document contents.
        pipe.send(('error', type(error).__name__))
        raise SystemExit(1) from None
    finally:
        pipe.close()


def parser_barrier(entered, release, crash, writer, path, values, version):
    from pdf_worker_child import child_entry
    child_entry(writer, path, values, version)
    # Actual parser has run; supervisor must still join this owned child before
    # releasing the lease. Hold process exit, not an invented completion Future.
    entered.set()
    if not release.wait(20):
        raise RuntimeError('Parser exit barrier expired')
    if crash:
        os._exit(71)  # only this fixture-created parser child, never a host PID


async def serve(pipe, boundary, entered, release, draining, attempts, scratch):
    from unittest.mock import patch
    from contextlib import ExitStack
    from main import app
    from document_storage import DocumentStorage, get_document_storage
    from storage_intents import StorageIntents
    from gridfs_storage import GridFSPDFStorage
    import gemini_embeddings
    import gemini_provider
    import vector_store
    import google.genai
    import qdrant_client
    import embeddings
    from cpu_workers import CPUWorkers
    def tripwire(category):
        index = PROVIDERS.index(category)
        def forbidden(*a, **k):
            # Sticky shared byte: all writers only set 1. No lock can be left
            # held by an abruptly terminated app. Records attempts, not totals.
            attempts[index] = 1
            raise AssertionError('Provider calls are outside A1-A3')
        return forbidden
    def pause():
        entered.set()
        if not release.wait(20):
            raise RuntimeError('Bounded test barrier expired')
    save = GridFSPDFStorage.save
    quota = StorageIntents.quota_transition
    begin_drain = CPUWorkers.begin_drain
    def observed_drain(self):
        begin_drain(self)
        draining.set()  # production drain transition has actually occurred
    def saved(self, *a, **k):
        result = save(self, *a, **k)
        if boundary == 'stored':
            pause()
        return result
    def commit(self, identity, action):
        if boundary == 'published' and action == 'commit':
            pause()
        return quota(self, identity, action)
    with ExitStack() as stack:
        stack.enter_context(patch.object(GridFSPDFStorage, 'save', saved))
        stack.enter_context(patch.object(StorageIntents, 'quota_transition', commit))
        # Tripwire fakes: these scenarios process PDFs but never index or ask.
        stack.enter_context(patch.object(gemini_embeddings, 'embed_remote', tripwire('gemini')))
        stack.enter_context(patch.object(vector_store, 'get_vector_store', tripwire('qdrant')))
        stack.enter_context(patch.object(google.genai, 'Client', tripwire('gemini')))
        stack.enter_context(patch.object(qdrant_client, 'AsyncQdrantClient', tripwire('qdrant')))
        stack.enter_context(patch.object(qdrant_client, 'QdrantClient', tripwire('qdrant')))
        stack.enter_context(patch.object(embeddings, 'load_model', tripwire('local_model')))
        stack.enter_context(patch.object(embeddings, '_load_model', tripwire('local_model')))
        stack.enter_context(patch.object(CPUWorkers, 'begin_drain', observed_drain))
        # Network guard also covers any unanticipated provider path.
        app.dependency_overrides[get_document_storage] = lambda: DocumentStorage(scratch)
        try:
            async with app.router.lifespan_context(app):
                if boundary in ('parser', 'parser_crash'):
                    from functools import partial
                    from pdf_subprocess import PDFSupervisor
                    app.state.cpu_workers._pdf_supervisor = PDFSupervisor(
                        _target=partial(parser_barrier, entered, release, boundary == 'parser_crash'))
                pipe.send(('ready', scratch))
                pending = None
                while True:
                    command = await asyncio.to_thread(pipe.recv)
                    if command[0] == 'stop':
                        break
                    if command[0] == 'request':
                        result = await asyncio.wait_for(request(app, **command[1]), 30)
                        pipe.send(('result', result))
                    elif command[0] == 'begin':
                        pending = asyncio.create_task(request(app, **command[1]))
                        pipe.send(('begun', None))
                    elif command[0] == 'cancel':
                        assert pending is not None
                        pending.cancel()
                        try:
                            await pending
                        except asyncio.CancelledError:
                            pass
                        else:
                            raise AssertionError('Request already completed before cancellation')
                        pipe.send(('cancelled', None))
                    elif command[0] == 'leases':
                        pipe.send(('leases', [str(j.lease.path) for j in
                            app.state.gridfs_processing.leases.jobs.values() if j.lease]))
                    elif command[0] == 'finish':
                        assert pending is not None
                        pipe.send(('result', await asyncio.wait_for(pending, 30)))
                    else:
                        raise AssertionError('Unknown fixture command')
            pipe.send(('stopped', None))
        finally:
            app.dependency_overrides.clear()


class ReleaseFlag:
    """Single parent writer; no condition lock or dead-waiter acknowledgement.

    Bounded polling observes explicit state, never assumes work completed after
    a sleep. Safe even if a reader exits between the parent's ownership checks.
    """
    def __init__(self, ctx):
        self.value = ctx.RawValue('B', 0)

    def set(self):
        self.value.value = 1

    def is_set(self):
        return bool(self.value.value)

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while not self.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.01, remaining))
        return True


class Application:
    def __init__(self, registry, boundary=None):
        ctx = multiprocessing.get_context('spawn')
        self.pipe, remote = ctx.Pipe()
        self.entered, self.release = ctx.Event(), ReleaseFlag(ctx)
        self.draining = ctx.Event()
        self.attempts = ctx.RawArray('B', len(PROVIDERS))
        self.stopping = self.pipe_closed = self.stopped = False
        self.start_attempted = False
        self.termination_attempted = False
        self.cleanup_status = 'not_started'
        self.process = ctx.Process(target=child, args=(remote, boundary, self.entered, self.release, self.draining, self.attempts))
        registry.append(self)  # ownership survives even failed startup
        try:
            self.start_attempted = True
            self.process.start()
            remote.close()
            self.scratch = self.receive('ready')
        except BaseException:
            # Failed startup has not accepted parsing work or child workers.
            try:
                if self.process.pid is not None:
                    if self.process.is_alive():
                        self.termination_attempted = True
                        self.process.terminate()
                    self.process.join(10)
                self.stopped = self.confirmed_stopped()
                self.cleanup_status = 'startup_stopped' if self.stopped else 'unresolved_startup'
            finally:
                remote.close()
                self.pipe.close()
                self.pipe_closed = True
            raise

    def receive(self, expected):
        if not self.pipe.poll(40):
            raise AssertionError('Owned application response deadline exceeded')
        kind, value = self.pipe.recv()
        if kind != expected:
            raise AssertionError('Unexpected application result category: ' + kind)
        return value

    def confirmed_stopped(self):
        if self.process.pid is None:
            # A failed start without a returned process identity is ambiguous.
            return not self.start_attempted
        return self.process.exitcode is not None and not self.process.is_alive()

    def provider_attempts(self):
        return [name for index, name in enumerate(PROVIDERS) if self.attempts[index]]

    def release_work(self):
        # Never touch barriers after an attempted abrupt termination. A liveness
        # check alone cannot make multiprocessing.Event.set safe against exit.
        if self.termination_attempted or self.confirmed_stopped():
            return
        self.release.set()  # lock-free even if the reader exits now

    def call(self, **kwargs):
        self.pipe.send(('request', kwargs))
        return self.receive('result')

    def begin_stop(self):
        if not self.stopping:
            self.pipe.send(('stop',))
            self.stopping = True

    def stop(self, abrupt=False):
        if self.stopped and self.confirmed_stopped():
            return
        try:
            if self.process.pid is None:
                if self.start_attempted:
                    raise AssertionError('Startup identity unresolved; container teardown required')
                return
            if abrupt:
                self.termination_attempted = True
                if self.process.is_alive():
                    self.process.terminate()  # exact fixture-created process only
            elif self.termination_attempted:
                # Only handle-based join/exit verification is safe now.
                pass
            elif self.process.is_alive():
                self.begin_stop()
                self.receive('stopped')
        finally:
            try:
                if self.process.pid is not None:
                    self.process.join(10)
                self.stopped = self.confirmed_stopped()
                self.cleanup_status = 'stopped' if self.stopped else 'unresolved_process'
            finally:
                self.pipe.close()
                self.pipe_closed = True
        assert self.stopped, 'Owned application remains unresolved; container teardown required'
        if not abrupt:
            assert self.process.exitcode == 0
            assert not Path(self.scratch).exists(), 'Graceful scratch cleanup incomplete'
