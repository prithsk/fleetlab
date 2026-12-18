"""fleetlab: a home battery fleet, end to end.

Two halves that share one battery model:
  telemetry.py  simulated gateways -> faults -> dedup ingest -> rollups
  dispatch.py   ERCOT prices -> four strategies -> one simulator -> revenue
Every number in the report comes with a check in checks.py.
"""
