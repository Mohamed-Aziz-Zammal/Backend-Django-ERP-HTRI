# HTRI ERP - Project Instructions
 
## 1. Project Overview
 
HTRI ERP is a custom ERP system for a Tunisian
logistics and transport company.
 
Backend:
- Python 3.12
- Django 5.2
- PostgreSQL (local, port 5433)
- Django REST Framework 3.18 (in progress, under /api/v1/)
 
Frontend:
- React (planned)
 
## 2. Architecture
 
Django project package:
- config
 
Django applications:
- accounts
- core
- customers
- finance
- fleet
- inventory
- logistics
- maintenance
- operations
 
Read docs/PROJECT_REFERENCE.md before making
architectural decisions.
 
## 3. Development Rules
 
- Preserve the existing architecture.
- Reuse existing models and services.
- Avoid duplicate business logic.
- Never modify unrelated modules.
- Do not rewrite existing modules without approval.
- Do not add dependencies without approval.
- Do not delete existing data or migrations.
- Never change database schema without explaining
  the migration impact first.
- Do not run makemigrations or migrate without approval.
 
## 4. Code Standards
 
- Use English for identifiers and code comments.
- Use French for user-facing labels and error messages.
- Keep business logic inside services.
- Use Django ORM.
- Follow existing project conventions.
 
## 5. Business Rules
 
- Change operation status only through operations/services.py.
- Change container status only through change_container_status().
- Use `create_operation()` in `operations/services.py` for PLANNED operations.
  Reload and lock the BookingContainer row inside the transaction, derive
  its container, run `full_clean()` and record the initial OperationHistory.
  Generate the BT from the Africa/Tunis creation year and the operation ID
  padded to at least six digits (BT-2026-000042). Gaps are accepted.
- Do not add VAT, tax or accounting rules without an explicit decision.
- Demo and test data must start with DEMO-AZIZ-.
 
### User accounts

- Reuse the email normalization and validation in `accounts/email.py`.
  Preserve required canonical emails and both PostgreSQL constraints.
- Review bulk user writes for bypasses of Python validation and `User.save()`.
- Keep business roles separate from administrative privileges.
  See `docs/PROJECT_REFERENCE.md` §§6.1 and 6.9 for account rules and the API contract.

## 6. API Rules
 
- DRF does not call model clean(): validate writes through services.
- Do not expose status as a writable field.
- Role checks use HasAnyRole (core/permissions.py). Superusers can read all routes.
- Role names live in core/roles.py:
  data_entry, planner, dispatcher, fleet_manager.
- Every new endpoint needs tests: anonymous, wrong role, allowed role.

### Implemented GET routes under /api/v1/

SessionAuthentication applies. Each resource below supports a paginated
list and an unpaginated detail at `<resource>/{id}/`. One listed group suffices.

| Groups | Resources |
|---|---|
| data_entry | customers/ |
| data_entry, planner, dispatcher | dossiers/, bookings/, booking-containers/, containers/, container-movements/ |
| planner, dispatcher | operations/ |
| dispatcher, fleet_manager | vehicles/, trailers/, drivers/ |
| fleet_manager | odometer-readings/, fuel-refills/, road-toll-payments/ |
| fleet_manager | maintenance-interventions/, tires/, tire-installations/, tire-inspections/, oil-changes/ |
| fleet_manager | articles/, inventory-categories/, units/, suppliers/, purchases/, receipts/, stock-movements/ |

- me/ returns the authenticated user without pagination or a group requirement.
- road-toll-attention/ is a paginated list for fleet_manager and superusers.
- full-tank-consumption/ is an unpaginated report for fleet_manager and superusers.
  Optional filters are date_from, date_to and vehicle_id.
- PageNumberPagination uses 25 items per page (e.g. `?page=2`) (config/settings.py).
- core.exceptions.custom_exception_handler converts Django ValidationError
  to DRF HTTP 400, preserving field messages and mapping `__all__` and general
  errors to non_field_errors. Preserve the session, CSRF and permission
  error codes documented in PROJECT_REFERENCE.md §6.9.

### Authentication

- Keep the shared session authority for the API and Admin. Use
  accounts.testing.force_session for authorized test fixtures.
- Use the documented password reset service for internal changes.
- Keep the default test database intact. Run tests on a fresh,
  uniquely named PostgreSQL test database.

### Implemented POST /api/v1/operations/

- Allow superusers and planners only. Keep SessionAuthentication and CSRF checks.
- Accept only the seven fields in `TransportOperationCreateSerializer`.
  Reject client-supplied BT, container, status and other unexpected fields.
  Return the existing read representation on success (reference §6.9).

### Deferred API work and open risks

- Deferred work includes the fuel cost report, oil change status, computed
  tire usage and general filtering/search. Assignment, start, completion
  and cancellation services exist. Their write endpoints remain pending.
- BookingContainer reassignment after creation needs a separate business decision.
  Locking across independent PostgreSQL connections remains untested.
- TransportOperationAdmin can bypass services. Inventory and logistics
  bulk actions lack explicit action permissions. find_resource_conflicts
  omits containers. confirm_purchase_receipt lacks dedicated service tests.
 
## 7. Testing Requirements

Phase 1 Step 9 verified 329 passing backend tests, including 96 in `accounts`.
Use these counts as a historical baseline as the suite evolves.
 
Before completing a task:
 
1. Run python manage.py check
2. Run relevant application tests.
3. Run python manage.py test when appropriate.
4. Check migrations using:
   python manage.py makemigrations --check --dry-run
5. Explain all test results.
 
Never claim a test passed without running it.
 
## 8. Git and Security Rules
 
- Never commit automatically.
- Never push automatically.
- Never reset or overwrite user changes.
- Inspect git status before editing.
- Preserve existing uncommitted work.
- Never read out, print or commit .env values.
 
## 9. Working Method
 
Environment: Windows CMD with venv.
 
Read docs/CURRENT_STATE.md for progress. Keep it concise and update
docs/PROJECT_REFERENCE.md with completed behavior and verified results.
Inspect the relevant code and report changes, tests and risks concisely.
 
Before implementation:
 
1. Inspect the relevant files.
2. Explain the current architecture.
3. Identify affected modules.
4. Propose an implementation plan.
5. For planning-only requests, wait for implementation approval.
   When implementation is already authorized, proceed within scope.
   Leave commits and pushes to the owner in VS Code.
 
After implementation:
 
1. List modified files.
2. Explain each change.
3. Report tests and their real output.
4. Explain remaining risks.
5. Update documentation when required.
 
## 10. Important Rule
 
The existing implementation and
PROJECT_REFERENCE.md are the primary
sources of truth.
 
If they disagree, report the difference.
 
Do not invent models, fields, relationships,
business rules or existing functionality.
