# Verdell UI

The browser interface for Verdell: React 18, TypeScript, Vite and Tailwind CSS. `verdell serve` serves the built
`dist/` folder; during development Vite serves it and talks to a running Verdell server.

## Develop

```bash
npm install
npm run dev
```

## Check

```bash
npm test          # unit tests (Vitest)
npm run typecheck
npm run lint
npm run build     # writes dist/, which verdell serve picks up
```

With Vite running on port 3001, `npm run test:visual` captures deterministic browser fixtures without contacting a
server. It needs Chromium at `/usr/bin/chromium` (override with `CHROMIUM_PATH`).

## Visual identity

`public/brand/` holds the Verdell logo and symbol as vector traces of `../Logo.png`, in light and dark variants.
`src/theme/verdell.css` owns the semantic colour tokens, component composition and responsive rules. The header offers
Light / Dark / System; an explicit choice persists locally.
