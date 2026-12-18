"""Decoding CAN frames into named, scaled fields.

This is an independent implementation rather than an import of the ground
station's ttc_common.py, on purpose: two decoders written from the protocol
can be diffed against each other, and analysis/validate_decoder.py does
exactly that against ~750k downlinked frames whose summaries the ground
station produced. One shared decoder cannot catch its own mistakes.

The frame layout is [priority:2][namespace:3][type:6], and the namespace says
who the frame is ABOUT, not who sent it: telemetry from EPS and a command
addressed to EPS both carry namespace EPS.
"""
import struct

# ---- identifiers ---------------------------------------------------------

NS_NAMES = {
    0x0: "RESERVED", 0x1: "MASTER", 0x2: "BROADCAST", 0x3: "MECHANISMS",
    0x4: "PHOTONICS", 0x5: "INSTRUMENTATION", 0x6: "EPS", 0x7: "THERMAL",
}
NODE_NAMESPACES = ("MECHANISMS", "PHOTONICS", "INSTRUMENTATION", "EPS", "THERMAL")

PRIORITY_NAMES = {0: "CRITICAL", 1: "IMPORTANT", 2: "INFO", 3: "BULK"}

PHASE_NAMES = {
    0: "TESTING", 1: "STANDBY", 2: "ASCENDING",
    3: "FLOAT", 4: "DESCENDING", 5: "LANDED",
}

# alive_mask in MASTER/FLIGHT is one bit per namespace, so bit n is NS n.
ALIVE_BITS = {bit: NS_NAMES[bit] for bit in range(8) if bit in NS_NAMES}


def split_id(can_id):
    """(priority, namespace number, type) from an 11-bit identifier."""
    return (can_id >> 9) & 0x3, (can_id >> 6) & 0x7, can_id & 0x3F


def ns_name(can_id):
    return NS_NAMES.get((can_id >> 6) & 0x7, "?")


def type_is_cmd(msg_type):
    """Commands are 0x08-0x1F (common) and 0x30+ (node specific)."""
    return 0x08 <= msg_type <= 0x1F or msg_type >= 0x30


# ---- field specifications ------------------------------------------------
#
# "i16:temp_c_x10" is a signed 16-bit little-endian field called temp_c,
# transmitted multiplied by ten. The suffix is the scale and is stripped when
# the value is divided back down, so downstream code never sees x10 units.

_SIZES = {"u8": 1, "i8": 1, "u16": 2, "i16": 2, "u32": 4, "i32": 4}
_SIGNED = {"i8", "i16", "i32"}

# util_math.h sends these when a reading is unavailable. Decoding them as
# numbers is how a dead sensor becomes a -3276.8 degC data point in a graph.
_SENTINELS = {"i8": -128, "i16": -32768, "i32": -2147483648}

_SCALE_SUFFIXES = (("_x1000", 1000.0), ("_x100", 100.0), ("_x10", 10.0))

COMMON = {
    0x00: ("HEARTBEAT", "u8:state u32:uptime_s"),
    0x01: ("ACK", "u8:seq u8:result u8:reason u8:cmd"),
    0x02: ("EVENT", "u8:severity u16:code u32:arg"),
    0x04: ("HEALTH", "u8:reset_reason u8:flags u16:min_heap_kb u8:can_tx_err "
                     "u8:can_rx_err u8:recoveries u8:rx_missed"),
    0x06: ("PARAM", "u8:param i32:value"),
}

PER_NAMESPACE = {
    ("MASTER", 0x20): ("MASTER_STATUS", "u32:uptime_s u16:uplink_cmds i8:chip_temp_c u8:dl_drops"),
    ("MASTER", 0x21): ("FLIGHT", "u8:phase u32:phase_time_s u8:alive_mask"),

    ("EPS", 0x20): ("EPS_STATUS", "i16:current_ma i16:shunt_mv_x100 i16:temp_c_x10"),

    ("INSTRUMENTATION", 0x20): ("PRESSURE", "i32:pressure_mbar_x10"),
    ("INSTRUMENTATION", 0x21): ("HUMIDITY", "i16:temp_c_x10 i16:rh_pct_x10"),
    ("INSTRUMENTATION", 0x22): ("GAS", "u16:co2_ppm i16:temp_c_x10 i16:rh_pct_x10"),
    ("INSTRUMENTATION", 0x23): ("ACCEL", "i16:ax_mmss i16:ay_mmss i16:az_mmss"),
    ("INSTRUMENTATION", 0x24): ("SENSORS", "u8:present i16:board_temp_c_x10"),
    ("INSTRUMENTATION", 0x25): ("ADC", "i16:ch0_mv i16:ch1_mv i16:ch2_mv i16:ch3_mv"),

    ("MECHANISMS", 0x20): ("IRIS", "u8:state i16:position_steps u8:cycles u8:faults"),
    ("MECHANISMS", 0x23): ("MECH_TEMPS", "i16:flask4_c_x10 i16:flask5_c_x10 "
                                         "i16:flask6_c_x10 i16:board_c_x10"),
    ("MECHANISMS", 0x24): ("MECH_HEATERS", "u8:duty_pct u8:state u8:gates"),

    ("THERMAL", 0x20): ("THERM_SUMMARY", "i16:flask_mean_c_x10 i16:ambient_c_x10 "
                                         "u8:sensor_faults u8:overtemp u8:amb_sources u8:overrides"),
    ("THERMAL", 0x21): ("ZONE", "u8:zone i16:temp_c_x10 i16:setpoint_c_x10 i16:error_c_x10"),
    ("THERMAL", 0x22): ("HEATERS", "u8:flask1_pct u8:flask2_pct u8:flask3_pct u8:flask4_pct "
                                   "u8:flask5_pct u8:flask6_pct u8:ambient_pct"),
    ("THERMAL", 0x24): ("AMBIENT", "u8:duty_pct i16:temp_c_x10 u8:sources"),

    # On the wire sensors count from zero; in the write-up they count from one.
    ("PHOTONICS", 0x20): ("PHOT_SUMMARY", "i16:mean_mv u8:active u8:saturated u8:faults u8:present"),
    ("PHOTONICS", 0x21): ("UV0", "i32:lux_x10 i32:uvi_x1000"),
    ("PHOTONICS", 0x22): ("UV1", "i32:lux_x10 i32:uvi_x1000"),
    ("PHOTONICS", 0x23): ("FLASK0", "i16:pd0_mv i16:pd1_mv i16:pd2_mv i16:pd3_mv"),
    ("PHOTONICS", 0x24): ("FLASK1", "i16:pd0_mv i16:pd1_mv i16:pd2_mv i16:pd3_mv"),
    ("PHOTONICS", 0x25): ("FLASK2", "i16:pd0_mv i16:pd1_mv i16:pd2_mv i16:pd3_mv"),
    ("PHOTONICS", 0x26): ("FLASK3", "i16:pd0_mv i16:pd1_mv i16:pd2_mv i16:pd3_mv"),
    ("PHOTONICS", 0x27): ("UV_STATUS", "u16:elapsed_s u32:dose_x100"),
    ("PHOTONICS", 0x29): ("FLASK4", "i16:pd0_mv i16:pd1_mv i16:pd2_mv i16:pd3_mv"),
    ("PHOTONICS", 0x2A): ("FLASK5", "i16:pd0_mv i16:pd1_mv i16:pd2_mv i16:pd3_mv"),
    ("PHOTONICS", 0x2B): ("MUX_MAP", "u8:ch0 u8:ch1 u8:ch2 u8:ch3 u8:ch4 u8:ch5 u8:ch6 u8:ch7"),
}

# Layouts that changed between firmware builds, told apart by length. They
# decode under their own names so an old session stays readable without its
# numbers being passed off as the current fields.
BY_LENGTH = {
    ("THERMAL", 0x20, 6): ("THERM_SUMMARY_OLD", "i16:mean_c_x10 i16:target_c_x10 "
                                                "u8:duty_pct u8:faults"),
    ("THERMAL", 0x22, 3): ("HEATERS_OLD", "u8:ch1_pct u8:ch2_pct u8:ch3_pct"),
    ("PHOTONICS", 0x20, 5): ("PHOT_SUMMARY", "i16:mean_mv u8:active u8:saturated u8:faults"),
}

# Commands, so a command frame gets a name instead of a bare type number.
COMMON_COMMANDS = {
    0x08: "CMD_UNLOCK", 0x09: "CMD_SAFE", 0x0A: "CMD_SLEEP", 0x0B: "CMD_RESET",
    0x0C: "CMD_ABORT", 0x0D: "CMD_FLIGHT_PHASE", 0x0E: "CMD_GET_MSG",
    0x0F: "CMD_GET_PARAM", 0x10: "CMD_SET_PARAM", 0x11: "CMD_SET_RATE",
    0x12: "CMD_HEALTH_REQ", 0x13: "CMD_PING", 0x14: "CMD_ECHO",
    0x15: "CMD_SELFTEST", 0x16: "CMD_I2C_SCAN", 0x17: "CMD_CLEAR_FAULTS",
    0x18: "CMD_SET_LOG_LEVEL",
}

NODE_COMMANDS = {
    ("MASTER", 0x30): "CMD_PHASE", ("MASTER", 0x31): "CMD_GRANT",
    ("MASTER", 0x32): "CMD_DENY", ("MASTER", 0x33): "CMD_MARK",
    ("MASTER", 0x34): "CMD_SEQ_GO",
    ("EPS", 0x30): "CMD_SHUTDOWN", ("EPS", 0x31): "CMD_CYCLE_NODE",
    ("MECHANISMS", 0x30): "CMD_IRIS_OPEN", ("MECHANISMS", 0x31): "CMD_IRIS_CLOSE",
    ("MECHANISMS", 0x32): "CMD_RUN_CYCLE", ("MECHANISMS", 0x33): "CMD_INJECT",
    ("MECHANISMS", 0x34): "CMD_STOP", ("MECHANISMS", 0x35): "CMD_IRIS_STEP",
    ("THERMAL", 0x30): "CMD_PWM", ("THERMAL", 0x31): "CMD_AUTO",
    ("PHOTONICS", 0x30): "CMD_UV_START", ("PHOTONICS", 0x31): "CMD_UV_STOP",
}


def _compile(spec):
    """'i16:temp_c_x10 u8:flags' -> [(kind, base_name, scale, offset, size)]."""
    fields, at = [], 0
    for item in spec.split():
        kind, name = item.split(":")
        scale = 1.0
        for suffix, div in _SCALE_SUFFIXES:
            if name.endswith(suffix):
                name, scale = name[: -len(suffix)], div
                break
        fields.append((kind, name, scale, at, _SIZES[kind]))
        at += _SIZES[kind]
    return fields


_COMMON_C = {t: (n, _compile(s)) for t, (n, s) in COMMON.items()}
_PER_NS_C = {k: (n, _compile(s)) for k, (n, s) in PER_NAMESPACE.items()}
_BY_LEN_C = {k: (n, _compile(s)) for k, (n, s) in BY_LENGTH.items()}


def message_name(source, msg_type, dlc=None):
    """Name for a frame, or None if it is not in the catalogue."""
    entry = _lookup(source, msg_type, dlc)
    if entry:
        return entry[0]
    if msg_type in COMMON_COMMANDS:
        return COMMON_COMMANDS[msg_type]
    return NODE_COMMANDS.get((source, msg_type))


def _lookup(source, msg_type, dlc):
    if dlc is not None and (source, msg_type, dlc) in _BY_LEN_C:
        return _BY_LEN_C[(source, msg_type, dlc)]
    return _PER_NS_C.get((source, msg_type)) or _COMMON_C.get(msg_type)


def decode(source, msg_type, data, dlc):
    """Decode a payload into (message_name, {field: value}).

    Values are scaled back to real units, and a field carrying the "no
    reading" sentinel comes back as None rather than as a number - this is the
    single most important thing the decoder does, because -32768 silently
    scaled to -3276.8 degC would look like data.

    Returns (None, {}) for a frame the catalogue does not describe, and
    (name, {}) for one whose payload is too short for its spec.
    """
    entry = _lookup(source, msg_type, dlc)
    if entry is None:
        return message_name(source, msg_type, dlc), {}

    name, fields = entry
    out = {}
    for kind, field, scale, at, size in fields:
        if at + size > dlc:
            return name, out  # truncated frame: keep what was readable
        raw = int.from_bytes(data[at:at + size], "little", signed=kind in _SIGNED)
        out[field] = None if raw == _SENTINELS.get(kind) else (raw / scale if scale != 1.0 else raw)
    return name, out


def alive_names(mask):
    """['EPS', 'THERMAL', ...] from a FLIGHT alive_mask."""
    return [NS_NAMES[b] for b in range(8) if mask & (1 << b) and b in NS_NAMES]
