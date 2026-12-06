import type { ReactNode } from "react";
import { Truck } from "lucide-react";

export function LoginPanel({ children }: { children: ReactNode }) {
  return <main className="login-layout">
    <div className="login-brand"><Truck size={20} /><span>KONVOY</span></div>
    <section className="login-panel">{children}</section>
  </main>;
}
