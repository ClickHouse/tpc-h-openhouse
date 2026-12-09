# ByteVerity MDM v6.0 (M4.2) — TPC-H OpenHouse Submission

> **TPC Fair Use Policy Notice:** All results in this directory are **TPC-H derived (TPC-H OpenHouse unaudited benchmark runs)**, NOT official audited TPC-H benchmark publications. Official TPC trademarks (`QphH`, `$/QphH`) are not claimed.

## Verified Dual-Arch Signed Release Artifacts

| Architecture | Release Tarball (`https://github.com/byteverity/byteverity-mdm/releases/download/v6.0-m4.2/...`) | SHA-256 | ISA & Verification |
|---|---|---|---|
| `linux-x86_64` | `byteverity-mdm-v6.0-linux-x86_64.tar.gz` (`+ .sig`, `.sha256`) | `919c94e92320c114051ba4dda598d10b09167ff702c579181e6a3696dd07d684` | `x86-64-v3`, `ZMM=0`, `EVEX/k-reg=0`, stripped |
| `linux-arm64` | `byteverity-mdm-v6.0-linux-arm64.tar.gz` (`+ .sig`, `.sha256`) | `39f1482937e3c3b9ab425af6186779e809063df96034419a306ce30f97653178` | `ARMv8.2-A`, stripped |
| Ed25519 Root | `BYTEVERITY_RELEASE_PUBKEY.pem` | `c274ef1051cdc5d064141672b4ef4426682c85453bf68e7ee55aa07c210237a5` | Detached `.sig` verified |

## Reproduction

```bash
# 1. Verify Ed25519 signature & SHA-256 of release tarball
openssl pkeyutl -verify -pubin -inkey BYTEVERITY_RELEASE_PUBKEY.pem -rawin \
  -in byteverity-mdm-v6.0-linux-x86_64.tar.gz -sigfile byteverity-mdm-v6.0-linux-x86_64.tar.gz.sig

# 2. Extract to /opt/byteverity-mdm and compile TPC-H Parquet tables via mdm60-compile
sudo mkdir -p /opt/byteverity-mdm
sudo tar -xzf byteverity-mdm-v6.0-linux-x86_64.tar.gz -C /opt/byteverity-mdm --strip-components=1
./setup.sh ./tpch_parquet ./tpch_mdm50

# 3. Execute all 22 TPC-H queries (1 cold + best-of-3 hot, zero result cache, zero query rewrites)
python3 run.py \
  --mdm-server /opt/byteverity-mdm/bin/mdm60-server \
  --mdm-client /opt/byteverity-mdm/bin/mdm60-client \
  --catalog-dir ./tpch_mdm50 \
  --queries-sql ./tpch_22.sql \
  --spill-dir /var/tmp/mdm_spill \
  --scale-factor 10 \
  --out ./results_out.json
```

## Receipts Included
- `results_sf100/*.json` & `results_enriched_sf100/*.json` — Standard OpenHouse-schema (`22 × [hot1, hot2, hot3]` + `costs[]`) JSON files for all four verified AWS `us-east-1` `SF100` runs (`c6a.4xlarge` `x86_64` and `c8g.4xlarge` `arm64`, each at `8G` and `4G` zero-swap cgroup tiers), directly ingestible by `_analyze/ingest_results.sh`.
- `results_sf10/local_x86_64_8g_12t_sf10.json` — Standard OpenHouse-schema raw timings for the controlled local `SF10` (`8G` zero-swap, `12T`) run (intentionally omitted from `results_enriched_sf10/` because local runs do not have cloud billing rates).
- [`results_aws_sf100_e1_external.json`](results_aws_sf100_e1_external.json) — Consolidated live AWS `E1 External` `SF100` (`866M` rows) `88/88` exact receipt including cgroup memory peaks, `PRAGMA MEMORY_RECONCILE`, and matched `DuckDB 2.0.1` references.
- [`results_sf10_8g_local.json`](results_sf10_8g_local.json) — Detailed controlled `SF10` (`8G` zero-swap, `12T`) `22/22 EXACT` head-to-head receipt vs `DuckDB 2.0.1 Native` (including honest in-RAM crossover disclosure).

## Licensing
- Evaluation binaries (`mdm60-compile`, `mdm60-server`, `mdm60-client`) are free for public benchmarking & non-production evaluation (Schedule C) and personal non-commercial use (Schedule A) under the [ByteVerity Software & Evaluation Licence v1.0](https://byteverity.github.io/byteverity-mdm/license.html) (`mohit@byteverity.com`).
- Scripts and documentation in this directory are MIT-licensed.
