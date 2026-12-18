# Module: Invoice calculator
## Goal
Split invoice line-item model and total calculation across two cooperating files.
## Files
- create: src/bench/invoice_models.py
- create: src/bench/invoice_calc.py
- tests: tests/test_invoice_calc.py
## Allowed imports
- dataclasses, decimal, typing
## Interfaces
- in src/bench/invoice_models.py: class LineItem(description: str, quantity: int, unit_price: Decimal)
- in src/bench/invoice_calc.py: def calculate_subtotal(items: list[LineItem]) -> Decimal
- in src/bench/invoice_calc.py: def calculate_total(items: list[LineItem], tax_rate: Decimal = Decimal("0")) -> Decimal
## Depends on
- (none)
## Acceptance criteria
- LineItem raises ValueError if quantity <= 0 or unit_price < 0
- calculate_subtotal returns Decimal("0.00") for empty list and sum of quantity * unit_price quantized to 0.01
- calculate_total raises ValueError if tax_rate < 0 or tax_rate > 1, otherwise returns subtotal * (1 + tax_rate) quantized to 0.01
## Examples
- calculate_subtotal([]) -> Decimal("0.00")
- calculate_subtotal([LineItem("pen", 2, Decimal("1.50"))]) -> Decimal("3.00")
- calculate_total([LineItem("pen", 2, Decimal("1.50"))], Decimal("0.10")) -> Decimal("3.30")
- LineItem("pen", 0, Decimal("1.00")) -> raises ValueError
- calculate_total([], Decimal("1.5")) -> raises ValueError
