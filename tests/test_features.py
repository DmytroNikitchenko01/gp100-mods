"""Feature-flag block and the fine-MASTER switch (flag bit 1)."""
import pytest

from gp100mods import features


def test_fine_master_flag_is_a_separate_bit_and_round_trips():
    assert features.FINE_MASTER_VOLUME != features.STARTER_PRESET
    both = features.STARTER_PRESET | features.FINE_MASTER_VOLUME
    assert features.parse_block(features.build_block(both)) == both
    assert features.parse_block(features.build_block(features.FINE_MASTER_VOLUME)) & features.STARTER_PRESET == 0


def test_supports_fine_master_needs_the_marker_before_the_flag_block():
    assert not features.supports_fine_master(bytes(features.REL + 64))
    sec0 = bytearray(features.REL + 64)
    sec0[100:100 + 19] = b"GP100-FINE-MASTER-1"
    assert features.supports_fine_master(bytes(sec0))


def test_live_preview_switch_is_its_own_bit_and_needs_the_marker():
    assert features.NO_LIVE_PREVIEW not in (features.STARTER_PRESET, features.FINE_MASTER_VOLUME)
    assert features.parse_block(features.build_block(features.NO_LIVE_PREVIEW)) == features.NO_LIVE_PREVIEW
    assert not features.supports_live_preview_switch(bytes(features.REL + 64))
    sec0 = bytearray(features.REL + 64)
    sec0[100:100 + 20] = b"GP100-LIVE-PREVIEW-1"
    assert features.supports_live_preview_switch(bytes(sec0))


def test_left_hold_tap_tempo_is_its_own_bit_and_needs_the_marker():
    assert features.LEFT_HOLD_TAP_TEMPO == 1 << 3
    assert features.parse_block(features.build_block(features.LEFT_HOLD_TAP_TEMPO)) == features.LEFT_HOLD_TAP_TEMPO
    assert not features.supports_left_hold_tap_tempo(bytes(features.REL + 64))
    sec0 = bytearray(features.REL + 64)
    sec0[100:100 + 21] = b"GP100-LEFT-HOLD-TAP-1"
    assert features.supports_left_hold_tap_tempo(bytes(sec0))


@pytest.mark.parametrize("bits,marker,supports", [
    ((features.LOUD_COUNT_IN,), b"GP100-LOUD-COUNT-IN-1", features.supports_loud_count_in),
    ((features.NO_LOOPER, features.NO_DRUMS), b"GP100-LEAVE-OUT-1", features.supports_leaving_out)])
def test_a_looper_switch_is_its_own_bit_and_needs_the_marker(bits, marker, supports):
    others = [v for k, v in vars(features).items() if isinstance(v, int) and k in (
        "FINE_MASTER_VOLUME", "NO_LIVE_PREVIEW", "LEFT_HOLD_TAP_TEMPO", "PATCH_BPM_DEFAULT", "CLASSIC_NAMES", "LOUD_COUNT_IN", "NO_LOOPER", "NO_DRUMS")]
    assert len(set(others)) == len(others) == 8
    for bit in bits:
        assert features.parse_block(features.build_block(bit)) == bit
    empty = bytes(features.REL + 64)
    assert not supports(empty) and supports(empty[:100] + marker + empty[100 + len(marker):])


def test_global_bpm_default_is_its_own_bit_and_needs_the_marker():
    assert features.PATCH_BPM_DEFAULT == 1 << 4
    assert features.parse_block(features.build_block(features.PATCH_BPM_DEFAULT)) == features.PATCH_BPM_DEFAULT
    assert not features.supports_global_bpm_default(bytes(features.REL + 64))
    sec0 = bytearray(features.REL + 64)
    sec0[100:100 + 26] = b"GP100-GLOBAL-BPM-DEFAULT-1"
    assert features.supports_global_bpm_default(bytes(sec0))
