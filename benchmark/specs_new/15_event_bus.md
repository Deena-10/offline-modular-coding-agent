# Module: Event bus
## Goal
Implement a lightweight synchronous publish-subscribe event bus.
## Files
- create: src/bench/event_bus.py
- tests: tests/test_event_bus.py
## Allowed imports
- collections, typing
## Interfaces
- class EventBus with subscribe(topic: str, handler: Callable[[Any], None]) -> None, unsubscribe(topic: str, handler: Callable[[Any], None]) -> bool, publish(topic: str, payload: Any) -> int
## Depends on
- (none)
## Acceptance criteria
- subscribe registers handler for topic without adding duplicate identical handler references
- publish invokes all handlers subscribed to topic in registration order and returns the count invoked
- unsubscribe removes handler and returns True if removed, False if not found
