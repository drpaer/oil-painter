#!/usr/bin/env python3
"""aibrush painter loop: a local vision model paints one canvas in oil, turn by turn, through llama-server.
    painter.py --out DIR --subject "..." [--turns 40] [--size 800x600] [--port 8094] [--think] [--max-tokens 2500]
               [--reference PICTURE] [--shapes FILE]
The brush engine is aibrush (github.com/neokrasav4ik/aibrush), expected in ~/aibrush/src or where AIBRUSH_SRC points.
Turn 0 asks for a plan in words. Every later turn sends the canvas (PNG, image first, then the text) and gets one
Python piece back, which runs here on the shared canvas with a timeout; errors and prints go back to the model.
A piece is checked as parsed code before it runs (gate): no private names, no file calls, no modules but the cut-down
np, math and random. That is a filter, not a sandbox (AUDIT.md).
With --reference the painter paints from a picture, the motif: the canvas takes its proportions, each turn shows the
canvas first, then the motif, then the close view of both, and the painter writes what differs before it paints.
Records per turn (turns.jsonl, summary.md): wall time of the model call and of the code, prompt and answer tokens
from llama-server's timings, strokes laid. Writes turn_NNN.png, final.png, рельеф.npy and рельеф.png (paint
height), лист.jsonl (the engine's own stroke journal, replayable) and лист.npz (the canvas)."""
import argparse, ast, base64, contextlib, io, json, math, os, random, re, signal, sys, time, traceback, types, urllib.request

START = os.getcwd()                    # paths on the command line are taken from here, not from the engine's folder
ENGINE = os.path.join(os.environ.get('AIBRUSH_SRC') or os.path.expanduser('~/aibrush/src'), 'движок')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ENGINE)
os.chdir(ENGINE)                       # presets as 'пресеты/имя.json', as in the engine's own examples
import numpy as np
from PIL import Image, ImageDraw
from кисть import Холст, Кисть, Краска, жест, путь_с_нажимом, нажим_вдоль, тычок, ломаная, смешать_srgb

ap = argparse.ArgumentParser()
ap.add_argument('--out', required=True)
ap.add_argument('--subject', required=True)
ap.add_argument('--turns', type=int, default=40)
ap.add_argument('--size', default=None, help='WxH in px; default 800x600, or the motif\'s proportions at 800 wide')
ap.add_argument('--shapes', default='', metavar='FILE',
                help='text added to the painter\'s instructions: the motif as a list of shapes in canvas pixels '
                     '(from svg_shapes.py, when the motif is a vector drawing)')
ap.add_argument('--reference', default='', metavar='PICTURE',
                help='a picture to paint from (absolute path). Each turn the painter sees its canvas, then the motif, '
                     'then the close view of both, writes what differs, and paints that; ref(x, y) reads a colour from it')
ap.add_argument('--port', type=int, default=8094)
ap.add_argument('--think', action='store_true')
ap.add_argument('--max-tokens', type=int, default=2500)
ap.add_argument('--exec-timeout', type=int, default=600)
ap.add_argument('--model-name', default='')
ap.add_argument('--close-view', choices=('on', 'off'), default='on',
                help='send a second picture each turn: one part of the canvas enlarged, with canvas coordinates on it. '
                     'The painter chooses the part with look(x0, y0, x1, y1); otherwise it is where the last piece painted')
ap.add_argument('--keep-masses', type=int, default=40, metavar='PERCENT',
                help='after the first third of the turns a piece that changes more than this share of the canvas is undone '
                     '(the first free painting was buried under late whole-canvas passes); 0 turns it off')
ap.add_argument('--keep-detail', type=int, default=5, metavar='PERCENT',
                help='after the first third of the turns a piece that lowers the picture\'s edge energy (mean gradient) by '
                     'more than this is undone: it wiped out detail. Measured on both free runs of 2026-11-30: building turns '
                     'never lower it, the haze passes that buried the pictures lower it by 6 to 37 percent; 0 turns it off')
args = ap.parse_args()
for _name in ('out', 'reference', 'shapes'):
    if getattr(args, _name):
        setattr(args, _name, os.path.join(START, getattr(args, _name)))
MOTIF = Image.open(args.reference).convert('RGB') if args.reference else None
if args.size:
    W, H = map(int, args.size.lower().split('x'))
elif MOTIF is not None:
    W, H = 800, round(800 * MOTIF.height / MOTIF.width)
else:
    W, H = 800, 600
OUT = os.path.abspath(args.out)
os.makedirs(OUT, exist_ok=True)
REF = open(os.path.join(HERE, 'reference.md'), encoding='utf-8').read()
MOTIF_PATH, motif_b64, MOTIF_A = os.path.join(OUT, 'reference.png'), None, None
if MOTIF is not None:
    MOTIF = MOTIF.resize((W, H), Image.LANCZOS)          # the motif at the canvas's size: one point, one place in both
    MOTIF.save(MOTIF_PATH)
    MOTIF_A = np.asarray(MOTIF, dtype=float)
    _b = io.BytesIO(); MOTIF.save(_b, format='PNG'); motif_b64 = base64.b64encode(_b.getvalue()).decode()
    REF += ("\n## Painting from a motif\n"
            "A picture is given as your motif. Each turn you see your canvas first, then the motif, in the same proportions: "
            "a point (x, y) on your canvas is the same place in the motif. `ref(x, y)` gives the motif's colour at that point "
            "as `(r, g, b)`: read the colour of a thing's light side and of its shadow side and mix from those, as a painter "
            "looks at the motif before each mixture. At most 40 readings in a piece: do not copy the motif point by point.\n")
SHAPES = open(args.shapes, encoding='utf-8').read().strip() if args.shapes else ''
if SHAPES:
    REF += "\n" + SHAPES + "\n"

SYSTEM = (
    "You are a painter working in oil through a Python painting engine. You decide every stroke yourself: "
    "form, light, edge, accent. Different things are painted differently: brush, direction, thickness, number of "
    "strokes. Work broad to fine: ground and big masses first with wide brushes, then the main forms, then edges "
    "and accents with small brushes. Do not build an automaton that compares the canvas to a target; do not paint "
    "pixels. Look at the canvas you are shown, judge it honestly, and continue.\n\n" + REF)

х = Холст(W, H, грунт=(150, 141, 126), px_на_мм=8.0, журнал=os.path.join(OUT, 'лист.jsonl'))
strokes = {'n': 0}
try:
    _мазок = х.мазок
    def _счёт(*a, **k):
        strokes['n'] += 1
        return _мазок(*a, **k)
    х.мазок = _счёт
except Exception:
    pass
NS = {'__builtins__': None, 'х': х, 'W': W, 'H': H, 'Кисть': Кисть, 'Краска': Краска, 'жест': жест, 'путь_с_нажимом': путь_с_нажимом,
      'нажим_вдоль': нажим_вдоль, 'тычок': тычок, 'ломаная': ломаная, 'смешать_srgb': смешать_srgb}      # np, math, random and the builtins: below, at the gate


def chat(messages, max_tokens):
    body = {"messages": messages, "temperature": 0.4, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": bool(args.think)}}
    t0 = time.time()
    r = urllib.request.urlopen(urllib.request.Request(
        f"http://127.0.0.1:{args.port}/v1/chat/completions", json.dumps(body).encode(),
        {"Content-Type": "application/json"}), timeout=3600)
    d = json.load(r)
    m = d["choices"][0]["message"]
    text = (m.get("content") or "").strip()
    tm = d.get("timings", {})
    return text, tm, time.time() - t0


def canvas_png(path, max_w=800):
    х.png(path)
    im = Image.open(path).convert('RGB')
    if im.width > max_w:
        im = im.resize((max_w, round(im.height * max_w / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return base64.b64encode(buf.getvalue()).decode()


class Timeout(BaseException):          # not an Exception: a piece's own `except Exception` must not swallow the limit
    pass


def run_code(code):
    """Runs a piece (the gate's code object, or text that does not parse) and has the engine compute its strokes,
    both inside the time limit. Returns what it printed, the piece's own error, the reason the whole piece must be
    undone (the engine rejected a stroke, or the limit was reached) and the seconds it took."""
    def alarm(*_):
        raise Timeout()
    signal.signal(signal.SIGALRM, alarm)
    buf = io.StringIO()
    err = undo = ''
    t0 = time.time()
    signal.alarm(args.exec_timeout)
    try:
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                exec(compile(code, '<turn>', 'exec') if isinstance(code, str) else code, NS)   # NS: see gate
        except Exception:
            err = traceback.format_exc(limit=4)
        try:
            х.картинка()                  # the engine computes strokes lazily: force it now, inside this turn and its limit
        except Exception:
            undo = "The engine rejected one of the strokes, so the whole piece was undone:\n" + traceback.format_exc(limit=3)
    except Timeout:
        undo = f"The piece ran longer than {args.exec_timeout} s and was stopped, so the whole piece was undone."
    finally:
        signal.alarm(0)
    return buf.getvalue(), err, undo, time.time() - t0


def first_code_block(text):
    """The first fenced block; a block the answer cap cut off (no closing fence) counts too, flagged."""
    m = re.search(r"```[A-Za-z0-9_+-]*[ \t]*\r?\n(.*?)```", text, re.S)
    if m:
        return m.group(1), False
    m = re.search(r"```[A-Za-z0-9_+-]*[ \t]*\r?\n(.*)$", text, re.S)
    return (m.group(1), True) if m else (None, False)


SAFE_BUILTINS = {k: __builtins__[k] if isinstance(__builtins__, dict) else getattr(__builtins__, k)
                 for k in ("abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter", "float", "int", "isinstance",
                           "len", "list", "map", "max", "min", "pow", "print", "range", "reversed", "round", "set", "sorted",
                           "str", "sum", "tuple", "zip", "True", "False", "None", "Exception", "ValueError", "KeyError",
                           "TypeError", "AttributeError", "RuntimeError", "StopIteration", "ZeroDivisionError")}


def longest_parsable(code):
    """A cut-off piece: drop lines from the end until the rest compiles, so the complete strokes still run."""
    lines = code.rstrip().split("\n")
    for n in range(len(lines), 0, -1):
        head = "\n".join(lines[:n])
        try:
            ast.parse(head)
            return head, len(lines) - n
        except SyntaxError:
            continue
    return "", len(lines)


def public(module, leave_out=()):
    """A module's public functions, classes and constants as a plain namespace: no submodules, nothing private."""
    out = types.SimpleNamespace()
    for name in getattr(module, '__all__', None) or dir(module):
        if name.startswith('_') or name in leave_out:
            continue
        try:
            value = getattr(module, name)
        except AttributeError:
            continue
        if not isinstance(value, types.ModuleType):
            setattr(out, name, value)
    return out


# What a piece gets instead of numpy: its functions, without the calls that read or write files and without its
# submodules (np.lib, np.ctypeslib and np.testing lead to os and to compiled code). np.random, np.linalg, np.fft: the same.
NP = public(np, leave_out=('load', 'save', 'savez', 'savez_compressed', 'savetxt', 'loadtxt', 'genfromtxt', 'fromfile',
                           'fromregex', 'memmap', 'test'))
NP.random, NP.linalg, NP.fft = public(np.random), public(np.linalg), public(np.fft)
GIVEN = {'math': 'math', 'random': 'random', 'numpy': 'np', 'numpy.random': 'np.random'}   # an import of these is a no-op
NO_NAMES = {'open', 'eval', 'exec', 'compile', 'getattr', 'setattr', 'delattr', 'globals', 'locals', 'vars', 'breakpoint',
            'input'}
NO_ATTRS = {'сохранить', 'загрузить', 'варианты', 'взгляд', 'закрыть', 'палитра_с', 'править', 'виды', 'обзор', 'просвет',
            'перебор', 'разность', 'в_файл', 'альбом',               # the engine's calls that take a file path
            'tofile', 'dump', 'ctypes', 'cffi'}                        # an array's and a generator's ways out


class Refused(Exception):
    pass


class Gate(ast.NodeTransformer):
    """Reads a piece as parsed code, so a word in a comment or in a string is never a reason to refuse it. Refuses
    names and attributes that lead out of the painting; turns an import of math, random or numpy into the name that
    is already there; turns a bare `except:` into `except Exception:`, so the time limit passes through it."""

    def name(self, name):
        if '__' in name or name in NO_NAMES:
            raise Refused(name)
        return name

    def given(self, module, node):
        if module not in GIVEN or getattr(node, 'level', 0):
            raise Refused(f"import {module}")
        return ast.parse(GIVEN[module], mode='eval').body

    def visit_Import(self, node):
        out = []
        for a in node.names:                   # `import numpy.random` binds numpy, `import numpy.random as r` binds r
            module = a.name if a.asname else a.name.split('.')[0]
            source, target = self.given(module, node), self.name(a.asname or module)
            self.given(a.name, node)
            if target != GIVEN[module]:
                out.append(ast.copy_location(ast.Assign([ast.Name(target, ast.Store())], source), node))
        return out or ast.copy_location(ast.Pass(), node)

    def visit_ImportFrom(self, node):
        if any(a.name == '*' or a.name.startswith('_') for a in node.names):
            raise Refused(f"from {node.module} import {node.names[0].name}")
        return [ast.copy_location(ast.Assign([ast.Name(self.name(a.asname or a.name), ast.Store())],
                                             ast.Attribute(self.given(node.module, node), a.name, ast.Load())), node)
                for a in node.names]

    def visit_Name(self, node):
        self.name(node.id)
        return node

    def visit_Attribute(self, node):
        if node.attr.startswith(('_', 'png')) or node.attr in NO_ATTRS:
            raise Refused('.' + node.attr)
        return self.generic_visit(node)

    def visit_Constant(self, node):
        v = node.value
        if isinstance(v, str) and (v.startswith(('/', '~')) or '../' in v or '://' in v):
            raise Refused(repr(v[:40]))
        return node

    def visit_ExceptHandler(self, node):
        if node.type is None:
            node.type = ast.Name('Exception', ast.Load())
        return self.generic_visit(node)


def gate(code):
    """The model's code paints on х and nothing else. Returns (the reason to refuse, None) or (None, the piece ready
    to run). Text that does not parse cannot run either: it comes back as (None, None) and run_code reports the
    syntax error to the painter."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None, None
    try:
        tree = ast.fix_missing_locations(Gate().visit(tree))
    except Refused as e:
        return (f"the piece uses `{e}`, which the painter may not use (no files, paths or network, no names that start "
                "with an underscore, no modules but np, math and random, which are already there)"), None
    return None, compile(tree, '<turn>', 'exec')


turns, log = [], open(os.path.join(OUT, 'turns.jsonl'), 'a', encoding='utf-8')
def record(**row):
    row['t'] = time.strftime('%H:%M:%S')
    turns.append(row)
    log.write(json.dumps(row, ensure_ascii=False) + '\n'); log.flush()

NS.update({'__builtins__': SAFE_BUILTINS, 'np': NP, 'math': public(math), 'random': public(random)})
VIEW = {'asked': None}


def look(x0, y0, x1, y1):
    """The painter's request: show this part of the canvas enlarged next turn. Coordinates in canvas px."""
    VIEW['asked'] = (float(x0), float(y0), float(x1), float(y1))


NS['look'] = look
READS = {'n': 0}


def ref(x, y):
    """The motif's colour at a canvas point, as (r, g, b): the mean of a 5 px square around it."""
    READS['n'] += 1
    if READS['n'] > 40:
        raise ValueError("ref() was called more than 40 times in one piece: read a few colours from the motif and mix "
                         "from them, do not copy it point by point")
    xi, yi = int(min(W - 1, max(0, round(float(x))))), int(min(H - 1, max(0, round(float(y)))))
    a = MOTIF_A[max(0, yi - 2):yi + 3, max(0, xi - 2):xi + 3].reshape(-1, 3).mean(axis=0)
    return (int(a[0]), int(a[1]), int(a[2]))


if MOTIF is not None:
    NS['ref'] = ref


def fit_view(box):
    """A part of the canvas worth enlarging: at least 120 px wide, in the canvas, no flatter or taller than 4:3 or
    3:4, and no more than half the canvas wide (beyond that the whole picture shows it as well)."""
    x0, y0, x1, y1 = (min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3]))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = max(120.0, x1 - x0), max(90.0, y1 - y0)
    w = max(w, h * 0.75)
    h = max(h, w * 0.5)
    w, h = min(w, W / 2), min(h, H / 2)
    x0, y0 = max(0.0, min(W - w, cx - w / 2)), max(0.0, min(H - h, cy - h / 2))
    return (round(x0), round(y0), round(x0 + w), round(y0 + h))


def close_view(path, box, out_w=768, save=None):
    """The canvas between box's corners, enlarged, with lines that carry canvas coordinates in px."""
    x0, y0, x1, y1 = box
    im = Image.open(path).convert('RGB')
    sx, sy = im.width / W, im.height / H
    z = out_w / (x1 - x0)
    im = im.crop((round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy))).resize(
        (out_w, round((y1 - y0) * z)), Image.LANCZOS)
    d = ImageDraw.Draw(im, 'RGBA')
    step = next(st for st in (10, 20, 25, 50, 100, 200) if (x1 - x0) / st <= 9)
    for gx in range(int(-(-x0 // step) * step), int(x1) + 1, step):
        px = (gx - x0) * z
        d.line([(px, 0), (px, im.height)], fill=(255, 255, 255, 80), width=1)
        d.rectangle([px - 13, 0, px + 13, 11], fill=(0, 0, 0, 160)); d.text((px - 11, 0), str(gx), fill=(255, 255, 255, 255))
    for gy in range(int(-(-y0 // step) * step), int(y1) + 1, step):
        py = (gy - y0) * z
        d.line([(0, py), (im.width, py)], fill=(255, 255, 255, 80), width=1)
        d.rectangle([0, py - 6, 23, py + 6], fill=(0, 0, 0, 160)); d.text((1, py - 6), str(gy), fill=(255, 255, 255, 255))
    if save:
        im.save(save)
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return base64.b64encode(buf.getvalue()).decode(), z


def what_changed(before_path, after_path):
    """The share of the canvas a piece changed, the box it changed in canvas px, and how the picture's edge energy
    moved (after / before - 1): detail added raises it, a veil over finished work lowers it."""
    ia, ib = Image.open(before_path), Image.open(after_path)
    a = np.asarray(ia.convert('RGB'), dtype=int)
    b = np.asarray(ib.convert('RGB'), dtype=int)
    edges = lambda im: float(np.hypot(*np.gradient(np.asarray(im.convert('L'), dtype=float))).mean())
    ea, eb = edges(ia), edges(ib)
    detail = eb / ea - 1 if ea > 1e-6 else 0.0
    m = np.abs(a - b).max(axis=2) > 12
    if not m.any():
        return 0.0, None, detail
    ys, xs = np.nonzero(m)
    fx, fy = W / m.shape[1], H / m.shape[0]
    return float(m.mean()), (xs.min() * fx, ys.min() * fy, (xs.max() + 1) * fx, (ys.max() + 1) * fy), detail
t_start = time.time()
plan_q = (f"Subject: {args.subject}\n"
          + ("The picture is your motif: paint this picture in oil, its shapes where they are and in its colours.\n"
             if MOTIF is not None else "")
          + f"Canvas: {W} × {H} px, grey ground (150, 141, 126).\n"
          "Before the first stroke, write your plan in words, at most 250 words: what is primary and what is "
          "secondary, the order of work, which brush paints each part and in which direction, where the paint is "
          "thick and where thin, where an edge is hard and where soft. No code yet.")
plan, tm, wall = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": plan_q if MOTIF is None else [
    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{motif_b64}"}}, {"type": "text", "text": plan_q}]}], 600)
record(turn=0, kind='plan', model_s=round(wall, 1), prompt_n=tm.get('prompt_n'), predicted_n=tm.get('predicted_n'),
       decode_tps=round(tm.get('predicted_per_second', 0), 1), text=plan)
print(f"plan: {tm.get('prompt_n')} in / {tm.get('predicted_n')} out, {wall:.0f} s", flush=True)

last = "The canvas is still the bare ground."
done_text = None
reason = 'turn limit'                               # or: done, model call failed
history = []                                   # (turn, what the piece said it did, strokes)


def headline(code):
    """The piece's own first comment, or its first line, as the record of what the turn did."""
    for line in code.splitlines():
        t = line.strip()
        if t.startswith('#') and len(t) > 2:
            return t.lstrip('# ').strip()[:90]
    for line in code.splitlines():
        if line.strip():
            return line.strip()[:90]
    return '(empty)'
view_box = None                                  # the part shown enlarged this turn
guard_from = max(6, args.turns // 3)
for k in range(1, args.turns + 1):
    b64 = canvas_png(os.path.join(OUT, f'turn_{k - 1:03d}.png'))
    close, close_m, view_words = None, None, ''
    if MOTIF is not None:
        view_words = ("The second picture is the motif, in the same proportions as your canvas: a point (x, y) is the same "
                      "place in both. ")
    if args.close_view == 'on' and view_box is not None:
        close, zoom = close_view(os.path.join(OUT, f'turn_{k - 1:03d}.png'), view_box,
                                 save=os.path.join(OUT, f'view_{k:03d}.png'))
        view_words += (f"The {'third' if MOTIF is not None else 'second'} picture is a close view of the canvas from x "
                       f"{view_box[0]} to {view_box[2]} and y "
                       f"{view_box[1]} to {view_box[3]}, enlarged {zoom:.1f} times. The lines on it carry canvas coordinates "
                       "in px, the same numbers your strokes use. ")
        if MOTIF is not None:
            close_m, _ = close_view(MOTIF_PATH, view_box, save=os.path.join(OUT, f'view_{k:03d}_motif.png'))
            view_words += "The fourth picture is the same part of the motif, enlarged the same way. "
    if args.close_view == 'on':
        view_words += ("Small things are painted from a close view: a window, a trunk, an eye, an edge, with brushes of 3 to 12 px. "
                       "End a piece with `look(x0, y0, x1, y1)` to choose the part of the canvas you see close next turn; "
                       "without it you see where the piece painted.\n\n")
    done = "\n".join(f"- turn {t}, {n} strokes: {h}" for t, h, n in history) or "- nothing yet"
    text_part = (f"Turn {k} of {args.turns}. Strokes on the canvas so far: {strokes['n']}. {last}\n"
                 f"Your plan:\n{plan}\n\nWhat you have done so far, turn by turn:\n{done}\n\n"
                 "Each turn is the next stage on top of what is there. Do not repaint a stage that is done unless you "
                 "say why; what lies behind, once laid, stays under the things in front of it.\n\n"
                 + view_words +
                 "The first picture shows the canvas now. "
                 + ("Look in this order: first at your canvas, then at the motif, then compare them. Before the code, write "
                    "three short lines, each starting with its word:\n"
                    "CANVAS: what your canvas shows now.\n"
                    "MOTIF: what the motif shows that your canvas lacks or has wrong: which thing, where, in what shape or colour.\n"
                    "NEXT: the one difference this piece paints.\n"
                    "Then answer" if MOTIF is not None else "Continue the painting: answer")
                 + " with ONE ```python block that lays "
                 "the next strokes on х (tens of strokes, one coherent part of the plan, under about 60 lines). Use only "
                 "the names in the reference; no new canvas, no imports, no files. If the painting is finished, answer "
                 "DONE and then an honest list of its weak spots, without code.")
    pictures = [b64] + ([motif_b64] if MOTIF is not None else []) + ([close] if close else []) + ([close_m] if close_m else [])
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{p}"}}
                                         for p in pictures]
             + [{"type": "text", "text": text_part}]}]
    try:
        text, tm, wall = chat(msgs, args.max_tokens)
    except Exception as e:
        record(turn=k, kind='error', error=True, error_text=f"model call failed: {e}")
        print(f"turn {k}: model call failed: {e}", flush=True)
        reason = 'model call failed'
        break
    code, cut = first_code_block(text)
    saw = text.split('```')[0].strip()[:700] if MOTIF is not None else ''      # the comparison written before the code
    if code is None and 'DONE' in text:
        done_text = text
        record(turn=k, kind='done', model_s=round(wall, 1), prompt_n=tm.get('prompt_n'),
               predicted_n=tm.get('predicted_n'), text=text)
        print(f"turn {k}: DONE", flush=True)
        reason = 'done'
        break
    if code is None:
        last = "Your last answer had no ```python block; write the next piece as code."
        record(turn=k, kind='nocode', model_s=round(wall, 1), prompt_n=tm.get('prompt_n'),
               predicted_n=tm.get('predicted_n'), text=text[:2000])
        continue
    kept_lines, dropped = None, 0
    if cut:
        code, dropped = longest_parsable(code)
        kept_lines = len(code.split("\n"))
    refused, piece = gate(code)
    if refused:
        last = f"Your last piece was not run: {refused}. Write it again with the engine's calls only."
        record(turn=k, kind='refused', model_s=round(wall, 1), prompt_n=tm.get('prompt_n'),
               predicted_n=tm.get('predicted_n'), code=code, reason=refused)
        print(f"turn {k}: refused ({refused})", flush=True)
        continue
    before = strokes['n']
    try:
        empty_before = sum(getattr(х, 'пустые', {}).values())
    except Exception:
        empty_before = 0
    снимок = х.снимок()
    READS['n'] = 0
    out, err, engine_err, exec_s = run_code(piece or code)
    if engine_err:                                  # the engine rejected a stroke, or the time limit was reached
        try:
            х.откатить(снимок)
        except Exception as e:
            print(f"rollback failed: {e}", flush=True)
        strokes['n'] = before
        err = (err + "\n" if err else "") + engine_err
    VIEW_asked, VIEW['asked'] = VIEW['asked'], None
    share, box, undone, detail = 0.0, None, '', 0.0
    try:
        х.png(os.path.join(OUT, f'turn_{k:03d}.png'))
        share, box, detail = what_changed(os.path.join(OUT, f'turn_{k - 1:03d}.png'), os.path.join(OUT, f'turn_{k:03d}.png'))
    except Exception as e:
        print(f"change not measured: {e}", flush=True)
    too_wide = args.keep_masses and share * 100 > args.keep_masses
    wiped = args.keep_detail and detail * 100 < -args.keep_detail
    if not engine_err and k > guard_from and (too_wide or wiped):
        try:                                        # a late veil over finished work: both free paintings died of these
            х.откатить(снимок)
            х.png(os.path.join(OUT, f'turn_{k:03d}.png'))
            undone = ((f"Your last piece wiped out detail that was already painted (the picture lost {-detail * 100:.0f} % of its "
                       "edges) and was undone. " if wiped else
                       f"Your last piece changed {share * 100:.0f} % of the canvas and was undone. ")
                      + "What is painted stays. Lay no veil, glaze, haze or wide pass over finished parts: add to one part from "
                        "the close view, or answer DONE if the painting is finished.")
            box = None
        except Exception as e:
            print(f"rollback failed: {e}", flush=True)
    if args.close_view == 'on':
        if VIEW_asked is not None:
            view_box = fit_view(VIEW_asked)
        elif box is not None and share < 0.5:
            view_box = fit_view((box[0] - 20, box[1] - 20, box[2] + 20, box[3] + 20))
    laid = strokes['n'] - before                                  # calls made
    try:
        empty_now = sum(getattr(х, 'пустые', {}).values())
    except Exception:
        empty_now = 0
    empty = empty_now - empty_before
    visible = max(0, laid - empty)                                # calls that left paint, by the engine's own count
    if err:
        last = (f"Your last piece raised an error after laying {laid} strokes:\n{err[-1500:]}\n"
                f"Its output: {out[-800:]}" if out else f"Your last piece raised an error after laying {laid} strokes:\n{err[-1500:]}")
    else:
        last = f"Your last piece ran and laid {laid} strokes in {exec_s:.0f} s." + (f" Its output: {out[-800:]}" if out.strip() else "")
    if undone:
        last = undone
        strokes['n'] = before
    if cut:
        last += (f" Your answer was cut off by the length limit before the closing fence; the first {kept_lines} lines "
                 f"ran, the last {dropped} were dropped. Keep each piece under about 60 lines.")
    nxt = re.search(r'^NEXT:\s*(.+)$', saw, re.M)
    history.append((k, (nxt.group(1).strip()[:110] if nxt else headline(code))
                    + (" (failed)" if err else "") + (" (undone: it covered finished work)" if undone else ""),
                    0 if undone else laid))
    record(turn=k, kind='code', model_s=round(wall, 1), exec_s=round(exec_s, 1), prompt_n=tm.get('prompt_n'),
           predicted_n=tm.get('predicted_n'), decode_tps=round(tm.get('predicted_per_second', 0), 1),
           strokes=laid, strokes_visible=visible, strokes_empty=empty, cut=bool(cut), dropped_lines=dropped,
           changed=round(share, 3), detail=round(detail, 3), undone=bool(undone), view=list(view_box) if view_box else None,
           error=bool(err), error_text=err[-2000:] if err else '', output=out[-1500:], code=code, saw=saw,
           text=text if err else '')
    print(f"turn {k}: {tm.get('prompt_n')} in / {tm.get('predicted_n')} out, model {wall:.0f} s, code {exec_s:.0f} s, "
          f"{laid} strokes ({visible} visible), changed {share * 100:.0f} %, edges {detail * 100:+.0f} %{', UNDONE' if undone else ''}{', ERROR' if err else ''}"
          f"{', next close view ' + str(view_box) if view_box else ''}", flush=True)
    if saw:
        print('    ' + saw.replace('\n', '\n    '), flush=True)

total_s = time.time() - t_start
try:
    х.png(os.path.join(OUT, 'final.png'))
except Exception as e:
    print(f"final png failed: {e}", flush=True)
try:
    р = np.asarray(х.рельеф(), dtype=float)
    np.save(os.path.join(OUT, 'рельеф.npy'), р)
    lo, hi = float(np.nanmin(р)), float(np.nanmax(р))
    Image.fromarray(((р - lo) / (hi - lo + 1e-9) * 255).astype('uint8')).save(os.path.join(OUT, 'рельеф.png'))
    relief = f"{lo:.3f} to {hi:.3f} (the engine's units, mm if it says so)"
except Exception as e:
    relief = f"not written: {e}"
try:
    х.сохранить(os.path.join(OUT, 'лист.npz'))
except Exception as e:
    print(f"save failed: {e}")
code_turns = [t for t in turns if t['kind'] == 'code']
p_in = sum(t.get('prompt_n') or 0 for t in turns)
p_out = sum(t.get('predicted_n') or 0 for t in turns)
with open(os.path.join(OUT, 'summary.md'), 'w', encoding='utf-8') as f:
    f.write(f"# {args.subject}\n\nModel: {args.model_name or 'llama-server :' + str(args.port)}, thinking "
            f"{'on' if args.think else 'off'}, canvas {W} × {H} px.\n\n"
            + (f"Painted from a motif ({os.path.basename(args.reference)}, saved here as reference.png): each turn the painter "
               "saw its canvas, then the motif, then the close view of both, and wrote what differs before it painted.\n\n"
               if MOTIF is not None else "")
            + (f"The motif was also given as text, a list of its shapes in canvas pixels ({os.path.basename(args.shapes)}, "
               f"{len(SHAPES)} characters), in the painter's instructions.\n\n" if SHAPES else ""))
    refused = sum(1 for t in turns if t['kind'] in ('refused', 'nocode'))
    f.write("| Turns (code) | Strokes | Wall time | Model time | Code time | Prompt tokens | Answer tokens | Errors | Refused |\n|---|---|---|---|---|---|---|---|---|\n")
    f.write(f"| {len(code_turns)} of {len(turns)} | {strokes['n']} | {total_s / 60:.1f} min | "
            f"{sum(t.get('model_s', 0) for t in turns) / 60:.1f} min | {sum(t.get('exec_s', 0) for t in turns) / 60:.1f} min | "
            f"{p_in} | {p_out} | {sum(1 for t in code_turns if t.get('error'))} | {refused} |\n\n")
    f.write(f"Relief: {relief}. Ended by: {reason}. Strokes visible by the engine's count: "
            f"{sum(t.get('strokes_visible', 0) for t in code_turns if not t.get('undone'))} of {strokes['n']} calls"
            f" (pieces that were undone are in neither number).\n\n## Plan\n\n{plan}\n\n")
    if done_text:
        f.write(f"## The model's own verdict\n\n{done_text}\n\n")
    if MOTIF is not None:
        f.write("## What the painter wrote before each piece\n\n")
        for t in code_turns:
            f.write(f"Turn {t['turn']}{' (undone)' if t.get('undone') else ''}:\n\n" + "\n".join('> ' + l for l in (t.get('saw') or '(nothing)').splitlines()) + "\n\n")
    f.write("## Turns\n\n| Turn | In | Out | Model s | Code s | Strokes | Error |\n|---|---|---|---|---|---|---|\n")
    for t in turns:
        f.write(f"| {t['turn']} {t['kind']} | {t.get('prompt_n', '')} | {t.get('predicted_n', '')} | {t.get('model_s', '')} | "
                f"{t.get('exec_s', '')} | {t.get('strokes', '')} | {'yes' if t.get('error') else ''} |\n")
print(f"{reason}: {len(code_turns)} code turns, {strokes['n']} strokes, {total_s / 60:.1f} min, {p_in} in / {p_out} out", flush=True)
sys.exit(0 if reason in ('done', 'turn limit') else 2)
