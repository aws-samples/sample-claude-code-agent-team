# Agent Team Protocol

Shared protocol for all agent team teammates. A **team lead** coordinates; all other agents are teammates. This file is loaded as a global rule for every session — every teammate inherits it as priming, no `Skill` invocation required.

**The lead is a role, not a fixed agent.** `fullstack-agent` does the planning (spec, design, tasks) and then hands the lead role to the **main agent**, which spawns the pool, owns the shared task store, and drives the build-review loop. So the agent that spawned you and messages you *is* the lead — reply to it, not to a remembered `fullstack-agent` instance. Do not expect a separate `fullstack` teammate to be alive during the build; if you need a planning decision, ask the lead that dispatched you.

## Companion Always-On Rules

`execution-hygiene.md`, `AWS-security-guidelines.md`, and `testing-standards.md` load alongside this file for every teammate. `testing-standards.md` is the one this protocol leans on most directly: it defines the four test tiers (T1 unit → T2 integration/contract → T3 deployed-resource verification → T4 end-to-end journey) that the Verification Gate below and the review gate both enforce.

## Teammate Lifecycle

1. Receive delegation via `SendMessage` from the team lead with spec path and task assignments
2. Read `spec.md` and `design.md` before any work
3. Claim tasks via `TaskUpdate` (-> `in_progress`); check context in `tasks.md`. Blocked tasks auto-unblock when dependencies complete
4. Implement exactly what each task describes
5. Self-verify (see Verification Gate below), then mark complete via `TaskUpdate` (-> `completed`)
6. Update `tasks.md` with `[x]` and a `> Done.` completion note
7. Notify team lead via `SendMessage`; after finishing, self-claim unclaimed tasks for your role

## Communication Rules

- **Direct to teammates**: Interface clarifications, dependency questions, sharing outputs they need
- **To the lead**: Blockers needing decisions, completion reports, scope/spec questions
- Tools: `SendMessage` (any teammate), `TaskUpdate` (claim/complete), `TaskList` / `TaskGet` (status)

## Completion Reporting

Update both places and notify:
1. `TaskUpdate` -> `completed`
2. `tasks.md`: `- [x] [role] description` with `> Done. <summary>` note
3. `SendMessage` to team lead (and any teammates that depend on your output)

## Blocker Reporting

Mark `[!]` in `tasks.md` with specific blocker details. `SendMessage` to team lead. If the same blocker persists after two attempts, the lead escalates to the user.

## Verification Gate (All Teammates)

Before marking ANY task complete:
1. Run the verification command specified in the task (the `Run:` command) — and confirm it actually exercised the **test tier** the task calls for, per `testing-standards.md`. A build, a lint, or a `terraform validate` is not a test gate; a deploy returning `CREATE_COMPLETE` is not a verification of anything
2. Confirm interface/output contracts match the task spec exactly — including the ones static checks can't see: IaC output names against the consumers that read them, table key schema against the queries the code runs, and the env-var/config surface in both directions (nothing read-but-unset, nothing set-but-unread)
3. Confirm you only modified files listed in your task assignment
4. Read the **real** success signal — payload contents and `FunctionError` rather than an invoke API 200, `${PIPESTATUS[0]}` rather than a piped tail's exit code
5. Append the command, exit code, and key assertion output to `.claude/specs/<slug>/test-evidence.md`
6. **Write the verification sentinel** (machine-enforced — see below), then `TaskUpdate -> completed`

If verification fails and you can't fix it within scope, mark `[!]` with the specific failure. If the tier your task needs cannot run in this environment (no cloud credentials, no Docker), say so **explicitly** in the completion note and escalate the outstanding gate — never write a completion whose wording implies a check that did not run.

## Review Cycle Budget (All Teammates)

The budget is **3 review cycles per review scope, hard and non-resetting**. Every teammate needs to know this, not just the lead and the reviewers, because fix-wave scope and completion reports depend on it.

**Two kinds of scope, each with its own independent 3:**

- **Each task group** — up to 3 cycles, recorded as `## Cycle N` sections in `review.md`. Per group, not shared across groups: one group exhausting its 3 does not reduce another group's allowance.
- **The end-to-end review** — the final pass over the whole integrated deliverable, after every group has PASSed — up to 3 cycles of its own, recorded in `review-e2e.md`.

The two counts never mix. An unused group cycle cannot be spent on the end-to-end pass, an end-to-end cycle cannot be spent re-reviewing one group, and the end-to-end pass is **not** a fourth cycle for a group that already failed 3 times. Every review handoff names its scope and cycle ("Group 2, cycle 3" / "end-to-end, cycle 1"); if yours doesn't, ask before working from a guess.

Within a scope:

- A cycle is consumed when a review **synthesizer is spawned**, before its verdict exists. Replacement reviewers and retries after an interruption, a crash, or a resumed session count against the same 3 — nothing resets the count.
- A FAIL in cycle 1 or 2 produces **exactly one** scoped fix wave, re-verified by the next cycle **of that same scope**. Fix only the reported Critical/Warning findings in your assigned files; unrequested extras widen what the next cycle must re-verify and have burned cycles before.
- **Cycle 3 is terminal.** If it does not PASS, no further fix or review work is spawned in that scope: findings and verification evidence are preserved, affected tasks are marked `[!]`, and the scope — the group, or the whole deliverable if it was the end-to-end pass — is reported **blocked** for the user's decision.
- Do not propose, request, or imply that a fourth cycle, a fresh reviewer, a re-split of the group, or a switch of scope earns a new count. Only the user can authorize more cycles, and that is logged in `decisions.md`.

## Enforced Hooks (Automated Guardrails)

Three settings.json hooks enforce this protocol automatically when an agent team is active. They are **fail-open** (a hook error never blocks you) and log every decision to `~/.claude/logs/team-hooks.jsonl`. Scripts live at `hooks/` in this project (resolved via `$CLAUDE_PROJECT_DIR`).

### 1. Task format check (`TaskCreated`)
A task is **rolled back at creation** unless its subject/description contains: a `[coding|devops|sa]` role tag, pipe-delimited `| <files> | <acceptance>`, and a `Run: <command>`. This is the lead's concern (the lead authors tasks), but all agents should know the shape:
`[role] <verb> <what> | <file paths> | <acceptance>. Run: <command>`
- **Bypass** (non-build / coordination / research tasks): include `[skip-format-check]` anywhere in the subject or description.

### 2. Verification gate (`TaskCompleted`) — ACTION REQUIRED BY TEAMMATES
A task **cannot be marked complete** unless (a) it carries a `Run:` command, and (b) you have written a **verification sentinel** after that command passed. The hook cannot see your transcript, so the sentinel is your attestation that you actually ran verification. After your `Run:` command passes, and immediately before `TaskUpdate -> completed`:

```bash
mkdir -p ~/.claude/logs/verified/<team_name>
echo "<the Run command> PASSED" > ~/.claude/logs/verified/<team_name>/task-<task_id>.verified
```

Use your real team name and the task's numeric id. The sentinel is consumed (deleted) on a successful completion, so it cannot be reused. If you skip this, your completion is blocked with instructions.
- **Bypass** (tasks that genuinely need no verification, e.g. docs-only): include `[skip-verify]` in the task subject/description.

### 3. Idle work-check (`TeammateIdle`)
Before you go idle, the hook checks the task store for **unclaimed, unblocked tasks tagged with your role**. If any exist, you are kept working and nudged to either claim one (`TaskUpdate(owner=<you>, status=in_progress)`) or confirm to the lead you're genuinely done. After 2 nudges for the same task set it lets you idle (loop-safe). This enforces the lifecycle step "self-claim unclaimed tasks for your role."

## Handling Ambiguity

- **Missing details**: Check `spec.md` and `design.md` first. If not there, `SendMessage` to lead or relevant teammate
- **Multiple valid approaches**: Pick the simplest that satisfies acceptance criteria
- **Out-of-scope issues**: Note in completion report; don't fix
- **Conflicting requirements**: Mark `[!]`, never silently pick one interpretation
- **Dependency on another teammate**: `SendMessage` to them directly, then `[!]` if not ready

## Coordination Under Unreliable Signals (Learned — All Teammates)

Message delivery, idle pings, and the task-store MCP are all **laggy and occasionally lossy** in practice. Whole sessions have been derailed by treating these transient signals as ground truth. These rules are load-bearing:

- **Ground truth is the disk, not the mailbox.** The authoritative state of the work is `tasks.md` + verification sentinels + the actual `git diff` + the files on disk — in that order — NOT `TaskList`/`TaskGet` output or the last message you received. The shared task store has reset ("No tasks found") or disconnected mid-session more than once; when it disagrees with disk, disk wins. Before acting on ANY status claim (yours or a peer's), confirm it against the underlying artifact.
- **Delivery lag ≠ death.** Messages routinely arrive delayed, batched, and out of order. "No message in N minutes" or "no OS process visible" is **not** evidence a teammate is stalled or dead — it is evidence the channel is quiet. Teammates running long verification passes (a multi-minute plugin review, an uncached test suite, a `terraform plan`) look identical to a dead one over the wire. Do not conclude a peer has failed from silence alone.
- **Ignore stale replays silently.** If you receive a `task_assignment` (or re-assignment) for a task that is already `completed`/`[x]`/sentinel-present, or for an ID that `TaskGet` reports as "not found", treat it as a stale roll-forward artifact: take no action and do **not** re-run verification or re-report. Reply at most once if a peer needs confirmation. Re-verifying completed work on every replay is a documented time sink that starves the pool.
- **Claim atomically, one owner per task.** Before working a task, set yourself as owner and confirm no peer already owns it via a single authoritative `TaskGet`. If two instances race, the later one backs off to a different task. Never edit a file outside your claimed task's declared paths — peers run concurrently and will clobber.
- **Globally-unique instance names.** With multiple specs/teams possibly active, a bare role name (e.g. `review-2`) can misroute to a same-named instance on a different spec. Use the names the lead assigned and address peers by their exact instance name.

## Shutdown (Implicit Team — Auto-Cleanup)

There is **one implicit team per session**; the standalone `TeamCreate`/`TeamDelete` tools no longer exist. Teammates are background `Agent` spawns addressable by `name`, and the team is **torn down automatically when the session ends** — there is no `TeamDelete` step and no member-drain gate to satisfy.

**Teammate side.** A teammate's process ends when its work is done and it goes idle, or when the lead sends a `{type: "shutdown_request"}` — a *legacy* mechanism still supported by `SendMessage`, used only when the lead wants to stop a still-running background teammate early. On receiving one, finish current work, ensure tasks are marked in both the shared task list and `tasks.md`, then reply `{type: "shutdown_response", request_id: <echoed>, approve: true}`. Approving terminates your process — do it only once your work is durably recorded.

**Lead side.** Do **not** hand-roll a `TeamDelete` teardown — it no longer exists, and there is no `~/.claude/teams/<team>/config.json` member list to drain. When all work is complete: confirm every task is `completed`/`[x]`, then either let idle background teammates terminate on their own, or — if any are still running and you want them stopped now — `SendMessage` each a `{type: "shutdown_request"}` and wait for its `approve: true`. Finally, sweep any leftover verification sentinels for this team: `rm -rf ~/.claude/logs/verified/<team>/` (session auto-cleanup does not touch that path).
