"""The flight profile, derived from vessel pressure.

The flight phase recorded on board is a record of what someone pressed on the
ground: it was reset to TESTING by every power cycle and only advanced
manually, twice. It cannot be used to say where the gondola was.

Pressure can, because the vessel did not hold pressure. It sat at 968 mbar on
the pad and fell to 19 mbar, which is ambient at stratospheric float - a
sealed vessel would have stayed in the hundreds. So the pressure sensor is
effectively an ambient barometer, and ambient pressure gives altitude.

The conversion is the ICAO standard atmosphere, and its limits should be
stated wherever a number from it is quoted: real atmospheric temperature
departs from the standard, and over Arctic Sweden in October the stratosphere
runs colder than standard, which makes a pressure-derived altitude read HIGH.
Treat these altitudes as good to about a kilometre, and replace them with
EuroLaunch's GPS when it arrives.
"""
import numpy as np
import pandas as pd

# ICAO standard atmosphere layers: base altitude (m), base temperature (K),
# lapse rate (K/m), base pressure (Pa).
_LAYERS = [
    (0.0, 288.15, -0.0065, 101325.0),
    (11000.0, 216.65, 0.0, 22632.1),
    (20000.0, 216.65, 0.001, 5474.89),
    (32000.0, 228.65, 0.0028, 868.019),
    (47000.0, 270.65, 0.0, 110.906),
]
_G = 9.80665
_R = 287.052874


def altitude_m(pressure_mbar):
    """ISA altitude for a pressure in mbar. Vectorised; NaN outside the model."""
    p = np.asarray(pressure_mbar, dtype=float) * 100.0  # -> Pa
    out = np.full(p.shape, np.nan)

    for i, (h0, t0, lapse, p0) in enumerate(_LAYERS):
        p_top = _LAYERS[i + 1][3] if i + 1 < len(_LAYERS) else 0.0
        band = (p <= p0) & (p > p_top)
        if not band.any():
            continue
        pb = p[band]
        if lapse == 0.0:
            out[band] = h0 - (_R * t0 / _G) * np.log(pb / p0)
        else:
            out[band] = h0 + (t0 / lapse) * ((pb / p0) ** (-lapse * _R / _G) - 1.0)
    return out


def pressure_profile(flight_df, smooth_s=30):
    """Pressure, altitude and vertical rate on a regular one-second grid.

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
    df["altitude_m"] = altitude_m(df["pressure_smooth"].to_numpy())
    # Vertical rate over a minute: a balloon does not change speed faster
    # than that, and a shorter window just amplifies sensor noise.
    df["vertical_rate_ms"] = df["altitude_m"].diff(60) / 60.0
    df["dpdt_mbar_min"] = df["pressure_smooth"].diff(60)
    return df.reset_index().rename(columns={"index": "t_utc"})


def segment(profile_df, ascent_ms=1.0, descent_ms=-1.0, float_band_ms=0.5,
            ceiling_band_m=1000.0, min_segment_s=120):
    """Label each second ASCENT / FLOAT / DESCENT / GROUND.

    Thresholds are in metres per second of vertical rate, except
    ceiling_band_m, which is how far below the highest altitude reached still
    counts as being at the ceiling.

    That last one matters. A balloon does not stop climbing abruptly - it
    tapers, and for twenty minutes near the top the rate sits between the
    float band and the ascent threshold, belonging to neither. A first version
    of this left that stretch labelled ASCENT and put the start of float
    twenty minutes late, which is visible in the pressure plot as a plateau
    that the shading disagrees with. Being within a kilometre of the ceiling
    and not climbing hard is float, whatever the rate is doing.

    Short excursions are absorbed into their neighbours so that one noisy
    minute does not split the float into three.
    """
    if profile_df.empty:
        return profile_df

    df = profile_df.copy()
    rate = df["vertical_rate_ms"]
    alt = df["altitude_m"]
    ceiling = alt.max()

    label = pd.Series("UNKNOWN", index=df.index, dtype=object)
    label[(rate.abs() <= float_band_ms) & (alt < 2000)] = "GROUND"
    label[rate >= ascent_ms] = "ASCENT"
    label[rate <= descent_ms] = "DESCENT"
    label[(rate.abs() <= float_band_ms) & (alt >= 2000)] = "FLOAT"
    # At the ceiling and not climbing or falling hard: float.
    at_ceiling = (alt >= ceiling - ceiling_band_m) & (rate.abs() < ascent_ms)
    label[at_ceiling] = "FLOAT"
    label = label.ffill().bfill()

    # Absorb runs shorter than min_segment_s into whatever preceded them.
    group = (label != label.shift()).cumsum()
    sizes = label.groupby(group).transform("size")
    label = label.where(sizes >= min_segment_s).ffill().bfill()

    df["segment"] = label
    return df


def summary(profile_df):
    """The numbers a write-up needs, as a dict."""
    if profile_df.empty or "segment" not in profile_df:
        return {}

    df = profile_df
    out = {
        "ground_pressure_mbar": round(float(df["pressure_smooth"].max()), 1),
        "min_pressure_mbar": round(float(df["pressure_smooth"].min()), 1),
        "max_altitude_km": round(float(df["altitude_m"].max()) / 1000.0, 2),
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
        out[f"{seg.lower()}_mean_rate_ms"] = round(
            float(part["vertical_rate_ms"].mean()), 2)
        out[f"{seg.lower()}_alt_range_km"] = [
            round(float(part["altitude_m"].min()) / 1000.0, 2),
            round(float(part["altitude_m"].max()) / 1000.0, 2),
        ]

    floatp = df[df["segment"] == "FLOAT"]
    if not floatp.empty:
        out["float_altitude_km"] = round(float(floatp["altitude_m"].median()) / 1000.0, 2)
        out["float_pressure_mbar"] = round(float(floatp["pressure_smooth"].median()), 2)
    return out
