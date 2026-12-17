# Claude Code Multi-Agent Development Sample

A sample configuration for multi-agent development workflows using [Claude Code](https://docs.anthropic.com/en/docs/agents-and-tools/claude-code/overview). It shows how to set up a team of specialized AI agents that collaborate through a spec-driven process: a Full Stack lead orchestrates three specialists — Coding (application development), DevOps (infrastructure/deployment), and Review (code quality/security) — backed by Skills, Rules, and Plugins for the tooling and knowledge needed to ship a full-stack application to AWS.

> **Disclaimer**: This repository is provided as an example only and is **NOT approved for production use**. The agent configurations, rules, and workflows are starting points — not production-ready defaults. You should review, adjust, and tailor them to fit your own project requirements, team conventions, and security posture. Adoption of this sample requires organizational legal review — you must complete the [LLM Legal Approval](#llm-legal-approval) table before use.

## Overview

![Architecture Diagram](docs/architecture-diagram.png)

This repo provides a sample `.claude` configuration with five core agents that work together:

| Agent | Role | Model | Effort |
|-------|------|-------|--------|
| **fullstack-agent** | Lead role, assumed by the main agent — researches, designs specs, creates plans, then drives the build-review loop | opus¹ | high¹ |
| **coding-agent** | Implements features and writes tests from specs | sonnet | high |
| **devops-agent** | Infrastructure, CI/CD, containers, and documentation | sonnet | xhigh |
| **review-agent** | Reviews implementations for correctness, security, and quality | opus | xhigh |
| **review-lite-agent** | **Default reviewer** for group scopes and cycle-2/3 fix verification — same authority and output contract as `review-agent`, lower depth; escalates any hunk it can't verify | opus | medium |

¹ From `fullstack-agent`'s frontmatter, which applies only if it is spawned as a subagent. When the main agent assumes the role (the normal case), the session's own model and effort level apply — set them with `/model` and `/effort`.

Additional on-demand agents:

| Agent | Role | Model | Effort |
|-------|------|-------|--------|
| **sa-agent** | AWS Solutions Architect — Well-Architected reviews, cost/security | opus | medium |

## How It Works

```
main agent as fullstack-agent (plan + research) → Handoff Package
   → same main agent, still in the lead role, drives the build
      → coding-agent ×N + devops-agent ×N (build in parallel, each working only the tasks the lead assigned it by name)
      → review-agent ×N (analysts review slices in parallel; 1 synthesizer owns the verdict)
        or review-lite-agent ×1 (the default: group scopes, fix re-checks)
      → main agent (reads the synthesizer's single verdict → next group or fix)
```

1. **Plan** — the main agent assumes the role of `fullstack-agent`, researches the problem, writes a spec (`spec.md`, `design.md`), and creates a **wide, file-disjoint** task plan (`tasks.md`) sized so a pool of same-role agents can each claim a task at once
1a. **Hand off** — planning stops there with a **Handoff Package** (spawn plan, `TaskCreate` payloads, group order, open risks) that the main agent then executes as lead. The role runs in the main agent rather than as a subagent because a subagent cannot spawn its own subagents (the harness allows one nesting level), so only the top of the session can drive the pool. The lead is a *role* — teammates message whoever holds it
2. **Build** — the main agent, in the lead role, spawns parallel worker pools (up to **6 `coding`**, **2 `devops`**, **4 `review`**) as named background `Agent` teammates in the session's implicit team; the lead assigns every task to a named instance (`TaskUpdate(owner=<instance>)`) and routes the next one as each completes. Teammates never self-claim: `TaskGet` does not reliably show owners, and self-claiming has put several instances on one task, each writing the same code into one file
3. **Review** — sized to risk, defaulting to `review-lite-agent` for speed and cost: it takes group scopes and cycle-2/3 fix re-checks and escalates any hunk it can't verify. `review-agent` takes the end-to-end review, groups that later groups build on, and complex cross-cutting IAM/auth/exposure scopes; `sa-agent` is compensating coverage when a lite reviewer took a security scope. The `review-agent` pool reviews in parallel: analysts each review a disjoint slice and message findings to one **synthesizer**, who merges everything into a single `review.md` and emits the group verdict (exactly one `review.md` and one PASS/FAIL per cycle; a lone reviewer handles small, cohesive groups)
4. **Fix** — if a review fails, the lead creates fix tasks scoped to the findings and loops back to build, re-verified by the next cycle of that same review scope
5. **End-to-end review** — once every group has PASSed, one final review of the *integrated* deliverable (`review-e2e.md`): cross-group seams, end-to-end flows against the spec's acceptance criteria, whole-repo security/IaC posture, and any live-validation gate not yet run against the assembled system

Every step of that loop is gated on the **four test tiers** in `rules/testing-standards.md`: **T1** unit (isolated logic), **T2** integration and contract (components against each other, with every shared schema asserted from both sides), **T3** deployed-resource verification (the live resource exercised with the application's own identity — no mocks), and **T4** end-to-end journeys against the spec's acceptance criteria. The tiers exist because a green deployment proves only that the control plane accepted your resource definitions: it does not prove the Lambda's execution role has the action the handler calls, that the table's key schema matches the queries the code runs, that the authorizer is attached, or that the env vars the code reads were ever wired. `fullstack-agent` plans the tier coverage (`test-plan.md`), `coding-agent` owns T1/T2, `devops-agent` owns T3 post-deploy smoke and the CI wiring, and `review-agent` treats a missing tier — or an assertion aimed at a mock — as a FAIL rather than a suggestion.

The build-review loop is bounded: **3 review cycles per review scope, non-resetting**. Each task group is a scope with its own 3 (`review.md`), and the end-to-end review is a separate scope with its own 3 (`review-e2e.md`) — the counts are independent and never pooled, so an unused group cycle can't fund the end-to-end pass and the end-to-end pass is not a fourth cycle for a group that already failed 3 times. A cycle is spent when a synthesizer is *spawned* (replacements and retries after an interruption included), cycle 3 is **terminal**, and a cycle-3 FAIL reports that scope — the group, or the whole deliverable — blocked for your decision instead of starting a fourth round.

**Stalls, not crashes, are the common failure** in long builds: a teammate goes idle while its background run finishes, a watcher shell never exits, or the lead ends its turn with nothing to wake it. The lead therefore checks liveness three ways at once (agent state, host processes, workload containers), treats an idle teammate that says it is "waiting on a run" as stalled, watches long runs itself, never ends a turn with work left unless something will wake it, and after a `/compact` rebuilds its state from `RESUME-HERE.md` without being asked. Deploys, billable runs, destroys and pushes are named **user gates** (`Deploy-1`, `R-1`, …), approved by you; an IaC apply the permission classifier refuses becomes a driver script you run with `!`, never a retry through another agent.

Pool sizes are ceilings, not quotas — the lead sizes each pool to the parallel width of the task graph (tiny jobs spawn 1 each). Agents coordinate through shared tasks (`TaskCreate`/`TaskUpdate`/`TaskList`) and direct messaging (`SendMessage`); the lead spawns teammates as named background `Agent` instances in the session's implicit team, which is cleaned up automatically when the session ends.

## Prerequisites

- [Claude Code](https://docs.anthropic.com/en/docs/agents-and-tools/claude-code/overview) installed
- [Node.js](https://nodejs.org/) (for `npx`-based MCP servers)
- [uv](https://docs.astral.sh/uv/) (for `uvx`-based MCP servers)
- Python 3.8+ on `PATH` (the `hooks/` enforcement scripts use only the standard library)
- AWS credentials configured (for AWS MCP servers that need API access)
- *(Optional)* [tmux](https://github.com/tmux/tmux) or [iTerm2](https://iterm2.com/) with Python API enabled — for split-pane display where each agent gets its own visible pane. Without these, agent teams run in in-process mode (default), which works in any terminal.

## Quick Start

1. Install [Claude Code](https://docs.anthropic.com/en/docs/agents-and-tools/claude-code/overview)

2. Add the configuration files to your Claude Code config directory:

> **Warning**: If you already have a `~/.claude/` directory with your own configuration, the commands below will overwrite files with matching names. Back up first and consider merging manually (Option B).

**Option A — Fresh install** (no existing `~/.claude` config):

```bash
mkdir -p ~/.claude
cp -r agents/ rules/ skills/ hooks/ ~/.claude/
chmod +x ~/.claude/hooks/*.py
cp settings.json ~/.claude/settings.json

# The bundled settings.json wires hooks via $CLAUDE_PROJECT_DIR. When installing
# globally, rewrite the hook commands to $HOME/.claude/hooks/ — see
# "Hook path resolution" below.
```

**Option B — Merge into existing config**:

```bash
# Back up your current config
cp -r ~/.claude ~/.claude.bak

# Copy agents, rules, skills, hooks (-n won't overwrite existing files)
cp -rn agents/ rules/ skills/ hooks/ ~/.claude/
chmod +x ~/.claude/hooks/*.py

# Then manually merge into your existing files:
# - settings.json: merge the "env", "enabledPlugins", and "hooks" keys (rewrite
#   hook paths from $CLAUDE_PROJECT_DIR to $HOME/.claude/hooks/ — see below)
# No .mcp.json ships — plugins provide the MCP capability
```

**Hook path resolution.** The bundled `settings.json` wires the three enforcement hooks with `python3 "$CLAUDE_PROJECT_DIR/hooks/..."` so this repo can ship and run them without leaving the project. When you install hooks under `~/.claude/hooks/` (the natural location for a global setup), edit the `hooks` block in your merged `settings.json` to use `$HOME/.claude/hooks/...` instead. Either form works — the hooks themselves resolve `~/.claude/logs/...` paths via `$HOME` regardless of where the scripts live.

**Option C — Per-project install** (optional; scope the setup to one project instead of all of them):

Install into a single project's `.claude/` directory rather than your global `~/.claude/` — useful to try the setup on one repo, run different agent configs per project, or version the config alongside the code. Run from the target project's root:

```bash
mkdir -p .claude
cp -r agents/ rules/ skills/ commands/ hooks/ .claude/
chmod +x .claude/hooks/*.py
cp settings.json .claude/settings.json
```

No hook-path edits are needed here: the bundled `settings.json` already resolves hooks via `$CLAUDE_PROJECT_DIR`, which Claude Code points at the project root. Project settings layer on top of your global config and take precedence for that project (see [Project-Local Settings](#project-local-settings-optional) for the full precedence order). Commit `.claude/` to share the setup with your team, or `.gitignore` it to keep it personal.

3. Enable the agent teams experimental feature and the task tools. The bundled `settings.json` already sets both, so Option A/C installs are covered; if you merged manually (Option B), ensure your `settings.json` carries:

```json
{
  "env": {
    "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1",
    "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"
  }
}
```

   `CLAUDE_CODE_ENABLE_TODO_TOOLS` is load-bearing on current models: on Opus 5.5 / Sonnet 5.5 Claude Code withholds `TaskCreate` / `TaskUpdate` / `TaskList` / `TaskGet` unless it is set. Without them the shared task queue doesn't exist, and the `TaskCreated` / `TaskCompleted` hooks never fire — silently, with no error. If `TaskCreated` events stop appearing in `~/.claude/logs/team-hooks.jsonl` while teams are running, check this first.

4. Install required plugins.

   All 16 plugins enabled by the bundled `settings.json` (`enabledPlugins`) come from the **official Claude marketplace**, including the AWS plugins (`deploy-on-aws`, `aws-amplify`, `aws-serverless`, `databases-on-aws`). Those four are also published in the AWS Labs marketplace (`awslabs/agent-plugins`); enable each from **one** marketplace only — the same plugin enabled from both loads twice, with colliding skill and MCP names.

   **a) Register the official Claude marketplace** (one-time, host-wide):

   ```bash
   claude plugin marketplace add anthropics/claude-plugins-official
   ```

   Then verify it is listed (`claude-plugins-official`):

   ```bash
   claude plugin marketplace list
   ```

   **b) Install + enable plugins.** With the bundled `settings.json` in place, restart Claude Code (`claude`). On session start, it reads `enabledPlugins`, fetches each plugin from its declared marketplace, installs it under `~/.claude/plugins/cache/`, and enables it — the first start can take ~30s while plugins download. Alternatively, browse and toggle plugins interactively with `claude /plugins`, or install one directly: `claude plugin install deploy-on-aws@claude-plugins-official`.

   **c) Verify.** From inside Claude Code, run `/plugins` and confirm the 16 enabled plugins listed above show as **enabled**:

   | Marketplace | Plugins |
   |-------------|---------|
   | `claude-plugins-official` | `context7`, `superpowers`, `code-simplifier`, `commit-commands`, `feature-dev`, `frontend-design`, `pr-review-toolkit`, `security-guidance`, `playwright`, `aws-core`, `aws-agents`, `aws-data-analytics`, `deploy-on-aws`, `aws-amplify`, `aws-serverless`, `databases-on-aws` |

   **Option B (merging into existing config):** merge the full `enabledPlugins` block. If your existing config already enables any of the four AWS plugins as `@agent-plugins-for-aws`, keep that copy and drop the `@claude-plugins-official` entry for it (or vice versa) — never both.

   **Troubleshooting**:
   - *`marketplace add` fails with a clone error*: the repo is public, but `git` must be installed and reachable (configure your proxy first if behind one).
   - *Plugins in `enabledPlugins` show as missing in `/plugins`*: their marketplace isn't registered. Re-run `claude plugin marketplace list`; add `anthropics/claude-plugins-official` if absent.
   - *Plugin loaded but its skills/agents are absent*: restart your session — plugin contributions are wired at session start, not hot-reloaded.

5. Start Claude Code with `claude`.

## Common Usage Prompts

The usual entry point is `/brainstorm`, which turns a rough idea into requirements — and, if you want, into the rest of the spec. From there the main agent assumes the role of `fullstack-agent` (a subagent cannot spawn its own subagents, so planning and leading both run in the main agent), plans, produces a Handoff Package, and then drives the build-review loop from it.

**1a. Brainstorm requirements only.** Stop after `requirements.md` — useful when you want to sit with the requirements, share them, or refine them before any design work:

```text
/brainstorm a small internal dashboard that tracks service deployment health, owners, and stale alarms
```

Answer the clarifying questions, confirm the requirements document, and give it a kebab-case slug (e.g. `deployment-health`). When it offers to scaffold the full spec structure, decline — you'll get `.claude/specs/deployment-health/requirements.md` and nothing else.

**1b. Brainstorm straight through to all spec artifacts.** Accept the same offer instead, or say so up front:

```text
/brainstorm a small internal dashboard that tracks service deployment health, owners, and stale alarms — after we settle the requirements, scaffold the full spec structure (spec.md, design.md, tasks.md) too
```

This produces the complete `.claude/specs/<slug>/` set: `requirements.md`, `spec.md`, `design.md`, and `tasks.md`.

**2. Have the main agent assume the role of `fullstack-agent`.** After 1a — it fills the gap between requirements and a task plan:

```text
Assume the role of fullstack-agent to plan .claude/specs/deployment-health/ from requirements.md: write spec.md, design.md, and a wide, file-disjoint tasks.md, then return the Handoff Package. Don't spawn teammates or edit code yet.
```

After 1b — the spec artifacts already exist, so it validates and re-plans rather than starting from scratch:

```text
Assume the role of fullstack-agent to review the existing spec.md, design.md, and tasks.md in .claude/specs/deployment-health/, fix any gaps or ordering problems, size the task groups to the parallel width of the graph, and return the Handoff Package.
```

**3. Drive the build.** Planning always stops at the Handoff Package, so tell the main agent to continue as lead:

```text
Assume the fullstack-agent lead role from that Handoff Package. Create the tasks, spawn the coding and devops pools sized to group 1, and run the build-review loop group by group. Report each group's verdict before starting the next.
```

**4. Run a focused review** (ad hoc, outside the loop's own review wave):

```text
Use review-agent to review the changes against .claude/specs/deployment-health/. Partition the changed files into disjoint slices across up to 4 review-agent instances with one synthesizer owning review.md and the single verdict. Return Critical, Warning, Suggestion, Tests, and Verdict.
```

**5. Request architecture advice:**

```text
Use sa-agent to review .claude/specs/deployment-health/design.md for reliability, operational risk, cost, and security against the Well-Architected pillars. Write findings to sa-review.md.
```

**6. Audit your configuration** after a new model release:

```text
/optimize-my-claude
```

Scope the audit to one area:

```text
/optimize-my-claude agents
/optimize-my-claude hooks
/optimize-my-claude settings
```

## Repository Structure

```
├── agents/                     # Agent definitions (markdown prompts with frontmatter)
│   ├── fullstack-agent.md      # Planning lead — architecture, planning, then handoff to the main agent
│   ├── coding-agent.md         # Implements features and tests
│   ├── devops-agent.md         # Infrastructure, CI/CD, containers, docs
│   ├── review-agent.md         # Code review and quality verification
│   ├── review-lite-agent.md    # Default reviewer — group scopes, fix re-checks
│   └── sa-agent.md             # AWS Solutions Architect — Well-Architected reviews
├── rules/                      # Global behavioral rules for all agents (auto-loaded every session)
│   ├── AWS-security-guidelines.md # AWS security best practices and production safeguards
│   ├── agent-team-protocol.md  # Shared teammate lifecycle and communication protocol
│   ├── execution-hygiene.md    # Non-interactive execution and dependency isolation
│   └── testing-standards.md    # Four test tiers: unit → integration/contract → deployed-resource → end-to-end
├── skills/                     # Domain-specific knowledge files (invoked on demand)
│   ├── spec-workflow/          # Spec-driven development loop with parallel task groups
│   ├── concurrent-cached-fetch/ # Concurrent + disk-cached bulk external fetching
│   ├── documentation/          # Technical writing patterns
│   └── git-workflow/           # Git operations and conventions
├── docs/
│   └── specs/templates/        # Reusable spec templates
├── commands/                   # Optional slash commands (see Optional Commands section)
│   ├── brainstorm.md           # `/brainstorm` — structured new-project ideation -> requirements.md
│   └── optimize-my-claude.md   # `/optimize-my-claude` — audit and tune ~/.claude after model releases
├── hooks/                      # Python hook scripts that machine-enforce the agent-team protocol
│   ├── team_hook_common.py            # Shared payload-parsing, audit-log, and exit-contract helpers
│   ├── task_created_format_check.py   # TaskCreated → enforce role/file/acceptance/Run task shape
│   ├── task_completed_verify_gate.py  # TaskCompleted → require Run command + verification sentinel
│   └── teammate_idle_workcheck.py     # TeammateIdle → nudge on own open tasks; never invites claiming
└── settings.json               # Claude Code settings (env vars, enabled plugins, hook wiring)
```

## Key Concepts

**Agents** define who does what. Each is a markdown file with YAML frontmatter (name, description, model, optional `effort`) and a system prompt (role, constraints, workflow). The main agent, acting in the `fullstack-agent` lead role, spawns and coordinates teammates. The optional `effort` field tunes reasoning depth.

**Rules** are global behavioral constraints applied to all agents — like AWS security guidelines and production safeguards honored on every interaction (see [Rules](#rules)).

**Skills** are domain-specific knowledge agents invoke on demand — patterns and protocols for workflows such as spec-driven development and git workflow (see [Skills](#skills)).

**Hooks** are Python scripts wired into `settings.json` that machine-enforce the protocol across three events (`TaskCreated`, `TaskCompleted`, `TeammateIdle`), fail-open, auditing every decision to `~/.claude/logs/team-hooks.jsonl` (see [Hooks](#hooks)).

**Specs** are created at runtime in `.claude/specs/<slug>/` and hold the design decisions, task plans, review findings, and decision logs for each piece of work. Reusable templates (`spec.md`, `design.md`, `review.md`, `sa-review.md`, `decisions.md`, `prd.md`) live in `docs/specs/templates/` — agents copy them into a new spec as starting points.

## Rules

| Rule | Purpose |
|------|---------|
| `AWS-security-guidelines.md` | Enforces AWS security best practices including least-privilege access, production safeguards, and credential handling |
| `agent-team-protocol.md` | Shared teammate lifecycle — assignment by name, long runs and idling, communication patterns, verification gates (machine-enforced via `hooks/`; see [Hooks](#hooks)), and blocker reporting. Loaded as a rule (not a skill) so every spawned teammate inherits it without invoking `Skill` |
| `testing-standards.md` | The four test tiers every deliverable must pass — **T1** unit, **T2** integration/contract, **T3** deployed-resource verification, **T4** end-to-end journey — plus the failure taxonomy they exist to catch (missing execution-role permission, table key schema that doesn't match the code's queries, unattached authorizer or API key, env var never wired in IaC, resource policy missing, consumer that never receives the event). Encodes that a green `deploy` is not a pass, that assertions never target mocks, that every new permission/env var/schema element needs a check that would fail without it, and that a skipped tier is declared rather than silent. Loaded as a rule so the gate applies to every session and every agent |
| `execution-hygiene.md` | Non-interactive execution (`-y`/`--yes`/`--no-input`, disabled pagers, no TTY assumptions) and per-language dependency isolation (venvs, `node_modules`, cargo, go mod) with version pinning and lock files. Loaded as a rule so every session — team or solo — inherits it |

## Skills

| Skill | Purpose |
|-------|---------|
| `spec-workflow` | Defines the full plan → build → review loop with parallel task groups and the `.claude/specs/<slug>/` directory structure. Structural conventions (directory layout, task format) are also inlined into each agent file so they are always visible; this skill carries the deeper workflow narrative on demand |
| `concurrent-cached-fetch` | Patterns for code that fans out over many independent external calls — bounded concurrency plus a content-keyed, no-expiry disk cache, with ready-to-adapt implementations in Python, JS/TS, Go, and Java. `fullstack-agent` plans for it, `coding-agent` loads it before any bulk-fetch loop, and `review-agent` flags sequential/uncached bulk I/O |
| `documentation` | Technical writing patterns for runbooks, architecture docs, and AWS service doc linking. Invoked by `coding-agent`/`devops-agent` at task close-out, and by `fullstack-agent` to refresh docs before cleanup |
| `git-workflow` | Conventional commit style, branch naming, and integration with the `commit-commands` plugin for commit/push/PR flows |

## Hooks

Three Python scripts in `hooks/` machine-enforce the agent-team protocol. They are wired in `settings.json` and resolved at runtime via `$CLAUDE_PROJECT_DIR` (this repo) or `$HOME` (when installed globally — see "Hook path resolution" in [Quick Start](#quick-start)). Every decision is audited to `~/.claude/logs/team-hooks.jsonl`, and all hooks are **fail-open**: any unexpected condition allows the action, so a hook bug can never block a teammate.

| Event | Script | Enforcement |
|-------|--------|-------------|
| `TaskCreated` | `task_created_format_check.py` | Rolls back creation unless the task carries a `[role]` tag, both `\| files \| acceptance` pipe sections, and a `Run: <command>` |
| `TaskCompleted` | `task_completed_verify_gate.py` | Blocks completion unless the task has a `Run:` command **and** the owning teammate wrote a verification sentinel after that command passed |
| `TeammateIdle` | `teammate_idle_workcheck.py` | Nudges a teammate going idle while a task **assigned to it** is still open and unblocked: check the run's real state and continue, or report the blocker (capped at 2 nudges per set). If it holds nothing but unassigned work for its role is queued, one nudge tells it to tell the lead it's free and **not** to claim. Loop-safe, fail-open |

### Task shape

Tasks authored by the team lead must follow:

```
[coding|devops|sa] <verb> <what> | <file paths> | <acceptance>. Run: <command>
```

Example: `[coding] add JWT verifier | src/auth/jwt.ts | unit tests pass. Run: npm test -- src/auth`

### Verification sentinel

Before a teammate calls `TaskUpdate(status=completed)`, it must run the task's `Run:` command and then write a sentinel attesting that the run passed:

```bash
mkdir -p ~/.claude/logs/verified/<team_name>
echo "<the Run command> PASSED" > ~/.claude/logs/verified/<team_name>/task-<task_id>.verified
```

The hook deletes the sentinel on a successful completion so it cannot be reused. The hook can't read the teammate's transcript — the sentinel is the teammate's attestation that verification actually happened.

### Bypass tokens

Add either token anywhere in the task subject or description for legitimate exceptions:

| Token | Use when |
|-------|----------|
| `[skip-format-check]` | The task is coordination/research/non-build work and doesn't need the `[role] \| files \| acceptance \| Run:` shape |
| `[skip-verify]` | The task is pure analysis or documentation with no runnable verification command (typical for some `[sa]` / docs-only tasks). Prefer giving the task a real `Run:` (lint, validate, `--dry-run`, query check) over a skip token where one exists |

### Verifying hooks are wired

After install, smoke-test from the repo root:

```bash
# Should exit 2 (block) with "Missing: [role] tag..." on stderr
echo '{"task_id":"test","task_subject":"do something","task_description":""}' \
  | python3 hooks/task_created_format_check.py

# Should exit 0 (allow)
echo '{"task_id":"test","task_subject":"[coding] foo | f.py | tests pass. Run: pytest"}' \
  | python3 hooks/task_created_format_check.py

# Should exit 0 (fail-open)
echo '{}' | python3 hooks/task_completed_verify_gate.py
```

If `claude /doctor` reports the hook commands and Claude Code logs each `TaskCreated` / `TaskCompleted` / `TeammateIdle` decision to `~/.claude/logs/team-hooks.jsonl`, enforcement is live.

The full convention, including loop-guard semantics for `TeammateIdle` and the audit-log schema, lives in `rules/agent-team-protocol.md` → "Enforced Hooks".

## Optional Commands

The `commands/` directory holds optional slash commands that plug into this workflow. They aren't required for the core plan → build → review loop, but cover two common needs around it: starting new work and keeping the configuration current. Install them alongside the other config, then invoke from any session:

```bash
cp -r commands/ ~/.claude/commands/
```

| Command | When to Use | Purpose |
|---------|-------------|---------|
| `/brainstorm` | Starting a new project from a rough idea | Walks through up to 10 clarifying questions (users, scale, integrations, NFRs, budget, deployment, edge cases, MVP scope) and writes `.claude/specs/<slug>/requirements.md` — the starting point the `spec-workflow` skill turns into `spec.md`, `design.md`, and `tasks.md` |
| `/optimize-my-claude` | Following a new Claude model release | Audits the full `~/.claude` configuration against current best practices for the active model — flagging deprecated env vars, stale model IDs, cost leaks, redundant content, and missing features. Presents findings by impact, waits for approval, then applies only the approved changes. Pass an optional focus area (e.g., `/optimize-my-claude settings`) to scope it |

Both commands are interactive — they ask for confirmation before writing files or making configuration changes.

## Plugins

This configuration enables the following Claude Code plugins via `settings.json`:

| Plugin | Purpose |
|--------|---------|
| context7 | Live documentation lookup for libraries and frameworks |
| superpowers | Enhanced development workflows (TDD, debugging, planning) |
| feature-dev | Guided feature development with architecture focus |
| pr-review-toolkit | Comprehensive PR review with specialized agents |
| commit-commands | Git commit, push, and PR creation (GitHub via the `gh` CLI) |
| code-simplifier | Code clarity and maintainability refinement. Ships a **subagent**, not a skill — dispatch it with the `Agent` tool (`code-simplifier:code-simplifier`) |
| frontend-design | Production-grade frontend interface design — `coding-agent` invokes it **before** writing or restyling UI |
| playwright | Browser automation MCP (`browser_navigate`, `browser_snapshot`, `browser_take_screenshot`, …) — `coding-agent` screenshots and critiques what it built, `devops-agent` debugs T4 browser journeys in CI. Dev server or dev/ephemeral stack only; an interactive session is not T4 coverage |
| security-guidance | Security best practices — container hardening, secrets handling, and least-privilege guidance |
| deploy-on-aws | AWS deployment — codebase analysis, service recommendation, cost estimation, IaC generation. Provides `awsiac` (CloudFormation/CDK validation), `awspricing` (cost reports), and an architecture-diagram skill |
| aws-amplify | AWS Amplify Gen 2 — full-stack app deployment, auth, data models, storage, GraphQL APIs, sandbox/production environments |
| aws-serverless | AWS serverless — Lambda design/build/deploy/test, SAM CLI, API Gateway (REST/HTTP/WebSocket), Event Source Mapping, durable functions |
| databases-on-aws | Aurora DSQL — queries, schema inspection, migrations, and best-practice recommendations |
| aws-core | Core AWS services — CDK/CloudFormation IaC, ECS/Fargate/ECR, IAM, CloudWatch/X-Ray observability, SQS/SNS/EventBridge/Kinesis, Amazon Bedrock, AWS SDK usage, Secrets Manager, cost/billing. Provides the `aws-mcp` proxy (`call_aws`, `run_script`, AWS docs) |
| aws-agents | AI agents on AWS — scaffold, build, connect, deploy, harden, and optimize Amazon Bedrock AgentCore agents |
| aws-data-analytics | Data lake & analytics — S3 Tables/Iceberg, Glue/Athena, ingestion, and vector storage. Seven skills: `connecting-to-data-source`, `creating-data-lake-table`, `exploring-data-catalog`, `finding-data-lake-assets`, `ingesting-into-data-lake`, `querying-data-lake`, `storing-and-querying-vectors` |

## Speed & Orchestration Modes

Two on-demand Claude Code modes pair well with this agent-team setup. Both are optional and used per-task — not configured in this repo.

- **`/fast`** — toggles faster Opus output without switching to a smaller model (available on Opus 5.5/5/4.8). Useful for interactive work (live debugging, tight edit-test loops) where latency matters more than token economy. Toggle it at session start rather than mid-conversation. It doesn't change an agent's model — that stays in each agent's `model` frontmatter. **First-party Anthropic API only:** the CLI gates fast mode on backend identity, not model, so on an Amazon Bedrock, Google Vertex, or Microsoft Foundry route it refuses with *"Fast mode is only available when using the Anthropic API directly"* — the underlying beta (`speed: "fast"`) is not offered on those platforms, and no model choice works around it.
- **Workflows / `ultracode`** — multi-agent orchestration that fans a task out across many subagents (parallel audits, large migrations, broad multi-file sweeps, adversarial review). Opt in by including the word **workflow** in a request, monitor progress with `/workflows`, or turn on **ultracode** for a standing workflow-per-task default. A heavier, broader-coverage complement to the lead → teammates → review loop; reach for it when a task genuinely needs the breadth, and stay with the standard team loop otherwise.

## Project-Local Settings (Optional)

`.claude/settings.local.json` is your **personal, per-project** settings file — Claude Code auto-gitignores it (also listed in [`.gitignore`](.gitignore)), so it never gets committed. It's the home for anything you don't want to share or hard-code into the shared config: a **permission allow-list** so Claude Code stops prompting for tools you trust, project MCP opt-ins, and machine- or account-specific `env`/`model` overrides.

Claude Code combines settings across scopes in this priority order:

1. **Managed** (enterprise/MDM) — highest, cannot be overridden
2. **Command-line flags** — temporary session overrides
3. **Local** — `.claude/settings.local.json` (personal, per-project)
4. **Project** — `.claude/settings.json` (shared, committed to git)
5. **User** — `~/.claude/settings.json` (your global defaults) — lowest

For single-valued keys (e.g. `model`), the higher scope wins, so a project's `.claude/settings.local.json` overrides your global settings for that project only. Permission allow-lists are **additive** — entries from every scope combine, so a project-local list extends your global one rather than replacing it.

**Create it** — most commonly to pre-approve the tools and commands you trust, the same `permissions` block you keep in your global `~/.claude/settings.local.json`:

```bash
mkdir -p .claude
cat > .claude/settings.local.json <<'JSON'
{
  "permissions": {
    "allow": [
      "Read",
      "Edit",
      "Grep",
      "Glob",
      "Bash(git status)",
      "Bash(npm test:*)",
      "WebFetch(domain:docs.aws.amazon.com)"
    ]
  }
}
JSON
```

Notes:
- **Scope to least privilege.** Each entry is a tool Claude Code may then run without asking. A bare name like `"Bash"` or `"Edit"` approves *every* use; prefer scoped forms — `"Bash(npm test:*)"`, `"WebFetch(domain:...)"` — for anything with side effects, and grant only what you're comfortable auto-approving.
- Same shape as the repo's own [`.claude/settings.local.json`](.claude/settings.local.json), which ships with an empty `allow` list.
- The file can also carry personal `env` or `model` overrides — e.g. `"model": "opus"`, or on Amazon Bedrock the inference-profile IDs (`"model": "us.anthropic.claude-opus-5-5"` plus `ANTHROPIC_DEFAULT_OPUS_MODEL` / `ANTHROPIC_DEFAULT_SONNET_MODEL` / `ANTHROPIC_DEFAULT_HAIKU_MODEL` entries in `env`, or a `modelOverrides` map). Pin the `sonnet` tier explicitly on Bedrock — left unpinned, the alias can resolve to an older Sonnet than the current one. Set `ANTHROPIC_DEFAULT_HAIKU_MODEL` too: on Bedrock, Claude Code's own background tasks otherwise run on Sonnet rather than Haiku. The main-loop override is `ANTHROPIC_MODEL`. It need **not** restate `hooks` or `enabledPlugins` from the shared config.

## Customization

- **Add agents**: Create a new `<name>.md` in `agents/` with frontmatter (`name`, `description`, `model`, optional `effort`), then reference it in the fullstack-agent's team composition
- **Add rules**: Drop a markdown file in `rules/` — all agents will follow it
- **Add skills**: Create a `<name>/SKILL.md` in `skills/` — agents reference these for domain knowledge
- **Change models**: Edit the `model` field in each agent's YAML frontmatter. Available models: `opus`, `sonnet`, `haiku`
- **Add MCP servers**: Create a `.mcp.json` (none ships — plugins provide MCP capability) — servers are auto-installed via `npx`/`uvx` on first use

## LLM Legal Approval

| Field | Value |
|-------|-------|
| Service | Claude (Anthropic) |
| Approval Status | [To be completed by adopter] |
| Approval Date | [Date] |
| Approval Authority | [Legal/Procurement team] |
| License Terms | [Link to agreement] |
| Usage Restrictions | [Any limitations] |

> **Note**: Adopters must complete this section with their organization's legal approval status before using Claude Code in any project. Consult your legal and procurement teams for guidance on AI/LLM usage policies.

## Dataset Compliance

No dataset is provided or required. This repository contains only configuration files (agent definitions, rules, skills, and MCP server configurations) — no training data, evaluation data, or other datasets are included.

## Security

See [SECURITY.md](SECURITY.md) for the full security overview including threat model, AI security controls, and risk assessment.

For security issue notifications, see [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications).

## License

This library is licensed under the MIT-0 License. See the [LICENSE](LICENSE) file.
