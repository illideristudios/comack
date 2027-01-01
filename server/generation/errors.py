"""Errors raised by the plugin core."""
from difflib import get_close_matches


class PluginNotFound(LookupError):
    """No plugin of that name is installed for the stage. The message lists what is."""

    def __init__(self, stage: str, name: str, choices: list[str]):
        self.stage = stage
        self.name = name
        self.choices = list(choices)
        matches = get_close_matches(name, self.choices, n=1)
        self.suggestion = matches[0] if matches else None
        hint = f" Did you mean {self.suggestion!r}?" if self.suggestion else ""
        super().__init__(
            f"No {stage} plugin named {name!r}. Available: {', '.join(self.choices) or '(none)'}.{hint}")
