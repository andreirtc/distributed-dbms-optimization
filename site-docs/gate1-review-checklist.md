# Gate 1 Shared Review Checklist & Git Workflow

> **Coordinator:** JC (`@jcfe13`) — **Windows 2 (JC)** ([Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1))  
> **Purpose:** Track 6-member Gate 1 review of the shared ERD, data mapping, API contract, migration plan, and folder layout before locking contracts for Gate 2 implementation.

---

## 1. Formal Ownership & Repository Lead Confirmation

- **Repository Owner (GitHub):** `@andreirtc` hosts `andreirtc/distributed-dbms-optimization` and opened Issues #1–#6.
- **Formal Project Lead / Final PR Sign-Off Reviewer:** **JC (`@jcfe13`)** (confirmed by JC on 2026-12-07 per [Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1)), coordinating shared contract reviews, PR checks, and benchmark/monitoring alignment alongside `@andreirtc` as repository owner.
- **Action needed in Issue #1:** Remaining members acknowledge this sign-off setup so Gate 1 PR approvals and merges proceed cleanly.

---

## 2. Gate 1 Artifact & Team Review Status

| Member (Laptop) | Issue / PR | Gate 1 Deliverable | Review Status / Notes |
| --- | --- | --- | --- |
| **JC** (Windows 2) | [Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1) | Tool inventory, 3 draft SQL workloads (`benchmarks/sql/`), monitoring plan (`monitoring/`), Gate 1 review checklist | Drafted on `feat/jc-gate1-benchmarks-plan` (ready for team review). |
| **Menard** (Windows 1) | [Issue #2](https://github.com/andreirtc/distributed-dbms-optimization/issues/2) / [PR #12](https://github.com/andreirtc/distributed-dbms-optimization/pull/12) | `site-docs/api-contract.md` (API contract draft) + FastAPI `/health` | Open PR requesting JC & Michell review. |
| **Michell** (Windows 3) | [Issue #3](https://github.com/andreirtc/distributed-dbms-optimization/issues/3) / [PR #11](https://github.com/andreirtc/distributed-dbms-optimization/pull/11) | `site-docs/erd.md`, `data-mapping.md`, `migration-plan.md`, `schema/` (`0001` Alembic + SQLite/PG18 checks) | Open PR; Rei reviewed Gate 4 notes. Needs full team sign-off. |
| **Rei** (Windows 4) | [Issue #4](https://github.com/andreirtc/distributed-dbms-optimization/issues/4) / [PR #10](https://github.com/andreirtc/distributed-dbms-optimization/pull/10) | `infra/backup/` (`pg_dump`/`pg_restore` drill + Replica B plan) | Open PR; aligns with PR #11 `ON DELETE RESTRICT` & explicit PKs. |
| **Diane** (MacBook M2) | [Issue #5](https://github.com/andreirtc/distributed-dbms-optimization/issues/5) | macOS PG 18 tool inventory, LAN/TCP checklist, HAProxy read/write plan | Pending PR / evidence link in Issue #5. |
| **Ralph** (Chromebook) | [Issue #6](https://github.com/andreirtc/distributed-dbms-optimization/issues/6) / [PR #8](https://github.com/andreirtc/distributed-dbms-optimization/pull/8) / [Issue #9](https://github.com/andreirtc/distributed-dbms-optimization/issues/9) | `experiments/kro-local/` 29-product pickup prototype, `benchmarks/locust/pickup_smoke.py`, `RALPH-HANDOFF.md` | Open PR #8; contract review reference for PR #11 and PR #12. |

---

## 3. JC Review Notes on Open Gate 1 Proposals

### A. Review of Michell's ERD, Mapping & Migration ([PR #11](https://github.com/andreirtc/distributed-dbms-optimization/pull/11))
- [x] **Endorse `R5` (Defer secondary indexes to Gate 3):** Keeping Migration `0001` to PKs and `UNIQUE` constraints only ensures JC can capture genuine unindexed sequential-scan baselines before Michell applies `0003_*`.
- [x] **Endorse `R3` (`is_synthetic` provenance flag) & `R6` (explicit PKs, zero sequences in Tier 1):** Meets `AGENTS.md` Rule 8 and Gate 4 logical replication rules.
- [ ] **Action item before Gate 4 (seconding Rei's & Codex's review comments):**
  1. Ensure `pickup_at` and `created_at` (`R2`: `CHECK (pickup_at >= created_at)`) are computed using the **same PostgreSQL transaction timestamp (`now()`)** for `asap` orders so LAN clock skew between Menard (`Windows 1`) and Michell (`Windows 3`) cannot trigger false `CHECK` failures.
  2. Document an **explicit table list** for the Gate 4 `CREATE PUBLICATION` (excluding `alembic_version`) in `site-docs/migration-plan.md`.
- [ ] **Repo hygiene blocker:** `main` still needs a root `.gitignore` covering `.env`, `.venv/`, `__pycache__/`, `node_modules/`, `*.dump`, `*.backup`, `pgdata/`, and bulk CSV outputs before Gate 2 coding begins across branches.

### B. Review of Menard's Storefront API Contract ([PR #12](https://github.com/andreirtc/distributed-dbms-optimization/pull/12))
- [x] **Health endpoint split:** `GET /health` (process liveness) vs. `GET /api/v1/health` (`SELECT 1` DB readiness returning `200`/`503`) cleanly separates API liveness from PostgreSQL availability for HAProxy/monitoring and Locust smoke tests.
- [x] **Idempotency & conflict semantics (`POST /api/v1/orders`):**
  - `200` on new order or identical UUID+hash retry, `409` on insufficient stock or UUID reuse with a different payload, `422` on validation/business-rule errors (`1–25` lines, qty `1–12`, hot-drink `ice` rejection).
  - For Locust load testing, **retry scenarios** (re-sending the same `order_id` + payload after simulated timeout/503) and **contention scenarios** (`409` on depleted `branch_stock`) are well-defined. Note: Locust tests should treat expected `409` conflict tests explicitly with `catch_response=True` when testing contention, while normal order flows assert `200`.
- [ ] **Clarification to record before locking Gate 1:**
  - Confirm `GET /api/v1/catalog` stays unfiltered for Gate 2 (`29` → `120` products) while server-side SQL aggregation/queue queries are benchmarked directly in Gate 3 via `benchmarks/sql/workloads.sql` (and optionally exposed as read-only admin/monitoring queries later).
  - Confirm `GET /api/v1/orders/{order_id}` is safe to route to **read replicas** in Gate 4 only with awareness of replication lag right after `POST /api/v1/orders` (read-your-own-writes immediately after checkout should read from Primary or use the `POST` receipt response).

### C. Review of Ralph's Prototype & Locust Smoke Test ([PR #8](https://github.com/andreirtc/distributed-dbms-optimization/pull/8))
- [x] `benchmarks/locust/pickup_smoke.py` matches PR #12's `GET /api/v1/health` and `GET /api/v1/catalog` shapes.
- [ ] **Gate 3 coordination:** After Gate 1 approval, extend Locust scenarios with weighted browse + `POST /api/v1/orders` + `GET /api/v1/orders/{order_id}` tasks and standardized `--csv` exports for `monitoring/`.

---

## 4. Team Sign-Off Checklist (Blockers Before Gate 2)

- [x] **Formal project lead & merge sign-off owner** confirmed by JC (`@jcfe13`) — awaiting teammate acknowledgment in Issue #1.
- [ ] **Root `.gitignore`** added to `main` via reviewed PR.
- [ ] **All 6 members** acknowledge `site-docs/erd.md`, `site-docs/data-mapping.md`, `site-docs/migration-plan.md` (PR #11), and `site-docs/api-contract.md` (PR #12).
- [ ] **Diane (Issue #5)** posts macOS PostgreSQL 18 tool inventory and LAN/HAProxy Gate 1 checklist.
- [ ] **Menard (Issue #2)** posts Windows 1 Python/Node/Git versions and FastAPI `/health` verification.
- [ ] **JC (Issue #1)** installs Python 3.12+ on Windows 2 before Gate 3 metric-collector scripts.

---

## 5. Standard Git & Pull-Request Workflow (All 6 Members)

1. **Sync `main` before starting new work:**
   ```bash
   git switch main
   git pull origin main
   git switch -c feat/<your-name>-<short-task>
   ```
2. **Edit only your assigned folder(s)** (`AGENTS.md` Rule 3). Never modify another member's module or shared schema/API files without review.
3. **Stage specific files only** (never blind `git add .` when `.env` or local data files might exist):
   ```bash
   git status
   git add path/to/your/file
   git diff --cached
   ```
4. **Commit and push your branch (never push to `main`):**
   ```bash
   git commit -m "feat: concise summary of change"
   git push -u origin feat/<your-name>-<short-task>
   ```
5. **Open a Pull Request on GitHub** targeting `main`, include:
   - Summary of files changed and Gate number
   - Exact OS commands run and **observed** output (no fabricated tests)
   - Explicit confirmation of whether shared schema/API contracts changed
   - Request peer + project-lead review before merging (no self-merge).
