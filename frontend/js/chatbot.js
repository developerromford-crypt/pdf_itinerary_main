// AI itinerary chatbot: threads, messages and message actions (copy, edit & resend, regenerate, delete).

const CHAT = {
  messages: [], // messages of the open thread, as returned by the API
  busy: false, // true while the AI is answering; blocks other actions
};

function chatBox() {
  return document.getElementById("chat-messages");
}

function setChatBusy(busy) {
  CHAT.busy = busy;
  document.getElementById("chat-send-btn").disabled = busy;
  chatBox().classList.toggle("is-busy", busy);
}

function showThinking() {
  chatBox().insertAdjacentHTML("beforeend", `<div class="chat-row assistant"><div class="chat-msg assistant chat-pending">Planning with AI... a full itinerary can take up to a minute.</div></div>`);
  chatBox().scrollTop = chatBox().scrollHeight;
}

async function loadChatThreads() {
  try {
    const data = await API.get("/api/chat/threads");
    const select = document.getElementById("chat-thread-select");
    select.innerHTML = data.threads.length
      ? data.threads.map((t) => `<option value="${t.id}">${escapeHtml(t.title)}</option>`).join("")
      : `<option value="">No chats yet</option>`;

    const ids = data.threads.map((t) => t.id);
    if (!ids.includes(window.APP_STATE.activeThreadId)) {
      window.APP_STATE.activeThreadId = ids.length ? ids[0] : null;
    }

    if (window.APP_STATE.activeThreadId) {
      select.value = window.APP_STATE.activeThreadId;
      await loadThreadMessages(window.APP_STATE.activeThreadId);
    } else {
      CHAT.messages = [];
      chatBox().innerHTML = "<p class='chat-empty'>Click <b>New Enquiry Chat</b> or fill the intake form to start an itinerary with the AI.</p>";
      document.getElementById("chat-proposal-bar").style.display = "none";
      document.getElementById("chat-linked-badge").textContent = "Standalone Enquiry";
      document.getElementById("chat-intake-card").style.display = "block";
    }
  } catch (err) {
    showToast(err.message, true);
  }
}

const PROPOSAL_LABELS = {
  pending: "Draft ready - not saved yet",
  accepted: "Saved to itinerary",
  rejected: "Rejected",
  superseded: "Earlier draft",
};

// Small, safe Markdown renderer for AI replies: text is escaped first, then
// "## headings", "- bullets", "1. numbered" lines and **bold** are formatted.
function renderMarkdown(text) {
  const inline = (s) => escapeHtml(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  const out = [];
  let list = null; // "ul" | "ol" | null
  const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const raw of String(text || "").split(/\r?\n/)) {
    const line = raw.trim();
    let m;
    if (!line) { closeList(); continue; }
    if ((m = line.match(/^#{1,6}\s+(.*)$/))) {
      closeList();
      out.push(`<h4>${inline(m[1].replace(/\*\*/g, ""))}</h4>`);
    } else if ((m = line.match(/^[-*•]\s+(.*)$/))) {
      if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; }
      out.push(`<li>${inline(m[1])}</li>`);
    } else if ((m = line.match(/^\d+[.)]\s+(.*)$/))) {
      if (list !== "ol") { closeList(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${inline(m[1])}</li>`);
    } else {
      closeList();
      out.push(`<p>${inline(line)}</p>`);
    }
  }
  closeList();
  return out.join("");
}

function renderMessage(m, isLastAssistant) {
  const actions = [
    `<button class="msg-action" data-action="copy" title="Copy">${icon("copy", 14)}</button>`,
  ];
  if (m.role === "user") {
    actions.push(`<button class="msg-action" data-action="edit" title="Edit and resend">${icon("edit", 14)}</button>`);
  }
  if (m.role === "assistant" && isLastAssistant) {
    actions.push(`<button class="msg-action" data-action="regenerate" title="Regenerate reply">${icon("refresh", 14)}</button>`);
  }
  actions.push(`<button class="msg-action danger" data-action="delete" title="Delete message">${icon("trash", 14)}</button>`);

  const label = PROPOSAL_LABELS[m.proposal_status] || m.proposal_status;
  const status = m.proposal_status ? `<span class="msg-status ${m.proposal_status}">${escapeHtml(label)}</span>` : "";
  const body = m.role === "assistant" ? `<div class="chat-msg assistant md">${renderMarkdown(m.content)}</div>` : `<div class="chat-msg ${m.role}">${escapeHtml(m.content)}</div>`;
  return `
    <div class="chat-row ${m.role}" data-id="${m.id}">
      ${body}
      <div class="chat-actions">${status}${actions.join("")}</div>
    </div>`;
}

async function loadThreadMessages(threadId) {
  if (!threadId) return;
  const thread = await API.get(`/api/chat/threads/${threadId}`);
  window.APP_STATE.activeThreadId = thread.id;
  CHAT.messages = thread.messages;

  const badge = document.getElementById("chat-linked-badge");
  badge.textContent = thread.itinerary_id ? `Linked Itinerary #${thread.itinerary_id}` : "Standalone Enquiry";

  const lastAssistant = [...thread.messages].reverse().find((m) => m.role === "assistant");
  chatBox().innerHTML = thread.messages.length
    ? thread.messages.map((m) => renderMessage(m, lastAssistant && m.id === lastAssistant.id)).join("")
    : `<div class="chat-row assistant"><div class="chat-msg assistant">Fill the enquiry form above and click <b>Start Chat with These Details</b>, or type the customer's enquiry below.</div></div>`;
  chatBox().scrollTop = chatBox().scrollHeight;

  document.getElementById("chat-proposal-bar").style.display = thread.pending_proposal ? "block" : "none";
  document.getElementById("chat-intake-card").style.display = thread.messages.length ? "none" : "block";
}

async function sendChatMessage() {
  const input = document.getElementById("chat-input");
  const msg = input.value.trim();
  if (!msg || CHAT.busy) return;

  setChatBusy(true);
  input.value = "";
  chatBox().insertAdjacentHTML("beforeend", `<div class="chat-row user"><div class="chat-msg user">${escapeHtml(msg)}</div></div>`);
  showThinking();

  try {
    if (!window.APP_STATE.activeThreadId) {
      const thread = await API.post("/api/chat/threads", { title: "New Enquiry Chat" });
      window.APP_STATE.activeThreadId = thread.id;
    }
    await API.post(`/api/chat/threads/${window.APP_STATE.activeThreadId}/messages`, { message: msg });
  } catch (err) {
    input.value = msg; // keep the text so nothing is lost
    showToast(err.message, true);
  } finally {
    setChatBusy(false);
    await loadChatThreads(); // reloads from the server and removes the "Thinking..." bubble
  }
}

// --- Message actions ---------------------------------------------------------

function startEditMessage(row, message) {
  const bubble = row.querySelector(".chat-msg");
  row.classList.add("editing");
  bubble.innerHTML = `
    <textarea class="msg-edit-input">${escapeHtml(message.content)}</textarea>
    <div class="msg-edit-note">Saving replaces the AI replies that came after this message.</div>
    <div class="msg-edit-buttons">
      <button class="btn btn-sm btn-outline" data-edit="cancel">${icon("close", 14)}Cancel</button>
      <button class="btn btn-sm btn-accent" data-edit="save">${icon("send", 14)}Save &amp; resend</button>
    </div>`;
  const area = bubble.querySelector("textarea");
  area.focus();
  area.setSelectionRange(area.value.length, area.value.length);

  bubble.querySelector('[data-edit="cancel"]').addEventListener("click", () => loadThreadMessages(window.APP_STATE.activeThreadId));
  bubble.querySelector('[data-edit="save"]').addEventListener("click", () => saveEditedMessage(message.id, area.value));
  area.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      saveEditedMessage(message.id, area.value);
    }
    if (e.key === "Escape") loadThreadMessages(window.APP_STATE.activeThreadId);
  });
}

async function saveEditedMessage(messageId, text) {
  const value = text.trim();
  if (!value) {
    showToast("Message cannot be empty.", true);
    return;
  }
  setChatBusy(true);
  const row = chatBox().querySelector(`.chat-row[data-id="${messageId}"]`);
  // Show the edited text and drop what follows while the AI answers
  if (row) {
    while (row.nextElementSibling) row.nextElementSibling.remove();
    row.classList.remove("editing");
    row.querySelector(".chat-msg").textContent = value;
  }
  showThinking();
  try {
    await API.put(`/api/chat/threads/${window.APP_STATE.activeThreadId}/messages/${messageId}`, { message: value });
    showToast("Message updated.");
  } catch (err) {
    showToast(err.message, true);
  } finally {
    setChatBusy(false);
    await loadThreadMessages(window.APP_STATE.activeThreadId);
  }
}

async function deleteMessage(message) {
  const extra = message.proposal_status === "pending" ? "\n\nThis message holds the open itinerary proposal; it will be withdrawn." : "";
  if (!confirm(`Delete this message?${extra}`)) return;
  try {
    await API.delete(`/api/chat/threads/${window.APP_STATE.activeThreadId}/messages/${message.id}`);
    showToast("Message deleted.");
  } catch (err) {
    showToast(err.message, true);
  }
  await loadThreadMessages(window.APP_STATE.activeThreadId);
}

async function regenerateReply() {
  setChatBusy(true);
  const rows = chatBox().querySelectorAll(".chat-row.assistant");
  if (rows.length) rows[rows.length - 1].remove();
  showThinking();
  try {
    await API.post(`/api/chat/threads/${window.APP_STATE.activeThreadId}/regenerate`);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    setChatBusy(false);
    await loadThreadMessages(window.APP_STATE.activeThreadId);
  }
}

async function copyMessage(message) {
  try {
    await navigator.clipboard.writeText(message.content);
    showToast("Copied to clipboard.");
  } catch (_) {
    showToast("Could not copy. Select the text and copy it instead.", true);
  }
}

function onMessageAction(e) {
  const btn = e.target.closest(".msg-action");
  if (!btn) return;
  if (CHAT.busy) {
    showToast("Please wait for the AI to finish.", true);
    return;
  }
  const row = btn.closest(".chat-row");
  const message = CHAT.messages.find((m) => m.id === Number(row.dataset.id));
  if (!message) return;

  const action = btn.dataset.action;
  if (action === "copy") copyMessage(message);
  if (action === "edit") startEditMessage(row, message);
  if (action === "delete") deleteMessage(message);
  if (action === "regenerate") regenerateReply();
}

// --- Thread actions ----------------------------------------------------------

async function renameThread() {
  const id = window.APP_STATE.activeThreadId;
  if (!id) return showToast("No chat selected.", true);
  const select = document.getElementById("chat-thread-select");
  const current = select.options[select.selectedIndex]?.text || "";
  const title = prompt("Rename this chat", current);
  if (title === null || !title.trim()) return;
  try {
    await API.patch(`/api/chat/threads/${id}`, { title: title.trim() });
    showToast("Chat renamed.");
    await loadChatThreads();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteThread() {
  const id = window.APP_STATE.activeThreadId;
  if (!id) return showToast("No chat selected.", true);
  if (!confirm("Delete this whole chat and all its messages?\nA saved itinerary created from it is kept.")) return;
  try {
    await API.delete(`/api/chat/threads/${id}`);
    window.APP_STATE.activeThreadId = null;
    document.getElementById("chat-pdf-links").innerHTML = "";
    showToast("Chat deleted.");
    await loadChatThreads();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- PDF -----------------------------------------------------------------------

async function generateChatPdf() {
  const btn = document.getElementById("chat-generate-pdf-btn");
  const label = btn.querySelector(".btn-label");
  const linksBox = document.getElementById("chat-pdf-links");
  if (!window.APP_STATE.activeThreadId) {
    showToast("Start an enquiry chat and get an itinerary first.", true);
    return;
  }

  btn.disabled = true;
  label.textContent = "Preparing PDF...";
  linksBox.innerHTML = "";
  try {
    let thread = await API.get(`/api/chat/threads/${window.APP_STATE.activeThreadId}`);
    if (thread.pending_proposal) {
      // A PDF needs saved itinerary data, so save the latest AI proposal first.
      const accepted = await API.post(`/api/chat/threads/${thread.id}/accept-proposal`);
      thread = { itinerary_id: accepted.itinerary.id };
      await loadChatThreads();
    }
    if (!thread.itinerary_id) {
      showToast("Ask the chatbot for an itinerary first, then generate the PDF.", true);
      return;
    }

    const res = await API.post(`/api/itineraries/${thread.itinerary_id}/pdf`, {});
    linksBox.innerHTML = `
      <a class="btn btn-outline btn-sm" href="${res.preview_url}" target="_blank">${icon("eye", 14)}Preview PDF</a>
      <a class="btn btn-accent btn-sm" href="${res.download_url}">${icon("download", 14)}Download (${escapeHtml(res.filename)})</a>
    `;
    showToast("PDF generated!");
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
    label.textContent = "Generate Itinerary PDF";
  }
}

async function openItineraryInChatbot(itineraryId) {
  try {
    const thread = await API.post("/api/chat/threads", { itinerary_id: itineraryId });
    window.APP_STATE.activeThreadId = thread.id;
    switchView("chatbot");
  } catch (err) {
    showToast(err.message, true);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("chat-thread-select").addEventListener("change", (e) => {
    if (e.target.value) loadThreadMessages(Number(e.target.value));
  });

  document.getElementById("chat-new-thread-btn").addEventListener("click", async () => {
    try {
      const thread = await API.post("/api/chat/threads", { title: "New Enquiry Chat" });
      window.APP_STATE.activeThreadId = thread.id;
      document.getElementById("chat-pdf-links").innerHTML = "";
      await loadChatThreads();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("chat-rename-thread-btn").addEventListener("click", renameThread);
  document.getElementById("chat-delete-thread-btn").addEventListener("click", deleteThread);
  chatBox().addEventListener("click", onMessageAction);

  document.getElementById("intake-submit-btn").addEventListener("click", async () => {
    const fields = {
      "Start city": document.getElementById("intake-start-city").value.trim(),
      "Start date": document.getElementById("intake-start-date").value.trim(),
      "No. of nights": document.getElementById("intake-nights").value.trim(),
      "Countries": document.getElementById("intake-countries").value.trim(),
      "Must include places": document.getElementById("intake-must-include").value.trim(),
      "Max driving hours/day": document.getElementById("intake-max-drive").value.trim(),
      "End city": document.getElementById("intake-end-city").value.trim(),
      "Additional requirements": document.getElementById("intake-extras").value.trim(),
    };
    const lines = Object.entries(fields).filter(([, v]) => v).map(([k, v]) => `${k}: ${v}`);
    if (!lines.length) { showToast("Please fill at least one field", true); return; }
    const msg = "New enquiry intake:\n" + lines.join("\n") +
      "\n\nPlease give me the full itinerary with all details and your suggestions.";
    try {
      // Each filled form is a new enquiry, so it gets its own chat (unless the open chat is still empty).
      const reuse = CHAT.messages.length === 0 && window.APP_STATE.activeThreadId;
      const nights = fields["No. of nights"] ? ` - ${fields["No. of nights"]} nights` : "";
      const title = `${fields["Countries"] || fields["Must include places"] || "New enquiry"}${nights}`;
      if (reuse) {
        await API.patch(`/api/chat/threads/${window.APP_STATE.activeThreadId}`, { title });
      } else {
        const thread = await API.post("/api/chat/threads", { title });
        window.APP_STATE.activeThreadId = thread.id;
        CHAT.messages = [];
        chatBox().innerHTML = "";
        document.getElementById("chat-pdf-links").innerHTML = "";
      }
      document.getElementById("chat-intake-card").style.display = "none";
      document.getElementById("chat-input").value = msg;
      sendChatMessage();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("chat-send-btn").addEventListener("click", sendChatMessage);

  document.getElementById("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendChatMessage();
    }
  });

  document.getElementById("chat-generate-pdf-btn").addEventListener("click", generateChatPdf);

  document.getElementById("chat-accept-btn").addEventListener("click", async () => {
    try {
      const res = await API.post(`/api/chat/threads/${window.APP_STATE.activeThreadId}/accept-proposal`);
      showToast("Proposal accepted and saved as new itinerary version!");
      openItineraryInEditor(res.itinerary.id);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("chat-reject-btn").addEventListener("click", async () => {
    try {
      await API.post(`/api/chat/threads/${window.APP_STATE.activeThreadId}/reject-proposal`);
      showToast("Proposal rejected.");
      await loadThreadMessages(window.APP_STATE.activeThreadId);
    } catch (err) {
      showToast(err.message, true);
    }
  });
});
