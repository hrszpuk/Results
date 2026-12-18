"""Power: bus current, shunt voltage and board temperature."""
from helia import flight, plots

NAME = "Power (EPS)"


def analyse(ctx):
    df, profile, gaps = ctx["flight"], ctx["profile"], ctx["gaps"]
    eps = flight.wide(df, "EPS_STATUS", source="EPS")
    if eps.empty:
        return {"reporting": False}

    out = {"reporting": True, "samples": int(len(eps))}
    for col, label in (("current_ma", "current_ma"),
                       ("shunt_mv", "shunt_mv"),
                       ("temp_c", "board_temp_c")):
        if col not in eps:
            continue
        s = eps[col].dropna()
        if s.empty:
            out[f"{label}_valid"] = 0
            continue
        out[f"{label}_valid"] = int(len(s))
        out[f"{label}_min"] = round(float(s.min()), 2)
        out[f"{label}_max"] = round(float(s.max()), 2)
        out[f"{label}_mean"] = round(float(s.mean()), 2)

    # The point of a power subsystem on a balloon: did anything brown out?
    if "current_ma" in eps:
        cur = eps["current_ma"].dropna()
        out["current_zero_fraction"] = round(float((cur <= 0).mean()), 3)

    fig, ax = plots.figure("EPS bus current", "mA")
    plots.shade_segments(ax, profile)
    plots.mark_gaps(ax, gaps)
    if "current_ma" in eps:
        ax.plot(eps["t_utc"], eps["current_ma"], linewidth=0.7,
                color=plots.NODE_COLOURS["EPS"])
    plots.time_axis(ax)
    plots.save(fig, "eps_current")

    if "temp_c" in eps and eps["temp_c"].notna().any():
        fig, ax = plots.figure("EPS board temperature", "degC")
        plots.shade_segments(ax, profile)
        plots.mark_gaps(ax, gaps)
        ax.plot(eps["t_utc"], eps["temp_c"], linewidth=0.8,
                color=plots.NODE_COLOURS["EPS"])
        plots.time_axis(ax)
        plots.save(fig, "eps_temperature")

    return out
