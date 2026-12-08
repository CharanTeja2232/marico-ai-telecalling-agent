# CLAUDE.md

Prototype AI voice agent that phones General Trade retailers, recommends Marico products and captures confirmed orders (Marico build challenge, synthetic data). Overview and setup: [README.md](README.md).

## Every session

- **Start:** read [docs/progress.md](docs/progress.md), then the parts of [docs/build-plan.md](docs/build-plan.md) and [docs/decisions.md](docs/decisions.md) that the task touches. Inspect the repository (`git status`, `git log --oneline -5`, files) before changing anything.
- **End of meaningful work:** update `docs/progress.md` and every document the work changed.

## Where things live

| File | Holds |
|---|---|
| `docs/build-plan.md` | Living implementation plan: phases, acceptance criteria, schema, tool contracts, business rules |
| `docs/decisions.md` | Architecture decision records (ADRs) |
| `docs/architecture.md` | Current architecture, workflows, diagrams, Pipecat concepts |
| `docs/progress.md` | Current phase, done, blockers, next steps |
| `docs/spikes/` | Experiment findings (Phase 0 report) |
| `docs/eval/` | Scenario evaluation results |

## Principles

1. **Living architecture.** The build plan is guidance, not a fixed spec. Deviate when experiments, constraints or a better approach justify it, and record why.
2. **Decision tracking.** Record significant changes in `docs/decisions.md`: context, alternatives, decision, rationale, trade-offs, evidence.
3. **Autonomy.** Make minor implementation improvements independently. Discuss major architectural changes, new paid dependencies or scope changes with the user first.
4. **Incremental development.** Work phase by phase. Never build the whole application at once. Meet a phase's acceptance criteria before starting the next.
5. **Learning-oriented.** The user is preparing for interviews and system design discussions. Explain important concepts, code flows, decisions and trade-offs as you implement them. Skip explanations of trivial code.
6. **Simplicity.** Prefer simple, maintainable code. No premature abstractions, unnecessary frameworks or overengineering.
7. **Business correctness.** Never weaken: identity verification before disclosure, live inventory validation, authoritative billing prices, explicit confirmation after a full read-back, DNC and contact suppression, transactional integrity (build-plan §5–§9a).
8. **Evidence first.** Verify API compatibility against installed source or current docs, measure latency, evaluate model reliability. Label every claim as measured or assumed.
9. **Testing.** Deterministic tests for business logic; scenario-based tests for agent behaviour. Never weaken an acceptance criterion or a test to make it pass.
10. **Session continuity.** See "Every session" above.
11. **Security.** Never commit API keys or secrets, and never print them. Keep `.env.example` and `.gitignore` current.
12. **Git discipline.** Focused changes, meaningful commits at logical milestones, never overwrite unrelated work.
13. **Honest reporting.** State blockers, failed experiments, incomplete work and unverified assumptions explicitly. Never mark unverified work as done.

## Working conventions

- Python 3.12 in `.venv`. Run tools as `.venv/bin/python …` from the repository root.
- Postgres runs through Colima: `colima start`, then `docker compose up -d` (port 5433; tests use `salesagent_test`). Tests: `.venv/bin/python -m pytest`. Lint: `.venv/bin/ruff check src tests`.
- The data's reference date is `AS_OF_DATE = 2026-11-20`; never use the real current date for business logic.
- Business thresholds belong in config, not code.
- Pipecat (1.18.0) and Sarvam APIs change often. Check the installed source before relying on a parameter; service options go in `settings=` (constructor arguments are deprecated or ignored).
- Spike code in `spikes/` is throwaway. Production code goes in `src/salesagent/` from Phase 1 onward (layout in build-plan §2).
