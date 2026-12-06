import { useOutletContext } from "react-router-dom";
import type { Schema } from "./client";

export function useOffice() {
  const office = useOutletContext<{ token: string; user: Schema["UserOut"] }>();
  return {
    ...office,
    canWrite: ["ADMIN", "OPERATOR", "DISPATCHER"].includes(office.user.role),
  };
}
