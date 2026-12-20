Single-letter chips that show which BACnet object features are on.

**Markup.** `span.bp-flag` with a `title`: W writable, T trended, A alarming, O out of service by default, S simulated, F fault sequence. Each chip carries its full name in a `span.bp-visually-hidden` and hides the letter from assistive technology (`aria-hidden`), so the meaning doesn't depend on the hover `title`.

**In a table** each flag has its own narrow column (`th.bp-cell-flag`, `td.bp-cell-flag`) headed by its letter, with the same hidden full name. An unset flag leaves its cell empty, so every letter sits under its header on every row. Outside a table, `span.bp-flags` holds only the set chips.

- Always include a `title` (and keep the letter uppercase) so the meaning is available on hover and to assistive tech.
- Fixed order: W, T, A, O, S, F.
- Don't: use flag chips for status (use `StatusPill`) or color individual flags.
