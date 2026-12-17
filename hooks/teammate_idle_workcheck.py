#!/usr/bin/env python3
"""TeammateIdle hook — stop a teammate idling on work assigned to it.

The lead assigns every task by name; teammates never claim. So the hook reads
the team task store at ~/.claude/tasks/<team_name>/ and nudges (exit 2, reason
on stderr) in two cases, checked in order:

  1. OWN WORK OPEN: tasks owned by this teammate whose status is 'pending' or
     'in_progress' and that are unblocked. Idling with one is the stall pattern
     (a finished background run nobody collected). The nudge says to re-check
     the real run state and continue, or report to the lead what it waits on.
  2. FREE WITH WORK QUEUED: the teammate owns no open task, yet unowned,
     unblocked, pending tasks tagged with its role exist. The nudge says to
     tell the lead it is free, and explicitly NOT to claim them.

LOOP GUARD: state at ~/.claude/logs/idle-nudges/<team>__<teammate>.json counts
nudges for the same (case, task set). Case 1 allows MAX_OWN_NUDGES, case 2
allows MAX_FREE_NUDGES; then idle is permitted. A changed set resets the count;
when neither case applies, the state file is removed.

FAIL OPEN: any internal error allows idle.
"""
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from team_hook_common import (  # noqa: E402
    read_payload, allow, block, audit, load_team_tasks, role_of_teammate,
    safe_path_component, NUDGE_DIR,
)

EVENT = "TeammateIdle"
MAX_OWN_NUDGES = 2
MAX_FREE_NUDGES = 1
OPEN_STATUSES = ("pending", "in_progress")


def _state_path(team, teammate):
    safe = "{}__{}".format(safe_path_component(team), safe_path_component(teammate))
    return os.path.join(NUDGE_DIR, safe + ".json")


def _sort_ids(ids):
    return sorted(ids, key=lambda x: (len(x), x))


def _unblocked(task, done):
    return all(b in done for b in (task.get("blockedBy") or []))


def classify(tasks, teammate, role):
    """Return (case, ids): case is 'own', 'free' or None."""
    done = {tid for tid, t in tasks.items() if t.get("status") == "completed"}
    own = [
        tid for tid, t in tasks.items()
        if t.get("owner") == teammate
        and t.get("status") in OPEN_STATUSES
        and _unblocked(t, done)
    ]
    if own:
        return "own", _sort_ids(own)
    if not role:
        return None, []
    role_tag = re.compile(r"\[%s\]" % re.escape(role), re.I)
    queued = [
        tid for tid, t in tasks.items()
        if t.get("status") == "pending"
        and not t.get("owner")
        and _unblocked(t, done)
        and role_tag.search("{} {}".format(t.get("subject", ""), t.get("description", "")))
    ]
    if queued:
        return "free", _sort_ids(queued)
    return None, []


def _read_state(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:
        return {}


def _write_state(path, state):
    try:
        os.makedirs(NUDGE_DIR, exist_ok=True)
        with open(path, "w") as fh:
            json.dump(state, fh)
    except Exception:
        pass


def main():
    p = read_payload()
    team = p.get("team_name")
    teammate = p.get("teammate_name")
    if not team or not teammate:
        allow(EVENT, p, reason="no team or teammate name — not nudging")

    state_path = _state_path(team, teammate)
    case, ids = classify(load_team_tasks(team), teammate, role_of_teammate(teammate))

    if case is None:
        try:
            os.remove(state_path)
        except Exception:
            pass
        allow(EVENT, p, reason="no open own task and no queued role work")

    sig = hashlib.sha1("{}:{}".format(case, ",".join(ids)).encode()).hexdigest()[:12]
    state = _read_state(state_path)
    count = state.get("count", 0) if state.get("sig") == sig else 0
    cap = MAX_OWN_NUDGES if case == "own" else MAX_FREE_NUDGES
    if count >= cap:
        allow(EVENT, p, reason="nudge cap reached for {} set {} — allowing idle".format(case, sig))
    _write_state(state_path, {"sig": sig, "count": count + 1})

    listed = "#" + ", #".join(ids)
    if case == "own":
        reason = (
            "Before idling: task(s) {} are assigned to you and still open. If you were "
            "waiting on a background run, check its real state now (exit status, log tail); "
            "an idle agent is not watching anything. Then continue the next step, or complete "
            "the task, or send the lead (`main`) one line naming exactly what you are blocked "
            "on. (nudge {}/{})"
        ).format(listed, count + 1, cap)
    else:
        reason = (
            "Before idling: you have no open assigned task, and unassigned task(s) {} are "
            "queued for your role. Do NOT claim them. Send the lead (`main`) one line saying "
            "you are free, then idle. (nudge {}/{})"
        ).format(listed, count + 1, cap)
    block(EVENT, p, reason)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # FAIL OPEN
        audit(EVENT, {}, "allow", reason="hook error (fail-open): {}".format(e))
        sys.exit(0)
