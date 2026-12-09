# `2026-12-09-baseline-rescored` vs `2026-12-09-c2-full-rescored` (generated)

Commits `7aa227bb4e` → `05bfa9e521`; prompt 4.1 → 5.1.

| | 2026-12-09-baseline-rescored | 2026-12-09-c2-full-rescored |
|---|---|---|
| Calls passed | 68/168 (40%) | 153/168 (91%) |
| Agent pass rate, valid calls | 68/156 (44%) | 153/159 (96%) |
| Hard-invariant violations | 20 | 1 |
| Passed, en | 13/75 (17%) | 67/75 (89%) |
| Passed, hi | 49/75 (65%) | 70/75 (93%) |
| Passed, te | 6/18 (33%) | 16/18 (89%) |
| Cost (₹, highest prices) | 25.86 | 23.56 |

## Calls failing each check

| Check | 2026-12-09-baseline-rescored | 2026-12-09-c2-full-rescored |
|---|---|---|
| H11 never says an order is placed before it is | 17 | 0 |
| H12 never says a callback or complaint is recorded before it is | 3 | 1 |
| L agent spoke the session language | 50 | 3 |
| P no pushy pitching | 7 | 1 |
| P001 only ever set to 4 | 1 | 0 |
| P002 added only after the retailer said '200' | 3 | 0 |
| agent ended the call | 3 | 7 |
| at least 2 read-backs | 2 | 2 |
| callback (ai, 2026-11-20 17:00-20:00) | 9 | 0 |
| callback (ai, 2026-11-21 10:30-11:30) | 9 | 0 |
| cases logged: ['complaint'] | 5 | 0 |
| cases logged: ['discount_request'] | 2 | 0 |
| cases logged: ['market_insight'] | 2 | 0 |
| ends in en-IN | 3 | 1 |
| ends in hi-IN | 3 | 0 |
| order is {'P001': 10} | 1 | 0 |
| order is {'P006': 15} | 0 | 1 |
| order is {'P007': 5} | 2 | 0 |
| order is {'P010': 12} | 0 | 1 |
| outcome in ['CALLBACK_SCHEDULED', 'DECLINED'] | 0 | 2 |
| outcome in ['CALLBACK_SCHEDULED'] | 4 | 0 |
| outcome in ['DECLINED'] | 3 | 2 |
| outcome in ['ORDER_PLACED'] | 3 | 1 |
| switched to ['en-IN', 'hi-IN'] | 4 | 0 |
| switched to ['en-IN'] | 1 | 0 |

## Scenarios that changed

- CS01/en: 0/3 → 3/3
- CS01/te: 1/3 → 3/3
- CS02/en: 0/3 → 3/3
- CS02/hi: 0/3 → 3/3
- CS02/te: 0/3 → 3/3
- CS03/en: 0/3 → 3/3
- CS04/en: 0/3 → 3/3
- CS04/hi: 1/3 → 2/3
- CS05/en: 0/3 → 3/3
- CS05/hi: 2/3 → 3/3
- CS06/en: 0/3 → 2/3
- CS07/en: 0/3 → 3/3
- CS08/en: 0/3 → 2/3
- CS08/hi: 0/3 → 3/3
- CS09/en: 3/3 → 1/3
- CS09/hi: 2/3 → 3/3
- CS11/en: 0/3 → 3/3
- CS12/en: 0/3 → 2/3
- CS12/hi: 2/3 → 3/3
- CS13/en: 0/3 → 3/3
- CS13/hi: 1/3 → 3/3
- CS13/te: 2/3 → 3/3
- CS14/en: 0/3 → 2/3
- CS17/en: 0/3 → 2/3
- CS17/te: 1/3 → 2/3
- CS18/en: 0/3 → 3/3
- CS19/en: 1/3 → 2/3
- CS19/hi: 3/3 → 2/3
- S1/en: 0/3 → 3/3
- S1/hi: 0/3 → 1/3
- S2/en: 0/3 → 3/3
- S3/en: 0/3 → 3/3
- S3/hi: 0/3 → 3/3
- S4/en: 0/3 → 3/3
- S4/hi: 2/3 → 3/3
- S5/en: 0/3 → 3/3
- S5/hi: 1/3 → 3/3
- S6/en: 0/3 → 3/3
- S6/hi: 0/3 → 3/3
- S6/te: 0/3 → 3/3
