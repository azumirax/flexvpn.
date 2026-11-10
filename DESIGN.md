---
name: Signal
description: Nothing-inspired Warm Minimal, variation B «Signal» — the approved visual system for the payment Mini App and the Admin Web/Mini App (Issue #89).
colors:
  graphite: "#151515"
  warm-white: "#FAF9F6"
  stone: "#D6D3CE"
  signal-red: "#CE4D45"
  surface: "#FFFFFF"
  sunk: "#F1EFEA"
  line: "#E4E1DB"
  ink-2: "#3A3835"
  muted: "#625E58"
  faint: "#9A968F"
  accent-ink: "#AD3830"
  slab-muted: "#B9B5AE"
  slab-line: "#2E2D2A"
  ok: "#2B6A45"
  ok-bg: "#E3EEE5"
  warn: "#835711"
  warn-bg: "#F4EAD2"
  bad: "#9F2A2C"
  bad-bg: "#F5E2E0"
  dark-bg: "#151515"
  dark-surface: "#1E1D1B"
  dark-sheet: "#222120"
  dark-sunk: "#0E0E0D"
  dark-line: "#2B2A27"
  dark-line-strong: "#3B3936"
  dark-ink: "#F2F0EA"
  dark-ink-2: "#D3D0C9"
  dark-muted: "#A6A29A"
  dark-accent: "#E0625A"
  dark-slab-muted: "#55524D"
  dark-ok: "#82C79B"
  dark-warn: "#E2B35E"
  dark-bad: "#F18C84"
typography:
  amount:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "40px"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.02em"
    fontFeature: "\"tnum\" 1, \"lnum\" 1"
  timer:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "44px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.04em"
    fontFeature: "\"tnum\" 1, \"lnum\" 1"
  card-number:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "24px"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "0.05em"
    fontFeature: "\"tnum\" 1, \"lnum\" 1"
  headline:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1.5
  outcome:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "24px"
    fontWeight: 700
    lineHeight: 1.45
  sheet-title:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1.5
  body:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.85
  label:
    fontFamily: "Vazirmatn UI, Tahoma, sans-serif"
    fontSize: "13.5px"
    fontWeight: 500
    lineHeight: 1.5
rounded:
  control: "20px"
  slab: "24px"
  sheet: "28px"
  item: "16px"
  pill: "999px"
spacing:
  gutter: "16px"
  section: "22px"
  slab-pad: "20px"
  item: "12px"
  touch: "48px"
components:
  button-primary:
    backgroundColor: "{colors.graphite}"
    textColor: "{colors.warm-white}"
    rounded: "{rounded.pill}"
    height: "48px"
    padding: "0 20px"
  button-primary-waiting:
    backgroundColor: "{colors.line}"
    textColor: "{colors.muted}"
    rounded: "{rounded.pill}"
    height: "52px"
  button-secondary:
    backgroundColor: "transparent"
    textColor: "{colors.graphite}"
    rounded: "{rounded.pill}"
    height: "48px"
  money-slab:
    backgroundColor: "{colors.graphite}"
    textColor: "{colors.warm-white}"
    rounded: "{rounded.slab}"
    padding: "20px"
  timer-panel:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.graphite}"
    rounded: "{rounded.control}"
    padding: "16px 18px 18px"
  warning-sheet:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.graphite}"
    rounded: "{rounded.sheet}"
    padding: "14px 20px 18px"
  warning-point:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.graphite}"
    rounded: "{rounded.item}"
    padding: "12px 40px 12px 14px"
  route-row:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.graphite}"
    rounded: "{rounded.control}"
    height: "48px"
    padding: "0 16px"
---

# Design system: Signal

Approved by the owner in Issue #89 on 2026-11-09 (design step D3), recorded in
`FLEXVPN_SPEC.md` §1.4. This file is normative for **both** Mini Apps: the customer payment
Mini App (`apps/payment`, implemented) and the Admin Web/Mini App (`apps/admin`, Stage 6B: the console
layout below was approved at the owner's design gate and is implemented on every Admin page on the
Stage 6B branch). Product truth lives in `PRODUCT.md`;
where this file and the spec differ, the spec wins.

## Overview

**North star: a calm receipt with one loud signal.** A warm paper-white page, quiet Persian
text, and a single inverted graphite slab that holds the money. Figures are the brand: large,
Latin, tabular, LTR-isolated, and in a few places seen through a dot-matrix screen. One red
(«Signal») marks what must not be missed: the warning glyph, the warning bullets, the last
minutes of the deadline and the brand mark's single dot. Everything else is graphite on
warm white (light) or warm white on graphite (dark).

It is Nothing-*inspired*, an own identity: no Nothing typeface, no Nothing logo, no copied
layouts. The previous London Blue / glass identity is the anti-reference.

Modes: the payment page is **Operate** for one task (pay the exact amount, then send the
receipt); the Admin is **Operate** for many tasks. Both share tokens, type and shapes; density
differs.

Reference renders: the approved D2/D3 preview (two 390 px phones: the warning before
acknowledgement, the payment after it). The implemented page in `apps/payment` is now the
living reference.

## Colors

Token names in CSS (`apps/payment/app/globals.css`) are semantic roles; the frontmatter lists
the raw values.

| Role | Light | Dark | Use |
| --- | --- | --- | --- |
| `--bg` | warm-white `#FAF9F6` | `#151515` | page ground |
| `--surface` | `#FFFFFF` | `#1E1D1B` | sheet / raised surfaces (dark sheet `#222120`) |
| `--sunk` | `#F1EFEA` | `#0E0E0D` | timer panel, route rows, warning points (dark points `#262523`) |
| `--line` / `--line-strong` | `#E4E1DB` / stone `#D6D3CE` | `#2B2A27` / `#3B3936` | hairlines, idle dots, disabled fill |
| `--ink` / `--ink-2` | `#151515` / `#3A3835` | `#F2F0EA` / `#D3D0C9` | text |
| `--muted` | `#625E58` (6.0:1) | `#A6A29A` (7.2:1) | secondary text |
| `--accent` | signal `#CE4D45` | `#E0625A` | marks and large text only |
| `--accent-ink` | `#AD3830` (5.6:1) | `#EF8178` | accent as small text |
| `--slab` / `--on-slab` | graphite / warm-white | `#F2F0EA` / graphite | the money slab inverts per theme |
| `--ok`, `--warn`, `--bad` (+ `-bg`) | see frontmatter | see frontmatter | status pills and outcome glyphs |
| `--scrim` | graphite 52 % | black 60 % | dim behind the warning, with 5 px blur |
| `--scrim-solid` | graphite 86 % | black 88 % | no-blur fallback |

Rules:
- The accent is never a wide field. No red backgrounds, no red buttons, no red paragraphs.
- Status is never colour alone: every status has text and a glyph or pill.
- Success / warning / error colours are independent of the accent.
- Theme follows Telegram's `colorScheme` (and `themeChanged`), falling back to
  `prefers-color-scheme` outside Telegram. Telegram's header, background and bottom bar are set
  to `--bg` when the client supports it.

## Typography

- **Face:** Vazirmatn UI (SIL OFL 1.1, v33.0.3), self-hosted from the app bundle via
  `next/font/local`, weights 400/500/600/700, `font-display: swap`, Tahoma fallback. No font
  CDN at runtime. One face for Persian text and Latin figures keeps the rhythm even.
- **Digits (mandatory, both Mini Apps):** every visible digit is ASCII `0-9`. No Persian or
  Arabic-Indic digits in amounts, toman equivalents, card numbers, timers, times, dates, counts,
  warnings, statistics or messages. Thousands separator `,`; fractional toman uses `.`
  (`50,005.1`). Format with `Intl.NumberFormat("en-US")` or plain ASCII, never `fa-IR`.
- **Bidi:** Persian text stays RTL. Every number, card number, time, ID or copyable value is an
  LTR island: `<bdi>` inline, or `direction: ltr; unicode-bidi: isolate` on the element.
  Card numbers are grouped 4-4-4-4 for display only.
- **Figures:** `font-feature-settings: "tnum" 1, "lnum" 1` on amounts, timers, card numbers and
  counts so digits do not jitter while counting.
- **Copy values:** «کپی مبلغ» and «کپی شماره کارت» copy the exact plain ASCII value with no
  separators, spaces or unit. Display formatting never reaches the clipboard.
- **Scale:** amount 40 px (32 px under 360 px), timer 44 px dot-matrix, outcome 24 px,
  headline 22 px, sheet title 20 px, section 17 px, body 15.5–16 px at 1.85 line height,
  labels 13.5–14.5 px. Headings use `text-wrap: balance`.
- **Dot-matrix** is a CSS mask over real text (the deadline timer) or a 7×7 SVG glyph (status
  marks, the brand mark). Never on Persian words or paragraphs.

## Layout

- Payment: a single column, max 30 rem, 16 px side gutter, 22 px between blocks, safe-area
  insets on all edges. One task per screen; secondary routes (refresh, support) sit below as
  quiet rows. The receipt action is a fixed bottom bar on `--bg` with the file-type hint.
- Order on the open payment: brand bar → headline + one sentence → deadline timer → money slab
  (amount, toman equivalent, copy; perforation; bank, recipient, card number, copy) → routes →
  fixed «ارسال رسید واریز».
- Outcomes (receipt recorded, accepted, credited, rejected, expired, cancelled, unavailable):
  dot-matrix glyph, 24 px headline, one paragraph, a pill and, where useful, a facts list, then
  one primary action.
- Widths verified at 320, 360, 390 and 430 px, both themes; no horizontal scroll.
- Admin (Stage 6B, approved at the design gate): same tokens
  (`apps/admin/app/globals.css`), new console layout in `apps/admin/app/console.css` and
  `components/console.tsx`. Desktop: a graphite workspace rail plus a context panel listing only
  the selected workspace's pages; the page sits on a quiet stage with breadcrumbs. Phones: compact
  header and a floating graphite dock (خانه، کارتابل، جست‌وجو، منو) with a full navigator sheet.
  Pages use a masthead, ledgers (hairline rows, not card grids), fact strips, segmented views,
  settings groups with a sticky save bar, master–detail desks and one inverted slab per screen
  (Mission Control: the waiting total in dot-matrix; payment review: the expected amount).
  Dates are Jalali with Latin digits (`fa-IR-u-nu-latn`) read as one LTR unit; digits inside data
  are shown as 0-9 by a display-only layer. Destructive actions are graphite pills with a red dot
  (or the outlined «risk» pill), never red fills. Dialogs are bottom sheets on phones and centred
  panels on desktop; between 1024 and 1279 px two-column compositions stack.

## Elevation & Depth

Flat and tonal. Depth comes from the inverted slab and tone steps (`--bg` → `--sunk` →
`--surface`), not shadows. The only shadow is the warning sheet's float
(`0 18px 48px rgb(21 21 21 / .18), 0 2px 6px rgb(21 21 21 / .08)`). The only blur is the
scrim behind the warning (5 px, with a solid fallback under
`@supports not (backdrop-filter)`). No glass, no glows, no gradients.

## Shapes

- Signal is rounded: controls and panels 20 px, the money slab 24 px, the warning sheet 28 px
  top corners with a 36×4 px grabber, warning points 16 px, buttons and pills fully round.
- The perforation between amount and destination is a 2 px dotted rule, a receipt cue.
- Dots are the recurring form: brand mark (3×3, one red dot), deadline dot row (one dot per
  remaining minute, up to 20; red under 2 minutes), warning progress dots, loaders, glyphs.
- Icons: authored 24 px line SVGs, 1.6 stroke, round caps and joins; no emoji or icon fonts.

## Components

- **Brand bar:** dot mark + installation brand name (`brand_name`, never the internal project
  name) + purpose pill on `--sunk`.
- **Deadline timer:** `--sunk` panel, 44 px dot-matrix `mm:ss`, label «تا پایان مهلت واریز»,
  dot row. `role="timer"` with a spoken minutes/seconds label; digits are `aria-hidden`.
- **Money slab:** inverted panel. Caption, 40 px amount + «ریال», toman equivalent, outline pill
  copy button; perforation; bank logo (uploaded icon or line icon) in a circle, bank name,
  «به نام …», 24 px LTR card number, copy button. Copy buttons confirm in place (check icon and
  «کپی شد») and with a toast.
- **Warning sheet (P0):** `role="dialog"`, `aria-modal`, labelled by its title; opaque surface
  over the scrim; the page behind is `inert` and `aria-hidden`, body scroll locked; focus moves
  into the sheet. Title glyph is a red dot-matrix «!». Four points on `--sunk` with red bullets:
  exact amount; a different amount can take up to 24 hours; send the receipt (a receipt alone is
  not approval); never transfer after the deadline. «خوندم، متوجه شدم» uses `aria-disabled` while
  waiting, shows the remaining seconds in a round count and a dot progress row, and is described
  by «دکمه تا N ثانیهٔ دیگه فعال می‌شه». The wait comes only from the server's
  `remaining_seconds`; the server alone accepts the acknowledgement. Scrolls inside on short
  screens. Behind it the amount and card are not rendered; a dashed placeholder says they appear
  after «خوندم، متوجه شدم».
- **Deadline reached:** when the countdown hits zero before the server has answered, the money
  slab, copy buttons, timer and receipt bar are removed and a `--sunk` panel with a red clock
  glyph says «دیگه به این کارت واریز نکن» while the page asks the server once (bounded retries on
  network failure). The server's answer (normally «مهلت پرداخت تموم شد» with the late-payment
  claim) replaces it.
- **Brand:** the installation's valid commercial name; never the project's internal name. When
  none can be shown, the header and the page title use the neutral «پرداخت».
- **Buttons:** primary graphite pill (inverted in dark), secondary outline pill, quiet rows on
  `--sunk` with icon and chevron. Waiting/disabled: `--line` fill, `--muted` text, not-allowed
  cursor. Press: scale .985.
- **Receipt upload:** fixed bottom bar; while sending, a row with a receipt thumbnail, «در حال
  ارسال رسید…», the real file type and size, and a three-dot loader.
- **Pills:** 24 px, dot + text, on `ok-bg` / `warn-bg` / `bad-bg`.
- **Facts list:** two-column `dl` on `--sunk` with hairlines, values LTR-isolated.
- **Toast:** graphite pill above the action bar, `role="status"`.

Motion: the sheet rises (240 ms, ease-out) and the scrim fades in; copy buttons swap icon; the
loader pulses. Nothing else moves. `prefers-reduced-motion` removes all of it.

## Do's and Don'ts

Do:
- Keep one exact number, one card and one next step per screen.
- Use Latin digits everywhere and isolate every number inside Persian text.
- Copy plain ASCII values; show grouped values.
- Use the conversational customer voice («این مبلغ رو دقیق واریز کن.») and keep spec-fixed
  strings («رسیدت با موفقیت ثبت شد»، «برگشت به ربات»، «کپی مبلغ»، «واریز خارج از زمان») as written.
- Check both themes at 320–430 px and the no-blur fallback.

Don't:
- Use `fa-IR` number formatting or Persian digits in either Mini App.
- Bring back London Blue, gradients, glass cards, glows or decorative backgrounds.
- Put red on large surfaces or use colour as the only status signal.
- Show the amount or card behind an unacknowledged warning.
- Put dot-matrix on Persian text, or add eyebrows, section numbers or nested cards.
- Change money, payment, permission or audit behaviour for a visual reason.

## Bot Home image
The Telegram Home photo follows its own approved reference (spec §1.5, 2026-11-10):
`docs/assets/telegram/dashboard-reference-20261110.png`; the renderer is
`backend/src/flexvpn/telegram_bot/dashboard.py`, whose coordinates are the reference's pixels.
It shares the Signal family (graphite, warm white, Signal red, dot fields, Vazirmatn UI, Latin
digits) but, unlike the Mini Apps, it is an image: the active-services card carries one red
panel, and the textured ground with its red and stone discs is part of the approved look. Do not
restyle it without a new owner-approved reference.
