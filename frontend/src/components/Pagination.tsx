import { ArrowLeft, ArrowRight } from "lucide-react";

export function Pagination({ page, pageSize, total, onPage }: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (page: number) => void;
}) {
  return <div className="pagination" aria-label="Sayfalama">
    <span>{total} kayıt</span>
    <button className="icon-button" type="button" aria-label="Önceki sayfa"
      disabled={page <= 1} onClick={() => onPage(page - 1)}><ArrowLeft size={16} /></button>
    <span>{page}. sayfa</span>
    <button className="icon-button" type="button" aria-label="Sonraki sayfa"
      disabled={page >= 10_000 || page * pageSize >= total} onClick={() => onPage(page + 1)}><ArrowRight size={16} /></button>
  </div>;
}
