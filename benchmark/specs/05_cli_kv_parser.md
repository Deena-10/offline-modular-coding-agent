# Module: CLI key-value parser
## Goal
Parse CLI KEY=VALUE pairs and --flag arguments into structured dictionaries.
## Files
- create: src/bench/cli_kv_parser.py
- tests: tests/test_cli_kv_parser.py
## Allowed imports
- dataclasses, typing
## Interfaces
- class ParseError(ValueError)
- class ParsedArgs(flags: set[str], params: dict[str, str], positional: list[str])
- def parse_cli_args(args: list[str]) -> ParsedArgs
## Depends on
- (none)
## Acceptance criteria
- "--verbose" adds "verbose" to flags
- "host=localhost" sets params["host"] = "localhost"
- "=bad" or "key=" raises ParseError
- plain tokens without "--" or "=" go into positional in order
## Examples
- parse_cli_args(["--verbose", "host=localhost", "run"]) -> ParsedArgs(flags={"verbose"}, params={"host": "localhost"}, positional=["run"])
- parse_cli_args(["=bad"]) -> raises ParseError
- parse_cli_args(["key="]) -> raises ParseError
- parse_cli_args([]) -> ParsedArgs(flags=set(), params={}, positional=[])
