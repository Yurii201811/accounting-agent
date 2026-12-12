"use strict";

const $ = id => document.getElementById(id);
const state = {
  token: "", run: null, selected: null, runs: [], busy: true, dirty: false,
  pending: null, preview: null, visible: [], exportUrl: null, backupUrl: null,
};
const labels = {
  unreviewed: "To review", not_required: "Prepared", reviewed: "Reviewed locally",
  needs_changes: "Needs changes", rejected: "Rejected",
};
const policies = {
  draft_only: "Draft only", auto_allowed: "Prepared", approval_required: "Review required",
  escalation_required: "Senior review required", forbidden: "Blocked",
};
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));
const pathFor = (runId, caseId) => `/api/runs/${encodeURIComponent(runId)}`
  + (caseId ? `/cases/${encodeURIComponent(caseId)}` : "");
function dateText(value) {
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? String(value || "")
    : date.toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"});
}

function feedback(message, error = false) {
  $("feedback").textContent = message;
  $("feedback").dataset.error = String(error);
}

function busy(value) {
  state.busy = value;
  for (const id of ["sample-run", "bundle-file", "refresh", "backup-workspace",
    "cancel-import", "open-existing", "confirm-import"]) {
    $(id).disabled = value || !state.token;
  }
  if ($("review-fields")) $("review-fields").disabled = value;
  $("export-run").disabled = value || state.run?.integrity_verified !== true;
  $("workspace").setAttribute("aria-busy", String(value));
}

async function request(url, body) {
  const response = await fetch(url, body === undefined ? {cache: "no-store"} : {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Accounting-Session": state.token},
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    const result = await response.json();
    const error = new Error(result.error || "The request could not complete.");
    error.code = result.code;
    throw error;
  }
  return response;
}

async function api(url, body) {
  return (await request(url, body)).json();
}

function canLeave() {
  if (state.busy) return false;
  if (!state.dirty) return true;
  reviewFeedback("Save your review or clear its note before leaving this case.", true);
  $("review-note").focus();
  return false;
}

function clearBackup() {
  if (state.backupUrl) URL.revokeObjectURL(state.backupUrl);
  state.backupUrl = null;
  $("download-backup").hidden = true;
  $("download-backup").removeAttribute("href");
  $("backup-feedback").textContent = "";
}

function clearExport() {
  if (state.exportUrl) URL.revokeObjectURL(state.exportUrl);
  state.exportUrl = null;
  $("download-export").removeAttribute("href");
  $("export-preview").hidden = true;
  $("export-json").textContent = "";
}

function clearPreview() {
  state.preview = null;
  $("intake-preview").hidden = true;
  $("intake-details").replaceChildren();
}

function locationForSelection() {
  const params = new URLSearchParams({run: state.run.run_id});
  if (state.selected) params.set("case", state.selected);
  history.replaceState(null, "", "#" + params);
}

function renderHistory() {
  $("run-history").innerHTML = state.runs.length ? state.runs.map(run => {
    const summary = run.status === "completed"
      ? `${run.case_count} ${run.case_count === 1 ? "case" : "cases"} · ${run.pending_count} to review${run.changes_count ? ` · ${run.changes_count} ${run.changes_count === 1 ? "needs" : "need"} changes` : ""}`
      : run.status;
    return `<button type="button" data-run="${escapeHTML(run.run_id)}" aria-current="${state.run?.run_id === run.run_id}">
      <span>${escapeHTML(run.name || "Accounting run")}</span>
      <small>${escapeHTML(dateText(run.created_at))}</small><small>${escapeHTML(summary)}</small>
    </button>`;
  }).join("") : '<p class="muted">No saved runs yet.</p>';
}

async function refreshHistory() {
  state.runs = (await api("/api/runs")).runs;
  renderHistory();
}

function openRun(run) {
  const switched = run.run_id !== state.run?.run_id;
  state.run = run;
  state.selected = null;
  state.dirty = false;
  if (switched || state.preview) resetFilters();
  clearPreview();
  locationForSelection();
  renderRun();
  renderHistory();
}

async function loadRun(id, caseId = null) {
  if (!canLeave()) return;
  busy(true);
  feedback("Loading the saved run…");
  try {
    openRun(await api(pathFor(id)));
    feedback("Saved evidence loaded.");
  } catch (error) {
    feedback(error.message, true);
    return;
  } finally {
    busy(false);
  }
  if (caseId) await selectCase(caseId);
}

function showPreview(report, raw) {
  state.preview = report.valid ? {raw, match: report.matching_run} : null;
  $("intake-preview").hidden = false;
  $("open-existing").hidden = !report.matching_run;
  $("confirm-import").hidden = !report.valid;
  $("confirm-import").textContent = report.matching_run ? "Create separate run" : "Start this run";
  $("intake-title").textContent = report.valid ? report.name : "Correct the input before importing";
  if (report.valid) {
    const counts = report.counts;
    $("intake-details").innerHTML = `
      <p>As of ${escapeHTML(report.evaluation_date)} · ${counts.supplier_invoices} invoices ·
        ${counts.bank_transactions} bank transactions · ${counts.open_items} open items</p>
      ${report.bank_net.length ? `<p>Net bank movement · ${report.bank_net.map(escapeHTML).join(" · ")}</p>` : ""}
      ${report.matching_run ? `<p class="warning">An identical bundle was saved on ${escapeHTML(dateText(report.matching_run.created_at))}.
        Open it to keep the existing reviews. A separate run starts with no review notes.</p>` : ""}`;
  } else {
    $("intake-details").innerHTML = `<p>Nothing was saved. Array positions start at 0. Choose the corrected JSON file to check again.</p>
      <ul class="issues">${report.issues.map(item => `<li><code>${escapeHTML(item.path)}</code> ${escapeHTML(item.message)}</li>`).join("")}</ul>`;
  }
  feedback(report.valid ? "Input checked. Review the summary before saving." : "Import needs correction.", !report.valid);
  $("intake-title").focus();
}

async function previewFile(file) {
  if (!file || !canLeave()) return;
  busy(true);
  clearPreview();
  feedback("Checking the file without saving it…");
  try {
    if (file.size > 1800000) throw new Error("Use a synthetic JSON bundle up to 1.8 MB.");
    const raw = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
    // Parse only to validate the single value. Send the original JSON so duplicate
    // keys and numeric precision reach the server unchanged.
    JSON.parse(raw);
    const report = await api("/api/intake/preview", `{"bundle":${raw}}`);
    showPreview(report, raw);
  } catch (error) {
    feedback(`Could not check this bundle. ${error.message}`, true);
  } finally {
    busy(false);
  }
}

async function startRun(raw) {
  if (!canLeave()) return;
  busy(true);
  clearBackup();
  clearExport();
  feedback("Preparing proposals and checking policy…");
  try {
    const input = raw ?? await (await request("/api/sample")).text();
    if (state.pending?.input !== input) state.pending = {input, key: crypto.randomUUID()};
    const run = await api("/api/runs", `{"bundle":${input},"request_key":${JSON.stringify(state.pending.key)}}`);
    state.pending = null;
    openRun(run);
    feedback(run.status === "completed" ? "Run saved. Select a case to review its evidence."
      : `Saved run status · ${run.status}`, run.status !== "completed");
  } catch (error) {
    feedback(`${error.message} Check Work history for the saved status.`, true);
  } finally {
    try { await refreshHistory(); } catch (_) { feedback("Work history could not refresh. Use Refresh to retry.", true); }
    busy(false);
  }
}

function renderRun() {
  clearExport();
  const run = state.run;
  $("empty-workspace").hidden = true;
  $("active-run").hidden = false;
  $("run-title").textContent = run.name || "Accounting run";
  $("run-scope").textContent = `${run.client_id} · ${run.entity_id}`;
  $("run-meta").textContent = `${dateText(run.created_at)} · ${run.status} · Saved locally`;
  const error = run.integrity_verified === false
    ? "Saved evidence is inconsistent. Reviews and exports are blocked. Restore a verified backup."
    : run.error;
  $("run-error").hidden = !error;
  $("run-error").textContent = error || "";
  $("run-work").hidden = !run.cases.length;
  const totals = ReviewQueue.counts(run.cases);
  for (const [name, count] of Object.entries(totals)) $(`stat-${name}`).textContent = count;
  if (!state.selected) {
    const groups = ["forbidden", "escalation_required", "approval_required"].map(policy => {
      const count = run.cases.filter(c => c.review_status === "unreviewed" && c.policy_mode === policy).length;
      return count ? `<button type="button" data-priority="${policy}">${policies[policy]}<strong>${count}</strong></button>` : "";
    }).join("");
    $("case-detail").innerHTML = `<div class="detail-empty">
      <h3>${totals.pending ? "Pending reviews in this run" : "No pending reviews"}</h3>
      <p>Select a case to inspect its evidence and proposal.</p>
      ${groups ? `<div class="priority-groups">${groups}</div>` : ""}
      ${totals.pending ? '<button type="button" id="first-pending" class="primary">Open next pending case</button>' : ""}</div>`;
    $("first-pending")?.addEventListener("click", goToNext);
    $("case-detail").querySelectorAll("[data-priority]").forEach(button => {
      button.addEventListener("click", () => {
        resetFilters("pending");
        $("case-policy").value = button.dataset.priority;
        renderCases();
        $("case-list").querySelector("button")?.focus();
      });
    });
  }
  renderCases();
  renderAudit();
}

function filters() {
  return {
    query: $("case-search").value, status: $("case-filter").value,
    kind: $("case-kind").value, policy: $("case-policy").value,
  };
}

function resetFilters(stat = "total") {
  $("case-search").value = "";
  $("case-kind").value = "all";
  $("case-filter").value = ({pending: "unreviewed", changes: "needs_changes"})[stat] || "all";
  $("case-policy").value = stat === "drafts" ? "drafts" : "all";
}

function renderCases() {
  const current = filters();
  const cases = ReviewQueue.visible(state.run.cases, current);
  const key = JSON.stringify([state.run.run_id, current]);
  if (key !== state.queueKey) $("case-list").scrollTop = 0;
  state.queueKey = key;
  state.visible = cases;
  const quickFilter = current.kind === "all" && !current.query.trim() && (
    current.policy === "all" ? ({all: "total", unreviewed: "pending", needs_changes: "changes"})[current.status]
      : current.policy === "drafts" && current.status === "all" ? "drafts" : null
  );
  document.querySelectorAll("[data-stat]").forEach(button => {
    button.setAttribute("aria-pressed", String(quickFilter === button.dataset.stat));
  });
  $("case-count").textContent = `${cases.length} of ${state.run.cases.length}`;
  const next = ReviewQueue.nextPending(cases, state.selected);
  $("next-pending").disabled = !next;
  if ($("first-pending")) $("first-pending").hidden = !next;
  if ($("continue-review")) $("continue-review").hidden = !next;
  if ($("outside-filter")) $("outside-filter").hidden = cases.some(c => state.selected === c.case_id);
  $("case-list").innerHTML = cases.length ? cases.map(item => {
    const p = item.presentation;
    return `<button type="button" class="case-card" data-case="${escapeHTML(item.case_id)}" aria-current="${state.selected === item.case_id}">
      <span class="case-top"><strong>${escapeHTML(p.party || "Unidentified counterparty")}</strong>
        <span class="case-amount">${escapeHTML(p.amount)}</span></span>
      <span class="case-reference">${item.kind === "supplier_invoice" ? "Invoice" : "Bank"} · ${escapeHTML(p.reference || item.case_id)}</span>
      <span class="case-reason">${escapeHTML(p.title)}</span>
      <span class="case-tags">${policyBadge(item)}
        <span class="badge">${escapeHTML(labels[item.review_status])}</span></span></button>`;
  }).join("") : `<div class="no-cases">No cases match these filters.
    <button id="clear-cases" type="button" class="text-button">Clear filters</button></div>`;
}

function goToNext() {
  const next = ReviewQueue.nextPending(state.visible, state.selected);
  if (next) selectCase(next.case_id);
}

async function selectCase(id, draft = null) {
  if (state.busy || (!draft && !canLeave())) return;
  busy(true);
  try {
    const item = await api(pathFor(state.run.run_id, id));
    const previous = state.run.cases.find(c => c.case_id === id);
    if (draft || previous?.review_revision !== item.review_revision || !item.integrity_verified) {
      // Another tab saved work. Refresh the whole queue and audit, not just this card.
      clearBackup();
      clearExport();
      const latest = await api(pathFor(state.run.run_id));
      if (latest.cases.find(c => c.case_id === id)?.review_revision !== item.review_revision) {
        throw new Error("Another review just arrived. Load the case again.");
      }
      if (draft && (!latest.integrity_verified || !item.integrity_verified)) {
        throw new Error("Evidence checks failed. Copy your note before restoring a verified backup.");
      }
      state.run = latest;
      renderAudit();
    }
    state.selected = id;
    mergeCase(item);
    renderDetail(item, draft);
    renderCases();
    locationForSelection();
    feedback(`Case ${item.presentation.reference || id} loaded.`);
    const card = $("case-list").querySelector('[aria-current="true"]');
    if (card) $("case-list").scrollTop = card.offsetTop;
    if (draft) {
      reviewFeedback("Latest review loaded. Compare the saved history with your retained note before saving again.");
      $("history-title").focus();
    } else {
      $("case-detail").focus({preventScroll: true});
      $("case-detail").scrollIntoView({block: "nearest"});
    }
  } catch (error) {
    if (draft) reviewFeedback(error.message, true);
    else feedback(error.message, true);
  } finally {
    busy(false);
  }
}

function mergeCase(item) {
  state.run.cases = state.run.cases.map(c => c.case_id === item.case_id ? item : c);
  if (!item.integrity_verified) state.run.integrity_verified = false;
  const totals = ReviewQueue.counts(state.run.cases);
  for (const [key, count] of Object.entries(totals)) {
    $(`stat-${key}`).textContent = count;
  }
  const historyItem = state.runs.find(run => run.run_id === state.run.run_id);
  if (historyItem) {
    historyItem.pending_count = totals.pending;
    historyItem.changes_count = totals.changes;
    renderHistory();
  }
}

function policyBadge(item) {
  return `<span class="badge" data-severity="${escapeHTML(item.presentation.severity)}">${escapeHTML(policies[item.policy_mode] || item.policy_mode)}</span>`;
}

function proposalHTML(item) {
  const p = item.presentation;
  if (p.journal.length) {
    return `<details><summary>Proposed journal · ${p.journal.length} lines</summary>
      <table class="candidate-table journal-table"><caption>Draft entries</caption>
      <thead><tr><th scope="col">Account</th><th scope="col">Debit</th><th scope="col">Credit</th></tr></thead>
      <tbody>${p.journal.map(line => `<tr>
        <th scope="row">${escapeHTML(line.account)} <span>${escapeHTML(line.name)}</span></th>
        <td>${escapeHTML(line.debit || "Missing")}</td><td>${escapeHTML(line.credit || "Missing")}</td>
      </tr>`).join("")}</tbody></table></details>`;
  }
  if (p.candidates.length) {
    return `<table class="candidate-table"><caption>Tied candidates · none selected</caption>
      <thead><tr><th scope="col">Reference</th><th scope="col">Score</th></tr></thead>
      <tbody>${p.candidates.map(c => `<tr><td>${escapeHTML(c.reference)}</td>
        <td>${escapeHTML(c.score)}</td></tr>`).join("")}</tbody></table>`;
  }
  const explanations = item.packet.selected_candidate?.explanations || [];
  return explanations.length ? `<details><summary>Why this match was proposed</summary>
    <ul>${explanations.map(line => `<li>${escapeHTML(line)}</li>`).join("")}</ul></details>` : "";
}

function reviewFeedback(message, error = false) {
  $("review-feedback").textContent = message;
  $("review-feedback").dataset.error = String(error);
}

function currentDraft() {
  return {outcome: $("review-outcome").value, note: $("review-note").value};
}

function renderDetail(item, draft = null) {
  const p = item.presentation;
  const reviews = item.reviews;
  const blocked = !item.integrity_verified || !state.run.integrity_verified;
  const outcomes = item.policy_mode === "forbidden" ? ["needs_changes", "rejected"]
    : ["reviewed", "needs_changes", "rejected"];
  $("case-detail").innerHTML = `
    <div class="detail-heading">
      <p id="outside-filter" class="warning" hidden>This case is outside the current filters.</p>
      <div class="case-tags">${policyBadge(item)}<span class="badge">${escapeHTML(labels[item.review_status])}</span></div>
      <h3>${escapeHTML(p.party || "Case evidence")}</h3>
      <p class="muted">${escapeHTML(p.reference || item.case_id)} · ${item.kind === "bank_reconciliation" ? "Bank transaction" : "Supplier invoice"}</p>
      ${p.amount ? `<div class="detail-amount">${escapeHTML(p.amount)}</div>` : ""}
    </div>
    <div class="detail-body">
      <div class="decision" data-severity="${escapeHTML(p.severity)}">
        <strong>${escapeHTML(p.title)}</strong>${escapeHTML(p.reason)}
      </div>
      <dl class="facts">${p.facts.map(fact => `<div><dt>${escapeHTML(fact.label)}</dt>
        <dd>${escapeHTML(fact.value)}</dd></div>`).join("")}</dl>
      ${p.findings.length ? `<details ${item.policy_mode === "forbidden" ? "open" : ""}>
        <summary>Risk and validation findings (${p.findings.length})</summary>
        <ul>${p.findings.map(message => `<li>${escapeHTML(message)}</li>`).join("")}</ul></details>` : ""}
      ${proposalHTML(item)}
      ${blocked ? '<p class="error-box">Evidence checks failed. Restore a verified backup before reviewing.</p>' : `
        <form id="review-form" class="review-form">
          <h4>Record a local review</h4>
          <p>Original policy stays in force. Saving a review does not authorize financial actions.</p>
          <fieldset id="review-fields">
            <label>Outcome<select id="review-outcome">
              ${outcomes.map(outcome => `<option value="${outcome}">${labels[outcome]}</option>`).join("")}
            </select></label>
            <label>Review note<textarea id="review-note" maxlength="2000" required
              placeholder="What did you verify, or what needs to change?"></textarea></label>
            <div class="review-actions">
              <button class="primary" id="save-review" type="submit">Save review</button>
              <button id="clear-note" class="text-button" type="button">Clear note</button>
              <button id="continue-review" class="text-button" type="button" hidden>Next pending case →</button>
            </div>
            <p>Local operator · Revision ${escapeHTML(item.review_revision)}</p>
            <p id="review-feedback" role="status"></p>
            <button type="button" id="reload-review" hidden>Load latest review and keep my note</button>
          </fieldset>
        </form>`}
      <div class="review-history">
        <h4 id="history-title" tabindex="-1">Saved review history</h4>
        ${reviews.length ? `<ol reversed>${[...reviews].reverse().map(review => `<li>
          <strong>${escapeHTML(labels[review.outcome])}</strong> · ${escapeHTML(dateText(review.decided_at))}
          <p>${escapeHTML(review.note)}</p></li>`).join("")}</ol>` : '<p>No review recorded for this case.</p>'}
      </div>
      <details><summary>Source packet and accounting proposal</summary><pre>${escapeHTML(item.source_json)}</pre></details>
      <details><summary>Evidence identity</summary><p class="muted">SHA-256 of this saved case packet</p>
        <pre>${escapeHTML(item.evidence_hash)}</pre></details>
    </div>`;

  state.dirty = Boolean(draft?.note.trim());
  if (blocked) return;
  const outcome = draft?.outcome || item.review_status;
  if (outcomes.includes(outcome)) $("review-outcome").value = outcome;
  $("review-note").value = draft?.note || "";
  $("review-note").addEventListener("input", () => {
    state.dirty = Boolean($("review-note").value.trim());
    if ($("reload-review").hidden) reviewFeedback(state.dirty ? "Unsaved note" : "");
  });
  $("clear-note").addEventListener("click", () => {
    $("review-note").value = "";
    state.dirty = false;
    if ($("reload-review").hidden) reviewFeedback("");
    $("review-note").focus();
  });
  $("reload-review").addEventListener("click", () => selectCase(item.case_id, currentDraft()));
  $("continue-review").addEventListener("click", goToNext);
  $("review-form").addEventListener("submit", event => {
    event.preventDefault();
    if (!state.busy && !$("save-review").disabled) saveReview(item);
  });
}

async function saveReview(item) {
  const {outcome, note} = currentDraft();
  if (!note.trim()) {
    reviewFeedback("Add a review note before saving.", true);
    $("review-note").focus();
    return;
  }
  const runId = state.run.run_id;
  busy(true);
  clearExport();
  clearBackup();
  reviewFeedback("Saving your assessment…");
  try {
    const updated = await api(pathFor(runId, item.case_id) + "/review",
      {outcome, note: note.trim(), expected_revision: item.review_revision});
    state.dirty = false;
    mergeCase(updated);
    try {
      state.run = await api(pathFor(runId));
      await refreshHistory();
      feedback("Review and audit event saved. Financial policy is unchanged.");
    } catch (_) {
      feedback("Review saved. Use Refresh to update the overview.", true);
    }
    renderDetail(updated);
    renderRun();
    if ($("review-feedback")) reviewFeedback(`Review saved · Revision ${updated.review_revision}`);
  } catch (error) {
    reviewFeedback(error.message, true);
    if (error.code === "stale_review") {
      $("save-review").disabled = true;
      $("reload-review").hidden = false;
    }
  } finally {
    busy(false);
    if ($("reload-review")?.hidden === false) $("reload-review").focus();
    else $("save-review")?.focus({preventScroll: true});
  }
}

function renderAudit() {
  const events = state.run.audit;
  $("audit-list").innerHTML = `<ol class="audit-events">${events.map(event => `
    <li><span>${escapeHTML(event.event_type.replaceAll("_", " "))}${event.case_id ? ` · ${escapeHTML(event.case_id)}` : ""}</span>
    <time>${escapeHTML(dateText(event.created_at))}</time></li>`).join("")}</ol>`;
}

async function prepareExport() {
  if (!canLeave()) return;
  busy(true);
  clearExport();
  feedback("Verifying saved evidence…");
  try {
    const text = await (await request(pathFor(state.run.run_id) + "/export")).text();
    const exported = JSON.parse(text);
    if (!exported.integrity_verified) throw new Error("Evidence checks failed. Export is blocked.");
    // A JS round-trip can change 1.0 to 1 and round large integers, invalidating the content hash.
    state.exportUrl = URL.createObjectURL(new Blob([text], {type: "application/json"}));
    $("download-export").href = state.exportUrl;
    $("download-export").download = `accounting-evidence-${state.run.run_id}.json`;
    $("export-summary").textContent = `${exported.cases.length} cases · ${exported.reviews.length} review records · ${exported.audit.length} audit events · Evidence checks passed`;
    $("export-json").textContent = text;
    $("export-preview").hidden = false;
    $("export-title").focus();
    feedback("Evidence package prepared from saved records.");
  } catch (error) {
    feedback(error.message, true);
  } finally {
    busy(false);
  }
}

async function prepareBackup() {
  if (!canLeave()) return;
  busy(true);
  clearBackup();
  $("backup-feedback").textContent = "Checking and packaging saved work…";
  try {
    const response = await request("/api/workspace/backup");
    state.backupUrl = URL.createObjectURL(await response.blob());
    $("download-backup").href = state.backupUrl;
    $("download-backup").download = "accounting-workspace.zip";
    $("download-backup").hidden = false;
    $("backup-feedback").textContent = "Verified backup ready. Save the ZIP to keep a recovery copy.";
    $("download-backup").focus();
  } catch (error) {
    $("backup-feedback").textContent = error.message;
  } finally {
    busy(false);
  }
}

$("sample-run").addEventListener("click", () => startRun());
document.querySelector(".skip").addEventListener("click", event => {
  event.preventDefault();
  $("workspace").focus();
});
$("bundle-file").addEventListener("change", event => {
  const file = event.target.files[0];
  event.target.value = "";
  previewFile(file);
});
$("confirm-import").addEventListener("click", () => {
  if (state.preview) startRun(state.preview.raw);
});
$("open-existing").addEventListener("click", () => {
  if (state.preview?.match) loadRun(state.preview.match.run_id);
});
$("cancel-import").addEventListener("click", () => {
  clearPreview();
  feedback("Preview dismissed. Nothing was saved.");
  $("bundle-file").focus();
});
$("run-history").addEventListener("click", event => {
  const button = event.target.closest("[data-run]");
  if (button) loadRun(button.dataset.run);
});
$("case-list").addEventListener("click", event => {
  const button = event.target.closest("[data-case]");
  if (button) selectCase(button.dataset.case);
  if (event.target.id === "clear-cases") $("clear-filters").click();
});
$("next-pending").addEventListener("click", goToNext);
$("case-search").addEventListener("input", renderCases);
for (const id of ["case-kind", "case-filter", "case-policy"]) $(id).addEventListener("change", renderCases);
$("clear-filters").addEventListener("click", () => {
  resetFilters();
  renderCases();
  $("case-search").focus();
});
document.querySelectorAll("[data-stat]").forEach(button => {
  button.addEventListener("click", () => {
    resetFilters(button.dataset.stat);
    renderCases();
  });
});
$("refresh").addEventListener("click", async () => {
  if (!canLeave()) return;
  busy(true);
  clearExport();
  clearBackup();
  try {
    await refreshHistory();
  } catch (error) {
    feedback(error.message, true);
    return;
  } finally {
    busy(false);
  }
  const id = state.run?.run_id || state.runs[0]?.run_id;
  if (id) await loadRun(id, state.selected);
});
$("export-run").addEventListener("click", prepareExport);
$("backup-workspace").addEventListener("click", prepareBackup);
window.addEventListener("beforeunload", event => {
  if (state.dirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});

async function init() {
  try {
    state.token = (await api("/api/session")).csrf_token;
    await refreshHistory();
    busy(false);
    const params = new URLSearchParams(location.hash.slice(1));
    const id = params.get("run");
    if (id) await loadRun(id, params.get("case"));
    else if (state.runs.length) await loadRun(state.runs[0].run_id);
    $("empty-workspace").hidden = Boolean(state.run);
  } catch (error) {
    feedback(`Workspace could not load. ${error.message}`, true);
  }
}
init();
