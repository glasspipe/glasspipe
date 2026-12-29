# Changelog

What changed in each version of the `glasspipe` package, newest first.

## Next version (not released yet)

**Upgrade if you share runs.** In 0.2.0, secrets inside error messages, names and extra details were uploaded without being hidden, and the preview didn't show the error messages or extra details.

### Sharing

- Everything you or your AI library wrote into a run is now checked for secrets, including error messages, names and details.
- The preview shows exactly what will be sent. If the run changes after you looked, nothing is sent and you are asked to look again.
- More secrets are found, such as anything saved under a name like `access_token` or `client_secret`.
- A mistake in `GLASSPIPE_REDACT_PATTERNS` now stops the share with a clear message. Before, your own rules were silently skipped.

### Recording

- `@trace` works on `async` functions and on functions that use `yield`. Steps that run at the same time, and work done in threads, end up in the right run.
- Streamed answers are recorded in full, with the time until the first piece arrived.
- **One change to what is sent:** when you stream from OpenAI's `chat.completions`, GlassPipe now also asks OpenAI for the token counts (`stream_options: {"include_usage": true}`), because they aren't sent otherwise. Your program doesn't see the extra data. This only happens inside a `@trace` function, only for calls to OpenAI itself (not other services that use its library), and only if you didn't set `include_usage` yourself.
- OpenAI's `responses` and the async OpenAI and Anthropic clients are recorded too.
- You can see which tools a model asked for and what it passed to them, plus why the model stopped, how often a call was retried, and the main settings used.
- Runs that were stopped with Ctrl+C or cancelled now show as failed. Before, they looked like they had worked. Failed steps say which line of your code the error came from.
- `.record()` can be called more than once in a step without losing what you saved before.
- Recording is faster, because the database file is opened once instead of for every step.

### Costs

- Prices are up to date for current OpenAI and Anthropic models, and include cached tokens.
- A cost GlassPipe can't know is now shown as unknown. Before, it looked free.
- Claude 3 models no longer have a public price, so new calls to them show an unknown cost.

### Dashboard

- New, simpler design. Each run is described in a sentence, and opens on the step that failed or was slowest.
- Search looks through every run and step, not only the ones on screen, and you can load older runs.
- Steps inside other steps are shown that way, and times are in your own time zone.
- Other websites open in your browser can no longer send requests to the dashboard. If you open it under a name other than `localhost`, add that name to `GLASSPIPE_ALLOWED_HOSTS`.

### Examples

- The examples are shorter and show async, streaming and tool requests. They no longer use OpenAI models that shut down on 14 January 2027.

## 0.2.0 (7 July 2026)

- `glasspipe demo` adds sample runs, so you can look around without an agent.
- Sharing gives you a delete token, to remove a link before its 30 days are over.
- Runs can be filtered by agent version.
- `glasspipe dashboard --port` picks another port.
- Fixes for deleting runs, comparing runs and the live cost.
