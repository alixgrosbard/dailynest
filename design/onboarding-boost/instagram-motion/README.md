# DailyNest Instagram motion draft

Draft dated September 9, 2026 ET. This is a 1080 by 1350, 10 second, silent looping feed post. The HTML is the editable master. It reuses the approved brand logo and mirrors the fictional Sarah, Ethan, Lily, Pre-K, and changed soccer items in `templates/sample_digest.html`.

Open the local preview at:

`http://127.0.0.1:8765/instagram-motion/index.html`

The animation uses only transform, opacity, and clipping transitions. It includes a reduced motion fallback and keeps the headline visible for the full loop.

## Export

Install the renderer dependencies in a temporary folder, then run:

```sh
python3 -m pip install --target /tmp/dailynest-motion-deps Pillow imageio-ffmpeg
PYTHONPATH=/tmp/dailynest-motion-deps python3 design/onboarding-boost/instagram-motion/render_video.py
```

The renderer draws the motion from clean vector and text primitives. It does not alter or trace `static/how-it-works.webp`. The `output` folder contains `dailynest-do-nothing-miss-nothing.mp4` plus opening, transition, and final hold PNGs for quick review. The MP4 was verified at 1080 by 1350, 30 fps, 10 seconds, H.264, progressive yuv420p, with no audio stream.
