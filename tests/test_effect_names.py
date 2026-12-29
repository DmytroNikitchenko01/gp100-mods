"""The real names of the effects, and the screen that finds them (app/add_effect_dialog.py)."""
import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from conftest import themed_app
from gp100mods.app import add_effect_dialog, editor_page
from gp100mods.i18n import LANGUAGES
from gp100mods.app.effect_list import FITS, NOW, PLACE
from gp100mods.app.add_effect_dialog import ALL, BY_GROUP, BY_NAME, FAVORITES, LIGHT_FIRST, AddEffectDialog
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
    stories = c.stories
    yield c
    c.cab_names, c.stories = {}, stories


def find(cat, name):
    return next(e for f in range(len(cat.families)) for e in cat.effects(f) if e.name == name)


def shown(d):
    return [d.effects.item(i).text() for i in range(d.effects.count()) if d.effects.item(i).data(PLACE)]


def headings(d):
    return [d.effects.item(i).text() for i in range(d.effects.count()) if not d.effects.item(i).data(PLACE)]


def listed(d):
    """[(Effect, does it fit)]"""
    items = [d.effects.item(i) for i in range(d.effects.count())]
    return [(d.cat._by_index[tuple(x.data(PLACE))], x.data(FITS)) for x in items if x.data(PLACE)]


def click(d, name):
    """A real click on the row of an effect or of a group."""
    for view in (d.effects, d.groups):
        for i in range(view.count()):
            if name in (view.item(i).text(), view.item(i).data(Qt.UserRole)):
                view.scrollToItem(view.item(i))
                QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, view.visualItemRect(view.item(i)).center())
                return
    raise AssertionError(name)


def press(widget, key, how=Qt.NoModifier):
    QTest.keyClick(widget, key, how)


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
    assert set(shown(d)) == {"Marshall Bluesbreaker", "Marshall Guv'nor"}
    d.search.clear()
    assert d._group() == "Drive" and len(shown(d)) == 27         # it was chosen by hand: it stays
    d._open_group("Reverb")
    d.search.setText("marshall")
    d.search.clear()
    assert d._group() == "Reverb" and len(shown(d)) == 15        # nothing was chosen: back to where one was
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
    assert d.sort.currentIndex() == BY_GROUP and headings(d) == list(cat.CHAIN_ORDER) and cat.group(listed(d)[0][0]) == "Dynamics"
    d.sort.setCurrentIndex(BY_NAME)
    assert shown(d) == sorted(shown(d), key=str.lower) and len(shown(d)) > 150
    costs = lambda: [e.cost for e, _ in listed(d)]
    assert not headings(d)
    d.sort.setCurrentIndex(LIGHT_FIRST)
    assert costs() == sorted(costs())
    assert AddEffectDialog(cat).sort.currentIndex() == LIGHT_FIRST           # remembered
    add_effect_dialog.app_settings().setValue("effects/sort", 3)             # "most power first" of 0.21.0
    assert AddEffectDialog(cat).sort.currentIndex() == BY_GROUP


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
    assert len(shown(d)) == everything                           # nothing is hidden: it stands at the end, under a heading
    fit = [ok for _, ok in listed(d)]
    assert fit == sorted(fit, reverse=True) and headings(d)[-1].startswith("Does not fit") and f"{fit.count(False)} do not fit" in d.count.text()
    left = [e for e, ok in listed(d) if ok]
    assert 0 < len(left) < everything and all(cat.chain_cost([*chain, e]) <= cat.cpu_budget for e in left)
    assert max(e.cost for e in left) <= free and not any(e.family == 4 for e in left) == (free < cat.cpu_next_cabinet)


def test_it_opens_in_the_group_of_the_last_time(qapp, cat):
    d = AddEffectDialog(cat)
    assert d._group() == ALL
    d._open_group("Drive")
    d.search.setText("chorus")                                   # a search looks everywhere, the group stays what it was
    d.reject()
    again = AddEffectDialog(cat)
    assert again._group() == "Drive"
    change = AddEffectDialog(cat, current=again._members("Drive")[0])
    change._open_group(ALL)
    change.reject()
    assert AddEffectDialog(cat)._group() == "Drive"
    again._open_group(FAVORITES)                                 # empty: nothing to begin with
    again.reject()
    assert AddEffectDialog(cat)._group() == ALL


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
    click(again, "Klon Centaur")
    again.star.click()
    assert not again.favorites and shown(again) == ["Klon Centaur"]          # a slip can be undone
    again.star.click()
    assert again.favorites
    again.star.click()
    again._open_group("Drive")
    again._open_group(FAVORITES)
    assert not shown(again)


def test_user_cabs_without_a_name_are_there_for_who_asks(qapp, cat):
    cat.cab_names = {2: "My cab"}
    d = AddEffectDialog(cat)
    assert "My cab" in shown(d) and "User 01" not in shown(d)
    d._open_group("Cabinet")
    assert "My cab" in shown(d) and "User 01" not in shown(d)
    d.search.setText("user 0")
    assert "User 01" in shown(d)


def test_the_keyboard_is_enough(qapp, cat):
    d = AddEffectDialog(cat)
    d.show()
    d.activateWindow()
    assert QTest.qWaitForWindowActive(d)
    d.search.setText("ibanez")
    first = d._chosen()
    press(d.search, Qt.Key_Down)
    assert d._chosen() not in (None, first) and d.focusWidget() is d.search and d.add_btn.isDefault()
    press(d.search, Qt.Key_Up)
    assert d._chosen() == first
    press(d.search, Qt.Key_Down, Qt.ControlModifier)
    assert d._group() == FAVORITES
    d._open_group(ALL)
    press(d.search, Qt.Key_Escape)                               # the first one clears, the second one closes
    assert d.search.text() == "" and d.isVisible()
    press(d.effects, Qt.Key_I)                                   # letters go to the search from the list too
    assert d.search.text() == "i"
    d.search.setText("ibanez")
    press(d.search, Qt.Key_Return)
    assert d.result() == QDialog.Accepted and "Ibanez" in cat._by_index[d.choice].gear
    d = AddEffectDialog(cat)
    d.show()
    press(d.search, Qt.Key_Escape)
    assert not d.isVisible() and d.choice is None


def test_a_choice_is_not_lost_by_a_slip(qapp, cat):
    d = AddEffectDialog(cat)
    d.show()
    assert d._chosen() is None and not d.add_btn.isEnabled()     # nothing is chosen that nobody chose
    d._open_group("Drive")
    click(d, "Klon Centaur")
    assert d._chosen().name == "Klon Centaur" and d.add_btn.isEnabled()
    view, row = d.effects.viewport(), d.effects.visualItemRect(d.effects.currentItem())
    QTest.mouseClick(view, Qt.LeftButton, Qt.ControlModifier, row.center())        # not a second click, not Ctrl
    assert d._chosen().name == "Klon Centaur" and d.effects.selectedItems()
    d.search.setText("reverb")                                   # hidden by a search, by a group: it comes back
    assert d._chosen().name != "Klon Centaur"
    d.search.clear()
    assert d._group() == "Drive" and d._chosen().name == "Klon Centaur"
    click(d, "Reverb")
    assert d._chosen() is None and not d.add_btn.isEnabled()
    click(d, "Drive")
    assert d._chosen().name == "Klon Centaur"
    d.search.setText("hall")
    click(d, "Hall")                                             # chosen in the search: still chosen without it
    d.search.clear()
    assert d._chosen().name == "Hall" and d._group() == ALL
    d.effects.scrollToTop()
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, d.effects.visualItemRect(d.effects.item(0)).center())     # a heading
    assert d._chosen().name == "Hall"


def test_the_star_of_a_row_does_not_choose_it(qapp, cat):
    d = AddEffectDialog(cat)
    d.show()
    d._open_group("Drive")
    click(d, "Klon Centaur")
    r = d.effects.visualItemRect(d.effects.item(0))
    QTest.mouseClick(d.effects.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(r.right() - 12, r.center().y()))
    assert d._chosen().name == "Klon Centaur" and len(d.favorites) == 1 and d.groups.item(1).text() == "Favorites  (1)"


def test_change_shows_what_plays_now(qapp, cat):
    klon = find(cat, "Klon Centaur")
    d = AddEffectDialog(cat, current=klon)
    assert d._group() == "Drive" and d._chosen() == klon and not d.add_btn.isEnabled()
    assert [d.effects.item(i).text() for i in range(d.effects.count()) if d.effects.item(i).data(NOW)] == ["Klon Centaur"]
    d.effects.setCurrentRow(0)
    assert d.add_btn.isEnabled()


def test_list_or_tiles(qapp, cat):
    d = AddEffectDialog(cat)
    d.show()
    d._open_group("Drive")
    d.effects.setCurrentRow(0)
    left = lambda: len({d.effects.visualItemRect(d.effects.item(i)).left() for i in range(d.effects.count())})
    assert left() == 1
    d.views.button(1).click()
    assert left() >= 3 and d._chosen() and d.effects.item(0).toolTip()       # the line about the sound is in the tip now
    columns, first = left(), d.effects.currentRow()
    press(d.search, Qt.Key_Down)
    assert d.effects.currentRow() == first + columns                         # the tile below
    press(d.search, Qt.Key_Up)
    assert d.effects.currentRow() == first
    again = AddEffectDialog(cat)
    assert again.effects.tiles and again.views.checkedId() == 1              # remembered
    again.show()
    heading = again.effects.item(0)
    assert not heading.data(PLACE) and again.effects.visualItemRect(heading).width() > again.effects.viewport().width() * .9
    again.views.button(0).click()
    assert not AddEffectDialog(cat).effects.tiles


def test_the_story_can_be_made_wider(qapp, cat):
    def drag(d, by):
        handle = d.split.handle(1)
        at = handle.rect().center()
        QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, at)
        QTest.mouseMove(handle, at + QPoint(by, 0))
        QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, at + QPoint(by, 0))
        qapp.processEvents()
    d = AddEffectDialog(cat)
    d.show()
    qapp.processEvents()
    before = d.panel.width()
    assert abs(before - add_effect_dialog.STORY_WIDTH) <= 2
    drag(d, -80)
    wide = d.panel.width()
    assert wide >= before + 60
    again = AddEffectDialog(cat)                                 # remembered
    again.show()
    qapp.processEvents()
    assert abs(again.panel.width() - wide) <= 2
    again.resize(1400, 800)                                      # a wider window is for the list
    qapp.processEvents()
    assert abs(again.panel.width() - wide) <= 2
    drag(again, 900)
    assert again.panel.width() == 200                            # never gone, so there is always a line to drag back
    QTest.mouseDClick(again.split.handle(1), Qt.LeftButton)
    QTest.mouseRelease(again.split.handle(1), Qt.LeftButton)
    assert abs(again.panel.width() - add_effect_dialog.STORY_WIDTH) <= 2


def test_one_recording_under_two_names_is_listed_once(qapp, cat):
    double, shown_one = find(cat, "Bogner Uber Open 4x12"), find(cat, "Mesa Rectifier 4x12")
    d = AddEffectDialog(cat)
    d._open_group("Cabinet")
    assert shown_one.name in shown(d) and double.name not in shown(d) and "Bad Cat Hot Cat 1x12" not in shown(d) and len(shown(d)) == 38
    assert double.name in shown(AddEffectDialog(cat, current=double))        # a preset that has it keeps it
    cat.on_pedal = {(e.family, e.index) for e in cat._by_index.values()} - {(4, shown_one.index)}
    try:
        assert not cat.is_twin(double)                                       # the firmware was made without the other one
    finally:
        cat.on_pedal = None


def test_the_most_used_come_first(qapp, cat):
    ranks = json.loads((DATA / "effect_popularity.json").read_text(encoding="utf-8"))
    for title, members in cat.shelves():
        if title in ranks:                                                   # every effect once, none that is gone
            assert sorted(ranks[title]) == sorted(f"{e.family}:{e.index}" for e in members if cat.group(e) == title and not e.name.startswith("User ")), title
    assert set(ranks) == {t for t, _ in cat.shelves()} - {cat.USER_FX}
    cat.cab_names = {2: "My cab"}
    d = AddEffectDialog(cat)
    for title in ("Drive", "Cabinet"):
        d._open_group(title)
        assert [f"{e.family}:{e.index}" for e, _ in listed(d) if not e.name.startswith("User ")] == [x for x in ranks[title] if x not in ("4:12", "4:25")]
    assert shown(d)[-1] == "My cab"


def test_reset_clears_every_filter(qapp, cat):
    d = AddEffectDialog(cat)
    d.show()
    assert d.reset_btn.isHidden()
    d._open_group("Amp")
    assert d.reset_btn.isHidden()                                # one filter is cleared where it is set
    d.set_genre("metal")
    d.search.setText("mesa")
    assert not d.reset_btn.isHidden()
    d.reset_btn.click()
    assert (d.search.text(), d.genre, d._group()) == ("", None, ALL) and len(shown(d)) > 150 and d.reset_btn.isHidden()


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
        assert tuple(map(int, place.split(":"))) in cat._by_index and set(s) <= {"genres", "sound", "use", "known", "heard", "same_as"}, place
        assert set(s.get("genres", ())) <= set(stories["genres"]), place
        assert all(set(s[k]) == set(LANGUAGES) for k in ("sound", "use") if k in s), place
        assert "same_as" not in s or "same_as" not in stories["effects"][s["same_as"]], place
        assert len(s.get("heard", ())) <= 5 and len({h["who"] for h in s.get("heard", ())}) == len(s.get("heard", ())), place
        assert all({"who", "on", "source"} <= set(h) <= {"who", "on", "source", "with", "like"} for h in s.get("heard", ())), place
        if "known" in s:
            assert set(s["known"]) == {*LANGUAGES, "source"}, place
        for fact in ([s["known"]] if "known" in s else []) + s.get("heard", []):        # nobody is named without a page that says so
            assert fact["source"].startswith("https://") and all(isinstance(t, str) for k, t in fact.items() if k != "like"), place
    for title, members in cat.shelves():
        if title in ("Drive", "Amp", "Cabinet"):
            assert all({"genres", "sound"} <= set(cat.story(e)) for e in members if not e.name.startswith("User ")), title
    silent = [e.name for _title, members in cat.shelves() for e in members if "sound" not in cat.story(e) and not e.name.startswith("User ")]
    assert not silent, f"a new effect needs its line in effect_stories.json: {silent}"


def test_a_genre_narrows_the_list(qapp, cat):
    d = AddEffectDialog(cat)
    entries = {a.data(): a for a in d.genre_menu.actions()}
    assert list(entries) == [None, *cat.genres] and entries[None].isChecked() and d.genre_off.isHidden()
    d._open_group("Amp")
    everything = shown(d)
    entries["metal"].trigger()
    assert set(shown(d)) == {e.name for e in cat.effects(2) if "metal" in cat.story(e)["genres"]} and 5 < len(shown(d)) < len(everything)
    assert f"Amp  ({len(shown(d))})" in [d.groups.item(i).text() for i in range(d.groups.count())] and d._group() == "Amp"
    assert "Metal" in d.genre_btn.text() and d.genre_btn.isChecked() and not d.genre_off.isHidden()
    entries["acoustic"].trigger()                                # one at a time
    assert d.genre == "acoustic" and not entries["metal"].isChecked()
    d._open_group("Reverb")                                      # has no genres: the number at the group says so before the click
    assert not shown(d) and "genre" in d.nothing.text() and "Reverb  (0)" in [d.groups.item(i).text() for i in range(d.groups.count())]
    d.no_genre_btn.click()                                       # and the way out is where the list was
    assert len(shown(d)) == 15 and d.genre is None
    entries["metal"].trigger()
    entries["metal"].trigger()                                   # a second click takes it off again
    assert d.genre is None and entries[None].isChecked()
    entries["metal"].trigger()
    d.genre_off.click()
    d._open_group("Amp")
    assert shown(d) == everything


def test_the_story_of_the_chosen_effect(qapp, cat):
    cat.stories = {(2, 13): {"genres": ["rock"], "sound": {"en": "Bright <b>", "ru": "-"}, "known": {"en": "Old and loud", "ru": "-", "source": "https://x"},
                             "heard": [{"who": "Some Band", "on": "First Record (1984)", "source": "https://x"},
                                       {"who": "Another", "on": "", "with": "Their <Box>", "like": True, "source": "https://x"}]},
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
    assert "LISTEN TO" not in text.split("Some Band")[0] and "Their &lt;Box&gt;" in text.split("LISTEN TO")[1]
    assert "SOUND" not in d.info.text() and d.title.text() == "Klon Centaur"
