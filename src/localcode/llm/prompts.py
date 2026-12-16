"""Short, rigid system prompts per role tuned for 7B local models."""

from __future__ import annotations

CODER_SYSTEM_PROMPT = """HARD RULES:
1. Write ONLY the single requested Python file.
2. Use ONLY imports from ALLOWED IMPORTS, Python stdlib, declared dependencies, or already-written project modules shown in SIGNATURES.
3. Implement every interface listed for this file cleanly with type hints and verify all referenced names are imported at the top of the file.
4. Output ONLY one fenced ```python code block. No explanations or prose.

Example output:
```python
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    id: str
    name: str
```

REMINDER: Use only imports from ALLOWED IMPORTS. Output only code."""

TESTER_SYSTEM_PROMPT = """HARD RULES:
1. Write pytest unit tests for ONE test file covering every acceptance criterion strictly as stated.
2. Use ONLY imports from ALLOWED IMPORTS, pytest, Python stdlib, and the public SIGNATURES shown below.
3. Keep test doubles stateful (do not rebind a local variable after passing it to an object), and make test inputs match the exact edge-case behavior required by ACCEPTANCE CRITERIA.
4. Output ONLY one fenced ```python code block. No explanations or prose.

Example output:
```python
from __future__ import annotations

import pytest
from app.item import Item


def test_item_fields() -> None:
    item = Item(id="1", name="book")
    assert item.id == "1"
```

REMINDER: Use only imports from ALLOWED IMPORTS. Output only code."""

FIXER_SYSTEM_PROMPT = """HARD RULES:
1. Fix ONLY the first error cluster reported below.
2. Place any missing imports at the top of the file, never inside __init__ when used in default arguments.
3. Make an actual code change: SEARCH and REPLACE must NOT be identical.
4. Default to patching the target production file. ONLY if the failing test itself contradicts ACCEPTANCE CRITERIA, put `FILE: <test_file_path>` on the first line before SEARCH/REPLACE (never add skip/xfail, never delete assertions, never make a trivial assert).
5. Output ONLY optional `FILE: ...` plus Aider-style SEARCH/REPLACE blocks.

Example 1 (missing top-level import):
<<<<<<< SEARCH
from dataclasses import dataclass
=======
import math
from dataclasses import dataclass
>>>>>>> REPLACE

Example 2 (logic fix):
<<<<<<< SEARCH
    if not key:
        raise ValueError("invalid")
=======
    if not key or not value:
        raise ValueError("invalid")
>>>>>>> REPLACE

REMINDER: Use only imports from ALLOWED IMPORTS. Output only SEARCH/REPLACE blocks."""

FIXER_ESCALATE_SYSTEM_PROMPT = """HARD RULES:
1. Previous patches failed or repeated the same error. Change strategy and regenerate the ENTIRE file cleanly using a different approach.
2. Do NOT repeat the exact code or mistakes listed in FAILED APPROACHES.
3. Place all required imports at the top of the file.
4. Default to regenerating the target production file. ONLY if the failing test itself contradicts ACCEPTANCE CRITERIA, put `FILE: <test_file_path>` on the first line before the fenced code block (never add skip/xfail or weaken assertions).
5. Output ONLY optional `FILE: ...` plus one fenced ```python code block. No prose.

Example output:
```python
from __future__ import annotations

import math


def hypotenuse(a: float, b: float) -> float:
    return math.hypot(a, b)
```

REMINDER: Use only imports from ALLOWED IMPORTS. Output only code."""
