import random
import subprocess
import weakref

import pytest
from PIL import Image

from gp100mods.bootanim import encode as E, format as F


def make_gif(path, frames=3, size=(64, 48)):
    ims = [Image.new("RGB", size, (40 * i, 80, 255 - 40 * i)) for i in range(frames)]
    ims[0].save(path, save_all=True, append_images=ims[1:], duration=[50, 70, 90][:frames], loop=0)


def test_gif_to_animation(tmp_path):
    g = tmp_path / "a.gif"; make_gif(g)
    anim, rep = E.encode(g, E.Options(colors=16))
    assert rep.frames == 3 and anim.total_ms == 210 and len(anim.palette) <= 16
    assert F.parse_area(F.build_area(anim)).total_ms == 210


def test_still_image_uses_still_duration(tmp_path):
    p = tmp_path / "a.png"; Image.new("RGB", (100, 100), (200, 30, 30)).save(p)
    anim, _ = E.encode(p, E.Options(still_ms=1500))
    assert len(anim.frames) == 1 and anim.total_ms == 1500


def test_speed_and_max_length(tmp_path):
    g = tmp_path / "a.gif"; make_gif(g)
    assert E.encode(g, E.Options(speed=2.0))[0].total_ms == 105
    assert E.encode(g, E.Options(max_ms=100))[0].total_ms == 100


def test_fit_modes_produce_panel_size(tmp_path):
    im = Image.new("RGB", (300, 100), (255, 0, 0))
    for m in ("contain", "cover", "stretch"):
        assert E.fit_frame(im, E.Options(fit=m)).size == (F.WIDTH, F.HEIGHT)


def test_noisy_long_animation_is_reduced_to_fit(tmp_path):
    random.seed(3)
    frames = []
    for _ in range(80):
        im = Image.frombytes("RGB", (160, 128), bytes(random.randrange(256) for _ in range(160 * 128 * 3)))
        frames.append(im)
    g = tmp_path / "n.gif"
    frames[0].save(g, save_all=True, append_images=frames[1:], duration=100, loop=0)
    anim, rep = E.encode(g, E.Options(colors=256, max_ms=10_000))
    assert rep.bytes_used <= F.AREA_BYTES and rep.notes


def test_folder_of_images(tmp_path):
    for i in range(3):
        Image.new("RGB", (32, 32), (i * 80, 0, 0)).save(tmp_path / f"{i}.png")
    anim, _ = E.encode(tmp_path, E.Options(fps=10))
    assert len(anim.frames) == 3


def test_a_video_works(tmp_path):
    """imageio-ffmpeg has no `fps` argument: every video ended in a TypeError."""
    ffmpeg = pytest.importorskip("imageio_ffmpeg")
    clip = tmp_path / "a.mp4"
    subprocess.run([ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=30",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    anim, _ = E.encode(clip, E.Options(fps=10))
    assert len(anim.frames) == 20 and anim.total_ms == 2000
    anim, _ = E.encode(clip, E.Options(fps=10, max_ms=500))
    assert len(anim.frames) == 5 and anim.total_ms == 500


def test_only_the_needed_part_is_read_and_nothing_is_kept_at_full_size(tmp_path, monkeypatch):
    """600 frames of 1280x720 took 1.7 GB: every frame was kept until all were read, also the ones after the maximum length."""
    alive, most, read = [], [0], [0]
    real = E._composite

    def composite(im, background):
        frame = real(im, background)
        alive.append(weakref.ref(frame))
        read[0] += 1
        most[0] = max(most[0], sum(ref() is not None for ref in alive))
        return frame
    monkeypatch.setattr(E, "_composite", composite)
    g = tmp_path / "a.gif"
    ims = [Image.new("RGB", (640, 480), (i * 6, 0, 255 - i * 6)) for i in range(40)]
    ims[0].save(g, save_all=True, append_images=ims[1:], duration=50, loop=0)
    anim, _ = E.encode(g, E.Options(max_ms=1000))
    assert anim.total_ms == 1000 and read[0] == 20 and most[0] <= 3


def test_a_conversion_can_be_stopped(tmp_path):
    make_gif(tmp_path / "a.gif")
    seen = []

    class Stop(Exception):
        pass

    def progress(what, _part):
        seen.append(what)
        if len(seen) == 2:
            raise Stop
    with pytest.raises(Stop):
        E.encode(tmp_path / "a.gif", E.Options(), progress)
    assert seen == ["reading", "reading"]                   # it is asked for every frame
