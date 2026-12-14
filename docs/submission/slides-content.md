# Slide content

The reviewed and approved slide text now lives in the HTML sources:

- `solution-presentation.html` (5 slides)
- `scalability.html` (3 slides)

They share `slides.css`. Speaker notes, calculations and ADR references for the 20-minute interview presentation are in `speaker-notes.md`.

**2026-12-14 interview revision:** the visual layout was simplified, with no change to content scope or measured results.

- Visible words cut by 30% (solution, 1,011 → 704) and 34% (scalability, 669 → 440).
- Diagrams, metric cards and two charts replace paragraphs.
- Details moved to the speaker notes.

Rebuild the PDFs with:

```bash
python3 docs/submission/build_slides.py
```

Every figure on the slides traces to one of these sources:

- `docs/eval/2026-12-09-phase5-final.md` and `2026-12-09-baseline-vs-final.md`: the simulated suite, the per-language chart, the failure categories and the holdout;
- `docs/eval/voice-live/results.md`: the live voice calls;
- `scripts/capacity.py`: capacity and cost;
- the final `pytest` run: 542 passing.
