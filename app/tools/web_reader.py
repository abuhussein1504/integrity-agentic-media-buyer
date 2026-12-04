"""Tool: read_webpage.

read_webpage(url): reads one public page and returns clean text with its link and time. Uses security/url_safety.py and integrations/web_fetch.py. If a page is blocked, needs a login or is empty, it says so. It never tries to get around a block.
"""
