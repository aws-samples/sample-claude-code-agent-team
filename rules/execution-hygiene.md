# Execution Hygiene

Always-on rules for command execution and dependency isolation — every session, task, and agent.

## Non-Interactive Execution

All commands MUST run non-interactively: nothing may block on stdin, confirmation, editor pop-up, or pager.

1. Always pass flags that suppress confirmation: `-y`, `--yes`, `--no-input`, `--force`, `DEBIAN_FRONTEND=noninteractive`
2. Never rely on a TTY being attached
3. Disable pagers: `--no-pager`, `--no-cli-pager`, `GIT_PAGER=cat`
4. Provide all inputs via arguments, env vars, or files — no interactive wizards or editor pop-ups
5. Fail loudly on missing input (non-zero exit) rather than prompting
6. Shell scripts: `set -euo pipefail`; never `read -p` or any blocking stdin read; default any "confirm?" variable to yes

### Common Patterns

| Tool | Non-Interactive Form |
|------|----------------------|
| apt | `apt-get install -y foo` (with `DEBIAN_FRONTEND=noninteractive` for installs) |
| pip | `pip install --no-input` |
| npm | `npm init -y`, `npm install` (non-interactive by default) |
| npx | `npx --yes create-foo` |
| vite scaffold | `npx --yes create-vite@latest my-app --template react-ts` |
| git | `git --no-pager <cmd>`, `GIT_PAGER=cat git <cmd>`, `git commit -F <file>` (**not** `-m "..."` — see below), `git merge --no-edit`, `git rebase --no-edit` |
| aws cli | `aws ... --no-cli-pager`, `--output json|table|text|yaml`, env vars or `--cli-input-json` for inputs |
| terraform | `terraform apply -auto-approve`, `terraform init -input=false` |
| cdk | `cdk deploy --require-approval never` |
| sam | `sam deploy --no-confirm-changeset --no-fail-on-empty-changeset` |
| docker | `docker system prune -f` |
| kubectl | `kubectl delete --wait=false` (when blocking is undesirable); never use `--edit` |
| gh / glab | `--yes` on confirm-prompts; pipe body via `--body-file` or `--body` rather than editor |
| ssh | `-o BatchMode=yes -o StrictHostKeyChecking=accept-new` for automation |

### Pager Discipline

Pagers break agent output. Always disable:

```bash
git --no-pager log -10
GIT_PAGER=cat git show HEAD
aws ec2 describe-instances --no-cli-pager
kubectl get pods            # kubectl is non-pager by default; if a wrapper changes that, force `| cat`
```

## Never Pass A Commit Message With `-m "..."` — Use `-F <file>`

Why: backticks inside double quotes are command substitution, silent on success. Make the unsafe form unavailable; care has failed.

```bash
# WRONG — backticks execute, and a quiet success corrupts silently
git commit -m "fix: the `foo` predicate now reads `git ls-files -s` correctly"

# RIGHT — a QUOTED heredoc; nothing inside is expanded or executed
cat > /tmp/msg.txt <<'EOF'
fix: the `foo` predicate now reads `git ls-files -s` correctly
EOF
git commit -F /tmp/msg.txt
```

- The heredoc delimiter **must be quoted** (`<<'EOF'`, not `<<EOF`) — an unquoted heredoc still expands `$vars` and backticks.
- Same for any long prose argument: PR bodies (`--body-file`, not `--body "..."`), issue text, release notes.
- Verify: `git log -1 --format=%B | grep -c '`'` returning 0 when you wrote backticks means they were consumed. Unpushed: `git commit --amend -F <file>`. Published: record the corruption; don't rewrite shared history.

## An Exit Status You Did Not Read Is Not A Success

Why: without `set -e` every line runs regardless of failure, and only the *last* status is reported (a trailing `tail`/`wc`/`echo`/`| cat` becomes it).

1. **Start every multi-line block with `set -euo pipefail`** — ad-hoc blocks too.
2. **Destructive/hard-to-reverse op: assert the precondition explicitly** — e.g. `[ "$(git rev-parse HEAD)" = "$(git rev-parse <intended>)" ]` before an amend, a path existence check before a write. An assertion catches a step that succeeded while doing something else.
3. **Take the backup before the operation.**
4. **Never end a result-bearing command with a formatting step** — capture `rc=$?` or check separately. bash: `${PIPESTATUS[0]}`; **zsh**: `$pipestatus[1]`, and zsh does **not** word-split unquoted parameters (`cmd $args` passes one argument).
5. **Liveness:** neither output-file mtime nor parent CPU (children accrue it) shows progress. Read progress output moving **and** fresh child processes; name which you read.
6. **An empty `git status` means unmodified *when you looked*** (mutation runs, formatters, watchers restore files):
   - Use blob identity — `git hash-object <path>` vs `git rev-parse HEAD:<path>` — only after the mutating process reports completion.
   - Re-resolve citations (grep the token at the line); durable records write `path:line (at <sha>)`. Audit another's citation against its authored tree *before* calling it wrong.
   - Measure a tree you control: `git show HEAD:<path>` or a scratch copy — of **the file**, not the tree.
   - Zero deletions in `--numstat` does not prove an append: `head -c $(wc -c < old) new | cmp - old`, plus a one-byte-flip control.
   - A repo-root-relative pathspec run from a subdirectory makes `git diff` empty — it measured nothing.
   - For what you committed, verify the staged blob (`git show :<path>`). Never commit another agent's file until it says it is done, then confirm bytes are stable over a short interval.
7. **A control must discriminate for the reason you think:**
   - A cardinality is not an identity: for "which X answered", observe content, never a count.
   - A needed cell may be structurally absent from a harness — add a fixture. A test resolving both expected and actual sides cannot detect their divergence.
   - A boolean says *that*, not *why*: capture a reason code with it.
   - Name the observable, why it moves, and the cell that moves it for the wrong reason.
   - Name both instruments of an arithmetic cross-check; one measurement on both sides is not a check. A probe must actually vary its axis (e.g. clear `addopts`).
8. **A correction is a new claim needing its own check** — audit it harder than the original, hardest when it supports your own view. Ask "which tree, host, pipeline?" of every green check. Read the source before summarising it.

## Dependency Isolation

All projects MUST use language-appropriate dependency isolation. Never install project dependencies globally.

### By Language

| Language | Isolation | Version Pinning | Lock File |
|----------|-----------|-----------------|-----------|
| Python | `python -m venv .venv` + `source .venv/bin/activate` (or `uv venv`) | `pyproject.toml` or `requirements.txt` | `requirements.txt` / `uv.lock` / `poetry.lock` |
| JS/TS | Local `node_modules/` (default) | `.nvmrc` + `corepack enable` | `package-lock.json` / `yarn.lock` / `pnpm-lock.yaml` |
| Rust | Cargo per-project (default) | `rust-toolchain.toml` | `Cargo.lock` (binaries) |
| Go | `go mod` (default) | go directive in `go.mod` | `go.mod` + `go.sum` |
| Java/JVM | Maven/Gradle per-project | `.sdkmanrc` + `mvnw` / `gradlew` wrappers | `pom.xml` / `build.gradle` lock |
| Ruby | `bundle config set --local path 'vendor/bundle'` | `.ruby-version` | `Gemfile.lock` |

1. **Pin everything** — language version, package manager version, dependency versions
2. **Isolation dirs in `.gitignore`** — `.venv/`, `node_modules/`, `vendor/bundle/`, `target/`
3. **Lock files in version control** — always commit lock files
4. **CI matches local** — same isolation strategy, same pinned versions
5. **No global installs for project deps** — global tooling (e.g., `pipx`-installed CLIs) is a separate concern from project deps and should still be pinned where possible

## Why Always-On

Applies to direct sessions, team builds (every teammate), background tasks, hooks, and CI. If something legitimately needs interactive input (e.g., `gcloud auth login`), have the user run it — don't drive an interactive flow.
