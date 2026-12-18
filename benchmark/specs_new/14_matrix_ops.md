# Module: Matrix operations
## Goal
Provide 2D numeric matrix transpose and multiplication with dimension checks.
## Files
- create: src/bench/matrix_ops.py
- tests: tests/test_matrix_ops.py
## Allowed imports
- typing
## Interfaces
- def transpose(matrix: list[list[float]]) -> list[list[float]]
- def matrix_multiply(a: list[list[float]], b: list[list[float]]) -> list[list[float]]
## Depends on
- (none)
## Acceptance criteria
- transpose swaps rows and columns for rectangular matrices and raises ValueError on empty or ragged rows
- matrix_multiply multiplies compatible matrices and raises ValueError when columns of a != rows of b or matrices are empty/ragged
## Examples
- transpose([[1, 2, 3], [4, 5, 6]]) -> [[1, 4], [2, 5], [3, 6]]
- transpose([]) -> raises ValueError
- matrix_multiply([[1, 2], [3, 4]], [[5, 6], [7, 8]]) -> [[19, 22], [43, 50]]
- matrix_multiply([[1, 2]], [[1, 2]]) -> raises ValueError
