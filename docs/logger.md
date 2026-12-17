
# Logger

Console logging with optional persistence of errors.

```python
Logger(level=logging.WARNING, color=None, error_logger=None, *, propagate=False,
       name=None, show_time=False, time_format="%Y-%m-%d %H:%M:%S", fmt=None)
```

| Parameter | Description |
|---|---|
| `level` | Minimum level shown (`logging.DEBUG`, `INFO`, ...). Default `WARNING`. |
| `color` | `None`: color only on a terminal. `True` / `False` force it. |
| `error_logger` | Default persister used when `save_to_json=True`. Any [`ErrorWriter`](architecture.md#the-errorwriter-protocol): `ErrorLogger`, `JsonlErrorLogger`, or your own. |
| `name` | Shown after the level (`[INFO] billing: ...`) and used as the record's logger name. Default: hidden (`haashi.<n>`). |
| `show_time` | Prefix each line with the local time. |
| `time_format` | `strftime` format used by `show_time`. |
| `fmt` | A full stdlib format string (`"%(asctime)s %(levelname)s %(message)s"`) that replaces the layout. |
| `propagate` | Also hand every record to the root logger's handlers. See [Bridging to stdlib logging](#bridging-to-stdlib-logging). |

Attributes: `logger.logger` (the underlying `logging.Logger`), `logger.error_logger` (default persister or `None`), `logger.propagate` (settable).

## Behavior

- **Independent.** Each instance owns a private `logging.Logger` named `haashi.<n>`; levels never affect other instances.
- **Nothing global.** The root logger is never touched, `propagate` is off by default, and instances aren't registered in Python's logger registry, so creating one per request is safe.
- **stderr.** Output goes to stderr as `[LEVEL] message` by default, or
  `2026-12-17 19:44:56 [LEVEL] name: message` with `show_time=True` and a `name`.
- **Names don't collide.** Two `Logger(name="api")` are still two independent loggers; the name is
  only a label and is never registered globally.

## Color rules

| Level | Style (via `Colors`) |
|---|---|
| DEBUG | dim cyan |
| INFO | bold blue |
| WARNING | bold yellow |
| ERROR, CRITICAL | bold red |

With `color=None`, color is used only when the stream is a terminal **and** [`NO_COLOR`](https://no-color.org) is unset. Files, pipes and CI stay plain. `color=True` forces color even if `NO_COLOR` is set; `color=False` never emits ANSI. The decision is made per record against the handler's *current* stream, and a missing or closed stream counts as "not a terminal".

## Methods

### `debug(message)`, `info(message)`, `warning(message)`

`message` may be any object (converted with `str`).

### `error(...)`

```python
logger.error(
    message="Error occurred!",
    error_logger=None,
    path=None,
    exception=None,
    save_to_json=False,
    use_script_dir=True,
    context=None,
)
```

```python
try:
    load_config()
except Exception as exc:
    logger.error("Config load failed", exception=exc, save_to_json=True, context="startup")
```

With `save_to_json=True` the exception is persisted and the console message gains a second line, `See <path> for details`, using the path the persister actually wrote.

**Persister selection**, in order: the per-call `error_logger`, then the one given to `Logger(...)`, then a default `ErrorLogger()` created on demand and cached on `logger.error_logger`.

`path` and `use_script_dir` are forwarded to the persister; see [path resolution](architecture.md#path-resolution).

**Raises** `LoggingError` if `save_to_json=True` but no `exception` was given.

### `critical(...)`

Same arguments and persistence behavior as `error()`, logged at `CRITICAL` (styled like errors, shown at every level). Default message: `"Critical error!"`. Use it for unrecoverable failures, typically right before exiting.

```python
try:
    connect_to_database()
except ConnectionError as exc:
    logger.critical("Database unreachable", exception=exc, save_to_json=True)
    raise SystemExit(1)
```

### `exception(...)`

Logs the exception currently being handled, **with traceback**, taken from `sys.exc_info()`.

```python
logger.exception(
    message="Exception occurred!",
    error_logger=None,
    save_to_json=False,
    path=None,
    use_script_dir=True,
    context=None,
)
```

> The parameter order differs from `error()` (`save_to_json` precedes `path`). Use keyword arguments.

```python
try:
    risky()
except Exception:
    logger.exception("risky() failed", save_to_json=True, context="job-42")
```

**Raises** `LoggingError` if called outside an `except` block.

### `bind(**fields)`

Returns a logger that appends `key=value` pairs to every line, for request ids, user ids, job names and
the like. It shares the original's handlers, level and error logger; the original is unchanged.

```python
log = Logger(level=logging.INFO).bind(request_id="a1b2")
log.info("charging")                      # [INFO] charging request_id=a1b2
log.bind(user=42, note="first try").info("paid")
# [INFO] paid request_id=a1b2 user=42 note="first try"
```

- Binding again merges with (and can override) the fields already bound. `logger.fields` returns a copy.
- Values that are empty or contain spaces, `"` or `=` are quoted.
- The fields are on each record as `record.fields` (a dict), so `caplog` and your own handlers can read them.
- A bound `context` is the default `context` when an error is persisted (`save_to_json=True`) and for
  [`ErrorLogHandler`](error-logging.md#as-a-standard-logginghandler). An explicit `context=` still wins.

## Using a custom persister

```python
from haashi.utility import Logger, JsonlErrorLogger

logger = Logger(error_logger=JsonlErrorLogger("/var/log/myapp"))
logger.error("failed", exception=exc, save_to_json=True)   # -> /var/log/myapp/errors_log.jsonl
```

Custom class: implement `log_error(exception, context=None, path=None, use_script_dir=True) -> Path`.

## Bridging to stdlib logging

By default a `Logger` is sealed off: its records never reach the root logger. With `propagate=True` (or
`logger.propagate = True` later) every record that passes the logger's own level is also handed to the
root logger's handlers, exactly like a logger from `logging.getLogger`. Use it to:

- assert on records with pytest's `caplog`;
- send records to handlers you set up with `logging.basicConfig(...)`, a log shipper, or an
  [`ErrorLogHandler`](error-logging.md#as-a-standard-logginghandler) on the root.

The console output is unchanged. If the root also has a console handler (e.g. after `basicConfig()`), each
record is printed twice; that is the stdlib's behaviour too. The logger is still not registered in
`logging`'s global registry.

## Testing

With `propagate=True`, use `caplog` (`caplog.records`, `caplog.text`). Otherwise `Logger` writes to
stderr, so use `capsys` (`capsys.readouterr().err`). Output is uncolored under pytest because stderr isn't a TTY. Force with `color=True` to assert on ANSI output.
