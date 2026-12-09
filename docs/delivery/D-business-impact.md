# Deliverable D: Business impact assessment

**Status:** an assessment, not a measurement. The prototype runs on synthetic data, so no real conversion or revenue figures exist. Every number below is labelled:

- **Data:** computed from the challenge workbook.
- **Measured:** measured on this prototype.
- **Assumption:** a planning input that the pilot (Deliverable E) must confirm.

The brief asks how the solution could improve six things. For each, the table gives the mechanism, which is **built**, and what to measure.

| Lever | Mechanism in this solution (built) | Expected effect | How the pilot measures it |
|---|---|---|---|
| **Retailer engagement** | Every retailer with something due is called **in their own preferred window**, in **their language**, with a reason they recognise ("your last Parachute order should have run out"). Complaints and requests are logged, and the call can't end without them (ADR-017) | More retailers reached every cycle. Each contact is relevant, not a generic "any order?" | Contact rate, repeat-call acceptance, complaint resolution time |
| **Calling productivity** | One AI agent instance per call, scaled horizontally. The scheduler prioritises by value due | A human telecaller completes about **100 connected calls a day** (assumption). 5 lakh outlets a day equals about **5,000 telecallers'** capacity. People move to the human queue: escalations, unsupported languages, high-value accounts | Calls a day, connected-call rate, share of calls needing a person |
| **Order conversion** | The pitch is what is **actually due**, with live stock checked *before* it is suggested. Out-of-stock regulars get an in-stock substitute rather than a lost order (surprise scenario 2). A callback is offered once on "not today" instead of ending the call (scenario 6) | Fewer lost orders from stock-outs and bad timing | Orders per connected call, against matched human-called beats |
| **Average order value** | Suggested quantity = enough until the next usual order, capped at 1.5× recent orders. A trade-up to a bigger pack for high-volume SKUs. One cross-sell of a never-bought adjacent product after the core order | Fuller baskets without pushing: the caps, one cross-sell and the two-pitch limit protect the relationship | AOV, items per order, cross-sell acceptance, returns and complaints about over-supply |
| **Assortment penetration** | Cross-sell picks a product the outlet has **never** bought, from the category it spends most on (for example, edible-oil buyers → Saffola Oats or Honey) | New SKUs reach outlets that wouldn't otherwise be offered them | Outlets buying each SKU; first-time SKU orders a month |
| **Cost per order** | Per connected call, **₹4.5–5.7 at list prices** (simulation-based to live-sample-based, Deliverable B §2) and **₹1.5–2 with the levers** | See below | Metered cost per call (already built) ÷ orders |

## Cost per order (illustrative)

**Assumptions:**

- A human telecaller costs ₹30,000 a month fully loaded and makes 100 connected calls a day over 26 days. That is about **₹11.5 per connected call**.
- 35% of connected calls convert, for both human and AI. For the AI this is set equal to the human rate, deliberately; the pilot measures it.

| | Per connected call | Per order (at 35%) |
|---|---|---|
| Human telecaller | ₹11.5 | ₹33 |
| AI agent at list prices | ₹4.5–5.7 | ₹13–16 |
| AI agent with the levers | ₹1.5–2 | ₹4–6 |

- **Sensitivity:** if the AI converts at only 25%, it costs ₹18–23 per order at list prices, against ₹33 for a person.
- **Break-even:** the AI at list prices breaks even with the human at about **14–17% conversion** (₹4.5–5.7 ÷ ₹33). The upper end uses the live-call cost sample.

## On the workbook's own data

These are **data** figures, from the scheduler on the synthetic workbook (dashboard → Today's plan):

- Of 100 retailers, **38** are AI calls today, carrying **₹1,87,588** of due value at billing prices.
- **59** go to the human queue: 54 because their language isn't enabled yet, 5 because their language has no TTS voice.
- **3** are skipped as do-not-call.

So **enabling more languages is the biggest coverage lever.** Each one is a config change plus a review of its templates and confirmation words by a speaker (`config/languages.yaml`); no code changes.

## Quality guardrails

Impact only counts if the channel stays trustworthy. These are built and measured in simulation (**measured**, Phase 5 final, 165 calls):

- 0 hard-invariant violations;
- no order without a verbatim read-back and an explicit yes;
- no false "order placed" or "complaint registered";
- do-not-call honoured at once.

In production these become monitored KPIs with alerts. Add to them disputed and cancelled orders, and complaints about the AI.

## What this assessment does not claim

- Conversion, AOV or engagement uplift on real retailers. Nothing here is measured on real calls; that is what the pilot's A/B is for.
- That the simulated pass rate (96.3% of valid calls) is a real-world success rate. It measures the agent's logic against scripted retailer personas, not real retailers' behaviour.
