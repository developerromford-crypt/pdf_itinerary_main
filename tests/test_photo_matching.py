"""The online photo search only accepts the sight asked for, or a real view of the city."""
import pytest

from backend.pdf import images


def fits(title, query, place="Kuala Lumpur"):
    subject = [w for w in query.lower().replace("'", "").split() if len(w) >= 4 and w not in place.lower().split()]
    return images._title_matches(title, subject, [place], query)


@pytest.mark.parametrize("title, query", [
    ("Batu, Kuala Lumpur", "Batu Caves Kuala Lumpur"),                       # a district, not the caves
    ("List of roads in Kuala Lumpur", "Highlights Tour Kuala Lumpur"),
    ("Ninoy Aquino International Airport Kuala Lumpur", "Kuala Lumpur"),
    ("Rail transport in Malaysia", "Awana SkyWay Kuala Lumpur"),
    ("Batu Caves–Pulau Sebang Line", "Batu Caves Kuala Lumpur"),
])
def test_wrong_pictures_are_refused(title, query):
    assert not fits(title, query)


@pytest.mark.parametrize("title, query", [
    ("Batu Caves, Kuala Lumpur", "Batu Caves Kuala Lumpur"),
    ("Kuala Lumpur Tower at night", "KL Tower Kuala Lumpur"),
    ("Kuala Lumpur skyline", "Kuala Lumpur"),
])
def test_the_sight_itself_is_accepted(title, query):
    assert fits(title, query)


def test_shorter_and_apostrophe_names_are_accepted():
    assert images._title_matches("Hofburg, Vienna", ["hofburg", "palace"], ["Vienna"])
    assert images._title_matches("St. Stephen's Cathedral, Vienna", ["stephens", "cathedral"], ["Vienna"])
