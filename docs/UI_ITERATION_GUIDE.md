# Building custom UI by rendering, looking, and iterating

**Audience: a Claude session helping someone build a custom-drawn UI.** Written after
building an instrument-panel interface (brushed-metal panels, 14-segment LED readouts, a
polar CRT scope) in PySide6. The *method* here is toolkit-agnostic and is the part that
matters. The Qt specifics apply if you're on PySide6/PyQt; the traps section will save
you hours if you are.

---

## 1. The core loop: never guess at visuals

The single highest-leverage thing you can do is **render the UI to a PNG and actually
look at it** — then iterate. Not "write the widget and hope"; not "describe it to the
user and ask". Render, view the image, fix what's wrong, render again.

This works because you can read images. Treat that as a tight feedback loop, the same way
you'd treat running a test suite.

```python
# tools/preview_widget.py
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from myapp.ui.widgets.thing import Thing

app = QApplication([])
widget = Thing()
widget.resize(520, 320)

pixmap = QPixmap(widget.size())
pixmap.fill(QColor("#171313"))   # fill first: widgets are transparent by default
widget.render(pixmap)            # renders without ever showing a window
pixmap.save("preview.png")
```

Then read `preview.png`, and fix what you see. In the project this guide came from, that
loop caught, in order: text rendering as unreadable blocks, a label that vanished into a
gradient behind it, a bezel too bright to read against, and a trace so under-sampled the
peaks were being rounded off. **None of those were visible in the code.**

### Don't show the user the first render

Iterate 3-5 times yourself first. The first render is almost always wrong in some dumb
way. Fix the dumb things, *then* show the user — their attention is expensive, your
render loop is cheap.

---

## 2. Contact sheets beat single renders

Render several variants side by side in one image with captions underneath. You compare
in one glance instead of flipping between files, and the user gets a real choice instead
of a description.

```python
def contact_sheet(builders, size=430, gap=22, caption_height=44):
    """builders: list of (caption, callable returning a configured widget)"""
    sheet = QPixmap(size * len(builders) + gap * (len(builders) + 1),
                    size + caption_height + 20)
    sheet.fill(QColor("#171313"))
    painter = QPainter(sheet)
    painter.setRenderHint(QPainter.Antialiasing, True)

    for index, (caption, build) in enumerate(builders):
        widget = build()
        widget.resize(size, size)
        tile = QPixmap(size, size)
        tile.fill(QColor("#171313"))
        widget.render(tile)

        x = gap + index * (size + gap)
        painter.drawPixmap(x, 16, tile)
        painter.setFont(ui_font(11, letter_spacing=20))
        painter.setPen(QColor("#a2958c"))
        painter.drawText(x, size + 44, size, 20, Qt.AlignHCenter, caption.upper())
    painter.end()
    return sheet
```

This is how you answer "should it be A or B" — build both, render both, look.

---

## 3. Feed real logic with fake data

The most convincing mockups run the **real** backend over **synthetic** input. For the
scope in this project, the audio was synthesised but the constant-Q analysis behind the
trace was the production code — so the shapes on screen were exactly what would appear
live. That turns a mockup from "an artist's impression" into "a screenshot from the
future", and it catches real bugs early.

For a visual novel, the equivalent is: real dialogue-box widget, real text layout, real
character-name state — driven by a fake script with deliberately awkward cases:

```python
CASES = [
    ("short", "Yes."),
    ("typical", "I told you already — the west gate has been sealed since the flood."),
    ("longest plausible", "..." * 60),          # does it wrap? does it overflow?
    ("no speaker", None, "The wind picks up."), # nameplate hidden?
    ("long name", "Aurelia Vandermeer-Kaczmarek", "..."),
    ("CJK", "水無月", "……そう、ですか。"),          # different metrics entirely
]
```

Always include the degenerate cases in the sheet: empty, one character, absurdly long,
and a different script. UI breaks at the extremes, and the extremes are free to render.

---

## 4. Two render backends, and when to use each

| | offscreen | native |
|---|---|---|
| `QT_QPA_PLATFORM=offscreen` | yes | no |
| Needs a desktop session | no | yes |
| Font fidelity | **unreliable** | correct |
| Good for | fast iteration, CI, layout | anything with text, final checks |

Offscreen is faster and works headless, but **its font database is not the system one**.
It will silently substitute, and if you have registered a custom application font it may
pick *that* for everything (see trap 7). Any render where text matters should be verified
on the native platform at least once.

```python
import os
if "--offscreen" in sys.argv:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
```

For a live app, screenshot the real thing on a timer and quit:

```python
window.show()
def capture():
    window.grab().save("shot.png")
    window.close(); app.quit()
QTimer.singleShot(3000, capture)   # let timers/animations settle first
app.exec()
```

---

## 5. Anatomy of a custom-painted widget

Paint in **layers, back to front**, each in its own method. It keeps `paintEvent`
readable and lets you comment out one layer to see what it contributes.

```python
def paintEvent(self, event):
    painter = QPainter(self)
    painter.setRenderHint(QPainter.Antialiasing, True)

    self._draw_bezel(painter, ...)      # the physical housing
    self._draw_graticule(painter, ...)  # static reference marks
    self._draw_persistence(painter, ...)# ghosts of previous frames
    self._draw_trace(painter, ...)      # the live data
    self._draw_markers(painter, ...)    # annotations on top of the data
    self._draw_labels(painter, ...)     # legends
    self._draw_glass(painter, ...)      # reflection + vignette over everything
    painter.end()
```

The "glass" pass last is what sells a physical object: a soft highlight and an edge
vignette drawn *over* the content read as a surface in front of it.

### Effects without shaders

- **Glow / bloom** — downscale the layer, scale it back up smoothly, draw it underneath
  with `CompositionMode_Plus`. Far cheaper than a real blur and visually equivalent for
  emissive elements.
  ```python
  small = source.scaled(w // 7, h // 7, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
  glow = small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
  painter.setCompositionMode(QPainter.CompositionMode_Plus)
  painter.setOpacity(0.55)
  painter.drawPixmap(rect.adjusted(-4, -4, 4, 4), glow, QRectF(glow.rect()))
  ```
- **Bevel** — one light line along the top/left, one dark along the bottom/right. Two
  `drawLine` calls read as depth.
- **Brushed metal** — a vertical `QLinearGradient` plus 1px alternating light/dark
  hairlines every ~3px, clipped to the shape.
- **Engraved text** — draw the string twice: once in near-white at 1px offset *below*,
  once in a dark colour on top. Reads as cut into the surface.
- **Phosphor persistence** — keep the last N frames in a list, draw the older ones with
  decreasing alpha. Two lines of state, enormous character.

### Deriving masks with composition modes

`CompositionMode_DestinationOut` erases the destination wherever the source is opaque;
`DestinationIn` keeps only the intersection. That lets you compute shapes you can't
express directly. (Historical: the readouts are now drawn from geometry, see
`docs/ARCHITECTURE.md`, section 4. The technique still works for any inside-out asset.)
In this project the LED font was a *negative* face — every glyph paints
the whole character cell and knocks the lit segments *out* of it — so the lit segments
were recovered as set subtraction:

```python
painter.setPen(colour)
painter.drawText(target, flags, " " * cells)          # the all-off cell
painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
painter.setPen(QColor(0, 0, 0))
painter.drawText(target, flags, text)                 # minus the character
# what remains is exactly the segments this character lights
```

Whenever an asset is "inside out" relative to what you need, reach for this before
reaching for image editing.

---

## 6. Performance discipline

Custom painting is fast if you respect two rules.

**Cache anything that doesn't change per frame.** Static layers (bezels, graticules,
ghost layers, text that changes at 2 Hz) go into a `QPixmap` rebuilt only on resize or
content change:

```python
def _ghost_pixmap(self):
    if self._ghost_cache is None:
        self._ghost_cache = self._render_ghosts()   # invalidated in resizeEvent
    return self._ghost_cache
```

**Batch draw calls by brush.** Thousands of small rectangles are fine *if* you group
them. Set the brush once per colour and issue one call:

```python
by_colour = {}
for cell in cells:
    by_colour.setdefault(colour_for(cell).rgb(), []).append(cell.rect)

painter.setPen(Qt.NoPen)
for rgb, rects in by_colour.items():
    painter.setBrush(QColor.fromRgb(rgb))
    painter.drawRects(rects)        # guard: empty list can crash, see trap 4
```

A 31-band × 26-segment meter (806 rectangles) costs ~0.2 ms this way and would cost
milliseconds as 806 individual `fillRect` calls.

**Measure, don't assume.** A 20-iteration timing loop takes seconds to write and
routinely overturns intuition. In this project, raising the analysis resolution 2× was
assumed expensive and measured *free* — the naive assumption would have shipped a visibly
worse display for no reason.

---

## 7. PySide6 traps that cost real time

Every one of these was hit while building this UI. Several present as **segfaults in an
unrelated thread**, which makes them brutal to diagnose without knowing the pattern.

1. **Never mutate the QFont from `painter.font()`.**
   ```python
   font = painter.font(); font.setPixelSize(9)   # CRASH — corrupts painter state
   painter.setFont(build_a_fresh_font(9))        # correct
   ```
   Symptom: access violation, often reported inside a *different* thread.

2. **Keep a reference to anything a Qt object writes into.**
   ```python
   buffer = QBuffer(QByteArray())   # the QByteArray is GC'd immediately -> crash
   storage = QByteArray(); buffer = QBuffer(storage)   # correct
   ```

3. **`@dataclass` cannot take a QColor default.** Python rejects mutable defaults:
   ```python
   colour: QColor = field(default_factory=lambda: QColor("#8d7f79"))
   ```

4. **Guard empty sequences passed to `drawRects` / `drawLines` / `drawPolygon`.**

5. **Prefer layouts to manual `setParent` + geometry.** Manually parenting a widget and
   positioning it in `resizeEvent` caused a garbage-collection crash; a plain
   `QVBoxLayout` with margins fixed it and was less code.

6. **Don't hold numpy views over `QImage.constBits()`** beyond the image's lifetime, and
   prefer a metrics-based answer to scanning pixels at all. `QFontMetricsF.tightBoundingRect`
   replaced a pixel scan and was both faster and more robust.

7. **Registering an application font can hijack your default font.** After
   `QFontDatabase.addApplicationFont`, an unresolvable family name may fall back to *your*
   font — and families sorting early alphabetically (a name starting with a digit, say)
   win. Every label in the app silently became LED blocks. Fix: resolve the UI family
   explicitly and never let the fallback chain reach the decorative font.
   ```python
   available = QFontDatabase.families()
   family = next((n for n in ("Segoe UI", "Tahoma", "Arial") if n in available), None)
   if family is None:
       family = next(n for n in available if n != DECORATIVE_FAMILY)
   app.setFont(QFont(family))
   ```

8. **Debug crashes with `python -X faulthandler`.** It prints a Python traceback per
   thread on an access violation. Then bisect by rendering each custom widget alone in a
   throwaway script — the crash localises in minutes instead of hours.

---

## 8. Keeping a design coherent

Put every colour, font and metric in one module and import it everywhere. If a widget
hard-codes `#3a3330`, the design has already started drifting.

```python
@dataclass(frozen=True)
class Palette:
    accent: Colours
    panel: QColor = field(default_factory=lambda: QColor("#262120"))
    label: QColor = field(default_factory=lambda: QColor("#c9bdb5"))
    label_dim: QColor = field(default_factory=lambda: QColor("#8b807a"))
    # ...

def ui_font(pixel_size=12, bold=False, letter_spacing=0.0) -> QFont: ...
def stylesheet(palette: Palette) -> str: ...   # QSS for the stock controls
```

Custom-painted widgets take the palette by constructor argument; stock Qt controls get
styled by one generated stylesheet. Two mechanisms, one source of truth.

### The contrast check you will otherwise forget

A label rendered on a **gradient** can be perfectly readable at the top of a panel and
invisible two thirds of the way down. This happened here: a panel's metal highlight band
was the same value as the label colour, so exactly the first row of every panel vanished.

Whenever text sits on a gradient, render it and look at *every* text position, not just
the one you were working on. Or side-step it: keep text-bearing surfaces low-contrast and
reserve bright gradients for trim that carries no text.

---

## 9. A workable order of operations

1. **Palette and fonts first.** Ten minutes, and everything after is consistent.
2. **One widget, rendered alone, iterated to good.** Do not build five half-widgets.
3. **Contact-sheet the states** — empty, typical, extreme, error. Fix what breaks.
4. **Assemble the screen**, render whole, fix layout and contrast.
5. **Screenshot the running app natively** — fonts and DPI only tell the truth here.
6. **Then** show the user, with variants where a real choice exists.

Keep every preview script in `tools/`. They cost nothing to keep and you *will* want to
re-render after a palette change six weeks later. Name them predictably
(`preview_scope.py`, `preview_ui.py`, `screenshot_app.py`) and give each a
`--help`-worthy docstring.

---

## 10. If you're not on Qt

The method survives the toolkit; only the rendering call changes.

- **Ren'Py** — `renpy.screenshot(path)` from a console/script, or run a scripted sequence
  that steps through screens and captures each. Contact-sheet by compositing the PNGs
  afterwards with Pillow.
- **Pygame / raw SDL** — `pygame.image.save(surface, path)`; the whole "render, look,
  iterate" loop is identical and there's no window needed with the dummy video driver.
- **Web / Electron** — Playwright screenshots at fixed viewport sizes.
- **Anything else** — if it can rasterise to a file, you can iterate this way.

The two rules that carry across all of them: **look at the output rather than reasoning
about it**, and **render the awkward cases, not just the happy one**.
