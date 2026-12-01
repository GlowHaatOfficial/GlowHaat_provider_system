# GlowHaat Provider (Vendor) App — Backend

Django 6 / DRF backend for the GlowHaat vendor app, scaffolded from
`GlowHaat - Vendor App - Product Plan - Developer Handover.md`. Section numbers
in the code comments (`9.3`, `FIN-04`, `EXE-01`, `A.2`) refer to that document,
so every rule can be traced back to the product plan.

## Quick start

```powershell
conda activate glowhaat_provider
```

```powershell
python manage.py migrate
```

```powershell
python manage.py seed_reference_data --demo
```

```powershell
python manage.py runserver
```

- API root: `http://127.0.0.1:8000/api/v1/`
- Swagger UI: `http://127.0.0.1:8000/api/docs/` · Redoc: `/api/redoc/`
- Admin: `http://127.0.0.1:8000/admin/` (`python manage.py createsuperuser`)
- Health: `/healthz`
- Checked-in contract for the mobile team: [openapi.yaml](openapi.yaml) (168 operations)

Demo logins created by `--demo` (password `demo-pass-12345`, PIN `123456`):
`owner@glowstudio.test`, `reception@glowstudio.test`, `shilpi@glowstudio.test`.

SQLite is the default so the project runs with no services. Point
`DATABASE_URL` at Postgres for anything beyond local work — copy `.env.example`
to `.env` first.

## Layout

| Path | What lives there |
| --- | --- |
| `config/` | settings (`base`/`dev`/`prod`), URLs, ASGI + Channels routing, Celery app and beat schedule |
| `apps/common/` | abstract models, enums, **`PlatformConfig`** (runtime business rules), role **capability matrix**, branch **scoping**, DRF permissions |
| `apps/audit/` | append-only `AuditLog` with the 20.2 minimum field set, written through `audit.record(...)` |
| `apps/accounts/` | `User` (email **or** mobile login, password **or** 6-digit PIN), `Membership` (role + branch scope), invitations, OTP, devices |
| `apps/organizations/` | vendor organization, branches, verification documents, settlement accounts, onboarding gate, restrictions |
| `apps/catalog/` | master catalogue, vendor services, branch/professional price overrides, offers + eligibility engine |
| `apps/professionals/` | professionals, qualifications, availability rules/exceptions/blocks, **availability maths and auto-assignment** |
| `apps/bookings/` | customers, bookings (GlowHaat **and** off-platform), service line items, timing events, change history, add-on requests |
| `apps/payments/` | configurable payment methods, payments, commission invoices + ageing, settlements, audited adjustments |
| `apps/reliability/` | Appendix A formulas (`formulas.py`), penalty points, score snapshots, exclusions, improvement suggestions |
| `apps/reviews/` | reviews + per-service lines, complaints, support tickets |
| `apps/notifications/` | notifications (in-app/push/email, Bangla + English copy), websocket consumer, reminder jobs |
| `tests/` | 75 tests: formulas, booking/execution flow, commission ageing, scoping/permissions, catalogue/assignment, API smoke |

## Product rules wired up

| Rule | Where |
| --- | --- |
| Individual accounts, no shared credential (ORG-02) | `accounts.models.User`, `Membership` |
| Email **or** mobile login, password **or** PIN (AUTH-03/06) | `accounts.backends.EmailOrPhoneBackend`, `User.set_pin` |
| Invitations: single-use, 72h, resend invalidates (5.4) | `accounts.services.create_invitation / resend_invitation / accept_invitation` |
| Branch scope as a hard boundary (ORG-04) | `common.scoping.resolve_scope` — header/query conflicts are refused, not silently resolved |
| Role matrix + "if granted" customization (5.1) | `common.capabilities`, `common.permissions.HasCapability` |
| Professional hard restrictions (5.2) | non-delegable in `capabilities.GRANTABLE_CAPABILITIES`; execution checks in `bookings.services._assert_assigned_professional` |
| Onboarding gate; setup allowed, bookings not (6.2, ONB-04) | `organizations.services.submit_onboarding / review_onboarding / activate_organization` |
| Custom services unpublished until approved (CAT-02) | `catalog.models.VendorService.is_publishable` |
| One offer per booking, recalculated on change (CAT-09/11) | `catalog.services.eligible_offers`, `bookings.services.recalculate_amounts` |
| One calendar for GlowHaat + off-platform (9.1) | both are `Booking` rows with a `source`; capacity reads `BookingService` |
| Capacity = qualified professional + duration, no resources (PRO-04/07) | `professionals.services.available_professionals` |
| Fairness-aware auto-assignment, 20% new pool, 2-in-a-row cap (8.2) | `professionals.services.rank_candidates / auto_assign` + `AssignmentDecision` audit rows |
| Override needs a recorded approver (9.3) | `bookings.services.reschedule_booking`, `BookingChange.override_required` |
| OTP before start; assigned professional only (10.4, EXE-01/02) | `bookings.services.verify_service_otp`, `start/pause/resume/finish_service` |
| Active vs elapsed duration, anomalies kept (EXE-03/04/06) | `BookingService.active_seconds`, `TimingEvent`, `anomaly_flagged` |
| Add-on: customer confirmation + second OTP, no delay to others (ADD-03/04/05) | `bookings.services.propose_additional_service`, `confirm_additional_service_by_customer`, `verify_additional_service_otp` |
| Post-service full payment; 25% advance for Review Required (12.1/12.3) | `Customer.advance_payment_required` → `recalculate_amounts`; `payments.services.advance_is_refundable` |
| Idempotent gateway callbacks (22) | unique `gateway_reference` + `record_online_payment` |
| 15% commission, waiver from activation date (12.5) | `payments.services.commission_percent_for` |
| Invoice → 72h warning → one-time 3% at day 7 → restriction at day 14 → auto-restore (FIN-01..FIN-08) | `payments.services.issue_commission_invoice / age_invoice / pay_commission_invoice` |
| T+1 settlement net of commission (12.4) | `payments.services.create_settlement`, `common.utils.add_business_days` |
| Penalty points 1/3/5, warning at 12, suspension at 20 (14.4) | `reliability.services.record_penalty` |
| Customer + vendor score formulas (Appendix A) | `reliability.formulas` (pure, unit-tested) |
| Vendor sees classification + advice, never the score (14.2) | `reliability.views.VendorClassificationView` vs GlowHaat-only `VendorScoreSnapshotViewSet` |
| Vendor never sees the customer score (13.2) | only `Customer.advance_payment_required` is serialized |
| Restrictions disable new bookings, keep confirmed ones (19.3) | `Branch.accepts_new_bookings`, `Restriction` |
| Audit trail on every state change (20.1) | `audit.services.record_from_scope` call sites |
| Bangla-first with English switch (18.2) | `LANGUAGE_CODE="bn"`, per-user `User.language`, bilingual notification copy |

Scheduled work is registered in `config/celery.py`: end-of-day commission
invoices, hourly invoice ageing, nightly reliability recalculation, 24h/2h
booking reminders, offer-expiry notices and document-expiry checks.

```powershell
celery -A config worker -l info --pool=solo
```

```powershell
celery -A config beat -l info
```

In dev, `CELERY_TASK_ALWAYS_EAGER` is on, so tasks run inline without Redis.

## Conventions worth knowing

- **Business rules are data, not constants.** Commission %, OTP limits, late
  fees, penalty thresholds and assignment fairness knobs all live on
  `PlatformConfig` (one row, editable in the admin), because 23.2 requires
  configurable rules rather than code-only constants.
- **Branch context travels in a header.** Send `X-Branch-Id: <uuid>`, or
  `?branch=<uuid>`; owner/central management may omit it for the All-Branches
  view. Sending both with different values is a 403.
- **Services hold the rules, views stay thin.** Each app's `services.py` is the
  single implementation of a workflow so the Customer App and GlowHaat Admin can
  call the same logic (21.3).
- **Money is `Decimal`,** quantized through `common.utils.money`.
- **Sensitive identifiers** (NID, trade licence, bank/MFS numbers) are
  write-only in serializers and read back masked (20.3).
- Dev convenience: with `DEBUG=True`, OTP and invitation endpoints echo
  `debug_code` / `debug_token` so flows can be exercised without a mail server.
  This is impossible with `DEBUG=False`.

## Checks

```powershell
python -m pytest -q
```

```powershell
ruff check . ; black --check . ; python manage.py check
```

## Assumptions and open questions for the product owner

1. **Assignment ranking direction (8.2).** The plan says the established pool is
   ranked by "completed count for the same service within the previous 90 days"
   without stating the direction. Implemented as *fewer completions rank
   higher*, since that is what makes the rule fairness-aware. Flagged in
   `professionals/services.py`.
2. **"Process-compliant" bookings (A.2).** Defined here as: every finished line
   item passed OTP verification and carries no timing anomaly. Needs
   confirmation.
3. **Vendor-caused reschedules (A.2).** Counted as reschedules that required an
   override approval. A richer attribution (who caused it) may be wanted.
4. **Penalty points shown to vendors.** 14.2 hides the exact score; the
   classification view also returns the penalty total and thresholds, because
   warnings and suspensions are actionable. Confirm this is acceptable.
5. **Branch-level commission invoices.** Invoices are currently raised per
   organization (`branch` nullable). If finance wants per-branch invoices,
   `issue_commission_invoice` needs a branch loop.

## Not built yet (deliberately)

- **Customer App and GlowHaat Admin surfaces.** Only the vendor-facing API plus
  the GlowHaat-staff endpoints needed by the vendor flows (verification,
  activation, branch approval, gateway confirmation, exact scores) exist here.
- **Payment gateway integration.** `record_online_payment` is the idempotent
  seam; no bKash/SSLCommerz/Stripe client is wired in, and the active method
  list is configuration only.
- **Push delivery.** Notifications are stored and pushed over websockets;
  FCM/APNs delivery still needs a client (`UserDevice.push_token` is ready).
- **Dashboards, reports and exports (17).** Metrics are derivable from the
  models, but the aggregation endpoints and PDF/CSV export (ANL-05) are not
  written.
- **Bangla translation catalogue.** `locale/` is empty; copy is bilingual only
  where the models carry `_bn` fields.
- **Future-scope items** the plan excludes: home service, vendor↔customer
  messaging, paid growth features, SMS, inventory, resource/chair management,
  staff attendance.
