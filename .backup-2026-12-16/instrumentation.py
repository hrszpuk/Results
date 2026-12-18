"""Instrumentation: pressure, humidity, gas, acceleration, sensor presence.

Pressure gets the most attention because it is doing double duty - it is both
a science measurement and, since the vessel tracked ambient, the only altitude
reference available until EuroLaunch's GPS arrives.
"""
from helia import flight, plots, profile as profile_mod

NAME = "Instrumentation"


def analyse(ctx):
    df, profile, gaps = ctx["flight"], ctx["profile"], ctx["gaps"]
    out = {}

    press = flight.series(df, "PRESSURE", "pressure_mbar")
    out["pressure_samples"] = int(len(press))
    if not press.empty:
        out["pressure_ground_mbar"] = round(float(press["value"].max()), 1)
        out["pressure_min_mbar"] = round(float(press["value"].min()), 1)
        out.update({k: v for k, v in profile_mod.summary(profile).items()})

        fig, ax = plots.figure(
            "Vessel pressure and derived altitude", "pressure (mbar)")
        plots.shade_segments(ax, profile)
        plots.mark_gaps(ax, gaps)
        ax.plot(press["t_utc"], press["value"], linewidth=0.8,
                color=plots.NODE_COLOURS["INSTRUMENTATION"], label="vessel pressure")
        ax.set_yscale("log")
        if not profile.empty:
            alt = ax.twinx()
            alt.plot(profile["t_utc"], profile["altitude_m"] / 1000.0,
                     linewidth=0.9, color="#888888", linestyle="--",
                     label="ISA altitude")
            alt.set_ylabel("ISA altitude (km)", fontsize=9)
            alt.tick_params(labelsize=8)
            alt.spines["top"].set_visible(False)
        ax.legend(fontsize=8, loc="upper right", frameon=False)
        plots.time_axis(ax)
        plots.save(fig, "instrumentation_pressure")

    # Everything else on the board, reported plainly: how many samples, how
    # many of them were real, and the range.
    for msg, fields in (("HUMIDITY", ("temp_c", "rh_pct")),
                        ("GAS", ("co2_ppm", "temp_c", "rh_pct")),
                        ("ACCEL", ("ax_mmss", "ay_mmss", "az_mmss")),
                        ("SENSORS", ("present", "board_temp_c")),
                        ("ADC", ("ch0_mv", "ch1_mv", "ch2_mv", "ch3_mv"))):
        wide = flight.wide(df, msg, source="INSTRUMENTATION")
        key = msg.lower()
        out[f"{key}_frames"] = int(len(wide))
        if wide.empty:
            continue
        for field in fields:
            if field not in wide:
                continue
            s = wide[field].dropna()
            out[f"{key}_{field}_valid"] = int(len(s))
            if not s.empty:
                out[f"{key}_{field}_min"] = round(float(s.min()), 2)
                out[f"{key}_{field}_max"] = round(float(s.max()), 2)

    # The present mask says which sensors answered; it changing mid-flight is
    # a finding in itself.
    sensors = flight.wide(df, "SENSORS", source="INSTRUMENTATION")
    if not sensors.empty and "present" in sensors:
        masks = sensors["present"].dropna().astype(int)
        out["sensors_present_masks"] = sorted({f"0x{m:02X}" for m in masks})
        out["sensors_present_changes"] = int((masks.diff() != 0).sum() - 1)

    return out
