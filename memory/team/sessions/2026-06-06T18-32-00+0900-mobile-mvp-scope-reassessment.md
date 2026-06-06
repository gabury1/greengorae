# 2026-06-06 mobile MVP scope reassessment

## Context

The team was working through the Greengorae store user mobile app Home quick action behavior around automation pause and manual AC temperature control.

Recent implementation work in `../mobile-app` added:

- Starting a manual override with `override_temperature_c`.
- Showing a manual-control panel while the override is active.
- Allowing local temperature adjustment with `내리기` / `올리기`.
- Sending the backend request only when the user presses `반영`, not on every stepper tap.
- A new mobile API contract for `PATCH /api/v1/app/manual-override/{manual_override_id}/temperature`.

During this work, an incorrect interpretation happened: the phrase about "자동조절 끄기" was treated as a button-name change. The user clarified that button naming was not the point. The app labels were kept as `자동제어 잠시 중지` and `자동제어 중지`; the real requirement being explored was request timing and layout.

## New Product Question

The user then raised a more fundamental MVP-scope concern:

> Why are we adding AC temperature control now? The MVP should prove that Greengorae automatic control maintains comfort while reducing electricity cost.

This is a product-scope reassessment, not a code-level bug. It questions whether manual AC remote-control behavior belongs in the MVP at all.

## Current Working Judgment

The concern is valid. If the MVP objective is to demonstrate:

1. automatic control works,
2. comfort is maintained,
3. electricity/runtime is reduced,

then adding a rich manual temperature-control surface can distract from the core proof. It may also create misleading usage patterns:

- Users may manually change the AC frequently, making it harder to attribute savings or comfort to automatic control.
- The app may feel like a generic AC remote instead of an automation/value dashboard.
- Backend and firmware complexity increases before the team has proven the core automation loop.
- Manual changes can pollute the evidence needed for the MVP, unless clearly logged and excluded/segmented.

## Alternatives Considered

### Option A: Full manual remote during active pause

This is what the latest implementation was moving toward.

Pros:

- Gives store users immediate agency when the space feels wrong.
- Useful operational fallback if automation behaves poorly.

Cons:

- Expands MVP scope.
- Weakens the product narrative.
- Requires more backend/device command handling.
- Can make savings/comfort proof noisy.

### Option B: Keep only `자동제어 잠시 중지`, with optional one-time temperature

Pros:

- Smaller scope than a full remote.
- Still gives emergency escape hatch.

Cons:

- Still adds manual control semantics.
- Still requires backend/device behavior beyond feedback collection.
- If users can set temperature, product starts resembling a remote.

### Option C: Remove manual temperature control from MVP and keep feedback only

Pros:

- Best aligned with MVP proof: automation maintains comfort and reduces usage.
- Keeps app focused on status, evidence, comfort feedback, and trust.
- Reduces backend/device complexity.
- Feedback can inform operations/automation without immediately issuing user-driven AC commands.

Cons:

- Users have less direct control from the app.
- Requires careful UX copy so users understand what happens after feedback.

## Recommended Direction To Discuss

For MVP, strongly consider removing or deferring the manual AC remote-control feature.

Recommended MVP Home actions:

- `너무 더워요`
- `너무 추워요`
- possibly `자동제어 잠시 중지` only as an emergency/safety fallback, not a normal remote-control surface

If `자동제어 잠시 중지` remains, it should be framed as a temporary override/escape hatch and should be excluded from automation performance evidence windows.

The app should prioritize:

- current comfort state,
- automation status,
- estimated savings with `is_metered: false`,
- evidence basis,
- recent automation actions,
- comfort feedback capture,
- trust-building freshness/error states.

## Open Decision

The team needs to decide whether manual AC temperature control is:

1. in MVP,
2. deferred to post-MVP,
3. kept only as a limited emergency override without remote-style controls.

If the answer is defer/remove, then the mobile app changes adding active manual temperature adjustment and the PATCH endpoint should be rolled back or converted into docs-only future scope.

## Next Steps

1. Confirm MVP product goal and success metric: prove automated comfort + savings, not remote control.
2. Decide whether to remove the active manual temperature-control panel from mobile-app.
3. If removed, update mobile app docs/contracts/tests to return to feedback-first behavior.
4. Align backend DB document so `manual_controls` is either future scope or clearly marked as emergency override, not core MVP.
5. If manual override stays, explicitly mark automation performance windows with active manual override as excluded or low-confidence.
