from gp100mods.app import scale


def test_the_interface_grows_with_the_screen_and_always_fits():
    assert scale.wanted(1920, 1200) == 140 and scale.wanted(1920, 1080) == 125 and scale.wanted(1366, 768) == 100
    assert scale.wanted(3840, 2160) == 160 and scale.wanted(1280, 670) == 100
    assert scale.wanted(1920, 1200, 120) == 120 and scale.wanted(1920, 1200, 180) == 180
    assert scale.wanted(1366, 768, 180) == 120                       # chosen larger than the screen allows


def test_a_factor_set_by_the_user_is_respected(monkeypatch):
    monkeypatch.setenv(scale.VARIABLE, "2")
    monkeypatch.delenv(scale.AGAIN, raising=False)
    assert scale.before() is False


def test_the_factor_is_tried_and_not_handed_to_other_programs(monkeypatch):
    import os
    from types import SimpleNamespace as N
    from PySide6.QtCore import QRect
    monkeypatch.delenv(scale.VARIABLE, raising=False)
    monkeypatch.delenv(scale.AGAIN, raising=False)
    scale.app_settings().remove(scale.LAST)
    started = []
    monkeypatch.setattr(scale, "start_again", lambda *a: started.append((os.environ.get(scale.VARIABLE), os.environ.get(scale.AGAIN))))
    screen = lambda w, h: N(primaryScreen=lambda: N(availableGeometry=lambda: QRect(0, 0, w, h)))
    assert scale.before() and os.environ[scale.VARIABLE] == "1.0"
    scale.after(screen(1920, 1200))
    assert started == [("1.4", "1")]
    assert scale.before()                                              # the second start: the right factor, and no third one
    scale.after(screen(1371, 857))
    assert len(started) == 1 and scale.VARIABLE not in os.environ and scale.AGAIN not in os.environ
    assert scale.before() and os.environ[scale.VARIABLE] == "1.4"      # the next day at once
    monkeypatch.delenv(scale.VARIABLE)
