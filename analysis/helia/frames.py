"""Turning a run's records into a tidy table.

The output is long - one row per decoded field, not per frame - because the
messages have nothing in common with each other. A wide table over sixty-odd
message types is mostly nulls, and every subsystem script would have to know
which columns belong to it. Long rows pivot to whatever shape a particular
analysis wants, and the pivot is one line.

Fields whose value was the "no reading" sentinel are kept as rows with a null
value rather than dropped, so a dead sensor is visible as a gap in the data
rather than as an absence that looks like the sensor was never fitted.
"""
import pandas as pd

from . import catalog, config

COLUMNS = ["t_ms", "t_utc", "sent", "can_id", "priority", "source", "msg", "field", "value"]


def run_table(records, anchor=None):
    """A long DataFrame for one run's records."""
    rows = []
    for r in records:
        if r.kind != config.REC_KIND_FRAME:
            continue
        prio, _, mtype = catalog.split_id(r.can_id)
        source = catalog.ns_name(r.can_id)
        name, fields = catalog.decode(source, mtype, r.data, r.dlc)
        if name is None:
            name = f"{source}_0x{mtype:02X}"
        if not fields:
            # A command or an undescribed frame: keep one row so the event
            # still appears on a timeline, with no value attached.
            rows.append((r.t_ms, r.sent, r.can_id, prio, source, name, None, None))
            continue
        for field, value in fields.items():
            rows.append((r.t_ms, r.sent, r.can_id, prio, source, name, field, value))

    df = pd.DataFrame(rows, columns=[c for c in COLUMNS if c != "t_utc"])
    df["priority"] = df["priority"].map(catalog.PRIORITY_NAMES).astype("category")
    for col in ("source", "msg", "field"):
        df[col] = df[col].astype("category")

    if anchor is not None:
        df["t_utc"] = pd.to_datetime(
            [anchor.to_utc(t) for t in df["t_ms"]], utc=True)
    else:
        df["t_utc"] = pd.NaT
    return df[COLUMNS]


def events(records):
    """Boot and ground-mark records, which are not CAN frames."""
    rows = []
    for r in records:
        if r.kind == config.REC_KIND_BOOT:
            rows.append((r.t_ms, "boot", r.data[0]))
        elif r.kind == config.REC_KIND_MARK:
            rows.append((r.t_ms, "mark", r.data[0]))
    return pd.DataFrame(rows, columns=["t_ms", "kind", "label"])


def series(df, msg, field, source=None):
    """One (t_utc, value) series, nulls dropped - the usual plotting shape."""
    m = (df["msg"] == msg) & (df["field"] == field)
    if source is not None:
        m &= df["source"] == source
    out = df.loc[m, ["t_ms", "t_utc", "value"]].dropna(subset=["value"])
    return out.sort_values("t_ms").reset_index(drop=True)


def wide(df, msg, source=None):
    """One message type as a wide table, a column per field."""
    m = df["msg"] == msg
    if source is not None:
        m &= df["source"] == source
    sub = df.loc[m & df["field"].notna()]
    if sub.empty:
        return pd.DataFrame()
    out = sub.pivot_table(index=["t_ms"], columns="field", values="value",
                          aggfunc="last", observed=True)
    out.columns.name = None
    return out.reset_index()
