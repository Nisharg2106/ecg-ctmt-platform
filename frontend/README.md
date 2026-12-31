# Frontend

React 18 + TypeScript + Vite, TailwindCSS, TanStack Query, Zustand.

```bash
npm install
npm run dev
```

Pages (§11.1): Upload, Review Queue, Report Review & Approve, Dashboard,
Admin, Audit Log — currently route-level placeholders in `src/pages/`,
each with a `// §11.1` comment pointing at its backend endpoint(s).

Key components still to build (§11.2): `<EcgTraceViewer>` (custom canvas
waveform renderer, grid-calibrated), `<HeatmapOverlay>`, `<ConfidenceBadge>`,
`<RoleGate>`.
