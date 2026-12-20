import { createContext, useContext } from "react";
import type { BacnetObjectDTO } from "../api/types";
import type { TabDef } from "./Tabs";

export type ObjectPage = {
  deviceId: number;
  obj: BacnetObjectDTO;
  basePath: string;
  tab: string;
  tabs: TabDef[];
};

// What the object page tells its tabs, so each can lay itself out beside the
// right-hand column. Null outside the page (a tab rendered on its own).
export const ObjectPageContext = createContext<ObjectPage | null>(null);

export function useObjectPage(): ObjectPage | null {
  return useContext(ObjectPageContext);
}
