import type { ReactNode } from "react";

// A page's content with a 300px column of cards beside it. The column's top
// lines up with the first box in main; below 1100px it stacks above main.
// Title, tabs and banners stay above it, in the caller. A div, not an aside:
// the priority array inside is already a labelled landmark. Main keeps one
// place in the tree with or without the column, so a card that comes or goes
// doesn't remount the form and lose what was typed.
export default function WithAside({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  const hasAside = aside !== null && aside !== undefined && aside !== false;
  return (
    <div className={hasAside ? "bp-with-aside" : "bp-without-aside"}>
      <div className="bp-with-aside__main">{children}</div>
      {hasAside && <div className="bp-with-aside__aside">{aside}</div>}
    </div>
  );
}
