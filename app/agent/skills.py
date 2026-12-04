"""Skill loader.

Read the name and description of every skills/*/SKILL.md. Show the model only the skills its role allows. The load_skill tool returns the full text of one skill after checking permission. A skill gives no permission: its required tools must already be allowed.
Example: "make a brief for client X" makes the model call load_skill("client-brief").
"""
