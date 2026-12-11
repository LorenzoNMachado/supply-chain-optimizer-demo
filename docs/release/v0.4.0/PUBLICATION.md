# v0.4.0 publication

The public source snapshot is based on public revision `84a4862eb2977d8fe545f8ff6e310c2ea4316efd`. [Publication allow-list](FILES.txt) lists each added, updated and superseded path. The frozen v0.3.0 evidence manifest has SHA-256 `14d18afb2f053a312c7831e7779c8529c2354acfdf4519aa1560f48b49828360`.

The static package contains the exact approved application bundles and evidence assets. Promotion updates the application receipt, checksum inventory and attribution links. Both old release packages remain reproducible. The historical v0.3.0 builder reads its archived attribution copy so its ZIP still verifies byte for byte.

The public snapshot contains the reviewed frontend, public tests, approved UI captures and generated deployment files. Its published evidence is limited to modeled schedules, aggregate scores and synthetic or aggregated Strategy fixtures. Local caches, credentials, private reports, raw datasets, individual retail predictions and trained models are excluded. The static package carries the MIT license, the Inter SIL OFL notice, bundled dependency licenses and data-source citations.

## Rebuild and validate

Use Node.js 22.22.2 and Python 3.13.7 from a clean checkout. The pinned Chromium visual checks use Windows. The same browser suite can run without the visual comparison on other platforms.

```text
cd frontend
npm ci
npm run build
npm test
node node_modules/playwright/cli.js install chromium
npm run review -- --visual
npm run release:package
npm run release:package -- --verify
```

The release files are written to `runs/frontend/release`. Unzip the static archive and serve its root over localhost or HTTPS so the browser can verify evidence with Web Crypto. [Release receipt](../../../release/v0.4.0/RELEASE.json) · [Release checksums](../../../release/v0.4.0/SHA256SUMS) · [Approved captures](../../design/015-c/README.md)

## Verify a deployment

The Pages workflow deploys the checked-in `site/` tree after verifying its complete inventory. Dispatch it from `main` with the full commit SHA that passed both public CI workflows. The deployed browser review verifies the live file digests, then exercises deep links, both themes, interaction and accessibility.

```text
npm run review -- --url https://lorenzonmachado.github.io/supply-chain-optimizer-demo/
```
