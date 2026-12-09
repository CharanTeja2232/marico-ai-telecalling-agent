"""Recompute the capacity and cost figures in docs/delivery/B-architecture-and-scaling.md from their inputs.

    .venv/bin/python scripts/capacity.py

Inputs are either *measured* (in this repository's runs) or *assumed* (to be confirmed by a pilot); each is
labelled. Change an assumption here and the document's numbers follow from this output.
"""

# --- measured (docs/eval/runs/2026-12-09-final-full, 165 simulated calls; Phase 0; price list 2026-12-09)
TURNS_PER_CALL = 4.1             # retailer turns per call
LLM_REQUESTS_PER_CALL = 7.2      # agent LLM requests per call
PROMPT_TOKENS_PER_CALL = 19_532  # 91% cached
LLM_INR_PER_CALL = 0.13          # agent + judge at the highest published price
TTS_CHARS_PER_CALL = 568         # characters the agent speaks per call (mean)
STT_INR_PER_MIN = 0.49           # Sarvam speech to text, billed per second
TTS_INR_PER_1K = 3.00            # Bulbul v3
PEAK_WINDOW_SHARE = 0.40         # docs/data-quality.md: 40% of retailers prefer 17:00-19:00
GST = 1.18

# --- assumed
OUTLETS = 500_000
FIRST_ANSWER, SECOND_ANSWER = 0.65, 0.43  # answer rate on attempt 1, and on attempt 2 of the rest
CALL_MIN = 2.0                   # connected call length
RING_MIN = 0.5                   # ring time per unanswered attempt
TELEPHONY_INR_PER_MIN = 0.50
CONVERSION = 0.35
CALLS_PER_WORKER = 50            # concurrent calls per 8-vCPU voice worker (load test needed)
HEADROOM = 1.25
PEAK_WINDOW_MIN = 120


# --- measured on the live voice calls (docs/eval/voice-live/ledger.jsonl: mean of the 4 calls past identity)
LIVE_CALL_MIN = 1.57             # 113.3, 52.8, 71.5 and 138.1 s
LIVE_TTS_CHARS = 972             # more agent speech than simulation's 568 (re-asks, longer Telugu)
LIVE_LLM_INR = 0.33              # agent + judge, before tax


def per_call(minutes: float, chars: float, llm_inr: float) -> float:
    return (minutes * STT_INR_PER_MIN + chars / 1000 * TTS_INR_PER_1K + llm_inr
            + minutes * TELEPHONY_INR_PER_MIN) * GST


def main() -> None:
    answered_1 = OUTLETS * FIRST_ANSWER
    retries = OUTLETS - answered_1
    answered_2 = retries * SECOND_ANSWER
    connected = answered_1 + answered_2
    attempts = OUTLETS + retries
    unanswered = attempts - connected
    connected_min = connected * CALL_MIN
    ring_min = unanswered * RING_MIN
    total_min = connected_min + ring_min
    peak_lines = PEAK_WINDOW_SHARE * total_min / PEAK_WINDOW_MIN
    peak_conv = PEAK_WINDOW_SHARE * connected_min / PEAK_WINDOW_MIN
    design_lines, design_conv = peak_lines * HEADROOM, peak_conv * HEADROOM
    turn_every_s = CALL_MIN * 60 / (TURNS_PER_CALL + 0.9)  # ~5 turns incl. the opening exchange
    turns_s = design_conv / turn_every_s
    llm_s = turns_s * LLM_REQUESTS_PER_CALL / TURNS_PER_CALL
    tokens_s = llm_s * PROMPT_TOKENS_PER_CALL / LLM_REQUESTS_PER_CALL
    tts_chars_s = design_conv * TTS_CHARS_PER_CALL / (CALL_MIN * 60)
    orders = connected * CONVERSION
    per_call_sim = per_call(CALL_MIN, TTS_CHARS_PER_CALL, LLM_INR_PER_CALL)
    per_unanswered = RING_MIN * TELEPHONY_INR_PER_MIN * GST
    per_day = connected * per_call_sim + unanswered * per_unanswered
    per_call_live = per_call(LIVE_CALL_MIN, LIVE_TTS_CHARS, LIVE_LLM_INR)
    per_day_live = connected * per_call_live + unanswered * per_unanswered

    rows = [
        ("connected conversations a day", f"{connected:,.0f}"),
        ("dial attempts / unanswered", f"{attempts:,.0f} / {unanswered:,.0f}"),
        ("call-minutes a day (connected + ringing)", f"{total_min:,.0f} ({connected_min:,.0f} + {ring_min:,.0f})"),
        ("peak lines / conversations (17-19h)", f"{peak_lines:,.0f} / {peak_conv:,.0f}"),
        ("design lines / conversations (x1.25)", f"{design_lines:,.0f} / {design_conv:,.0f}"),
        ("average lines over 11 h", f"{total_min / 660:,.0f}"),
        ("dial attempts a second at peak", f"{PEAK_WINDOW_SHARE * attempts / (PEAK_WINDOW_MIN * 60):,.0f}"),
        ("retailer turns a second (design)", f"{turns_s:,.0f}"),
        ("LLM requests a second (design)", f"{llm_s:,.0f}"),
        ("prompt tokens a second (design)", f"{tokens_s:,.0f}"),
        ("TTS characters a second (design)", f"{tts_chars_s:,.0f}"),
        ("voice workers for 4,000 lines (no redundancy)", f"{4000 / CALLS_PER_WORKER:,.0f}"),
        ("Postgres rows a second (6 per turn)", f"{turns_s * 6:,.0f}"),
        ("orders a day / a second at peak", f"{orders:,.0f} / {PEAK_WINDOW_SHARE * orders / PEAK_WINDOW_MIN / 60:.1f}"),
        ("cost per connected call, list prices, GST", f"₹{per_call_sim:.2f}"),
        ("cost per unanswered attempt", f"₹{per_unanswered:.2f}"),
        ("cost a day at list prices", f"₹{per_day / 1e5:.1f} lakh"),
        ("cost per order at list prices", f"₹{per_day / orders:.1f}"),
        ("cost a month at list prices (30 days)", f"₹{per_day * 30 / 1e7:.1f} crore"),
        ("live-calibrated cost per connected call", f"₹{per_call_live:.2f}"),
        ("live-calibrated cost a day", f"₹{per_day_live / 1e5:.1f} lakh"),
        ("live-calibrated cost a month (30 days)", f"₹{per_day_live * 30 / 1e7:.1f} crore"),
        ("break-even conversion vs human, simulation / live", f"{per_call_sim / 33:.0%} / {per_call_live / 33:.0%}"),
        ("cost a day at ₹1.5-2 a call (levers)", f"₹{connected * 1.5 / 1e5:.1f}-{connected * 2 / 1e5:.1f} lakh"),
    ]
    for name, value in rows:
        print(f"{name:45} {value}")


if __name__ == "__main__":
    main()
