# Testing & Deployment Validation Standards

Always-on: applies to direct sessions, team builds, background tasks, hooks, and CI.

**A green deploy is not a working system** — `cdk deploy`/`terraform apply`/`sam deploy` proves only that the control plane accepted the definitions. Prove each deliverable alone, with neighbors, **as deployed**, and end to end; bugs live in the **seams** (identity, schema, wiring, network).

## Failure Modes (pass unit, static IaC and deploy; caught only by the tier shown)

| Symptom | Cause | Tier |
|---|---|---|
| Lambda 500 `AccessDeniedException` | role lacks a called action | T3 |
| `ValidationException: key element does not match the schema` | table/GSI keys ≠ access pattern | T2+T3 |
| `403 Missing Authentication Token`/`Forbidden` | authorizer unattached, API key not in usage plan, wrong auth type | T3 |
| cold-start `KeyError`/`undefined` env var | not wired in IaC | T3 |
| API GW 502 on a "working" handler | not proxy-shaped (`statusCode`/string `body`) | T1/T2 |
| browser fails, `curl` works | missing `OPTIONS`/CORS headers | T3 |
| VPC Lambda times out on AWS API | no NAT/VPC endpoint, SG egress | T3 |
| A can't invoke B despite IAM | missing resource policy/trust | T3 |
| consumer never gets published event | wrong pattern/filter, no subscription | T3 |
| agent never uses its tool | schema mismatch / not registered in runtime | T2+T3 |
| anonymous caller reads data | no negative-path test | T2/T3 |

## The Four Tiers (cumulative — T1 never excuses missing T3, nor T3 missing unit coverage)

| Tier | Proves | Runs against | Mocks | Owner | Gate |
|---|---|---|---|---|---|
| **T1 Unit** | one unit correct in isolation, incl. edge/error paths | in-process, no network | cloud SDK | `coding` | task `Run:` |
| **T2 Integration & contract** | components agree; every shared contract matches both sides | emulator, `moto`, or ephemeral dev resource | external third parties only | `coding`+`devops` | group review PASS |
| **T3 Deployed-resource smoke** | deployed resource works with **real** identity, config, network | live dev/ephemeral stack | **none** (no stubbed creds, no `--dry-run`) | `devops` | required before a deploying group is "done" |
| **T4 E2E journey** | system meets acceptance criteria via the real client entry point | integrated deployed system | none | lead dispatches; `coding`/`devops` author | Phase 3b e2e review |

**T1:** behavior not implementation; descriptive names; no shared state/ordering. Cover error paths (malformed input, missing field, `ClientError`, timeout, retry exhaustion). Use **real event fixtures** (`get_lambda_event_schemas`/recorded), not simplified dicts. Assert full proxy contract: `statusCode`, headers, `body` as JSON **string**.

**T2:** prefer ephemeral dev resource > emulator (`sam local`, DynamoDB Local, LocalStack, testcontainers) > `moto` > hand mock. Every shared definition gets **one contract test reading both sides**: event schema (producer vs consumer: Lambda event, EventBridge detail, SQS body, Kafka record); API schema (route model vs client); data schema (*query the code runs* vs *keys the table/GSI has*); IaC outputs (exact names vs consumers); config surface (code reads vs IaC sets, both directions: nothing read-but-unset or set-but-unread).

**T3:** after every deploy, against the deployed stack, via the **production identity path**; discover targets from stack outputs, never hardcode ARNs/endpoints.
- **Lambda** — assert from the payload, not the CLI exit code:
  ```bash
  aws lambda invoke --function-name "$FN" --region "$REGION" --no-cli-pager \
    --payload fileb://tests/smoke/events/create.json /tmp/out.json \
    --query 'FunctionError' --output text | grep -qx "None"
  ```
  `Unhandled` comes with HTTP 200; any non-`None` or a payload `errorType` fails. Role grants exactly what the handler calls, nothing broader:
  ```bash
  aws iam simulate-principal-policy --policy-source-arn "$ROLE_ARN" --no-cli-pager \
    --action-names dynamodb:Query dynamodb:PutItem kms:Decrypt \
    --resource-arns "$TABLE_ARN" --query 'EvaluationResults[].[EvalActionName,EvalDecision]' --output text
  ```
  Every env var read is in `get-function-configuration`; logs show the invocation, no `AccessDenied`.
- **API GW / Function URL** — every route **twice**: valid cred (2xx, correct body) and missing/invalid (401/403, mandatory); `OPTIONS` preflight for browser routes.
- **DynamoDB** — `describe-table` key schema, GSIs, billing/encryption vs design; put → query each access pattern → delete **as the app role**.
- **RDS/DSQL** — production auth (IAM token, `sslmode=verify-full`), real query, expected schema objects exist.
- **S3** — put/get/delete as app role; non-TLS denied; public access blocked.
- **SQS/SNS/EventBridge/Kinesis** — publish tagged message; assert the **consumer observed it** (bounded poll). Publish success proves nothing.
- **Step Functions** — poll to `SUCCEEDED`; failure path hits the expected catch.
- **AgentCore/agents** — assert the **tool call and its side effect**; never exact prose.
- **Amplify** — sandbox; authenticated generated-client call + unauthenticated call rejected by model auth rules.
- **ECS/EKS** — via load balancer: health check + one functional route; task role (not node role) serves it.

**T4:** one test per `spec.md` acceptance criterion via the real entry point (HTTP, CLI, UI, event publish), asserting cross-boundary outcomes; ≥1 failure journey (invalid input, unauthorized user); idempotency of retried requests where relevant.

## Non-Negotiable Rules

1. No task is complete without tier-appropriate tests run by its `Run:`; build/lint/validate alone is not a test gate.
2. Never assert on a mock.
3. Deployment success is not a pass; a deploying task/group needs T3 against deployed resources.
4. Read the real signal: payloads, `FunctionError`, `${PIPESTATUS[0]}`, terminal states — not a wrapper 200, a pipe tail's exit code, or "no output".
5. Every new permission, env var, or schema element gets a test that fails without it.
6. Test the denial: unauthenticated/unauthorized access asserted denied.
7. Tests are non-interactive, idempotent, self-cleaning: run-scoped names, no prior state, `trap` teardown on failure, leftovers checked in the cloud.
8. Never run T2/T3 against production; if unsure it is production — get explicit user confirmation.
9. Record command, exit code, key assertion output per tier in `.claude/specs/<slug>/test-evidence.md`.
10. A skipped tier is declared, never silent: mark criteria *authored-and-statically-validated-only*, escalate the gate; never word a PASS implying an unrun check.
11. Verify the verifier: error-swallowing smoke, uncollected tests, mock assertions are defects in the check.
12. Cover seams (trust boundaries, identity, schemas, wiring, error paths), not a coverage number.
13. A fixture must bound what it consumes (below).

## Fixtures Must Bound What They Consume

A test that copies a tree, builds an image, or materialises data has a **resource subject**; declare it like its assertions (unbounded consumption is silent **and compounding**).
- Exclusion list as a **named constant**, derived from what tests read, expensive entries commented with size (e.g. `infra/.terraform`, `node_modules`, `.venv`, `build`, `.git`, `__pycache__`/`.mypy_cache`/`.pytest_cache`/`.ruff_cache`).
- **Symlink** `.venv`/`node_modules` when only importability is needed.
- Control: assert an **unmutated copy passes**; prove it load-bearing (widening one entry reds exactly the new test, siblings stay green).
- Fixed one fixture? Grep its siblings.
- Never assert on a size figure; bound the *set*. Figures go in evidence docs or nowhere.

**pytest scratch:** keeps last `tmp_path_retention_count` (default 3) run dirs; GC skips any dir whose lock is younger than `LOCK_TIMEOUT` = **72 h** (`_pytest/pathlib.py:ensure_deletable`). Clean exit removes the lock; a killed run strands its scratch 3 days.
- Let long suites finish; don't kill to relieve contention.
- Sweeps guard on liveness, not a glob: re-check before each delete; unlink symlinks into the working copy first; verify the repo after.
- Liveness pattern is `pgrep -f pytest`. Verify any pattern against a **confirmed-live** process: start one, `ps -p <pid>` sees it, check the pattern in the same instant.
- `pgrep` **flags before the pattern** (patterns are OR'd; a trailing flag becomes a pattern). Count bare PIDs (`pgrep -f pytest | wc -l`), never `-l` output; no `-c` on macOS. A control that errors did not pass — read its status.
- `pytest-current` points at the most recently *started* run, not a live one. Liveness = `.lock` + live PID, never the symlink name.
- Read retention constants from source.

**Right volume (macOS):** `df -h /` reads the sealed system snapshot. Use `df -h /System/Volumes/Data`, or portably `df -h "$TMPDIR" "$(git rev-parse --show-toplevel)"`. A reading lower than baseline during a disk-consuming run is a measurement error.

## Layout and `Run:` Mapping

`tests/unit/` T1 (no network, every commit) · `tests/integration/` T2 (CI) · `tests/e2e/` T4 (deployed stack) · `tests/smoke/` + `tests/smoke/events/` T3 · `scripts/smoke.sh` T3 entry point (reads stack outputs, non-zero on any failed check).

| Task kind | `Run:` |
|---|---|
| `[coding]` logic/handler | unit suite for those paths (`pytest tests/unit/... -q`, `npm test -- <path>`) |
| `[coding]` cross-component/schema | `pytest tests/integration/... -q` |
| `[devops]` IaC creating a resource | static validation **plus** `./scripts/smoke.sh --only <resource>` |
| `[devops]` deploy script / CI | `deploy → ./scripts/smoke.sh → teardown` on a dev stack |
| integration/e2e wiring | `./scripts/smoke.sh` or e2e suite vs deployed stack |

## Role Responsibilities

- **`fullstack`** — authors `test-plan.md` (tiers per component/criterion) and per-tier test tasks in `tasks.md`; enforces T3 before a deploying group is done, T4 in e2e scope.
- **`coding`** — T1 for all it writes; T2 integration/contract for every seam it touches; fixes the seam, not the assertion.
- **`devops`** — T2 infra side (outputs, config surface); authors/runs `scripts/smoke.sh` incl. IAM simulation and negative auth; wires all tiers into CI; guarantees teardown.
- **`review`** — **FAIL** (not Suggestion) when: a deployed component lacks T3; a new permission/env var/schema element lacks a failing-without-it test; an assertion targets a mock; a completion note claims verification its `Run:` didn't perform.
- **`sa`** — flags security paths without negative-path tests, and IAM boundaries asserted by inspection instead of `simulate-principal-policy` or a real denied call.
