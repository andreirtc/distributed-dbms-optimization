# Gate 1 Shared Review Checklist & Git Workflow (Option B)

> **Coordinator:** JC (`@johncarloesquillo13-hash`) — **Windows 2 (JC)** ([Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1))  
> **Purpose:** Track 6-member Gate 1 review of the shared **Option B** ERD, data mapping, API contract, migration plan, and learning track ([Issue #15](https://github.com/andreirtc/distributed-dbms-optimization/issues/15)) before locking contracts for Gate 2 implementation.

---

## 1. Formal Ownership & Repository Lead Confirmation

- **Repository Owner (GitHub):** `@andreirtc` hosts `andreirtc/distributed-dbms-optimization` and opened Issues #1–#6 and #15.
- **Proposed Project Lead / Review Coordinator (per Issue #1 & `site-docs/learn/README.md`):** **JC (`@johncarloesquillo13-hash`)** coordinates shared contract reviews, PR checks, and benchmark/monitoring alignment alongside `@andreirtc` as repository owner.
- **Status:** Pending explicit acknowledgment by teammates in [Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1) (do not mark finalized until acknowledged by the group).

---

## 2. Gate 1 Artifact & Team Review Status

| Member (Laptop) | Issue / PR | Gate 1 Deliverable | Current Status |
| --- | --- | --- | --- |
| **JC** (Windows 2) | [Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1) / [PR #14](https://github.com/andreirtc/distributed-dbms-optimization/pull/14) | Tool inventory (`Git 2.56.0`, `Python 3.13.9`, `DBeaver 26.2.5`), 4 Option B SQL workloads (`benchmarks/sql/`), monitoring plan (`monitoring/`), Gate 1 checklist | Updated to Option B (`PR #11` `0fb2bf0`) & Rei/Ralph review feedback. |
| **Michell** (Windows 3) | [Issue #3](https://github.com/andreirtc/distributed-dbms-optimization/issues/3) / [PR #11](https://github.com/andreirtc/distributed-dbms-optimization/pull/11) | Option B ERD (`site-docs/erd.md`), `data-mapping.md`, `migration-plan.md`, `schema/` (7 tables, `20261207_0001` Alembic migration) | Updated to Option B (`0fb2bf0`); ready for final team sign-off. |
| **Menard** (Windows 1) | [Issue #2](https://github.com/andreirtc/distributed-dbms-optimization/issues/2) / [PR #12](https://github.com/andreirtc/distributed-dbms-optimization/pull/12) | `site-docs/api-contract.md` + FastAPI `/health` | Open PR; needs alignment update to Option B + Release 1 auth (`register`, `login`, `logout`, `GET /api/v1/me/orders`). |
| **Rei** (Windows 4) | [Issue #4](https://github.com/andreirtc/distributed-dbms-optimization/issues/4) / [PR #10](https://github.com/andreirtc/distributed-dbms-optimization/pull/10) | `infra/backup/` (`pg_dump`/`pg_restore` drill + Replica B plan) | Updated (`ad77520`); independent of Option B, ready for final review. |
| **Diane** (MacBook M2) | [Issue #5](https://github.com/andreirtc/distributed-dbms-optimization/issues/5) / [PR #13](https://github.com/andreirtc/distributed-dbms-optimization/pull/13) | macOS PG 18 tool inventory, LAN/TCP checklist, Replica A & HAProxy plan | Open PR #13; independent of Option B, ready for team review. |
| **Ralph** (Chromebook) | [Issue #6](https://github.com/andreirtc/distributed-dbms-optimization/issues/6) / [PR #8](https://github.com/andreirtc/distributed-dbms-optimization/pull/8) / [Issue #9](https://github.com/andreirtc/distributed-dbms-optimization/issues/9) / [PR #16](https://github.com/andreirtc/distributed-dbms-optimization/pull/16) | `experiments/kro-local/` reference prototype (`PR #8`), `site-docs/learn/` curriculum (**PR #16 merged to `main` at `b295cff`**) | Learning guide live on `main`; PR #8 kept as Chromebook PG 17.12 reference. |

---

## 3. JC Review Notes on Open Gate 1 Proposals

### A. Review of Michell's Updated Option B Schema & Migration ([PR #11](https://github.com/andreirtc/distributed-dbms-optimization/pull/11) at `0fb2bf0`)
- [x] **Option B alignment (Issue #15):** Cleanly simplified from 10 tables to 7 tables — 6 replicated domain tables (`users`, `branches`, `products`, `branch_stock`, `pickup_orders`, `order_items`) + 1 Primary-only table (`user_sessions`), using `JSONB` for `products.options_json` and `order_items.selected_options` and 1-based `line_number >= 1`.
- [x] **Gate 3 benchmark readiness:** Migration `20261207_0001` keeps PKs and `UNIQUE` constraints only, deferring secondary composite indexes (`pickup_orders(user_id, created_at)`, `pickup_orders(branch_code, created_at)`) to `0002_*` so JC can measure genuine unindexed baselines first.
- [x] **Prior review items addressed:** Includes `pickup_order_timestamps()` single-clock `now()` helper (Codex P2 / Rei ASAP clock-skew fix), explicit 6-table `CREATE PUBLICATION` excluding `alembic_version` and `user_sessions`, `pg_stat_statements` + `jc_monitor` (`pg_monitor`) prerequisites, and applying Gate 3 index migrations on Replicas A & B before Gate 4 benchmarks.
- [ ] **Repo hygiene blocker:** `main` still needs a root `.gitignore` covering `.env`, `.venv/`, `__pycache__/`, `node_modules/`, `*.dump`, `*.backup`, `pgdata/`, and bulk CSV outputs before Gate 2 coding begins across branches.

### B. Review of Menard's Storefront API Contract ([PR #12](https://github.com/andreirtc/distributed-dbms-optimization/pull/12))
- [x] **Health endpoint split:** `GET /health` (process liveness) vs. `GET /api/v1/health` (`SELECT 1` DB readiness returning `200`/`503`) cleanly separates API liveness from PostgreSQL availability for HAProxy/monitoring and Locust smoke tests.
- [x] **Idempotency & conflict semantics (`POST /api/v1/orders`):** `200` on new order or identical UUID+hash retry, `409` on insufficient stock or hash mismatch, `422` on validation errors.
- [ ] **Required update per Issue #15 before Gate 1 closes:** Update `site-docs/api-contract.md` to match **Option B** (`products.options_json`, `order_items.selected_options`) and document Release 1 local auth routes (`register`, `login`, `logout`, `GET /api/v1/me/orders`, and guest vs. logged-in receipt ownership rules).
- [ ] **Gate 4 read-replica note:** `GET /api/v1/orders/{order_id}` and `GET /api/v1/me/orders` should account for replication lag immediately after `POST /api/v1/orders` (return saved receipt directly from Primary `POST` response).

### C. Review of Diane's Plan ([PR #13](https://github.com/andreirtc/distributed-dbms-optimization/pull/13)) & Rei's Drill ([PR #10](https://github.com/andreirtc/distributed-dbms-optimization/pull/10))
- [ ] Complete team review of PR #13 (confirming HAProxy TCP connection balancing vs. SQL routing and Gate 4 Replica A index rollout via Alembic).
- [ ] Complete team review of PR #10 (verifying safety guard before dropping practice DBs and Gate 4 Replica B index rollout via Alembic).

---

## 4. Team Sign-Off Checklist (Blockers Before Gate 2)

- [ ] **Formal project lead & merge sign-off owner** acknowledged by teammates in [Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1).
- [ ] **Root `.gitignore`** added to `main` via reviewed PR.
- [ ] **PR #11 (Michell — Option B schema)** reviewed and merged after Explain-Back check.
- [ ] **PR #12 (Menard — API contract)** updated to Option B + Release 1 auth, reviewed, and merged.
- [ ] **PR #14 (JC — benchmarks & monitoring)** updated to Option B + real `EXPLAIN (ANALYZE, BUFFERS)` output, reviewed, and merged.
- [ ] **PR #10 (Rei)** and **PR #13 (Diane)** reviewed and merged.
- [ ] **All 6 members** complete Modules 01–03 check-ins in [Issue #15](https://github.com/andreirtc/distributed-dbms-optimization/issues/15) per the Learn-Before-Merge rule.

---

## 5. Standard Git & Pull-Request Workflow (All 6 Members — Aligned with `site-docs/learn/README.md`)

1. **Learn first:** Read the matching module in `site-docs/learn/` and run its commands on your own laptop.
2. **Sync `main` and create a feature branch:**
   ```bash
   git switch main
   git pull origin main
   git switch -c feat/<your-name>-<short-task>
   ```
3. **Edit only your assigned folder(s)** (`AGENTS.md` Rule 3). Never modify another member's module or shared schema/API files without review.
4. **Stage specific files only** (never blind `git add .` when `.env` or local data files might exist):
   ```bash
   git status
   git add path/to/your/file
   git diff --cached
   ```
5. **Commit and push your branch (never push to `main`):**
   ```bash
   git commit -m "feat: concise summary of change"
   git push -u origin feat/<your-name>-<short-task>
   ```
6. **Open a Pull Request on GitHub** targeting `main` with an **Explain-Back**:
   - 2-sentence summary in your own words of what problem the PR solves
   - Exact OS commands run and **observed** output (no fabricated tests)
   - Plain-English answers to 2 defense questions from the relevant module
   - Explicit confirmation of whether shared schema/API contracts changed
7. **Peer Review & Merge:** One teammate + Project Lead checks scope/safety and asks **1 real question**. Merge **only** after the author answers the question and checks pass (**no self-merge, no blind AI merges**).
