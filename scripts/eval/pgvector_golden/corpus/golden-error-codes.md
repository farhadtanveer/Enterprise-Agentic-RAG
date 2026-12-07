# Error Codes — Monitoring Devices (English)

Field devices of the monitoring program report the following error
codes on the display and via Modbus:

E-101 SENSOR TIMEOUT — the device received no valid reading from the
sensor within 10 seconds. Remedy: check the sensor cable and the M12
connector, then power-cycle the device.

E-202 CALIBRATION DRIFT — the reading deviates from the reference by
more than the allowed tolerance for 60 minutes. Remedy: schedule a
calibration check against the reference block; replace the sensor if
the drift repeats within 30 days.

E-305 POWER FAULT — supply voltage outside 20–28 V DC. Remedy: inspect
the power supply unit and the wiring; do not bypass the fuse.
