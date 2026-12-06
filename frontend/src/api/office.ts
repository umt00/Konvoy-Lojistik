import { useOutletContext } from "react-router-dom";
import type { Schema } from "./client";

export function useOffice() {
  const office = useOutletContext<{ token: string; user: Schema["UserOut"] }>();
  return {
    ...office,
    canManageTransport: ["ADMIN", "OPERATOR"].includes(office.user.role),
    canWrite: ["ADMIN", "OPERATOR", "DISPATCHER"].includes(office.user.role),
  };
}
