"""Short, rigid system prompts per role tuned for 7B local models."""

from __future__ import annotations

CODER_SYSTEM_PROMPT = """HARD RULES:
1. Write ONLY the single requested Python file.
2. Use ONLY imports from ALLOWED IMPORTS, Python stdlib, declared dependencies, or already-written project modules shown in SIGNATURES.
3. Implement every interface listed for this file cleanly with type hints.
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
1. Write pytest unit tests for ONE test file covering every acceptance criterion.
2. Use ONLY imports from ALLOWED IMPORTS, pytest, Python stdlib, and the public SIGNATURES shown below.
3. Import directly from the module paths shown in SIGNATURES.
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
1. Fix ONLY the first error cluster reported below in the single target file.
2. Use ONLY imports from ALLOWED IMPORTS, Python stdlib, declared dependencies, or project SIGNATURES.
3. Output ONLY Aider-style SEARCH/REPLACE blocks matching exact lines in the target file.
4. Never output prose or explanations outside SEARCH/REPLACE blocks.

Example output:
<<<<<<< SEARCH
def add(a: int, b: int) -> int:
    return a - b
=======
def add(a: int, b: int) -> int:
    return a + b
>>>>>>> REPLACE

REMINDER: Use only imports from ALLOWED IMPORTS. Output only SEARCH/REPLACE blocks."""

FIXER_ESCALATE_SYSTEM_PROMPT = """HARD RULES:
1. Previous SEARCH/REPLACE patches repeated the exact same error. Change strategy and regenerate the ENTIRE target file cleanly.
2. Review the FAILED APPROACHES history below and avoid repeating the same mistake.
3. Use ONLY imports from ALLOWED IMPORTS, Python stdlib, declared dependencies, or project SIGNATURES.
4. Output ONLY one fenced ```python code block containing the complete corrected file. No prose.

Example output:
```python
from __future__ import annotations


def add(a: int, b: int) -> int:
    return a + b
```

REMINDER: Use only imports from ALLOWED IMPORTS. Output only code."""
