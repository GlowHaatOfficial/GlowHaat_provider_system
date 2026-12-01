# GlowHaat Provider App — Project Context

**Last updated:** 2026-12-01 · **Spec of record:** `../glowhaat_provider_features_notion.md`
(57 features: V1 Business Portal 47, V2 Solo 5, V3 Network 5)

> ## Status: project shell, no domain code
>
> The domain apps were cleared on **2026-12-01**. Architecture comes first:
> the multi-database handshake with the User App, service boundaries, and which
> service owns bookings, payments and OTP. Writing models before those are
> settled just creates migrations to undo.
>
> **Code written so far is recoverable,** not gone — commit `7a10f62 project
> setup` holds the full earlier scaffold (11 apps, 168 operations, 75 tests):
>
> ```powershell
> git restore --source=7a10f62 -- apps tests
> ```
>
> The per-feature **Prior build** column in §5 says how far each feature had got
> in that scaffold, so recovering a piece is a judgement you can make per
> feature instead of all-or-nothing.

---

## 1 · Product

**Vision.** Every user starts as a **Professional** at the root — "LinkedIn for the
salon & grooming industry" in Bangladesh, Bangla + English, bKash / card / cash.
From that root identity a user can:

| Version | What it unlocks |
| :--- | :--- |
| **V1 — Business Portal** | Create and run a multi-branch salon business: branches, team, catalogue, bookings, live service execution, payments, dashboards |
| **V2 — Solo / Self-employed** | Operate independently in a `SOLO` workspace: own catalogue, studio **and home-service** delivery, service zones, travel fees, direct payouts |
| **V3 — Professional Network** | Portable public portfolio, verified salon work history auto-built from memberships, peer feed, job board, talent discovery |

**Key structural idea.** A root `user(uid)` owns a portable profile and holds
`memberships` into one or more **workspaces**. A workspace is either `BUSINESS`
(multi-branch) or `SOLO`. The user moves between them with a Workspace Switcher.
Identity, ratings and work history belong to the *user*, not to any salon — that
is what makes V2 and V3 possible.

### Roles

| UI name | Enum | Scope |
| :--- | :--- | :--- |
| Owner | `OWNER` | Entire business, all branches |
| Branch Manager | `BRANCH_MANAGER` | Assigned branch(es) only |
| Professional | `PROFESSIONAL` | Own schedule and appointments |
| Solo Professional | `SOLO_PRO` | Own independent workspace (V2) |

There is **no receptionist role.** Counter payments, walk-ins, arrival marking and
booking changes belong to `BRANCH_MANAGER`.

### Configurable permission toggles

| Toggle | Applies to | Default |
| :--- | :--- | :--- |
| Edit services | Branch Manager | Off |
| Edit prices | Branch Manager | Never |
| See branch revenue | Branch Manager | Off |
| Reply to reviews | Branch Manager | On |

### Events the spec names

`branch.upserted` · `service.upserted` · `availability.changed` ·
`booking.status_changed` · `payment.counter_recorded` · `review.replied` —
all emitted to the User App, plus Sync REST for OTP verification.

---

## 2 · This repository

Backend service for the provider app. Currently a **shell**: Django + DRF +
Celery + Channels wiring with no models, no routes and no tests.

| Layer | Choice |
| :--- | :--- |
| Runtime | Python 3.15.2 (conda env `glowhaat_provider`) |
| Framework | Django 6.0.10, djangorestframework 3.18.3 |
| Auth | SimpleJWT (user model not yet decided) |
| DB | SQLite in dev, PostgreSQL in production (`DATABASE_URL`) |
| Async | Celery 5.7 + Redis, django-celery-beat |
| Realtime | Channels 4.3 (+ channels-redis in production) |
| Contract | drf-spectacular at `/api/schema/` |
| Quality | pytest + pytest-django, ruff, black |

See [README.md](README.md) for how to run it and what each config file provides.

> **⚠ Open decision — repo scope.** The spec contains client-side features
> (`F-001` design system, `F-005` app shell and bottom navigation). This repo has
> no UI. This document assumes **backend only**; client features are scored on
> their backend slice alone.

---

## 3 · The earlier scaffold (recoverable record)

Built 2026-11-30 against the **previous** spec
(`GlowHaat - Vendor App - Product Plan - Developer Handover.md`), before the
current features file existed. 11 apps, ~11.4k lines, 168 API operations, 75
passing tests. Cleared from the working tree; kept in `7a10f62`.

### What it contained

| App | Responsibility | Verdict against the current spec |
| :--- | :--- | :--- |
| `common` | base models, enums, runtime config, capability matrix, branch scoping | reusable after the role set is cut to four |
| `audit` | append-only audit trail | reusable, and now needed for the manager OTP fallback |
| `accounts` | users, memberships, invitations, OTP, devices | reusable; needs workspaces and membership dates |
| `organizations` | business, branches, settlement accounts, verification | half reusable; verification workflow is out |
| `catalog` | services, pricing, offers | reusable; master catalogue and approval gate are out |
| `professionals` | profiles, qualifications, availability, assignment | reusable |
| `bookings` | bookings, service lines, timing events, add-ons | reusable |
| `payments` | payments, settlements, commission invoicing | payments reusable; invoicing is out |
| `reliability` | reliability scores, penalties, Appendix A formulas | **dropped from the product** |
| `reviews` | reviews, complaints, support tickets | reusable |
| `notifications` | notifications, preferences, websocket consumer | reusable; needs FCM |

### Rules in it that the current spec reverses

| Previous rule (as built) | Current spec |
| :--- | :--- |
| 6 roles including Receptionist and Central Management | 4 roles, no receptionist |
| Vendor organization | Workspace (`BUSINESS` / `SOLO`) + switcher |
| Only the assigned professional may enter the OTP | Manager fallback allowed, audit-logged |
| Customer and vendor reliability scores, penalty points | removed from the product |
| Commission invoice → 72h → 3% fee → day-14 restriction | platform commission **read-only** here; new internal staff commission + tips |
| 25% advance for low-reliability customers | removed; partial payments instead |
| GlowHaat verifies documents and approves each branch | `lifecycle_status` (`draft`/`pending_review`/`active`/`suspended`) + soft delete |
| GlowHaat master catalogue + custom-service approval | workspace owns its own categories and services |
| Home service explicitly excluded | in scope for V2 |

**Ahead of spec:** two features the spec lists as *Proposed* were fully built —
`F-805` promotions & offers and `F-801` customers/CRM.

---

## 4 · Development steps

Architecture first, then features in the spec's own dependency order. Each step
has an exit criterion; don't start the next until it holds.

### Step A — Settle the service boundary *(blocking everything)*

1. Read `../GlowHaat ⭐ User App API.postman_collection.json` and establish what
   the User App backend already owns.
2. Decide for each domain — identity, workspaces, branches, catalogue,
   availability, bookings, payments, reviews, OTP — whether this service **owns**
   it, **mirrors** it, or **calls** it.
3. Decide the database topology: one shared database, separate databases with a
   sync layer, or this service as a pure consumer. If multi-database, write the
   router design and how cross-database references are handled (no ORM foreign
   keys across databases — correlation ids and the sync contract instead).
4. Decide synchronisation mechanics: transactional outbox vs direct calls,
   delivery guarantees, replay, idempotency keys, and what happens during a User
   App outage.
5. Confirm the repo question — backend only, or this repo holds the client too.

*Exit: a written boundary document; §2 of this file records the answer.*

### Step B — Identity decision *(blocking the first migration)*

Decide `AUTH_USER_MODEL` — the portable root `user(uid)`, how memberships attach
to workspaces, and whether accounts are shared with the User App or separate.
A custom user model must exist before the first migration on a fresh database.

*Exit: the accounts app is added back (or rewritten) with its user model, and
migrations run clean on an empty database.*

### Step C — Foundation (Phase 0)

`F-002` roles on workspaces · `F-003` auth incl. forgot-password and root
professional creation · `F-004` language · `F-006` notification infrastructure
with FCM.

*Exit: a user can register, become a root professional, and switch workspaces.*

### Step D — Business setup (Phase 1)

`F-101`–`F-109`, including portable `My Profile` (`F-108`) and staff commission
rules (`F-109`).

*Exit: an owner can stand up a branch, catalogue, team and shifts without admin
access.*

### Step E — Integration seam

The six named events plus Sync REST for OTP, built on whatever Step A decided.

*Exit: events emit transactionally and replay safely; OTP verifies end to end.*

### Step F — Booking core (Phase 2)

`F-201`–`F-207`, with day/week/month calendar views and real-time slot locking
(Redis lock + Postgres GiST exclusion guard).

*Exit: two concurrent attempts on the last slot yield exactly one booking.*

### Step G — Service execution (Phase 3)

`F-301`–`F-306`, including the audited manager OTP fallback and live status push.

*Exit: arrival → OTP → timer → finish works on both the professional and
manager-fallback paths.*

### Step H — Payments (Phase 4)

`F-401`–`F-403`: counter payments, partial, refunds, append-only ledger, staff
commission, payouts.

*Exit: the ledger reconciles online and counter money exactly; a replayed
callback changes nothing.*

### Step I — Dashboards and reports (Phases 5–6)

`F-501`–`F-504`, `F-601`–`F-604`, honouring the revenue toggle and the
All-Branches restriction.

*Exit: dashboard figures reconcile against booking and payment records.*

### Step J — Account and support (Phase 7)

`F-701`–`F-703`: preferences, devices, account deletion, support.

### Step K — Proposed set (Phase 8)

`F-802` tips and earnings · `F-803` leave requests · `F-804` review replies ·
`F-801` and `F-805` mostly need re-pointing at workspaces.

### Step L — V2 Solo, then V3 Network

`F-901`–`F-905`, then `F-1001`–`F-1005`.

---

## 5 · Feature inventory and progress

**Current code progress is 0%** for every feature — the working tree has no
domain code.

**Prior build** is how complete that feature was in commit `7a10f62`, measured as
the share of its backend behaviour that existed *and* was tested, scored against
the current spec (so a feature loses points for a rule that now contradicts it).
Use it to decide what is worth restoring rather than rewriting.

| Scope | Features | Current | Prior build |
| :--- | :---: | :---: | :---: |
| **V1 · Business Portal** | 47 | 0% | 52% |
| **V2 · Solo mode** | 5 | 0% | 15% |
| **V3 · Professional network** | 5 | 0% | 2% |
| **Whole product** | **57** | **0%** | **45%** |

### Phase 0 · Foundation — prior 46%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-001 | Design system & UI kit | All | Must | 0 | client-side |
| F-002 | Roles & permission model | All | Must | 55 | wrong role set, no workspace |
| F-003 | Auth & onboarding | All | Should | 65 | no forgot-password, no root-pro creation |
| F-004 | Language settings (bn/en) | All | Must | 70 | no string catalogue |
| F-005 | App shell & role-based nav | All | Must | 15 | backend slice only |
| F-006 | Notification infrastructure | All | Must | 70 | in-app + email + ws; no FCM |

### Phase 1 · Business Setup — prior 61%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-101 | Business profile & settings | Owner | Must | 60 | needs lifecycle_status + soft delete |
| F-102 | Branch management | Owner | Must | 65 | drop approval gate, add event |
| F-103 | Branch settings | Manager | Must | 45 | booking preferences missing |
| F-104 | Service catalog | Owner, Manager | Must | 70 | drop master catalogue, add event |
| F-105 | Team & access management | Owner, Manager | Must | 70 | toggles incomplete |
| F-106 | Professional profiles (branch) | Manager | Must | 85 | |
| F-107 | Working hours, shifts & blocked time | Manager | Must | 70 | shift/break model + event |
| F-108 | My Profile (portable) | All | Must | 30 | identity on the wrong model |
| F-109 | Financial settings | Owner | Must | 50 | no staff commission rules |

### Phase 2 · Booking Core — prior 74%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-201 | Booking list & details | Manager | Must | 85 | |
| F-202 | Calendar | Manager | Must | 55 | no day/week/month grouping or slot locking |
| F-203 | New booking & walk-in | Manager | Must | 75 | event missing |
| F-204 | Assignment & conflict check | Manager | Must | 65 | needs Redis lock + GiST guard |
| F-205 | Confirm, reschedule & cancel | Manager | Must | 70 | no pending-confirm state |
| F-206 | Block time quick action | Manager | Should | 80 | |
| F-207 | Booking alerts | Manager, Pro | Must | 85 | |

### Phase 3 · Service Execution — prior 72%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-301 | My Schedule & My Appointments | Pro | Must | 80 | |
| F-302 | Customer arrival & no-show | Pro, Manager | Must | 75 | no "late" state |
| F-303 | OTP verification to start | Pro, Manager | Must | 55 | fallback blocked, no User App sync |
| F-304 | Start / Pause / Resume / Finish | Pro | Must | 85 | |
| F-305 | Add-on services | Pro, Manager | Must | 70 | User App handshake missing |
| F-306 | Completed services history | Pro | Should | 70 | |

### Phase 4 · Payments — prior 63%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-401 | Payment status on bookings | All | Must | 75 | |
| F-402 | Record counter payment | Manager | Must | 75 | event missing |
| F-403 | Settlements, commission & payouts | Owner | Must | 40 | strip invoicing, add staff commission |

### Phase 5 · Dashboards — prior 10%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-501 | Branch Manager Home | Manager | Must | 10 | data existed, no endpoint |
| F-502 | Professional Home | Pro | Must | 10 | data existed, no endpoint |
| F-503 | Owner Home | Owner | Must | 5 | |
| F-504 | Branches overview | Owner | Must | 15 | branch list only |

### Phase 6 · Reports & Reviews — prior 25%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-601 | Branch reports | Manager | Must | 5 | |
| F-602 | Business reports & analytics | Owner | Must | 5 | |
| F-603 | My Performance & My Ratings | Pro | Should | 20 | rating summary + duration fields |
| F-604 | Reviews, ratings & complaints | Owner, Manager | Should | 70 | needs User App sync |

### Phase 7 · Account & Support — prior 60%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-701 | Notification preferences | All | Should | 85 | |
| F-702 | Security & account | All | Must | 25 | no devices endpoints or deletion |
| F-703 | Help & support | All | Should | 70 | tickets only |

### Phase 8 · Proposed Additions — prior 35%

| ID | Feature | Role | Pri | Prior build | Note |
| :--- | :--- | :--- | :--- | :---: | :--- |
| F-801 | Customers (CRM) | Manager, Owner | Proposed | 65 | built ahead of spec |
| F-802 | Professional earnings & tips | Pro | Proposed | 10 | no tips model |
| F-803 | Leave / time-off requests | Pro, Manager | Proposed | 20 | availability exceptions only |
| F-804 | Review replies | Manager, Owner | Proposed | 0 | |
| F-805 | Promotions & offers | Owner, Manager | Proposed | 80 | built ahead of spec |

### V2 · Self-Employed Mode — prior 15%

| ID | Feature | Prior build | Note |
| :--- | :--- | :---: | :--- |
| F-901 | Solo workspace activation | 0 | needs the workspace model |
| F-902 | Personal service catalog & pricing | 15 | no delivery modes |
| F-903 | Solo calendar & service area zones | 10 | no zones or travel buffers |
| F-904 | Direct booking & live execution | 30 | booking + execution reusable |
| F-905 | Direct counter payments & solo payouts | 20 | no solo payout accounts |

### V3 · Professional Network — prior 2%

| ID | Feature | Prior build | Note |
| :--- | :--- | :---: | :--- |
| F-1001 | Public portable profile & portfolio | 0 | |
| F-1002 | Verified salon work history | 10 | memberships exist, no date fields |
| F-1003 | Peer connections & industry feed | 0 | |
| F-1004 | Salon job board & applications | 0 | |
| F-1005 | Direct talent discovery & hiring invites | 0 | |

---

## 6 · Risks

| Risk | Impact | Handling |
| :--- | :--- | :--- |
| Unclear data ownership vs the User App | duplicate or conflicting source of truth | Step A, before any model |
| Multi-database topology decided late | no ORM foreign keys across databases; models would need rewriting | decide routers and correlation ids in Step A |
| Sync without an outbox | lost updates on failure, no replay | transactional outbox in Step E |
| Custom user model added late | cannot change after the first migration without resetting the database | Step B |
| Slot locking left to the ORM | double booking under concurrency | Redis lock + GiST constraint in Step F, with a concurrency test |
| Portable identity conflated with branch data | V2 and V3 blocked | split `My Profile` in Step D |
| Commission ambiguity (platform vs staff) | wrong money | resolve Q3 before Step H |

---

## 7 · Open questions

1. **Does the User App backend already exist, and what does it own?** If it owns
   bookings and payments, this service integrates rather than redefines.
2. **Database topology:** shared database, separate databases with sync, or this
   service as a consumer only? What is the handshake, and who is authoritative on
   conflict?
3. **Platform commission:** read-only here means computed where — locally for
   display, or received on sync?
4. **Staff commission model:** per service or per professional, percentage or
   flat, and how does it interact with tips?
5. **Is this repo the backend API or the mobile client?**
6. **Accounts:** shared identity with the User App, or separate provider accounts?
7. **Branch approval:** `pending_review` implies a reviewer. Is that a GlowHaat
   admin action, and does this service expose it?
8. **Multi-branch managers:** the role table says "assigned branch(es)", plural —
   confirm a manager may hold several.
9. **Tips:** counter only, or also online through the User App?

---

## 8 · Changelog

| Date | Entry |
| :--- | :--- |
| 2026-12-01 | Domain apps cleared from the working tree pending architecture decisions; README and this document rewritten for the shell state. Code preserved in `7a10f62`. |
| 2026-12-01 | New features spec adopted as the spec of record; prior build scored against it per feature. |
| 2026-11-30 | Backend scaffolded against the previous handover doc: 11 apps, 168 operations, 75 tests. Committed as `7a10f62 project setup`. |
| 2026-11-30 | Conda env `glowhaat_provider` created (Python 3.15.2, Django 6.0.10). |
