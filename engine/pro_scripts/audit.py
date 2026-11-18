"""Append-only audit log (SCOPING_ASSISTANT_SPEC §4.3), one JSON object per line.

Fields: ts, job_id, action, item_id, line_id, before, after, reviewer, evidence, input_sha256,
tool_version, plus anything specific to the action.  Nothing in this module rewrites or deletes.
"""
from . import __version__
from .store import append_jsonl, now_iso, read_jsonl

ACTIONS = {"proposed", "accepted", "rejected", "edited", "kept", "relabeled", "split", "merged",
           "inserted", "deleted", "dropped_by_guardrail", "stage_run", "built", "delivered",
           "record_marked", "index_written", "front_matter_written", "reverted", "imported",
           "invoice_issued", "invoice_paid", "comment", "drafted", "smart_cleanup", "attachment_added",
           "gate_override", "stage_retry", "names_prompt", "chain_halted"}


def log(files, job_id, action, *, reviewer, item_id=None, line_id=None, before=None, after=None,
        evidence=None, input_sha256=None, **extra):
    if action not in ACTIONS:
        raise ValueError("unknown audit action %r" % action)
    if not reviewer:
        raise ValueError("every audit entry needs a reviewer (who)")
    entry = {"ts": now_iso(), "job_id": job_id, "action": action, "reviewer": reviewer,
             "item_id": item_id, "line_id": line_id, "before": before, "after": after,
             "evidence": evidence, "input_sha256": input_sha256, "tool_version": __version__}
    entry.update(extra)
    append_jsonl(files.audit, entry)
    return entry


def entries(files):
    return read_jsonl(files.audit)
