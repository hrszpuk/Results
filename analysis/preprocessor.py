#!/usr/bin/env python3
"""Raw binary SD logs -> tidy Parquet, plus a manifest of what each run is.

    python3 analysis/preprocessor.py              # placed runs (flight + ground test)
    python3 analysis/preprocessor.py --all        # every run, including bench
    python3 analysis/preprocessor.py --min-min 5  # runs of at least 5 minutes

Writes into data/Preprocessed On-Board Flight Data/:

    runs.csv             every run found, whether or not it could be placed
    <run>.parquet        the long table for that run
    <run>.head.csv       the first 2000 rows, so the data is readable
                         without pandas
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from helia import anchor as anchor_mod
from helia import catalog, config, frames, runs as runs_mod


def telemetry_csvs():
    """The two long sessions: flight day and the post-flight ground test.

    The other 73 files are short test sessions; including them in the anchor
    search costs minutes and cannot help, because a run that was downlinked
    during a five-minute bench session is not a run anyone wants to analyse.
    """
    found = []
    for date in (config.FLIGHT_DATE, config.GROUND_TEST_DATE):
        stamp = date.replace("-", "")
        same_day = sorted(config.TELEMETRY_DIR.glob(f"telemetry_{stamp}_*.csv"),
                          key=lambda p: p.stat().st_size, reverse=True)
        found.extend(same_day[:1])
    return found


def classify(run, placed):
    """What kind of session this run was."""
    a = placed.get(run.name)
    if a is None:
        return "unplaced"
    day = a.to_local(run.t_first_ms).date().isoformat()
    if day == config.FLIGHT_DATE:
        return "flight"
    if day == config.GROUND_TEST_DATE:
        return "ground_test"
    return "other"


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="export every run, not just placed ones")
    ap.add_argument("--min-min", type=float, default=10.0, help="minimum run length to export")
    args = ap.parse_args()

    config.OUT_DIR.mkdir(parents=True, exist_ok=True)

    paths = sorted(config.RAW_DIR.glob("HELIA*.LOG"))
    print(f"reading {len(paths)} log files from {config.RAW_DIR.name}/ ...")
    cache = {}
    all_runs = runs_mod.build_runs(paths, cache=cache)
    print(f"  -> {len(all_runs)} runs ({sum(r.records for r in all_runs):,} records, "
          f"{sum(r.torn_bytes for r in all_runs):,} torn bytes)")

    csvs = telemetry_csvs()
    print(f"anchoring against {', '.join(p.name for p in csvs)} ...")
    matched = anchor_mod.anchor_runs(all_runs, cache, csvs)
    resets = [t for p in csvs for t in anchor_mod.phase_reset_times(p)]
    placed = anchor_mod.bracket_runs(all_runs, matched, resets)
    print(f"  -> {len(matched)} matched, {len(placed) - len(matched)} bracketed")

    manifest = []
    for run in all_runs:
        a = placed.get(run.name)
        kind = classify(run, placed)
        manifest.append({
            "run": run.name,
            "kind": kind,
            "files": " ".join(run.files),
            "records": run.records,
            "frames": run.frames,
            "torn_bytes": run.torn_bytes,
            "boots": run.boots,
            "marks": run.marks,
            "t_first_ms": run.t_first_ms,
            "t_last_ms": run.t_last_ms,
            "duration_s": round(run.duration_s, 1),
            "start_local": a.to_local(run.t_first_ms).isoformat(timespec="seconds") if a else "",
            "end_local": a.to_local(run.t_last_ms).isoformat(timespec="seconds") if a else "",
            "start_utc": a.to_utc(run.t_first_ms).isoformat(timespec="seconds") if a else "",
            "anchor_method": a.method if a else "",
            "anchor_matches": a.matches if a else 0,
            "anchor_resid_ms": round(a.residual_ms, 1) if a else "",
            "clock_drift_ppm": round(a.drift_ppm, 1) if a else "",
            "nodes": ",".join(run.nodes),
            "alive_last": f"0x{run.alive_last:02X}",
            "phases": ",".join(catalog.PHASE_NAMES.get(p, str(p))
                               for p in sorted(run.phases)),
            "sent": run.sent,
            "received": run.received,
        })
    man = pd.DataFrame(manifest)
    man.to_csv(config.OUT_DIR / "runs.csv", index=False)
    print(f"wrote {config.OUT_DIR.name}/runs.csv")

    exported = 0
    for run in all_runs:
        a = placed.get(run.name)
        if not args.all and a is None:
            continue
        if run.duration_s < args.min_min * 60:
            continue
        recs = [r for f in run.files for r in cache[f]]
        df = frames.run_table(recs, anchor=a)
        out = config.OUT_DIR / f"{run.name}.parquet"
        df.to_parquet(out, index=False, compression="zstd")
        df.head(2000).to_csv(config.OUT_DIR / f"{run.name}.head.csv", index=False)
        ev = frames.events(recs)
        if not ev.empty:
            ev.to_csv(config.OUT_DIR / f"{run.name}.events.csv", index=False)
        exported += 1
        print(f"  {run.name:7} {classify(run, placed):11} {len(df):>9,} rows  "
              f"{out.stat().st_size / 1e6:5.1f} MB  {' '.join(run.files)}")

    print(f"\nexported {exported} runs to {config.OUT_DIR}")
    flight = man[man["kind"] == "flight"]
    if not flight.empty:
        print("\nflight-day runs:")
        for _, row in flight.iterrows():
            print(f"  {row['run']:7} {row['start_local'][11:]} -> {row['end_local'][11:]} "
                  f"({row['duration_s'] / 60:5.0f} min)  {row['files']}  [{row['anchor_method']}]")


if __name__ == "__main__":
    main()
