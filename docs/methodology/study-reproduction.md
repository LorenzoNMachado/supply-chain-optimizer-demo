# Reproducing the v0.3.0 studies

## Static evidence reproduction

The [README](../../README.md) shows how to verify and serve the ZIP using standard-library Python. The build checks digest-pinned industrial and predictive projections and verifies the inherited Strategy artifact. The projections retain full precision. The browser reproduces the archived results without training or solving. [Field-level scope](../benchmarks/round-014-b/README.md)

## Acquire source data separately

Use CPython 3.13.7 and install `docs/research/industrial-datasets/012-b/requirements.txt` in a separate environment. Keep downloaded inputs and generated outputs under the ignored `runs/` directory. The original dataset terms apply to those files.

**Brazilian beverage benchmark.** Download `Dataset_G1.xlsx` from Juan Piñeros and colleagues' version 1 dataset, DOI `10.17632/j2x3gbskfw.1`. Save it as `runs/012-a/raw/beverage/Dataset_G1.xlsx`. The workbook SHA-256 is `8f06954c2c88850041888cc0eb97ee25b8116661a0b7f3fe78c68c37d6fdb009`. [Versioned dataset](https://data.mendeley.com/datasets/j2x3gbskfw/1) · [Exact workbook](https://data.mendeley.com/public-files/datasets/j2x3gbskfw/files/7fa08eed-0013-4f6e-b43d-6a49836c4e22/file_downloaded)

```text
python -c "from hashlib import file_digest; print(file_digest(open('runs/012-a/raw/beverage/Dataset_G1.xlsx', 'rb'), 'sha256').hexdigest())"
python docs/research/industrial-datasets/012-b/g17_optimizer.py --output runs/g17-reproduction.json
```

The repository's optimizer uses exact rational timing, a sampled finite restricted family and a 90-second wall budget. It provides no solver gap or global lower bound. The runner uses the included frozen comparator witness. Search results can vary if the wall cap interrupts execution. The archived projection supports exact static reproduction.

**FreshRetailNet-50K.** Obtain the pinned train and evaluation partitions from Dingdong Limited's dataset. The acquisition program verifies SHA-256 and writes the source partitions locally. Its verification-only mode checks files already present. [Pinned dataset and terms](https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/tree/c374e85975c82816c495acfa904cc55ab14a47d3)

```text
python docs/research/industrial-datasets/012-b/fresh_acquire.py
python docs/research/industrial-datasets/012-b/fresh_acquire.py --verify-only
```

The supplied code covers forecasting features, model fitting, calibration, the frozen evaluation protocol and scoring. The original once-only execution uses a guarded source revision and private sealed forecasts, outcomes and execution state. Those artifacts and the original private Git history are separate from the source snapshot. Exact historical replay requires authorized access to that context. Acquiring source partitions alone does not reproduce the original seals, and new runs have separate provenance.
