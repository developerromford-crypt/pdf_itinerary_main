from backend.services.validation import validate_itinerary_data


def test_validation_catches_inconsistencies():
    days = [
        {
            "day_number": 1,
            "title": "Explore Zurich",  # Missing arrival keyword
            "origin_city": "Zurich",
            "destination_city": "Lucerne",
            "driving_hours": 7.5,  # Exceeds 5.5h limit
            "activities": [{"title": "Lake Boat Cruise"}],
        },
        {
            "day_number": 2,
            "title": "Mountain Tour",  # Missing departure keyword
            "origin_city": "Bern",  # Discontinuity from Lucerne
            "destination_city": "Geneva",
            "driving_hours": 3.0,
            "activities": [{"title": "Lake Boat Cruise"}],  # Duplicate activity
        },
    ]
    warnings = validate_itinerary_data(
        num_days=3,  # Mismatch with 2 days
        num_nights=1,  # Mismatch with 3 days
        destination_country="Switzerland, France",
        destination_cities="Zurich, Lucerne, Geneva",
        days=days,
        accommodations=[{"hotel_name": "Test Hotel", "nights": 4}],  # Mismatch with 1 night
        transportations=[{"mode": "self-drive", "cross_border_notes": ""}],
    )
    codes = {w["code"] for w in warnings}
    assert "DAYS_NIGHTS_MISMATCH" in codes
    assert "DAY_COUNT_MISMATCH" in codes
    assert "ARRIVAL_DAY_CHECK" in codes
    assert "DEPARTURE_DAY_CHECK" in codes
    assert "EXCESSIVE_DRIVING_DURATION" in codes
    assert "ROUTE_DISCONTINUITY" in codes
    assert "DUPLICATE_ACTIVITY" in codes
    assert "HOTEL_NIGHTS_MISMATCH" in codes
    assert "CROSS_BORDER_RENTAL_CHECK" in codes
