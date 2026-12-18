"""Paths and the handful of constants the whole analysis depends on.

Everything here is a decision about the data rather than about code, so it
lives in one file where it can be argued with.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

RAW_DIR = REPO / "data" / "Raw On-Board Flight Data"
TELEMETRY_DIR = REPO / "data" / "Ground Software Telemetry Data"
OUT_DIR = REPO / "data" / "Preprocessed On-Board Flight Data"
FIGURE_DIR = REPO / "assets" / "figures"
RESULTS_DIR = REPO / "analysis" / "results"

# ---- the ground station clock -------------------------------------------
#
# telemetry.py stamped every row with datetime.now().isoformat() - naive local
# time on the ground laptop, with no offset recorded. The laptop was an hour
# behind Swedish local time (it was still on UK time; on 14 Oct 2026 both
# countries were on summer time, so the gap was exactly one hour), confirmed
# by Remy, who was in the ground station.
#
# So: CSV timestamp + 1 h = Swedish local = CEST = UTC+2, hence UTC is the CSV
# timestamp minus one hour.
GROUND_CLOCK_TO_LOCAL_HOURS = 1    # add to a CSV timestamp for Swedish local
LOCAL_UTC_OFFSET_HOURS = 2         # CEST on 14 Oct 2026 (DST ended 25 Oct)
GROUND_CLOCK_TO_UTC_HOURS = GROUND_CLOCK_TO_LOCAL_HOURS - LOCAL_UTC_OFFSET_HOURS  # -1

FLIGHT_DATE = "2026-10-14"
GROUND_TEST_DATE = "2026-10-17"

# No altitude is derived anywhere in this analysis: the vessel pressure is
# reported as pressure. Altitude, when needed, comes from EuroLaunch's GPS.

# ---- record format (src/Master/storage.c) --------------------------------
REC_LEN = 20
REC_MAGIC = 0x5A
REC_KIND_FRAME, REC_KIND_MARK, REC_KIND_BOOT = 0x01, 0x02, 0x03
FLAG_SENT = 0x01

# Master rolls to a new file at this many records, so a long run spans files.
MAX_FILE_RECORDS = 200_000

# ---- timing --------------------------------------------------------------
#
# now_ms() is pdTICKS_TO_MS(xTaskGetTickCount()), so on-board timestamps
# quantise to the FreeRTOS tick. Set this to the real CONFIG_FREERTOS_HZ once
# confirmed; 100 Hz is the ESP-IDF default and the pessimistic assumption.
FREERTOS_HZ = 100
TICK_MS = 1000.0 / FREERTOS_HZ
