#!/usr/bin/env python3
"""
ByteVerity MDM v6.0 (M4.2) TPC-H OpenHouse Runner & Cost x Runtime Calculator (MIT License).
Protocol:
  - All 22 standard TPC-H queries, default engine settings (tuned=no), zero query rewrites, zero result cache.
  - 1 cold warmup + 3 hot runs -> OpenHouse best-of-3 hot latency per query.
  - Strict row-by-row parity verification against golden DuckDB reference outputs:
      * Integer values require exact equality (zero tolerance).
      * Decimal/float values are classified as EXACT (0.0 diff) vs WITHIN_TOLERANCE (cent-level <= 0.01).
  - Enforces PRAGMA MEMORY_RECONCILE (within_eps=true and untracked_mmap_count=0).
  - Computes TPC-H OpenHouse Cost x Runtime score across reference AWS US-East on-demand tiers.
"""
import argparse
import datetime
import decimal
import json
import os
import socket
import struct
import subprocess
import time

AWS_ON_DEMAND_USD_HR = {
    "c6a.large_4g_2vcpu": 0.0765,
    "c6a.xlarge_8g_4vcpu": 0.1530,
    "c6a.2xlarge_16g_8vcpu": 0.3060,
    "c6a.4xlarge_32g_16vcpu_compute": 0.6120,
    "c6a.4xlarge_32g_16vcpu_combined_gp3": 0.7490,
    "c8g.4xlarge_32g_16vcpu_compute": 0.6381,
    "c8g.4xlarge_32g_16vcpu_combined_gp3": 0.7066,
}


def compute_openhouse_cost_runtime(total_hot_s: float) -> dict:
    out = {}
    for tier, usd_hr in AWS_ON_DEMAND_USD_HR.items():
        cost_usd = (total_hot_s / 3600.0) * usd_hr
        out[tier] = {
            "hourly_usd": usd_hr,
            "run_cost_usd": round(cost_usd, 8),
            "cost_x_runtime_usd_sec": round(cost_usd * total_hot_s, 8),
        }
    return out


def fadvise_dontneed_dir(d: str):
    for fn in os.listdir(d):
        if fn.endswith(".mdm50"):
            fd = os.open(os.path.join(d, fn), os.O_RDONLY)
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(fd)


def send_query(sock_path: str, sql: str):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(300.0)
    s.connect(sock_path)
    try:
        b = sql.encode("utf-8")
        s.sendall(struct.pack("<I", len(b)) + b)

        def read_exact(n):
            buf = bytearray()
            while len(buf) < n:
                chunk = s.recv(min(1 << 20, n - len(buf)))
                if not chunk:
                    raise RuntimeError("EOF from mdm60-server")
                buf.extend(chunk)
            return bytes(buf)

        status, srv_s, plen = struct.unpack("<BdI", read_exact(13))
        payload = read_exact(plen).decode("utf-8", "replace")
        return status, srv_s, payload
    finally:
        s.close()


def parse_tsv_rows(payload: str):
    lines = payload.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return []
    return [ln.split("\t") for ln in lines[1:]]


def cell_compare(got, exp):
    """Compare a single cell. Returns ('EXACT' | 'WITHIN_TOLERANCE' | 'MISMATCH')."""
    if exp is None:
        return "EXACT" if got in ("", "\\N", "NULL", None) else "MISMATCH"
    if isinstance(exp, bool):
        return "EXACT" if str(got).strip().lower() == str(exp).lower() else "MISMATCH"
    if isinstance(exp, int):
        try:
            gd = decimal.Decimal(str(got).strip())
            if gd == decimal.Decimal(exp):
                return "EXACT"
            return "MISMATCH"
        except Exception:
            return "MISMATCH"
    if isinstance(exp, float):
        try:
            gd = decimal.Decimal(str(got).strip())
            ed = decimal.Decimal(str(exp))
            diff = abs(gd - ed)
            if diff == 0:
                return "EXACT"
            # TPC-H spec §2.1.3.5 allows cent-level (<= 0.01) rounding on floating/decimal results.
            if diff <= decimal.Decimal("0.01"):
                return "WITHIN_TOLERANCE"
            return "MISMATCH"
        except Exception:
            return "MISMATCH"
    return "EXACT" if str(got).strip() == str(exp).strip() else "MISMATCH"


def validate_tpch(qnr: int, got_rows, golden_dir: str):
    """Validate query output against golden JSON. Returns (validated_ok, verdict)."""
    gp = os.path.join(golden_dir, f"q{qnr:02d}.json")
    if not os.path.exists(gp):
        return False, "NO_GOLDEN"
    with open(gp, encoding="utf-8") as fh:
        exp_rows = json.load(fh)["rows"]
    if len(got_rows) != len(exp_rows):
        return False, f"row_count got={len(got_rows)} exp={len(exp_rows)}"
    saw_tolerance = False
    for ri, (gr, er) in enumerate(zip(got_rows, exp_rows)):
        if len(gr) != len(er):
            return False, f"r={ri} col_count got={len(gr)} exp={len(er)}"
        for ci, (gc, ec) in enumerate(zip(gr, er)):
            cmp_res = cell_compare(gc, ec)
            if cmp_res == "MISMATCH":
                return False, f"r={ri} c={ci} got={gc!r} exp={ec!r}"
            if cmp_res == "WITHIN_TOLERANCE":
                saw_tolerance = True
    return True, ("WITHIN_TOLERANCE" if saw_tolerance else "EXACT")


def read_proc_stats(pid: int) -> dict:
    st = {"vmhwm_mib": 0.0, "vmswap_mib": 0.0, "cpu_s": 0.0, "io_read_bytes": 0, "io_write_bytes": 0}
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("VmHWM:"):
                    st["vmhwm_mib"] = round(int(ln.split()[1]) / 1024.0, 2)
                elif ln.startswith("VmSwap:"):
                    st["vmswap_mib"] = round(int(ln.split()[1]) / 1024.0, 2)
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            parts = fh.read().rsplit(")", 1)[1].split()
        hz = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
        st["cpu_s"] = round((int(parts[11]) + int(parts[12])) / float(hz), 3)
        with open(f"/proc/{pid}/io", encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("read_bytes:"):
                    st["io_read_bytes"] = int(ln.split()[1])
                elif ln.startswith("write_bytes:"):
                    st["io_write_bytes"] = int(ln.split()[1])
    except Exception:
        pass
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mdm-server", default="/opt/byteverity-mdm/bin/mdm60-server")
    ap.add_argument("--mdm-client", default="/opt/byteverity-mdm/bin/mdm60-client")
    ap.add_argument("--catalog-dir", required=True)
    ap.add_argument("--queries-sql", required=True)
    ap.add_argument("--golden-dir", default="")
    ap.add_argument("--spill-dir", required=True)
    ap.add_argument("--scale-factor", type=int, default=10)
    ap.add_argument("--threads", type=int, default=12)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    os.makedirs(args.spill_dir, exist_ok=True)
    with open(args.queries_sql, encoding="utf-8") as fh:
        queries = [q.strip() for q in fh.read().split("-- QUERY_SEP") if q.strip()]
    if len(queries) != 22:
        raise ValueError(f"Expected 22 TPC-H queries, got {len(queries)}")

    sock = f"/var/tmp/bv_tpch60_{os.getpid()}.sock"
    pidf = os.path.join(args.spill_dir, f"tpch60_{os.getpid()}.pid")
    srv_log_path = os.path.join(args.spill_dir, f"tpch60_{os.getpid()}.server.log")
    for p in (sock, pidf):
        if os.path.exists(p):
            os.unlink(p)

    fadvise_dontneed_dir(args.catalog_dir)
    srv_log_fh = open(srv_log_path, "wb")
    srv = subprocess.Popen(
        [
            args.mdm_server,
            "--catalog-dir", args.catalog_dir,
            "--socket", sock,
            "--pidfile", pidf,
            "--spill-dir", args.spill_dir,
            "--threads", str(args.threads),
        ],
        stdout=subprocess.DEVNULL,
        stderr=srv_log_fh,
    )
    try:
        ready = False
        for _ in range(150):
            if srv.poll() is not None:
                break
            if os.path.exists(sock):
                try:
                    st, _, _ = send_query(sock, "SELECT 1")
                    if st == 0:
                        ready = True
                        break
                except Exception:
                    pass
            time.sleep(0.05)
        if not ready:
            srv_log_fh.flush()
            tail = ""
            try:
                with open(srv_log_path, encoding="utf-8", errors="replace") as lf:
                    tail = lf.read()[-1000:]
            except Exception:
                pass
            raise RuntimeError(f"mdm60-server failed readiness check (rc={srv.poll()}): {tail}")

        q_results = []
        succeeded_cnt = 0
        validated_cnt = 0
        exact_cnt = 0
        tolerance_cnt = 0

        for idx, sql in enumerate(queries):
            qnr = idx + 1
            runs = []
            got_rows = None
            err = None
            for r in range(4):
                st, srv_s, pay = send_query(sock, sql)
                if st != 0:
                    err = pay.strip() or f"status={st}"
                    break
                runs.append(srv_s)
                if r == 0:
                    got_rows = parse_tsv_rows(pay)

            if err or len(runs) != 4:
                exec_ok = False
                validated_ok = False
                note = f"ERR: {(err or 'incomplete repeats')[:160]}"
                cold_s = None
                best3_hot_s = None
            else:
                exec_ok = True
                succeeded_cnt += 1
                cold_s = round(runs[0], 6)
                best3_hot_s = round(min(runs[1:]), 6)
                if args.golden_dir:
                    validated_ok, note = validate_tpch(qnr, got_rows, args.golden_dir)
                    if validated_ok:
                        validated_cnt += 1
                        if note == "EXACT":
                            exact_cnt += 1
                        elif note == "WITHIN_TOLERANCE":
                            tolerance_cnt += 1
                else:
                    validated_ok = False
                    note = "UNVALIDATED"

            q_results.append({
                "query": f"Q{qnr:02d}",
                "exec_ok": exec_ok,
                "validated": validated_ok,
                "note": note,
                "rows": len(got_rows) if got_rows is not None else -1,
                "cold_s": cold_s,
                "hot_runs_s": [round(x, 6) for x in runs[1:]] if exec_ok else [],
                "best_of_3_hot_s": best3_hot_s,
            })

        # Strictly enforce PRAGMA MEMORY_RECONCILE via mdm60-client
        reconcile = None
        reconcile_err = None
        reconcile_pass = False
        if not os.path.exists(args.mdm_client):
            reconcile_err = f"mdm60-client not found at {args.mdm_client}"
        else:
            cp = subprocess.run(
                [args.mdm_client, "--socket", sock, "--sql", "PRAGMA MEMORY_RECONCILE"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            if cp.returncode != 0 or not cp.stdout.strip():
                reconcile_err = f"PRAGMA MEMORY_RECONCILE failed rc={cp.returncode}: {cp.stderr.strip()[:200]}"
            else:
                try:
                    reconcile = json.loads(cp.stdout.strip().splitlines()[-1])
                    reconcile_pass = (
                        reconcile.get("within_eps") is True
                        and int(reconcile.get("untracked_mmap_count", -1)) == 0
                    )
                    if not reconcile_pass:
                        reconcile_err = (
                            f"reconcile failed: within_eps={reconcile.get('within_eps')} "
                            f"untracked_mmap_count={reconcile.get('untracked_mmap_count')}"
                        )
                except Exception as exc:
                    reconcile_err = f"unparseable reconcile JSON: {exc}"

        all_exec_ok = (succeeded_cnt == 22) and all(x["cold_s"] is not None and x["best_of_3_hot_s"] is not None for x in q_results)
        cold_sum = round(sum(x["cold_s"] for x in q_results), 4) if all_exec_ok else None
        hot_sum = round(sum(x["best_of_3_hot_s"] for x in q_results), 4) if all_exec_ok else None
        cost_table = compute_openhouse_cost_runtime(hot_sum) if hot_sum is not None else None
        proc = read_proc_stats(srv.pid)

        if not all_exec_ok:
            status = "FAILED_QUERY_EXECUTION"
        elif not reconcile_pass:
            status = "FAILED_MEMORY_RECONCILE"
        elif not args.golden_dir:
            status = "UNVALIDATED_TIMING_ONLY"
        elif validated_cnt != 22:
            status = "FAILED_VALIDATION"
        elif tolerance_cnt == 0:
            status = "QUALIFIED_EXACT"
        else:
            status = "QUALIFIED_WITHIN_CENT_TOLERANCE"

        receipt = {
            "schema_version": "byteverity_tpch_openhouse_v3",
            "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "status": status,
            "tpc_fair_use_disclaimer": "TPC-H derived (OpenHouse unaudited qualification); not an audited TPC-H publication.",
            "system": "ByteVerity MDM v6.0 (M4.2)",
            "proprietary": True,
            "tuned": False,
            "scale_factor": args.scale_factor,
            "threads": args.threads,
            "protocol": "1 cold + best-of-3 hot, all 22 queries, zero result cache, zero query rewrites",
            "succeeded_queries": succeeded_cnt,
            "validated_queries": validated_cnt,
            "exact_queries": exact_cnt,
            "within_tolerance_queries": tolerance_cnt,
            "total_queries": 22,
            "cold_sum_s": cold_sum,
            "best_of_3_hot_sum_s": hot_sum,
            "proc": proc,
            "memory_reconcile_pass": reconcile_pass,
            "memory_reconcile_error": reconcile_err,
            "memory_reconcile": reconcile,
            "openhouse_cost_x_runtime_us_east": cost_table,
            "queries": q_results,
        }
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(receipt, f, indent=2)
        print(
            f"TPCH_OPENHOUSE SF{args.scale_factor} status={status} "
            f"exec={succeeded_cnt}/22 validated={validated_cnt}/22 (exact={exact_cnt}, tol={tolerance_cnt}) "
            f"reconcile_pass={reconcile_pass} cold={cold_sum}s hot={hot_sum}s VmHWM={proc['vmhwm_mib']}MiB"
        )
        if status.startswith("FAILED_"):
            raise SystemExit(1)
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
        srv_log_fh.close()
        for f in (sock, pidf):
            if os.path.exists(f):
                os.unlink(f)


if __name__ == "__main__":
    main()
