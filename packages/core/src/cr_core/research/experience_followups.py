"""Bound model-generated questions carried by preparation report actions."""

import re

FOLLOWUP_PREFIX = "经历追问："


def followup_prompt(action: str) -> str | None:
    if not action.startswith(FOLLOWUP_PREFIX):
        return None
    prompt = action.removeprefix(FOLLOWUP_PREFIX).strip()
    if (
        1 <= len(prompt) <= 200
        and prompt.endswith(("？", "?"))
        and not re.search(
            r"[\x00-\x1f]|https?://|-----BEGIN .*PRIVATE KEY|\bsk-[A-Za-z0-9]{20,}",
            prompt,
            re.I,
        )
    ):
        return prompt
    return None
