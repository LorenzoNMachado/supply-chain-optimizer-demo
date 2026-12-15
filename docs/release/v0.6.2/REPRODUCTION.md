# Reproduce the v0.6.2 release

Use Python 3.13.7 and Node.js 22.22.2. Extract the source bundle and verify its inventory before installing the locked frontend dependencies.

```sh
python -S frontend/tools/verify_distribution.py . SOURCE-SHA256SUMS
python -m market_data verify --directory market_data/approved
npm --prefix frontend ci --no-audit --no-fund
npm --prefix frontend run build
npm --prefix frontend test
npm --prefix frontend run release:package
python -S frontend/tools/verify_distribution.py frontend/dist SITE-SHA256SUMS
python -S frontend/tools/verify_market.py frontend/dist
npm --prefix frontend run preview
```

Serve the static bundle on localhost or HTTPS. The market manifest and authorized payloads load on demand and are checked with Web Crypto. The source bundle contains portable evidence projections and normalized snapshot files. Offline experiments have separate data requirements and are outside the frontend build.

A local refresh requires source access. Run `python -m market_data refresh` and then `python -m market_data verify`. The staged directory is `runs/025/market-snapshot`. Review provider editions, their terms and the inventory before explicitly adopting the verified files. For a local preview use the `OPTIMIZER_MARKET_SNAPSHOT` environment variable to point to the verified staging directory. Automatic refresh is disabled.

The release manifest and SHA-256 list are generated alongside the archives in `runs/candidate/v0.6.2`. Use `bash frontend/tools/rebuild_market_rc.sh` from the source tree to verify the first build, extract it into a fresh directory, rebuild and compare archives, and compare the emitted site inventory. Use Git Bash on Windows.

Known limits include the outstanding 2027 PTAX publication exceptions, delayed survey releases, historical source revisions and market series withheld pending downstream permission. Manual narrated accessibility acceptance is recorded separately in the review.
