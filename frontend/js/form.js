document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("itinerary-form");
  const countryInput = document.getElementById("form-country");
  const daysInput = document.getElementById("form-days");
  if (!form || !countryInput) return; // the structured form section is not on this page

  async function checkSimilar() {
    const country = countryInput.value.trim();
    const box = document.getElementById("similar-itineraries-box");
    if (country.length < 3) {
      box.innerHTML = "";
      return;
    }
    try {
      const res = await API.get(`/api/itineraries/similar?country=${encodeURIComponent(country)}&num_days=${daysInput.value || 5}`);
      if (!res.items.length) {
        box.innerHTML = "";
        return;
      }
      box.innerHTML = `
        <div style="background:#f0f4f8; padding:8px 12px; border-radius:6px; font-size:0.85rem;">
          <strong>Similar Past Itineraries:</strong>
          ${res.items.map((i) => `<a href="#" onclick="openItineraryInEditor(${i.id}); return false;" style="margin-left:8px;">${escapeHtml(i.title)} (${i.num_days}D)</a>`).join("")}
          <span style="color:var(--muted); margin-left:6px;">(Verify availability before reusing)</span>
        </div>
      `;
    } catch (_) {}
  }

  countryInput.addEventListener("blur", checkSimilar);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("form-submit-btn");
    btn.disabled = true;
    btn.textContent = "Generating Itinerary...";

    try {
      const fd = new FormData(form);
      const transportModes = Array.from(form.querySelectorAll('input[name="transport_mode"]:checked')).map((c) => c.value);

      const payload = {
        customer_name: fd.get("customer_name"),
        contact_number: fd.get("contact_number") || null,
        email: fd.get("email") || null,
        adults: Number(fd.get("adults") || 2),
        children: Number(fd.get("children") || 0),
        children_ages: fd.get("children_ages") || null,
        destination_country: fd.get("destination_country"),
        destination_cities: fd.get("destination_cities") || null,
        arrival_date: fd.get("arrival_date") || null,
        departure_date: fd.get("departure_date") || null,
        num_days: Number(fd.get("num_days") || 5),
        num_nights: Number(fd.get("num_nights") || 4),
        travel_preferences: fd.get("travel_preferences") || null,
        special_requirements: fd.get("special_requirements") || null,
        transportation_modes: transportModes.length ? transportModes : ["self-drive"],
        transportation_notes: fd.get("transportation_notes") || null,
        hotel_category: fd.get("hotel_category") || "4-star",
        hotel_name: fd.get("hotel_name") || null,
        hotel_location: fd.get("hotel_location") || null,
        meal_preferences: fd.get("meal_preferences") || "Breakfast",
        parking_required: fd.get("parking_required") === "true",
        sightseeing: fd.get("sightseeing") || null,
        activities: fd.get("activities") || null,
      };

      const created = await API.post("/api/itineraries/generate-from-form", payload);
      showToast("Itinerary generated successfully!");
      openItineraryInEditor(created.id);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate Itinerary with AI";
    }
  });
});
