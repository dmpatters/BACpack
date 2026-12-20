import type { ReactNode } from "react";
import { isCommandable } from "../utils/objectTypes";
import { useObjectPage } from "./ObjectPageContext";
import PriorityColumn from "./PriorityColumn";
import ThisObjectCard from "./ThisObjectCard";
import { useTabShown } from "./Tabs";
import WithAside from "./WithAside";

// An object tab's content in main, with the right-hand column beside it: the
// tab's own card (or "This object"), then the priority array of a commandable
// object. Main stays mounted while the tab is hidden, to keep unsaved edits;
// the column renders only for the shown tab so two arrays never coexist.
// Outside the page a tab shows its content, then its own card.
export default function ObjectTabLayout({ children, card }: { children: ReactNode; card?: ReactNode }) {
  const page = useObjectPage();
  const shown = useTabShown();
  if (!page) return <>{children}{card}</>;
  const { deviceId, obj } = page;
  return (
    <WithAside
      aside={
        shown ? (
          <>
            {card ?? <ThisObjectCard />}
            {isCommandable(obj.object_type) && <PriorityColumn deviceId={deviceId} obj={obj} />}
          </>
        ) : null
      }
    >
      {children}
    </WithAside>
  );
}
