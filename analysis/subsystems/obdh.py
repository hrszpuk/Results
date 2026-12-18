"""OBDH/TTC: did the computer stay up, log, and keep the bus healthy?

This is the subsystem that has to be assessed first, because every other
subsystem's data is only as good as the thing that recorded it.
"""
from helia import catalog, flight, plots

NAME = "OBDH/TTC"


def analyse(ctx):
    df, profile = ctx["flight"], ctx["profile"]
    man = flight.manifest()
    runs = man[man["kind"] == "flight"]
    gaps = flight.gaps(df)

    out = {
        "flight_runs": len(runs),
        "power_cycles_in_data": max(0, len(runs) - 1),
        "logged_minutes": round(
            (df["t_utc"].iloc[-1] - df["t_utc"].iloc[0]).total_seconds() / 60.0, 1),
        "data_gaps": len(gaps),
        "data_gap_seconds_total": round(float(gaps["seconds"].sum()), 1) if len(gaps) else 0.0,
        "records_total": int(runs["records"].sum()),
        "torn_records": int(runs["torn_bytes"].sum()),
        "frames_sent_by_master": int(runs["sent"].sum()),
        "frames_received": int(runs["received"].sum()),
        "bracketed_runs": int((runs["anchor_method"] == "bracketed").sum()),
        "clock_drift_ppm": [x for x in runs["clock_drift_ppm"].tolist() if x == x],
    }

    # Who was alive, as a fraction of the flight.
    fl = flight.wide(df, "FLIGHT", source="MASTER")
    if not fl.empty:
        for bit, name in catalog.NS_NAMES.items():
            if name not in catalog.NODE_NAMESPACES:
                continue
            share = (fl["alive_mask"].astype(int) & (1 << bit)).astype(bool).mean()
            out[f"alive_fraction_{name.lower()}"] = round(float(share), 3)
        out["all_nodes_alive_fraction"] = round(
            float((fl["alive_mask"].astype(int) == 0xF8).mean()), 3)

    # Per-node uptime going backwards means that node rebooted.
    resets = {}
    for node in catalog.NODE_NAMESPACES:
        up = flight.series(df, "HEARTBEAT", "uptime_s", source=node)
        if up.empty:
            continue
        drops = (up["value"].diff() < -1).sum()
        resets[node] = int(drops)
        out[f"heartbeats_{node.lower()}"] = int(len(up))
    out["node_reboots"] = resets

    # CAN health, as the nodes reported it.
    health = flight.wide(df, "HEALTH")
    if not health.empty:
        for col in ("can_tx_err", "can_rx_err", "recoveries", "rx_missed"):
            if col in health:
                out[f"max_{col}"] = int(health[col].max())
        if "min_heap_kb" in health:
            out["min_heap_kb"] = int(health["min_heap_kb"].min())

    # Downlink drops, which is the E-link outage seen from on board.
    status = flight.wide(df, "MASTER_STATUS", source="MASTER")
    if not status.empty and "dl_drops" in status:
        out["max_downlink_drops"] = int(status["dl_drops"].max())

    _figure_alive(df, profile, gaps)
    return out


def _figure_alive(df, profile, gaps):
    fl = flight.wide(df, "FLIGHT", source="MASTER")
    if fl.empty:
        return
    fig, ax = plots.figure("Subsystem liveness through the flight", "node")
    plots.shade_segments(ax, profile)
    plots.mark_gaps(ax, gaps)
    nodes = [n for n in catalog.NODE_NAMESPACES]
    for i, node in enumerate(nodes):
        bit = next(b for b, nm in catalog.NS_NAMES.items() if nm == node)
        alive = (fl["alive_mask"].astype(int) & (1 << bit)).astype(bool)
        ax.fill_between(fl["t_utc"], i - 0.38, i + 0.38, where=alive,
                        color=plots.NODE_COLOURS[node], linewidth=0, step="post")
    ax.set_yticks(range(len(nodes)))
    ax.set_yticklabels([n.title() for n in nodes], fontsize=8)
    ax.set_ylim(-0.6, len(nodes) - 0.4)
    plots.time_axis(ax)
    plots.save(fig, "obdh_liveness")
