# Onboarding Checklist — New Hardware (English)

Steps for commissioning replacement hardware in the monitoring
network. Perform in order; do not skip the asset registration.

1. Register the asset: scan the manufacturer barcode into the CMMS and
   assign the PKM asset tag (format PKM-AS-<year>-<seq>).
2. Record the location (plant, line, panel number) and the responsible
   maintenance team.
3. Flash the current firmware image from the internal update server.
4. Run the self-test, then attach the device to the monitoring VLAN and
   confirm it reports in the dashboard.

Step 1 is mandatory before power-on: an unregistered device cannot
raise tickets and will be silently ignored by the dashboard.
