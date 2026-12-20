import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import type { BacnetObjectDTO } from "../api/types";
import { ObjectPageContext } from "../components/ObjectPageContext";

// A tab rendered as ObjectDetail renders it, with the right-hand column.
export function OnObjectPage({
  obj,
  tab,
  children,
}: {
  obj: BacnetObjectDTO;
  tab: string;
  children: ReactNode;
}) {
  const other = tab === "general" ? "trending" : tab;
  const tabs = [
    { slug: "general", label: "General" },
    { slug: other, label: other },
  ];
  return (
    <MemoryRouter>
      <ObjectPageContext.Provider value={{ deviceId: obj.device_id, obj, basePath: "/devices/1/objects/5", tab, tabs }}>
        {children}
      </ObjectPageContext.Provider>
    </MemoryRouter>
  );
}
