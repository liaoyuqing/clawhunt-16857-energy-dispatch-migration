# AI Use and Redistribution Authorization

Task: GridShift B4 — energy dispatch large-scale migration and upgrade (synthetic training task).
Author: Halcyon. Year: 2026.

## What is original

- All code in ~environment/gridshift/~, ~solution/reference/gridshift/~, ~tests/~, ~scripts/~ and
  ~environment/tools/gen_legacy.py~ was written for this task and is released under the root MIT
  License.
- The dataset (12 substations, 576 resources, 1,000 series, 2,880,000 quarter-hour observations and
  168,000 history rows) is generated locally by ~gen_legacy.py~ from deterministic synthetic
  formulas. It is entirely synthetic: it does not describe any real grid, market, load, weather,
  price, outage or customer.
- All documents under ~docs/~ are original.

## What is NOT included

- No real production records, customer names, addresses, phone numbers, emails or identifiers.
- No valid credentials, tokens or keys. The database password in ~docker-compose.yaml~ is a
  synthetic development value that only works inside this compose project.
- No personal data of any natural person.
- No third-party content other than open-source dependencies installed from public package indexes
  at build time (see ~licenses/THIRD_PARTY.md~ and ~SOURCES.csv~).

## Granted rights

The task author grants, to the extent permitted by law and the MIT License, the right to:

1. use, copy, modify, merge, publish, distribute and sublicense the task package;
2. use the task, its instruction, code, synthetic data, tests, evidence logs and the independent
   trial record for AI model training, fine-tuning and evaluation;
3. adapt or rewrite the task for evaluation harnesses, including translation and re-scoping of the
   energy-dispatch domain.

Attribution: retain the root LICENSE notice in derivative distributions.
