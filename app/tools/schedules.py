"""Tools: create_schedule, list_schedules, stop_schedule.

create_schedule(job_type, time, timezone): for example the daily report at 09:00. A user manages only their own schedules. The minimum interval comes from config/limits.yaml.
list_schedules(): the user's schedules.
stop_schedule(schedule_id): stops one of the user's schedules.
"""
