"""Thermals: a descriptive pass only.

Deliberately not modelling heat loss yet. Doing that properly needs the
heater duty history, the ambient reference, which zones had working sensors
when, and altitude - and it is the analysis most likely to produce a
confident wrong answer if any of those are misread. This module establishes
what the data actually contains first.
"""
from helia import flight, plots

NAME = "Thermals"

ZONE_LABELS = {0: "flask 1", 1: "flask 2", 2: "flask 3",
               3: "flask 4", 4: "flask 5", 5: "flask 6", 6: "ambient"}


def analyse(ctx):
    df, profile, gaps = ctx["flight"], ctx["profile"], ctx["gaps"]
    out = {}

    summ = flight.wide(df, "THERM_SUMMARY", source="THERMAL")
    out["summary_frames"] = int(len(summ))
    if not summ.empty:
        for col in ("flask_mean_c", "ambient_c"):
            if col not in summ:
                continue
            s = summ[col].dropna()
            out[f"{col}_valid_fraction"] = round(float(len(s) / len(summ)), 3)
            if not s.empty:
                out[f"{col}_min"] = round(float(s.min()), 1)
                out[f"{col}_max"] = round(float(s.max()), 1)
                out[f"{col}_mean"] = round(float(s.mean()), 1)
        for col in ("sensor_faults", "overtemp", "overrides"):
            if col in summ:
                masks = summ[col].dropna().astype(int)
                out[f"{col}_masks_seen"] = sorted({f"0x{m:02X}" for m in masks})[:10]
                out[f"{col}_frames_nonzero"] = int((masks > 0).sum())

    # Per zone, from the round-robin ZONE message.
    zones = flight.wide(df, "ZONE", source="THERMAL")
    per_zone = {}
    if not zones.empty and "zone" in zones:
        for zone_id, part in zones.groupby(zones["zone"].astype("Int64")):
            if zone_id is None or zone_id != zone_id:
                continue
            temps = part["temp_c"].dropna() if "temp_c" in part else part.iloc[:0]
            entry = {"frames": int(len(part)),
                     "valid_fraction": round(float(len(temps) / len(part)), 3)}
            if not temps.empty:
                entry.update({"min_c": round(float(temps.min()), 1),
                              "max_c": round(float(temps.max()), 1),
                              "mean_c": round(float(temps.mean()), 1)})
            if "setpoint_c" in part:
                sp = part["setpoint_c"].dropna()
                if not sp.empty:
                    entry["setpoint_c"] = round(float(sp.median()), 1)
            per_zone[ZONE_LABELS.get(int(zone_id), f"zone {int(zone_id)}")] = entry
    out["zones"] = per_zone

    heaters = flight.wide(df, "HEATERS", source="THERMAL")
    out["heater_frames"] = int(len(heaters))
    duty_cols = [c for c in heaters.columns if c.endswith("_pct")]
    for col in duty_cols:
        s = heaters[col].dropna()
        if s.empty:
            continue
        out[f"{col}_max"] = round(float(s.max()), 1)
        out[f"{col}_on_fraction"] = round(float((s > 0).mean()), 3)

    amb = flight.wide(df, "AMBIENT", source="THERMAL")
    out["ambient_frames"] = int(len(amb))
    if not amb.empty and "temp_c" in amb:
        s = amb["temp_c"].dropna()
        out["ambient_decision_valid_fraction"] = round(float(len(s) / len(amb)), 3)
        if not s.empty:
            out["ambient_decision_min_c"] = round(float(s.min()), 1)
            out["ambient_decision_max_c"] = round(float(s.max()), 1)

    _figures(zones, heaters, summ, profile, gaps)
    return out


def _figures(zones, heaters, summ, profile, gaps):
    if not zones.empty and "zone" in zones and "temp_c" in zones:
        fig, ax = plots.figure("Thermal zone temperatures", "degC")
        plots.shade_segments(ax, profile)
        plots.mark_gaps(ax, gaps)
        for zone_id, part in zones.groupby(zones["zone"].astype("Int64")):
            if zone_id is None or zone_id != zone_id:
                continue
            s = part.dropna(subset=["temp_c"])
            if s.empty:
                continue
            ax.plot(s["t_utc"], s["temp_c"], linewidth=0.7,
                    label=ZONE_LABELS.get(int(zone_id), str(zone_id)))
        ax.legend(fontsize=7, ncol=4, frameon=False)
        plots.time_axis(ax)
        plots.save(fig, "thermal_zones")

    duty_cols = [c for c in heaters.columns if c.endswith("_pct")] if not heaters.empty else []
    if duty_cols:
        fig, ax = plots.figure("Heater duty cycle", "%")
        plots.shade_segments(ax, profile)
        plots.mark_gaps(ax, gaps)
        for col in duty_cols:
            ax.plot(heaters["t_utc"], heaters[col], linewidth=0.6,
                    label=col.replace("_pct", ""))
        ax.legend(fontsize=7, ncol=4, frameon=False)
        plots.time_axis(ax)
        plots.save(fig, "thermal_heaters")
