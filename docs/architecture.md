# Architecture

One Python app, one PostgreSQL database, one agent. One process runs the Telegram bot and the scheduler. The model decides which allowed skill and tool to use and writes the text. Code decides permissions, schedules and files.
