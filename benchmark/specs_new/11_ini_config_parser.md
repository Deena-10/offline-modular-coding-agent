# Module: INI config parser
## Goal
Parse simple INI configuration text into sections and key-value string dictionaries.
## Files
- create: src/bench/ini_parser.py
- tests: tests/test_ini_parser.py
## Allowed imports
- typing
## Interfaces
- class IniParseError(ValueError)
- def parse_ini(text: str) -> dict[str, dict[str, str]]
## Depends on
- (none)
## Acceptance criteria
- blank lines and lines starting with "#" or ";" are ignored
- "[section]" starts or selects a section name (stripped)
- "key = value" stores stripped key and stripped value under the current section
- a key=value line before any section header raises IniParseError
- a malformed line without "=" (and not a section header) raises IniParseError
## Examples
- parse_ini("[db]\nhost = localhost\nport = 5432\n") -> {"db": {"host": "localhost", "port": "5432"}}
- parse_ini("# comment\n; note\n\n[app]\nname=demo\n") -> {"app": {"name": "demo"}}
- parse_ini("key = value\n") -> raises IniParseError
- parse_ini("[app]\nbadline\n") -> raises IniParseError
