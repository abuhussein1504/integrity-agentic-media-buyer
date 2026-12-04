"""Tables users, user_identities, invites.
users: id, tenant_id, full_name, email, role_key, language, timezone, preferences (JSON), consented_at, is_active.
user_identities: id, user_id, channel, external_user_id (unique).
invites: id, user_id, code_hash, expires_at, used_at.
"""
