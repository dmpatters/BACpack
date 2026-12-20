// jsdom can't measure, so the layout tests read the page's structure: which
// box of a `bp-with-aside` grid holds an element.
export function inMain(el: Element): boolean {
  return el.closest(".bp-with-aside__main") !== null;
}

export function inAside(el: Element): boolean {
  return el.closest(".bp-with-aside__aside") !== null;
}

export function gridOf(el: Element): Element | null {
  return el.closest(".bp-with-aside");
}

export function tabsOutsideGrid(container: ParentNode): boolean {
  const nav = container.querySelector('nav[aria-label="Object sections"]');
  return nav !== null && nav.closest(".bp-with-aside") === null;
}
