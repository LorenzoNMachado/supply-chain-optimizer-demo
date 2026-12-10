# v0.2.0

The initial public release exports the reviewed optimization engine and seven-module planning workspace. It carries the independently checked synthetic fixtures and licensed retail aggregates needed to reproduce the public tests and rebuild the dashboard.

## Changes in this release

- Interactive sourcing comparison, plant-to-distribution allocation, 24-week disruption monitor, fixed-action repricing and observed cost–service frontier.
- Historical forecast error rankings beside the modeled economic scores. A clear boundary between recorded sales and estimated unmet demand.
- A digest-pinned, offline-verifiable static ZIP and SHA-256 checksum. The offline ZIP includes MIT, CC BY 4.0 attribution and the Inter OFL notice.
- A GitHub Pages workflow that uses the reviewed static files and a separate Windows/Linux test workflow.

## Verification and scope

All 331 Python and six JavaScript tests run using the included public fixtures. Independent bundle verification covers 12 scenarios, 192 episodes, 96 pairs and 5,640 segments. Static builds start with the verified aggregates and require no commercial account or raw transaction download.

The original long-run experiment, historic solver checkpoints and protocol history are outside this public snapshot. The release supports verification and reproduction of the archived aggregates and fresh synthetic experiments. A full reconstruction of the historical replay would require obtaining and processing the original UCI input separately. The Trigeiro adapter is available and its synthetic tests run without the restricted instance archive. Original Trigeiro benchmark runs require lawful acquisition of those instances. [Third-party notices](../THIRD-PARTY-NOTICES.md)

[Reproduction commands](../README.md#reproduction) · [Package checksums](../release/v0.2.0/SHA256SUMS)
