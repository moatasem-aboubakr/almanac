# Design system

Almanac is a working tool for people who decide what to reorder. The interface should feel like a
well-made instrument: calm, dense where data is dense, and honest about uncertainty.

## Principles

1. **Numbers first.** Tables and charts carry the product; chrome stays quiet. Use tabular figures for all
   numbers, right-align numeric columns, and show units.
2. **Uncertainty is visible.** Forecasts are always drawn as a median with bands, never as a single line.
   Probabilities are written as percentages with a plain-language label ("12% chance of running out").
3. **One accent, used for meaning.** The accent marks the primary action and the forecast. Red is reserved
   for risk and errors, amber for warnings. Nothing is coloured for decoration.
4. **Explain the arithmetic.** Every recommendation can be expanded to show the numbers behind it.
5. **No decoration without purpose.** No gradients, glass effects, background images, decorative icons,
   badge clusters or animation beyond short state transitions (150 ms, respecting reduced motion).

## Tokens

| Token | Value | Use |
|---|---|---|
| `--font-sans` | `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif` | all text |
| `--font-mono` | `ui-monospace, "SF Mono", Menlo, monospace` | API keys, codes |
| Type scale | 12 / 13 / 14 (base) / 16 / 20 / 24 px | caption, small, body, emphasis, h2, h1 |
| Spacing | 4 px grid: 4, 8, 12, 16, 24, 32, 48 | padding and gaps |
| Radius | 6 px controls, 8 px panels | |
| `--gray-0..900` | neutral scale from `#ffffff` to `#111418` | surfaces, borders, text |
| `--accent` | `#1f5fbf` (contrast 6.0:1 on white) | primary actions, forecast median, focus ring |
| `--accent-band-1/2` | accent at 22% / 12% opacity | 50% and 90% forecast bands |
| `--danger` | `#b42318` | errors, high stockout risk |
| `--warning` | `#a15c07` | warnings |
| `--success` | `#1a7f37` | completed states |

Text colour contrast meets WCAG 2.2 AA (4.5:1 for body text, 3:1 for large text and UI boundaries). A dark
theme follows `prefers-color-scheme` using the same token names.

## Layout

- Desktop: a 232 px left navigation (organization switcher at the top, sections, account menu at the
  bottom) and a content area capped at 1280 px.
- Below 900 px the navigation becomes a top bar with a menu button; tables scroll horizontally inside their
  panel and keep the first column visible.
- Page header: title, one-line description of what the page is for, primary action on the right.

## Components

- **Buttons**: primary (accent fill), secondary (outline), quiet (text), danger (red outline; filled only
  inside a confirmation). Minimum target 32 px high, 44 px on touch layouts.
- **Forms**: label above the field, help text below, inline error in red with an icon-free message, errors
  announced through `aria-live`. Never rely on placeholder text as a label.
- **Tables**: sticky header, sortable columns marked with `aria-sort`, zebra-free with 1 px row dividers,
  row height 40 px, numeric columns right-aligned.
- **Status**: a small text label with a 6 px dot for run and upload status (queued, running, succeeded,
  failed). Progress shows the stage name and percentage.
- **Empty states**: one sentence on what will appear here and the action that makes it appear.
- **Confirmation dialogs**: native `<dialog>`, focus trapped, Escape closes, destructive actions require
  typing the organization slug.
- **Charts** (SVG, keyboard-focusable points with tooltips and an equivalent data table toggle):
  - Fan chart: history as a gray line, forecast median in accent, 50% and 90% bands, a vertical rule at the
    forecast origin.
  - Calibration: nominal vs observed coverage as dots against the diagonal.
  - Accuracy over time: actual vs forecast totals with the band.

## Writing

Sentence case everywhere. Plain words: "Order 120 units" rather than "Recommended replenishment
quantity: 120". Explain why when a number may surprise ("Lead time is 4 weeks and demand is erratic, so
the buffer is larger than usual").
