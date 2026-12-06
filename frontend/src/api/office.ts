import { useOutletContext } from "react-router-dom";
import type { Schema } from "./client";

export function canReadExpenses(role: Schema["Role"]) {
  return ["ADMIN", "OPERATOR", "VIEWER"].includes(role);
}

export function useOffice() {
  const office = useOutletContext<{ token: string; user: Schema["UserOut"] }>();
  return {
    ...office,
    canWriteExpenses: ["ADMIN", "OPERATOR"].includes(office.user.role),
    canManageTransport: ["ADMIN", "OPERATOR"].includes(office.user.role),
    canWrite: ["ADMIN", "OPERATOR", "DISPATCHER"].includes(office.user.role),
  };
}
