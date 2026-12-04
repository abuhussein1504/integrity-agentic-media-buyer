"""Tables schedules, job_runs.
schedules: id, owner_id, job_type, rule, timezone, is_active, created_at.
job_runs: id, schedule_id, period_key, status, error, started_at (schedule_id plus period_key is unique).
"""
