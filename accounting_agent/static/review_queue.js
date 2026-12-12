"use strict";

// Pure queue operations keep displayed counts and keyboard navigation in sync.
const ReviewQueue = (() => {
  const ranks = {forbidden: 0, escalation_required: 1, approval_required: 2, draft_only: 3, auto_allowed: 4};
  const isDraft = item => ["draft_only", "auto_allowed"].includes(item.policy_mode);
  const reference = item => item.presentation.reference || item.case_id;

  function compare(a, b) {
    return (ranks[a.policy_mode] ?? 5) - (ranks[b.policy_mode] ?? 5)
      || reference(a).localeCompare(reference(b))
      || a.case_id.localeCompare(b.case_id);
  }

  function matches(item, {query = "", status = "all", kind = "all", policy = "all"}) {
    if (kind !== "all" && item.kind !== kind) return false;
    if (policy !== "all" && (policy === "drafts" ? !isDraft(item) : item.policy_mode !== policy)) return false;
    if (status !== "all" && item.review_status !== status) return false;
    const search = query.trim().toLocaleLowerCase();
    if (!search) return true;
    const p = item.presentation;
    const fields = [item.case_id, p.party, p.reference, p.title, p.reason, p.amount,
      p.amount.replaceAll(",", ""), ...p.findings, ...p.facts.map(fact => fact.value),
      ...p.journal.map(entry => entry.account)];
    return fields.some(value => String(value ?? "").toLocaleLowerCase().includes(search));
  }

  function visible(cases, filters) {
    return cases.filter(item => matches(item, filters)).sort(compare);
  }

  function nextPending(visibleCases, selected) {
    const start = visibleCases.findIndex(item => item.case_id === selected);
    for (let offset = 1; offset <= visibleCases.length; offset++) {
      const item = visibleCases[(start + offset) % visibleCases.length];
      if (item.case_id !== selected && item.review_status === "unreviewed") return item;
    }
    return null;
  }

  function counts(cases) {
    return {
      total: cases.length,
      pending: cases.filter(item => item.review_status === "unreviewed").length,
      drafts: cases.filter(isDraft).length,
      changes: cases.filter(item => item.review_status === "needs_changes").length,
    };
  }

  return {visible, nextPending, counts};
})();

if (typeof module !== "undefined") module.exports = ReviewQueue;
