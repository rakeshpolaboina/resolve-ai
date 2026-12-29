const state = { data: null, filter: "all", selectedCase: null, busy: false };
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

function escapeHTML(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);
}

function timeAgo(value) {
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return "just now";
  const seconds = Math.max(0, Math.round((Date.now() - date.valueOf()) / 1000));
  if (seconds < 15) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function statusLabel(status) {
  return ({ awaiting_verification: "Awaiting verification", investigating: "Investigating", resolved: "Resolved", escalated: "Escalated" })[status] || status;
}

function issueLabel(type) {
  return ({ payment_mismatch: "Payment mismatch", delayed_delivery: "Delayed delivery", general: "Customer request" })[type] || type;
}

function statusPill(status) {
  return `<span class="status-pill status-${escapeHTML(status)}">${escapeHTML(statusLabel(status))}</span>`;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body?.error?.message || `Request failed (${response.status})`);
  return body;
}

function toast(message, type = "success") {
  const node = document.createElement("div");
  node.className = `toast ${type === "error" ? "error" : ""}`;
  node.textContent = message;
  $("#toastRegion").append(node);
  window.setTimeout(() => node.remove(), 3800);
}

function renderStats() {
  const stats = state.data.stats;
  $("#currentDate").textContent = new Date().toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" }).toUpperCase();
  $("#statOpen").textContent = stats.open_cases;
  $("#statWaiting").textContent = stats.awaiting_verification;
  $("#statFollowups").textContent = stats.pending_commitments;
  $("#statMemory").textContent = stats.memories;
  $("#navCaseCount").textContent = stats.open_cases;
}

function renderCases() {
  const cases = state.data.cases.filter((item) => {
    if (state.filter === "active") return ["investigating", "awaiting_verification", "escalated"].includes(item.status);
    if (state.filter === "resolved") return item.status === "resolved";
    return true;
  });
  $("#caseRows").innerHTML = cases.map((item) => `
    <tr data-case-id="${escapeHTML(item.id)}" tabindex="0" aria-label="Open ${escapeHTML(item.id)} details">
      <td><span class="case-id">${escapeHTML(item.id)}</span><span class="case-title-cell">${escapeHTML(item.title)}</span></td>
      <td><span class="case-customer">${escapeHTML(item.customer_name)}</span></td>
      <td><span class="issue-label">${escapeHTML(issueLabel(item.issue_type))}</span></td>
      <td>${statusPill(item.status)}</td>
      <td class="updated-cell">${escapeHTML(timeAgo(item.updated_at))}</td>
    </tr>`).join("");
  $("#emptyCases").classList.toggle("hidden", cases.length !== 0);
  $$("#caseRows tr").forEach((row) => {
    row.addEventListener("click", () => openCase(row.dataset.caseId));
    row.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") openCase(row.dataset.caseId); });
  });
}

function renderActivity() {
  const items = state.data.activity;
  $("#activityList").innerHTML = items.length ? items.slice(0, 6).map((item) => {
    const avatar = item.agent === "Payment simulator" || item.agent === "Courier simulator" ? "simulator" : item.agent;
    const initial = avatar === "simulator" ? "·" : escapeHTML(item.agent.slice(0, 1));
    return `<article class="activity-item"><div class="activity-avatar ${escapeHTML(avatar)}">${initial}</div><div class="activity-copy"><div><b>${escapeHTML(item.agent)}</b> ${escapeHTML(item.summary)}<span class="activity-time">${escapeHTML(timeAgo(item.created_at))}</span></div><span class="activity-case">${escapeHTML(item.case_id)} · ${escapeHTML(item.case_title)}</span></div></article>`;
  }).join("") : `<div class="empty-state"><div class="empty-glyph">✧</div><b>Ready for the first case</b><span>Agent work will appear here.</span></div>`;
}

function render() {
  renderStats();
  renderCases();
  renderActivity();
}

async function refresh() {
  try {
    state.data = await api("/api/bootstrap");
    render();
    $("#schedulerStatus").innerHTML = "<i></i> Follow-up scheduler running";
  } catch (error) {
    $("#schedulerStatus").textContent = "Server connection lost";
    if (!state.data) toast(error.message, "error");
  }
}

function showModal(selector) {
  $(selector).classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function hideModal(selector) {
  $(selector).classList.add("hidden");
  if ($$(".modal-backdrop:not(.hidden)").length === 0) document.body.style.overflow = "";
}

async function openCase(caseId) {
  try {
    const { case: item } = await api(`/api/cases/${encodeURIComponent(caseId)}`);
    state.selectedCase = item;
    renderCaseDetail(item);
    showModal("#detailModal");
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderCaseDetail(item) {
  const timeline = item.timeline.length ? item.timeline.map((event) => `
    <div class="timeline-row"><div class="timeline-mark ${escapeHTML(event.agent)}">${escapeHTML(event.agent === "Payment simulator" || event.agent === "Courier simulator" ? "·" : event.agent.slice(0, 1))}</div><div class="timeline-copy"><b>${escapeHTML(event.agent)} · ${escapeHTML(event.event_type.replaceAll("_", " "))}</b><p>${escapeHTML(event.summary)}</p><small>${escapeHTML(new Date(event.created_at).toLocaleString())}</small></div></div>`).join("") : `<span class="detail-sub">No activity yet.</span>`;
  const commitment = item.commitments[0];
  const commitmentHtml = commitment ? `<div class="commitment-box"><div class="commitment-line">${escapeHTML(commitment.promised_action)}</div><div class="commitment-meta">${escapeHTML(commitment.responsible_party)} · ${escapeHTML(commitment.status)} · ${commitment.reminder_count}/${commitment.max_reminders} reminders</div></div>` : `<div class="detail-sub">No follow-up commitment was created.</div>`;
  const reference = item.payment_id ? `${item.payment_id} · ${escapeHTML(item.payment_amount || "Amount pending")} · ${escapeHTML(item.payment_status || "unknown")}` : item.order_id ? `${item.order_id} · ${escapeHTML(item.order_item || "Order")} · ${escapeHTML(item.order_status || "unknown")}` : "No verified order or payment linked";
  const canAdvance = item.status === "awaiting_verification" && item.issue_type !== "general";
  $("#detailContent").innerHTML = `
    <div class="detail-top"><div class="detail-title-wrap"><div class="section-kicker">${escapeHTML(item.id)} · ${escapeHTML(issueLabel(item.issue_type).toUpperCase())}</div><h2 id="detailTitle">${escapeHTML(item.title)}</h2><p class="detail-sub">${escapeHTML(item.customer_name)} · ${escapeHTML(item.customer_email)}</p></div><div class="detail-status">${statusPill(item.status)}</div></div>
    <div class="detail-overview"><div class="detail-fact"><span>Assigned agent</span><b>${escapeHTML(item.assigned_agent)}</b></div><div class="detail-fact"><span>Current record</span><b>${reference}</b></div><div class="detail-fact"><span>Created</span><b>${escapeHTML(timeAgo(item.created_at))}</b></div></div>
    <div class="detail-section"><div class="detail-section-title">Customer report</div><div class="detail-description">${escapeHTML(item.description)}</div></div>
    <div class="detail-section"><div class="detail-section-title">Promise ledger</div>${commitmentHtml}</div>
    <div class="detail-section"><div class="detail-section-title">Agent timeline <span>${item.timeline.length} events</span></div>${timeline}</div>
    <div class="detail-actions">${canAdvance ? `<button class="primary-button" id="advanceCase">Simulate verified outcome <span>→</span></button>` : ""}<button class="secondary-button" id="closeDetailAction">Close</button><span class="detail-note">A case is resolved only after current demo records confirm the outcome.</span></div>`;
  $("#advanceCase")?.addEventListener("click", advanceSelectedCase);
  $("#closeDetailAction")?.addEventListener("click", () => hideModal("#detailModal"));
}

async function advanceSelectedCase() {
  if (!state.selectedCase) return;
  const button = $("#advanceCase");
  if (button) button.disabled = true;
  try {
    const { case: item } = await api(`/api/cases/${encodeURIComponent(state.selectedCase.id)}/advance`, { method: "POST", body: "{}" });
    state.selectedCase = item;
    renderCaseDetail(item);
    await refresh();
    toast(item.status === "resolved" ? "Evidence verified. Case resolved." : "Evidence recorded. Waiting for the next scheduler check.");
  } catch (error) {
    toast(error.message, "error");
    if (button) button.disabled = false;
  }
}

async function runDemo(scenario, button) {
  if (state.busy) return;
  state.busy = true;
  const original = button.innerHTML;
  button.disabled = true;
  button.textContent = "Starting workflow…";
  try {
    const { case: item } = await api("/api/demo/trigger", {
      method: "POST",
      body: JSON.stringify({ scenario, memory_enabled: $("#memoryToggle").checked }),
    });
    await refresh();
    toast(`${item.id} started. Open the case to watch the agents work.`);
    await openCase(item.id);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    state.busy = false;
    button.disabled = false;
    button.innerHTML = original;
  }
}

async function submitCase(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = $(".form-submit", form);
  button.disabled = true;
  button.textContent = "Investigating…";
  const formData = new FormData(form);
  try {
    const { case: item } = await api("/api/cases", {
      method: "POST",
      body: JSON.stringify({
        customer_name: formData.get("customer_name"),
        customer_email: formData.get("customer_email"),
        description: formData.get("description"),
        memory_enabled: $("#memoryToggle").checked,
      }),
    });
    hideModal("#caseModal");
    form.reset();
    form.elements.customer_name.value = "Alex Morgan";
    form.elements.customer_email.value = "alex@example.test";
    await refresh();
    toast(`${item.id} created and investigated.`);
    await openCase(item.id);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.innerHTML = 'Create and investigate <span>→</span>';
  }
}

async function resetDemo() {
  if (!window.confirm("Reset this local demo? This clears the cases, events, and saved experiences in this folder.")) return;
  try {
    await api("/api/demo/reset", { method: "POST", body: "{}" });
    await refresh();
    toast("Local demo data reset.");
  } catch (error) {
    toast(error.message, "error");
  }
}

$("#paymentDemo").addEventListener("click", (event) => runDemo("payment_mismatch", event.currentTarget));
$("#deliveryDemo").addEventListener("click", (event) => runDemo("delayed_delivery", event.currentTarget));
$("#newCaseButton").addEventListener("click", () => showModal("#caseModal"));
$("#closeModal").addEventListener("click", () => hideModal("#caseModal"));
$("#closeDetail").addEventListener("click", () => hideModal("#detailModal"));
$("#caseModal").addEventListener("click", (event) => { if (event.target === event.currentTarget) hideModal("#caseModal"); });
$("#detailModal").addEventListener("click", (event) => { if (event.target === event.currentTarget) hideModal("#detailModal"); });
$("#caseForm").addEventListener("submit", submitCase);
$("#resetButton").addEventListener("click", resetDemo);
$("#refreshButton").addEventListener("click", refresh);
$("#allActivityButton").addEventListener("click", () => {
  const latest = state.data?.activity[0];
  if (latest) openCase(latest.case_id);
});
$("#navCases").addEventListener("click", () => $("#casesPanel").scrollIntoView({ behavior: "smooth", block: "start" }));
$("#navCommitments").addEventListener("click", () => {
  const active = state.data?.cases.find((item) => item.status === "awaiting_verification");
  if (active) openCase(active.id); else toast("There are no active commitments right now.");
});
$("#navMemory").addEventListener("click", () => toast(`${state.data?.stats.memories || 0} saved, redacted resolution notes. Memory is stored locally.`));
$$(".filter-tab").forEach((button) => button.addEventListener("click", () => {
  state.filter = button.dataset.filter;
  $$(".filter-tab").forEach((tab) => tab.classList.toggle("selected", tab === button));
  renderCases();
}));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    hideModal("#caseModal");
    hideModal("#detailModal");
  }
});

refresh();
window.setInterval(refresh, 2500);
