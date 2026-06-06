# 2026-06-06 remove mobile manual temperature control

## Context

The mobile app Home quick action scope was reassessed. The team decided the MVP should not include AC temperature remote-control behavior.

The MVP goal is to prove that Greengorae automatic control can maintain comfort while reducing electricity/runtime. Direct user temperature control would weaken that proof because manual intervention would make it harder to attribute comfort and savings to automation.

## Decision

Remove mobile manual temperature control from MVP.

The app should only capture:

- when a user reports `too hot`,
- when a user reports `too cold`,
- when a user requests automation pause/stop,
- who made the request,
- when it happened.

The mobile app does not need a temperature stepper, manual remote-control panel, active manual override temperature adjustment, or a PATCH endpoint for changing manual override temperature in MVP.

## Rationale

Manual temperature control makes the app feel like an AC remote and can pollute MVP evidence. If users manually change temperature during evaluation, savings and comfort are no longer cleanly attributable to automatic control.

The simpler feedback/event model is better aligned:

- User feels too hot/cold -> record feedback.
- User wants automation stopped -> record a stop/pause request.
- Backend/operations can inspect who requested what and when.
- Automation performance metrics can remain focused on automatic decisions.

## Alternatives Rejected

### Full remote-control mode

Rejected because it expands MVP scope and adds backend/device complexity before the core automation proof is established.

### Start pause with selected temperature

Also rejected for MVP because it still makes the app a manual control surface. It may be useful post-MVP or as an emergency operational feature, but not for current proof.

### Active manual override PATCH endpoint

Rejected for MVP. No need for `PATCH /api/v1/app/manual-override/{id}/temperature` if the app only logs requests and feedback.

## Implementation Direction

In `../mobile-app`, remove or revert:

- manual override temperature picker bottom sheet,
- active manual-control remote panel,
- `override_temperature_c` from manual override request/receipt if the API is only a stop request,
- `ManualOverrideTemperatureUpdateRequest`,
- `updateManualOverrideTemperature`,
- PATCH manual override temperature endpoint docs/openapi/mock support,
- tests that assert remote-control behavior.

Keep or reshape:

- too-hot / too-cold feedback submission,
- automation stop/pause request submission,
- request metadata sufficient for backend to know user and timestamp from auth/session/server side.

## Backend Documentation Follow-up

`../be/docs/database/web-app-db-design.md` currently describes `manual_controls` as store-wide remote-control behavior. That should be revisited after mobile cleanup. For MVP, it should be reframed as a request/event log for automation pause/stop, or marked future scope if no actual stop command is implemented yet.

## Next Step

Clean up the mobile app changes so MVP Home actions no longer include AC temperature control. Then run `flutter analyze` and `flutter test`.
