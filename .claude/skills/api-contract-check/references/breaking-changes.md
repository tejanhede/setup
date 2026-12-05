# Breaking-Change Catalogue (FastAPI / Pydantic)

Use as a checklist during the semantic review. "Request" = data the client sends; "response" = data the client receives. The direction matters: **requests may become more permissive, responses may become more constrained** — anything else risks breaking someone.

---

## Endpoints and routing

| Change | Level | Notes |
|---|---|---|
| Remove a path or method | BREAKING | Deprecate first. |
| Rename / move a path, change router `prefix` | BREAKING | Keep the old route as an alias until clients migrate. |
| Add or remove a trailing slash | RISKY | FastAPI's `redirect_slashes` issues a 307; some clients drop bodies or auth headers on redirect, and redirects can break behind proxies that rewrite scheme/host. |
| Change path param type (`int` → `UUID`, `str` → `int`) | BREAKING | Old IDs now return 422. |
| Add a new route that shadows an existing one | BREAKING | Route order matters: `/items/{id}` declared before `/items/export` captures `export` as an id. |
| Change HTTP method | BREAKING | |
| Change `root_path`, mount point, or sub-application mount | BREAKING | |
| Mark `deprecated=True` | SAFE | Encouraged. |

## Parameters (query, path, header, cookie)

| Change | Level | Notes |
|---|---|---|
| Add a required parameter | BREAKING | Any param without a default is required in FastAPI. |
| Optional → required (remove default) | BREAKING | |
| Change default value | RISKY | Clients relying on the default get different behavior. Not always visible in OpenAPI. |
| Rename (incl. changing `alias=`) | BREAKING | FastAPI silently ignores unknown query params, so the old name is **silently dropped**, not rejected. |
| Remove a parameter | RISKY | Silently ignored by FastAPI — clients think they're filtering but aren't. |
| Tighten constraints (`ge`, `le`, `min_length`, `max_length`, `pattern`) | BREAKING | Previously valid requests now get 422. |
| Change single value → `list[...]` or vice versa | BREAKING | `?tag=a&tag=b` semantics change. |
| Header param underscore conversion (`convert_underscores`) changed | BREAKING | `x_token` ↔ `x-token`. |
| Add an optional parameter | SAFE | |

## Request bodies (Pydantic input models)

| Change | Level | Notes |
|---|---|---|
| Add a required field | BREAKING | |
| Optional → required | BREAKING | In Pydantic v2, `Optional[X]` **without** a default is still required. `x: Optional[int]` ≠ `x: Optional[int] = None`. |
| Remove a field | RISKY | Default `extra="ignore"` silently drops it — data loss without errors. With `extra="forbid"` it's BREAKING (422). |
| Rename a field / change `alias` | BREAKING | Old name silently ignored (or 422 with `extra="forbid"`). Check `populate_by_name`. |
| Change field type | BREAKING | Unless strictly widening (e.g. `int` → `int | str`). Watch for `strict=True` disabling coercion (`"1"` no longer accepted for `int`). |
| Remove an enum / `Literal` value | BREAKING | |
| Add a new `field_validator` / `model_validator` that rejects input | BREAKING | Invisible in OpenAPI. |
| Switch `extra` to `"forbid"` | BREAKING | Clients sending any extra field now get 422. |
| Body param becomes embedded (`Body(embed=True)`) or un-embedded | BREAKING | Changes JSON nesting. |
| Change content type (JSON ↔ form ↔ multipart) | BREAKING | |
| Add an optional field | SAFE | |
| Widen constraints, add enum value | SAFE | |

## Responses (Pydantic output models)

| Change | Level | Notes |
|---|---|---|
| Remove a field | BREAKING | |
| Rename a field / alias / `by_alias` change | BREAKING | `response_model_by_alias` defaults to `True`; changing it flips every aliased field. |
| Change field type or format | BREAKING | Includes number ↔ string, object ↔ array, int ↔ float. |
| Field becomes nullable | BREAKING | Clients not handling `null` crash. In v2 this shows as `anyOf: [..., {type: null}]`. |
| Field may now be absent (`response_model_exclude_none`, `exclude_unset`, `exclude_defaults`) | BREAKING | "Present with null" vs "absent" is a contract difference. |
| Add an enum value | RISKY | Breaks clients with exhaustive switches / strict enum deserializers (Swift, Kotlin, generated SDKs). |
| Change status code for success (200 → 201/204) | BREAKING | `204` also means no body. |
| Wrap a list in an envelope (`[...]` → `{"items": [...]}`) | BREAKING | Decide on envelopes up front. |
| Change sort order or default page size | RISKY | Not visible in schema. |
| Change datetime format/timezone (naive ↔ aware, `Z` ↔ `+00:00`) | RISKY | Strict parsers break. |
| Add a field | SAFE | Only if clients tolerate unknown fields — most do; strict ones don't. Note it. |

### Pydantic v1 → v2 serialization differences
If the change involves a Pydantic major upgrade, check explicitly:
- `Decimal` serializes as a **string** in v2 JSON mode (was a float/number in v1).
- Datetime output formatting differs in edge cases (timezone suffix, microseconds).
- `Optional[X]` without default becomes required in input schemas.
- `json_encoders` is deprecated; custom serializers behave differently.
- OpenAPI schemas differ: nullable is `anyOf [.., null]` instead of `nullable: true`; FastAPI generates separate `-Input` / `-Output` schemas when they differ. Generated SDK type names may change.
- Validation error (`422`) payload structure changed (`type`, `loc`, `msg`, `input`, `url` keys).

## Errors

| Change | Level | Notes |
|---|---|---|
| Different status code for the same condition (404 ↔ 403, 400 ↔ 422, 409 ↔ 400) | BREAKING | Clients branch on status codes. |
| Change error body shape or `detail` type (string ↔ object/list) | BREAKING | Global exception handlers affect **every** endpoint. |
| Change machine-readable error code values | BREAKING | |
| Previously handled error now raises unhandled → 500 | BREAKING | Also an availability bug. |
| Override `RequestValidationError` handler | BREAKING | Changes every 422 response in the app. |
| Change human-readable message text only | SAFE | Unless clients string-match (document that they shouldn't). |

## Auth, security, and cross-cutting

| Change | Level | Notes |
|---|---|---|
| Add auth to a previously open endpoint | BREAKING | |
| Add required scope / role / permission | BREAKING | |
| Change auth scheme (header name, bearer ↔ API key, cookie) | BREAKING | |
| Tighten CORS origins / methods / headers | BREAKING | For browser clients only — invisible in OpenAPI. |
| Add or lower rate limits | RISKY | |
| Add required request header (e.g. idempotency key, tenant id) | BREAKING | |
| Middleware that alters response bodies or headers | RISKY | Applies globally. |
| Remove auth from an endpoint | SAFE for clients — but a **security review item**. Flag it. |

## Non-schema behavior (always check the code)

These never appear in an OpenAPI diff:
- Idempotency: a retried `PUT`/`DELETE` now behaves differently.
- New side effects on `GET`/`HEAD`.
- Sync → async processing (`200` with result → `202` with job reference).
- Filtering semantics (soft-deleted rows now included/excluded, case sensitivity, partial vs exact match).
- Limits: max page size, max payload size, max list length.
- Timeouts: an endpoint that's now much slower can break clients with short timeouts.
- Consistency: read-after-write now goes to a replica or cache and may return stale data.
