#!/usr/bin/env python3
"""A CSV pack per team, from the preprocessed on-board data and the ground telemetry.

    python3 analysis/preprocessor.py          # once, if the Parquet is missing
    python3 analysis/export_subsystems.py     # writes data/Subsystem Data/

Writes, for the flight (14 Oct) and the post-flight ground test (17 Oct):

    data/Subsystem Data/<flight|ground_test>/
        power_eps.csv            EPS bus current, shunt voltage, board temperature
        instrumentation.csv      vessel pressure, humidity, CO2, sensor presence
        thermal.csv              every heater zone: temperature, target, heater duty, faults
        mechanisms_iris.csv      iris state machine, board thermistors, ambient heater gates
        photonics.csv            24 flask photodiodes, two UV sensors, node summary
        biology_flasks.csv       per flask: temperature, heater, photodiodes + vessel environment
        obdh_ttc.csv             Master status, flight phase, node liveness, heartbeats, health
        commands.csv             every command: when it went out, ACK, effect, what ground saw
        events.csv               every EVENT frame a node raised, decoded
        parameters.csv           every parameter read back from a node
        data_gaps.csv            on-board logging gaps and downlink (E-link) outages
    data/Subsystem Data/DATA_DICTIONARY.csv   every column of every file, with units

Time-series files are on a one-second grid: a row per second in which at least
one of that file's quantities was received, each cell the last valid reading in
that second, and blank where there was none. Nothing is interpolated or carried
forward, so a blank cell always means "no reading", never "same as before".
Full-rate data stays in the Parquet files.

Like main.py, this computes and tabulates; it does not draw conclusions.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd

from helia import catalog, config, flight, profile as profile_mod, records

OUT_ROOT = config.REPO / "data" / "Subsystem Data"
LOCAL_TZ = f"Etc/GMT-{config.LOCAL_UTC_OFFSET_HOURS}"

# ---- names the protocol gives to numbers ----------------------------------
# Mirrors GroundSupportSoftware/gss/legacy/protocol (constants.py, nodes.py,
# params.py), which mirrors the flight software headers.

FSM_STATES = {0: "INIT", 1: "SAFE", 2: "ACTIVE", 3: "SLEEP"}
ACK_RESULTS = {0: "OK", 1: "REJECTED", 2: "FAILED", 3: "BUSY"}
NACK_REASONS = {0: "", 1: "UNKNOWN_CMD", 2: "BAD_LENGTH", 3: "BAD_ARG",
                4: "WRONG_STATE", 5: "NOT_PERMITTED", 6: "HARDWARE"}
SEVERITIES = {0: "DEBUG", 1: "INFO", 2: "WARN", 3: "ERROR", 4: "FATAL"}
IRIS_STATES = {0: "IDLE", 1: "OPENING", 2: "CLOSING", 3: "DWELL"}
MECH_HEAT_STATES = {0: "FOLLOWING THERMALS", 1: "NO DECISION - OFF", 2: "HELD OFF (ABORT)"}
RESET_REASONS = {
    0: "unknown", 1: "power-on", 2: "external pin", 3: "software reset", 4: "PANIC (crash)",
    5: "interrupt watchdog", 6: "task watchdog", 7: "watchdog", 8: "deep-sleep wake",
    9: "BROWNOUT", 10: "SDIO", 11: "USB", 12: "JTAG", 13: "eFuse error",
    14: "power glitch", 15: "CPU lock-up",
}
EVENT_NAMES = {
    "MECHANISMS": {1: "MOVE_DONE", 2: "MOVE_STOPPED", 3: "CYCLE_DONE", 4: "OVERTEMP",
                   5: "NTC_LOST", 6: "AMBIENT_LOST", 7: "AMBIENT_BACK"},
    "PHOTONICS": {1: "SENSORS_CHANGED", 2: "EXPOSURE_DONE", 3: "DOSE_LIMIT", 4: "SATURATED"},
    "INSTRUMENTATION": {1: "SENSORS_CHANGED", 2: "PRESSURE_LOW", 3: "PRESSURE_HIGH"},
    "THERMAL": {1: "SENSOR_FAULT", 2: "SENSOR_OK", 3: "OVERTEMP", 4: "RESUMED"},
}
ZONES = ["flask1", "flask2", "flask3", "flask4", "flask5", "flask6", "ambient"]
ZONE_TITLES = ["Flask 1", "Flask 2", "Flask 3", "Flask 4", "Flask 5", "Flask 6", "Ambient"]
AMB_SOURCES = [(0x01, "eps"), (0x02, "instrumentation"), (0x04, "mechanisms")]
INSTR_SENSORS = [(0x01, "baro"), (0x02, "sht"), (0x04, "gas"), (0x08, "imu"), (0x10, "adc")]
PHOT_SLOTS = ["UV 1", "UV 2"] + [f"Flask {i}" for i in range(1, 7)]
HEALTH_FLAGS = [(0x01, "CAN bus not running"), (0x02, "hardware init incomplete"),
                (0x04, "bridged (no CAN controller)")]
# (id) -> (key, scale, unit), per node
PARAMS = {
    "MASTER": {0x00: ("log_level", 1, ""), 0x10: ("dl_divisor", 1, ""), 0x11: ("sd_sync_ms", 1, "ms")},
    "EPS": {0x00: ("log_level", 1, ""), 0x10: ("shunt_uohm", 1, "uOhm"),
            0x11: ("ntc_beta", 1, ""), 0x12: ("ntc_supply_mv", 1, "mV")},
    "INSTRUMENTATION": {0x00: ("log_level", 1, ""), 0x01: ("stale_ms", 1, "ms"),
                        0x10: ("p_min_mbar", 10, "mbar"), 0x11: ("p_max_mbar", 10, "mbar")},
    "PHOTONICS": {0x00: ("log_level", 1, ""), 0x01: ("stale_ms", 1, "ms"),
                  0x10: ("dose_limit", 100, "UVI s"), 0x11: ("pd_scalar", 1000, "")},
    "MECHANISMS": {0x00: ("log_level", 1, ""), 0x10: ("iris_open_ms", 1, "ms"),
                   0x11: ("iris_dwell_ms", 1, "ms"), 0x12: ("step_rate_hz", 1, "Hz")},
    "THERMAL": {0x00: ("log_level", 1, ""), 0x10: ("target_c", 10, "degC"),
                0x11: ("hyst_c", 10, "degC"), 0x15: ("cutoff_c", 10, "degC"),
                0x17: ("amb_target_c", 10, "degC"), 0x18: ("amb_hyst_c", 10, "degC"),
                0x16: ("duty_max_pct", 1, "%")},
}
NODES = ["MASTER", "EPS", "INSTRUMENTATION", "PHOTONICS", "MECHANISMS", "THERMAL"]
IRIS_CMDS = ("IRIS_OPEN", "IRIS_CLOSE", "RUN_CYCLE", "IRIS_STEP", "STOP")
IRIS_HALF_STEPS = 1300      # full travel is ~2600 steps; above this is "open"
SHORT = {"MASTER": "master", "EPS": "eps", "INSTRUMENTATION": "instr",
         "PHOTONICS": "phot", "MECHANISMS": "mech", "THERMAL": "therm"}


def bits(mask, table):
    if mask is None or mask != mask:
        return ""
    return "+".join(name for bit, name in table if int(mask) & bit)


def param_label(node, pid, raw=None):
    key, scale, unit = PARAMS.get(node, {}).get(pid, (f"param_0x{pid:02X}", 1, ""))
    if raw is None:
        return key, None, unit
    return key, raw / scale if scale != 1 else raw, unit


# ---- the data dictionary, built as the files are ---------------------------

DICTIONARY = []


def doc(file, column, unit, description, source=""):
    DICTIONARY.append({"file": file, "column": column, "unit": unit,
                       "description": description, "source": source})


CONTEXT_DOCS = [
    ("t_utc", "", "Start of the one-second bin, UTC (ISO 8601)", "on-board clock anchored to ground (helia/anchor.py)"),
    ("t_local", "", "Same instant in Swedish local time, CEST (UTC+2)", ""),
    ("t_since_launch_s", "s", "Seconds since launch (first second of ASCENT); negative before launch. Flight only", "derived from vessel pressure"),
    ("run", "", "On-board run (one Master boot); a change of run is a Master power cycle", "runs.csv"),
    ("flight_segment", "", "GROUND / ASCENT / FLOAT / DESCENT, from the rate of change of vessel pressure (no altitude is derived)", "helia/profile.py"),
    ("vessel_pressure_mbar", "mbar", "Vessel pressure in that second, for context", "INSTRUMENTATION PRESSURE"),
]


# ---- loading ---------------------------------------------------------------

def load(kind):
    df = flight.load_runs(kind)
    df["t"] = df["t_utc"].dt.floor("s")
    prof = profile_mod.segment(profile_mod.pressure_profile(df))
    launch = None
    if kind == "flight" and not prof.empty:
        asc = prof[prof["segment"] == "ASCENT"]
        launch = asc["t_utc"].iloc[0] if not asc.empty else None
    return df, prof, launch


def grid(df):
    """One wide table, a column per (source, msg, field), a row per second."""
    sub = df[df["field"].notna() & ~df["msg"].isin(["ZONE", "ACK", "EVENT", "PARAM"])]
    g = (sub.groupby(["t", "source", "msg", "field"], observed=True)["value"]
            .last().unstack(["source", "msg", "field"]))
    g.columns = ["|".join(c) for c in g.columns]
    return g.sort_index()


def zone_grid(df):
    z = flight.wide(df, "ZONE", source="THERMAL")
    if z.empty:
        return pd.DataFrame()
    z["t"] = z["t_utc"].dt.floor("s")
    z = z.dropna(subset=["zone"])
    z["zone"] = z["zone"].astype(int)
    out = {}
    for field in ("temp_c", "setpoint_c", "error_c"):
        if field not in z:
            continue
        p = z.pivot_table(index="t", columns="zone", values=field, aggfunc="last")
        for zid in p.columns:
            if 0 <= zid < len(ZONES):
                out[f"{ZONES[zid]}_{field}"] = p[zid]
    return pd.DataFrame(out).sort_index()


def context(df, prof, launch):
    run = df.groupby("t")["run"].last()
    ctx = pd.DataFrame({"run": run})
    if not prof.empty:
        seg = prof.set_index("t_utc")
        ctx = ctx.join(seg[["segment"]].rename(columns={"segment": "flight_segment"}), how="left")
    press = flight.series(df, "PRESSURE", "pressure_mbar")
    if not press.empty:
        press["t"] = press["t_utc"].dt.floor("s")
        ctx = ctx.join(press.groupby("t")["value"].last().rename("vessel_pressure_mbar"), how="left")
    ctx["t_since_launch_s"] = ((ctx.index - launch).total_seconds().astype(int)
                               if launch is not None else np.nan)
    return ctx


def tidy(frame):
    """Integers as integers, so a CSV reads 3 rather than 3.0."""
    for c in frame.columns:
        s = frame[c]
        if s.dtype.kind == "f":
            v = s.dropna()
            if not v.empty and np.all(np.isclose(v, np.round(v))) and v.abs().max() < 2**53:
                frame[c] = s.round().astype("Int64")
    return frame


def write_series(path, name, ctx, columns, docs):
    """columns: {out_name: Series indexed by second}. Rows with no data dropped."""
    live = {k: s for k, s in columns.items() if len(s) and s.notna().any()}
    data = pd.DataFrame(live)                       # never-valid columns go to the dictionary instead
    data.index = pd.DatetimeIndex(data.index)
    data = data.dropna(how="all").sort_index()
    out = ctx.reindex(data.index).join(data)
    out.insert(0, "t_local", out.index.tz_convert(LOCAL_TZ).strftime("%Y-%m-%dT%H:%M:%S+02:00"))
    out.insert(0, "t_utc", out.index.strftime("%Y-%m-%dT%H:%M:%SZ"))
    order = ["t_utc", "t_local", "t_since_launch_s", "run", "flight_segment", "vessel_pressure_mbar"]
    order = [c for c in order if c in out and out[c].notna().any()]
    out = out[order + [c for c in data.columns if c not in order]]
    out = tidy(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)

    if name is not None:
        for c, unit, desc, src in CONTEXT_DOCS:
            if c in out:
                doc(name, c, unit, desc, src)
        for c in data.columns:
            if c in out and c in docs:
                doc(name, c, *docs[c])
        empty = [c for c in columns if c not in data.columns]
        if empty:
            doc(name, "(omitted)", "", "No valid reading at any time, so left out: " + ", ".join(empty), "")
    return out


# ---- the per-team tables ---------------------------------------------------

def col(g, key):
    return g[key] if key in g else pd.Series(dtype=float)


def power(g):
    c, d = {}, {}
    for f, out, unit, desc in (("current_ma", "eps_bus_current_ma", "mA", "Total bus current through the EPS shunt"),
                               ("shunt_mv", "eps_shunt_voltage_mv", "mV", "Voltage across the current shunt"),
                               ("temp_c", "eps_board_temp_c", "degC", "EPS board thermistor")):
        c[out] = col(g, f"EPS|EPS_STATUS|{f}")
        d[out] = (unit, desc, f"EPS EPS_STATUS.{f}")
    c["eps_state"] = col(g, "EPS|HEARTBEAT|state").map(FSM_STATES)
    d["eps_state"] = ("", "EPS node state (INIT/SAFE/ACTIVE/SLEEP)", "EPS HEARTBEAT.state")
    c["eps_uptime_s"] = col(g, "EPS|HEARTBEAT|uptime_s")
    d["eps_uptime_s"] = ("s", "EPS node uptime; a drop means the node rebooted", "EPS HEARTBEAT.uptime_s")
    return c, d


def instrumentation(g):
    c, d = {}, {}
    spec = [
        ("PRESSURE", "pressure_mbar", "pressure_mbar", "mbar", "Vessel pressure (barometer)"),
        ("HUMIDITY", "temp_c", "sht_temp_c", "degC", "Temperature at the humidity sensor (SHT)"),
        ("HUMIDITY", "rh_pct", "sht_rh_pct", "%RH", "Relative humidity (SHT)"),
        ("GAS", "co2_ppm", "gas_co2_ppm", "ppm", "CO2 from the gas sensor (read 0 throughout the flight)"),
        ("GAS", "temp_c", "gas_temp_c", "degC", "Temperature at the gas sensor"),
        ("GAS", "rh_pct", "gas_rh_pct", "%RH", "Relative humidity at the gas sensor"),
        ("ACCEL", "ax_mmss", "accel_x_mm_s2", "mm/s^2", "Acceleration X (IMU)"),
        ("ACCEL", "ay_mmss", "accel_y_mm_s2", "mm/s^2", "Acceleration Y (IMU)"),
        ("ACCEL", "az_mmss", "accel_z_mm_s2", "mm/s^2", "Acceleration Z (IMU)"),
        ("SENSORS", "board_temp_c", "instr_board_temp_c", "degC", "Instrumentation board temperature"),
        ("ADC", "ch0_mv", "adc_ch0_mv", "mV", "ADC channel 0"),
        ("ADC", "ch1_mv", "adc_ch1_mv", "mV", "ADC channel 1"),
        ("ADC", "ch2_mv", "adc_ch2_mv", "mV", "ADC channel 2"),
        ("ADC", "ch3_mv", "adc_ch3_mv", "mV", "ADC channel 3"),
    ]
    for msg, f, out, unit, desc in spec:
        c[out] = col(g, f"INSTRUMENTATION|{msg}|{f}")
        d[out] = (unit, desc, f"INSTRUMENTATION {msg}.{f}")
    present = col(g, "INSTRUMENTATION|SENSORS|present")
    c["sensors_present"] = present.map(lambda m: bits(m, [(b, n.upper()) for b, n in INSTR_SENSORS]) if m == m else None)
    d["sensors_present"] = ("", "Sensors answering, from the SENSORS present mask (BARO, SHT, GAS, IMU, ADC)",
                            "INSTRUMENTATION SENSORS.present")
    for bit, name in INSTR_SENSORS:
        c[f"present_{name}"] = present.map(lambda m, b=bit: (int(m) & b > 0) * 1 if m == m else None)
        d[f"present_{name}"] = ("0/1", f"1 if the {name.upper()} sensor answered", "INSTRUMENTATION SENSORS.present")
    return c, d


def thermal(g, zg):
    c, d = {}, {}
    for i, z in enumerate(ZONES):
        title = ZONE_TITLES[i]
        for f, unit, desc in (("temp_c", "degC", "temperature Thermals controls on"),
                              ("setpoint_c", "degC", "target"),
                              ("error_c", "degC", "temperature minus target")):
            k = f"{z}_{f}"
            c[k] = zg[k] if k in zg else pd.Series(dtype=float)
            d[k] = (unit, f"{title}: {desc}", f"THERMAL ZONE[{i}].{f}")
        k = f"{z}_heater_pct"
        c[k] = col(g, f"THERMAL|HEATERS|{z}_pct")
        d[k] = ("%", f"{title}: heater duty", f"THERMAL HEATERS.{z}_pct")
    for f, out, unit, desc in (("flask_mean_c", "flask_mean_c", "degC", "Mean of the flask temperatures"),
                               ("ambient_c", "ambient_mean_c", "degC", "Ambient (mean of the board thermistors in use)")):
        c[out] = col(g, f"THERMAL|THERM_SUMMARY|{f}")
        d[out] = (unit, desc, f"THERMAL THERM_SUMMARY.{f}")
    for f, label in (("sensor_faults", "no_reading"), ("overtemp", "overtemp"), ("overrides", "manual_override")):
        m = col(g, f"THERMAL|THERM_SUMMARY|{f}")
        for i, z in enumerate(ZONES):
            k = f"{z}_{label}"
            c[k] = m.map(lambda v, b=1 << i: (int(v) & b > 0) * 1 if v == v else None)
            d[k] = ("0/1", f"{ZONE_TITLES[i]}: {label.replace('_', ' ')} flag", f"THERMAL THERM_SUMMARY.{f} bit {i}")
    srcs = col(g, "THERMAL|THERM_SUMMARY|amb_sources")
    c["ambient_sources"] = srcs.map(lambda m: bits(m, AMB_SOURCES) if m == m else None)
    d["ambient_sources"] = ("", "Board thermistors averaged into ambient", "THERMAL THERM_SUMMARY.amb_sources")
    c["ambient_decision_temp_c"] = col(g, "THERMAL|AMBIENT|temp_c")
    d["ambient_decision_temp_c"] = ("degC", "Temperature the ambient-heater decision used", "THERMAL AMBIENT.temp_c")
    c["ambient_decision_duty_pct"] = col(g, "THERMAL|AMBIENT|duty_pct")
    d["ambient_decision_duty_pct"] = ("%", "Ambient heater duty Thermals asked for", "THERMAL AMBIENT.duty_pct")
    # The other sensors on the same flasks and boards, so this file stands alone.
    for n in (4, 5, 6):
        k = f"flask{n}_mech_thermistor_c"
        c[k] = col(g, f"MECHANISMS|MECH_TEMPS|flask{n}_c")
        d[k] = ("degC", f"Flask {n}: second thermistor, read by the Mechanisms board", f"MECHANISMS MECH_TEMPS.flask{n}_c")
    for key, out, desc in (("EPS|EPS_STATUS|temp_c", "eps_board_temp_c", "EPS board thermistor"),
                           ("INSTRUMENTATION|SENSORS|board_temp_c", "instr_board_temp_c", "Instrumentation board"),
                           ("MECHANISMS|MECH_TEMPS|board_c", "mech_board_temp_c", "Mechanisms board thermistor"),
                           ("MASTER|MASTER_STATUS|chip_temp_c", "master_chip_temp_c", "Master ESP32 die temperature")):
        c[out] = col(g, key)
        d[out] = ("degC", desc, key.replace("|", " ", 1).replace("|", "."))
    c["mech_ambient_heater_pct"] = col(g, "MECHANISMS|MECH_HEATERS|duty_pct")
    d["mech_ambient_heater_pct"] = ("%", "Ambient heater duty actually driven by the Mechanisms board", "MECHANISMS MECH_HEATERS.duty_pct")
    return c, d


def mechanisms(g):
    c, d = {}, {}
    st = col(g, "MECHANISMS|IRIS|state")
    c["iris_state"] = st.map(IRIS_STATES)
    d["iris_state"] = ("", "Iris state machine: IDLE / OPENING / CLOSING / DWELL (commanded state; there is no position feedback)", "MECHANISMS IRIS.state")
    c["iris_position_steps"] = col(g, "MECHANISMS|IRIS|position_steps")
    d["iris_position_steps"] = ("steps", "Step count the firmware believes it is at; -1 = unknown (no full open/close since boot)", "MECHANISMS IRIS.position_steps")
    c["iris_cycles"] = col(g, "MECHANISMS|IRIS|cycles")
    d["iris_cycles"] = ("", "Open-dwell-close cycles completed since boot", "MECHANISMS IRIS.cycles")
    c["iris_faults"] = col(g, "MECHANISMS|IRIS|faults")
    d["iris_faults"] = ("bitmask", "Iris faults (bit0 POSITION_LOST)", "MECHANISMS IRIS.faults")
    for n in (4, 5, 6):
        c[f"flask{n}_thermistor_c"] = col(g, f"MECHANISMS|MECH_TEMPS|flask{n}_c")
        d[f"flask{n}_thermistor_c"] = ("degC", f"Flask {n} thermistor on this board", f"MECHANISMS MECH_TEMPS.flask{n}_c")
    c["mech_board_temp_c"] = col(g, "MECHANISMS|MECH_TEMPS|board_c")
    d["mech_board_temp_c"] = ("degC", "Mechanisms board thermistor", "MECHANISMS MECH_TEMPS.board_c")
    c["ambient_heater_pct"] = col(g, "MECHANISMS|MECH_HEATERS|duty_pct")
    d["ambient_heater_pct"] = ("%", "Ambient heater duty this board drives (follows Thermals)", "MECHANISMS MECH_HEATERS.duty_pct")
    c["ambient_heater_state"] = col(g, "MECHANISMS|MECH_HEATERS|state").map(MECH_HEAT_STATES)
    d["ambient_heater_state"] = ("", "Why the ambient heaters are doing what they are", "MECHANISMS MECH_HEATERS.state")
    c["ambient_heater_gates"] = col(g, "MECHANISMS|MECH_HEATERS|gates")
    d["ambient_heater_gates"] = ("", "Heater gate pins configured in firmware", "MECHANISMS MECH_HEATERS.gates")
    c["mech_state"] = col(g, "MECHANISMS|HEARTBEAT|state").map(FSM_STATES)
    d["mech_state"] = ("", "Mechanisms node state", "MECHANISMS HEARTBEAT.state")
    return c, d


def photodiode_cols(g, c, d):
    for f in range(6):
        for p in range(4):
            k = f"flask{f + 1}_pd{p + 1}_mv"
            c[k] = col(g, f"PHOTONICS|FLASK{f}|pd{p}_mv")
            d[k] = ("mV", f"Flask {f + 1}, photodiode {p + 1} (bioluminescence signal)", f"PHOTONICS FLASK{f}.pd{p}_mv")


def uv_cols(g, c, d):
    for i in range(2):
        c[f"uv{i + 1}_lux"] = col(g, f"PHOTONICS|UV{i}|lux")
        d[f"uv{i + 1}_lux"] = ("lux", f"UV sensor {i + 1}: visible illuminance", f"PHOTONICS UV{i}.lux")
        c[f"uv{i + 1}_uvi"] = col(g, f"PHOTONICS|UV{i}|uvi")
        d[f"uv{i + 1}_uvi"] = ("UV index", f"UV sensor {i + 1}: UV index", f"PHOTONICS UV{i}.uvi")


def photonics(g):
    c, d = {}, {}
    for f, out, unit, desc in (("mean_mv", "pd_mean_mv", "mV", "Mean over all answering photodiodes"),
                               ("active", "pd_active", "", "Photodiodes giving a reading"),
                               ("saturated", "pd_saturated", "", "Photodiodes at the top of their range"),
                               ("faults", "faults", "", "Fault count/mask from the node")):
        c[out] = col(g, f"PHOTONICS|PHOT_SUMMARY|{f}")
        d[out] = (unit, desc, f"PHOTONICS PHOT_SUMMARY.{f}")
    pres = col(g, "PHOTONICS|PHOT_SUMMARY|present")
    c["sensors_not_answering"] = pres.map(
        lambda m: "+".join(n for i, n in enumerate(PHOT_SLOTS) if not int(m) & (1 << i)) or "none" if m == m else None)
    d["sensors_not_answering"] = ("", "Which of UV 1-2 / Flask 1-6 boards were not answering", "PHOTONICS PHOT_SUMMARY.present")
    uv_cols(g, c, d)
    c["uv_exposure_elapsed_s"] = col(g, "PHOTONICS|UV_STATUS|elapsed_s")
    d["uv_exposure_elapsed_s"] = ("s", "Time into a commanded UV exposure", "PHOTONICS UV_STATUS.elapsed_s")
    c["uv_exposure_dose"] = col(g, "PHOTONICS|UV_STATUS|dose")
    d["uv_exposure_dose"] = ("UVI s", "Integrated UV dose this exposure", "PHOTONICS UV_STATUS.dose")
    photodiode_cols(g, c, d)
    c["phot_state"] = col(g, "PHOTONICS|HEARTBEAT|state").map(FSM_STATES)
    d["phot_state"] = ("", "Photonics node state", "PHOTONICS HEARTBEAT.state")
    return c, d


def biology(g, zg):
    c, d = {}, {}
    for n in range(1, 7):
        z = f"flask{n}"
        c[f"{z}_temp_c"] = zg[f"{z}_temp_c"] if f"{z}_temp_c" in zg else pd.Series(dtype=float)
        d[f"{z}_temp_c"] = ("degC", f"Flask {n} temperature (Thermals' sensor)", f"THERMAL ZONE[{n - 1}].temp_c")
        if n >= 4:
            c[f"{z}_temp2_c"] = col(g, f"MECHANISMS|MECH_TEMPS|{z}_c")
            d[f"{z}_temp2_c"] = ("degC", f"Flask {n} second thermistor (Mechanisms board)", f"MECHANISMS MECH_TEMPS.{z}_c")
        c[f"{z}_target_c"] = zg[f"{z}_setpoint_c"] if f"{z}_setpoint_c" in zg else pd.Series(dtype=float)
        d[f"{z}_target_c"] = ("degC", f"Flask {n} temperature target", f"THERMAL ZONE[{n - 1}].setpoint_c")
        c[f"{z}_heater_pct"] = col(g, f"THERMAL|HEATERS|{z}_pct")
        d[f"{z}_heater_pct"] = ("%", f"Flask {n} heater duty", f"THERMAL HEATERS.{z}_pct")
        for p in range(4):
            k = f"{z}_pd{p + 1}_mv"
            c[k] = col(g, f"PHOTONICS|FLASK{n - 1}|pd{p}_mv")
            d[k] = ("mV", f"Flask {n} photodiode {p + 1} (bioluminescence)", f"PHOTONICS FLASK{n - 1}.pd{p}_mv")
    for key, out, unit, desc in (("INSTRUMENTATION|HUMIDITY|rh_pct", "vessel_rh_pct", "%RH", "Vessel relative humidity (SHT)"),
                                 ("INSTRUMENTATION|HUMIDITY|temp_c", "vessel_air_temp_c", "degC", "Air temperature at the humidity sensor"),
                                 ("INSTRUMENTATION|GAS|co2_ppm", "vessel_co2_ppm", "ppm", "CO2 (gas sensor read 0 throughout - treat as not working)"),
                                 ("THERMAL|THERM_SUMMARY|ambient_c", "ambient_mean_c", "degC", "Ambient inside the structure (board thermistors)")):
        c[out] = col(g, key)
        d[out] = (unit, desc, key.replace("|", " ", 1).replace("|", "."))
    uv_cols(g, c, d)
    c["iris_state"] = col(g, "MECHANISMS|IRIS|state").map(IRIS_STATES)
    d["iris_state"] = ("", "Iris shutter state machine (commanded, no position feedback)", "MECHANISMS IRIS.state")
    return c, d


def obdh(g):
    c, d = {}, {}
    for f, unit, desc in (("uptime_s", "s", "Master uptime since boot"),
                          ("uplink_cmds", "", "Ground commands Master has handled since boot (running count)"),
                          ("chip_temp_c", "degC", "Master ESP32 die temperature"),
                          ("dl_drops", "", "Downlink frames Master had to drop")):
        c[f"master_{f}"] = col(g, f"MASTER|MASTER_STATUS|{f}")
        d[f"master_{f}"] = (unit, desc, f"MASTER MASTER_STATUS.{f}")
    ph = col(g, "MASTER|FLIGHT|phase")
    c["flight_phase"] = ph.map(catalog.PHASE_NAMES)
    d["flight_phase"] = ("", "Flight phase as set from the ground (reset to TESTING by every Master boot - not where the gondola was)", "MASTER FLIGHT.phase")
    c["phase_time_s"] = col(g, "MASTER|FLIGHT|phase_time_s")
    d["phase_time_s"] = ("s", "Time in the current flight phase", "MASTER FLIGHT.phase_time_s")
    am = col(g, "MASTER|FLIGHT|alive_mask")
    c["alive_mask"] = am.map(lambda m: f"0x{int(m):02X}" if m == m else None)
    d["alive_mask"] = ("hex", "Nodes Master currently hears (bit n = namespace n)", "MASTER FLIGHT.alive_mask")
    for node in catalog.NODE_NAMESPACES:
        bit = next(b for b, n in catalog.NS_NAMES.items() if n == node)
        k = f"alive_{SHORT[node]}"
        c[k] = am.map(lambda m, b=bit: (int(m) >> b) & 1 if m == m else None)
        d[k] = ("0/1", f"1 if Master hears {node}", f"MASTER FLIGHT.alive_mask bit {bit}")
    for node in NODES:
        s = SHORT[node]
        c[f"{s}_state"] = col(g, f"{node}|HEARTBEAT|state").map(FSM_STATES)
        d[f"{s}_state"] = ("", f"{node} node state (INIT/SAFE/ACTIVE/SLEEP)", f"{node} HEARTBEAT.state")
        c[f"{s}_uptime_s"] = col(g, f"{node}|HEARTBEAT|uptime_s")
        d[f"{s}_uptime_s"] = ("s", f"{node} uptime; a drop means a reboot", f"{node} HEARTBEAT.uptime_s")
    for node in NODES:
        s = SHORT[node]
        if f"{node}|HEALTH|min_heap_kb" not in g:
            continue
        c[f"{s}_last_reset"] = col(g, f"{node}|HEALTH|reset_reason").map(RESET_REASONS)
        d[f"{s}_last_reset"] = ("", f"{node}: why it last reset", f"{node} HEALTH.reset_reason")
        c[f"{s}_health_flags"] = col(g, f"{node}|HEALTH|flags").map(lambda m: bits(m, HEALTH_FLAGS) or "none" if m == m else None)
        d[f"{s}_health_flags"] = ("", f"{node}: health flags", f"{node} HEALTH.flags")
        for f, unit, desc in (("min_heap_kb", "KB", "lowest free memory since boot"),
                              ("can_tx_err", "", "CAN transmit error counter"),
                              ("can_rx_err", "", "CAN receive error counter"),
                              ("recoveries", "", "CAN bus-off recoveries"),
                              ("rx_missed", "", "CAN frames missed on receive")):
            c[f"{s}_{f}"] = col(g, f"{node}|HEALTH|{f}")
            note = " (Thermals has no CAN controller - bridged over I2C - so its CAN counters are not meaningful)" if node == "THERMAL" and f.startswith(("can", "rec", "rx")) else ""
            d[f"{s}_{f}"] = (unit, f"{node}: {desc}{note}", f"{node} HEALTH.{f}")
    return c, d


# ---- events and parameters ---------------------------------------------------

def stamp(frame, ctx, launch):
    frame = frame.copy()
    frame["t"] = frame["t_utc"].dt.floor("s")
    # Context as of that second, or the last second before it that had data
    # (an event can land in a second with no pressure reading).
    cols = [c for c in ("flight_segment", "vessel_pressure_mbar") if c in ctx]
    side = ctx[cols].sort_index().ffill()
    at = side.reindex(pd.DatetimeIndex(frame["t"]), method="ffill")
    for c in cols:
        frame[c] = at[c].to_numpy()
    lead = pd.DataFrame({
        "t_utc": frame["t_utc"].dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3] + "Z",
        "t_local": frame["t_utc"].dt.tz_convert(LOCAL_TZ).dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3] + "+02:00",
    })
    if launch is not None:
        lead["t_since_launch_s"] = ((frame["t_utc"] - launch).dt.total_seconds()).round(1)
    return pd.concat([lead, frame.drop(columns=["t_utc", "t"])], axis=1)


def events_table(df, ctx, launch):
    rows = []
    for node in catalog.NODE_NAMESPACES + ("MASTER",):
        w = flight.wide(df, "EVENT", source=node)
        if w.empty:
            continue
        for _, r in w.iterrows():
            code, arg, sev = int(r["code"]), int(r["arg"]), int(r["severity"])
            name = EVENT_NAMES.get(node, {}).get(code, f"0x{code:04X}")
            detail = f"arg={arg}"
            if node == "THERMAL":
                detail = ZONE_TITLES[arg & 0xFF] if (arg & 0xFF) < 7 else f"zone {arg & 0xFF}"
                if name == "OVERTEMP":
                    raw = (arg >> 8) & 0xFFFF
                    detail += f" at {(raw - 0x10000 if raw >= 0x8000 else raw) / 10:.1f} degC"
            elif node == "PHOTONICS" and name == "SENSORS_CHANGED":
                detail = "now answering: " + ("+".join(n for i, n in enumerate(PHOT_SLOTS) if arg & (1 << i)) or "none")
            elif node == "PHOTONICS" and name == "SATURATED":
                detail = "saturated: " + (", ".join(f"Flask {b // 4 + 1} PD{b % 4 + 1}" for b in range(24) if arg & (1 << b)) or "none")
            elif node == "INSTRUMENTATION" and name == "SENSORS_CHANGED":
                detail = "now answering: " + (bits(arg, [(b, n.upper()) for b, n in INSTR_SENSORS]) or "none")
            elif node == "MECHANISMS" and name == "AMBIENT_LOST":
                detail = f"nothing from Thermals for {arg / 1000:.1f} s - ambient heaters off"
            elif node == "MECHANISMS" and name == "AMBIENT_BACK":
                detail = f"Thermals asks for {arg} %"
            elif node == "MECHANISMS" and name in ("MOVE_DONE", "MOVE_STOPPED"):
                detail = f"position {arg} steps"
            rows.append({"t_utc": r["t_utc"], "run": r["run"], "node": node,
                         "severity": SEVERITIES.get(sev, sev), "event": name,
                         "detail": detail, "code": code, "arg": arg})
    if not rows:
        return pd.DataFrame()
    ev = pd.DataFrame(rows).sort_values("t_utc").reset_index(drop=True)
    return stamp(ev, ctx, launch)


def params_table(df, ctx, launch):
    rows = []
    for node in NODES:
        w = flight.wide(df, "PARAM", source=node)
        for _, r in w.iterrows():
            key, value, unit = param_label(node, int(r["param"]), int(r["value"]))
            rows.append({"t_utc": r["t_utc"], "run": r["run"], "node": node,
                         "param_id": f"0x{int(r['param']):02X}", "param": key,
                         "value": value, "unit": unit})
    if not rows:
        return pd.DataFrame()
    return stamp(pd.DataFrame(rows).sort_values("t_utc").reset_index(drop=True), ctx, launch)


# ---- commands --------------------------------------------------------------

def run_clock(df):
    """{run: (a, b)} with t_utc = a + b * t_ms, recovered from the Parquet."""
    out = {}
    for run, part in df.groupby("run"):
        x = part["t_ms"].to_numpy(dtype=float)
        y = part["t_utc"].astype("int64").to_numpy(dtype=float) / 1e9
        b, a = np.polyfit(x, y, 1)
        out[run] = (a, b)
    return out


def raw_commands(kind):
    """Every command frame Master put on the bus, with its payload.

    The Parquet keeps command frames as bare rows (no payload), so the sequence
    number and arguments are read back out of the raw log here.
    """
    man = flight.manifest()
    rows = []
    for _, run in man[man["kind"] == kind].iterrows():
        for fname in run["files"].split():
            recs, _ = records.read_file(config.RAW_DIR / fname)
            for r in recs:
                if r.kind != config.REC_KIND_FRAME or not r.sent:
                    continue
                _, _, mtype = catalog.split_id(r.can_id)
                if not catalog.type_is_cmd(mtype):
                    continue
                target = catalog.ns_name(r.can_id)
                payload = bytes(r.data[:r.dlc])
                rows.append({"run": run["run"], "t_ms": r.t_ms, "target": target, "type": mtype,
                             "seq": payload[0] if payload else None, "args": payload[1:]})
    return pd.DataFrame(rows)


def decode_args(target, name, args):
    a = args
    try:
        if name == "FLIGHT_PHASE" and len(a) >= 1:
            return f"phase={catalog.PHASE_NAMES.get(a[0], a[0])}"
        if name == "PWM" and len(a) >= 2:
            return f"zone={ZONE_TITLES[a[0]] if a[0] < 7 else a[0]} duty={a[1]}%"
        if name == "GET_PARAM" and len(a) >= 1:
            return f"param={param_label(target, a[0])[0]}"
        if name == "SET_PARAM" and len(a) >= 5:
            key, val, unit = param_label(target, a[0], int.from_bytes(a[1:5], "little", signed=True))
            return f"param={key} value={val:g}{(' ' + unit) if unit else ''}"
        if name == "SET_RATE" and len(a) >= 3:
            return f"msg=0x{a[0]:02X} value={int.from_bytes(a[1:3], 'little')}"
        if name == "UV_START" and len(a) >= 2:
            return f"duration={int.from_bytes(a[0:2], 'little')} s"
        if name == "IRIS_STEP" and len(a) >= 3:
            return f"direction={'open' if a[0] else 'close'} steps={int.from_bytes(a[1:3], 'little')}"
    except (IndexError, ValueError):
        pass
    return ""


def read_ground(kind):
    """The ground station's log for that day, with UTC times. Commands and ACKs only."""
    date = config.FLIGHT_DATE if kind == "flight" else config.GROUND_TEST_DATE
    stamp_ = date.replace("-", "")
    cands = sorted(config.TELEMETRY_DIR.glob(f"telemetry_{stamp_}_*.csv"),
                   key=lambda p: p.stat().st_size, reverse=True)
    if not cands:
        return None, pd.DataFrame(), pd.Series(dtype="datetime64[ns, UTC]")
    path = cands[0]
    tl = pd.read_csv(path, usecols=["timestamp", "source", "type_hex", "raw_hex"], dtype=str)
    tl["t_utc"] = (pd.to_datetime(tl["timestamp"], format="ISO8601")
                   + pd.Timedelta(hours=config.GROUND_CLOCK_TO_UTC_HOURS)).dt.tz_localize("UTC")
    every = tl["t_utc"].sort_values().reset_index(drop=True)
    tl["type"] = tl["type_hex"].map(lambda h: int(h, 16))
    keep = tl[(tl["type"] == 0x01) | tl["type"].map(catalog.type_is_cmd)].copy()
    keep["b0"] = keep["raw_hex"].str[0:2].map(lambda h: int(h, 16) if isinstance(h, str) and h else -1)
    return path.name, keep, every


def node_series(df, msg, source):
    w = flight.wide(df, msg, source=source)
    return w.sort_values("t_utc").reset_index(drop=True) if not w.empty else w


def first_after(frame, t0, t1, cond):
    if frame.empty:
        return None
    m = (frame["t_utc"] >= t0) & (frame["t_utc"] <= t1)
    sub = frame[m]
    if sub.empty:
        return None
    hit = sub[cond(sub)]
    return hit.iloc[0] if not hit.empty else None


def commands_table(kind, df, ctx, launch):
    cmds = raw_commands(kind)
    if cmds.empty:
        return pd.DataFrame()
    clock = run_clock(df)
    cmds = cmds[cmds["run"].isin(clock)].copy()
    cmds["t_utc"] = pd.to_datetime(
        [clock[r][0] + clock[r][1] * t for r, t in zip(cmds["run"], cmds["t_ms"])], unit="s", utc=True)
    cmds["name"] = [(catalog.message_name(tg, ty) or f"0x{ty:02X}").replace("CMD_", "", 1)
                    for tg, ty in zip(cmds["target"], cmds["type"])]
    cmds = cmds.sort_values("t_utc").reset_index(drop=True)

    # Everything an effect can be seen in, at full rate.
    acks = []
    for node in NODES:
        w = node_series(df, "ACK", node)
        if not w.empty:
            w["node"] = node
            acks.append(w)
    acks = pd.concat(acks, ignore_index=True).sort_values("t_utc") if acks else pd.DataFrame()
    hb = {n: node_series(df, "HEARTBEAT", n) for n in NODES}
    fl = node_series(df, "FLIGHT", "MASTER")
    mech_ev = node_series(df, "EVENT", "MECHANISMS")
    heaters = node_series(df, "HEATERS", "THERMAL")
    tsum = node_series(df, "THERM_SUMMARY", "THERMAL")
    uv = node_series(df, "UV_STATUS", "PHOTONICS")
    params = {n: node_series(df, "PARAM", n) for n in NODES}

    gname, ground, ground_all = read_ground(kind)

    out = []
    for i, c in cmds.iterrows():
        t0 = c["t_utc"]
        name, target, args = c["name"], c["target"], c["args"]
        row = {"cmd_no": i + 1, "t_utc": t0, "run": c["run"],
               "s_since_master_boot": round(c["t_ms"] / 1000.0, 2),
               "target": target, "command": name, "seq": c["seq"],
               "args_hex": args.hex(), "args": decode_args(target, name, args)}

        # ---- node ACK, on board ------------------------------------------
        win = t0 + pd.Timedelta(seconds=10)
        a = acks[(acks["t_utc"] >= t0) & (acks["t_utc"] <= win) & (acks["run"] == c["run"])
                 & (acks["seq"] == c["seq"]) & (acks["cmd"] == c["type"])] if not acks.empty else acks
        if target != "BROADCAST" and not a.empty:
            a = a[a["node"] == target]
        if not a.empty:
            first = a.iloc[0]
            row["ack_utc"] = first["t_utc"]
            row["ack_latency_ms"] = round((first["t_utc"] - t0).total_seconds() * 1000.0)
            res = sorted({ACK_RESULTS.get(int(x), str(int(x))) +
                          (f" ({NACK_REASONS.get(int(y), y)})" if NACK_REASONS.get(int(y), "") else "")
                          for x, y in zip(a["result"], a["reason"])})
            row["ack_result"] = "; ".join(res)
            if target == "BROADCAST":
                row["ack_from"] = "+".join(sorted(a["node"].unique()))
                row["ack_latency_last_ms"] = round((a["t_utc"].max() - t0).total_seconds() * 1000.0)
        else:
            row["ack_result"] = "NO ACK"

        # ---- the effect, where there is one to look for -------------------
        nxt = cmds[(cmds.index > i) & (cmds["target"] == target) & (cmds["name"] == name)]
        horizon = t0 + pd.Timedelta(seconds=120)
        if not nxt.empty:
            horizon = min(horizon, nxt["t_utc"].iloc[0])
        eff, et = "", None
        h = hb.get(target, pd.DataFrame())
        if name == "UNLOCK" and not h.empty:
            before = h[h["t_utc"] < t0].tail(1)
            if not before.empty and before["state"].iloc[0] == 2:
                eff = "already ACTIVE - nothing to do"
            else:
                hit = first_after(h, t0, horizon, lambda s: s["state"] == 2)
                if hit is not None:
                    eff, et = "node ACTIVE", hit["t_utc"]
        elif name == "SLEEP" and not h.empty:
            hit = first_after(h, t0, horizon, lambda s: s["state"] == 3)
            if hit is not None:
                eff, et = "node in SLEEP", hit["t_utc"]
            else:
                after = h[(h["t_utc"] >= t0) & (h["t_utc"] <= horizon)]
                if after.empty:
                    eff = "no heartbeat after the command"
        elif name == "RESET" and not h.empty:
            before = h[h["t_utc"] < t0].tail(1)
            up0 = before["uptime_s"].iloc[0] if not before.empty else None
            if up0 is not None:
                hit = first_after(h, t0, horizon, lambda s: s["uptime_s"] < up0)
                if hit is not None:
                    eff, et = f"node rebooted (uptime {int(hit['uptime_s'])} s)", hit["t_utc"]
        elif name == "FLIGHT_PHASE" and len(args) >= 1 and not fl.empty:
            hit = first_after(fl, t0, horizon, lambda s: s["phase"] == args[0])
            if hit is not None:
                eff, et = f"Master reports phase {catalog.PHASE_NAMES.get(args[0], args[0])}", hit["t_utc"]
        elif name in IRIS_CMDS and not mech_ev.empty:
            # Any later iris command ends the window: the motor's next report
            # belongs to whichever command it was answering by then.
            later = cmds[(cmds.index > i) & (cmds["target"] == "MECHANISMS") & cmds["name"].isin(IRIS_CMDS)]
            stop = min(t0 + pd.Timedelta(seconds=120),
                       later["t_utc"].iloc[0] if not later.empty else t0 + pd.Timedelta(seconds=120))
            want = {"IRIS_OPEN": lambda s: (s["code"] == 2) | ((s["code"] == 1) & (s["arg"] >= IRIS_HALF_STEPS)),
                    "IRIS_CLOSE": lambda s: (s["code"] == 2) | ((s["code"] == 1) & (s["arg"] < IRIS_HALF_STEPS)),
                    "RUN_CYCLE": lambda s: s["code"].isin([2, 3])}.get(name, lambda s: s["code"].isin([1, 2, 3]))
            hit = first_after(mech_ev, t0, stop, want)
            if hit is not None:
                ename = EVENT_NAMES["MECHANISMS"][int(hit["code"])]
                eff, et = f"{ename} at position {int(hit['arg'])} steps (motor's own report)", hit["t_utc"]
            elif not later.empty and later["t_utc"].iloc[0] < t0 + pd.Timedelta(seconds=120):
                eff = f"no completion before the next iris command ({later['name'].iloc[0]})"
        elif name == "PWM" and len(args) >= 2 and args[0] < 7 and not heaters.empty:
            zone, duty = args[0], args[1]
            colname = f"{ZONES[zone]}_pct"
            hit = first_after(heaters, t0, horizon, lambda s: s[colname] == duty) if colname in heaters else None
            if hit is not None:
                eff, et = f"{ZONE_TITLES[zone]} heater at {duty}%", hit["t_utc"]
            elif not tsum.empty and "overrides" in tsum:
                bit = 1 << zone
                ov = first_after(tsum, t0, horizon, lambda s: (s["overrides"].fillna(0).astype(int) & bit) > 0)
                if ov is not None:
                    now = heaters[heaters["t_utc"] >= ov["t_utc"]].head(1)
                    v = int(now[colname].iloc[0]) if not now.empty and colname in now and now[colname].notna().iloc[0] else None
                    why = []
                    as_int = lambda x: int(x) if x is not None and x == x else 0
                    if as_int(ov.get("overtemp")) & bit:
                        why.append("zone over its cut-off temperature")
                    if as_int(ov.get("sensor_faults")) & bit:
                        why.append("no temperature reading")
                    eff = (f"override set, but {ZONE_TITLES[zone]} heater stayed at {v if v is not None else '?'}%"
                           + (f" ({'; '.join(why)})" if why else ""))
                    et = ov["t_utc"]
        elif name == "AUTO" and not tsum.empty and "overrides" in tsum:
            hit = first_after(tsum, t0, horizon, lambda s: s["overrides"] == 0)
            if hit is not None:
                eff, et = "no manual overrides left", hit["t_utc"]
        elif name in ("GET_PARAM", "SET_PARAM") and len(args) >= 1:
            p = params.get(target, pd.DataFrame())
            hit = first_after(p, t0, t0 + pd.Timedelta(seconds=10), lambda s: s["param"] == args[0]) if not p.empty else None
            if hit is not None:
                key, val, unit = param_label(target, args[0], int(hit["value"]))
                eff, et = f"{key} = {val:g}{(' ' + unit) if unit else ''}", hit["t_utc"]
        elif name == "UV_START" and not uv.empty:
            hit = first_after(uv, t0, horizon, lambda s: s["elapsed_s"] > 0)
            if hit is not None:
                eff, et = "UV exposure counting", hit["t_utc"]
        if not eff and not nxt.empty and nxt["t_utc"].iloc[0] - t0 < pd.Timedelta(seconds=10):
            gap = (nxt["t_utc"].iloc[0] - t0).total_seconds()
            if name in ("PWM", "AUTO", "UNLOCK", "SLEEP", "RESET", "FLIGHT_PHASE", "UV_START"):
                eff = f"sent again {gap:.1f} s later, before telemetry showed a change"
        row["effect"] = eff
        row["effect_utc"] = et
        row["effect_latency_s"] = round((et - t0).total_seconds(), 2) if et is not None else None

        # ---- what the ground station saw ---------------------------------
        if not ground.empty:
            tg = ground[(ground["source"] == target) & (ground["type"] == c["type"]) & (ground["b0"] == c["seq"])
                        & ((ground["t_utc"] - t0).abs() <= pd.Timedelta(seconds=60))]
            if not tg.empty:
                k = (tg["t_utc"] - t0).abs().idxmin()
                row["ground_cmd_seen_utc"] = tg.loc[k, "t_utc"]
            ga = ground[(ground["type"] == 0x01) & (ground["b0"] == c["seq"])
                        & (ground["raw_hex"].str[6:8].map(lambda h: int(h, 16) if isinstance(h, str) and len(h) == 2 else -1) == c["type"])
                        & ((ground["t_utc"] - t0).abs() <= pd.Timedelta(seconds=60))]
            if target != "BROADCAST":
                ga = ga[ga["source"] == target]
            if not ga.empty:
                ref = row.get("ground_cmd_seen_utc", t0)
                after = ga[ga["t_utc"] >= ref - pd.Timedelta(seconds=1)]
                if not after.empty:
                    row["ground_ack_seen_utc"] = after["t_utc"].iloc[0]
            if "ground_cmd_seen_utc" in row and "ground_ack_seen_utc" in row:
                row["ground_cmd_to_ack_s"] = round(
                    (row["ground_ack_seen_utc"] - row["ground_cmd_seen_utc"]).total_seconds(), 3)
        out.append(row)

    tab = pd.DataFrame(out)
    for c in ("ack_utc", "effect_utc", "ground_cmd_seen_utc", "ground_ack_seen_utc"):
        if c in tab:
            tab[c] = pd.to_datetime(tab[c], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3] + "Z"
            tab[c] = tab[c].where(tab[c] != "NaT", None)
    order = ["cmd_no", "t_utc", "run", "s_since_master_boot", "target", "command", "seq", "args", "args_hex",
             "ack_result", "ack_latency_ms", "ack_from", "ack_latency_last_ms", "ack_utc",
             "effect", "effect_latency_s", "effect_utc",
             "ground_cmd_seen_utc", "ground_ack_seen_utc", "ground_cmd_to_ack_s"]
    tab = tab[[c for c in order if c in tab]]
    tab = stamp(tab, ctx, launch)
    return tidy(tab), gname, ground_all


# ---- gaps --------------------------------------------------------------------

def gaps_table(df, ground_all, ctx, launch, min_onboard_s=20, min_downlink_s=5):
    rows = []
    onboard = flight.gaps(df, min_seconds=min_onboard_s)
    for _, g in onboard.iterrows():
        rows.append({"start_utc": g["gap_start"], "end_utc": g["gap_end"], "seconds": g["seconds"],
                     "kind": "power cycle",
                     "what_happened": "no on-board data and no downlink: Master was off or rebooting"})
    if ground_all is not None and len(ground_all):
        on = df["t_utc"].drop_duplicates().sort_values()
        t_on = on.astype("int64").to_numpy()
        lo, hi = on.iloc[0], on.iloc[-1]
        d = ground_all.diff().dt.total_seconds()
        for i in np.where(d >= min_downlink_s)[0]:
            a, b = ground_all.iloc[i - 1], ground_all.iloc[i]
            if b < lo or a > hi:
                continue
            # Did the SD card keep logging while the ground heard nothing?
            k0 = np.searchsorted(t_on, (a + pd.Timedelta(seconds=1)).value)
            k1 = np.searchsorted(t_on, (b - pd.Timedelta(seconds=1)).value)
            logged = k1 > k0
            if not logged:
                # The same power cycle seen from the ground: listed once, from on board,
                # unless it falls outside the on-board data (the boot that starts it).
                if ((onboard["gap_start"] <= b) & (onboard["gap_end"] >= a)).any():
                    continue
                rows.append({"start_utc": a, "end_utc": b, "seconds": round(d.iloc[i], 1),
                             "kind": "power cycle",
                             "what_happened": "nothing received and nothing logged: Master was off or rebooting"})
                continue
            rows.append({"start_utc": a, "end_utc": b, "seconds": round(d.iloc[i], 1),
                         "kind": "downlink outage",
                         "what_happened": "ground station received nothing; the on-board log continued, so the data is in these CSVs"})
    if not rows:
        return pd.DataFrame()
    gp = pd.DataFrame(rows).sort_values("start_utc").reset_index(drop=True)
    gp["t_utc"] = gp["start_utc"]
    out = stamp(gp.drop(columns=["start_utc"]), ctx, launch)
    out = out.rename(columns={"t_utc": "start_utc", "t_local": "start_local",
                              "t_since_launch_s": "start_since_launch_s"})
    out["end_utc"] = pd.to_datetime(out["end_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3] + "Z"
    out["seconds"] = out["seconds"].round(1)
    return out


# ---- main --------------------------------------------------------------------

def export(kind):
    print(f"\n== {kind} ==")
    df, prof, launch = load(kind)
    ctx = context(df, prof, launch)
    if launch is not None:
        print(f"  launch (start of pressure fall): {launch.tz_convert(LOCAL_TZ):%H:%M:%S} local")
    g = grid(df)
    zg = zone_grid(df)
    out_dir = OUT_ROOT / kind
    tag = lambda f: f"{kind}/{f}"

    for fname, (cols, docs) in (("power_eps.csv", power(g)),
                                ("instrumentation.csv", instrumentation(g)),
                                ("thermal.csv", thermal(g, zg)),
                                ("mechanisms_iris.csv", mechanisms(g)),
                                ("photonics.csv", photonics(g)),
                                ("biology_flasks.csv", biology(g, zg)),
                                ("obdh_ttc.csv", obdh(g))):
        name = tag(fname) if kind == "flight" else None
        t = write_series(out_dir / fname, name, ctx, cols, docs)
        print(f"  {fname:22} {len(t):>6} rows x {t.shape[1]:>3} cols")

    ev = events_table(df, ctx, launch)
    ev.to_csv(out_dir / "events.csv", index=False)
    print(f"  {'events.csv':22} {len(ev):>6} rows")
    pr = params_table(df, ctx, launch)
    pr.to_csv(out_dir / "parameters.csv", index=False)
    print(f"  {'parameters.csv':22} {len(pr):>6} rows")
    cm, gname, ground_all = commands_table(kind, df, ctx, launch)
    cm.to_csv(out_dir / "commands.csv", index=False)
    print(f"  {'commands.csv':22} {len(cm):>6} rows   (ground log: {gname})")
    gp = gaps_table(df, ground_all, ctx, launch)
    gp.to_csv(out_dir / "data_gaps.csv", index=False)
    print(f"  {'data_gaps.csv':22} {len(gp):>6} rows")


EVENT_DOCS = {
    "events.csv": [
        ("t_utc", "", "When the node raised the event (UTC, ms)"), ("t_local", "", "Same, Swedish local time"),
        ("t_since_launch_s", "s", "Seconds since launch"), ("run", "", "On-board run"),
        ("node", "", "Node that raised it"), ("severity", "", "DEBUG/INFO/WARN/ERROR/FATAL"),
        ("event", "", "Event name"), ("detail", "", "Decoded argument (zone, temperature, sensors, position)"),
        ("code", "", "Raw event code"), ("arg", "", "Raw 32-bit argument"),
        ("flight_segment", "", "Segment at that second"), ("vessel_pressure_mbar", "mbar", "Vessel pressure at that second")],
    "parameters.csv": [
        ("t_utc", "", "When the node reported the parameter"), ("node", "", "Node"),
        ("param_id", "hex", "Parameter number"), ("param", "", "Parameter name (GroundSupportSoftware params.py)"),
        ("value", "", "Value in real units"), ("unit", "", "Unit")],
    "commands.csv": [
        ("cmd_no", "", "Running number"),
        ("t_utc", "", "When Master put the command on the CAN bus (on-board clock, anchored to UTC). Ground send times were not logged during the flight, so this is the earliest time available"),
        ("t_since_launch_s", "s", "Seconds since launch"),
        ("run", "", "On-board run (Master boot)"), ("s_since_master_boot", "s", "Seconds since that Master boot; commands seconds after boot are the reconnect sequence"),
        ("target", "", "Node addressed (BROADCAST = every node)"), ("command", "", "Command name"),
        ("seq", "", "Sequence number Master gave it (restarts at every boot)"),
        ("args", "", "Arguments, decoded"), ("args_hex", "hex", "Arguments, raw"),
        ("ack_result", "", "Node's CAN ACK: OK / REJECTED (reason) / FAILED / BUSY / NO ACK. UNLOCK REJECTED (WRONG_STATE) means it was already unlocked"),
        ("ack_latency_ms", "ms", "Command on the bus -> node's ACK, on-board clock (10 ms tick)"),
        ("ack_from", "", "Broadcasts: nodes that acknowledged"), ("ack_latency_last_ms", "ms", "Broadcasts: latency of the slowest ACK"),
        ("ack_utc", "", "When the ACK arrived on board"),
        ("effect", "", "What the command was meant to change, as later telemetry shows it; blank where there is nothing to look for or it was not seen within 120 s"),
        ("effect_latency_s", "s", "Command on the bus -> effect first visible in telemetry"),
        ("effect_utc", "", "When the effect was first visible"),
        ("ground_cmd_seen_utc", "", "When the ground station received the downlinked copy of the command (ground laptop clock, corrected to UTC)"),
        ("ground_ack_seen_utc", "", "When the ground station received the node's ACK"),
        ("ground_cmd_to_ack_s", "s", "What the operator experienced: command seen -> ACK seen, both on the ground clock"),
        ("flight_segment", "", "Segment at that second"), ("vessel_pressure_mbar", "mbar", "Vessel pressure at that second")],
    "data_gaps.csv": [
        ("start_utc", "", "Gap start"), ("end_utc", "", "Gap end"), ("seconds", "s", "Length"),
        ("kind", "", "power cycle (no data anywhere) / downlink outage (ground heard nothing, on-board log continued)"),
        ("what_happened", "", "Plain explanation"), ("start_since_launch_s", "s", "Seconds since launch at the start")],
}


def main():
    for kind in ("flight", "ground_test"):
        try:
            export(kind)
        except FileNotFoundError as e:
            print(f"  skipped: {e}")
    for f, cols in EVENT_DOCS.items():
        for c, unit, desc in cols:
            doc(f"flight/{f}", c, unit, desc)
    pd.DataFrame(DICTIONARY).to_csv(OUT_ROOT / "DATA_DICTIONARY.csv", index=False)
    print(f"\nwrote {OUT_ROOT}")


if __name__ == "__main__":
    main()
