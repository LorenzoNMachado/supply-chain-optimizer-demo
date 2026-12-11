# v0.3.0 browser QA

Chromium checked the case shell at 1440, 1280, 768 and 360 CSS pixels. Each width covered the executive landing, Industrial Production Planning, Predictive Intelligence and the embedded Strategy overview. A separate pass covered the seven inherited Strategy modules at all four widths.

| Check | Coverage |
| --- | --- |
| Landing containment | All three links and card contents checked at each width at both 100% and 200% root text size. Geometry checks cover parent panels, adjacent panels and the evidence notice. |
| Navigation and feedback | Each landing link opens its study, the case selector returns to the landing, keyboard focus stays usable, and schedule filters persist when switching cases. |
| Industrial and predictive | Plan, week, resource and event filters, paired lot details, scored cohorts, daily methods and accessible analytical tables. |
| Inherited Strategy | Rechecked navigation, mobile menu, filters, checksums, price controls and published results in all seven modules. |
| Accessibility and integrity | No axe WCAG A/AA violations across 44 view/width checks and no unexpected console errors or network requests on successful paths. Modified and missing evidence produced visible error states. |

| View | Desktop | Mobile |
| --- | --- | --- |
| Executive workspace | [1440 px](screenshots/1440-workspace.png) | [360 px](screenshots/360-workspace.png) |
| Industrial planning | [1440 px](screenshots/1440-industrial.png) | [360 px](screenshots/360-industrial.png) |
| Production schedule | [1440 px](screenshots/1440-schedule.png) | [360 px](screenshots/360-schedule.png) |
| Predictive Intelligence | [1440 px](screenshots/1440-predictive.png) | [360 px](screenshots/360-predictive.png) |
| Daily WAPE | [1440 px](screenshots/1440-daily.png) | [360 px](screenshots/360-daily.png) |
| Embedded Strategy | [1440 px](screenshots/1440-strategy.png) | [360 px](screenshots/360-strategy.png) |

Serve the verified site as described in the [README](../../../README.md). Run the checks against Chromium with Playwright and axe-core.

```text
npm install --prefix runs/dashboard-qa --no-save playwright@1.58.2 axe-core@4.11.1
node runs/dashboard-qa/node_modules/playwright/cli.js install chromium
node tests/browser-cases.mjs http://127.0.0.1:8000/ runs/dashboard-qa - runs/case-captures
node tests/browser-dashboard.mjs http://127.0.0.1:8000/strategy/ runs/dashboard-qa - runs/strategy-captures
```

The text-scale check doubles CSS root text size at a constant viewport width. The browser and axe checks cover Chromium and the recorded interaction paths.
