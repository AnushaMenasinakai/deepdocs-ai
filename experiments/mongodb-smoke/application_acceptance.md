# D7 A1–A3 application acceptance

## D7-P14 targeted timeout correction

Operator-reported Run #9 timed out at the 300-second tester deadline; independent
container/image cleanup passed. Application acceptance has NOT passed. Earlier
preparation notes below are historical, not current execution claims.

The parent release barrier now uses a single-writer lock-free shared byte with
bounded state polling, rather than multiprocessing Event notification. This
avoids waiting for acknowledgement from a reader terminated during A2. Polling
does not establish completion; explicit state and owned-process exit checks do.
Cleanup never releases barriers for confirmed-stopped applications or after any
termination attempt, including failed startup termination. The attempt marker is
set before terminate(), even if termination raises. Unresolved owners are retained
and fail cleanup; only owned-container teardown provides final containment.
Healthy applications retain graceful drain/release behavior. Provider-attempt
checks and the suite-lifetime process registry remain unchanged.

The parent writes application.json initially with complete=false and checkpoints
test starts/outcomes/completions, both A2 boundaries, and per-owner/suite cleanup.
Each checkpoint contains a bounded progress history, last stage, elapsed time and
safe exception class names only. No raw messages, credentials, request bodies or
PDF contents are recorded. A flushed, fsynced same-directory temporary JSON file
is atomically replaced into application.json; the temporary file is not included
in the existing artifact allowlist. Evidence-write failures are sticky failures.
Spawned children do not write this report.

Only completed suite accounting and topology inspection can set complete=true;
the existing evidence gate still requires all four successes, both A2 boundaries,
zero failures/errors/skips and verified stopped owners with zero provider attempts.
A timeout retains the latest incomplete checkpoint when the mount is available.
Abrupt runner loss, a failed evidence mount, or termination before the first write
can still prevent evidence retention. No runtime success is claimed by this fix.

Limits remain 768 MiB/no additional swap, 64 MiB scratch, 300-second tester and
18/20-minute execution/job deadlines. No acceptance run was performed for P14.

These opt-in unittest tests are separate from smoke.py. The existing workflow,
runner, Dockerfile and twenty primitive recovery scenarios are unchanged. No
application acceptance result is established by adding these files.

## Prepared coverage

- A1 uses the actual FastAPI lifespan, real login/password verification and JWT
  dependency, HTTP multipart upload, real GridFS readback, actual PDF subprocess,
  clean application-process restart with fresh scratch, reprocessing, persisted
  quota equality and a second user's denied read/process/delete requests.
- A2 holds a thread after real GridFS save returns or immediately before quota
  commitment after publication. Events and pipe deadlines replace sleeps. Only
  the exact fixture-owned application process is terminated and joined. Restart
  must preserve reservations. After stopping all application instances, actual
  review/apply recovery finalizes once; stale heartbeat plus absent maintenance
  evidence is rejected. This is actual application termination, not a network
  partition or a server-generated uncertain acknowledgement.
- A3 runs the production parser child target, then holds its exit with an Event.
  Cancellation must retain the materialized lease until actual child exit/reaping.
  Graceful lifespan shutdown drains it; original bytes and quota remain intact.
  A second case makes that exact parser child exit with code 71: even a delivered
  parse result must not become success without successful child completion/reaping.
  Abrupt application interruption is covered by A2 when no parser child exists.
  Simultaneous abrupt termination of an entire application/parser process tree is
  NOT covered; it requires runner-owned containment.

Authentication, MongoDB, GridFS, parsing and transactions are not mocked.
Provider entry points are fail-on-call fakes. A1–A3 do not index or generate
answers. These tests cannot claim live Gemini/Qdrant or socket-level HTTP coverage;
requests use the project's existing raw ASGI request pattern in a real app process.
Growth is off; combined-growth tests remain in the previously reported suite.

## Required runner work (not implemented or authorized here)

Use a NEW dedicated instance/database, not the original twenty-scenario execution.
Retain the existing pinned replica-set, CA/localhost TLS, scoped readWrite user,
no published ports, network-none namespace, resource thresholds and label-based
cleanup. The application tester must contain the application Python modules and
already approved dependencies, including existing FastAPI/security/parser/provider
imports. Do not add or download packages merely to run these modules without
separate approval. No need to install/download MiniLM or model weights.

Mount generated /run/app.json and /run/ca.crt read-only using the existing harness
schema. Additionally mount /run/d7-owner.json with EXACT fields:

    {"database":"<same dd_smoke_ID_ATTEMPT>",
     "replica":"<same dd_smoke_ID_ATTEMPT>",
     "purpose":"d7-application-only","network":"none"}

The marker is runner attestation, not independently verified network isolation.
The runner MUST inspect its actual namespace, port bindings and ownership labels
before issuing it. Never provide arbitrary URIs or production env files. The
fixture builds only a localhost URI, verifies primary/replica/roles, refuses a
nonempty database, suppresses dotenv before application imports and clears the
environment. Application child processes inherit only synthetic settings and
generated disposable credentials. Socket guards restrict IP connections to the
test MongoDB endpoint; they are defense in depth, not OS isolation.

Keep the familiar repository layout in the tester: backend modules at backend/,
these files at experiments/mongodb-smoke/. Its working directory must be writable
disposable scratch, NOT the source tree. Mount source read-only and supply a
writable /tmp. Process-local GridFS=true is necessary for this test only; all
source/default/production flags remain unchanged. No GridFS upload is authorized
outside this exact disposable fixture.

Proposed command INSIDE that prepared isolated tester only (not runnable safely
as a substitute on the laptop or against Atlas):

    D7_APPLICATION_ACCEPTANCE=1 PYTHONDONTWRITEBYTECODE=1 \
      python /workspace/experiments/mongodb-smoke/application_acceptance.py

Use an outer bounded container deadline. Startup/pipe/barrier errors fail tests;
do not retry or convert them to passes. Capture unittest counts and sanitized
failure logs. Assertions must not log generated connection settings or passwords.

## Cleanup and acceptance limitations

The module never drops a database or deletes an entire scratch tree after abrupt
termination. It verifies its database ownership marker, closes clients and stops
only stored process objects. Graceful scratch directories must disappear. Abrupt
termination may leave synthetic scratch files; record them and let verified
disposable-container teardown remove them. Failure paths can leave parser children
until the outer container terminates: runner-wide termination and post-removal
absence evidence are REQUIRED, not supplied by this module.

Keep the previous 4 GiB available RAM / 10 GiB free disk / 600 MiB dbPath checks.
Full application dependency/build size and execution duration are unmeasured.
The old tester's module allowlist cannot execute this suite unchanged. Do not
dispatch the existing workflow expecting these new tests to execute.

No tests, syntax execution, Docker builds or cloud operations were performed
during preparation. All three groups require review and their first real run.
Whole application/parser process-tree kill testing remains a separate follow-up.

## D7-P5 review corrections (implementation only, not execution evidence)

Synthetic KBs now contain the application's required timestamp fields. A1 checks
one exact committed ledger entry, operation/document/owner/KB/byte identities,
intent-to-metadata linkage, and persisted current-generation chunks, both before
and after restart. Ledger equality is an additional check, not the sole proof.

A2 keeps a single process registry including failed startups. Separate identity
creation never resets ownership. Each boundary has finally cleanup; recovery
requires every registered writer to be confirmed stopped. Cleanup attempts every
owned process independently and reports PID, sanitized exception category and
unresolved status. Failed cleanup never becomes permission for recovery. Handles
remain registered; no broad PID/process-name termination is used.

A3 observes the actual CPUWorkers.begin_drain transition through a test-only
wrapper that first calls production behavior. The parent waits for that event
with the parser exit barrier still held, checks the lease/claim, then releases
the child. Cancellation/crash assertions retain the exact diagnostic token and
extraction state, require no published generation/chunks, verify exact accounting,
and require the production busy response on another processing attempt. The crash
case requires the specific sanitized 503 response. Current production diagnostics
remain in_progress at extraction with the claim retained; the test does not
invent a new uncertain state or clear the claim. A restart after cancellation
must also reject reprocessing while that claim remains.

Local-model load entry points now fail on call, alongside provider tripwires.
These are process-local test patches, not an OS/network or descendant guarantee.
Real runner containment, runtime compatibility, timing and successful cleanup are
still UNVERIFIED. No Python, tests or Docker were executed for these corrections.

## D7-P7 suite ownership and provider evidence

ApplicationAcceptance.apps is the authoritative class/suite-lifetime registry.
Every application handle is registered before startup. No test or subtest resets
the list, including after setup or teardown failure. Before a new test or A2
boundary creates identities or writers, require_quiescence checks every owned
handle for confirmed exit and rejects any prior provider attempt. Recovery uses
the same complete-registry check after stopping its application instances.

Per-test addCleanup runs even after setUp failure. A suite-wide addClassCleanup
independently revisits every retained handle even after test/tearDownClass errors.
Each process gets a cleanup attempt regardless of earlier failures. Exit is
verified through the owned process handle, not elapsed time or a cached flag.
Communication pipes are closed in finally paths. Unresolved owners, unavailable
ownership evidence and cleanup errors fail unittest; registry entries are never
cleared. A start attempt with no confirmed process identity is conservatively
unresolved, not proof of absence. No arbitrary PID or process-name kill is used.

Each application has three test-owned shared sticky bytes: Gemini, Qdrant and
local-model initialization. A tripwire marks its category before raising. These
are attempted/not-attempted flags, NOT invocation counts. Shared memory survives
application exit and swallowed exceptions; no lock can be stranded by abrupt
termination while updating a flag. Evidence contains no arguments or credentials.
Scenario cleanup (including each A2 boundary) and final suite cleanup require all
flags to be zero. Failed/unresolved cleanup cannot establish zero-attempt success.

These checks cover the installed application-process tripwires, not arbitrary
interpreter bootstrap code or uninstrumented descendants. The production parser
target does not call providers; runner-enforced network-none containment remains
mandatory. Process-tree containment and removal of crash-left scratch files still
belong to the future runner. A complete interpreter/container loss can prevent
Python final cleanup; missing final evidence must never be treated as success.

No acceptance tests, Python syntax execution, Docker or cloud operations have
been performed for D7-P7. Runtime behavior remains unverified.

## D7-P8 opt-in runner (not executed)

run.sh now accepts --application-only. The manual workflow offers recovery
(default) or application. Application mode builds the named application target,
never invokes smoke.py, and retains the same generated TLS/scoped MongoDB bootstrap.
The final unnamed Docker stage remains the default recovery tester. BuildKit is
required to skip the unused application stage in recovery builds.

Application dependencies use backend/requirements.txt pins with only the local
sentence-transformers requirement omitted; dnspython uses the existing harness
pin. No torch or model packaging step is present. No laptop installation occurs.
Only top-level backend Python files, requirements and explicitly selected fixture
files enter the build context. Runtime source is image-owned and read-only.
The tester uses --init and its own PID namespace, sharing only MongoDB networking.
Scratch /tmp is mode 1777; generated marker/config/CA mounts are read-only.

The application report includes four exact methods, both successful A2 boundaries,
subtest failures, aggregate failures/errors/skips, provider flags and owned-process
exit evidence. Missing methods/boundaries or failed cleanup fail the evidence gate.
Cgroup memory/CPU files are captured when available; absence is not a measurement.
Raw unittest tracebacks, PDFs and connection settings are not artifacts. Reports
remain bounded by the host evidence reader. Five artifact paths are retained for
three days: application.json replaces recovery.json only in application mode.

Application-mode exit cleanup runs even on failure; workflow always-cleanup is an
additional idempotent check. Tester absence must be verified before MongoDB removal.
Abrupt runner loss still prevents guaranteed evidence/cleanup. Source verification
requires committed clean source inputs and GITHUB_SHA matching the checkout.

Commands proposed after separate execution/resource approval, on the isolated
Linux runner with TEST_ID, RUNNER_TEMP and GITHUB_SHA configured:

    bash experiments/mongodb-smoke/run.sh --application-only

For GitHub Actions, manually select mode=application on the reviewed commit.
Do not run the default recovery mode as part of D7 application validation.

D7-P9 approved application-only resources: 768 MiB RAM with equal memory-swap
limit (no additional swap), 64 MiB scratch. Recovery retains 256 MiB/no swap
and 16 MiB scratch. Both retain one CPU, 64 PIDs and 300 seconds; MongoDB retains
2 GiB/no swap. Host/dbPath thresholds remain 4 GiB available RAM, 10 GiB disk
and 600 MiB dbPath. Execution/job deadlines remain 18/20 minutes. These are
acceptance-runner allocations, not Render Free memory validation.
Python, shell/YAML execution, contract tests and Docker builds remain unexecuted.
