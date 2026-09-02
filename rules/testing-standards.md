# Testing & Deployment Validation Standards

Always-on rules for how work proves it actually functions. Apply universally — every session, every task, every agent. This file is auto-loaded as a global rule.

**A green deploy is not a working system.** `cdk deploy` / `terraform apply` / `sam deploy` succeeding proves the control plane accepted your resource definitions. It proves nothing about whether the Lambda can read the table, whether the API accepts a real request, or whether the role has the permission the handler needs on its first invocation. Every deliverable must be proven at four tiers: it works alone, it works with its neighbors, it works **as deployed**, and it works end to end.

## The Failure Mode These Rules Exist To Prevent

"The deployment went green, but the first real request fails." Each row below is a defect class that passes unit tests, passes static IaC validation, and passes deployment — and is only caught by the tier named in the last column.

| Symptom on first real use | Root cause | Caught by |
|---|---|---|
| Lambda returns 500, logs `AccessDeniedException` | Execution role missing an action the handler calls (`dynamodb:Query`, `kms:Decrypt`, `secretsmanager:GetSecretValue`) | T3 |
| `ValidationException: key element does not match the schema` | Table partition/sort key or GSI differs from the access pattern the code uses | T2 + T3 |
| `403 Missing Authentication Token` / `Forbidden` | Authorizer not attached to the route, API key not associated with a usage plan, wrong auth type | T3 |
| Handler crashes on cold start with `KeyError`/`undefined` env var | Env var declared in code but never wired in IaC, or wired under a different name | T3 |
| API Gateway returns 502 on a handler that "works" | Handler response shape isn't proxy-integration compatible (missing `statusCode`/`body`, body not a string) | T1/T2 |
| Browser calls fail, `curl` works | Missing `OPTIONS` route or CORS response headers | T3 |
| VPC Lambda times out calling an AWS API | No NAT/VPC endpoint for the service, or security-group egress blocks it | T3 |
| Service A cannot invoke Service B despite a permissive IAM policy | Missing resource-based policy / trust relationship on the target | T3 |
| Consumer never receives an event that was published successfully | Wrong event pattern, filter policy, or missing subscription | T3 |
| Agent answers but never uses its tool | Tool input schema mismatch, or tool not registered with the deployed runtime | T2 + T3 |
| Anonymous caller can read data | No negative-path test ever asserted that unauthenticated access is denied | T2/T3 |

Notice the pattern: **the bug is almost always in the seam between a component and its runtime environment** — identity, schema, wiring, network — not in the business logic that unit tests cover.

## The Four Test Tiers

| Tier | Proves | Runs against | Mocks | Primary owner | Gate |
|---|---|---|---|---|---|
| **T1 Unit** | One function/module/handler behaves correctly in isolation, including edge cases and error paths | In-process, no network | Cloud SDK calls mocked | `coding` | Task `Run:` command |
| **T2 Integration & contract** | Components work with each other and with real-shaped dependencies; every shared schema/contract agrees on both sides | Local emulator, `sam local invoke`, testcontainers, `moto`, or an ephemeral dev-account resource | Only genuinely external third parties | `coding` + `devops` | Group review PASS |
| **T3 Deployed-resource verification (post-deploy smoke)** | The **deployed** resource actually works with its **real** identity, config, and network | The live deployed stack in a dev/ephemeral account | **None.** No mocks, no stubbed credentials, no `--dry-run` substitutes | `devops` | Live-validation gate — required before any deploying group is "done" |
| **T4 End-to-end journey** | The assembled system satisfies the spec's acceptance criteria through the entry point a real client uses | The integrated deployed system | None | lead dispatches; `coding`/`devops` author | Phase 3b end-to-end review scope |

Tiers are cumulative, not alternatives. T1 passing does not excuse a missing T3; a passing T3 smoke does not excuse missing unit coverage of a branch.

### T1 — Unit

- Test behavior, not implementation. Descriptive names, no shared mutable state, no ordering dependence.
- Cover the error paths, not just the happy path: malformed input, missing field, dependency raising `ClientError`, timeout, retry exhaustion.
- Handler tests use **real event fixtures** (from `get_lambda_event_schemas` or a recorded event), not hand-simplified dicts that omit the fields production sends.
- Assert the full response contract for proxy integrations: `statusCode`, headers, and a `body` that is a JSON **string**.

### T2 — Integration & Contract

Prefer a real-shaped dependency over a mock in every case where one is available. Ranked: ephemeral real resource in a dev account > local emulator (`sam local`, DynamoDB Local, LocalStack, testcontainers) > library fake (`moto`) > hand-written mock (last resort).

Contract tests are mandatory wherever two components share a definition. Each contract gets **one test that reads both sides**, so a change to either fails the build:

- **Event schema** — producer output vs consumer's expected shape (Lambda event, EventBridge detail, SQS body, Kafka record).
- **API schema** — the route's request/response model vs the client code that calls it.
- **Data schema** — the table/GSI key schema vs every access pattern the code performs. Assert the *query the code runs* against the *keys the table has*.
- **IaC outputs** — the exact output/export names the stack produces vs the names consumers read. A renamed output is a silent production break.
- **Config surface** — the set of env vars/parameters the code reads vs the set the IaC sets. Assert both directions: nothing read-but-unset, nothing set-but-unread.

### T3 — Deployed-Resource Verification (the tier most often skipped, and the one that catches the listed failures)

Run after every deploy, against the deployed stack, using the **same identity path production uses**. Discover targets from stack outputs — never hardcode ARNs or endpoints.

**Per-resource minimum checks:**

- **Lambda** — invoke with a realistic event and assert success *from the payload*, not just the CLI exit code:
  ```bash
  aws lambda invoke --function-name "$FN" --region "$REGION" --no-cli-pager \
    --payload fileb://tests/smoke/events/create.json /tmp/out.json \
    --query 'FunctionError' --output text | grep -qx "None"
  ```
  A `FunctionError` of `Unhandled` accompanies HTTP 200 from the invoke API — treat any non-`None` value, or an `errorType` in the payload, as a failure. Then confirm the execution role grants exactly what the handler calls, and nothing broader:
  ```bash
  aws iam simulate-principal-policy --policy-source-arn "$ROLE_ARN" --no-cli-pager \
    --action-names dynamodb:Query dynamodb:PutItem kms:Decrypt \
    --resource-arns "$TABLE_ARN" --query 'EvaluationResults[].[EvalActionName,EvalDecision]' --output text
  ```
  Also assert every env var the code reads is present in `get-function-configuration`, and that CloudWatch Logs show the invocation with no `AccessDenied`.
- **API Gateway / Function URL** — call every route over the network **twice**: with a valid credential (expect 2xx and a correct body) and with a missing/invalid one (expect 401/403). The negative call is not optional — it is the only thing standing between you and an open endpoint. Include a preflight `OPTIONS` check for any browser-facing route.
- **DynamoDB** — `describe-table` and assert key schema, GSI names/keys, and billing/encryption match the design; then round-trip put → query-by-each-access-pattern → delete **as the application's role**, not as an admin.
- **RDS / Aurora DSQL** — connect through the production auth path (IAM token, `sslmode=verify-full`), run a real query, and assert the expected schema objects exist.
- **S3** — put/get/delete as the app role; assert a non-TLS request is denied and public access is blocked.
- **SQS / SNS / EventBridge / Kinesis** — publish a tagged test message and assert the **consumer observed it** (poll the downstream table/log/queue with a bounded timeout). Publishing successfully proves nothing about delivery.
- **Step Functions** — start an execution and poll to a terminal `SUCCEEDED`; assert the failure path lands in the expected catch state.
- **Bedrock AgentCore / agent runtimes** — invoke the deployed runtime and assert the **tool call and its side effect** occurred (the row was written, the API was hit). Never assert on exact model prose — assert on tool invocations, structured output fields, and side effects, so the test isn't flaky against non-determinism.
- **Amplify** — sandbox deploy, then an authenticated call through the generated client, plus an unauthenticated call that must be rejected by the model's authorization rules.
- **Containers / ECS / EKS** — hit the service's real endpoint through its load balancer, assert the health check and one functional route, and confirm the task role (not the node role) is what serves it.

### T4 — End-to-End Journey

One test per acceptance criterion in `spec.md`, driven through the real entry point (HTTP client, CLI, UI, or event publish), asserting observable outcomes across component boundaries — including at least one failure journey (invalid input, unauthorized user) and, where relevant, idempotency of a retried request.

## Non-Negotiable Rules

1. **No task is complete without tier-appropriate tests, and the task's `Run:` command executes them.** A `Run:` that only builds, lints, or validates is not a test gate.
2. **Never assert on a mock.** If the only thing a test proves is that a stub returned what you told it to return, it provides zero deployment confidence. Mocks isolate the code under test; they are never the subject of the assertion.
3. **Deployment success is not a pass.** A deploying task/group is not done until its T3 checks have run against the deployed resources.
4. **Read the real success signal.** An HTTP 200 from an invoke wrapper, an exit code from the tail of a pipeline, or "no output" are not success. Check payloads, `FunctionError`, `${PIPESTATUS[0]}`, and terminal states.
5. **Every new permission, env var, or schema element gets a test that would fail without it.** This is the single highest-value habit in this file: it converts every "we forgot the IAM permission" class of bug into a red test.
6. **Test the denial, not just the grant.** Unauthenticated/unauthorized access must be asserted as denied. An API with only happy-path tests is an API you have not tested.
7. **Tests are non-interactive, idempotent, and self-cleaning** (per `execution-hygiene.md`): unique run-scoped resource names, no reliance on prior state, and teardown that runs even on failure (`trap`), verified by querying the cloud for leftovers.
8. **Never run T2/T3 against production.** Use a dev/ephemeral account or stack. If you cannot determine whether a target is production, it is production — see the production-safety rule and get explicit user confirmation.
9. **Record evidence.** Append the exact command, exit code, and key assertion output for each tier to `.claude/specs/<slug>/test-evidence.md`. Unrecorded verification is unverified verification.
10. **A skipped tier is declared, never silent.** If T3 genuinely cannot run here (no cloud credentials, no Docker), say so explicitly, mark the affected acceptance criteria *authored-and-statically-validated-only*, and escalate that the gate is outstanding. Never report a PASS whose wording implies a check that did not run.
11. **Verify the verifier.** A green check may be checking nothing. Confirm each gate actually asserts what it claims — a smoke script that swallows errors, a test file the runner never collects, or an assertion on a mock is a defect in the *check*, and the fix is to the check.
12. **Cover the seams, not a coverage number.** Depth belongs on trust boundaries, identity, schemas, wiring, and error paths — not on trivial getters chased for a percentage.

## Layout, Naming, and `Run:` Commands

```
tests/
  unit/          # T1 — fast, no network, runs on every commit
  integration/   # T2 — emulators/ephemeral resources, runs in CI
  e2e/           # T4 — full journeys against a deployed stack
  smoke/         # T3 — post-deploy verification scripts + event fixtures
    events/
scripts/
  smoke.sh       # T3 entry point: reads stack outputs, exits non-zero on any failed check
```

Map each tier onto the task's `Run:` command so the machine-enforced verification gate exercises the right tier:

| Task kind | `Run:` should be |
|---|---|
| `[coding]` business logic / handler | the unit suite for those paths (`pytest tests/unit/... -q`, `npm test -- <path>`) |
| `[coding]` cross-component or schema-touching | the integration/contract suite (`pytest tests/integration/... -q`) |
| `[devops]` IaC creating a resource | static validation **plus** the T3 check for that resource (`./scripts/smoke.sh --only <resource>`) |
| `[devops]` deploy script / CI change | `deploy → ./scripts/smoke.sh → teardown` against a dev stack |
| Integration/e2e wiring task | `./scripts/smoke.sh` or the e2e suite against the deployed stack |

## Role Responsibilities

| Role | Owns |
|---|---|
| `fullstack` (lead/planning) | Authors `test-plan.md` — which tiers cover which component and which acceptance criterion. Authors explicit test tasks and per-tier acceptance criteria in `tasks.md`; enforces the T3 gate before a deploying group is done, and T4 in the end-to-end scope |
| `coding` | T1 for everything it writes; T2 integration and contract tests for every seam its code sits on; fixes the seam, not the assertion, when a contract test fails |
| `devops` | T2 on the infra side (outputs, config surface); authors and runs `scripts/smoke.sh` (T3) including IAM simulation and negative auth checks; wires all tiers into CI; guarantees teardown |
| `review` | Verifies tier coverage as a first-class review dimension. FAIL — not Suggestion — when a deployed component has no T3 check, when a new permission/env var/schema element has no test that would fail without it, when an assertion targets a mock, or when a completion note claims verification the `Run:` command did not perform |
| `sa` | Flags security-relevant paths lacking negative-path tests and IAM boundaries asserted only by inspection rather than by `simulate-principal-policy` or a real denied call |

## Why Always-On

These rules can't be silently skipped by an agent that forgot to load a skill. They apply equally to direct user sessions, team-coordinated builds, background tasks, hooks, and CI. The tiers are what make "the build is green" mean "the system works when someone uses it."
