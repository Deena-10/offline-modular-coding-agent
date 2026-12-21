# Module: Order checkout
## Goal
Compute order totals and discount summaries for a populated ShoppingCart.
## Files
- create: src/bench/order_checkout.py
- tests: tests/test_order_checkout.py
## Allowed imports
- dataclasses, typing, bench.catalog_item, bench.shopping_cart
## Interfaces
- class OrderSummary(total_items: int, subtotal_cents: int, discount_cents: int, total_cents: int)
- def checkout_cart(cart: ShoppingCart, discount_percent: int = 0) -> OrderSummary
## Depends on
- 01_catalog_item
- 02_shopping_cart
## Acceptance criteria
- checkout_cart raises ValueError if cart.item_count() == 0
- checkout_cart raises ValueError if discount_percent < 0 or discount_percent > 90
- discount_cents is integer floor (subtotal_cents * discount_percent) // 100 and total_cents is subtotal_cents - discount_cents
- OrderSummary stores total_items, subtotal_cents, discount_cents, and total_cents
## Examples
- checkout_cart(cart_with_subtotal_1000_and_2_items, discount_percent=10) -> OrderSummary(total_items=2, subtotal_cents=1000, discount_cents=100, total_cents=900)
- checkout_cart(cart_with_subtotal_500_and_1_item, discount_percent=0) -> OrderSummary(total_items=1, subtotal_cents=500, discount_cents=0, total_cents=500)
- checkout_cart(empty_cart) -> raises ValueError
- checkout_cart(cart_with_1_item, discount_percent=95) -> raises ValueError
