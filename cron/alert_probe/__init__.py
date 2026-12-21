"""Delivery-only cron probes.

model validates requests; journal owns durable reservations and receipts;
service submits/reads/acknowledges probes; delivery uses cron's resolved live route;
cli exposes the candidate without changing normal job execution.
"""
