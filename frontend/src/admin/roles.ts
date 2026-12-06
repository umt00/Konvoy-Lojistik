import type { Schema } from "../api/client";

export const roles = {
  ADMIN: "Yönetici", OPERATOR: "Operatör", FINANCE: "Finans", DISPATCHER: "İrsaliye hazırlayıcı", VIEWER: "İzleyici",
} satisfies Record<Schema["Role"], string>;
