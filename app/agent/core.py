"""Creates the agent and runs the agent loop.

Loop: send the context and the allowed tools to the model; if it asks for a tool, check and run it and return the result; repeat until a final answer or a limit. Pydantic AI runs the loop.

Used by Telegram messages and by the daily report job, so the same permissions always apply. On failure it says so and never claims an action succeeded.
"""
