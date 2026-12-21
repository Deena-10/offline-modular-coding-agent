# Module: Catalog item
## Goal
Define an immutable Product catalog item dataclass with basic input validation.
## Files
- create: src/bench/catalog_item.py
- tests: tests/test_catalog_item.py
## Allowed imports
- dataclasses, typing
## Interfaces
- class Product(sku: str, name: str, price_cents: int)
## Depends on
- (none)
## Acceptance criteria
- Product is a dataclass storing sku (str), name (str), and price_cents (int)
- Raises ValueError if sku or name is empty or whitespace-only
- Raises ValueError if price_cents <= 0
## Examples
- Product(sku="A1", name="Widget", price_cents=500) -> Product(sku="A1", name="Widget", price_cents=500)
- Product(sku="", name="Widget", price_cents=500) -> raises ValueError
- Product(sku="A1", name="   ", price_cents=500) -> raises ValueError
- Product(sku="A1", name="Widget", price_cents=0) -> raises ValueError
