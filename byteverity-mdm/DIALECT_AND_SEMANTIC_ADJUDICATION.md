# TPC-H OpenHouse — SQL Dialect, Semantic & Numerical Adjudication (ByteVerity MDM v6.0 M4.2)

> **TPC Fair Use Notice:** All results are **TPC-H derived (TPC-H OpenHouse unaudited benchmark runs)**, NOT audited official TPC publications (`QphH` and `$/QphH` are not claimed).  
> **Engine:** ByteVerity MDM v6.0 Phase M4.2 (`x86-64-v3`, `ZMM=0`, `EVEX/k-reg=0`, plus `arm64`, Ed25519-signed).

## 1. Standard TPC-H 22-Query Exactness Verification

| Scale & Memory Envelope | MDM v6.0 M4.2 Valid | DuckDB 2.0.1 Native Valid | DuckDB 2.0.1 Parquet Valid | Dialect Rewrites | Result Cache |
|---|---:|---:|---:|---:|---|
| Local `SF10` (`8G` zero-swap, `12T`) | **`22/22 EXACT`** | `22/22` | N/A | `0` | None |
| AWS `E1` `c6a.4xlarge` `SF100` (`8G` zero-swap, `16T`) | **`22/22 EXACT`** | `22/22` | `21/22` (`Q13` OOM) | `0` | None |
| AWS `E1` `c6a.4xlarge` `SF100` (`4G` zero-swap, `16T`) | **`22/22 EXACT`** | `22/22` | `20/22` (`Q10,Q13` OOM) | `0` | None |
| AWS `E1` `c8g.4xlarge` (`arm64`) `SF100` (`8G` zero-swap, `16T`) | **`22/22 EXACT`** | `22/22` | `21/22` (`Q13` OOM) | `0` | None |
| AWS `E1` `c8g.4xlarge` (`arm64`) `SF100` (`4G` zero-swap, `16T`) | **`22/22 EXACT`** | `22/22` | `20/22` (`Q10,Q13` OOM) | `0` | None |

## 2. Semantic & Numerical Upgrades in MDM v6.0 (M4.2) vs Prior v5.3

1. **Empty-Aggregate ANSI `NULL` Compliance (Prior v5.3 `H04` Fixed):** Verified live on `SF10` (`SELECT SUM(l_quantity), AVG(l_extendedprice), MIN(l_discount), MAX(l_tax), COUNT(*) FROM lineitem WHERE l_orderkey < 0` -> `NULL, NULL, NULL, NULL, 0`).
2. **Exact `0.0 ULP` Permutation-Invariant Binary64 Accumulation (Native `DOUBLE` Columns):** Verified live on `[+1e16, 200,000 × 1.0, -1e16]` and reversed permutation `[-1e16, +1e16, 200,000 × 1.0]` -> exact `200000.0 == 200000.0` (`0.0 ULP` drift).
   - *Honest Nuance:* The exact `0.0 ULP` superaccumulator applies to native `DOUBLE` column `SUM`/`AVG` aggregations; arbitrary dynamic `CASE WHEN` expression sums currently evaluate in standard IEEE-754 double (`0.0` on `1e16 + 1.0 - 1e16`).
3. **Exact `__int128` Fixed-Point `DECIMAL` Arithmetic:** All TPC-H `dec2_cols` (`l_quantity`, `l_extendedprice`, `l_discount`, `l_tax`, `o_totalprice`, `c_acctbal`, `s_acctbal`, `p_retailprice`, `ps_supplycost`) compute exact `__int128` aggregates without binary64 drift.
4. **Kernel-Reconciled Memory Governance (`PRAGMA MEMORY_RECONCILE`):** Verified `within_eps = true` and `untracked_mmap_count = 0` after every AWS `SF100` (`88/88`) and local `SF10` (`22/22`) run (`drift = 6.71 MiB` on `SF10`, `7.39–8.63 MiB` on AWS `SF100`).

## 3. Honest In-RAM vs Out-of-Core Crossover Disclosure

- **Out-of-Core `SF100` (`8G` & `4G` zero-swap, AWS `E1 External`):** MDM v6.0 M4.2 decisively beats DuckDB 2.0.1 Native on `Cost × Runtime` (`8.77×` better on ARM64 `8G`, `2.48×` better on AMD64 `8G` (matched `$0.7490/hr` `c6a.4xlarge` combined rate: `0.9348` vs `2.3211`), `1.80×` better on ARM64 `4G`) with `0` cgroup stalls at `4G` (`1,966–1,995 MiB` `VmHWM` vs DuckDB's `3,722–3,747 MiB` and `900K+` stalls), while DuckDB Parquet OOMs (`Q13` at `8G`, `Q10+Q13` at `4G`).
- **Memory-Resident `SF10` (`8G` zero-swap, `12T` local):** When the entire `SF10` dataset fits comfortably in RAM, **DuckDB 2.0.1 Native is `3.05×` faster on wall-clock (`1.497 s` vs MDM v6.0 M4.2 `4.561 s` hot, `49.1 s` vs `94.1 s` CPU)** while MDM v6.0 M4.2 wins `Q04` (`1.54×`), uses `25.2%` less storage (`1.97 GiB` vs `2.63 GiB`), and holds `27.2%` lower cgroup peak RAM (`3,648 MiB` vs `5,008 MiB`). MDM v6.0 M4.2 prioritizes strict `MemoryLedger` accounting and exact arithmetic over unconstrained in-RAM micro-latency.
