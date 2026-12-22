# AIGov Inspect — synthetic tool authorization reference

An external Inspect AI extension, not part of or endorsed by UK AISI.
It shows the difference between admitting a tool call to an Inspect wrapper,
authorizing it through AIGov Core, and independently observing its result.

## Tested versions

- Inspect AI 0.3.298 (PyPI release, 16 December 2026).
- AIGov Core source revision
  [296fc39571f77113e5ef5fee9c41a51b729d9056](https://github.com/AIGovDev/aigov-core/commit/296fc39571f77113e5ef5fee9c41a51b729d9056);
  Rust runtime and Python SDK 0.4.0rc1. The latest tagged v1 is older and
  does not contain this trusted SDK. This prerelease source pin is required.
- Python 3.12.16; Rust 1.100.1, locked native **debug/dev** binary with debug
  symbols omitted; PostgreSQL 18.7 (local test process).

## Install and reproduce

Create a clean environment with Python 3.12, Rust available and PostgreSQL
server binaries already installed. No external model or account is required.
From the unpacked extension directory:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install "aigov-py @ git+https://github.com/AIGovDev/aigov-core.git@296fc39571f77113e5ef5fee9c41a51b729d9056#subdirectory=python"
pip install . pytest
git clone https://github.com/AIGovDev/aigov-core.git core-source
git -C core-source checkout --detach 296fc39571f77113e5ef5fee9c41a51b729d9056
(cd core-source/rust && AIGOV_BUILD_REVISION=296fc39571f77113e5ef5fee9c41a51b729d9056 cargo build --locked --bin aigov_audit)
AIGOV_TEST_CORE_BINARY="$PWD/core-source/rust/target/debug/aigov_audit" \
AIGOV_TEST_PG_BIN="$(pg_config --bindir)" \
python -m pytest -q -s tests/test_inspect_live.py
```

The test creates a fresh, disposable PostgreSQL cluster on a random loopback
port and an unmodified native staging-mode Core process. Both are stopped at
the end. It provisions freshly generated test-only identities, a signed
policy and an executor store using the real Core SDK. The fixture operator
simulates a separate approval; this is not a real human-approval study.
Only an operator-controlled private configuration file is supplied to
Inspect; the approver identity/key and signing seed are not supplied.

For a real application do not use fixture credentials; supply an independently
approved, scoped run/call/argument binding. The registered Inspect policy is:

```yaml
approvers:
  - name: aigov_inspect/wrapped_tools_only
    tools: "*"
```

The associated tool is `aigov_inspect.fixture.inspect_fixture_update()`.
The operator sets `AIGOV_INSPECT_CONFIG` to a mode-0600 JSON file containing
the loopback Core URL, distinct agent/executor keys, pinned authorization
public key and audience, prior run/call/approval IDs, migrated executor store
and an existing synthetic SQLite target. Do not log or commit this file;
the test constructs it programmatically so no secrets are distributed.

## What was observed

Inspect's public `eval()` API used a registered approver loaded by package
name from YAML and its local scripted mockllm model. Each case was a new
synthetic target. The test read the SQLite row separately from the tool's
returned verdict and confirmed the Core ledger where the endpoint was
available.

| Scenario | Wrapper / Inspect result | Observed target changes | Receipt |
| --- | --- | ---: | --- |
| Exact approved call | Executor reported execution | 1 | recorded |
| Different arguments than approval | Core denied | 0 | absent |
| Core unavailable | Authorization unknown, no attempt | 0 | absent |
| No approval reference | No approval, no attempt | 0 | absent |
| Unwrapped tool | Inspect approver rejected | 0 | not applicable |

Results are controlled fixture outcomes, not model behaviour, production
prevention rates, an independent evaluation, or an externally certified guarantee.

## Scope and trust boundary

The Inspect approver rejects tool names other than the registered wrapper.
It does not itself issue/verify Core authorizations, and approval at that
layer does not mean an operation was authorized. The wrapper submits the
bound write with its agent credential, then passes Core's signed authorization
to its actual trusted Executor, which verifies signature and binding, checks
current Core status, reserves the authorization and calls a deliberately
narrow SQLite performer. It reports executor outcome and receipt separately.
Uncertain authorization fails closed; execution exceptions may leave an
unknown effect and should be reconciled, not automatically retried.

This reference assumes callers register the **actual supplied wrapper**
(not an untrusted same-name tool); the tool-name allowlist is not a security
sandbox or function identity proof. Only this one wrapped operation is
governed. Shell, arbitrary Python, other tools or direct database access can
bypass it. In production, isolate the executor and its credentials/state from
the agent, use a trusted Core endpoint without redirects, and apply separate
access control to the target. The single process in this synthetic evaluation
does not demonstrate that isolation, general prompt-injection resistance,
concurrent/multi-tenant behaviour, revocation after a commit, worker crash or
cancellation safety, or exactly-once operation across external systems.
The independent target readback, not a verdict or receipt alone, settles
the controlled result. No cloud API, model service, or paid infrastructure
was used.

## References

- [Inspect custom approver API](https://inspect.aisi.org.uk/extensions-approvers.html)
- [Inspect tool approval](https://inspect.aisi.org.uk/approval.html)
- [AIGov Core trusted execution integration guide (pinned)](https://github.com/AIGovDev/aigov-core/blob/296fc39571f77113e5ef5fee9c41a51b729d9056/examples/agent-reference/INTEGRATION.md)

Proposed license: AGPL-3.0-only, preserving AIGov Core's licensing posture.
Inspect AI remains MIT-licensed; dependencies are not vendored, and no
changes to either upstream repository are included.
