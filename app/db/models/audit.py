"""Tables audit_log, usage_log.
audit_log: id, user_id, action, target, details (JSON), created_at (append only).
usage_log: id, user_id, provider, input_tokens, output_tokens, cost, created_at.
"""
