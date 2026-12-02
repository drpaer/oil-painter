#!/usr/bin/env python3
"""A checked SVG as a list of shapes in canvas pixels, for the painter to read:
    svg_shapes.py picture.svg PICTURE_W PICTURE_H [CANVAS_W] > shapes.txt

Written for SVGs from baidu/Unlimited-SVG, which draws the picture in the middle of a square: PICTURE_W and
PICTURE_H (the original picture's pixels) say which part of the square is the picture. Check a model-written SVG
for scripts and outside references before you render it anywhere; this script only parses it. The list is text for painter.py's --shapes: each shape with its name (the SVG's own group and gradient
names), colour, box and a short outline, back to front, in the canvas's pixels (CANVAS_W wide, default 800).
Standard library only; the SVG is parsed, never rendered or run.
"""
import math
import re
import sys
from xml.etree import ElementTree as ET

NS = '{http://www.w3.org/2000/svg}'
XLINK = '{http://www.w3.org/1999/xlink}'
NUM = r'[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?'
I = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m, n):
    """The transform that applies n first, then m."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D, a * E + c * F + e, b * E + d * F + f)


def apply(m, p):
    a, b, c, d, e, f = m
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


def transform(text):
    m = I
    for name, inside in re.findall(r'(\w+)\s*\(([^)]*)\)', text or ''):
        v = [float(x) for x in re.findall(NUM, inside)]
        if name == 'translate':
            n = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == 'scale':
            n = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == 'rotate':
            c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            n = (c, s, -s, c, 0, 0)
            if len(v) == 3:
                n = mul(mul((1, 0, 0, 1, v[1], v[2]), n), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == 'matrix' and len(v) == 6:
            n = tuple(v)
        else:
            continue
        m = mul(m, n)
    return m


def subpaths(d, steps=8):
    """Path data as a list of (points, closed). Curves become short straight pieces; an arc becomes one line."""
    toks = re.findall(r'[MmLlHhVvCcSsQqTtAaZz]|' + NUM, d)
    out, pts, cur, start, cmd, ctrl, ctrl_kind, i = [], [], (0.0, 0.0), (0.0, 0.0), None, None, None, 0

    def take(n):
        nonlocal i
        v = [float(t) for t in toks[i:i + n]]
        i += n
        return v

    def curve(p):          # p: control points after the current point, absolute
        q = [cur] + p
        for s in range(1, steps + 1):
            t = s / steps
            if len(q) == 3:
                w = ((1 - t) ** 2, 2 * (1 - t) * t, t ** 2)
            else:
                w = ((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t ** 2, t ** 3)
            pts.append((sum(a * b[0] for a, b in zip(w, q)), sum(a * b[1] for a, b in zip(w, q))))

    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            if cmd in 'Zz':
                if pts:
                    out.append((pts, True))
                pts, cur, ctrl = [], start, None
                continue
        if cmd is None:
            break
        rel, c = cmd.islower(), cmd.upper()
        ox, oy = cur if rel else (0.0, 0.0)
        if c != 'M' and not pts:      # drawing on after a closed subpath starts from its first point
            pts = [cur]
        if c == 'M':
            x, y = take(2)
            if pts:
                out.append((pts, False))
            cur = start = (x + ox, y + oy)
            pts, ctrl = [cur], None
            cmd = 'l' if rel else 'L'
        elif c == 'L':
            x, y = take(2)
            cur = (x + ox, y + oy)
            pts.append(cur)
            ctrl = None
        elif c == 'H':
            cur = (take(1)[0] + ox, cur[1])
            pts.append(cur)
            ctrl = None
        elif c == 'V':
            cur = (cur[0], take(1)[0] + oy)
            pts.append(cur)
            ctrl = None
        elif c in 'CSQT':
            n = {'C': 6, 'S': 4, 'Q': 4, 'T': 2}[c]
            v = take(n)
            p = [(v[k] + ox, v[k + 1] + oy) for k in range(0, n, 2)]
            mirror = (2 * cur[0] - ctrl[0], 2 * cur[1] - ctrl[1]) if ctrl else cur
            if c == 'S':
                p = [mirror if ctrl and ctrl_kind == 'C' else cur] + p
            elif c == 'T':
                p = [mirror if ctrl and ctrl_kind == 'Q' else cur] + p
            curve(p)
            ctrl, ctrl_kind = p[-2], ('C' if c in 'CS' else 'Q')
            cur = p[-1]
        elif c == 'A':
            v = take(7)
            cur = (v[5] + ox, v[6] + oy)
            pts.append(cur)
            ctrl = None
    if pts:
        out.append((pts, False))
    return [(p, closed) for p, closed in out if len(p) >= 2]


def colour(text):
    text = (text or '').strip()
    m = re.fullmatch(r'#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})', text)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:
        h = ''.join(ch * 2 for ch in h)
    return tuple(int(h[k:k + 2], 16) for k in (0, 2, 4))


def collect(el, m, style, group, out, defs):
    """Walk the drawing in paint order. out gets ('shape', group, style, tag, [(points, closed)]) and
    ('use', group, name, [shapes])."""
    tag = el.tag.replace(NS, '')
    if tag == 'defs':
        return
    st = dict(style)
    for k in ('fill', 'stroke', 'stroke-width'):
        if k in el.attrib:
            st[k] = el.attrib[k]
    st['opacity'] = st.get('opacity', 1.0) * float(el.get('opacity', 1))
    m = mul(m, transform(el.get('transform')))
    if tag in ('g', 'svg'):
        for child in el:
            collect(child, m, st, el.get('id') or group, out, defs)
    elif tag == 'use':
        name = (el.get('href') or el.get(XLINK + 'href') or '#')[1:]
        if name in defs:
            inner = []
            collect(defs[name], m, st, name, inner, defs)
            out.append(('use', group, name, [s for s in inner if s[0] == 'shape']))
    else:
        if tag == 'path':
            subs = subpaths(el.get('d', ''))
        elif tag in ('circle', 'ellipse'):
            cx, cy = float(el.get('cx', 0)), float(el.get('cy', 0))
            rx = float(el.get('r', el.get('rx', 0)))
            ry = float(el.get('r', el.get('ry', 0)))
            subs = [([(cx + rx * math.cos(a * math.pi / 12), cy + ry * math.sin(a * math.pi / 12)) for a in range(24)], True)]
        elif tag == 'rect':
            x, y, w, h = (float(el.get(k, 0)) for k in ('x', 'y', 'width', 'height'))
            subs = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
        elif tag in ('polygon', 'polyline'):
            v = [float(t) for t in re.findall(NUM, el.get('points', ''))]
            subs = [([(v[k], v[k + 1]) for k in range(0, len(v) - 1, 2)], tag == 'polygon')]
        elif tag == 'line':
            subs = [([(float(el.get('x1', 0)), float(el.get('y1', 0))), (float(el.get('x2', 0)), float(el.get('y2', 0)))], False)]
        else:
            return
        subs = [([apply(m, p) for p in pts], closed) for pts, closed in subs if pts]
        if subs:
            out.append(('shape', group, st, tag, subs))


def simplify(pts, most):
    """Fewer points along the same line: drop the point that matters least until `most` are left."""
    pts = [p for k, p in enumerate(pts) if k == 0 or p != pts[k - 1]]

    def off(a, b, c):       # distance of b from the line a-c
        dx, dy = c[0] - a[0], c[1] - a[1]
        n = math.hypot(dx, dy)
        return math.hypot(b[0] - a[0], b[1] - a[1]) if n == 0 else abs(dx * (a[1] - b[1]) - dy * (a[0] - b[0])) / n
    while len(pts) > most:
        k = min(range(1, len(pts) - 1), key=lambda j: off(pts[j - 1], pts[j], pts[j + 1]))
        del pts[k]
    return pts


def box(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def main():
    svg, pw, ph = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    W = int(sys.argv[4]) if len(sys.argv) > 4 else 800
    H = round(W * ph / pw)
    root = ET.parse(svg).getroot()
    vb = [float(t) for t in re.findall(NUM, root.get('viewBox', '0 0 1024 1024'))]
    fit = min(vb[2] / pw, vb[3] / ph)
    ox, oy = vb[0] + (vb[2] - pw * fit) / 2, vb[1] + (vb[3] - ph * fit) / 2
    to_canvas = (W / (pw * fit), 0, 0, H / (ph * fit), -ox * W / (pw * fit), -oy * H / (ph * fit))

    defs, grads = {}, {}
    for el in root.iter():
        if el.get('id'):
            defs[el.get('id')] = el
        if el.tag.replace(NS, '') in ('linearGradient', 'radialGradient'):
            grads[el.get('id')] = [c for c in (colour(s.get('stop-color')) for s in el if s.tag.replace(NS, '') == 'stop') if c]

    def paint(text):
        """(name or '', words for the colour) of a fill or stroke value."""
        text = (text or '').strip()
        m = re.fullmatch(r'url\(#([^)]+)\)', text)
        if m and grads.get(m.group(1)):
            stops = grads[m.group(1)]
            return m.group(1), (f'{rgb(stops[0])} to {rgb(stops[-1])}' if stops[0] != stops[-1] else rgb(stops[0]))
        c = colour(text)
        return '', (rgb(c) if c else '')

    def rgb(c):
        return '(%d,%d,%d)' % c

    def xy(p):
        return f'{round(p[0])},{round(p[1])}'

    def describe(shape, most=8, brief=False):
        """One shape as words: (name, text). brief: a part of a reused drawing, without its points."""
        _, _, st, tag, subs = shape
        allp = [p for pts, _ in subs for p in pts]
        x0, y0, x1, y1 = box(allp)
        faint = ', faint' if st.get('opacity', 1) < 0.5 else ''
        fill_name, fill = paint(st.get('fill', '#000000')) if st.get('fill', '') != 'none' else ('', '')
        if tag in ('circle', 'ellipse'):
            return fill_name, f'round, centre {xy(((x0 + x1) / 2, (y0 + y1) / 2))}, {round(x1 - x0)} wide, {round(y1 - y0)} high, {fill}{faint}'
        if not fill:                                    # lines only
            _, stroke = paint(st.get('stroke'))
            width = max(1, round(float(st.get('stroke-width', 1)) * to_canvas[0]))
            if brief:
                return '', f'{len(subs)} thin lines {stroke}'
            if len(subs) > 3:
                return '', f'{len(subs)} thin lines {stroke}, {width} px wide{faint}, inside {xy((x0, y0))} to {xy((x1, y1))}'
            lines = '; '.join(' '.join(xy(p) for p in simplify(list(pts), 7)) for pts, _ in subs)
            return '', f'line {stroke}, {width} px wide{faint}: {lines}'
        if len(subs) > 3:                               # many small patches in one colour
            if brief:
                return fill_name, f'{len(subs)} small patches {fill}'
            centres = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in (box(pts) for pts, _ in subs)]
            shown = ' '.join(xy(c) for c in centres[:10]) + (' …' if len(centres) > 10 else '')
            return fill_name, f'{len(subs)} small patches {fill}{faint}, at {shown}'
        if x1 - x0 < 4 and y1 - y0 < 4:
            return fill_name, f'dot {fill}{faint} at {xy(((x0 + x1) / 2, (y0 + y1) / 2))}'
        biggest = max(subs, key=lambda s: (box(s[0])[2] - box(s[0])[0]) * (box(s[0])[3] - box(s[0])[1]))[0]
        if brief:
            return fill_name, f'{fill}, box {xy((x0, y0))} to {xy((x1, y1))}, top at {xy(min(biggest, key=lambda q: q[1]))}'
        if x1 - x0 < 14 and y1 - y0 < 14:               # too small for its outline to matter
            return fill_name, f'{fill}{faint}, box {xy((x0, y0))} to {xy((x1, y1))}'
        outline = ' '.join(xy(p) for p in simplify(list(biggest), most))
        return fill_name, f'{fill}{faint}, box {xy((x0, y0))} to {xy((x1, y1))}, outline {outline}'

    items = []
    collect(root, to_canvas, {}, '', items, defs)
    lines, group, k = [], None, 0
    while k < len(items):
        it = items[k]
        if it[1] != group:
            group = it[1]
            lines.append(f'\n{group or "other"}:')
        if it[0] == 'shape':
            name, text = describe(it)
            lines.append(f'- {name + ": " if name else ""}{text}')
            k += 1
            continue
        # a run of the same reused drawing: small ones on one line, large ones one by one
        run = []
        while k < len(items) and items[k][0] == 'use' and items[k][2] == it[2] and items[k][1] == it[1]:
            run.append(items[k])
            k += 1
        boxes = [box([p for s in u[3] for pts, _ in s[4] for p in pts]) for u in run]
        if all((b[2] - b[0]) * (b[3] - b[1]) < 2500 for b in boxes):
            filled = [s for s in run[0][3] if s[2].get('fill', '') != 'none']
            _, fill = paint(filled[0][2].get('fill', '#000000')) if filled else ('', '')
            sizes = f'about {round(sum(b[2] - b[0] for b in boxes) / len(boxes))} wide and {round(sum(b[3] - b[1] for b in boxes) / len(boxes))} high'
            lines.append(f'- {len(run)} × {it[2]}: small patches {fill}, each {sizes}, at ' + ' '.join(xy(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)) for b in boxes))
            continue
        for u, b in zip(run, boxes):
            faint = ' (faint)' if u[3] and u[3][0][2].get('opacity', 1) < 0.5 else ''
            parts = []
            for s in u[3]:
                name, text = describe(s, brief=True)
                parts.append(f'{name + " " if name else ""}{text}')
            lines.append(f'- {it[2]}{faint}, box {xy((b[0], b[1]))} to {xy((b[2], b[3]))}: ' + '; '.join(parts))

    print(f"""## The motif as shapes
The motif is a vector drawing, and here are its shapes as text, measured in your canvas's pixels (x from 0 at the left
to {W}, y from 0 at the top to {H}). They are listed back to front: what comes first lies behind what comes later, so
this is also a good order to paint in. Each shape has its colours as (r, g, b), its box as "x,y to x,y" (left top to
right bottom) and points along its outline as x,y. Use these numbers to put every thing where it belongs and at its
size. Do not draw the outlines as lines: fill a shape with strokes that follow its form, and let small marks stay
small.""")
    print('\n'.join(lines))


main()
