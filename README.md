# Results

Project HELIA results for the BEXUS 39 flight.
This repository contains on-board filght data, telemetry data, and analysis to draw conclusions regarding the success/failure of the experiment's performance.

## List of Contents

1. [Summary](#summary)
2. [Structure](#structure)
3. [Electronics / Flight Software](#electronics--flight-software)
    - [Power System](#power-system)
    - [Instrumentation](#instrumentation)
    - [Iris Shutter](#iris-shutter-system)
    - [Photonics](#photonics)
    - [OBDH/TTC](#obdhttc)
    - [Thermals](#thermals)
4. [Ground Software](#ground-software)
5. [Biology](#biology)
6. [Data Analysis](#data-analysis)
    - [Data for subsystem teams](#data-for-subsystem-teams)
7. [Contributions](#contributions)

## Summary

## Structure

### Pressure Loss

Right after launch, pressure loss was noticed through the ground station interface.
Pressure loss continued at a rate of XX, roughly aligning with altitude.
As pressure is exponential, eventually the pressure loss stabilitied at XX before the balloon was cut and pressure rose as the gondola lowered into the altitude.

![Vessel pressure through the flight](assets/figures/instrumentation_pressure.png)

*Background shading: blue = ascent, green = float, pink = descent (from the rate of change of vessel pressure). Hatched grey = Master power cycles, when nothing was logged.*

The source of the pressure loss is currently known.

### Structural Integrity

After the gondola landed, the structure remained intacted and unscathed.
The internal structure was not damaged and still held all electrical components and flasks together.

TODO: Photo

### Thermal Insultation

The thermal insultation, a combination of space therm within the structure, styrofoam on the outside of the structure, and an air gap between the internal and external iris window held up extremely well.
Heaters were turned off at XX and remained off for YY.
During this time, heat loss through the structure was ZZ.

![Thermal zone temperatures](assets/figures/thermal_zones.png)

![Heater duty cycle](assets/figures/thermal_heaters.png)

*Background shading: blue = ascent, green = float, pink = descent (from the rate of change of vessel pressure). Hatched grey = Master power cycles, when nothing was logged.*

TODO: heat loss graph (heaters-off stretches are in [`thermal.csv`](/data/Subsystem%20Data/flight/thermal.csv))

During ascent and descent heaters were on to adapt the experiment to the change in altitude (higher pressure allows for greater heat exchange).
By using the vessel pressure (rather than an altitude derived from it) to place each reading in the flight, the performance of the thermal insultation can be evaluated in the higher-pressure parts of ascent and descent, by using temperature data while active thermal control was turned off:

TODO

### Iris Shutter

A 3D printed (PLA) iris shutter was used in the final experiment launch.
During testing the shutter experienced gear slipping, which could be reduced by providing light pressure to the side of the mechanism to ensure the gear teeth connect. During flight, this was provided by the external structure.

TODO: video of the iris mechanism moving during pre-flight testing.

However, during the flight opening / closing the shutter did not show a significant difference in photodiode readings.
Therefore it is likely that the shutter did not fully open during flight and remained closed.

![Iris commands against the light sensors](assets/figures/mechanisms_iris_light.png)

*Vertical lines: iris open (blue), close (red) and run-cycle (purple) commands as they went out on the CAN bus. Bottom: the iris state machine. There is no position feedback, so this shows what was commanded, not where the shutter was. Every command, with the time each move took, is in [`commands.csv`](/data/Subsystem%20Data/flight/commands.csv).*

## Electronics / Flight Software

### Power System

Performed nominally.

![EPS bus current](assets/figures/eps_current.png)

![EPS board temperature](assets/figures/eps_temperature.png)

### Instrumentation

Sensors that worked and didn't work.

Vessel pressure is plotted under [Pressure Loss](#pressure-loss). It is reported as pressure only; no altitude is derived from it.

### Iris Shutter System

Iris shutter implementation.
Mechanical issues.
Lack of motor feedback -> using photonics data to determine state.

### Photonics

Photonics readings during testing, during flight, and during the ground test.

![Flask photodiodes](assets/figures/photonics_flasks.png)

![UV sensors](assets/figures/photonics_uv.png)

![Mean photodiode level](assets/figures/photonics_mean.png)

### OBDH/TTC

Second SD card was cut, data still survived on a single sd card.
CAN Bus thermal issues. CAN Bus performance.
Subsystem heartbeats and uptime (photonics failure?).
Requested power cycling.

![Subsystem liveness](assets/figures/obdh_liveness.png)

*Which nodes Master could hear, from the `alive_mask` in its FLIGHT frame.*

### Thermals

Thermal control issues.
Rate of performance for flasks that worked.

Zone temperatures and heater duty are plotted under [Thermal Insultation](#thermal-insultation). Flasks 4 to 6 also had a second thermistor, read by the Mechanisms board:

![Mechanisms board thermistors](assets/figures/mechanisms_temps.png)

## Ground Software

Manual overriding.
Issues with E link outage.

Every command sent during the flight, with its ACK, how long it took to take effect, and when the ground station saw it, is in [`commands.csv`](/data/Subsystem%20Data/flight/commands.csv). E-link outages, and whether the on-board log covered them, are in [`data_gaps.csv`](/data/Subsystem%20Data/flight/data_gaps.csv).

## Biology

The cells used in the final flight were XX, genetically modified yeast cells to show bioluminescence.
Despite depressurisation, the cells survived.

TODO: photos of cells before and after launch

## Data Analysis

All data is stored within `data/`, all analysis scripts are stored in `analysis/`, and photos/videos are stored in `assets/`.

### A note about the data

A new log file is created upon start up, so multiple log files store the on-board flight data.
After 200,000 entries a new log file would also be created to reduce the likelihood of crashing.

The downlink telemetry data is also available, though due to E-link outages it isn't complete.
It is used as a secondary, incomplete source of truth.

Finally, not all data in the folders are flight data, some are from testing, and some are from the post flight ground test:

- True flight data is contained within files `HELIA423.LOG` to `HELIA428.LOG` (on-board runs `run99` to `run102`).
- True telemetry flight data is contained within `telemetry_20261014_111634.csv`.
- Post-flight ground test data is contained within `HELIA453.LOG` and `HELIA454.LOG` (`run127`), with telemetry in `telemetry_20261017_130511.csv`.

**Raw on-board flight data is in a binary format designed for efficiency, allowing the OBDH to write directly to the file rather than running string manipulation operations before every write. This data is not human readable and must be preprocessed. A script to preprocess the data and the preprocessed flight data are provided in this repository already, the original binary data is still available for archival reasons.**

Data folders are:

- [Ground Software Telemetry Data](/data/Ground%20Software%20Telemetry%20Data/): contains all data that was downlinked to the ground station during flight and ground tests.
- [Preprocessed On-Board Flight Data](/data/Preprocessed%20On-Board%20Flight%20Data/): contains all preprocessed flight data, converted to human readable strings rather than binary CAN frames.
- [Raw On-Board Flight Data](/data/Raw%20On-Board%20Flight%20Data/): contains all binary flight data written during flight.
- [Subsystem Data](/data/Subsystem%20Data/): one CSV per subsystem team, for the flight and the ground test (see below).

### Preprocessing

### Analysis by Subsystem

### Main Analysis Script

`python3 analysis/main.py` computes every number in `analysis/results/` and redraws every figure in `assets/figures/`.

### Data for subsystem teams

`python3 analysis/export_subsystems.py` writes [`data/Subsystem Data/`](/data/Subsystem%20Data/): plain CSVs, one per team, on a one-second grid, so the data can be used without decoding anything. Its [README](/data/Subsystem%20Data/README.md) says which file is whose and what to watch out for, and `DATA_DICTIONARY.csv` gives every column's unit and source.

| File | For |
| --- | --- |
| `biology_flasks.csv` | Biology: per-flask temperature, heater, photodiodes, and the vessel environment |
| `power_eps.csv` | Electrical: bus current, shunt voltage, board temperature |
| `instrumentation.csv` | Electrical: vessel pressure, humidity, CO2, sensor presence |
| `thermal.csv` | Thermal: every heater zone, setpoint, duty and fault flag, plus all board thermistors |
| `mechanisms_iris.csv` | Mechanisms: iris state machine and ambient heater gates |
| `photonics.csv` | Photonics: 24 photodiodes and both UV sensors |
| `obdh_ttc.csv` | OBDH/TTC: Master status, flight phase, node liveness, heartbeats and health |
| `commands.csv` | Everyone: every command, its ACK, its effect, and the latency of each step |
| `events.csv`, `parameters.csv` | Everyone: node events and parameter readbacks, decoded |
| `data_gaps.csv` | OBDH/TTC and ground: power cycles and E-link outages |

## Contributions

Results were gathered from all subsystems through the CAN Bus.
These results were stored on an SD Card on the OBDH/TTC (Master) board.
After the flight, the SD card was taken and data was copied on the ground support laptop.

All data analysis was handled by Remy, including the conclusions drawn from the data.
