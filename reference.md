# aibrush, the calls you need (engine names are Russian; coordinates in px, x right, y down, origin top-left)

Already defined for you: `х` (the canvas, Холст), `W`, `H` (its size), `Кисть`, `Краска`, `жест`, `путь_с_нажимом`,
`нажим_вдоль`, `тычок`, `ломаная`, `смешать_srgb`, `np`, `math`, `random`. Do not create a canvas and do not save
files. You need no `import`: `import math`, `import random` and `import numpy as np` do nothing, any other import
gets the piece refused. Maths comes from `np` or `math` (`np.sin`, `np.cos`, `np.pi`, `np.linspace`), variation from
the stroke seeds. To pick one of several colours take it by index, `cols[np.random.randint(len(cols))]`:
`np.random.choice` fails on a list of colours. Every coordinate must be a finite number: the engine refuses a stroke
with NaN or None in its points, and the piece stops there with an error.

## A stroke
`х.мазок(points, colour, brush, слой='name', сид=N, нагрузка=..., ровно=..., касание=..., мешать_ниже=False)`
- `points`: `жест([[x0, y0], [x1, y1], ...], width_px, end, сид=N, нажим=0.65)` builds a hand path through the
  control points (a curve, 2 or more points). `end`: `'остановка'` (blunt stop), `'подъём'` (lifts, tapered end),
  `'отрыв'` (torn off, full-width end), `'смахивание'` (flicked sideways). `нажим` 0–1 is the pressure.
  Straight hand lines with corners: `ломаная([(x, y, нажим, 0), ...])`. A dab is also a set of points:
  `х.мазок(тычок(x, y, нажим, angle_deg), colour, brush, ...)`. `жест` needs at least two different points: a dot,
  a highlight or a round spot is a `тычок`, never a gesture from a point to itself.
- `colour`: `(r, g, b)` sRGB 0–255; or a list of colours laid side by side on the brush `[(rgb, share), ...]`;
  or `Краска((r, g, b), 'кроющая' | 'полукроющая' | 'прозрачная' | 'лессировочная')` (opaque, semi, transparent, glaze);
  or `None`, which is no paint at all: only with `нагрузка=0`, for a wiped soft brush that blends what is wet.
  Paint cannot be erased or cleared: to correct a part, paint over it in the right colour.
  `смешать_srgb(a, b, t)` mixes two rgb.
- `brush`: a `Кисть` (below). `сид`: any integer, gives this stroke its own repeatable randomness; use a new one per stroke.
- `нагрузка` (paint load): `'протирка'` 0.10 (scrub), `'обычная'` 0.28, `'пастозная'` 0.90 (impasto), `'сухая'`
  (dry brush, broken), or a number 0.05–1.0. `ровно=0.4` levels the furrows for a flat fill. `касание=0` turns a
  flat brush on its edge for a thin line (1–2 mm). `мешать_ниже=True` also mixes with wet paint of lower layers.
- Returns the stroke's box and measures (`о.цвет`, `о.закрыто`, `о.ширина`) or None if nothing was laid.

## Brushes
`к = Кисть.из_файла('пресеты/NAME.json', ширина=PX)`; optional fields as keywords, e.g. `разброс_тона=0.3`
(calmer tone, default 1 = visible variation between hairs). `к.вытереть()` wipes it: a brush remembers the paint
it picked up from the canvas until wiped. Presets (default width in px):
| preset | what | for |
|---|---|---|
| `плоская` | flat bristle, 48 | masses, fills, broad strokes; overlapping passes merge; on its edge (`касание=0`) a thin line |
| `плоская_узкая` | flat with a point, 14 | lines and marks 3–16 px |
| `круглая` | round bristle, 20 | dots, round touches, lines; width follows pressure |
| `мягкая` | soft sable, 48, feathered edge | shadows, soft edges; with `нагрузка=0` and colour None it blends what is wet |
| `сухая` | half-dry flat, 36 | dry brush, scumble (with `нагрузка='сухая'`) |
| `лайнер` | long soft hair 2–4 | even thin lines, about 300 px of paint per stroke |
| `веерная` | fan, 80 | grass, foliage, hair, fur: one stroke lays 5–14 thin lines |
| `растрёпанная` | worn ragged flat, 48 | bark, dry grass, foliage clumps: broken bands with gaps |
| `мастихин` | palette knife, 44 | impasto planes, smearing and scraping wet paint, ridges |
Use widths from about 6 px (details) to 120 px (sky, water); the canvas is W × H px at 8 px per mm.

## Layers, wet and dry
Each stroke names a layer (`слой='sky'`); a new name goes on top. A stroke mixes only with WET paint in its own
layer; on dry paint or in another layer it lies clean. Nothing dries by itself: `х.подсушить(1.0)` dries everything
(or `область=(x0, y0, x1, y1)` a region; `х.подсушить(0.5)` half). Dry the underpainting before glazes and details.
Trial and undo: `с = х.снимок()` ... `х.откатить(с)`.

## Looking closely
`look(x0, y0, x1, y1)` at the end of a piece asks for a close view next turn: that part of the canvas enlarged,
with lines that carry canvas coordinates in px. Paint a window, a trunk or an edge from the close view, not from
the whole picture, where they are a few pixels. The part should be 120 to 400 px wide.

## Paint on the brush
Normally the brush is full on every stroke. `к.набрать((r, g, b), 0.6)` loads a measured amount so the stroke runs
out towards its end; `к.хватит(...)` says how far it reaches. Only a brush loaded this way paints with `None` as the
stroke's colour, and the brush stays the third argument: `х.мазок(points, None, к, слой=...)`. Mixtures: a list of
colours on one brush gives streaks (`раскладка='полосы'`), `раскладка='намешано'` mixes them into one.

## Palette by name
`х.палитра({'ochre light': (214, 168, 96), 'umber': (70, 55, 40)})`, then the name is a stroke's colour:
`х.мазок(points, 'ochre light', к, ...)`. A name works only there. Anywhere else (`смешать_srgb`, `Краска`,
`к.набрать`) take the colour itself, with square brackets: `х.палитра['ochre light']`.

## Example piece (a sky in two passes, then a horizon line)
```python
к = Кисть.из_файла('пресеты/плоская.json', ширина=110, разброс_тона=0.4)
for i, y in enumerate(range(40, 260, 44)):                      # overlapping horizontal passes, past the edges
    col = смешать_srgb((238, 196, 150), (120, 140, 185), y / 260)
    х.мазок(жест([[-60, y], [W / 2, y + 4], [W + 60, y]], 110, 'отрыв', сид=100 + i, нажим=0.7),
            col, к, слой='sky', сид=100 + i, нагрузка=0.45, ровно=0.3)
к.вытереть()
л = Кисть.из_файла('пресеты/плоская.json', ширина=10)
х.мазок(жест([[0, 300], [W, 302]], 10, 'остановка', сид=200, нажим=0.8), (40, 50, 60), л, слой='shore',
        сид=200, нагрузка='обычная', касание=0)
```
