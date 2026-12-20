A page's content with a column of cards beside it.

**Markup.** `div.bp-with-aside` > `div.bp-with-aside__main` (the page's form, table or text) and `div.bp-with-aside__aside` (one or more `bp-card bp-card--stack bp-card--titled`, each a `section` with an `h2.bp-card__title` and its content; the title sits in the top border in a fieldset legend's style, so every box on a page has one heading style and a card's border lines up with a fieldset's).  The page title, subtitle, tabs and banners stay above the grid.

**The consumer provides** the main content and the cards.  A page with no card renders its content alone, with no grid.

- The right-hand column is 300px, sticky under the nav, and its top lines up with the first box in main: the first child of main drops its top margin.
- Below 1100px the column stacks above main.
- Cards show only what the page or the API already has.
- A `bp-fieldset` inside main fills main; `bp-form-grid` puts two fields to a row, one below 1100px.
- Don't: put a table in the right-hand column, or put tabs beside it (the object page's tab bar ends at main's edge, `bp-tabs--beside-aside`).
