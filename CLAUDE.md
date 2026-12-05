# CLAUDE.md

Engineering standards for any agent or human working in this repository. These are defaults, not dogma: when a rule conflicts with the existing conventions of the codebase, follow the codebase and point out the conflict. When a rule conflicts with correctness, security, or data integrity, those win.

---

## 1. How to Work

- **Understand before changing.** Read the surrounding code, its callers, and its tests before editing. Match existing patterns, naming, layering, and error-handling style. Consistency beats your personal preference.
- **Smallest correct change.** Solve the problem asked. Do not refactor, rename, reformat, or "clean up" unrelated code in the same change. If you see something worth fixing, mention it separately.
- **No speculative generality.** Do not add abstractions, config flags, plugin points, or interfaces for hypothetical future needs. Three concrete cases justify an abstraction; one does not.
- **Make it work, make it right, then (only if measured) make it fast.**
- **Ask when the decision is a product or architecture call** (data model changes, public API shape, new dependencies, new infrastructure). Decide yourself when it is a local implementation detail.
- **Leave the codebase verifiably working.** Run the relevant tests, linters, and type checks before declaring a task done. If you could not run them, say so explicitly.
- **Never claim something works without evidence.** Report what you ran and what the output was.

---

## 2. Design Principles

### Simplicity
- Prefer boring, well-understood technology and patterns over clever ones.
- Code is read far more than it is written. Optimize for the next reader.
- A function should do one thing at one level of abstraction. If you need "and" to describe it, split it.
- Prefer explicit over implicit: no hidden side effects, no magic globals, no action at a distance.
- Delete dead code; don't comment it out. Version control remembers.

### Boundaries and Layering
- Keep a clear separation between **transport** (HTTP/RPC/CLI/queue handlers), **domain/business logic**, and **infrastructure** (DB, cache, external APIs).
- Handlers parse, validate, authorize, delegate, and serialize. They do not contain business rules or raw queries.
- Business logic must not depend on framework request/response objects. It should be testable without a running server.
- Dependencies point inward: infrastructure depends on domain abstractions, never the reverse.
- Inject dependencies (DB sessions, clients, clocks, config) rather than importing global singletons inside logic.

### Cohesion and Coupling
- Group code by feature/domain, not by technical type, when the codebase allows it.
- Modules expose a small, intentional public surface. Treat everything else as private.
- Avoid circular dependencies. If two modules need each other, a third concept is missing.
- Don't leak storage models (ORM entities) through public APIs. Map to explicit request/response schemas.

### Immutability and State
- Prefer pure functions and immutable data. Isolate mutation and I/O at the edges.
- Avoid shared mutable state across requests. Assume every request may run concurrently with every other.
- Servers should be stateless; persistent state lives in the datastore, ephemeral shared state in a cache — never in process memory that a second instance won't see.

---

## 3. API Design

- **Contracts are promises.** Never make a breaking change to a public API (removing/renaming fields, changing types, changing semantics, tightening validation) without versioning or an explicit migration plan.
- Additive changes only for existing versions: new optional fields, new endpoints.
- Use consistent resource naming, plural nouns, and correct HTTP semantics:
  - `GET` is safe and idempotent. `PUT`/`DELETE` are idempotent. `POST` is not — support idempotency keys for operations that create side effects (payments, notifications, external calls).
  - Use proper status codes: `400` validation, `401` unauthenticated, `403` unauthorized, `404` not found, `409` conflict, `422` semantic validation (if the codebase uses it), `429` rate limited, `5xx` only for server faults.
- **One error shape across the whole API.** Errors include a stable machine-readable code, a human-readable message, and optional field-level details. Never return stack traces, SQL, or internal identifiers to clients.
- Paginate every list endpoint. Prefer cursor-based pagination for large or frequently changing collections. Enforce a maximum page size.
- Timestamps in UTC, ISO-8601. IDs are opaque to clients.
- Validate all input at the boundary with explicit schemas. Reject unknown or malformed input early; don't silently coerce.
- Be strict in what you send, explicit about what you accept.

---

## 4. Data and Persistence

- **Schema changes go through migrations.** Never modify the schema by hand or rely on auto-create in non-local environments. Migrations must be committed, reviewed, and reversible where feasible.
- **Migrations must be safe to run against live traffic:**
  - Expand → migrate → contract. Add new columns as nullable or with defaults, backfill, switch reads/writes, then remove the old column in a later release.
  - Never rename or drop a column that running code still reads.
  - Be cautious with operations that lock large tables (adding indexes, type changes, non-null constraints on big tables). Use concurrent/online variants where the database supports them.
- Enforce integrity in the database, not only in application code: primary keys, foreign keys, unique constraints, `NOT NULL`, check constraints.
- Wrap multi-step writes that must succeed or fail together in a transaction. Keep transactions short; never make network calls to external services inside a DB transaction.
- **Avoid N+1 queries.** Be deliberate about eager vs. lazy loading. Look at the queries your code generates.
- Add indexes to support real query patterns (filters, joins, sort orders). Don't index speculatively.
- Never build queries via string concatenation with user input. Always use parameterized queries or the ORM's query builder.
- Use soft deletes only when there is a real business need (audit, recovery); they complicate every query.
- Store money as integer minor units or fixed-precision decimals, never floats.

---

## 5. Error Handling

- **Fail fast and loud on programmer errors; handle expected failures gracefully.** Distinguish between the two.
- Never swallow exceptions. No empty `catch`/`except` blocks. If you catch, either handle it meaningfully, add context and re-raise, or log and convert to a well-defined error.
- Catch the narrowest exception type possible. Don't catch broad base exceptions except at top-level boundaries (request handler, worker loop) where they are logged and converted.
- Define domain-specific error types and map them to transport-level responses in one place, not scattered across handlers.
- Error messages should say what went wrong and, where useful, what to do about it — without leaking sensitive data.
- Clean up resources deterministically (context managers, `defer`, `finally`, `using`).

---

## 6. Security

Security is a default, not a feature. Treat every input as hostile.

- **Never commit secrets.** No keys, tokens, passwords, or connection strings in code, tests, fixtures, logs, or commit messages. Load them from environment/secret managers. Never read, print, or copy the contents of `.env` or credential files into output.
- **Authentication and authorization on every endpoint** unless it is deliberately public — and deliberately public endpoints should be obvious in code. Check authorization at the resource level (can *this* user access *this* object?), not just "is logged in". Guard against IDOR.
- Hash passwords with a slow, salted algorithm (argon2, bcrypt, scrypt). Store only hashes of API keys/tokens; show the raw value once at creation. Compare secrets in constant time.
- Validate, sanitize, and bound all input: size limits on bodies, strings, arrays, and uploads.
- Use parameterized queries; escape output for its context; never `eval` or shell-out with user input.
- Apply the principle of least privilege to service accounts, DB users, tokens, and scopes.
- Rate-limit authentication and expensive endpoints.
- Don't log secrets, tokens, passwords, full payment details, or unnecessary PII. Redact at the logging layer.
- Keep security-relevant config (CORS, CSRF, host validation, TLS, cookie flags) restrictive by default. If you loosen one, justify it in a comment and limit it to the environments that need it.
- Pin and review dependencies. Don't add a dependency for something trivial; every dependency is attack surface and maintenance cost.

---

## 7. Reliability and Resilience

- **Every network call has a timeout.** No unbounded waits on databases, HTTP clients, queues, or locks.
- Retry only idempotent operations, with exponential backoff and jitter, and a bounded retry count.
- Design for partial failure: downstream services will be slow, down, or return garbage. Decide explicitly whether to fail, degrade, or fall back.
- Make background jobs and message consumers **idempotent** — they will be delivered more than once.
- Use the outbox pattern (or equivalent) when a DB write and an event/message must both happen reliably; don't dual-write and hope.
- Bound everything: queue sizes, batch sizes, connection pools, concurrency, memory, payload sizes.
- Handle graceful shutdown: stop accepting work, finish in-flight work, release resources.
- Provide health checks that reflect real readiness (dependencies reachable), separate from liveness.

---

## 8. Concurrency

- Assume concurrent requests can touch the same rows. Use DB constraints, optimistic locking (version columns), or `SELECT ... FOR UPDATE` to prevent lost updates and race conditions.
- Check-then-act on shared state is a bug unless it is atomic. Prefer atomic operations (upserts, conditional updates, unique constraints) over read-modify-write in application code.
- Don't block the event loop / async runtime with synchronous I/O or CPU-heavy work. Know whether the code path is sync or async and stay consistent.
- Never hold locks across network calls.

---

## 9. Observability

- Use **structured logging** (key-value / JSON), not string interpolation. Include a request/correlation ID on every log line in a request's lifecycle, and propagate it to downstream calls.
- Log levels mean something: `ERROR` = needs human attention; `WARN` = unexpected but handled; `INFO` = significant business events; `DEBUG` = diagnostic detail. Don't log at `ERROR` for expected client errors (4xx).
- Log at boundaries and decision points, not every line. Avoid logging in tight loops.
- Emit metrics for the things you'd want during an incident: request rate, error rate, latency (percentiles, not averages), queue depth, external dependency latency/errors.
- New features that can fail in production should be diagnosable from logs and metrics alone, without attaching a debugger.

---

## 10. Performance

- Don't optimize without measurement. But don't write obviously quadratic code either.
- Know the cost of what you call: queries per request, payload sizes, round trips.
- Push filtering, sorting, and aggregation to the database instead of loading everything into memory.
- Cache deliberately: define the key, TTL, invalidation strategy, and what happens on a stale or cold cache. A cache without an invalidation story is a bug waiting to happen.
- Stream or paginate large result sets; never load unbounded data into memory.
- Move slow, non-critical work (emails, webhooks, reports) off the request path into background jobs.

---

## 11. Testing

- **Every behavior change comes with tests.** Bug fixes start with a failing test that reproduces the bug.
- Test behavior through public interfaces, not implementation details. Tests should survive a refactor that doesn't change behavior.
- Test pyramid: many fast unit tests for business logic; integration tests for DB, API contracts, and boundaries; a few end-to-end tests for critical flows.
- Cover the unhappy paths: validation failures, auth failures, not-found, conflicts, downstream errors, timeouts, empty and boundary inputs.
- Tests must be deterministic and isolated: no reliance on test order, wall-clock time, randomness without seeds, or shared mutable state. Inject clocks and ID generators.
- Prefer real dependencies (e.g., a real test database) over mocks for data-layer tests. Mock at system boundaries (third-party APIs), not internal collaborators.
- Never weaken, skip, or delete a test to make a build pass. If a test is wrong, fix it and explain why.
- Name tests by the behavior they verify: `test_<unit>_<scenario>_<expected_outcome>`.

---

## 12. Code Style and Readability

- Follow the project's formatter and linter. Don't fight them, and don't reformat files you didn't otherwise change.
- Names reveal intent. Avoid abbreviations, single-letter names (outside trivial loops), and vague names like `data`, `info`, `manager`, `helper`, `util`.
- Use types/type hints on all public functions and data structures. Make illegal states unrepresentable where the language allows.
- Prefer early returns and guard clauses over deep nesting.
- No magic numbers or strings — name them as constants or enums.
- Comments explain **why**, not **what**. If code needs a comment to explain what it does, first try to make the code clearer. Do comment non-obvious constraints, workarounds, and trade-offs.
- Keep functions short and files focused. Large files and long functions are a signal to split, not a rule to obey blindly.
- Don't leave `TODO`s without context; include what and why (and a ticket reference if one exists).

---

## 13. Configuration

- Configuration comes from the environment (twelve-factor). The same build artifact runs in every environment.
- Validate config at startup and fail fast if required values are missing or invalid.
- Provide safe defaults for local development only; never default to insecure settings in production.
- Keep a documented example config (e.g., `.env.example`) with every variable and no real values. Update it when you add a variable.
- Feature flags for risky changes; remove flags once fully rolled out.

---

## 14. Dependencies

- Justify every new dependency: is it maintained, widely used, appropriately licensed, and worth its weight versus a few lines of code?
- Pin versions via the project's lockfile/requirements mechanism. Update the manifest when you add or remove a package.
- Don't introduce a second library that does what an existing dependency already does.

---

## 15. Git and Change Hygiene

- One logical change per commit. Commit messages: imperative mood, concise subject, body explaining *why* when not obvious.
- Never commit generated artifacts, virtual environments, local databases, editor files, or secrets. Keep `.gitignore` current.
- Don't rewrite shared history. Don't force-push to shared branches.
- Do not commit, push, or open PRs unless asked.
- Keep diffs reviewable. If a change is getting large, propose splitting it.

---

## 16. Documentation

- Update the README / docs when you change setup steps, environment variables, public APIs, or operational behavior.
- Public API changes should be reflected in the API spec/schema (e.g., OpenAPI) if the project maintains one.
- Record significant architectural decisions briefly (context, decision, consequences) — an ADR or a section in the docs.

---

## 17. Before Declaring a Task Done

- [ ] The change does what was asked — no more, no less.
- [ ] Code follows existing patterns and layering of the codebase.
- [ ] Inputs validated; authz enforced; no secrets or sensitive data in code or logs.
- [ ] Errors handled explicitly; network calls have timeouts.
- [ ] Schema changes are in migrations and safe for live traffic.
- [ ] No N+1 queries or unbounded reads introduced.
- [ ] Tests added/updated and passing; linters and type checks pass.
- [ ] Docs, example config, and dependency manifests updated where relevant.
- [ ] Summary to the user states what changed, what was verified, and anything left undone or risky.
