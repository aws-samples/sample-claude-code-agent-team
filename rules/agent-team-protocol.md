# Agent Team Protocol

Global rule for every teammate; a **team lead** coordinates. Companions: `execution-hygiene.md`, `AWS-security-guidelines.md`, `testing-standards.md` (defines tiers T1–T4).

**The lead is a role.** The **main agent** assumes the `fullstack-agent` role: it plans, then spawns the pool, owns the task store and drives build-review (a subagent cannot spawn its own subagents, so the role never runs nested). Whoever spawned and messages you is the lead; reply to it, not a remembered `fullstack-agent`. Do not expect a separate `fullstack` teammate to be alive during the build; if you need a planning decision, ask the lead that dispatched you.

**The lead's address is `main`.** Send every report, blocker and question for the lead with `SendMessage(to: "main")`. Never use `team-lead`, `lead` or `fullstack`; those names do not route reliably.

**Report each event once.** After a `SendMessage` that carries a report, do not repeat that report in your final or idle output, and do not send it to a second address. Your idle result should be one line, such as "idle; G2-2 reported", unless something new happened. Re-send only when the recipient asks, or when it names ids that show it lacks the report.

## Lifecycle and communication

1. Receive delegation (spec path, tasks) via `SendMessage`; read `spec.md` and `design.md` first
2. Work only tasks the lead assigned to you by name (owner = your instance name); set each `in_progress` via `TaskUpdate` when you start. Context lives in `tasks.md` and the task **description**, where the lead writes rulings and reopens: re-read it with `TaskGet` before acting on a message. Blocked tasks auto-unblock.
3. Implement exactly what the task says
4. Pass the Verification Gate, then `TaskUpdate` (-> `completed`)
5. `tasks.md`: `- [x] [role] description` + `> Done. <summary>`
6. `SendMessage` the lead and dependent teammates, then wait for your next assignment. **Never claim an unowned task or a peer's task**, even when an idle-hook nudge lists one; tell the lead once that you are free.

Teammates directly: interfaces, dependencies, outputs they need. Lead: blockers needing decisions, completion reports, scope/spec questions. Blocker: `[!]` in `tasks.md` with specifics + message the lead; same blocker after two attempts → lead escalates to user. Tools: `SendMessage`, `TaskUpdate` (start/complete your own tasks), `TaskList`/`TaskGet` (status). **Lead**: assign every task by name with `TaskUpdate(owner=<instance>)`, set at creation or before the teammate starts, and route each next task on completion; put rulings in the task description, not `metadata` (teammates cannot see it).

## Verification Gate

Before completing ANY task:
1. Run its `Run:` command; confirm it exercised the required test tier. Build/lint/`terraform validate` is not a test; `CREATE_COMPLETE` verifies nothing
2. Contracts match the spec, incl. ones static checks miss: IaC outputs vs consumers, key schema vs queries, env/config both ways (nothing read-but-unset or set-but-unread)
3. You modified only your assigned files
4. Read the **real** signal: payload and `FunctionError`, not an invoke 200; `${PIPESTATUS[0]}`, not a pipe tail

4a. **Run the `Run:` tests once in a clean checkout of HEAD plus your changed files** (`git clone --shared` or `git worktree add` under `/tmp`, your files copied in, deps symlinked, no gitignored build output, no ambient credentials). Record base sha and result; reviewers cite it. If something needed cannot exist there (credential, deployed stack), say so in the evidence; never skip silently. Why: catches passes that rely on local artefacts, untracked files or peer edits.

5. Append command, exit code, key assertions to `.claude/specs/<slug>/test-evidence.md`
6. Write the sentinel (Hooks §2), then `TaskUpdate -> completed`

Unfixable in scope → `[!]` with the failure. A tier that can't run here (no credentials/Docker) → say so **explicitly** in the completion note and escalate; never word a completion to imply an unrun check.

## Review Cycle Budget

**3 cycles per review scope, hard, non-resetting**; scopes are independent: each task group (`## Cycle N` in `review.md`) and the end-to-end review after all groups PASS (`review-e2e.md`).
- Counts never mix or transfer; e2e is **not** a 4th cycle for a group. Handoffs name scope and cycle ("Group 2, cycle 3"); if not, ask.
- A cycle is **consumed when its synthesizer is spawned**; replacements and retries (interruption, crash, resume) count too.
- FAIL in cycle 1–2 → **exactly one** scoped fix wave, re-verified by that scope's next cycle. Fix only reported Critical/Warning findings in your files.
- **Cycle 3 is terminal**: no more fix/review work in that scope; preserve findings and evidence, mark tasks `[!]`, report the scope **blocked** for the user.
- Never propose or imply that a fourth cycle, a fresh reviewer, re-split or scope switch earns cycles. Only the user authorizes more, logged in `decisions.md`.

## Enforced Hooks

Fail-open settings.json hooks (`hooks/` via `$CLAUDE_PROJECT_DIR`), logging to `~/.claude/logs/team-hooks.jsonl`:

1. **`TaskCreated`**: rolls back a task lacking `[coding|devops|sa]`, `| <files> | <acceptance>` and `Run: <command>`, i.e. `[role] <verb> <what> | <file paths> | <acceptance>. Run: <command>`. Bypass: `[skip-format-check]` (non-build/coordination/research).
2. **`TaskCompleted`**: blocks completion without a `Run:` and a sentinel written after it passed. Immediately before `TaskUpdate -> completed`:

   ```bash
   mkdir -p ~/.claude/logs/verified/<team_name>
   echo "<the Run command> PASSED" > ~/.claude/logs/verified/<team_name>/task-<task_id>.verified
   ```

   Real team name, numeric task id; consumed on success, not reusable. Bypass: `[skip-verify]` (e.g. docs-only).
3. **`TeammateIdle`**: (a) a task **assigned to you** is still open and unblocked → check your run's real state and continue, complete it, or tell the lead exactly what blocks you (up to 2 nudges for the same set); (b) you hold no open task but unassigned work for your role is queued → tell the lead you are free and **do not claim** (1 nudge). It never asks you to claim.

## Long Runs and Idling

- Start any run longer than about two minutes with `run_in_background: true` and wait for its completion notification. Never poll with `pgrep -f "<literal pattern>"`: it matches your own watcher shell, so the loop never exits. If you must poll, use `kill -0 <pid>` or a bracket pattern.
- After a Bash timeout, assume the process survived: find and kill it before retrying, never start a second copy.
- When a run completes, read its real exit status and log, record evidence, and report or start the next leg **in the same turn**. On waking for any reason, re-check the run's real state before resuming a wait.
- Never word a status to imply you are watching something.

## Ambiguity

Missing detail: `spec.md`/`design.md`, then ask lead or teammate. Several valid approaches: simplest meeting acceptance. Out of scope: note it, don't fix. Conflicting requirements: `[!]`, never pick silently. Waiting on a teammate: message them, then `[!]` if not ready.

## Unreliable Signals

Messages, idle pings and the task store lag and drop.
- **Disk is ground truth**: `tasks.md` > sentinels > `git diff` > files, not `TaskList`/`TaskGet` or messages. Verify any status claim against the artifact first.
- **Silence is not death**: no message or no visible process proves nothing; never conclude a peer failed from silence alone.
- **Idle is not waiting.** An idle agent watches nothing; "still running" decays the moment it is sent. Leads: before relaying or trusting an in-flight claim, check agent state (`ListAgents`), host processes (bracket-trick `pgrep -fl '[p]ytest'`) and workload containers (`docker ps`) together; idle + "waiting on a run" is a stall: nudge with the evidence.
- **A `SendMessage` success is not delivery.** Never report a peer's state or your coverage from it; confirm by the recipient naming the ids/artifacts it holds (its inventory is evidence, your outbox is not). If a re-send fails too, record that channel as unusable.
- **Ignore stale replays**: assignment for a done/`[x]`/sentinel-present or "not found" task → no action, no re-verify, no re-report; reply at most once.
- **Ownership comes from the lead, never from a race.** `TaskGet` does not reliably show owners, so self-claiming once put four instances on one task, each appending the same code to one file. Work only tasks whose owner is you; edit only their declared paths.
- **Unique instance names**, never a suffix of a live one; use lead-assigned names; address and sign evidence by exact instance name. Leads: never re-request a live name (`devops-3`, not `devops-1-2`).
- **Relayed claims**: attribute a third party's state ("X reports Y is blocked") or verify it on disk.

## Disk-First Filing

**Any report another agent must act on goes to a file first; the message carries the pointer.** Applies to analyst filings above all, and to any measurement handoff, evidence bundle or finding set a peer consumes. Why: messaging fails invisibly.
- Path `/tmp/<your-instance-name>-filing.md`, never `.claude/specs/<slug>/` (it would be a second, un-adjudicated record); durable copies go to the project's evidence location or outside the repo.
- Self-contained; explicit ids on every item (`R14-W1`, …).
- Amend append-only, never in place, proved by a prefix comparison plus a failing control. Exception: a block meant to be copied verbatim into a durable record (a `## D-nnn` entry) is amended **in place** so exactly one copy exists. Verify the heading count is 1, delete nothing, add an amendment log, and flag the departure to the lead.
- Confirm receipt by the recipient naming the ids it holds.
- Missing pointer → search plausible paths before concluding nothing was filed. Silence is not absence of work: ask the author; never narrow coverage on it.

## Shutdown

One implicit team per session; no `TeamCreate`/`TeamDelete`; teardown is automatic. **Teammate**: on `{type: "shutdown_request"}` (legacy, early-stop only), finish work, mark tasks in the task list and `tasks.md`, reply `{type: "shutdown_response", request_id: <echoed>, approve: true}` (this terminates you, so only once your work is durably recorded). **Lead**: when every task is `completed`/`[x]`, let idle teammates exit or send each running one a `shutdown_request` and await `approve: true`; then `rm -rf ~/.claude/logs/verified/<team>/`.
