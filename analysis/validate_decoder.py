#!/usr/bin/env python3
"""Check this repo's decoder against the ground station's, row by row.

    python3 analysis/validate_decoder.py                 # flight day
    python3 analysis/validate_decoder.py --all-csvs      # every session

The ground station wrote a human-readable `summary` for every frame it
received, using its own decoder (GroundSupportSoftware/ttc_common.py), and
kept the raw payload alongside it in `raw_hex`. Decoding that payload here and
comparing the numbers is therefore a free, independent check on ~750,000
frames from flight day alone - two decoders written from the same protocol,
which is the only way either can catch its own mistakes.

It earns its keep: an earlier version of this analysis read the flight phase
out of byte 0 of CMD_FLIGHT_PHASE, which is the sequence number. Every
conclusion drawn from it was wrong and nothing complained.

Only fields the summary prints as `name=value` are compared. Bit masks and
prose ("heaters off - no board temperature to decide on") are not, so a clean
run here means the numbers agree, not that every byte was checked.
"""
import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helia import catalog, config

PAIR = re.compile(r"(?<![\w.])([a-z][a-z0-9_]*)=(n/a|-?\d+(?:\.\d+)?)(?![\w.])")

# The summary prints a scaled integer to a fixed number of decimals, so the
# comparison has to allow for that rounding and nothing more.
TOLERANCE = 0.011


def compare_csv(path, limit=None):
    checked = compared = 0
    mismatches = defaultdict(list)
    missing_fields = defaultdict(int)
    unknown_msgs = defaultdict(int)

    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            if limit and checked >= limit:
                break
            checked += 1
            try:
                data = bytes.fromhex(row["raw_hex"])
                dlc = int(row["dlc"])
            except (ValueError, KeyError):
                continue

            source, type_hex = row["source"], row["type_hex"]
            try:
                msg_type = int(type_hex, 16)
            except ValueError:
                continue

            name, fields = catalog.decode(source, msg_type, data, dlc)
            if name is None:
                unknown_msgs[f"{source} {type_hex}"] += 1
                continue

            for field, text in PAIR.findall(row["summary"]):
                if field not in fields:
                    # Either a field the summary renames, or prose that
                    # happens to look like an assignment. Counted, not failed.
                    missing_fields[f"{source} {name}.{field}"] += 1
                    continue
                mine = fields[field]
                compared += 1
                if text == "n/a":
                    if mine is not None:
                        mismatches[f"{source} {name}.{field}"].append(
                            f"theirs=n/a mine={mine}")
                    continue
                theirs = float(text)
                if mine is None:
                    mismatches[f"{source} {name}.{field}"].append(
                        f"theirs={theirs} mine=n/a")
                elif abs(float(mine) - theirs) > TOLERANCE:
                    mismatches[f"{source} {name}.{field}"].append(
                        f"theirs={theirs} mine={mine}")

    return checked, compared, mismatches, missing_fields, unknown_msgs


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all-csvs", action="store_true")
    ap.add_argument("--limit", type=int, default=None, help="rows per file")
    args = ap.parse_args()

    if args.all_csvs:
        paths = sorted(config.TELEMETRY_DIR.glob("telemetry_*.csv"))
    else:
        stamp = config.FLIGHT_DATE.replace("-", "")
        paths = sorted(config.TELEMETRY_DIR.glob(f"telemetry_{stamp}_*.csv"),
                       key=lambda p: p.stat().st_size, reverse=True)[:1]

    total_checked = total_compared = 0
    all_mismatch = defaultdict(list)
    all_missing = defaultdict(int)
    all_unknown = defaultdict(int)

    for path in paths:
        checked, compared, mism, missing, unknown = compare_csv(path, args.limit)
        total_checked += checked
        total_compared += compared
        for k, v in mism.items():
            all_mismatch[k].extend(v)
        for k, v in missing.items():
            all_missing[k] += v
        for k, v in unknown.items():
            all_unknown[k] += v
        print(f"{path.name}: {checked:,} frames, {compared:,} field comparisons, "
              f"{sum(len(v) for v in mism.values()):,} mismatches")

    print(f"\n{total_compared:,} field values compared across {total_checked:,} frames")

    if all_mismatch:
        print(f"\nMISMATCHES in {len(all_mismatch)} field(s):")
        for key, examples in sorted(all_mismatch.items(),
                                    key=lambda kv: -len(kv[1]))[:20]:
            print(f"  {key}: {len(examples):,} - e.g. {examples[0]}")
    else:
        print("\nno mismatches: every comparable field agrees with the ground station")

    if all_unknown:
        print("\nframes this decoder has no catalogue entry for:")
        for key, n in sorted(all_unknown.items(), key=lambda kv: -kv[1]):
            print(f"  {key}: {n:,}")

    if all_missing:
        print("\nsummary fields not compared (renamed or prose), top 10:")
        for key, n in sorted(all_missing.items(), key=lambda kv: -kv[1])[:10]:
            print(f"  {key}: {n:,}")

    return 1 if all_mismatch else 0


if __name__ == "__main__":
    sys.exit(main())
