import { useId } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowRight, Banknote, CircleCheck, ClipboardList, FileCheck2, FileClock, FileText, Plus, Truck, Wallet, type LucideIcon } from "lucide-react";
import { api, queryString, type Schema } from "../api/client";
import { canReadExpenses, canReadInvoices, canReadLedger, useOffice } from "../api/office";
import { dateLabel, moneyLabel, Problem } from "../components/ui";
import "./dashboard.css";

const number = new Intl.NumberFormat("tr-TR");
const monthName = new Intl.DateTimeFormat("tr-TR", { month: "short", timeZone: "UTC" });

export function Dashboard() {
  const { token, canWrite, user } = useOffice();
  const summary = useQuery({
    queryKey: ["dashboard"],
    queryFn: ({ signal }) => api<Schema["DashboardSummary"]>("/dashboard/summary", { token, signal }).then(r => r.data),
  });
  const data = summary.data;
  const jobs = data?.jobs;
  const billing = data?.unbilled;
  const debtors = data?.debtors;
  const monthly = data?.monthly ?? [];
  const vehicleExpenses = data?.vehicle_expenses;
  const canInvoice = canReadInvoices(user.role);
  const canLedger = canReadLedger(user.role);
  const canExpense = canReadExpenses(user.role);
  const today = new Intl.DateTimeFormat("tr-TR", { dateStyle: "full", timeZone: "Europe/Istanbul" }).format(new Date());

  return <div className="dashboard">
    <header className="page-heading dashboard-heading">
      <div><h1>Operasyon Panosu</h1><p>{today}</p></div>
      <div className="heading-actions">
        <Link className="button" to="/irsaliyeler"><FileText size={16} /> İrsaliye kayıtları</Link>
        {canWrite && <Link className="button primary" to="/irsaliyeler/yeni"><Plus size={17} /> Yeni irsaliye</Link>}
      </div>
    </header>
    <Problem error={summary.error} retry={() => void summary.refetch()} />
    {summary.isPending && <p className="dashboard-loading" role="status">Pano yükleniyor…</p>}
    {data && <>
      <section className="dashboard-overview" aria-label="Operasyon özeti">
        {jobs && <>
          <Metric icon={Truck} label="Sevk edilen" value={number.format(jobs.dispatched)}
            detail={`${number.format(jobs.open_total ?? jobs.draft + jobs.dispatched)} açık sefer · ${number.format(jobs.draft)} taslak`} to="/seferler?status=DISPATCHED" />
          <Metric icon={CircleCheck} label="Dönemde teslim edilen" value={number.format(jobs.delivered_in_period)}
            detail={data.months ? `Son ${data.months} ay` : undefined} to={"/seferler" + queryString({ status: "DELIVERED", delivered_from: data.date_from ?? "", delivered_to: data.date_to ?? "" })} tone="good" />
        </>}
        {billing && <Metric icon={FileCheck2} label="Faturaya hazır sefer" value={number.format(billing.ready_count)}
          detail={billing.ready_total != null ? `${moneyLabel(billing.ready_total)} · KDV hariç` : undefined}
          to={canInvoice ? "/faturalar" : undefined} />}
        {debtors && <Metric icon={Wallet} label="Toplam açık alacak" value={moneyLabel(debtors.total_receivable)}
          detail={debtors.debtor_count != null ? `${number.format(debtors.debtor_count)} borçlu müşteri` : undefined}
          to={canLedger ? "/cariler" : undefined} tone="attention" />}
      </section>

      <div className="dashboard-grid">
        <section className="panel dashboard-panel work-panel">
          <header><h2>Sıradaki işler</h2><Link className="dashboard-link" to="/seferler">Tüm seferler <ArrowRight size={15} /></Link></header>
          {jobs && <>
            <WorkRow icon={ClipboardList} title="İrsaliye bekleyen taslaklar" detail="Sefer bilgilerini tamamlayıp irsaliye düzenleyin."
              count={jobs.draft} to="/seferler?status=DRAFT" />
            <WorkRow icon={Truck} title="Teslimat bekleyen seferler" detail="Teslim edilen yüklerin kaydını kapatın."
              count={jobs.dispatched} to="/seferler?status=DISPATCHED" />
          </>}
          {billing && canInvoice && <>
            <WorkRow icon={FileCheck2} title="Faturalama havuzu" detail="Hazır irsaliyeleri müşteri bazında faturalayın."
              count={billing.ready_count} to="/faturalar" tone="good" />
            <WorkRow icon={FileClock} title="Eksik fatura bilgileri" detail="Fiyatı, miktarı veya müşterisi eksik teslimatlar."
              count={billing.incomplete_count} to="/faturalar?incomplete=true" tone="attention" />
          </>}
          {!jobs && !billing && <p className="dashboard-empty">Bu görünümde bekleyen iş yok.</p>}
        </section>

        {debtors && canLedger && <section className="panel dashboard-panel receivables-panel">
          <header><h2>En yüksek alacaklar</h2><Link className="dashboard-link" to="/cariler">Cariler <ArrowRight size={15} /></Link></header>
          {!!debtors.top?.length ? <ul className="ranked-records">
            {debtors.top.map(item => <li key={item.party_id}>
              <Link to={`/cariler/${item.party_id}`}><span>{item.party_name}</span><strong>{moneyLabel(item.balance)}</strong><ArrowRight size={14} /></Link>
            </li>)}
          </ul> : <p className="dashboard-empty">Gösterilecek müşteri bakiyesi yok.</p>}
        </section>}

        {!!monthly.length && <section className="panel dashboard-panel trend-panel">
          <header><div><h2>Aylık hareketler</h2>
            {data.date_from && data.date_to && <p>{dateLabel(data.date_from)} – {dateLabel(data.date_to)}</p>}</div>
            <Banknote size={19} aria-hidden="true" />
          </header>
          <div className="trend-series">
            {monthly.some(point => point.invoiced !== null) &&
              <Trend points={monthly} name="Faturalanan tutar" series="invoiced" basis="KDV hariç" />}
            {monthly.some(point => point.expenses !== null) &&
              <Trend points={monthly} name="Araç giderleri" series="expenses" basis="KDV dahil" />}
          </div>
        </section>}

        {vehicleExpenses && canExpense && <section className="panel dashboard-panel">
          <header><h2>En yüksek araç giderleri</h2><Link className="dashboard-link" to="/giderler">Giderler <ArrowRight size={15} /></Link></header>
          {vehicleExpenses.length ? <ul className="ranked-records">
            {vehicleExpenses.slice(0, 5).map(vehicle => <li key={vehicle.vehicle_id}>
              <Link to={`/giderler?vehicle_id=${vehicle.vehicle_id}&from=${data.date_from}&to=${data.date_to}`}>
                <span>{vehicle.plate}<small>{number.format(vehicle.count)} gider</small></span>
                <strong>{moneyLabel(vehicle.total)}</strong><ArrowRight size={14} />
              </Link>
            </li>)}
          </ul> : <p className="dashboard-empty">Bu dönemde kayıtlı araç gideri yok.</p>}
        </section>}
      </div>
    </>}
  </div>;
}

function Metric({ icon: Icon, label, value, detail, to, tone }: {
  icon: LucideIcon; label: string; value: string; detail?: string; to?: string; tone?: "good" | "attention";
}) {
  const description = useId();
  const content = <>
    <span className={`dashboard-icon ${tone ?? ""}`}><Icon size={16} aria-hidden="true" /></span>
    <span className="dashboard-metric-copy"><span className="dashboard-metric-label">{label}</span>
      <span className="dashboard-metric-value" id={description}><strong>{value}</strong>{detail && <small>{detail}</small>}</span></span>
    {to && <ArrowRight className="metric-arrow" size={15} aria-hidden="true" />}
  </>;
  return to ? <Link className="dashboard-metric" to={to} aria-label={label} aria-describedby={description}>{content}</Link> : <div className="dashboard-metric">{content}</div>;
}

function WorkRow({ icon: Icon, title, detail, count, to, tone }: {
  icon: LucideIcon; title: string; detail: string; count: number; to: string; tone?: "good" | "attention";
}) {
  return <Link className="dashboard-work-row" to={to}>
    <span className={`dashboard-icon ${tone ?? ""}`}><Icon size={16} aria-hidden="true" /></span>
    <span><strong>{title}</strong><small>{detail}</small></span>
    <b className={`dashboard-count ${tone ?? ""}`}>{number.format(count)}</b>
    <ArrowRight size={15} aria-hidden="true" />
  </Link>;
}

function Trend({ points, name, series, basis }: {
  points: Schema["MonthPoint"][]; name: string; series: "invoiced" | "expenses"; basis: string;
}) {
  // Numeric conversion is only for bar heights. Monetary labels use the original decimal.
  const highest = points.reduce((max, point) => {
    const value = point[series];
    return value !== null && Number(value) > Number(max) ? value : max;
  }, "0");
  const maximum = Math.max(1, Number(highest));
  return <section className={`trend trend-${series}`} aria-label={`${name}, ${basis}`}>
    <header><h3>{name}</h3><small>{basis}</small></header>
    <div className="trend-plot">
      {points.map(point => {
        const value = point[series];
        const month = monthName.format(new Date(`${point.month}-01T00:00:00Z`));
        const height = value === null ? 0 : Number(value) / maximum * 100;
        const label = value === null ? "Veri yok" : moneyLabel(value);
        return <div className="trend-point" key={point.month} tabIndex={0} aria-label={`${month}: ${label}`}>
          <div className="trend-track"><div style={{ height: `${height}%` }} /></div>
          <span>{month}</span><small className="trend-tooltip" aria-hidden="true">{label}</small>
        </div>;
      })}
    </div>
    <small className="trend-range">Ölçek {moneyLabel("0")} – {moneyLabel(highest)}</small>
  </section>;
}
