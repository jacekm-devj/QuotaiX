"""Product marks drawn next to each provider on the widget.

These are the marks of the PRODUCTS — Claude Code and Codex — not of Anthropic
and OpenAI as companies. That distinction is what makes them usable here at
all: the corporate marks (Anthropic's burst, OpenAI's six-fold knot) collapse
into a smudge at the ~16 px a 30 px taskbar allows, while both product marks
survive it.

Claude Code
    Clawd, the 8-bit mascot the CLI greets you with, transcribed below as a
    pixel grid. Pixel art is the one thing that thrives at this size: the
    sprite is 16 logical columns, so at a 16 px mark each column lands on
    exactly one physical pixel.

    Licensing, so the decision is on the record rather than in a chat log:
    Clawd is Anthropic's artwork and @anthropic-ai/claude-code ships under
    "© Anthropic PBC. All rights reserved." Reproducing it here is the repo
    owner's deliberate call, made with that pointed out. If Anthropic ever
    objects, swap the mark for the teardrop-spoked asterisk U+273B — the
    character the CLI prints by its prompt — which carries no such question.

Codex
    Ships a real logo: a cloud with a ``>_`` prompt knocked out of it (one
    path, fill-rule evenodd). Its SVG source is embedded below as a string
    rather than shipped as a file, so the PyInstaller onefile build needs no
    ``datas=`` entry and no ``sys._MEIPASS`` lookup — one less thing to break
    between "runs from source" and "runs as an exe".

Antigravity
    No vector logo ships with the CLI, so the mark is drawn: an arch in
    Google's four colours, echoing the product's arch-shaped logo without
    reproducing it. Swap it for the real mark if one becomes available.

All marks are used nominatively: to label the vendor's own product in a tool
that reports that product's usage. Neither vendor endorses QuotaiX.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer

#: Clawd, one character per logical pixel — legible as art in the source, so
#: a change to the mark is reviewable as a diff rather than as a blob of
#: base64. Transcribed from the sprite: 16 columns wide, and 13 rows once its
#: five terminal-cell bands are sampled onto square pixels (a terminal cell is
#: taller than it is wide, hence the uneven 3/2/3/2/3 banding).
CLAWD_PIXELS = (
    "..############..",
    "..############..",
    "..############..",
    "..##.######.##..",
    "..##.######.##..",
    "################",
    "################",
    "################",
    "..############..",
    "..############..",
    "...#.#....#.#...",
    "...#.#....#.#...",
    "...#.#....#.#...",
)

#: Sampled straight out of the sprite rather than taken from a brand page.
CLAUDE_COLOR = "#d77757"

CODEX_COLOR = "#e8e9ed"

#: Antigravity arch: gradient stops left to right, and stroke width as a
#: fraction of the mark.
ANTIGRAVITY_COLORS = ("#4285f4", "#34a853", "#fbbc05", "#ea4335")
ANTIGRAVITY_STROKE_RATIO = 0.22

#: Account badge: a filled disc in the mark's bottom-right corner carrying
#: one letter. Dark with light text so it stands out on the orange Clawd.
BADGE_RATIO = 0.6
BADGE_FILL = "#1f1f1f"
BADGE_TEXT = "#ffffff"
BADGE_FONT_RATIO = 0.8

#: Codex logo, viewBox 0 0 24 24, single evenodd path. ``currentColor`` is
#: substituted at draw time.
CODEX_SVG = (
    '<svg fill="currentColor" fill-rule="evenodd" viewBox="0 0 24 24"'
    ' xmlns="http://www.w3.org/2000/svg"><path clip-rule="evenodd" d="M8.086.457a6.105'
    " 6.105 0 013.046-.415c1.333.153 2.521.72 3.564 1.7a.117.117 0 00.107.029c1.408-.346"
    " 2.762-.224 4.061.366l.063.03.154.076c1.357.703 2.33 1.77 2.918 3.198.278.679.418"
    " 1.388.421 2.126a5.655 5.655 0 01-.18 1.631.167.167 0 00.04.155 5.982 5.982 0"
    " 011.578 2.891c.385 1.901-.01 3.615-1.183 5.14l-.182.22a6.063 6.063 0 01-2.934"
    " 1.851.162.162 0 00-.108.102c-.255.736-.511 1.364-.987 1.992-1.199 1.582-2.962"
    " 2.462-4.948 2.451-1.583-.008-2.986-.587-4.21-1.736a.145.145 0 00-.14-.032c-.518.167"
    "-1.04.191-1.604.185a5.924 5.924 0 01-2.595-.622 6.058 6.058 0 01-2.146-1.781c-.203"
    "-.269-.404-.522-.551-.821a7.74 7.74 0 01-.495-1.283 6.11 6.11 0 01-.017-3.064.166"
    ".166 0 00.008-.074.115.115 0 00-.037-.064 5.958 5.958 0 01-1.38-2.202 5.196 5.196 0"
    " 01-.333-1.589 6.915 6.915 0 01.188-2.132c.45-1.484 1.309-2.648 2.577-3.493.282-.188"
    ".55-.334.802-.438.286-.12.573-.22.861-.304a.129.129 0 00.087-.087A6.016 6.016 0"
    " 015.635 2.31C6.315 1.464 7.132.846 8.086.457zm-.804 7.85a.848.848 0 00-1.473.842l1"
    ".694 2.965-1.688 2.848a.849.849 0 001.46.864l1.94-3.272a.849.849 0 00.007-.854l-1.94"
    '-3.393zm5.446 6.24a.849.849 0 000 1.695h4.848a.849.849 0 000-1.696h-4.848z"/></svg>'
)

#: Built lazily and cached — QSvgRenderer parses the document on construction.
_codex_renderers: dict[str, QSvgRenderer] = {}


def _codex_renderer(color: str) -> QSvgRenderer:
    renderer = _codex_renderers.get(color)
    if renderer is None:
        document = CODEX_SVG.replace("currentColor", color)
        renderer = QSvgRenderer(QByteArray(document.encode("utf-8")))
        _codex_renderers[color] = renderer
    return renderer


def _draw_clawd(painter: QPainter, rect: QRectF, color: QColor) -> None:
    """Draw the Clawd sprite to fill ``rect``'s width, centred vertically.

    Drawn as rectangles rather than a scaled bitmap so the mark stays sharp at
    any taskbar height, and with antialiasing off — smoothing pixel art is
    what makes it look like a smudge. Runs of set pixels are merged into one
    rectangle per run, which both cuts the draw calls and avoids the hairline
    seams that abutting rects leave at fractional scales.
    """
    columns = len(CLAWD_PIXELS[0])
    scale = rect.width() / columns
    height = scale * len(CLAWD_PIXELS)
    top = rect.top() + (rect.height() - height) / 2

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    for index, row in enumerate(CLAWD_PIXELS):
        y0 = round(top + index * scale)
        y1 = round(top + (index + 1) * scale)
        column = 0
        while column < columns:
            if row[column] != "#":
                column += 1
                continue
            start = column
            while column < columns and row[column] == "#":
                column += 1
            x0 = round(rect.left() + start * scale)
            x1 = round(rect.left() + column * scale)
            painter.drawRect(x0, y0, x1 - x0, y1 - y0)
    painter.restore()


def _draw_antigravity(painter: QPainter, rect: QRectF, dimmed: bool) -> None:
    """Draw an arch — two legs joined by a half circle — filling ``rect``."""
    stroke = rect.width() * ANTIGRAVITY_STROKE_RATIO
    inner = rect.adjusted(stroke / 2, stroke / 2, -stroke / 2, -stroke / 2)
    radius = inner.width() / 2
    path = QPainterPath(QPointF(inner.left(), inner.bottom()))
    path.lineTo(inner.left(), inner.top() + radius)
    path.arcTo(QRectF(inner.left(), inner.top(), inner.width(), inner.width()), 180, -180)
    path.lineTo(inner.right(), inner.bottom())

    gradient = QLinearGradient(rect.topLeft(), rect.topRight())
    for index, color in enumerate(ANTIGRAVITY_COLORS):
        gradient.setColorAt(index / (len(ANTIGRAVITY_COLORS) - 1), QColor(color))
    pen = QPen(gradient, stroke)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)

    painter.save()
    if dimmed:
        painter.setOpacity(0.5)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(pen)
    painter.drawPath(path)
    painter.restore()


def _draw_badge(painter: QPainter, rect: QRectF, letter: str, dimmed: bool) -> None:
    """Draw ``letter`` on a disc in the bottom-right corner of ``rect``.

    Two accounts of one vendor share a mark; the badge is what tells them
    apart without widening the widget.
    """
    size = rect.width() * BADGE_RATIO
    disc = QRectF(rect.right() - size, rect.bottom() - size, size, size)
    font = QFont()
    font.setPixelSize(max(1, round(size * BADGE_FONT_RATIO)))
    font.setBold(True)

    painter.save()
    if dimmed:
        painter.setOpacity(0.5)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(BADGE_FILL))
    painter.drawEllipse(disc)
    painter.setFont(font)
    painter.setPen(QColor(BADGE_TEXT))
    painter.drawText(disc, Qt.AlignmentFlag.AlignCenter, letter)
    painter.restore()


def draw_provider_mark(
    painter: QPainter,
    kind: str,
    rect: QRectF,
    dimmed: bool = False,
    badge: str | None = None,
) -> None:
    """Draw a provider's product mark inside ``rect`` (assumed square).

    ``kind`` is the vendor ("claude" | "codex" | "antigravity"), not the account name; an
    extra account of that vendor passes its ``badge`` letter on top.
    Unknown kinds draw nothing rather than raising — a missing mark is a
    cosmetic problem, and this runs inside paintEvent.
    """
    if kind == "claude":
        color = QColor(CLAUDE_COLOR)
        if dimmed:
            color.setAlpha(130)
        _draw_clawd(painter, rect, color)
    elif kind == "codex":
        painter.save()
        if dimmed:
            painter.setOpacity(0.5)
        _codex_renderer(CODEX_COLOR).render(painter, rect)
        painter.restore()
    elif kind == "antigravity":
        _draw_antigravity(painter, rect, dimmed)
    if badge:
        _draw_badge(painter, rect, badge, dimmed)
