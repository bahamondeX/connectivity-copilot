# Professional landing and Cognito onboarding

## Scope

Local UI-only branch `ui-professional-onboarding`, based on `d9b8bef`. No AWS resources, Cognito settings, OAuth clients, secrets, private API behavior, or production deployment changed.

- New responsive product landing: restrained sage/forest visual identity, product illustration, clear creation CTA, workflow and capability explanations, privacy links.
- Preview values are explicitly illustrative, not live evidence or benchmarks.
- Dedicated login/signup choice screen at `/login` and `/login?mode=signup`.
- Email/password continues to existing Amazon Cognito `/signup` or OAuth authorization. Password collection, confirmation and recovery stay on Cognito, not a new local form.
- Google uses the existing provider route and runtime flag. Disabled environments clearly show its unavailability; no feature flag or identity provider was changed.
- Dashboard surfaces, forms and evidence charts adapted to the light design. Existing operations and evidence semantics preserved.
- Skip link, focus indicators, reduced motion, mobile layout, descriptive chart label and authentication error state.

## Verification

- Final Nuxt production build passed (3.23 seconds).
- All 21 frontend tests passed, including 3 new onboarding tests.
- Final production build rechecked in Chromium desktop 1440px and mobile 390px: no horizontal overflow or page errors; signup CTA, login switch, Back and error state passed.
- Local HTTP redirects for native signup, native login and Google confirmed Cognito destinations and S256 PKCE. Browser did not follow them to create an account or log in.
- Desktop/mobile screenshots visually inspected. Local captures in `work/ui-review/`.
- Ruff check/format and mypy passed.
- Full Python suite rerun after Cauce benchmarks completed: **619 passed, 8 skipped** in 52.02 seconds. One dependency warning: AgentCore class-based Pydantic Config is deprecated. No test failures. The earlier interrupted run is superseded.

## Remaining validation / release

Final `make ci`, frontend build and local browser smoke checks are complete for this branch. The 8 skipped Python tests are not represented as passed. This branch is based on main `d9b8bef`; separate proxy/canary worktrees have not been merged or covered by this run.

Actual password registration, email confirmation, recovery and a fresh Google OAuth exchange were not exercised in this task. These checks require the appropriate authorized test account/session. Existing Google production verification is historical, not reverified by this UI task.

No deployment or infrastructure/authentication change is included. To publish, review the frontend-only change set and obtain release authorization. Retain `NUXT_PUBLIC_GOOGLE_ENABLED` at its existing deployed value; never overwrite production configuration with local defaults. Existing authentication assumes the production callback origin, so localhost previews verify redirect generation rather than complete authentication.

## Local preview

```sh
npm run build --prefix frontend
NITRO_PORT=3418 NITRO_HOST=127.0.0.1 NUXT_PUBLIC_GOOGLE_ENABLED=true node frontend/.output/server/index.mjs
```

The local true flag only previews the already implemented Google option; it does not configure or activate Google in AWS.

### Native signup read-only check

The existing infrastructure source declares `AllowAdminCreateUserOnly: false`. A public GET of the actual Cognito `/signup` destination returned a form with username and password fields, without a signup-disabled message. No account was created and no credentials or personal information were submitted. This does not establish email delivery or completed signup. A fresh DescribeUserPool metadata check could not complete: the AWS connector requests reauthentication and the local CLI cannot read its login cache under the sandbox. No authentication settings or credentials were changed.
