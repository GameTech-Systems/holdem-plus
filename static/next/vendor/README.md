# Vendored libraries

Copied unchanged from the npm packages, only renamed to `.js`. No build step and no `node_modules`.

| File | Package | From | Licence |
|---|---|---|---|
| `preact.js` | preact 11.3.0 | `dist/preact.mjs` | MIT, `LICENSE-preact` |
| `htm.js` | htm 3.1.1 | `dist/htm.module.js` | Apache-2.0, `LICENSE-htm` |

To update: `npm pack preact htm`, copy those files and their `LICENSE`, change the versions above, then run
`bash sim/run_checks.sh client`. Neither file imports anything. `preact/hooks` does (by the bare name `preact`), so
using it would need an import map in `../index.html`.
