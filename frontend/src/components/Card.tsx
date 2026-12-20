import type { ReactNode } from "react";

// A titled box for a page's right column.
export default function Card({
  title,
  label,
  id,
  children,
}: {
  title: ReactNode;
  label?: string;
  id?: string;
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      className="bp-card bp-card--stack bp-card--titled"
      aria-label={label ?? (typeof title === "string" ? title : undefined)}
    >
      <h2 className="bp-card__title">{title}</h2>
      {children}
    </section>
  );
}
