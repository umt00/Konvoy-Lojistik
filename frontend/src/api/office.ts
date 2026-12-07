import { useOutletContext } from "react-router-dom";
import type { Schema } from "./client";

export function canReadExpenses(role: Schema["Role"]) {
  return ["ADMIN", "OPERATOR", "VIEWER"].includes(role);
}

export function canReadInvoices(role: Schema["Role"]) {
  return ["ADMIN", "FINANCE", "VIEWER"].includes(role);
}

export function canReadLedger(role: Schema["Role"]) {
  return ["ADMIN", "FINANCE", "VIEWER"].includes(role);
}

export function useOffice() {
  const office = useOutletContext<{ token: string; user: Schema["UserOut"] }>();
  return {
    ...office,
    canWriteCards: ["ADMIN", "OPERATOR"].includes(office.user.role),
    canWriteLedger: ["ADMIN", "FINANCE"].includes(office.user.role),
    canWriteInvoices: ["ADMIN", "FINANCE"].includes(office.user.role),
    canWriteExpenses: ["ADMIN", "OPERATOR"].includes(office.user.role),
    canManageTransport: ["ADMIN", "OPERATOR"].includes(office.user.role),
    canWrite: ["ADMIN", "OPERATOR", "DISPATCHER"].includes(office.user.role),
  };
}
