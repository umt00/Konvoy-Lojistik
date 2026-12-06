import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Outlet, Route, Routes } from "react-router-dom";
import { useEffect, useState } from "react";
import { api, ApiError, type Schema } from "./api/client";
import { SessionProvider, useSession } from "./api/session";
import { OfficeTopbar } from "./components/OfficeTopbar";
import { Problem } from "./components/ui";
import { Users } from "./admin/Users";
import { Audit } from "./admin/Audit";
import { consumeAccountLink, ForgotPassword, SetAccountPassword } from "./pages/AccountAccess";
import { Login } from "./pages/Login";
import { Dashboard } from "./pages/Dashboard";
import { NoteDetail, Notes } from "./pages/Notes";
import { PrintNote } from "./print/PrintNote";
import { JobDetail, Jobs } from "./pages/Jobs";
import { ExpenseDetail, ExpenseForm, Expenses } from "./pages/Expenses";
import { Invoices } from "./invoices/Invoices";
import { InvoiceDetail } from "./invoices/InvoiceDetail";
import { Balances } from "./ledger/Balances";
import { Statement } from "./ledger/Statement";
import { CardList, CardsLayout } from "./cards/CardList";
import { CardRecord } from "./cards/CardRecord";
import { JobForm } from "./pages/JobForm";
import "./styles.css";

const cache = new QueryClient({
  defaultOptions: { queries: { retry: (count, error) => count < 1 && (!(error instanceof ApiError) || error.status >= 500) } },
});

function Office() {
  const { session, signOut } = useSession();
  const [logoutError, setLogoutError] = useState<unknown>();
  const [leaving, setLeaving] = useState(false);
  const token = session?.access_token;
  const account = useQuery({
    queryKey: ["me"],
    enabled: !!token,
    queryFn: ({ signal }) => api<Schema["UserOut"]>("/auth/me", { token, signal }).then(r => r.data),
  });

  if (!token) return <Navigate to="/giris" replace />;

  return <>
    <OfficeTopbar user={account.data} leaving={leaving} onLogout={async () => {
      setLeaving(true);
      setLogoutError(undefined);
      try { await signOut(); } catch (error) { setLogoutError(error); } finally { setLeaving(false); }
    }} />
    <main className="workspace">
      <Problem error={logoutError} />
      {account.isPending && <p role="status">Oturum doğrulanıyor…</p>}
      <Problem error={account.error} retry={() => void account.refetch()} />
      {account.data && <Outlet context={{ token, user: account.data }} />}
    </main>
  </>;
}

function App() {
  const [accountLink, setAccountLink] = useState(consumeAccountLink);

  useEffect(() => {
    function checkLink() {
      const link = consumeAccountLink();
      if (link) setAccountLink(link);
    }
    window.addEventListener("hashchange", checkLink);
    return () => window.removeEventListener("hashchange", checkLink);
  }, []);

  return <BrowserRouter>
    {accountLink ? <SetAccountPassword key={accountLink.id} link={accountLink} onClose={() => setAccountLink(undefined)} /> :
      <Routes>
        <Route path="/giris" element={<Login />} />
        <Route path="/parolami-unuttum" element={<ForgotPassword />} />
        <Route element={<Office />}>
          <Route index element={<Dashboard />} />
          <Route path="kullanicilar" element={<Users />} />
          <Route path="denetim" element={<Audit />} />
          <Route path="print/notes/:id" element={<PrintNote />} />
          <Route path="kartlar" element={<CardsLayout />}>
            <Route index element={<Navigate to="firmalar" replace />} />
            <Route path=":kind" element={<CardList />} />
            <Route path=":kind/:id" element={<CardRecord />} />
          </Route>
          <Route path="cariler" element={<Balances />} />
          <Route path="cariler/:id" element={<Statement />} />
          <Route path="faturalar" element={<Invoices />} />
          <Route path="faturalar/:id" element={<InvoiceDetail />} />
          <Route path="giderler" element={<Expenses />} />
          <Route path="giderler/yeni" element={<ExpenseForm />} />
          <Route path="giderler/:id" element={<ExpenseDetail />} />
          <Route path="seferler" element={<Jobs />} />
          <Route path="seferler/:id" element={<JobDetail />} />
          <Route path="irsaliyeler" element={<Notes />} />
          <Route path="irsaliyeler/yeni" element={<JobForm />} />
          <Route path="irsaliyeler/taslak/:id" element={<JobForm />} />
          <Route path="irsaliyeler/:id" element={<NoteDetail />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>}
  </BrowserRouter>;
}

createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={cache}>
    <SessionProvider><App /></SessionProvider>
  </QueryClientProvider>,
);
