"""The search: words in any order, Russian ones, slips and the wrong keyboard layout; the best hit first."""
import pytest

from gp100mods import finding
from gp100mods.editor import model


def names(query):
    cat = model.catalog()
    effects = list({(e.family, e.index): e for _, members in cat.shelves() for e in members}.values())
    return [h.key.name for h in cat.search(effects, query).hits]


@pytest.mark.parametrize("query, among_first", [
    ("jcm800", "Marshall JCM800"), ("jcm 800", "Marshall JCM800"), ("800 marshall", "Marshall JCM800"), ("маршал", "Marshall JCM800"),
    ("ьфкырфдд", "Marshall JCM800"), ("marshal", "Marshall JCM800"), ("ts808", "Ibanez TS-808"), ("tube screamer", "Ibanez TS-808"),
    ("хорус", "Bass Chorus"), ("ревер", "Hall"), ("metallica", "Mesa Mark IIC+ 1"), ("шумодав", "Noise Gate"), ("вау", "Dunlop Cry Baby"),
    ("компрессор", "Ross Compressor"), ("rectifier", "Mesa Dual Rectifier M"), ("усилитель", "Marshall JCM800")])
def test_what_people_type(query, among_first):
    assert among_first in names(query)[:45 if query == "усилитель" else 16], names(query)[:16]


def test_the_name_comes_before_the_story():
    assert names("klon")[0] == "Klon Centaur"
    assert names("metallica")[0].startswith("Mesa Mark IIC+")        # an amp first: that is the sound of a band


def test_the_name_of_an_effect_is_not_a_song():
    assert names("nam")[0] == "NAM" and "Acoustic Sim" not in names("nam")
    assert "Lo-Fi Player" in names("wish you were here") and "Roland RE-201" in names("portishead")


def test_nothing_is_nothing():
    assert names("qwertzuiop") == [] and names("no such thing") == []


def test_plain_match():
    assert finding.matches("clean1", "Clean-1") and finding.matches("acdc", "AC/DC") and finding.matches("b lue", "Blue")
    assert not finding.matches("clean 2", "Clean-1") and finding.matches("", "anything")
