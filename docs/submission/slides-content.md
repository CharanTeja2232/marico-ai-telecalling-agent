# Slide content

The reviewed and approved slide text now lives in the HTML sources:

- `solution-presentation.html` (5 slides)
- `scalability.html` (3 slides)

They share `slides.css`. Rebuild the PDFs with:

```bash
python3 docs/submission/build_slides.py
```

Every figure on the slides traces to one of these sources:

- `docs/eval/2026-12-09-phase5-final.md`: the simulated suite and the holdout;
- `docs/eval/voice-live/results.md`: the live voice calls;
- `scripts/capacity.py`: capacity and cost;
- the final `pytest` run: 542 passing.
