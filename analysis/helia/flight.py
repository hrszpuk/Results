"""Loading the flight as one timeline.

Master was power-cycled repeatedly during the flight, so the on-board data
arrives as four separate runs with four separate clocks starting at zero.
Analysis wants none of that: it wants one continuous flight. This module
concatenates the anchored runs on their UTC timestamps and keeps the run
label on every row, so a gap in the data can always be traced back to the
power cycle that caused it.
"""
import pandas as pd

from . import config


def manifest():
    return pd.read_csv(config.OUT_DIR / "runs.csv")


def load_runs(kind="flight"):
    """Every exported run of one kind, concatenated, sorted by wall clock."""
    man = manifest()
    rows = man[(man["kind"] == kind) & (man["start_utc"].notna())]
    parts = []
    for _, row in rows.iterrows():
        path = config.OUT_DIR / f"{row['run']}.parquet"
        if not path.exists():
            continue
        df = pd.read_parquet(path)
        df["run"] = row["run"]
        df["anchor_method"] = row["anchor_method"]
        parts.append(df)
    if not parts:
        raise FileNotFoundError(
            f"no exported {kind} runs - run analysis/preprocessor.py first")
    out = pd.concat(parts, ignore_index=True)
    out = out.sort_values("t_utc").reset_index(drop=True)
    out["t_local"] = out["t_utc"].dt.tz_convert(
        f"Etc/GMT-{config.LOCAL_UTC_OFFSET_HOURS}")
    return out


def gaps(df, min_seconds=20):
    """Stretches of wall clock with no on-board data at all.

    These are the power cycles: the ground station kept receiving, the SD log
    did not. Worth quantifying rather than glossing, because every "the
    experiment did X at time T" claim has to survive the question of whether
    there was data at time T.
    """
    t = df["t_utc"].drop_duplicates().sort_values()
    d = t.diff().dt.total_seconds()
    out = pd.DataFrame({"gap_start": t.shift(1)[d >= min_seconds],
                        "gap_end": t[d >= min_seconds],
                        "seconds": d[d >= min_seconds]})
    return out.reset_index(drop=True)


def series(df, msg, field, source=None):
    m = (df["msg"] == msg) & (df["field"] == field)
    if source is not None:
        m &= df["source"] == source
    out = df.loc[m, ["t_utc", "t_local", "run", "value"]].dropna(subset=["value"])
    return out.sort_values("t_utc").reset_index(drop=True)


def wide(df, msg, source=None):
    m = df["msg"] == msg
    if source is not None:
        m &= df["source"] == source
    sub = df.loc[m & df["field"].notna()]
    if sub.empty:
        return pd.DataFrame()
    out = sub.pivot_table(index=["t_utc", "run"], columns="field",
                          values="value", aggfunc="last", observed=True)
    out.columns.name = None
    return out.reset_index().sort_values("t_utc").reset_index(drop=True)
