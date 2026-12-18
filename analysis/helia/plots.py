"""Shared figure style, so every plot in the report looks like the same report."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from . import config

NODE_COLOURS = {
    "EPS": "#c2571a", "INSTRUMENTATION": "#1f6f8b", "MECHANISMS": "#6a4c93",
    "PHOTONICS": "#2a7f62", "THERMAL": "#b3123c", "MASTER": "#444444",
}
SEGMENT_COLOURS = {"ASCENT": "#e8f1f5", "FLOAT": "#eaf3ec", "DESCENT": "#f6eef5"}


def figure(title, ylabel, height=3.4, width=11):
    fig, ax = plt.subplots(figsize=(width, height))
    ax.set_title(title, loc="left", fontsize=11, fontweight="bold")
    ax.set_ylabel(ylabel, fontsize=9)
    ax.grid(True, alpha=0.25, linewidth=0.6)
    ax.tick_params(labelsize=8)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    return fig, ax


def time_axis(ax):
    """Label the x axis in Swedish local time, which is what the campaign log uses."""
    ax.xaxis.set_major_formatter(
        mdates.DateFormatter("%H:%M", tz=f"Etc/GMT-{config.LOCAL_UTC_OFFSET_HOURS}"))
    ax.set_xlabel(f"local time (UTC+{config.LOCAL_UTC_OFFSET_HOURS})", fontsize=9)


def shade_segments(ax, profile_df):
    """Tint ascent / float / descent behind the data."""
    if profile_df is None or profile_df.empty or "segment" not in profile_df:
        return
    change = profile_df[profile_df["segment"] != profile_df["segment"].shift()]
    bounds = list(change.index) + [profile_df.index[-1]]
    for start, end in zip(bounds, bounds[1:]):
        seg = profile_df.loc[start, "segment"]
        if seg in SEGMENT_COLOURS:
            ax.axvspan(profile_df.loc[start, "t_utc"], profile_df.loc[end, "t_utc"],
                       color=SEGMENT_COLOURS[seg], zorder=0)


def mark_gaps(ax, gaps_df):
    """Hatch the power cycles, so a gap is never mistaken for flat data."""
    if gaps_df is None or gaps_df.empty:
        return
    for _, row in gaps_df.iterrows():
        ax.axvspan(row["gap_start"], row["gap_end"], color="#999999",
                   alpha=0.35, hatch="///", linewidth=0, zorder=1)


def save(fig, name):
    config.FIGURE_DIR.mkdir(parents=True, exist_ok=True)
    path = config.FIGURE_DIR / f"{name}.png"
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path
