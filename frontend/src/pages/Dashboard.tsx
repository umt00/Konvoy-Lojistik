import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowRight, FileText, Plus, Truck } from "lucide-react";
import { api, type Schema } from "../api/client";
import { canReadInvoices, canReadLedger, useOffice } from "../api/office";
import { moneyLabel, Problem } from "../components/ui";

export function Dashboard() {
  const { token, canWrite, user } = useOffice();
  const summary = useQuery({
    queryKey: ["dashboard"],
    queryFn: ({ signal }) => api<Schema["DashboardSummary"]>("/dashboard", { token, signal }).then(r => r.data),
  });
  const data = summary.data;
  const today = new Intl.DateTimeFormat("tr-TR", { dateStyle: "full", timeZone: "Europe/Istanbul" }).format(new Date());

  return <>
    <div className="page-heading">
      <div><h1>Operasyon Panosu</h1><p>{today}</p></div>
      {canWrite && <Link className="button primary" to="/irsaliyeler/yeni"><Plus size={17} /> Yeni irsaliye</Link>}
    </div>
    <Problem error={summary.error} retry={() => void summary.refetch()} />
    {summary.isPending && <p role="status">Pano yükleniyor…</p>}
    {data && <>
      <dl className="metrics">
        {data.jobs && <>
          <div><dt><Link to="/seferler?status=DRAFT">Taslak sefer <ArrowRight size={13} /></Link></dt><dd>{data.jobs.draft}</dd></div>
          <div><dt><Link to="/seferler?status=DISPATCHED">Sevk edilen <ArrowRight size={13} /></Link></dt><dd>{data.jobs.dispatched}</dd></div>
          <div><dt><Link to="/seferler?status=DELIVERED">Dönemde teslim edilen <ArrowRight size={13} /></Link></dt><dd>{data.jobs.delivered_in_period}</dd></div>
        </>}
        {data.unbilled && <div><dt>{canReadInvoices(user.role) ? <Link to="/faturalar">Faturaya hazır sefer <ArrowRight size={13} /></Link> : "Faturaya hazır sefer"}</dt><dd>{data.unbilled.ready_count}</dd></div>}
        {data.debtors && <div><dt>{canReadLedger(user.role) ? <Link to="/cariler">Toplam açık alacak <ArrowRight size={13} /></Link> : "Toplam açık alacak"}</dt><dd>{moneyLabel(data.debtors.total_receivable)}</dd></div>}
      </dl>
      <section className="panel queue">
        <h2>Operasyon</h2>
        <Link to="/irsaliyeler"><FileText size={19} /><span>İrsaliye kayıtları</span><ArrowRight size={16} /></Link>
        <Link to="/seferler?status=DISPATCHED"><Truck size={19} /><span>Teslimat bekleyen seferler</span><ArrowRight size={16} /></Link>
      </section>
    </>}
  </>;
}
