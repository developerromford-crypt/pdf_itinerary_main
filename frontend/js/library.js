async function loadLibrary() {
  const params = new URLSearchParams();
  const q = document.getElementById("lib-q").value.trim();
  const country = document.getElementById("lib-country").value.trim();
  const travelDate = document.getElementById("lib-travel-date").value;
  const days = document.getElementById("lib-days").value;

  if (q) params.set("q", q);
  if (country) params.set("country", country);
  if (travelDate) params.set("travel_date", travelDate);
  if (days) params.set("num_days", days);

  try {
    const data = await API.get(`/api/itineraries?${params.toString()}`);
    const container = document.getElementById("lib-results");
    if (!data.items.length) {
      container.innerHTML = "<p>No matching itineraries found.</p>";
      return;
    }
    container.innerHTML = `
      <table>
        <thead>
          <tr><th>Title</th><th>Destination</th><th>Dates</th><th>Duration</th><th>Status</th><th>Actions</th></tr>
        </thead>
        <tbody>
          ${data.items.map((r) => `
            <tr>
              <td><strong>${escapeHtml(r.title)}</strong><br/><small>v${r.current_version_number}</small></td>
              <td>${escapeHtml(r.destination_country)} <span class="badge">${escapeHtml(r.region)}</span></td>
              <td>${escapeHtml(r.arrival_date || "Flexible")}</td>
              <td>${r.num_days}D / ${r.num_nights}N</td>
              <td><span class="badge">${escapeHtml(r.status)}</span></td>
              <td>
                <button class="btn btn-primary btn-sm" onclick="openItineraryInEditor(${r.id})">Edit / PDF</button>
                <button class="btn btn-outline btn-sm" onclick="openItineraryInChatbot(${r.id})">Chat</button>
                <button class="btn btn-outline btn-sm btn-danger-outline" data-delete-id="${r.id}" data-title="${escapeHtml(r.title)}" title="Delete this itinerary">${icon("trash", 14)}Delete</button>
              </td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;
  } catch (err) {
    showToast(err.message, true);
  }
}

async function deleteItinerary(id, title) {
  const ok = confirm(
    `Delete "${title}" permanently?\n\nAll its versions and saved PDFs are removed and this cannot be undone.\n` +
    "Chats made from it are kept, so you can still make a new PDF from the chat."
  );
  if (!ok) return;
  try {
    await API.delete(`/api/itineraries/${id}`);
    showToast("Itinerary deleted.");
    if (window.APP_STATE.activeItineraryId === id) {
      window.APP_STATE.activeItineraryId = null;
      document.getElementById("editor-workspace").style.display = "none";
      document.getElementById("editor-empty").style.display = "block";
    }
    await loadLibrary();
  } catch (err) {
    showToast(err.message, true);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("lib-search-btn").addEventListener("click", loadLibrary);
  document.getElementById("lib-results").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-delete-id]");
    if (btn) deleteItinerary(Number(btn.dataset.deleteId), btn.dataset.title);
  });
});
