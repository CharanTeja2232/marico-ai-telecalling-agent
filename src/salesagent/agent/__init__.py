"""The conversation core: stages, tools, prompts, templates and confirmation checks.

Framework-free on purpose (ADR-002): the text runner, the scenario simulator and the
voice bridge all drive `Conversation`, so business behaviour is identical in each.
"""
