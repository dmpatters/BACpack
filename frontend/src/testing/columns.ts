// Which column of a `bp-columns` layout holds `el`: 0 for the
// first, 1 for the second, null when it isn't in one.
export function columnOf(el: Element): number | null {
  const column = el.closest(".bp-columns > *");
  if (!column?.parentElement) return null;
  return Array.from(column.parentElement.children).indexOf(column);
}
