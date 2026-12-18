"""The flight profile, from vessel pressure alone.

The flight phase recorded on board is a record of what someone pressed on the
ground: it was reset to TESTING by every power cycle and only advanced
manually, twice. It cannot be used to say where the gondola was.

Pressure can, because the vessel did not hold pressure. It sat at ~968 mbar on
the pad and fell to ~19 mbar, so the sensor tracked ambient closely enough to
show when the gondola was climbing, floating or coming down.

No altitude is derived here, on purpose. Converting to altitude needs an
atmosphere model the measurement does not support (the vessel leaked, so its
pressure is not ambient pressure, and a standard atmosphere is not the real
one), and the number it would produce would look more precise than it is.
Everything below is in mbar or in percent-per-minute of pressure. For
altitude, use EuroLaunch's GPS.

Segmentation works on the rate of change of log-pressure, in percent per
minute. Log-pressure is used rather than raw mbar so that one threshold works
at every pressure: a steady climb shows as a roughly steady percentage fall,
whether the vessel is at 900 mbar or at 30.
"""
import numpy as np
import pandas as pd


def pressure_profile(flight_df, smooth_s=30):
    """Pressure and its rate of change on a regular one-second grid.

    Resampled before differentiating: the raw series is 1 Hz but with gaps
    across the power cycles, and differentiating an unevenly sampled series
    gives spikes that are an artefact of the sampling, not of the balloon.
    """
    from . import flight as flight_mod

    raw = flight_mod.series(flight_df, "PRESSURE", "pressure_mbar")
    if raw.empty:
        return pd.DataFrame()

    s = raw.set_index("t_utc")["value"].sort_index()
    s = s[~s.index.duplicated(keep="last")]
    grid = s.resample("1s").mean().interpolate(limit=60, limit_area="inside")

    df = pd.DataFrame({"pressure_mbar": grid})
    df["pressure_smooth"] = df["pressure_mbar"].rolling(
        f"{smooth_s}s", min_periods=3).median()
    # Rate over a minute: a balloon does not change speed faster than that,
    # and a shorter window just amplifies sensor noise.
    df["dpdt_mbar_min"] = df["pressure_smooth"].diff(60)
    df["dlnp_pct_min"] = 100.0 * np.log(df["pressure_smooth"]).diff(60)
    return df.reset_index().rename(columns={"index": "t_utc"})


def segment(profile_df, climb_pct_min=0.8, still_pct_min=0.4,
            ground_mbar=800.0, ceiling_ratio=1.15, min_segment_s=120):
    """Label each second GROUND / ASCENT / FLOAT / DESCENT from pressure.

    climb_pct_min   pressure falling (or rising) faster than this, in % per
                    minute, is ascent (or descent)
    still_pct_min   slower than this is not moving
    ground_mbar     not moving above this pressure is on the ground
    ceiling_ratio   within this factor of the lowest pressure reached, and not
                    changing fast, counts as float

    The ceiling rule matters. A balloon does not stop climbing abruptly - it
    tapers, and for twenty minutes near the top the rate sits between the
    "still" band and the climb threshold, belonging to neither. Being near the
    lowest pressure of the flight and not changing fast is float, whatever
    the rate is doing.

    Short excursions are absorbed into their neighbours so that one noisy
    minute does not split the float into three.
    """
    if profile_df.empty:
        return profile_df

    df = profile_df.copy()
    rate = df["dlnp_pct_min"]
    p = df["pressure_smooth"]
    p_min = p.min()

    label = pd.Series("UNKNOWN", index=df.index, dtype=object)
    label[(rate.abs() <= still_pct_min) & (p >= ground_mbar)] = "GROUND"
    label[rate <= -climb_pct_min] = "ASCENT"
    label[rate >= climb_pct_min] = "DESCENT"
    label[(rate.abs() <= still_pct_min) & (p < ground_mbar)] = "FLOAT"
    at_ceiling = (p <= p_min * ceiling_ratio) & (rate.abs() < climb_pct_min)
    label[at_ceiling] = "FLOAT"
    label = label.where(label != "UNKNOWN").ffill().bfill()

    # Absorb runs shorter than min_segment_s into whatever preceded them.
    group = (label != label.shift()).cumsum()
    sizes = label.groupby(group).transform("size")
    label = label.where(sizes >= min_segment_s).ffill().bfill()

    df["segment"] = label
    return df


def summary(profile_df):
    """The numbers a write-up needs, as a dict. Pressure only."""
    if profile_df.empty or "segment" not in profile_df:
        return {}

    df = profile_df
    out = {
        "ground_pressure_mbar": round(float(df["pressure_smooth"].max()), 1),
        "min_pressure_mbar": round(float(df["pressure_smooth"].min()), 1),
        "data_start_utc": df["t_utc"].iloc[0].isoformat(),
        "data_end_utc": df["t_utc"].iloc[-1].isoformat(),
    }

    for seg in ("ASCENT", "FLOAT", "DESCENT"):
        part = df[df["segment"] == seg]
        if part.empty:
            continue
        out[f"{seg.lower()}_start_utc"] = part["t_utc"].iloc[0].isoformat()
        out[f"{seg.lower()}_end_utc"] = part["t_utc"].iloc[-1].isoformat()
        out[f"{seg.lower()}_minutes"] = round(len(part) / 60.0, 1)
        out[f"{seg.lower()}_mean_dpdt_mbar_min"] = round(
            float(part["dpdt_mbar_min"].mean()), 2)
        out[f"{seg.lower()}_mean_dlnp_pct_min"] = round(
            float(part["dlnp_pct_min"].mean()), 2)
        out[f"{seg.lower()}_pressure_range_mbar"] = [
            round(float(part["pressure_smooth"].min()), 1),
            round(float(part["pressure_smooth"].max()), 1),
        ]

    floatp = df[df["segment"] == "FLOAT"]
    if not floatp.empty:
        out["float_pressure_mbar"] = round(float(floatp["pressure_smooth"].median()), 2)
    return out
