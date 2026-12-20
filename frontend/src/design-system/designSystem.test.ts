// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// The SPA ships copies of the design system's CSS; docs/design-system is the
// source the design owner edits. Change both together.
const read = (url: URL) => readFileSync(url, "utf8").replace(/\r\n/g, "\n");

describe("design-system copies", () => {
  it.each([
    ["tokens.css", "../../../docs/design-system/tokens.css"],
    ["bundle.css", "../../../docs/design-system/components/bundle.css"],
  ])("%s matches docs/design-system", (local, source) => {
    expect(read(new URL(`./${local}`, import.meta.url))).toBe(read(new URL(source, import.meta.url)));
  });
});

describe("object page layout", () => {
  it("caps the object page at the content width, centred", () => {
    const bundle = read(new URL("./bundle.css", import.meta.url));
    expect(bundle).toMatch(/\.bp-object\s*\{[^}]*max-width:\s*var\(--content-max\)[^}]*margin-inline:\s*auto/);
  });

  it("leaves the object page's own grids to the page grid", () => {
    const bundle = read(new URL("./bundle.css", import.meta.url));
    expect(bundle).not.toMatch(/\.bp-fault\s*\{/);
    expect(bundle).not.toMatch(/\.bp-object--prio/);
    expect(bundle).not.toMatch(/\.bp-form--wide/);
    expect(bundle).not.toMatch(/\.bp-settings/);
    expect(bundle).not.toMatch(/\.bp-tab-split/);
  });

  it("leaves the priority array's width and stickiness to the right-hand column", () => {
    const bundle = read(new URL("./bundle.css", import.meta.url));
    expect(bundle).not.toMatch(/\.bp-prio-col\s*\{[^}]*(width|position|flex):/);
    expect(bundle).not.toMatch(/\.bp-overlay \.bp-prio-col/);
  });

  it("keeps the Run card in the page grid's right column, not sticky on its own", () => {
    const bundle = read(new URL("./bundle.css", import.meta.url));
    expect(bundle).not.toMatch(/\.bp-fault__run\s*\{[^}]*position:\s*sticky/);
  });
});

describe("form layout", () => {
  // Fields placed straight in a fieldset (no FormGrid) need the same spacing
  // the form and the grid give theirs.
  it("spaces a fieldset's children", () => {
    const bundle = read(new URL("./bundle.css", import.meta.url));
    expect(bundle).toMatch(/\.bp-fieldset\s*\{[^}]*display:\s*grid;[^}]*gap:\s*var\(--space-4\)/);
  });

  // Side by side only where two form-wide columns fit; a phone keeps one column.
  it("stacks the columns below 1100px", () => {
    const bundle = read(new URL("./bundle.css", import.meta.url));
    expect(bundle).toMatch(/\.bp-columns\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*var\(--form-max\)\)\)/);
    expect(bundle).toMatch(/@media \(max-width: 1100px\)\s*\{\s*\.bp-columns\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);/);
  });
});

describe("page grid", () => {
  const bundle = () => read(new URL("./bundle.css", import.meta.url));

  it("is main plus a 300px column, stacked above main below 1100px", () => {
    expect(bundle()).toMatch(/\.bp-with-aside\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s*300px/);
    expect(bundle()).toMatch(
      /@media \(max-width: 1100px\)\s*\{\s*\.bp-with-aside\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);\s*\}\s*\.bp-with-aside__aside, \.bp-overlay \.bp-with-aside__aside\s*\{[^}]*position:\s*static;[^}]*order:\s*-1;[^}]*max-height:\s*none/
    );
  });

  // The page-level margin a form or fieldset gets would put main's first box
  // below the card, also when the box sits one level down (Trending's stack,
  // About's section heading).
  it("starts main's first box at the grid's top", () => {
    expect(bundle()).toMatch(
      /\.bp-with-aside__main > :first-child,\s*\.bp-with-aside__main > :first-child > :first-child\s*\{\s*margin-top:\s*0;/
    );
    expect(bundle()).toMatch(/\.bp-with-aside__main > \.bp-stack > \*\s*\{\s*margin-block:\s*0;/);
  });

  // A card plus the 16-slot priority array is taller than a laptop screen.
  it("caps the sticky column to the screen and scrolls it", () => {
    expect(bundle()).toMatch(
      /\.bp-with-aside__aside\s*\{[^}]*position:\s*sticky;[^}]*max-height:\s*calc\(100dvh[^}]*overflow-y:\s*auto/
    );
  });

  // The open side panel already takes the room the column would use.
  it("gives the column's width back while a side panel is open", () => {
    const wide = bundle().match(/@media \(min-width: 1440px\)\s*\{[\s\S]*?\n\}/)?.[0] ?? "";
    expect(wide).toMatch(/main\[data-panel-open\] \.bp-with-aside,\s*\.bp-overlay__body\[data-panel-open\] \.bp-with-aside\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
    expect(wide).toMatch(/main\[data-panel-open\] \.bp-with-aside__aside,\s*\.bp-overlay__body\[data-panel-open\] \.bp-with-aside__aside\s*\{\s*display:\s*none/);
    expect(wide).toMatch(/main\[data-panel-open\] \.bp-tabs--beside-aside,\s*\.bp-overlay__body\[data-panel-open\] \.bp-tabs--beside-aside\s*\{\s*margin-right:\s*0/);
  });

  it("keeps the 680px cap for the setup panel and the side panel", () => {
    expect(bundle()).toMatch(/\.bp-narrow\s*\{[^}]*max-width:\s*var\(--form-max\)/);
    expect(bundle()).toMatch(/\.bp-panel\s*\{[^}]*width:\s*min\(var\(--form-max\),\s*100vw\)/);
  });

  it("lets a form fill its column", () => {
    expect(bundle()).not.toMatch(/\.bp-form\s*\{[^}]*max-width/);
  });

  it("gives a fieldset two columns, one below 1100px", () => {
    expect(bundle()).toMatch(/\.bp-form-grid\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
    expect(bundle()).toMatch(/@media \(max-width: 1100px\)\s*\{\s*\.bp-form-grid\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
  });
});

describe("card title", () => {
  const bundle = () => read(new URL("./bundle.css", import.meta.url));

  // A card's title sits in its top border in the fieldset legend's type, and
  // the card drops by half the legend's 16px line, so a card's border lines
  // up with a fieldset's beside it.
  it("matches a fieldset legend and sits in the border", () => {
    const legend = bundle().match(/\.bp-fieldset > legend\s*\{([^}]*)\}/)?.[1] ?? "";
    const title = bundle().match(/\.bp-card__title\s*\{([^}]*)\}/)?.[1] ?? "";
    const font = /font:\s*600 11px\/16px var\(--font-sans\)/;
    expect(legend).toMatch(font);
    expect(title).toMatch(font);
    expect(title).toMatch(/text-transform:\s*uppercase/);
    expect(title).toMatch(/position:\s*absolute/);
    expect(title).toMatch(/translateY\(-50%\)/);
    expect(bundle()).toMatch(/\.bp-card--titled\s*\{[^}]*position:\s*relative;[^}]*margin-top:\s*8px/);
  });
});

describe("flag columns", () => {
  // Sized to one chip whether or not any row has the flag, so the six letters
  // sit evenly spaced over a list where most flags are unset.
  it("are a fixed width, not shrunk to content", () => {
    const rule = read(new URL("./bundle.css", import.meta.url)).match(/\.bp-table \.bp-cell-flag\s*\{([^}]*)\}/)?.[1] ?? "";
    // One chip (about 23px) with 4px either side: the letters keep a chip's gap apart.
    expect(rule).toMatch(/width:\s*24px/);
    expect(rule).not.toMatch(/width:\s*1%/);
  });
});

describe("object page tabs", () => {
  // The tab bar stops at main's edge, so the right-hand column starts level with the first box under it.
  it("keeps the tab bar off the right-hand column above 1100px only", () => {
    const bundle = read(new URL("./bundle.css", import.meta.url));
    expect(bundle).toMatch(
      /@media \(min-width: 1101px\)\s*\{\s*\.bp-tabs--beside-aside\s*\{\s*margin-right:\s*calc\(300px \+ var\(--space-6\)\);/
    );
  });
});
