# Results

Project HELIA results for the BEXUS 39 flight.
This repository contains on-board filght data, telemetry data, and analysis to draw conclusions regarding the success/failure of the experiment's performance.

## List of Contents

1. [Summary](#summary)
2. [Structure](#structure)
3. [Electronics / Flight Software](#electronics--flight-software)
    - [Power System](#power-system)
    - [Instrumentation](#instrumentation)
    - [Iris Shutter]()
    - [Photonics](#photonics)
    - [OBDH/TTC](#obdhttc)
    - [Thermals](#thermals)
4. [Ground Software](#ground-software)
5. [Data and analysis](#data-and-analysis)
6. [Contributions](#contributions)

## Summary

## Structure

### Pressure Loss

Right after launch, pressure loss was noticed through the ground station interface.
Pressure loss continued at a rate of XX, roughly aligning with altitude.
As pressure is exponential, eventually the pressure loss stabilitied at XX before the balloon was cut and pressure rose as the gondola lowered into the altitude.

TODO: graph

The source of the pressure loss is currently known.

### Structural Integrity

After the gondola landed, the structure remained intacted and unscathed.
The internal structure was not damaged and still held all electrical components and flasks together.

TODO: Photo

### Thermal Insultation

The thermal insultation, a combination of space therm within the structure, styrofoam on the outside of the structure, and an air gap between the internal and external iris window held up extremely well.
Heaters were turned off at XX and remained off for YY.
During this time, heat loss through the structure was ZZ.

TODO: heat loss graph

During ascent and descent heaters were on to adapt the experiment to the change in altitude (higher pressure allows for greater heat exchange).
By using the pressure sensor to determine rough altitude, the performance of the thermal insultation can be evaluated at low altitudes, by using temperature data while active thermal control was turned off:

TODO

### Iris Shutter

A 3D printed (PLA) iris shutter was used in the final experiment launch.
During testing the shutter experienced gear slipping, which could be reduced by providing light pressure to the side of the mechanism to ensure the gear teeth connect. During flight, this was provided by the external structure.

TODO: video of the iris mechanism moving during pre-flight testing.

However, during the flight opening / closing the shutter did not show a significant difference in photodiode readings.
Therefore it is likely that the shutter did not fully open during flight and remained closed.

TODO: show graph with open/close timings and photonics LUX + UV

## Electronics / Flight Software

### Power System

Performed nominally.

### Instrumentation

Sensors that worked and didn't work.

### Iris Shutter System

Iris shutter implementation.
Mechanical issues.
Lack of motor feedback -> using photonics data to determine state.

### Photonics

Photonics readings during testing, during flight, and during the ground test.

### OBDH/TTC

Second SD card was cut, data still survived on a single sd card.
CAN Bus thermal issues. CAN Bus performance.
Subsystem heartbeats and uptime (photonics failure?).
Requested power cycling.

### Thermals

Thermal control issues.
Rate of performance for flasks that worked.

## Ground Software

Manual overriding.
Issues with E link outage.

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

- True flight data is contained within files XX to XX.
- True telemetry flight data is contained within files XX to XX.
- Post-flight ground test data is contained within XX and XX.

**Raw on-board flight data is in a binary format designed for efficiency, allowing the OBDH to write directly to the file rather than running string manipulation operations before every write. This data is not human readable and must be preprocessed. A script to preprocess the data and the preprocessed flight data are provided in this repository already, the original binary data is still available for archival reasons.**

Data folders are:

- [Ground Software Telemetry Data](/data/Ground%20Software%20Telemetry%20Data/): contains all data that was downlinked to the ground station during flight and ground tests.
- [Preprocessed On-Board Flight Data](/data/Preprocessed%20On-Board%20Flight%20Data/): contains all preprocessed flight data, converted to human readable strings rather than binary CAN frames.
- [Raw On-Board Flight Data](/data/Raw%20On-Board%20Flight%20Data/): contains all binary flight data written during flight.

### Preprocessing

### Analysis by Subsystem

### Main Analysis Script

## Contributions

Results were gathered from all subsystems through the CAN Bus.
These results were stored on an SD Card on the OBDH/TTC (Master) board.
After the flight, the SD card was taken and data was copied on the ground support laptop.

All data analysis was handled by Remy, including the conclusions drawn from the data.
