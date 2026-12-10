# Team DBMS Learning Guide (Option B + Defense & Job Skills)

> **Who this is for:** All six members of the Distributed Coffee Shop DBMS team—starting from zero assumptions.
> **Goal:** Every member can set up PostgreSQL 18, read our **Option B** schema, run real SQL/transactions/backups/benchmarks, review PRs honestly, and answer professor and job-interview questions without guessing.

---

## Our Running Example (Used in Every Module)

Every lesson traces **one real pickup order**:
- **Customer:** Logged-in user `ana@example.com` *(or a guest with no account)*
- **Branch:** `valenzuela` (`Valenzuela`)
- **Pickup slot:** `30m` (30 minutes from checkout)
- **Items:**
  1. `1 × Café Latte` (Hot, 16 oz) — **₱150** (`15000` centavos)
  2. `1 × Ham & Cheese Croissant` (Warmed) — **₱165** (`16500` centavos)
- **Order total:** **₱315** (`31500` centavos)

---

## Fixed Team Workflow (Use This for Every Task)

1. **Learn (15–20 min):** Read the matching module below and run its commands on your own laptop.
2. **Draft:** Work on a feature branch (`feat/<name>-<task>`) for **one small scope only**.
3. **Explain-Back:** In your PR description, write in your own words:
   - What problem this PR solves (2 sentences)
   - Exact commands you ran + pasted real output
   - Plain-English answers to 2 defense questions from the module
4. **Peer Review:** One teammate + project lead (JC) checks scope, safety, and asks 1 real question.
5. **Merge:** Only merge after the author answers the question and checks pass. **No blind AI merges.**

---

## Visual Interactive Lab (100% Offline)

Prefer learning interactively? Open [`visual-lab.html`](visual-lab.html) in your browser for the `kro.`-themed **16-Lesson W3Schools-Style DBMS Academy** (100% offline): starts from SQL basics (`DB/Schema/Tables`, `CREATE TABLE`, live `SELECT`/`WHERE`/`ORDER BY` runner, live `INSERT`/`UPDATE`/`DELETE` safety guard) up through Option B `JOIN`s/`JSONB`/7-table ERD, 4-folder architecture map, `FOR UPDATE` deadlock proof, `Argon2id` & guest security, 1M-row `EXPLAIN ANALYZE` & B-Tree `CREATE INDEX` validator, slow top-down WAL replication & HAProxy simulator, Defense Playbook, 19 Q&As, and a 6-question Mastery Exam:

```powershell
# Windows (PowerShell, from repo root):
py -3 -m http.server 4174 --bind 127.0.0.1 --directory site-docs/learn
```

```bash
# macOS / Linux / Chromebook (from repo root):
python3 -m http.server 4174 --bind 127.0.0.1 --directory site-docs/learn
```

Then open `http://127.0.0.1:4174/visual-lab.html` (no internet or npm install needed).

---

## Curriculum Map

Everyone completes **Modules 1–3** hands-on. Role owners lead **Modules 4–6**, and everyone reads all six before defense.

| Module | File | Focus | Lead Owner |
|---|---|---|---|
| **01** | [01-postgres-setup.md](01-postgres-setup.md) | PostgreSQL 18 install, `psql`, roles, `scram-sha-256`, `pg_hba.conf`, safe local test DBs | Michell, Rei, Diane *(all run)* |
| **02** | [02-option-b-schema-and-sql.md](02-option-b-schema-and-sql.md) | Option B 6–7 tables, PK/FK/`CHECK`, centavos vs. float, `ON DELETE RESTRICT`, `JSONB`, joins | Michell *(all run)* |
| **03** | [03-transactions-and-locking.md](03-transactions-and-locking.md) | ACID, `BEGIN`/`COMMIT`/`ROLLBACK`, `SELECT ... FOR UPDATE`, deadlocks, idempotent retries | Menard & Michell *(all run)* |
| **04** | [04-auth-api-and-security.md](04-auth-api-and-security.md) | Argon2/bcrypt password hashing, `HttpOnly` cookies, parameterized SQL, ownership checks | Menard |
| **05** | [05-backups-and-benchmarks.md](05-backups-and-benchmarks.md) | `pg_dump -Fc`/`-Fp`, `pg_restore`, `EXPLAIN (ANALYZE, BUFFERS)`, indexes, Locust p95 | Rei, JC & Ralph |
| **06** | [06-replication-and-haproxy.md](06-replication-and-haproxy.md) | `wal_level = logical`, publications/subscriptions, DDL/sequence limits, lag, HAProxy TCP | Diane, Rei & Michell |

---

## How to Report Your Progress

Track completion in **GitHub Issue #15** (*Team Learning Track & Option B Schema Direction*). After finishing a module, comment on Issue #15 with:
1. Your name + laptop (e.g., `Rei — Windows 4`)
2. Module number completed
3. One command you ran yourself + its real output
4. One question you still want clarified

> **Important:** These labs use a **disposable local practice database** (`coffee_learn`). Never run practice `DROP DATABASE` or test inserts against the shared team primary database.
