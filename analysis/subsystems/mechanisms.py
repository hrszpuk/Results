"""Mechanisms: the iris shutter, this board's thermistors, and its heaters.

The iris has no position feedback, so "did it open" cannot be answered from
this subsystem alone - the commanded state is recorded here and the
photodiodes are the only independent evidence. This module therefore reports
what was commanded and when, and leaves the verdict to the iris analysis.
"""
import pandas as pd

from helia import flight, plots

NAME = "Mechanisms"

IRIS_COMMANDS = ("CMD_IRIS_OPEN", "CMD_IRIS_CLOSE", "CMD_RUN_CYCLE",
                 "CMD_IRIS_STEP", "CMD_STOP")


def analyse(ctx):
    df, profile, gaps = ctx["flight"], ctx["profile"], ctx["gaps"]
    out = {}

    iris = flight.wide(df, "IRIS", source="MECHANISMS")
    out["iris_frames"] = int(len(iris))
    if not iris.empty:
        for col in ("state", "position_steps", "cycles", "faults"):
            if col not in iris:
                continue
            s = iris[col].dropna()
            if s.empty:
                continue
            out[f"iris_{col}_values"] = sorted({int(v) for v in s})[:12]
            out[f"iris_{col}_last"] = int(s.iloc[-1])
        if "cycles" in iris:
            out["iris_cycles_completed"] = int(iris["cycles"].dropna().max() or 0)
        if "faults" in iris:
            out["iris_frames_with_faults"] = int((iris["faults"].fillna(0) > 0).sum())
        if "position_steps" in iris:
            s = iris["position_steps"].dropna()
            out["iris_position_known_fraction"] = round(float((s >= 0).mean()), 3)

    # What ground actually asked the iris to do, and when.
    cmds = df[(df["source"] == "MECHANISMS") & (df["msg"].isin(IRIS_COMMANDS))]
    seen = cmds[["t_utc", "msg"]].drop_duplicates()
    out["iris_commands"] = int(len(seen))
    out["iris_command_log"] = [
        f"{t.tz_convert('Etc/GMT-2'):%H:%M:%S} {m}"
        for t, m in zip(seen["t_utc"], seen["msg"])
    ][:40]

    temps = flight.wide(df, "MECH_TEMPS", source="MECHANISMS")
    out["mech_temps_frames"] = int(len(temps))
    if not temps.empty:
        for col in ("flask4_c", "flask5_c", "flask6_c", "board_c"):
            if col not in temps:
                continue
            s = temps[col].dropna()
            out[f"{col}_valid_fraction"] = round(float(len(s) / len(temps)), 3)
            if not s.empty:
                out[f"{col}_min"] = round(float(s.min()), 1)
                out[f"{col}_max"] = round(float(s.max()), 1)

        fig, ax = plots.figure(
            "Mechanisms board thermistors (flasks 4-6 and board)", "degC")
        plots.shade_segments(ax, profile)
        plots.mark_gaps(ax, gaps)
        for col, label in (("flask4_c", "flask 4"), ("flask5_c", "flask 5"),
                           ("flask6_c", "flask 6"), ("board_c", "board")):
            if col in temps and temps[col].notna().any():
                ax.plot(temps["t_utc"], temps[col], linewidth=0.8, label=label)
        ax.legend(fontsize=8, ncol=4, frameon=False)
        plots.time_axis(ax)
        plots.save(fig, "mechanisms_temps")

    heaters = flight.wide(df, "MECH_HEATERS", source="MECHANISMS")
    out["mech_heaters_frames"] = int(len(heaters))
    if not heaters.empty and "duty_pct" in heaters:
        s = heaters["duty_pct"].dropna()
        out["mech_heater_duty_max"] = round(float(s.max()), 1) if not s.empty else None
        out["mech_heater_ever_on"] = bool((s > 0).any())

    iris_vs_light(ctx)
    return out


def iris_vs_light(ctx):
    """Iris commands and motion against what the light sensors saw.

    The iris has no position feedback, so the UV sensors' illuminance and the
    photodiode mean are the only independent check on whether it moved. Zoomed
    to the window in which the iris was driven, so a step change would show.
    """
    import matplotlib.pyplot as plt

    df, gaps = ctx["flight"], ctx["gaps"]
    cmds = df[(df["source"] == "MECHANISMS") & (df["msg"].isin(IRIS_COMMANDS))]
    seen = cmds[["t_utc", "msg"]].drop_duplicates()
    if seen.empty:
        return
    t0 = seen["t_utc"].min() - pd.Timedelta(minutes=3)
    t1 = seen["t_utc"].max() + pd.Timedelta(minutes=3)

    def window(frame):
        return frame[(frame["t_utc"] >= t0) & (frame["t_utc"] <= t1)]

    iris = window(flight.wide(df, "IRIS", source="MECHANISMS"))
    uv = {i: window(flight.wide(df, f"UV{i}", source="PHOTONICS")) for i in (0, 1)}
    summ = window(flight.wide(df, "PHOT_SUMMARY", source="PHOTONICS"))

    fig, axes = plt.subplots(3, 1, figsize=(11, 6.4), sharex=True,
                             gridspec_kw={"height_ratios": [2, 1.4, 1]})
    ax_uv, ax_pd, ax_st = axes
    ax_uv.set_title("Iris commands against the light sensors (float)", loc="left",
                    fontsize=11, fontweight="bold")
    for i, colour in ((0, "#2a7f62"), (1, "#7cb518")):
        if not uv[i].empty and "lux" in uv[i]:
            ax_uv.plot(uv[i]["t_utc"], uv[i]["lux"], linewidth=0.8, color=colour,
                       label=f"UV sensor {i + 1}")
    ax_uv.set_ylabel("illuminance (lux)", fontsize=9)
    ax_uv.legend(fontsize=8, frameon=False, loc="upper right")
    if not summ.empty and "mean_mv" in summ:
        ax_pd.plot(summ["t_utc"], summ["mean_mv"], linewidth=0.7,
                   color=plots.NODE_COLOURS["PHOTONICS"])
    ax_pd.set_ylabel("photodiode\nmean (mV)", fontsize=9)

    states = {0: "IDLE", 1: "OPENING", 2: "CLOSING", 3: "DWELL"}
    if not iris.empty and "state" in iris:
        ax_st.step(iris["t_utc"], iris["state"], where="post", linewidth=0.9,
                   color=plots.NODE_COLOURS["MECHANISMS"])
    ax_st.set_yticks(list(states))
    ax_st.set_yticklabels(list(states.values()), fontsize=7)
    ax_st.set_ylabel("iris state", fontsize=9)

    colours = {"CMD_IRIS_OPEN": "#1f77b4", "CMD_IRIS_CLOSE": "#d62728",
               "CMD_RUN_CYCLE": "#9467bd"}
    for name, colour in colours.items():
        ts = seen.loc[seen["msg"] == name, "t_utc"]
        for k, t in enumerate(ts):
            for ax in axes:
                ax.axvline(t, color=colour, linewidth=0.6, alpha=0.6,
                           label=name.replace("CMD_", "").replace("_", " ").lower()
                           if (ax is ax_st and k == 0) else None)
    ax_st.legend(fontsize=7, frameon=False, ncol=3, loc="upper right")
    for ax in axes:
        plots.mark_gaps(ax, gaps)
        ax.grid(True, alpha=0.25, linewidth=0.5)
        ax.tick_params(labelsize=8)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
    ax_st.set_xlim(t0, t1)
    plots.time_axis(ax_st)
    plots.save(fig, "mechanisms_iris_light")
