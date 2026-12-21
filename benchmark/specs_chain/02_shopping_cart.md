# Module: Shopping cart
## Goal
Implement a ShoppingCart that manages Product lines from the catalog module.
## Files
- create: src/bench/shopping_cart.py
- tests: tests/test_shopping_cart.py
## Allowed imports
- dataclasses, typing, bench.catalog_item
## Interfaces
- class CartLine(product: Product, quantity: int)
- class ShoppingCart with add_item(product: Product, quantity: int = 1) -> None, remove_item(sku: str) -> bool, subtotal_cents() -> int, item_count() -> int
## Depends on
- 01_catalog_item
## Acceptance criteria
- add_item raises ValueError if quantity <= 0
- add_item merges quantities when adding a Product with a sku already in the cart
- remove_item removes the item by sku and returns True if present, False otherwise
- subtotal_cents returns sum(product.price_cents * quantity) and item_count returns total quantity
## Examples
- cart.add_item(Product("A1", "Pen", 200), 2); cart.add_item(Product("A1", "Pen", 200), 1); cart.item_count() -> 3
- cart.subtotal_cents() for 2x Product("A1", "Pen", 200) and 1x Product("B2", "Book", 500) -> 900
- cart.remove_item("A1") -> True; cart.remove_item("A1") -> False
- cart.add_item(Product("A1", "Pen", 200), 0) -> raises ValueError
