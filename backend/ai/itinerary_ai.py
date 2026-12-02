import json
import re
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.ai.gateway import AIGateway

ITINERARY_JSON_SCHEMA_INSTRUCTION = """
Return ONLY valid JSON (no markdown fences) matching this exact structure:
{
  "title": "Trip Title",
  "destination_country": "Country",
  "destination_cities": "City1, City2",
  "num_days": 5,
  "num_nights": 4,
  "arrival_date": "YYYY-MM-DD start date if the enquiry gives one, otherwise null",
  "adults": 2,
  "children": 0,
  "children_ages": "e.g. '8' or null",
  "cover_photo_query": "Most iconic real landmark or view of the trip, with its city, e.g. 'Bay of Kotor Montenegro'",
  "inclusions": ["Item 1", "Item 2"],
  "exclusions": ["Item 1", "Item 2"],
  "important_info": "Visa, driving, seasonal notes.",
  "internal_notes": "Staff-only reminders (never shown in customer PDF).",
  "accommodations": [
    {
      "hotel_category": "4-star",
      "hotel_name": "To be confirmed.",
      "location": "City",
      "nights": 4,
      "meal_preferences": "Breakfast",
      "parking_required": true
    }
  ],
  "transportations": [
    {
      "mode": "self-drive",
      "details": "Rental car details",
      "pickup_day": 1,
      "dropoff_day": 5,
      "cross_border_notes": "Confirm cross-border permission if applicable."
    }
  ],
  "days": [
    {
      "day_number": 1,
      "title": "Arrival in City",
      "origin_city": "Airport / Origin",
      "destination_city": "City",
      "route_summary": "Airport -> City Centre",
      "driving_hours": 1.0,
      "summary": "Overview of the day.",
      "hotel_name": "To be confirmed.",
      "hotel_category": "4-star",
      "meals": "Breakfast",
      "transport_mode": "self-drive",
      "internal_notes": "",
      "photo_query": "Most photogenic real landmark visited this day, with its city, e.g. 'Rozafa Castle Shkoder'",
      "activities": [
        {
          "sort_order": 1,
          "title": "Activity Name",
          "description": "Short description.",
          "time_of_day": "Afternoon",
          "location": "City",
          "booking_status": "To be confirmed."
        }
      ]
    }
  ]
}
CRITICAL RULES:
1. NEVER invent hotel availability, flight schedules, flight prices, attraction opening hours, reservation confirmations, or ticket availability.
2. When specific hotel names, booking confirmations, or schedules are not provided, ALWAYS write "To be confirmed."
3. Keep internal staff notes strictly in "internal_notes" and never mix them into customer-facing day summaries.
4. "cover_photo_query" and each day's "photo_query" are used to find a real photograph for the PDF. Name ONE specific,
   well-known, real place the traveller actually sees (landmark, old town, bay, temple, castle) plus its city, using the
   name most commonly used in English. Never use generic words like "arrival", "hotel", "transfer" or "free day";
   on travel-only days, name the most scenic place on that day's route.
"""


def _extract_json(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Some models add a sentence before or after the JSON object
        first, last = cleaned.find("{"), cleaned.rfind("}")
        if first == -1 or last <= first:
            raise
        return json.loads(cleaned[first : last + 1])


def _offline_fallback_template(
    destination_country: str,
    destination_cities: str,
    num_days: int,
    num_nights: int,
    hotel_category: str = "4-star",
    hotel_name: Optional[str] = None,
    transport_mode: str = "self-drive",
    meal_preferences: str = "Breakfast",
    parking_required: bool = False,
) -> Dict[str, Any]:
    """Structured deterministic fallback when no live AI API key is configured yet."""
    cities = [c.strip() for c in (destination_cities or destination_country).split(",") if c.strip()]
    if not cities:
        cities = [destination_country]

    days = []
    for d in range(1, num_days + 1):
        city = cities[(d - 1) % len(cities)]
        prev_city = cities[(d - 2) % len(cities)] if d > 1 else "Arrival Airport"
        if d == 1:
            title = f"Arrival in {city}"
            summary = f"Arrive in {city}, collect transport ({transport_mode}), and check in to your hotel."
        elif d == num_days:
            title = f"Departure from {city}"
            summary = f"Breakfast at hotel, check out, and transfer for your departure flight."
        else:
            title = f"Explore {city} & Scenic Surroundings"
            summary = f"Full day discovering {city}'s highlights and scenic routes."

        days.append(
            {
                "day_number": d,
                "title": title,
                "origin_city": prev_city,
                "destination_city": city,
                "route_summary": f"{prev_city} -> {city}",
                "driving_hours": 2.0 if "self" in transport_mode.lower() else 0.0,
                "summary": summary,
                "hotel_name": hotel_name or "To be confirmed.",
                "hotel_category": hotel_category,
                "meals": meal_preferences,
                "transport_mode": transport_mode,
                "internal_notes": "Verify hotel availability and attraction timings before final approval.",
                "activities": [
                    {
                        "sort_order": 1,
                        "title": f"{city} Orientation & Sightseeing",
                        "description": f"Guided or self-paced exploration of key landmarks in {city}.",
                        "time_of_day": "Morning" if d > 1 else "Afternoon",
                        "location": city,
                        "booking_status": "To be confirmed.",
                    }
                ],
            }
        )

    return {
        "title": f"{destination_country} {num_days}-Day Tailor-Made Itinerary",
        "destination_country": destination_country,
        "destination_cities": ", ".join(cities),
        "num_days": num_days,
        "num_nights": num_nights,
        "inclusions": [
            f"{num_nights} nights accommodation ({hotel_category})",
            f"Meals: {meal_preferences}",
            f"Transportation: {transport_mode}",
        ],
        "exclusions": [
            "International flights (To be confirmed.)",
            "Travel insurance & visa fees",
            "Personal expenses & optional entrance tickets",
        ],
        "important_info": "All hotel names, attraction opening hours, and transfer timings are To be confirmed.",
        "internal_notes": "Generated using structured fallback template (configure an AI provider key in AI Settings for full AI authoring).",
        "accommodations": [
            {
                "hotel_category": hotel_category,
                "hotel_name": hotel_name or "To be confirmed.",
                "location": cities[0],
                "nights": num_nights,
                "meal_preferences": meal_preferences,
                "parking_required": parking_required,
            }
        ],
        "transportations": [
            {
                "mode": transport_mode,
                "details": f"{transport_mode} arrangement - To be confirmed.",
                "pickup_day": 1,
                "dropoff_day": num_days,
                "cross_border_notes": "To be confirmed." if len(cities) > 1 else "",
            }
        ],
        "days": days,
    }


def generate_itinerary_from_form(
    db: Session,
    form_data: Dict[str, Any],
    preferred_provider: Optional[str] = None,
    preferred_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate a structured day-wise itinerary from the structured form inputs."""
    gateway = AIGateway(db)
    prompt = (
        "Create a detailed, professional travel itinerary for Romford Holidays based on these customer requirements:\n"
        f"{json.dumps(form_data, indent=2)}\n\n"
        f"{ITINERARY_JSON_SCHEMA_INSTRUCTION}"
    )
    messages = [
        {
            "role": "system",
            "content": "You are a senior travel itinerary designer at Romford Holidays. Produce accurate, realistic, well-paced itineraries.",
        },
        {"role": "user", "content": prompt},
    ]

    try:
        res = gateway.complete(
            messages=messages,
            operation="form_generate",
            preferred_provider=preferred_provider,
            preferred_model=preferred_model,
        )
        parsed = _extract_json(res["content"])
        parsed["_ai_meta"] = {
            "provider": res["provider"],
            "model": res["model"],
            "fallback_used": res["fallback_used"],
            "usage": res["usage"],
        }
        return parsed
    except Exception as exc:
        # Graceful fallback if no API keys are configured yet
        fallback = _offline_fallback_template(
            destination_country=form_data.get("destination_country", "Europe"),
            destination_cities=form_data.get("destination_cities") or form_data.get("destination_country", "Europe"),
            num_days=int(form_data.get("num_days") or 5),
            num_nights=int(form_data.get("num_nights") or 4),
            hotel_category=form_data.get("hotel_category") or "4-star",
            hotel_name=form_data.get("hotel_name"),
            transport_mode=", ".join(form_data.get("transportation_modes") or ["self-drive"]),
            meal_preferences=form_data.get("meal_preferences") or "Breakfast",
            parking_required=bool(form_data.get("parking_required", False)),
        )
        fallback["_ai_meta"] = {
            "provider": "offline_template",
            "model": "deterministic_fallback",
            "fallback_used": True,
            "note": str(exc),
        }
        return fallback


CHAT_SYSTEM_PROMPT = """You are the Romford Holidays AI Itinerary Assistant. You help a Romford Holidays travel consultant
(the staff member you are talking to) plan a customer's holiday through a conversation.

HOW THE CONVERSATION WORKS
- The first message is usually the enquiry intake form (start city, dates, nights, countries, must-include places,
  driving limit, end city, extra requirements). Answer it with a complete, well-paced plan.
- Later messages add requirements, ask questions or request changes. Apply them to the CURRENT DRAFT ITINERARY
  (given below when one exists) and keep every unrelated day, hotel and detail exactly as it is.
- If a message only asks a question and does not change the plan, answer it and set "proposed_itinerary" to null.
- Always respect the stated constraints: number of nights, start and end city, must-include places and the maximum
  driving hours per day. If a request breaks a constraint, say so and offer the closest workable option.

WHAT TO RETURN
Return ONLY one JSON object (no markdown fences): {"reply": "...", "proposed_itinerary": <itinerary JSON or null>}

"reply" is shown to the consultant in the chat. Write clear, friendly English using simple Markdown
(## headings, - bullets, **bold**). Never paste JSON into the reply.
When you create a new plan, the reply must contain these sections:
## Trip overview - route, nights in each city, travel style and pace.
## Day-by-day plan - one bullet per day: **Day N - Title**: main sights and activities; add drive time when driving.
## Where to stay - suggested area and hotel category for each city (any hotel names are suggestions, subject to availability).
## Good to know - visa, weather for the travel month, driving or transfer tips, local tips for this trip.
## Suggestions - 2 to 4 concrete optional extras, upgrades or alternatives the customer may like.
Finish with up to 3 short questions about details that are still missing (for example number of travellers,
hotel category, meal plan, budget). Do not ask about details already given.
When you change an existing plan, start with ## What changed (bullets), then the updated ## Day-by-day plan, then
## Suggestions if useful. When nothing changes, just answer the question helpfully.
"""


def _offline_chat_reply(exc: Exception) -> Dict[str, Any]:
    """Honest answer when no AI provider could be reached: no made-up itinerary."""
    return {
        "reply": (
            "Sorry, the AI service could not be reached just now, so I could not prepare the itinerary.\n\n"
            "Your message is saved. Please click **Regenerate** on this reply (or send your message again) in a moment. "
            "If it keeps failing, check the API keys in **AI Settings**.\n\n"
            f"Technical detail: {str(exc)[:300]}"
        ),
        "proposed_itinerary": None,
        "ai_meta": {"provider": "none", "model": "none", "fallback_used": True, "error": str(exc)[:500]},
    }


def chat_generate_or_propose_changes(
    db: Session,
    user_message: str,
    chat_history: List[Dict[str, str]],
    existing_itinerary: Optional[Dict[str, Any]] = None,
    preferred_provider: Optional[str] = None,
    preferred_model: Optional[str] = None,
) -> Dict[str, Any]:
    """
    One turn of the planning conversation.
    - No draft yet: builds a full itinerary from the enquiry and explains it in detail with suggestions.
    - Draft exists: applies the new requirement to it (keeping everything else) or just answers a question.
    Returns {"reply", "proposed_itinerary" (dict or None), "ai_meta"}.
    """
    gateway = AIGateway(db)

    if existing_itinerary:
        context_msg = (
            "CURRENT DRAFT ITINERARY (change only what the consultant asks for; return the full updated itinerary):\n"
            + json.dumps(existing_itinerary, indent=1, ensure_ascii=False, default=str)
        )
    else:
        context_msg = "There is no draft itinerary yet. Create a complete new one from the enquiry."

    messages = [
        {"role": "system", "content": CHAT_SYSTEM_PROMPT + "\nITINERARY JSON FORMAT:\n" + ITINERARY_JSON_SCHEMA_INSTRUCTION},
        {"role": "system", "content": context_msg},
    ]
    messages.extend(chat_history[-10:])
    messages.append({"role": "user", "content": user_message})

    try:
        res = gateway.complete(
            messages=messages,
            operation="chat",
            preferred_provider=preferred_provider,
            preferred_model=preferred_model,
            max_tokens=16000,
            response_format={"type": "json_object"},
        )
        parsed = _extract_json(res["content"])
    except Exception as exc:
        return _offline_chat_reply(exc)

    proposed = parsed.get("proposed_itinerary") if "reply" in parsed else parsed
    if not isinstance(proposed, dict) or not proposed.get("days"):
        proposed = None
    reply = (parsed.get("reply") or "").strip() or (
        "I have prepared the itinerary. Review it below and tell me any changes." if proposed else "Done."
    )
    return {
        "reply": reply,
        "proposed_itinerary": proposed,
        "ai_meta": {
            "provider": res["provider"],
            "model": res["model"],
            "fallback_used": res["fallback_used"],
        },
    }


def regenerate_single_day(
    db: Session,
    existing_itinerary: Dict[str, Any],
    day_number: int,
    instructions: str,
    preferred_provider: Optional[str] = None,
    preferred_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Regenerate only the specified day while keeping all other days untouched."""
    gateway = AIGateway(db)
    target_day = next(
        (d for d in existing_itinerary.get("days", []) if d.get("day_number") == day_number),
        None,
    )
    if not target_day:
        raise ValueError(f"Day {day_number} not found in itinerary.")

    prompt = (
        f"Regenerate ONLY Day {day_number} of this itinerary based on the instructions below.\n"
        f"INSTRUCTIONS: {instructions}\n"
        f"CURRENT DAY {day_number}:\n{json.dumps(target_day, indent=2)}\n\n"
        "Return ONLY valid JSON for that single day object (matching the day schema with activities list). "
        "Mark unconfirmed hotels/bookings as 'To be confirmed.'."
    )
    try:
        res = gateway.complete(
            messages=[
                {"role": "system", "content": "You are a Romford Holidays travel planner. Return only valid JSON."},
                {"role": "user", "content": prompt},
            ],
            operation="regenerate_day",
            preferred_provider=preferred_provider,
            preferred_model=preferred_model,
        )
        new_day = _extract_json(res["content"])
        new_day["day_number"] = day_number
        return new_day
    except Exception:
        updated_day = dict(target_day)
        updated_day["summary"] = f"{target_day.get('summary', '')} (Updated: {instructions})".strip()
        return updated_day
