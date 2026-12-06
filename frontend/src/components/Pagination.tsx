import { ArrowLeft, ArrowRight } from "lucide-react";

export function Pagination({ page, pageSize, total, onPage, disabled }: {
  page: number;
  pageSize: number;
  total: number;
  disabled?: boolean;
  onPage: (page: number) => void;
}) {
  return <div className="pagination" aria-label="Sayfalama">
    <span>{total} kayıt</span>
    <button className="icon-button" type="button" aria-label="Önceki sayfa"
      disabled={disabled || page <= 1} onClick={() => onPage(page - 1)}><ArrowLeft size={16} /></button>
    <span>{page}. sayfa</span>
    <button className="icon-button" type="button" aria-label="Sonraki sayfa"
      disabled={disabled || page >= 10_000 || page * pageSize >= total} onClick={() => onPage(page + 1)}><ArrowRight size={16} /></button>
  </div>;
}
