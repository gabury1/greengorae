## Mobile MVP scope cleanup commit/push handoff

User requested commit and push after deciding that mobile MVP should not include
air-conditioner temperature control. The product rationale is that this MVP is
meant to show whether Greengorae automatic control maintains comfort while
reducing electricity cost, not to turn the owner app into an AC remote control.

Accepted scope:
- Keep only feedback signals from the owner app: too hot, too cold, and
  automation pause request.
- Backend should know who requested the feedback/pause and when it happened.
  This should come from authenticated user/store membership and server-side
  timestamps, not client-supplied identity/time.
- Remove/defer manual AC temperature setting during automation pause.

Rejected/deferred alternative:
- A paused-period temperature setting flow was previously considered, where
  the user would stop automation and then manually set the AC temperature until
  a chosen expiry time. This was dropped because it expands the MVP into remote
  control behavior and weakens the core learning goal.

Current expected work:
- Verify mobile-app git state contains only the documentation/contract cleanup.
- Commit those documentation changes with a message that reflects removal of
  manual temperature control from the mobile MVP.
- Push the current branch.

Known caveat:
- The backend repo has unrelated dirty state in docs/memory from earlier work.
  Do not mix backend dirty files into the mobile-app commit.
