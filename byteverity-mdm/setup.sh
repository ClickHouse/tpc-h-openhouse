#!/usr/bin/env bash
# ByteVerity MDM v6.0 (M4.2) TPC-H OpenHouse Setup & Parquet Compiler (MIT License)
set -euo pipefail

PARQUET_DIR="${1:-./tpch_parquet}"
OUT_CATALOG_DIR="${2:-./tpch_mdm50}"
MDM_BIN_DIR="${MDM_BIN_DIR:-/opt/byteverity-mdm/bin}"

if [[ ! -x "${MDM_BIN_DIR}/mdm60-compile" ]]; then
    echo "Error: mdm60-compile not found at ${MDM_BIN_DIR}/mdm60-compile" >&2
    echo "Extract verified byteverity-mdm-v6.0-linux-{x86_64,arm64}.tar.gz and set MDM_BIN_DIR." >&2
    exit 1
fi

mkdir -p "$OUT_CATALOG_DIR"

declare -A DATE_COLS=(
    [orders]="o_orderdate"
    [lineitem]="l_shipdate,l_commitdate,l_receiptdate"
)

for tbl in region nation supplier part customer partsupp orders lineitem; do
    SRC="${PARQUET_DIR}/${tbl}.parquet"
    if [[ ! -f "$SRC" ]]; then
        echo "Missing Parquet file: $SRC" >&2
        exit 1
    fi
    EXTRA=()
    if [[ -n "${DATE_COLS[$tbl]:-}" ]]; then
        EXTRA+=(--date-cols "${DATE_COLS[$tbl]}")
    fi
    "${MDM_BIN_DIR}/mdm60-compile" \
        --parquet "$SRC" \
        --out "${OUT_CATALOG_DIR}/${tbl}.mdm50" \
        "${EXTRA[@]}"
done

python3 - "$OUT_CATALOG_DIR" <<'PY'
import json, os, sys
out_dir = sys.argv[1]
dec2 = {
    "region": [], "nation": [],
    "supplier": ["s_acctbal"],
    "part": ["p_retailprice"],
    "customer": ["c_acctbal"],
    "partsupp": ["ps_supplycost"],
    "orders": ["o_totalprice"],
    "lineitem": ["l_quantity", "l_extendedprice", "l_discount", "l_tax"],
}
dates = {
    "region": [], "nation": [], "supplier": [], "part": [],
    "customer": [], "partsupp": [],
    "orders": ["o_orderdate"],
    "lineitem": ["l_shipdate", "l_commitdate", "l_receiptdate"],
}
cat = {"tables": {}}
for tbl in ["region", "nation", "supplier", "part", "customer", "partsupp", "orders", "lineitem"]:
    p = os.path.join(out_dir, f"{tbl}.mdm50")
    cat["tables"][tbl] = {
        "file": f"{tbl}.mdm50",
        "dec2_cols": dec2[tbl],
        "date_cols": dates[tbl],
        "mdm50_bytes": os.path.getsize(p),
    }
with open(os.path.join(out_dir, "catalog.json"), "w") as f:
    json.dump(cat, f, indent=2)
print("Wrote catalog.json successfully for ByteVerity MDM v6.0 (M4.2).")
PY
