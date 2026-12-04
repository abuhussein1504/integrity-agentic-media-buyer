"""Tables customers, customer_access, contacts, interactions.
customers: id, tenant_id, external_id (unique per tenant), name, industry, status, goals, target_audience, offerings, brand_rules, website, created_at.
customer_access: user_id, customer_id, level.
contacts: id, customer_id, full_name, job_title, email, phone, preferred_language.
interactions: id, customer_id, staff_user_id, type, happened_at, summary.
"""
