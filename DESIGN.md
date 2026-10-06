---
name: Orrery
description: A clear workspace for website and AI answer investigations
colors:
  primary: "#3158d5"
  primary-deep: "#2445af"
  canvas: "#f5f7fa"
  surface: "#ffffff"
  text: "#172137"
  secondary-text: "#586579"
  border: "#e0e5ed"
  selection: "#eaf0ff"
  success: "#1f7a4f"
  success-bg: "#eaf7f0"
  caution: "#9a6500"
  caution-bg: "#fff5df"
  error: "#b42318"
  error-bg: "#fff0ee"
typography:
  page:
    fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "26px"
    fontWeight: 700
    lineHeight: 1.2
  section:
    fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "18px"
    fontWeight: 700
    lineHeight: 1.3
  report:
    fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1.3
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.55
  secondary:
    fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: 1.55
rounded:
  control: "8px"
  panel: "12px"
  mark: "10px"
  pill: "999px"
spacing:
  small: "8px"
  medium: "16px"
  large: "24px"
---

# Orrery design system

## Overview

Orrery is an operating workspace used to read reports and take the next research
step. Use restrained blue actions, white working surfaces, a cool neutral canvas
and compact navigation. The user's feedback rejects the previous dark, ornate,
deeply nested console. Familiar controls and legible data take priority.

## Colors

Primary marks the current destination and primary action. Neutral surfaces keep
long reports readable. Semantic success, caution and error treatments always have
text labels. Do not imply a measured score or visibility trend without data.

## Typography

One system sans family serves all navigation, headings, inputs and report text.
Page headings are 26px; section headings are 18px; body text is 14px. Labels use
sentence case. Reserve monospace for identifiers or code, not every label.

## Layout

Desktop uses a compact left navigation and a content column with a maximum
readable width. At smaller widths navigation becomes a horizontal row. The URL
field and scan action share the first working row; report summary and prioritized
improvements follow. Supporting source details use disclosures. Avoid nested
decorative containers and repeated status blocks. Mobile forms stack naturally.

## Elevation & Depth

Use flat surfaces and subtle borders for separation. An overlay may have a soft
offset shadow. No decorative glows, background grids or glass effects.

## Shapes

Controls use the control radius, reports the panel radius. Small state labels
use pills, and the compact brand mark uses the mark radius. Use spacing and
typography to group information within a report.

## Components

Buttons, inputs, navigation and disclosures share consistent hover, focus,
disabled and loading states. Primary buttons name the next action. Empty states
explain how to start. Errors remain next to the affected control. A stop action
appears only while work is active. Report opening never starts new work. Native
disclosure markers stay visible. Phone navigation fits in one row, report exports
fit their container, and compact brand management keeps the buyer question within
the first phone viewport. Key controls remain usable in the compact phone header.

## Do's and Don'ts

- Do lead with the useful result and next action.
- Do keep proof, limits and diagnostics accessible but secondary.
- Do test the same content at desktop and mobile widths.
- Don't use display serif headings or uppercase technical eyebrows everywhere.
- Don't invent metrics, charts or customer outcomes to fill the interface.
