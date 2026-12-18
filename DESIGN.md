# Content Transformer Design System

## Direction

Studio layout, Composer colours: a calm, light workspace with a soft lavender-grey canvas, white rounded panels and one indigo accent. The Create screen is a three-pane tool: settings on the left, the source editor in the middle, and an inspector (input stats, processing plan, limits) on the right. Results use the same structure: side-by-side, changes or edit tabs in the middle and comparison, quality checks and details on the right.

## Palette (light / dark)

- Canvas `#F7F7FB` / `#0E0F1A`
- Surface `#FFFFFF` / `#161728`, secondary surface `#F1F1F8` / `#1E2033`
- Lines `#E4E4EE` / `#2B2D45`
- Ink `#14152B` / `#ECECF6`, muted `#555770` / `#A0A2BC`
- Accent indigo `#4338CA` / `#8B85FF`, accent tint `#EFEDFE` / `#26244A`

All tokens live in `frontend/src/index.css`.

## Type

Inter for the interface and content. Space Grotesk for the wordmark, page titles and stat numbers. Section labels are 11px uppercase with wide tracking.

## Shape and navigation

Panels use 16px radii, controls 12px, tabs and the top navigation are pills. Navigation is a pill switcher in a slim top bar with the AI status and theme toggle on the right; on phones it collapses into a menu.
