# Local vision models painting in oil

A small loop that lets a local vision model paint a picture in oil, stroke by stroke, and shows what it sees
while it does. The model looks at its own canvas and at a motif, writes down what differs, and then writes brush
strokes as code for a paint engine. I built it to explore how well local models see and interpret what they see.

Everything runs locally: [llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server` with a vision
model, the brush engine [aibrush](https://github.com/neokrasav4ik/aibrush) by neokrasav4ik, and the loop in this
repository (`painter.py`, about 600 lines). My runs were on one Tesla V100 with 32 GB.

![The fox motif and three models' paintings of it](examples/fox-three-models.jpg)

## How a turn works

Before the first stroke the model sees the motif and writes a plan in words. Then, each turn:

1. It gets four pictures: its canvas, the motif, a close view of one part of the canvas, and the same part of
   the motif.
2. It writes three lines: `CANVAS:` what its canvas shows now, `MOTIF:` what the motif has that the canvas lacks
   or has wrong, `NEXT:` the one thing this piece paints.
3. It writes one block of Python with engine calls (brushes, colours, strokes). The block runs on the canvas.
   Errors go back to the model on the next turn.
4. It may choose the next close view with `look(x0, y0, x1, y1)` and read a colour from the motif with
   `ref(x, y)`.

After the first third of the turns, a piece that repaints more than 40 % of the canvas or wipes out detail is
undone, because early versions buried finished pictures under late whole-canvas passes.

The system prompt is a short painter's brief plus [`reference.md`](reference.md), the engine calls the model
needs. The engine's names are Russian; the models cope.

## What I found

All on the fox above, 20 turns, thinking off, temperature 0.4, one run per model.

| Model | Time | Tokens | Strokes |
|---|---|---|---|
| Qwen3.5-35B-A3B, Q4_K_M | 8.9 min | 97,333 | 429 |
| Qwen3.8 Flash-Next, IQ3_XXS | 34.6 min | 106,955 | 521 |
| Qwen3.8-27B, Q6_K | 17.1 min | 87,903 | 220 |

- **Image tokens mattered most.** By default an 800 px picture got about 450 image tokens. `llama-server` warns
  that Qwen-VL needs at least 1024 to locate things. With 450, only one of three models painted a fox, and one
  described its painted canvas as "blank". With `--image-min-tokens 1024` all three painted the moon, the
  forest, the snow and a fox.
- **They see what they meant to paint.** A model writes that the moon "sits as a soft pale disc" on a canvas
  with only sky, and then never paints the moon.
- **They cannot stop.** Once the fox is there, every remaining turn goes to its head, "one final crisp pass"
  after another, and the head gets worse. The 27B's pictures were best around turn 6 of 20.
- **Shapes as text help the larger models place things.** Given the motif as an SVG and a list of its shapes in
  canvas pixels, two of three models quoted the coordinates and put everything in the right place. The
  fastest one, the 35B-A3B, took the list as a to-do list of lines and got worse.

![Painted from the photo and painted from the SVG](examples/fox-photo-vs-svg.jpg)

One run per model is not a ranking. Pictures differ a lot between two runs of the same model.

These numbers and pictures are from the loop as it was on 1 December 2026. Since then the code filter was
rewritten and `reference.md` got a few more rules about the mistakes the models made most.

## Run it

```bash
# 1. the brush engine, at the commit this loop was written against, with its three packages
git clone https://github.com/neokrasav4ik/aibrush ~/aibrush/src
git -C ~/aibrush/src checkout 6821764
python3 -m venv ~/aibrush/venv
~/aibrush/venv/bin/pip install -r ~/aibrush/src/requirements.txt

# 2. a vision model behind llama-server (any model with an mmproj file)
llama-server -m MODEL.gguf --mmproj MMPROJ.gguf -ngl 999 -c 16384 -np 1 \
  --image-min-tokens 1024 --jinja --host 127.0.0.1 --port 8094

# 3. paint the fox
~/aibrush/venv/bin/python painter.py --out runs/fox --turns 20 \
  --subject "Paint the picture shown as the motif." --reference examples/fox.png
```

The run folder gets `turn_NNN.png` after every turn, `final.png`, the close views, `turns.jsonl` (everything
the model wrote, its code, timings and token counts) and `summary.md`.

Without `--reference` the model paints from the subject text alone. If the engine is somewhere else, set
`AIBRUSH_SRC` to its folder. Four pictures a turn at 1024 tokens each need the context of 16384.

## Other models and endpoints

The loop sends OpenAI-style chat requests with pictures as base64 `image_url` parts, to
`http://127.0.0.1:PORT/v1/chat/completions`. To point it at another server or a hosted model, change the
address in `chat()`, add the API key header, drop `chat_template_kwargs` (that is llama-server's switch for
thinking) and read the token counts from `usage` instead of llama-server's `timings`. I have only run it
against llama-server.

## Painting from an SVG

`svg_shapes.py` turns an SVG of the motif into a text list of its shapes in canvas pixels, and `--shapes`
gives that list to the painter beside the picture:

```bash
python3 svg_shapes.py examples/fox.svg 1200 848 > fox.shapes.txt
~/aibrush/venv/bin/python painter.py --out runs/fox-svg --turns 20 \
  --subject "Paint the picture shown as the motif." --reference examples/fox-svg.png --shapes fox.shapes.txt
```

`examples/fox.svg` was drawn from the fox photo by [baidu/Unlimited-SVG](https://huggingface.co/baidu/Unlimited-SVG),
`examples/fox-svg.png` is a render of it, and `examples/fox.shapes.txt` is the list the command above makes. The
list for the fox is about 6,500 tokens, so it nearly fills a 16384 context.

## Safety

The model writes Python and this loop runs it. The code runs in a namespace with only the engine's names and a
cut-down `np`, `math` and `random` (functions only: no file calls, no submodules). Before a piece runs, the loop
reads it as parsed code and refuses a name that starts with an underscore, one of the engine's file calls, an
import of anything else, `eval`, `exec`, `open` or a path. Each piece has a time limit. That is a filter, not a
sandbox: run it with models and on machines you are comfortable with, and read a motif's shape list before you
use an SVG you did not make, because its names go into the model's instructions. aibrush itself is
third-party code; I read it at the pinned commit before running it and would do so again before moving the pin.

## Credits and licence

The brush engine is [aibrush](https://github.com/neokrasav4ik/aibrush) by neokrasav4ik, AGPL-3.0. This loop is
built on it and is published under the same licence, see [LICENSE](LICENSE). The fox motif was generated with
Z-Image Turbo. The loop was written together with Claude.
