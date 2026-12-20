# UniTrack 2.0 — UI Design System

## 1. Colour Palette

| Token | Hex | Usage |
| --- | --- | --- |
| `--navy` | `#0F172A` | Sidebar, primary headings, high-contrast buttons |
| `--teal` | `#0D9488` | Active nav state, primary CTAs, brand accent |
| `--bg` | `#F1F5F9` | Page canvas background |
| `--surface` | `#FFFFFF` | Cards, topbar, tables, modals |
| `--text-primary` | `#1E293B` | Body copy and table cells |
| `--text-secondary` | `#64748B` | Captions, labels, table headers |
| `--border` | `#E2E8F0` | Card and table borders |
| `--warning` | `#F59E0B` | Pending / low-stock indicators |
| `--success` | `#16A34A` | Approved / issued / active badges |
| `--error` | `#DC2626` | Rejected / out-of-stock / error states |

## 2. Typography & Layout Rules

- Font family: `'Inter', 'Segoe UI', system-ui, -apple-system, sans-serif`
- Sidebar width: `260px` expanded, `72px` collapsed (desktop), slide-in drawer below `960px`.
- Tables wrapped in `.table-responsive` (`overflow-x: auto`) to prevent page-level horizontal overflow.
- Print stylesheets hide `.erp-sidebar` and `.erp-topbar` automatically.
