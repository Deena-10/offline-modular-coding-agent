# Module: FilterList Component
Language: react
## Goal
Build a `FilterList` component with a search input that filters a list of items case-insensitively.
## Files
- create: src/FilterList.tsx
- tests: tests/FilterList.test.tsx
## Allowed imports
- react
- vitest
- @testing-library/react
## Interfaces
- export function FilterList(props: { items: string[] }): JSX.Element
## Depends on
- (none)
## Acceptance criteria
- Renders a text `<input placeholder="Filter..." />` and an `<ul>` of `<li>` items matching the query (case-insensitive substring).
- If no items match, renders `<p>No matches</p>`.
## Examples
- items=["Apple","Banana","Apricot"], query="" -> 3 items shown
- type "ap" -> "Apple" and "Apricot" shown (2 items)
- type "xyz" -> text "No matches" shown
