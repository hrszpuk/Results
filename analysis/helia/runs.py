"""Grouping log files into runs - one run per Master boot.

Master picks its filename from the next free index at boot, so a new file
usually means a new power cycle. Usually, not always: it also rolls to a new
file every MAX_FILE_RECORDS, and that continuation is the same run. The two
cases are told apart by evidence rather than by filename arithmetic:

  * a boot record (kind 3) means Master mounted the card, so the file starts
    a run;
  * no boot record, and a first timestamp that carries straight on from the
    previous file's last, means the rollover - the clock did not restart, so
    the board did not either.

Getting this wrong matters. Treating a rollover as a new run halves a
two-hour flight into two unrelated hours, and treating a reboot as a
continuation glues two different time bases together.
"""
from dataclasses import dataclass, field as dc_field

from . import catalog, config, records


@dataclass
class Run:
    index: int
    files: list = dc_field(default_factory=list)
    records: int = 0
    frames: int = 0
    torn_bytes: int = 0
    boots: int = 0
    marks: int = 0
    t_first_ms: int = None
    t_last_ms: int = None
    ns_counts: dict = dc_field(default_factory=dict)
    msg_counts: dict = dc_field(default_factory=dict)
    phases: dict = dc_field(default_factory=dict)       # phase -> first t_ms
    alive_last: int = 0
    alive_ever: int = 0
    sent: int = 0
    received: int = 0

    @property
    def name(self):
        return f"run{self.index:02d}"

    @property
    def duration_s(self):
        if self.t_first_ms is None:
            return 0.0
        return (self.t_last_ms - self.t_first_ms) / 1000.0

    @property
    def nodes(self):
        return sorted(n for n in self.ns_counts if n in catalog.NODE_NAMESPACES)

    def __str__(self):
        files = "+".join(f.replace(".LOG", "") for f in self.files)
        return (f"{self.name} {files}: {self.records:,} recs, "
                f"{self.duration_s / 60:.0f} min, nodes={','.join(self.nodes) or '-'}")


def _fold(run, filename, recs, torn):
    run.files.append(filename)
    run.records += len(recs)
    run.torn_bytes += torn

    for r in recs:
        if run.t_first_ms is None:
            run.t_first_ms = r.t_ms
        run.t_last_ms = r.t_ms if run.t_last_ms is None else max(run.t_last_ms, r.t_ms)

        if r.kind == config.REC_KIND_BOOT:
            run.boots += 1
            continue
        if r.kind == config.REC_KIND_MARK:
            run.marks += 1
            continue

        run.frames += 1
        if r.sent:
            run.sent += 1
        else:
            run.received += 1

        source = catalog.ns_name(r.can_id)
        _, _, mtype = catalog.split_id(r.can_id)
        run.ns_counts[source] = run.ns_counts.get(source, 0) + 1
        name = catalog.message_name(source, mtype, r.dlc) or f"{source}_0x{mtype:02X}"
        run.msg_counts[name] = run.msg_counts.get(name, 0) + 1

        if source == "MASTER" and mtype == 0x21:
            _, f = catalog.decode(source, mtype, r.data, r.dlc)
            if "phase" in f:
                run.phases.setdefault(f["phase"], r.t_ms)
            if "alive_mask" in f:
                run.alive_last = f["alive_mask"]
                run.alive_ever |= f["alive_mask"]


def build_runs(paths, continuation_gap_ms=5000, cache=None):
    """Group an ordered list of log paths into runs.

    `paths` must be in filename order, which is boot order. `cache` is an
    optional dict that collects {filename: records} so a caller that needs the
    records again does not read 50 MB twice.
    """
    runs = []
    for path in paths:
        recs, torn = records.read_file(path)
        if cache is not None:
            cache[path.name] = recs

        if not recs:
            continue  # an empty file is a failed mount, not a run

        has_boot = any(r.kind == config.REC_KIND_BOOT for r in recs[:64])
        first_t = recs[0].t_ms
        prev = runs[-1] if runs else None

        continues = (
            prev is not None
            and not has_boot
            and prev.t_last_ms is not None
            and -1000 <= (first_t - prev.t_last_ms) <= continuation_gap_ms
        )
        if not continues:
            runs.append(Run(index=len(runs)))
        _fold(runs[-1], path.name, recs, torn)
    return runs


def flight_candidates(runs, min_minutes=20):
    """Runs long enough to be worth analysing, longest first.

    Deliberately not clever: the flight is identified by matching against the
    ground station's clock in anchor.py, not by guessing from the on-board
    data. This only narrows the field.
    """
    return sorted((r for r in runs if r.duration_s >= min_minutes * 60),
                  key=lambda r: r.duration_s, reverse=True)
