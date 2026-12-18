"""Tying on-board milliseconds to real time.

There is no RTC on the flight computer, so every on-board timestamp is
milliseconds since that boot. The ground station's CSVs carry wall-clock
times, and Master downlinked a subset of the same frames, so the two can be
matched and a conversion fitted per run.

MASTER/FLIGHT is the message used for it: it carries (phase, phase_time_s),
and phase_time_s ticks once a second from the moment the phase was entered.
Within one boot that pair is effectively a serial number.

The matching has to earn its answer. The same pair - "TESTING for 100 s" -
occurs in every boot of the day, so most pairs are ambiguous, and a first
version of this that voted on all of them cheerfully assigned a dozen short
bench runs the same start time by matching them against the long TESTING
stretch at the end of the flight. Only pairs that occur EXACTLY ONCE in the
telemetry are allowed to vote.

Three gates then decide whether the fit is believed at all: enough unique
matches, a small residual, and a plausible drift. A short run that was never
distinguishable gets no anchor rather than a confident wrong one - and
bracket_runs() picks those up afterwards from the reboot sequence instead.
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import catalog, config


@dataclass
class Anchor:
    run_name: str
    t0_utc: datetime        # wall-clock time of t_ms == 0
    drift_ppm: float        # on-board clock error against the ground laptop
    matches: int            # unique pairings that agreed
    residual_ms: float      # RMS of the agreeing pairings
    source_csv: str
    method: str = "matched"  # or "bracketed": derived from the reboot sequence

    def to_utc(self, t_ms):
        return self.t0_utc + timedelta(milliseconds=t_ms * (1.0 + self.drift_ppm / 1e6))

    def to_local(self, t_ms):
        """Swedish local time, which is what the campaign log is in.

        Carries a real +02:00 offset rather than shifted-but-still-labelled-UTC,
        because a local time stamped +00:00 is a wrong timestamp, not a
        cosmetic problem.
        """
        local = timezone(timedelta(hours=config.LOCAL_UTC_OFFSET_HOURS))
        return self.to_utc(t_ms).astimezone(local)


def read_flight_frames(csv_path, source="MASTER", type_hex="0x21"):
    """[(utc_datetime, fields)] for one message type in a telemetry CSV.

    The CSV's own timestamps are naive local time on the ground laptop; they
    are shifted to UTC here, once, so nothing downstream has to remember to.
    """
    shift = timedelta(hours=config.GROUND_CLOCK_TO_UTC_HOURS)
    msg_type = int(type_hex, 16)
    out = []
    with open(csv_path, newline="") as fh:
        for row in csv.DictReader(fh):
            if row["source"] != source or row["type_hex"] != type_hex:
                continue
            try:
                stamp = datetime.fromisoformat(row["timestamp"])
            except ValueError:
                continue
            data = bytes.fromhex(row["raw_hex"])
            _, fields = catalog.decode(source, msg_type, data, int(row["dlc"]))
            out.append(((stamp + shift).replace(tzinfo=timezone.utc), fields))
    return out


def _key(fields):
    if "phase" not in fields or "phase_time_s" not in fields:
        return None
    return (fields["phase"], fields["phase_time_s"])


# A fit has to clear all three of these to be believed. The numbers come from
# the data: the runs that match unambiguously land near 0 ppm with residuals
# of a few milliseconds, while the coincidental matches sat at hundreds of
# milliseconds and hundreds of ppm.
MAX_RESIDUAL_MS = 250.0
MAX_DRIFT_PPM = 100.0


def fit_run(run, run_records, telemetry, min_matches=20, agree_s=2.0,
            max_residual_ms=MAX_RESIDUAL_MS, max_drift_ppm=MAX_DRIFT_PPM):
    """Fit one run's clock against a telemetry CSV's.

    `run_records` is the run's records in order; `telemetry` is the output of
    read_flight_frames(). Returns an Anchor, or None if the fit cannot be
    trusted - which is the honest answer for a run that was never downlinked,
    or one whose frames are indistinguishable from another boot's.
    """
    counts = {}
    for _, fields in telemetry:
        k = _key(fields)
        if k is not None:
            counts[k] = counts.get(k, 0) + 1

    # Only unambiguous pairs may vote. This is the whole trick.
    index = {}
    for stamp, fields in telemetry:
        k = _key(fields)
        if k is not None and counts[k] == 1:
            index[k] = [stamp]

    span_start = min((s for s, _ in telemetry), default=None)
    span_end = max((s for s, _ in telemetry), default=None)

    onboard = []
    for r in run_records:
        if r.kind != config.REC_KIND_FRAME:
            continue
        source = catalog.ns_name(r.can_id)
        _, _, mtype = catalog.split_id(r.can_id)
        if source != "MASTER" or mtype != 0x21:
            continue
        _, fields = catalog.decode(source, mtype, r.data, r.dlc)
        k = _key(fields)
        if k is not None:
            onboard.append((r.t_ms, k))

    if not onboard or not index:
        return None

    # Vote on the offset. A pairing that is right gives the same offset as
    # every other right pairing; a pairing that is wrong gives a different
    # one, because phase_time_s advances at the same rate as the wall clock.
    votes = {}
    for t_ms, k in onboard:
        for stamp in index.get(k, ()):
            offset = stamp.timestamp() - t_ms / 1000.0
            votes[round(offset)] = votes.get(round(offset), 0) + 1
    if not votes:
        return None

    best = max(votes, key=votes.get)

    # Refine on the pairings that agree with the winning offset.
    xs, ys = [], []
    for t_ms, k in onboard:
        for stamp in index.get(k, ()):
            offset = stamp.timestamp() - t_ms / 1000.0
            if abs(offset - best) <= agree_s:
                xs.append(t_ms / 1000.0)
                ys.append(stamp.timestamp())
    if len(xs) < min_matches:
        return None

    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = 1.0 if sxx == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    resid = (sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys)) / n) ** 0.5

    drift_ppm = (slope - 1.0) * 1e6
    if resid * 1000.0 > max_residual_ms or abs(drift_ppm) > max_drift_ppm:
        return None

    t0 = datetime.fromtimestamp(intercept, tz=timezone.utc)

    # The run has to actually fall inside the window this CSV covers,
    # otherwise we have matched a run from another day.
    if span_start is not None:
        run_start = t0 + timedelta(milliseconds=run.t_first_ms)
        run_end = t0 + timedelta(milliseconds=run.t_last_ms)
        margin = timedelta(minutes=5)
        if run_start < span_start - margin or run_end > span_end + margin:
            return None

    return Anchor(
        run_name=run.name,
        t0_utc=t0,
        drift_ppm=drift_ppm,
        matches=n,
        residual_ms=resid * 1000.0,
        source_csv="",
        method="matched",
    )


def anchor_runs(runs, cache, csv_paths):
    """Anchor every run it can, against whichever CSV fits best.

    Returns {run_name: Anchor}. A run that no CSV can place is simply absent;
    bracket_runs() is the fallback for those.
    """
    loaded = {p: read_flight_frames(p) for p in csv_paths}
    found = {}
    for run in runs:
        recs = [r for f in run.files for r in cache[f]]
        best = None
        for path, telemetry in loaded.items():
            fit = fit_run(run, recs, telemetry)
            if fit is None:
                continue
            fit.source_csv = path.name
            if best is None or fit.residual_ms < best.residual_ms:
                best = fit
        if best is not None:
            found[run.name] = best
    return found


def bracket_runs(runs, anchors, phase_resets, max_gap_s=600):
    """Place unanchored runs from the reboot sequence.

    Ground set the flight phase to TESTING after every power cycle, so each
    of those commands marks a boot. A run with no fit of its own is assigned
    the first reset command that falls after the previously placed run ends,
    as long as the two are close enough to be the same event.

    These anchors are marked "bracketed": good to a few seconds, and derived
    rather than measured, so a reader can discount them.
    """
    resets = sorted(phase_resets)
    placed = dict(anchors)
    last_end = None

    for run in runs:
        existing = placed.get(run.name)
        if existing is not None:
            last_end = existing.to_utc(run.t_last_ms)
            continue
        if last_end is None:
            continue
        candidates = [t for t in resets if t >= last_end - timedelta(seconds=5)]
        if not candidates:
            continue
        boot = candidates[0]
        if (boot - last_end).total_seconds() > max_gap_s:
            continue
        placed[run.name] = Anchor(
            run_name=run.name,
            t0_utc=boot - timedelta(milliseconds=run.t_first_ms),
            drift_ppm=0.0,
            matches=0,
            residual_ms=float("nan"),
            source_csv="(bracketed)",
            method="bracketed",
        )
        last_end = placed[run.name].to_utc(run.t_last_ms)
    return placed


def phase_reset_times(csv_path):
    """When ground commanded the flight phase back to TESTING - i.e. boots."""
    out = []
    shift = timedelta(hours=config.GROUND_CLOCK_TO_UTC_HOURS)
    with open(csv_path, newline="") as fh:
        for row in csv.DictReader(fh):
            if row["source"] != "BROADCAST" or row["type_hex"] != "0x0D":
                continue
            data = bytes.fromhex(row["raw_hex"])
            if len(data) >= 2 and data[1] == 0:
                try:
                    stamp = datetime.fromisoformat(row["timestamp"])
                except ValueError:
                    continue
                out.append((stamp + shift).replace(tzinfo=timezone.utc))
    return out
