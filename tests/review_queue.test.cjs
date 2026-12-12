"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const queue = require("../accounting_agent/static/review_queue.js");

function item(id, mode, status, kind = "supplier_invoice") {
  return {
    case_id: id, kind, policy_mode: mode, review_status: status,
    presentation: {
      party: "Synthetic AB", reference: id, title: "Review case", reason: "Compare evidence",
      amount: "6,250.00 SEK", findings: ["The period is locked."],
      facts: [{value: "2026-05-01"}], journal: [{account: "6110"}],
    },
  };
}

const cases = [
  item("D", "draft_only", "not_required"),
  item("A", "approval_required", "unreviewed", "bank_reconciliation"),
  item("Z", "forbidden", "unreviewed"),
  item("B", "escalation_required", "unreviewed"),
  item("X", "approval_required", "needs_changes"),
  item("C", "approval_required", "reviewed"),
  item("R", "draft_only", "rejected"),
];
const ids = rows => rows.map(row => row.case_id);

test("priority order is deterministic and leaves source evidence in place", () => {
  const saved = structuredClone(cases);
  assert.deepEqual(ids(queue.visible(cases, {})), ["Z", "B", "A", "C", "X", "D", "R"]);
  assert.deepEqual(cases, saved);
});

test("work type, policy, status and amount narrow the same set", () => {
  const filters = {
    query: "6250.00", status: "unreviewed", kind: "bank_reconciliation", policy: "approval_required",
  };
  assert.deepEqual(ids(queue.visible(cases, filters)), ["A"]);
  for (const change of [{kind: "supplier_invoice"}, {policy: "forbidden"},
                        {status: "needs_changes"}, {query: "absent"}]) {
    assert.equal(queue.visible(cases, {...filters, ...change}).length, 0);
  }
});

test("search covers references, journal accounts, dates and findings", () => {
  const example = item("INV-002", "forbidden", "unreviewed");
  for (const query of ["inv-002", "6110", "2026-05", "LOCKED", "6,250", "  Synthetic ab "]) {
    assert.deepEqual(queue.visible([example], {query}), [example]);
  }
});

test("next pending wraps, stays in the filter, skips completed cases and never selects itself", () => {
  const all = queue.visible(cases, {});
  assert.equal(queue.nextPending(all, null).case_id, "Z");
  assert.equal(queue.nextPending(all, "Z").case_id, "B");
  assert.equal(queue.nextPending(all, "A").case_id, "Z");
  const bank = queue.visible(cases, {kind: "bank_reconciliation"});
  assert.equal(queue.nextPending(bank, "Z").case_id, "A");
  assert.equal(queue.nextPending(bank, "A"), null);
  assert.equal(queue.nextPending(queue.visible(cases, {status: "reviewed"}), null), null);
  assert.equal(queue.nextPending([], null), null);
});

test("policy and review status stay independent as a draft is assessed", () => {
  assert.deepEqual(queue.counts(cases), {total: 7, pending: 3, changes: 1, drafts: 2});
  assert.deepEqual(ids(queue.visible(cases, {policy: "drafts"})), ["D", "R"]);
  assert.deepEqual(ids(queue.visible(cases, {policy: "drafts", status: "rejected"})), ["R"]);
  const after = cases.map(c => c.case_id === "Z" ? {...c, review_status: "needs_changes"} : c);
  assert.deepEqual(queue.counts(after), {total: 7, pending: 2, changes: 2, drafts: 2});
  assert.deepEqual(ids(queue.visible(after, {policy: "forbidden"})), ["Z"]);
});
