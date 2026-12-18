"""Photonics: photodiodes, UV sensors, and the node's own availability.

Photonics is the one subsystem with a known liveness problem - it is why
power cycles were requested during the flight - so its availability is
analysed alongside its measurements rather than assumed.
"""
import pandas as pd

from helia import catalog, flight, plots

NAME = "Photonics"

FLASK_MSGS = [("FLASK0", 1), ("FLASK1", 2), ("FLASK2", 3),
              ("FLASK3", 4), ("FLASK4", 5), ("FLASK5", 6)]


def analyse(ctx):
    df, profile, gaps = ctx["flight"], ctx["profile"], ctx["gaps"]
    out = {}

    # ---- availability ----------------------------------------------------
    fl = flight.wide(df, "FLIGHT", source="MASTER")
    bit = next(b for b, n in catalog.NS_NAMES.items() if n == "PHOTONICS")
    if not fl.empty:
        alive = (fl["alive_mask"].astype(int) & (1 << bit)).astype(bool)
        out["alive_fraction"] = round(float(alive.mean()), 4)
        outages = _outages(fl["t_utc"], alive)
        out["outages"] = len(outages)
        out["outage_seconds_total"] = round(sum(o[2] for o in outages), 1)
        out["longest_outage_seconds"] = round(max((o[2] for o in outages), default=0.0), 1)
        out["outage_windows_local"] = [
            f"{a.tz_convert('Etc/GMT-2'):%H:%M:%S}-{b.tz_convert('Etc/GMT-2'):%H:%M:%S}"
            for a, b, s in outages if s >= 30
        ][:12]

    # ---- summary and faults ---------------------------------------------
    summ = flight.wide(df, "PHOT_SUMMARY", source="PHOTONICS")
    out["summary_frames"] = int(len(summ))
    if not summ.empty:
        for col in ("mean_mv", "active", "saturated", "faults", "present"):
            if col in summ:
                s = summ[col].dropna()
                if s.empty:
                    continue
                out[f"{col}_min"] = round(float(s.min()), 1)
                out[f"{col}_max"] = round(float(s.max()), 1)
                out[f"{col}_mean"] = round(float(s.mean()), 1)
        if "faults" in summ:
            out["frames_with_faults"] = int((summ["faults"].fillna(0) > 0).sum())

    # ---- UV --------------------------------------------------------------
    for msg, label in (("UV0", "uv1"), ("UV1", "uv2")):
        w = flight.wide(df, msg, source="PHOTONICS")
        out[f"{label}_frames"] = int(len(w))
        if w.empty:
            continue
        for field, name in (("lux", "lux"), ("uvi", "uvi")):
            if field not in w:
                continue
            s = w[field].dropna()
            if s.empty:
                continue
            out[f"{label}_{name}_min"] = round(float(s.min()), 3)
            out[f"{label}_{name}_max"] = round(float(s.max()), 3)

    # ---- flask photodiodes ----------------------------------------------
    per_flask = {}
    for msg, number in FLASK_MSGS:
        w = flight.wide(df, msg, source="PHOTONICS")
        if w.empty:
            continue
        stats = {}
        for pd_i in range(4):
            col = f"pd{pd_i}_mv"
            if col not in w:
                continue
            s = w[col].dropna()
            if s.empty:
                continue
            stats[f"pd{pd_i + 1}"] = {
                "min_mv": round(float(s.min()), 1),
                "max_mv": round(float(s.max()), 1),
                "mean_mv": round(float(s.mean()), 1),
                # A channel pinned near zero or near the rail all flight is
                # not measuring anything, however many frames it sent.
                "flat": bool(s.std() < 2.0),
            }
        per_flask[f"flask{number}"] = {"frames": int(len(w)), "channels": stats}
    out["flasks"] = per_flask

    _figures(df, profile, gaps, summ)
    return out


def _outages(times, alive):
    """[(start, end, seconds)] for each stretch where the node was not alive."""
    out = []
    start = None
    for t, ok in zip(times, alive):
        if not ok and start is None:
            start = t
        elif ok and start is not None:
            out.append((start, t, (t - start).total_seconds()))
            start = None
    if start is not None:
        out.append((start, times.iloc[-1], (times.iloc[-1] - start).total_seconds()))
    return out


def _figures(df, profile, gaps, summ):
    if not summ.empty and "mean_mv" in summ:
        fig, ax = plots.figure("Photonics mean photodiode level", "mV")
        plots.shade_segments(ax, profile)
        plots.mark_gaps(ax, gaps)
        ax.plot(summ["t_utc"], summ["mean_mv"], linewidth=0.7,
                color=plots.NODE_COLOURS["PHOTONICS"])
        plots.time_axis(ax)
        plots.save(fig, "photonics_mean")

    uv = flight.wide(df, "UV0", source="PHOTONICS")
    uv2 = flight.wide(df, "UV1", source="PHOTONICS")
    if not uv.empty or not uv2.empty:
        fig, ax = plots.figure("UV sensors: illuminance", "lux")
        plots.shade_segments(ax, profile)
        plots.mark_gaps(ax, gaps)
        for w, label, colour in ((uv, "UV 1", "#2a7f62"), (uv2, "UV 2", "#7cb518")):
            if not w.empty and "lux" in w:
                ax.plot(w["t_utc"], w["lux"], linewidth=0.7, label=label, color=colour)
        ax.set_yscale("symlog", linthresh=1)
        ax.legend(fontsize=8, frameon=False)
        plots.time_axis(ax)
        plots.save(fig, "photonics_uv")

    # One panel per flask, so a dead channel is obvious by eye.
    import matplotlib.pyplot as plt
    rows = []
    for msg, number in FLASK_MSGS:
        w = flight.wide(df, msg, source="PHOTONICS")
        if not w.empty:
            rows.append((number, w))
    if not rows:
        return
    fig, axes = plt.subplots(len(rows), 1, figsize=(11, 1.5 * len(rows)),
                             sharex=True)
    if len(rows) == 1:
        axes = [axes]
    for ax, (number, w) in zip(axes, rows):
        plots.shade_segments(ax, profile)
        for pd_i in range(4):
            col = f"pd{pd_i}_mv"
            if col in w:
                ax.plot(w["t_utc"], w[col], linewidth=0.6, label=f"pd{pd_i + 1}")
        ax.set_ylabel(f"flask {number}\n(mV)", fontsize=8)
        ax.grid(True, alpha=0.25, linewidth=0.5)
        ax.tick_params(labelsize=7)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
    axes[0].set_title("Flask photodiodes", loc="left", fontsize=11, fontweight="bold")
    axes[0].legend(fontsize=7, ncol=4, frameon=False, loc="upper right")
    plots.time_axis(axes[-1])
    plots.save(fig, "photonics_flasks")
