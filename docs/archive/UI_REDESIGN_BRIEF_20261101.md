# UI redesign brief — Admin Web, payment Mini App and dynamic image (2026-11-01)

**Status:** requirements approved by the owner on 2026-11-01 (spec
[§1.2](../../FLEXVPN_SPEC.md#12-owner-amendment-2026-11-01-visual-identity-redesign)). **No visual
direction is chosen.** The directions in §4 are candidates for previews, not decisions. UI
implementation (roadmap stage 6) starts only after the owner explicitly approves a direction
(D3). Roadmap: [ROADMAP_20261101.md](ROADMAP_20261101.md).

## 1. Surfaces

| Surface | Code | Purpose | Character |
| --- | --- | --- | --- |
| Admin Web (Flex OS) | `apps/admin` | Complete management in a Telegram Mini App and browser | Professional, orderly, complete yet uncluttered; built for long working sessions; dense tables and forms; simple Persian labels (spec §6.1) |
| Payment Mini App | `apps/payment` | Payment-only page for an existing bot-created order | Very beautiful, fast, simple, mobile-first; the rial amount and card number are the heroes |
| Dynamic dashboard image | `backend/src/flexvpn/telegram_bot/dashboard.py` | Home image in the bot | Wallet RIGHT, active services CENTER, referrals LEFT, from real data |

Both web surfaces share one identity (tokens, type, icons, motion rules) with layouts specific to
their use.

## 2. Fixed requirements (owner)

- London Blue, a forced light theme and glassmorphism are no longer the basis.
- Choose theme, colour, typography, icons, layout and style on professional UI/UX principles and
  product knowledge.
- The payment page may use light animated abstract shapes, soft 3D-like forms, floating elements
  and subtle effects. They must stay smooth and cheap, never harm legibility of the rial amount or
  the card number, and never slow a phone.
- Accessibility (contrast at least WCAG AA), Persian RTL, responsive layout and
  `prefers-reduced-motion` are mandatory.
- Real previews come before implementation; only the owner's explicit approval starts it.
- `PRODUCT.md` at the start of the design phase; `DESIGN.md` after the direction is approved.

## 3. Constraints from the current product and code

- **Payment page scope (spec §4, AGENTS.md rule 10):** exact amount and destination, copy,
  countdown, receipt upload, status and support. No service dashboard, wallet, account or bottom
  multi-section bar.
- **Payment page content (spec §4.5):** amounts in rial with «ریال» and thousands separators;
  «کپی مبلغ» copies plain digits; no automatic-approval wording in manual verification; after a
  receipt, «پرداخت شما ثبت شد» and «برگشت به ربات». Roadmap 3D moves this logic into a module, so
  the redesign changes presentation only.
- **Admin:** semantic tokens with Light/Dark/System already exist (`apps/admin/app/globals.css`,
  `data-theme`, owner decision O5), so a new palette can be applied through tokens. Keep Back
  rules, permission-aware navigation and the Flex OS verification matrix
  (`FLEX_OS_MASTER_PLAN.md`).
- **Fonts:** both apps currently use system fonts (Flex OS owner decision O4); there are no font
  files in the repository. A web font is a D3 decision. If chosen, it must be licensed for
  redistribution (for example OFL), self-hosted, subset, and loaded without a third-party font
  CDN at runtime.
- **Telegram:** respect `themeParams` and colour scheme, header and background colours, viewport
  changes and safe areas; detect features before use. Native bot button colours remain limited to
  Telegram's supported styles (spec §11).
- **Dynamic image renderer:** pure-Python vector primitives only:
  - gradient, rounded rectangle, shadow, circle, stroke and arc;
  - built-in Latin digit and letter glyphs;
  - no font files and no Persian text, which stays in the Telegram caption.

  A redesign there is palette, shapes and layout. Persian digits in the image would need new
  glyphs (separate work).
- **Skills' house rules:** Taste Skill's app-screen rules forbid gradients, glows, glass and
  decorative shapes. The owner's explicit request for an animated background on the payment page
  takes precedence for that background layer only; everything else follows the app-screen rules.

## 4. Candidate directions for previews (not decisions)

| Direction | Strength | Risk to check in preview | Preview? |
| --- | --- | --- | --- |
| Turquoise and stone (owner's initial preference) | Persian cultural root; calm and trustworthy for payment | Must read clearly apart from the dropped blue and from the "success" green: green-leaning turquoise on warm stone | Yes |
| Marble and jade | Premium, calm | Jade can be confused with "success" green; marble veining behind amounts hurts legibility (veining in the background only) | Yes |
| Graphite and copper | Professional, excellent for long Admin sessions | Copper is close to "warning/pending"; a dark payment page can feel less trustworthy (test dark Admin with a light payment page) | Yes |
| Plum and ivory | Warm and different | Violet with a cream ground is exactly the palette the Taste Skill flags as generic; weak payment trust | Evaluated; recommended to drop unless the owner wants to see it |
| Ink and saffron (proposed) | The most distinctive among VPN brands; signals value | Saffron is close to "warning" | Yes |

Each preview differs in more than colour (type scale, density, motion motif):
- **Turquoise and stone:** slowly turning geometric tile (girih) forms.
- **Marble and jade:** floating polished stones.
- **Graphite and copper:** metallic rings with slow light.
- **Ink and saffron:** drifting saffron threads.

Rules for every direction:
- One accent colour.
- Status colours independent of the brand colour, always paired with an icon and text.
- The amount and card number on an opaque surface.
- One consistent line icon set with a permissive licence.
- At most two typefaces.

## 5. Motion budget for the payment page

- CSS or SVG `transform` and `opacity` only; at most four moving elements; long, slow loops; no
  WebGL or 3D libraries.
- Pause when the page is hidden; simplify on low-end devices; static under
  `prefers-reduced-motion`.
- Nothing moves behind or under the amount, the card number or the primary actions; no layout
  shift; the JavaScript budget is set and measured in stage 6.

## 6. Process with the installed skills

| Step | Tool | Output | Repository change |
| --- | --- | --- | --- |
| D1 | Impeccable `init` (run its context step first) | `PRODUCT.md` at the repository root, where Impeccable reads it: users, jobs, tone, constraints from §2–§3 | Documentation PR (owner approval) |
| D2 | Impeccable (`new-work`/`shape`; `animate` for the payment background) and the Taste Skill app-screen run (`references/app-screens.md`, `draw.mjs --app`, `inspect.mjs --app` on screenshots) | Previews per direction (§7), synthetic data | None: private previews only |
| D3 | Owner | Explicit choice of one direction (and of fonts, theme behaviour, motion) | None |
| D4 | Impeccable (writes or replaces `DESIGN.md`) | `DESIGN.md` and one shared token file used by both apps | Documentation/tokens PR (owner approval) |
| Stage 6 | Both skills for build and review loops | Implementation per roadmap stage 6 | Code PRs |

Never commit previews or real data; never present an unapproved direction as final.

## 7. Preview deliverables per direction (D2)

- **Admin Web:**
  - Mission Control dashboard with today's purchase and renewal totals;
  - the payment review queue;
  - one form, for example a destination card;
  - one dense table.

  Each in light and dark, at mobile and desktop widths.
- **Payment Mini App:** awaiting transfer, receipt submitted for manual review («پرداخت شما ثبت
  شد»), accepted, and rejected with a reason. All at 360 px, in both Telegram themes, with and
  without motion.
- **Dynamic image:** rendered with the real renderer and synthetic stats.
- **Short rationale:** contrast results, colour roles and the risks from §4.

## 8. Acceptance (stage 6)

- Matches `DESIGN.md`; every screen built once.
- AA contrast; RTL; 320–1440 px; light and dark host themes; reduced motion.
- No loss of functions, permissions or Back behaviour; existing web tests and visual suites pass.
- Every control in [ADMIN_STAGE6_CONTROLS.md](ADMIN_STAGE6_CONTROLS.md) (stage 5 backend without a
  screen yet) is built and meets its acceptance criteria.
- The owner accepts the result on real devices.
