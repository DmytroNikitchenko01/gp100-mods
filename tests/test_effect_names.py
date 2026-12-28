"""The real names of the effects, and the screen that finds them (app/add_effect_dialog.py)."""
import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QFontMetrics, QKeyEvent
from PySide6.QtWidgets import QDialog

from conftest import themed_app
from gp100mods.app import add_effect_dialog, editor_page
from gp100mods.i18n import LANGUAGES
from gp100mods.app.add_effect_dialog import ALL, BY_NAME, FAVORITES, HEAVY_FIRST, LIGHT_FIRST, AddEffectDialog
from gp100mods.editor import model
from test_editor_gui import page_with, wait_for

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "src/gp100mods/data"


@pytest.fixture(scope="module")
def qapp():
    return themed_app()


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    """Every test starts without favorites and with the first order."""
    store = lambda: QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    monkeypatch.setattr(add_effect_dialog, "app_settings", store)
    monkeypatch.setattr(editor_page, "app_settings", store)


@pytest.fixture
def cat():
    c = model.catalog()
    yield c
    c.cab_names = {}


def find(cat, name):
    return next(e for f in range(len(cat.families)) for e in cat.effects(f) if e.name == name)


def shown(d):
    return [d.effects.item(i).text() for i in range(d.effects.count())]


# ------------------------------------------------------------------------------------------------ the names
def test_the_old_names_are_those_in_the_firmware_source():
    """`{"Klon Centaur", "Klon"}, /* Penesas */`: the comment is the name until 0.5.5, and effect_origins.json has the same."""
    source = (ROOT / "firmware/opengp100/sources/audio/effects/effect_catalog.c").read_text()
    in_source = {(new.replace('\\"', '"'), old.strip()) for new, old in
                 re.findall(r'\{"((?:[^"\\]|\\.)*)", "[^"]*"\},? */\* (.*?) \*/', source)}
    names = {(f["id"], a["index"]): a["name"] for f in json.loads((DATA / "opengp100_params.json").read_text())["families"]
             for a in f["algorithms"]}
    origins = json.loads((DATA / "effect_origins.json").read_text(encoding="utf-8"))
    in_json = {(names[tuple(map(int, key.split(":")))], o["stock"]) for key, o in origins.items() if "stock" in o}
    assert len(in_json) > 130 and in_json <= in_source
    assert all(set(o) <= {"stock", "gear", "described"} for o in origins.values())


def test_names_are_unique_in_a_group_and_fit_the_editor(qapp, cat):
    for title, members in cat.shelves():
        names = [e.name for e in members]
        assert len(set(names)) == len(names), title
    p = page_with(qapp, [(1, "Klon Centaur", {})], size=(1240, 860))
    try:
        qapp.processEvents()
        room = p.effect_combo.width() - p.effect_combo.iconSize().width() - 60          # the frame and the arrow
        metrics = QFontMetrics(p.effect_combo.font())
        longest = max((e.name for _, members in cat.shelves() for e in members), key=metrics.horizontalAdvance)
        assert metrics.horizontalAdvance(longest) <= room, longest
        assert p.effect_title.text() == "DRIVE"
        assert "Valeton calls it: Penesas" in p.effect_combo.toolTip() and "Penesas" in p.chain.tiles[0].toolTip()
        listed = [p.effect_combo.itemText(i) for i in range(p.effect_combo.count())]
        assert listed == sorted(listed, key=str.lower)
    finally:
        p.shutdown(); p.close()


def test_what_an_effect_is_modelled_on(cat):
    assert cat.about(find(cat, "Klon Centaur")) == "Modelled on: Klon Centaur overdrive. Valeton calls it: Penesas."
    assert "as far as Valeton's description tells" in cat.about(find(cat, "Boss OD-1"))
    assert cat.about(find(cat, "Limiter")) == "Its old name: Limitter."             # never was in Valeton's firmware
    assert cat.about(find(cat, "Ping Pong")) == ""


@pytest.mark.parametrize("query, name", [("ts 808", "Ibanez TS-808"), ("TS808", "Ibanez TS-808"), ("penesas", "Klon Centaur"),
                                         ("limitter", "Limiter"), ("electro-harmonix bass", "EHX Bassballs"),
                                         ("cab greenback", "Marshall Greenback 4x12"), ("uk 50jp", "Marshall JMP50 Jumped")])
def test_search_by_any_name(cat, query, name):
    assert [e.name for f in range(len(cat.families)) for e in cat.effects(f) if cat.listed(e) and cat.matches(e, query)] == [name]


def test_the_table_in_the_docs_is_complete(cat):
    rows = (ROOT / "docs/effect-names.md").read_text(encoding="utf-8").splitlines()
    for f in range(len(cat.families)):
        for e in cat.effects(f):
            if e.old_name and cat.listed(e):
                assert any(r.startswith(f"| {e.old_name} | {e.name} |") for r in rows), e.name


# ------------------------------------------------------------------------------------------------ the screen
def test_a_search_looks_everywhere_and_goes_back(qapp, cat):
    d = AddEffectDialog(cat)
    d._open_group("Reverb")
    d.search.setText("marshall")
    assert d._group() == ALL and {"Marshall JCM800", "Marshall Guv'nor", "Marshall 1960AV 4x12"} <= set(shown(d))
    texts = [d.groups.item(i).text() for i in range(d.groups.count())]
    assert "Drive  (2)" in texts and "Reverb  (0)" in texts
    d._open_group("Drive")                                       # a group narrows the hits
    assert shown(d) == ["Marshall Bluesbreaker", "Marshall Guv'nor"]
    d.search.clear()
    assert d._group() == "Reverb" and len(shown(d)) == 15
    d.search.setText("no such thing")
    assert not shown(d) and "no such thing" in d.nothing.text() and not d.nothing.isHidden() and not d.add_btn.isEnabled()


def test_groups_follow_a_usual_chain(qapp, cat):
    d = AddEffectDialog(cat)
    names = [d.groups.item(i).data(Qt.UserRole) for i in range(d.groups.count())]
    assert names == [ALL, "Favorites", "Dynamics", "Wah", "Pitch", "Drive", "Amp", "Cabinet", "Tone", "Modulation", "Delay", "Reverb",
                     "OpenGP100", cat.USER_FX]
    assert {t for t, _ in cat.shelves()} == {*cat.CHAIN_ORDER, cat.USER_FX}      # a new group of the pedal needs its place


def test_order(qapp, cat):
    d = AddEffectDialog(cat)
    first = d.cat._by_index[tuple(d.effects.item(0).data(Qt.UserRole))]
    assert cat.group(first) == "Dynamics"
    d.sort.setCurrentIndex(BY_NAME)
    assert shown(d) == sorted(shown(d), key=str.lower) and len(shown(d)) > 150
    costs = lambda: [cat._by_index[tuple(d.effects.item(i).data(Qt.UserRole))].cost for i in range(d.effects.count())]
    d.sort.setCurrentIndex(LIGHT_FIRST)
    assert costs() == sorted(costs())
    d.sort.setCurrentIndex(HEAVY_FIRST)
    assert costs() == sorted(costs(), reverse=True) and shown(d)[0] == "NAM"
    assert AddEffectDialog(cat).sort.currentIndex() == HEAVY_FIRST           # remembered


def test_what_does_not_fit_cannot_be_added(qapp, cat):
    nam, cab = find(cat, "NAM"), cat.effects(4)[0]
    heavy = max(cat.effects(2), key=lambda e: e.cost)
    chain = [nam, cab, heavy, heavy, None]
    free = cat.cpu_budget - cat.chain_cost(chain)
    d = AddEffectDialog(cat, chain=chain)
    everything = len(shown(d))
    d.search.setText(heavy.name)
    assert not d.add_btn.isEnabled() and "of the pedal's power" in d.info.text()
    d._accept()
    assert d.choice is None and d.result() != QDialog.Accepted
    d.search.setText("NAM")
    assert "only one NAM" in d.info.text()
    d.search.clear()
    d.fits.setChecked(True)
    left = [cat._by_index[tuple(d.effects.item(i).data(Qt.UserRole))] for i in range(d.effects.count())]
    assert 0 < len(left) < everything and all(cat.chain_cost([*chain, e]) <= cat.cpu_budget for e in left)
    assert max(e.cost for e in left) <= free and not any(e.family == 4 for e in left) == (free < cat.cpu_next_cabinet)


def test_favorites_stay(qapp, cat):
    d = AddEffectDialog(cat)
    d._open_group(FAVORITES)
    assert not shown(d) and "No favorites yet" in d.nothing.text()
    d.search.setText("klon")
    d.star.click()
    assert d.star.text().startswith("★")
    again = AddEffectDialog(cat)
    again._open_group(FAVORITES)
    assert shown(again) == ["Klon Centaur"]
    again.star.click()
    assert not shown(again) and not again.favorites


def test_user_cabs_without_a_name_are_only_in_their_group(qapp, cat):
    cat.cab_names = {2: "My cab"}
    d = AddEffectDialog(cat)
    assert "My cab" in shown(d) and "User 01" not in shown(d)
    d._open_group("Cabinet")
    assert "My cab" in shown(d) and "User 01" in shown(d)


def test_the_keyboard_is_enough(qapp, cat):
    d = AddEffectDialog(cat)
    d.show()
    d.search.setText("ibanez")
    qapp.sendEvent(d.search, QKeyEvent(QEvent.KeyPress, Qt.Key_Down, Qt.NoModifier))
    assert d.focusWidget() is d.effects and d.add_btn.isDefault()
    qapp.sendEvent(d.effects, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
    assert d.result() == QDialog.Accepted and "Ibanez" in cat._by_index[d.choice].gear


def test_browse_changes_the_effect_for_one_of_another_family(qapp, monkeypatch):
    p = page_with(qapp, [(1, "Klon Centaur", {}), (2, "Marshall JCM800", {})])
    try:
        def choose(self):
            assert self.windowTitle() == "Change effect" and self._group() == "Drive" and self._chosen().name == "Klon Centaur"
            assert [b.effect.name for b in self.chain] == ["Marshall JCM800"]
            self.search.setText("phase 90")
            self._accept()
            return self.result()
        monkeypatch.setattr(AddEffectDialog, "exec", choose)
        p.browse_btn.click()
        assert wait_for(lambda: p.patch.blocks[0].effect.name == "MXR Phase 90", qapp)
        assert len(p.patch.blocks) == 2 and p.effect_title.text() == "MODULATION" and p.modified
    finally:
        p.shutdown(); p.close()


def test_find_a_preset(qapp):
    p = page_with(qapp, [(1, "Klon Centaur", {})])
    try:
        assert wait_for(lambda: p.preset_list.count() == 99, qapp)
        rows = lambda: [i for i in range(99) if not p.preset_list.isRowHidden(i)]
        assert len(rows()) == 99
        p.names[4] = "Blues lead"
        p.preset_search.setText("blu")
        assert rows() == [4]
        p.preset_search.setText("p05")
        assert rows() == [4]
        p.preset_search.clear()
        p.hide_empty.setChecked(True)
        assert rows() == [0, 4]                                             # the one that plays, and the only other with a name
        p.hide_empty.setChecked(False)
        assert len(rows()) == 99 and p.position == 0
    finally:
        p.shutdown(); p.close()


# ------------------------------------------------------------------------------------------------ genres and stories
def test_every_story_is_complete(cat):
    stories = json.loads((DATA / "effect_stories.json").read_text(encoding="utf-8"))
    assert all(set(names) == set(LANGUAGES) for names in stories["genres"].values())
    for place, s in stories["effects"].items():
        assert tuple(map(int, place.split(":"))) in cat._by_index and set(s) <= {"genres", "sound", "known", "heard", "same_as"}, place
        assert set(s.get("genres", ())) <= set(stories["genres"]), place
        assert "sound" not in s or set(s["sound"]) == set(LANGUAGES), place
        assert "same_as" not in s or "same_as" not in stories["effects"][s["same_as"]], place
        assert len(s.get("heard", ())) <= 3, place
        if "known" in s:
            assert set(s["known"]) == {*LANGUAGES, "source"}, place
        for fact in ([s["known"]] if "known" in s else []) + s.get("heard", []):        # nobody is named without a page that says so
            assert fact["source"].startswith("https://") and all(isinstance(t, str) for t in fact.values()), place
    for title, members in cat.shelves():
        if title in ("Drive", "Amp", "Cabinet"):
            assert all({"genres", "sound"} <= set(cat.story(e)) for e in members if not e.name.startswith("User ")), title


def test_a_genre_narrows_the_list(qapp, cat):
    d = AddEffectDialog(cat)
    chips = {b.property("genre"): b for b in d.genres.buttons()}
    assert list(chips) == [None, *cat.genres] and chips[None].isChecked()
    d._open_group("Amp")
    everything = shown(d)
    chips["metal"].click()
    assert set(shown(d)) == {e.name for e in cat.effects(2) if "metal" in cat.story(e)["genres"]} and 5 < len(shown(d)) < len(everything)
    assert f"Amp  ({len(shown(d))})" in [d.groups.item(i).text() for i in range(d.groups.count())]
    chips["acoustic"].click()
    d._open_group("Drive")
    assert not shown(d) and "genre" in d.nothing.text()
    d._open_group("Reverb")                                      # fits everywhere: whole, and the buttons say why they are off
    assert len(shown(d)) == 15 and not chips["metal"].isEnabled() and chips["metal"].toolTip()
    d._open_group("Amp")
    chips[None].click()
    assert shown(d) == everything and chips["metal"].isEnabled()


def test_the_story_of_the_chosen_effect(qapp, cat):
    cat.stories = {(2, 13): {"genres": ["rock"], "sound": {"en": "Bright <b>", "ru": "-"}, "known": {"en": "Old and loud", "ru": "-", "source": "https://x"},
                             "heard": [{"who": "Some Band", "on": "First Record (1984)", "source": "https://x"}]},
                   (2, 39): {"genres": ["metal"], "sound": {"en": "Sharper", "ru": "-"}, "same_as": "2:13"}}
    d = AddEffectDialog(cat)
    d.search.setText("some band")                                # finds the original's player, and the channel that shares the story
    assert set(shown(d)) == {"Marshall JCM800", "Marshall JCM900"}
    d.search.setText("jcm900")
    text = d.info.text()
    assert all(t in text for t in ("Sharper", "Metal", "Old and loud", "Some Band", "First Record (1984)")) and "Bright" not in text
    d.search.setText("jcm800")
    assert "Bright &lt;b&gt;" in d.info.text() and not d.picture.pixmap().isNull()
    d.search.setText("Klon")
    assert "SOUND" not in d.info.text() and d.title.text() == "Klon Centaur"
