# Module 01 — PostgreSQL 18 Setup, `psql`, Roles & Authentication

**Why it matters:** Every backend/DB engineer has to install PostgreSQL, verify it is running, connect safely from the terminal, and understand why passwords and network bindings are configured the way they are.

---

## 1. Plain-English Concepts & Small Details That Matter

- **PostgreSQL Server (Cluster) vs. Database vs. `psql`:**
  - The **server (cluster)** is the background program listening on a port (default `5432`) that manages storage and locks.
  - Inside one server you can have multiple **databases** (e.g., default `postgres`, practice `coffee_learn`, project `coffee_db`).
  - **`psql`** is the command-line client you type SQL into. `DBeaver` and `pgAdmin` are GUI clients that talk to the same server.
- **Port `5432` & `localhost` (`127.0.0.1`):**
  - `127.0.0.1` (`localhost`) means *only programs on this exact laptop* can connect.
  - Until Gate 4 (private LAN), PostgreSQL **must stay on `localhost` only** (`listen_addresses = 'localhost'` in `postgresql.conf`). Never open it to `0.0.0.0` on public/campus Wi-Fi.
- **Roles (Users) & Least Privilege:**
  - `postgres` is the **superuser** (can delete anything). Never put the `postgres` superuser password in your FastAPI `.env` or share it in group chat.
  - In production and real jobs, you create a dedicated **application role** (e.g., `coffee_app`) with only `SELECT, INSERT, UPDATE` on app tables, and a **read-only role** (e.g., `coffee_readonly`) for JC's monitoring dashboard and replicas.
- **`pg_hba.conf` & `scram-sha-256` vs. `trust`:**
  - `pg_hba.conf` ("Host-Based Authentication") controls *who* can connect, from *which IP*, and *how* they prove their identity.
  - **`scram-sha-256`** is PostgreSQL 18's secure password challenge-response method (the raw password is never sent over the wire in reusable form).
  - **`peer`** (Linux Unix sockets only) lets your logged-in OS account connect without a password locally.
  - **`trust`** skips password checks completely — **never use `trust` over a network**.
- **Environment variables instead of hardcoded passwords:**
  - Pass connection details via `DATABASE_URL` or `PGHOST`/`PGPORT`/`PGUSER`/`PGDATABASE`/`PGPASSWORD` in a local `.env` file that is in `.gitignore`. Commit only `.env.example` with fake placeholders.

---

## 2. Hands-On Lab: Verify PostgreSQL 18 & Create Your Practice DB

Run the commands for **your** OS. *(JC on Windows 2 skips installing PostgreSQL Server to save SSD space and can verify `git` + `python` + `DBeaver` instead.)*

### Windows PowerShell (Michell — Win 3, Rei — Win 4, Menard — Win 1 if testing locally)
```powershell
# 1. Check PostgreSQL client version (add PG18 bin to PATH or use full path)
psql --version

# 2. Check the Windows service is running
Get-Service postgresql*

# 3. Connect to the default 'postgres' database as superuser (enter your local install password)
psql -h 127.0.0.1 -p 5432 -U postgres -d postgres
```

### macOS Apple Silicon (Diane — MacBook M2)
```bash
# 1. Check Homebrew and PostgreSQL 18 service
brew --version
brew services list | grep postgresql

# 2. Check psql version and server readiness
"$(brew --prefix postgresql@18)/bin/psql" --version
"$(brew --prefix postgresql@18)/bin/pg_isready" -h localhost -p 5432

# 3. Connect to the default 'postgres' database
"$(brew --prefix postgresql@18)/bin/psql" -h localhost -p 5432 -d postgres
```

### ChromeOS Linux (Ralph — Chromebook)
```bash
# Check client/server tools (Chromebook prototype uses isolated local cluster via run_local.sh)
psql --version
python3 --version
```

### Inside `psql` — Run These 6 Essential Commands

Once you see the `postgres=#` prompt, type each command and watch what it prints:

```sql
-- 1. Confirm exact PostgreSQL version (shared target is 18.x)
SELECT version();

-- 2. Confirm where PostgreSQL is listening (should be 'localhost' right now)
SHOW listen_addresses;
SHOW port;

-- 3. Check your current user and database
SELECT current_user, current_database();

-- 4. Create a safe disposable practice database for Modules 02–03
CREATE DATABASE coffee_learn;

-- 5. Switch into your new practice database
\c coffee_learn

-- 6. List tables (empty right now) and inspect psql meta-commands
\dt
```

### Essential `psql` Cheat Sheet (Memorize These 6)
| Command | What it does |
|---|---|
| `\l` | List all databases on this server |
| `\c coffee_learn` | Connect/switch to `coffee_learn` |
| `\dt` | List all tables in the current database |
| `\d pickup_orders` | Show columns, types, PK, FK, indexes, and constraints of a table |
| `\du` | List database roles (users) and their privileges |
| `\q` | Quit `psql` cleanly |

> **Small detail that trips up beginners:** Every SQL statement ends with a semicolon `;`, but `psql` backslash commands (`\dt`, `\c`, `\q`) do **not** need a semicolon. If your prompt changes from `coffee_learn=#` to `coffee_learn-#`, you forgot a `;` — type `;` and press Enter (or `Ctrl+C` to cancel).

---

## 3. Expected Output & Self-Verification

You passed Module 01 if you see:
- `PostgreSQL 18.x` from `SELECT version();` *(or `17.12` on Chromebook's isolated Debian test cluster—note the difference honestly!)*
- `listen_addresses` = `localhost`
- `\c coffee_learn` prints: `You are now connected to database "coffee_learn" as user ...`

---

## 4. Professor Defense Q&A

1. **Q: Why shouldn't FastAPI connect to PostgreSQL using the `postgres` superuser account?**
   **A:** Principle of least privilege. If the web app ever has a bug or security flaw, a limited app role can only read/write app tables—it cannot drop databases, alter system settings, or read other databases.
2. **Q: What does `listen_addresses = 'localhost'` protect against?**
   **A:** It ensures PostgreSQL only accepts connections from the same machine (`127.0.0.1`), preventing strangers on the same Wi-Fi from trying to connect to port `5432` before we configure a private LAN and strict `pg_hba.conf` rules in Gate 4.
3. **Q: What is the difference between `scram-sha-256` and `trust` authentication?**
   **A:** `scram-sha-256` verifies a salted cryptographic password proof without sending the plaintext password; `trust` allows anyone matching the host rule to log in with no password at all.
4. **Q: Why do we keep `.env` out of Git and commit `.env.example` instead?**
   **A:** Because our GitHub repo is public. Committing real database passwords exposes credentials permanently in Git history; `.env.example` documents the required variable names using safe placeholders.
