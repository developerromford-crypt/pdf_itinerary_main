let CURRENT_ITINERARY = null;
let EDITOR_DIRTY = false; // unsaved changes to text or pictures
let TRIP_PICTURES = {}; // pictures that belong to the whole trip; day pictures travel with their day card

// Every place a picture is printed in the PDF. A slot missing from the plan is chosen automatically.
const TRIP_SLOTS = [["cover", "Cover"], ["hero", "Tour highlights page"], ["spot1", "Photography page 1"], ["spot2", "Photography page 2"], ["package", "Inclusions page"]];
const DAY_SLOTS = [["banner", "Day banner"], ["left", "Bottom picture, left"], ["right", "Bottom picture, right"]];
const CAPTIONED = /^spot\d$/; // the only pictures with a printed caption

let PICTURES_LOADING = false;

function emptyText(entry) {
  if (entry === null) return "No picture";
  return PICTURES_LOADING ? "Finding the current picture..." : "No picture found. Click Replace to choose one";
}

function hasPictures(plan) {
  return Object.values(plan || {}).some(Boolean);
}

function closeEditor() {
  CURRENT_ITINERARY = null;
  EDITOR_DIRTY = false;
}

async function openLatestPdfItinerary() {
  try {
    const { pdf } = await API.get("/api/pdf/latest");
    if (pdf && !CURRENT_ITINERARY) await openItineraryInEditor(pdf.itinerary_id);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function openItineraryInEditor(itineraryId, versionNum = null) {
  if (EDITOR_DIRTY && !confirm("You have unsaved changes in the editor. Discard them?")) {
    switchView("editor");
    return;
  }
  try {
    const url = versionNum
      ? `/api/itineraries/${itineraryId}?version=${versionNum}`
      : `/api/itineraries/${itineraryId}`;
    const data = await API.get(url);
    CURRENT_ITINERARY = data;
    window.APP_STATE.activeItineraryId = data.id;
    switchView("editor");
    renderEditor();
    fillCurrentPictures(); // not awaited: the text can be edited while pictures are found
    await showCurrentPdf();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderEditor() {
  if (!CURRENT_ITINERARY) return;
  PICTURES_LOADING = false;
  document.getElementById("editor-empty").style.display = "none";
  document.getElementById("editor-workspace").style.display = "block";

  const it = CURRENT_ITINERARY;
  const ver = it.active_version;

  document.getElementById("ed-header-title").textContent = it.title;
  document.getElementById("ed-status-badge").textContent = it.status;
  document.getElementById("ed-region-badge").textContent = it.region;

  const verSelect = document.getElementById("ed-version-select");
  verSelect.innerHTML = it.versions_summary
    .map((v) => `<option value="${v.version_number}" ${v.version_number === ver.version_number ? "selected" : ""}>v${v.version_number} – ${escapeHtml(v.change_summary)}${v.is_approved ? " (Approved)" : ""}</option>`)
    .join("");

  const warnings = ver.validation_warnings || [];
  document.getElementById("ed-warnings-box").innerHTML = warnings.length
    ? warnings.map((w) => `<div class="badge badge-warning" style="display:block; margin-bottom:4px; border-radius:6px; padding:6px 10px;">[${escapeHtml(w.code)}] ${escapeHtml(w.message)}</div>`).join("")
    : `<span class="badge badge-success">Validation Passed – No Consistency Warnings</span>`;

  document.getElementById("ed-title").value = it.title || "";
  document.getElementById("ed-country").value = it.destination_country || "";
  document.getElementById("ed-cities").value = it.destination_cities || "";
  document.getElementById("ed-days-count").value = it.num_days || 1;
  document.getElementById("ed-nights-count").value = it.num_nights || 0;
  document.getElementById("ed-inclusions").value = (ver.inclusions || []).join("\n");
  document.getElementById("ed-exclusions").value = (ver.exclusions || []).join("\n");
  document.getElementById("ed-important-info").value = ver.important_info || "";
  document.getElementById("ed-internal-notes").value = ver.internal_notes || "";

  const plan = ver.photo_plan || {};
  TRIP_PICTURES = {};
  TRIP_SLOTS.forEach(([key]) => { if (key in plan) TRIP_PICTURES[key] = plan[key]; });
  renderTripPictures();
  renderDaysEditor((ver.days || []).map((d) => {
    const photos = {};
    DAY_SLOTS.forEach(([part]) => {
      const key = `day${d.day_number}.${part}`;
      if (key in plan) photos[part] = plan[key];
    });
    return { ...d, photos };
  }));
  EDITOR_DIRTY = false;
}

// Fetch a picture for every empty slot, so staff always see what they are replacing.
async function fillCurrentPictures() {
  const itinerary = CURRENT_ITINERARY;
  const plan = itinerary.active_version.photo_plan || {};
  const cards = [...document.querySelectorAll("#ed-days-container .day-card")];
  // by original day number: the day may be moved while we wait
  const days = cards.map((card) => [card.dayData.day_number, card.dayData.photos]);
  const trip = TRIP_PICTURES;
  const missing = TRIP_SLOTS.some(([key]) => !(key in plan)) ||
    days.some(([n]) => DAY_SLOTS.some(([part]) => !(`day${n}.${part}` in plan)));
  if (!missing) return;
  PICTURES_LOADING = true;
  redrawPictures();
  try {
    const url = `/api/itineraries/${itinerary.id}/photos/auto?version_number=${itinerary.active_version.version_number}`;
    const found = (await API.post(url, {})).photo_plan;
    if (CURRENT_ITINERARY !== itinerary) return;
    // never overwrite a picture changed while we were waiting
    TRIP_SLOTS.forEach(([key]) => { if (!(key in trip) && key in found) trip[key] = found[key]; });
    days.forEach(([n, photos]) => DAY_SLOTS.forEach(([part]) => {
      const key = `day${n}.${part}`;
      if (!(part in photos) && key in found) photos[part] = found[key];
    }));
    itinerary.active_version.photo_plan = found;
  } catch (err) {
    showToast(err.message, true);
  } finally {
    if (CURRENT_ITINERARY === itinerary) {
      PICTURES_LOADING = false;
      redrawPictures();
    }
  }
}

// Only the newest PDF of the open itinerary; older ones are under "PDFs" in the Itinerary Library.
async function showCurrentPdf() {
  const box = document.getElementById("ed-current-pdf");
  const id = CURRENT_ITINERARY.id;
  box.style.display = "none";
  box.innerHTML = "";
  try {
    const pdf = (await API.get(`/api/itineraries/${id}/pdfs`)).items[0];
    if (!pdf || CURRENT_ITINERARY?.id !== id) return;
    box.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
        <div><h3 style="margin:0;">Current PDF</h3><small>${escapeHtml(pdf.filename)}</small></div>
        <div style="display:flex; gap:8px;">
          <a class="btn btn-outline btn-sm" href="${pdf.preview_url}" target="_blank">Open in new tab</a>
          <a class="btn btn-accent btn-sm" href="${pdf.download_url}">Download</a>
        </div>
      </div>
      <iframe class="pdf-frame" src="${pdf.preview_url}" title="Current itinerary PDF"></iframe>`;
    box.style.display = "block";
  } catch (err) {
    showToast(err.message, true);
  }
}

// ---- pictures ----
function slotHtml(key, label, entry) {
  const picture = entry
    ? `<img src="/api/pdf/photos/${entry.photo_id}/thumb" alt="${escapeHtml(entry.caption || label)}" />`
    : `<div class="pic-empty">${emptyText(entry)}</div>`;
  return `
    <div class="pic-slot" data-slot="${key}">
      <b>${label}</b>
      ${picture}
      ${entry && CAPTIONED.test(key) ? `<input class="pic-caption" value="${escapeHtml(entry.caption || "")}" placeholder="Caption" title="Caption printed under the picture" />` : ""}
      <div class="pic-buttons">
        <button type="button" class="btn btn-outline btn-sm" data-pic="replace">Replace</button>
        ${entry ? `<button type="button" class="btn btn-outline btn-sm" data-pic="remove">Remove</button>` : ""}
      </div>
    </div>`;
}

function renderTripPictures() {
  document.getElementById("ed-trip-pictures").innerHTML =
    TRIP_SLOTS.map(([key, label]) => slotHtml(key, label, TRIP_PICTURES[key])).join("");
}

function dayPicturesHtml(photos, number) {
  return DAY_SLOTS.map(([part, label]) => slotHtml(`day${number}.${part}`, label, photos[part])).join("");
}

// The whole plan as the server stores it: {"cover": {...}, "day1.banner": {...}, ...}
function collectPhotoPlan() {
  const plan = { ...TRIP_PICTURES };
  document.querySelectorAll("#ed-days-container .day-card").forEach((card, idx) => {
    Object.entries(card.dayData.photos || {}).forEach(([part, entry]) => { plan[`day${idx + 1}.${part}`] = entry; });
  });
  return plan;
}

// Where a slot's picture is kept: the trip object, or the day card it sits in.
function slotStore(el) {
  const key = el.dataset.slot;
  const card = el.closest(".day-card");
  return card ? [card.dayData.photos, key.split(".")[1]] : [TRIP_PICTURES, key];
}

function setSlot(el, entry) {
  const [store, key] = slotStore(el);
  store[key] = entry;
}

function redrawPictures() {
  renderTripPictures();
  document.querySelectorAll("#ed-days-container .day-card").forEach((card, idx) => {
    card.querySelector(".pic-grid").innerHTML = dayPicturesHtml(card.dayData.photos, idx + 1);
  });
}

function slotName(el) {
  const card = el.closest(".day-card");
  const label = el.querySelector("b").textContent;
  return card ? `Day ${Number(card.dataset.dayIdx) + 1} · ${label}` : label;
}

// A failure here must not stop the replacement itself.
async function keepPicture(photoId, name) {
  try {
    const kept = await API.post(`/api/itineraries/${CURRENT_ITINERARY.id}/photos/${photoId}/keep`, { name });
    if (kept.saved) showToast(`Picture saved in the Image Database under ${kept.country}.`);
  } catch (err) {
    showToast(`Replaced, but not saved in the Image Database: ${err.message}`, true);
  }
}

/**
 * The replace window: the current picture beside the new one, with the pictures to choose from below.
 * Resolves {photo_id, caption, everywhere} or null (cancelled).
 */
function askReplacement({ name, old, others }) {
  const base = `/api/itineraries/${CURRENT_ITINERARY.id}/photos`;
  return new Promise((resolve) => {
    let next = null; // {preview, caption, request}
    const current = old
      ? `<img src="/api/pdf/photos/${old.photo_id}/thumb" alt="Current picture" />`
      : `<div class="pic-empty">${emptyText(old)}</div>`;
    const el = modalShell(`
      <h3 style="margin:0;">Replace picture: ${escapeHtml(name)}</h3>
      <div class="rep-compare">
        <div class="rep-box"><b>Current picture</b>${current}</div>
        <div class="rep-arrow" aria-hidden="true">➜</div>
        <div class="rep-box rep-new"><b>New picture</b><div data-preview></div></div>
        <div class="rep-own">
          <label>Upload from this computer</label>
          <input type="file" accept="image/*" data-file />
          <label>Or paste a picture link</label>
          <div class="rep-link"><input data-url placeholder="https://..." /><button type="button" class="btn btn-outline btn-sm" data-rep="link">Use link</button></div>
          <label>Place name (optional, to search this picture later)</label>
          <input data-name placeholder="e.g. Chapel Bridge, Lucerne" maxlength="160" />
        </div>
      </div>
      ${others.length ? `<label class="rep-everywhere"><input type="checkbox" data-everywhere checked />
        <span>The current picture is also used in: ${escapeHtml(others.map(slotName).join(", "))}. Replace it there too.</span></label>` : ""}
      <div class="pick-hint">Or click a picture from the Image Database:</div>
      <div class="pick-chips" data-chips></div>
      <div class="pick-browser" data-browser></div>
      <div class="pick-foot">
        <button type="button" class="btn btn-outline" data-rep="cancel">Cancel</button>
        <button type="button" class="btn btn-accent" data-rep="apply">Replace picture</button>
      </div>`, true);
    el.querySelector(".modal").classList.add("rep-modal");

    let chosenId = null;
    const nameInput = el.querySelector("[data-name]");
    // a picture from the Image Database already has its name
    const syncName = () => (nameInput.disabled = !!next && !next.own);
    const show = (choice, id = null) => {
      next = choice;
      chosenId = id;
      el.querySelector("[data-preview]").innerHTML = next
        ? `<img src="${next.preview}" alt="New picture" />`
        : `<div class="pic-empty">Not chosen yet</div>`;
      el.querySelector('[data-rep="apply"]').disabled = !next;
      syncName();
      browser.marks();
    };
    const browser = createImageBrowser(el.querySelector("[data-browser]"), {
      mode: "pick",
      selection: {
        order: (id) => (id === chosenId ? 1 : 0),
        toggle: (meta) => show({
          preview: meta.thumb_url,
          caption: meta.place || meta.country,
          request: () => API.post(base, { image_id: meta.id }),
        }, meta.id),
      },
    });
    show(null);
    browser.load().then(() => showTripCountries(el, browser, CURRENT_ITINERARY.destination_country));

    const done = (value) => { el.remove(); resolve(value); };
    const busy = (on) => el.querySelectorAll("button, input").forEach((x) => (x.disabled = on));
    const run = async (work) => {
      busy(true);
      try {
        await work();
      } catch (err) {
        showToast(err.message, true);
      }
      busy(false);
      el.querySelector('[data-rep="apply"]').disabled = !next;
      syncName();
    };
    // An upload or a link is saved at once so it can be previewed; it is used only after "Replace picture".
    const preview = (saved) => show({
      preview: `/api/pdf/photos/${saved.photo_id}/thumb`,
      caption: "",
      own: true, // uploaded or linked: also filed in the Image Database
      request: async () => saved,
    });
    el.querySelector("[data-file]").addEventListener("change", (e) => {
      const file = e.target.files[0];
      if (!file) return;
      run(async () => {
        const form = new FormData();
        const small = await shrinkForUpload(file);
        form.append("file", small, small.name);
        const res = await fetch(`${base}/upload`, { method: "POST", body: form });
        if (!res.ok) throw new Error(await imgErrorText(res));
        preview(await res.json());
      });
    });
    el.addEventListener("click", (e) => {
      const action = e.target.closest("[data-rep]")?.dataset.rep;
      if (action === "cancel") return done(null);
      if (action === "link") {
        const url = el.querySelector("[data-url]").value.trim();
        if (!url) return showToast("Paste a link first.", true);
        return run(async () => preview(await API.post(base, { url })));
      }
      if (action === "apply" && next) {
        const everywhere = !!el.querySelector("[data-everywhere]")?.checked;
        return run(async () => {
          const { photo_id } = await next.request();
          let caption = next.caption;
          if (next.own) {
            caption = nameInput.value.trim();
            if (await askYesNo("Save this picture in the Image Database?")) await keepPicture(photo_id, caption);
          }
          done({ photo_id, caption, everywhere });
        });
      }
    });
  });
}

async function onPictureClick(e) {
  const btn = e.target.closest("[data-pic]");
  if (!btn) return;
  const el = btn.closest(".pic-slot");
  const [store, key] = slotStore(el);
  const old = store[key];
  if (btn.dataset.pic === "remove") {
    setSlot(el, null);
  } else {
    const others = old
      ? [...document.querySelectorAll("#editor-workspace .pic-slot")].filter((other) => {
          const [s, k] = slotStore(other);
          return other !== el && s[k]?.photo_id === old.photo_id;
        })
      : [];
    const picked = await askReplacement({ name: slotName(el), old, others });
    if (!picked) return;
    // "Coming next: ..." and "Journey memories: ..." keep their wording in front of the new place name
    const prefix = (entry) => (entry?.caption || "").match(/^(Coming next|Journey memories): /)?.[0] || "";
    const entryFor = (previous) => ({
      photo_id: picked.photo_id,
      // without a new name keep only a caption staff can see; a hidden one would misname the new picture
      caption: picked.caption ? prefix(previous) + picked.caption : CAPTIONED.test(key) ? previous?.caption || "" : "",
      credit: "",
    });
    setSlot(el, entryFor(old));
    if (picked.everywhere) {
      others.forEach((other) => {
        const [s, k] = slotStore(other);
        s[k] = entryFor(s[k]);
      });
    }
  }
  EDITOR_DIRTY = true;
  redrawPictures();
}

function renderDaysEditor(days) {
  const container = document.getElementById("ed-days-container");
  container.innerHTML = days.map((d, idx) => `
    <div class="day-card" data-day-idx="${idx}">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:10px;">
        <strong>Day ${idx + 1}</strong>
        <div style="display:flex; gap:6px; flex-wrap:wrap;">
          <button type="button" class="btn btn-outline btn-sm" onclick="moveDay(${idx}, -1)">↑</button>
          <button type="button" class="btn btn-outline btn-sm" onclick="moveDay(${idx}, 1)">↓</button>
          <button type="button" class="btn btn-accent btn-sm" onclick="aiRegenerateDay(${idx + 1})">AI Regenerate Day</button>
          <button type="button" class="btn btn-danger btn-sm" onclick="removeDay(${idx})">Remove</button>
        </div>
      </div>
      <div class="grid-3">
        <div><label>Day Title</label><input class="d-title" value="${escapeHtml(d.title)}" /></div>
        <div><label>Route Summary</label><input class="d-route" value="${escapeHtml(d.route_summary || "")}" /></div>
        <div><label>Driving Hours</label><input class="d-drive" type="number" step="0.5" value="${d.driving_hours ?? ""}" /></div>
        <div><label>Hotel Name</label><input class="d-hotel" value="${escapeHtml(d.hotel_name || "To be confirmed.")}" /></div>
        <div><label>Meals</label><input class="d-meals" value="${escapeHtml(d.meals || "")}" /></div>
        <div><label>Transport Mode</label><input class="d-transport" value="${escapeHtml(d.transport_mode || "")}" /></div>
      </div>
      <div style="margin-top:8px;">
        <label>Day Summary</label>
        <textarea class="d-summary">${escapeHtml(d.summary || "")}</textarea>
      </div>
      <div style="margin-top:8px;">
        <label>Activities (one per line: Time | Title | Description)</label>
        <textarea class="d-activities">${(d.activities || []).map((a) => `${a.time_of_day || "Morning"} | ${a.title} | ${a.description || ""}`).join("\n")}</textarea>
      </div>
      <label style="margin-top:8px;">PDF pictures for this day</label>
      <div class="pic-grid">${dayPicturesHtml(d.photos || {}, idx + 1)}</div>
    </div>
  `).join("");
  // Each card keeps its day's other fields (cities, date...) and pictures, so they move with it
  container.querySelectorAll(".day-card").forEach((card, idx) => {
    card.dayData = { ...days[idx], photos: { ...(days[idx].photos || {}) } };
  });
}

function collectEditorPayload({ forRender = false } = {}) {
  const ver = CURRENT_ITINERARY.active_version;
  const dayCards = Array.from(document.querySelectorAll("#ed-days-container .day-card"));
  const days = dayCards.map((card, idx) => {
    const actLines = card.querySelector(".d-activities").value.split("\n").map((l) => l.trim()).filter(Boolean);
    const activities = actLines.map((line, aIdx) => {
      const parts = line.split("|").map((p) => p.trim());
      const title = parts[1] || parts[0] || "Sightseeing";
      const before = (card.dayData.activities || []).find((a) => a.title === title);
      return {
        sort_order: aIdx + 1,
        time_of_day: parts[0] || "Morning",
        title,
        description: parts.slice(2).join(" | "),
        location: before?.location ?? null,
        booking_status: before?.booking_status || "To be confirmed.",
      };
    });
    const driveVal = card.querySelector(".d-drive").value;
    const { photos, ...kept } = card.dayData;
    return {
      ...kept,
      ...(forRender ? { photos } : {}),
      day_number: idx + 1,
      title: card.querySelector(".d-title").value,
      route_summary: card.querySelector(".d-route").value,
      driving_hours: driveVal !== "" ? Number(driveVal) : null,
      hotel_name: card.querySelector(".d-hotel").value || "To be confirmed.",
      meals: card.querySelector(".d-meals").value,
      transport_mode: card.querySelector(".d-transport").value,
      summary: card.querySelector(".d-summary").value,
      activities,
    };
  });

  return {
    change_summary: document.getElementById("ed-change-summary").value || "Manual edit",
    created_by: "staff",
    title: document.getElementById("ed-title").value,
    destination_country: document.getElementById("ed-country").value,
    destination_cities: document.getElementById("ed-cities").value,
    num_days: Number(document.getElementById("ed-days-count").value || days.length),
    num_nights: Number(document.getElementById("ed-nights-count").value || Math.max(0, days.length - 1)),
    inclusions: document.getElementById("ed-inclusions").value.split("\n").map((s) => s.trim()).filter(Boolean),
    exclusions: document.getElementById("ed-exclusions").value.split("\n").map((s) => s.trim()).filter(Boolean),
    important_info: document.getElementById("ed-important-info").value,
    internal_notes: document.getElementById("ed-internal-notes").value,
    days,
    accommodations: ver.accommodations || [],
    transportations: ver.transportations || [],
    photo_plan: collectPhotoPlan(),
  };
}

function moveDay(idx, delta) {
  const payload = collectEditorPayload({ forRender: true });
  const target = idx + delta;
  if (target < 0 || target >= payload.days.length) return;
  const [moved] = payload.days.splice(idx, 1);
  payload.days.splice(target, 0, moved);
  renderDaysEditor(payload.days);
  EDITOR_DIRTY = true;
}

function removeDay(idx) {
  const payload = collectEditorPayload({ forRender: true });
  payload.days.splice(idx, 1);
  renderDaysEditor(payload.days);
  EDITOR_DIRTY = true;
}

async function aiRegenerateDay(dayNumber) {
  const instructions = prompt(`Instructions for regenerating Day ${dayNumber}:`);
  if (!instructions) return;
  try {
    const updated = await API.post(`/api/itineraries/${CURRENT_ITINERARY.id}/regenerate-day`, {
      day_number: dayNumber,
      instructions,
    });
    CURRENT_ITINERARY = updated;
    renderEditor();
    fillCurrentPictures();
    showToast(`Day ${dayNumber} regenerated as a new version!`);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function saveEditorVersion() {
  CURRENT_ITINERARY = await API.post(`/api/itineraries/${CURRENT_ITINERARY.id}/versions`, collectEditorPayload());
  renderEditor();
}

document.addEventListener("DOMContentLoaded", () => {
  const workspace = document.getElementById("editor-workspace");
  workspace.addEventListener("click", onPictureClick);
  workspace.addEventListener("input", (e) => {
    if (e.target.matches("#ed-version-select, #ed-pdf-template, #ed-change-summary")) return;
    if (e.target.matches(".pic-caption")) {
      const [store, key] = slotStore(e.target.closest(".pic-slot"));
      store[key] = { ...store[key], caption: e.target.value };
    }
    EDITOR_DIRTY = true;
  });

  document.getElementById("ed-version-select").addEventListener("change", (e) => {
    if (!CURRENT_ITINERARY) return;
    const wanted = Number(e.target.value);
    e.target.value = CURRENT_ITINERARY.active_version.version_number; // stays if unsaved changes are kept
    openItineraryInEditor(CURRENT_ITINERARY.id, wanted);
  });

  document.getElementById("ed-add-day-btn").addEventListener("click", () => {
    if (!CURRENT_ITINERARY) return;
    const payload = collectEditorPayload({ forRender: true });
    EDITOR_DIRTY = true;
    payload.days.push({
      day_number: payload.days.length + 1,
      title: `Day ${payload.days.length + 1}`,
      hotel_name: "To be confirmed.",
      meals: "Breakfast",
      summary: "",
      activities: [],
    });
    renderDaysEditor(payload.days);
  });

  document.getElementById("ed-save-version-btn").addEventListener("click", async () => {
    if (!CURRENT_ITINERARY) return;
    try {
      await saveEditorVersion();
      fillCurrentPictures(); // e.g. a day just added
      showToast(`Saved as version v${CURRENT_ITINERARY.current_version_number}!`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("ed-approve-btn").addEventListener("click", async () => {
    if (!CURRENT_ITINERARY) return;
    try {
      const updated = await API.post(`/api/itineraries/${CURRENT_ITINERARY.id}/approve`);
      CURRENT_ITINERARY = updated;
      renderEditor();
      showToast("Itinerary approved for PDF generation!");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("ed-open-chat-btn").addEventListener("click", () => {
    if (CURRENT_ITINERARY) openItineraryInChatbot(CURRENT_ITINERARY.id);
  });

  // Saves what is on screen, makes the PDF and shows it.
  async function makePdf(button, photos) {
    const label = button.textContent;
    const tpl = document.getElementById("ed-pdf-template").value || null;
    const buttons = [document.getElementById("ed-generate-pdf-btn"), document.getElementById("ed-regenerate-pdf-btn")];
    buttons.forEach((b) => (b.disabled = true));
    button.textContent = "Creating PDF...";
    try {
      if (EDITOR_DIRTY) await saveEditorVersion(); // the PDF prints what is on screen
      const id = CURRENT_ITINERARY.id;
      await API.post(`/api/itineraries/${id}/pdf`, {
        version_number: CURRENT_ITINERARY.active_version.version_number,
        template_override: tpl,
        ...photos,
      });
      await openItineraryInEditor(id, CURRENT_ITINERARY.active_version.version_number);
      showToast("PDF generated!");
      document.getElementById("ed-current-pdf").scrollIntoView({ behavior: "smooth" });
      await offerToSavePictures(id, CURRENT_ITINERARY.active_version.version_number);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      buttons.forEach((b) => (b.disabled = false));
      button.textContent = label;
    }
  }

  document.getElementById("ed-generate-pdf-btn").addEventListener("click", async (e) => {
    if (!CURRENT_ITINERARY) return;
    const button = e.currentTarget;
    const choice = await askPhotoSource({
      destination: CURRENT_ITINERARY.destination_country || "",
      days: CURRENT_ITINERARY.num_days || 0,
      canKeep: hasPictures(collectPhotoPlan()),
    });
    if (choice) await makePdf(button, photoChoiceBody(choice));
  });

  // At the end of the page: straight to a new PDF with the text and pictures as edited
  document.getElementById("ed-regenerate-pdf-btn").addEventListener("click", (e) => {
    if (CURRENT_ITINERARY) makePdf(e.currentTarget, { photo_mode: "saved" });
  });
});
