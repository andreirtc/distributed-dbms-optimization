# Module 04 — Local Auth, FastAPI Architecture & Database Security

**Lead Owner:** Menard (Windows 1) — *Everyone reads this to understand how the website talks safely to PostgreSQL.*
**Why it matters:** Authentication, SQL injection prevention, server-side pricing, and access control are the top security questions in both university defenses and junior backend interviews.

---

## 1. Plain-English Concepts & Small Details That Matter

### A. Browser → FastAPI → PostgreSQL (Never Browser → PostgreSQL!)
The browser **never** holds a database password or opens a PostgreSQL connection. It only calls HTTP endpoints on Menard's FastAPI server (`GET /api/v1/catalog`, `POST /api/v1/orders`, etc.), and FastAPI runs parameterized SQL against PostgreSQL.

### B. Safe Local Passwords (No Cloud Auth, Never Plaintext)
- **Never store plaintext passwords** (`'secret123'`). If anyone sees the `users` table, every password is leaked.
- **Never use plain SHA-256/MD5 for passwords.** SHA-256 is designed to be *fast* (billions of guesses per second on a GPU).
- **Use Argon2 (`argon2-cffi` / `pwdlib`) or `bcrypt`:** They are **slow by design** and automatically add a unique random **salt** to every user's password. Even if two users pick the exact same password, their `password_hash` strings look completely different.
- **On login:** FastAPI fetches the user by `email`, runs `verify_password(plain_input, user.password_hash)`, and returns the same generic error (`"Invalid email or password"`) whether the email or password was wrong (so attackers can't easily guess which emails exist).

### C. Local Sessions (`HttpOnly` Cookie + `user_sessions` Table)
- On successful login, FastAPI generates a random 32-byte token (`secrets.token_urlsafe(32)`), stores its hash + `user_id` + `expires_at` in `user_sessions`, and sets a browser cookie:
  - `HttpOnly`: JavaScript in the browser cannot read or steal the cookie.
  - `SameSite=Lax`: Protects against cross-site form forgery (CSRF) on state-changing requests.
- On logout (`POST /api/v1/auth/logout`), FastAPI deletes that row from `user_sessions` and clears the cookie.
- **Zero cloud dependency:** Everything stays 100% offline inside local PostgreSQL.

### D. Account Ownership & Guest Checkout (Stopping IDOR Bugs)
**IDOR (Insecure Direct Object Reference)** is when User A changes a URL or query parameter to peek at User B's orders.
- **My Order History (`GET /api/v1/me/orders`):** Never trust a `user_id` sent by the browser! Always read `current_user.user_id` from the server-side session cookie and query:
  ```sql
  SELECT order_id, branch_code, pickup_at, total_cents, created_at
  FROM pickup_orders
  WHERE user_id = %s
  ORDER BY created_at DESC
  LIMIT 20;
  ```
- **Single Receipt (`GET /api/v1/orders/{order_id}`):**
  - If the order has a `user_id`, require the requester to be logged in as **that exact `user_id`** (otherwise return `403 Forbidden` or `404 Not Found`).
  - If the order is a **guest order** (`user_id IS NULL`), checkout still works without logging in, and the customer views the receipt using their unguessable UUID `order_id`.

### E. Parameterized SQL (Stopping SQL Injection)
- **DANGEROUS (never write this!):**
  ```python
  # BAD: attacker types "' OR '1'='1" as email and bypasses login!
  cursor.execute(f"SELECT * FROM users WHERE email = '{email}'")
  ```
- **SAFE (always write this!):**
  ```python
  # GOOD: PostgreSQL treats %s strictly as data, never as SQL commands
  cursor.execute("SELECT user_id, password_hash FROM users WHERE email = %s", (email,))
  ```
  SQLAlchemy ORM and `psycopg` `%s` placeholders both use parameterized queries automatically when used properly.

### F. Server-Side Pricing & Option B JSONB Validation
- When the browser submits our ₱315 order, it sends **only** `product_slug`, `quantity`, and `selected_options` — **never** a trusted price.
- FastAPI loads the real `price_cents` and allowed `options_json` from `products` in PostgreSQL, verifies every chosen option exists (and obeys single-select vs. multi-select rules), calculates `15000 + 16500 = 31500` on the server, and saves the order.

### G. Process Health vs. Database Readiness
- `GET /health` (or `/api/v1/health/live`): proves FastAPI is running.
- `GET /api/v1/health` (readiness): runs `SELECT 1` on PostgreSQL and returns `200 {"status": "ok"}` if the DB answers, or `503 Service Unavailable` if PostgreSQL is down.

---

## 2. Hands-On Lab: Verify Parameterized Queries & Ownership Check

### Step A — Test FastAPI `/health` locally (Windows PowerShell or Linux/macOS)
```powershell
# Windows (Menard): inside your project .venv
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```
In a second terminal:
```bash
curl -i http://127.0.0.1:8000/api/v1/health
```
Expect `HTTP/1.1 200 OK` and `{"status":"ok"}`.

### Step B — Test Ownership Isolation in `coffee_learn` (`psql`)
```sql
-- Create two sample users (pretend password_hash is an Argon2 hash)
INSERT INTO users (user_id, email, password_hash, full_name) VALUES
  ('11111111-1111-4111-8111-111111111111', 'ana@example.com', '$argon2id$demo_hash_ana', 'Ana'),
  ('22222222-2222-4222-8222-222222222222', 'ben@example.com', '$argon2id$demo_hash_ben', 'Ben');

-- Link our ₱315 order to Ana
UPDATE pickup_orders
SET user_id = '11111111-1111-4111-8111-111111111111'
WHERE order_id = '00000000-0000-4000-8000-000000000315';

-- Ana's order history returns 1 row:
SELECT order_id, total_cents FROM pickup_orders
WHERE user_id = '11111111-1111-4111-8111-111111111111'
ORDER BY created_at DESC;

-- Ben's order history returns 0 rows (cannot see Ana's ₱315 order!):
SELECT order_id, total_cents FROM pickup_orders
WHERE user_id = '22222222-2222-4222-8222-222222222222'
ORDER BY created_at DESC;
```

---

## 3. Professor Defense Q&A

1. **Q: Why do you use Argon2 or bcrypt instead of SHA-256 for user passwords?**
   **A:** SHA-256 is extremely fast, which helps attackers brute-force leaked hashes. Argon2/bcrypt are intentionally slow, memory-hard (Argon2), and add a unique random salt per password.
2. **Q: How do you stop User B from viewing User A's order history?**
   **A:** FastAPI resolves the logged-in `user_id` strictly from the server-side `HttpOnly` session cookie (never from a browser-supplied `user_id` parameter) and filters every history query with `WHERE user_id = %s`.
3. **Q: Why can't the browser just send `total_cents: 31500` to FastAPI?**
   **A:** Any user can open browser DevTools and edit the request to `total_cents: 100` (₱1). FastAPI must always read authoritative prices and option surcharges from PostgreSQL.
4. **Q: How does your app prevent SQL injection?**
   **A:** Every query uses parameterized placeholders (`%s` in `psycopg` or bound parameters in SQLAlchemy) rather than string concatenation, so user input can never alter SQL syntax.
