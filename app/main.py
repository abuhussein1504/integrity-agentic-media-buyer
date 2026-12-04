"""Program entry point.

Load settings, set up logging, connect to the database, check that skills, SOULs and role files are valid, then start the Telegram bot and the scheduler in one process. Refuse to start if a required secret is missing.
"""
