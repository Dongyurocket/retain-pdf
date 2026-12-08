"""Translation-agent adapters for this repository's local services.translation APIs.

The package core remains pure standard library. Runtime engine imports happen lazily
through services.translation.services.agents.translation_agent_stage after opt-in.
"""