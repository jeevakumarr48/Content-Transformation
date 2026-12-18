# Content Transformer Design System

## Direction

Studio: a professional three-pane tool with a cool grey canvas, white panels, a dark icon rail and one burnt-orange accent. The Create screen is a three-pane tool: settings on the left, the source editor in the middle, and an inspector (input stats, processing plan, limits) on the right. Results use the same structure: side-by-side, changes or edit tabs in the middle and comparison, quality checks and details on the right.

## Palette (light / dark)

- Canvas `#F4F5F7` / `#0F1115`
- Surface `#FFFFFF` / `#16181D`, secondary surface `#F0F1F4` / `#1D2027`
- Lines `#E3E5EA` / `#2A2E37`
- Ink `#16181D` / `#ECEEF2`, muted `#5F6572` / `#9BA1AD`
- Accent orange `#C2410C` / `#FB8A4C`, accent tint `#FFF1E8` / `#3A2116`
- Icon rail `#16181D` / `#0A0B0E`

All tokens live in `frontend/src/index.css`.

## Type

Inter for the interface and content. Space Grotesk for the logo, page titles and stat numbers. Section labels are 11px uppercase with wide tracking.

## Shape and navigation

Panels use 12px radii and controls 8px. Navigation is a dark 72px icon rail with labels (Home, Create, History, Settings) and the theme toggle. A slim top bar shows the page name and AI status. On phones the rail becomes a menu.
