"""Tests of the pure colour helpers (theme is Qt-free, so CI can run these)."""

from __future__ import annotations

import pytest

from src.ui import theme


class TestRelativeLuminance:
    def test_black_and_white_bracket_the_range(self) -> None:
        assert theme.relative_luminance("#000000") == pytest.approx(0.0)
        assert theme.relative_luminance("#ffffff") == pytest.approx(255.0)

    def test_a_dark_taskbar_reads_dark(self) -> None:
        assert theme.relative_luminance("#1c252f") < 128


class TestMix:
    def test_endpoints(self) -> None:
        assert theme.mix("#000000", "#ffffff", 0.0) == "#000000"
        assert theme.mix("#000000", "#ffffff", 1.0) == "#ffffff"

    def test_midpoint(self) -> None:
        assert theme.mix("#000000", "#ffffff", 0.5) == "#808080"


class TestPaletteFor:
    def test_dark_background_gets_light_text(self) -> None:
        palette = theme.palette_for("#1c252f")
        assert palette.bg == "#1c252f"
        assert palette.text == theme.WIDGET_TEXT
        assert palette.subtext == theme.WIDGET_SUBTEXT

    def test_light_background_gets_dark_text(self) -> None:
        """A light taskbar would swallow light text — flip to dark."""
        palette = theme.palette_for("#e8e8e8")
        assert palette.text == theme.DARK_TEXT
        assert palette.subtext == theme.DARK_SUBTEXT

    def test_track_is_derived_from_the_background_hue(self) -> None:
        """The track sits between bg and text, so it shares the bar's tint."""
        palette = theme.palette_for("#1c252f")
        assert palette.track != theme.BAR_TRACK
        assert theme.relative_luminance(palette.track) > theme.relative_luminance("#1c252f")
