import { useId, useMemo, useState, type KeyboardEvent } from "react";

export type Option = { value: number; label: string };

const MAX_SUGGESTIONS = 8;
const FOLD: Record<string, string> = { ç: "c", ğ: "g", ı: "i", ö: "o", ş: "s", ü: "u", â: "a", î: "i", û: "u" };

/** Türkçe duyarlı arama anahtarı: "İSTANBUL", "istanbul", "Istanbul" -> "istanbul". */
export function searchKey(text: string) {
  return text.trim().toLocaleLowerCase("tr").replace(/[çğıöşüâîû]/g, letter => FOLD[letter]).replace(/\s+/g, " ");
}

export function suggest(options: Option[], text: string) {
  const key = searchKey(text);
  if (!key) return [];
  const starts: Option[] = [];
  const contains: Option[] = [];
  for (const option of options) {
    const label = searchKey(option.label);
    if (label.startsWith(key)) starts.push(option);
    else if (label.includes(key)) contains.push(option);
  }
  return [...starts, ...contains].slice(0, MAX_SUGGESTIONS);
}

/**
 * Yazdıkça altta öneri gösteren seçim kutusu. Liste baştan görünmez; yalnızca listedeki bir
 * değer seçilebilir. Listede olmayan metin seçim sayılmaz: `onChange(null, true)` ve hata gösterilir.
 */
export function Autocomplete({ label, options, value, onChange, disabled, error, hint }: {
  label: string;
  options: Option[];
  value: number | null;
  /** `unmatched`: kutuda yazı var ama listedeki bir değere karşılık gelmiyor (kayıt engellenmeli). */
  onChange: (value: number | null, unmatched: boolean) => void;
  disabled?: boolean;
  error?: string;
  hint?: string;
}) {
  const id = useId();
  const selected = options.find(option => option.value === value);
  const [text, setText] = useState(selected?.label ?? "");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [touched, setTouched] = useState(false);
  const suggestions = useMemo(() => suggest(options, text), [options, text]);
  const showList = open && suggestions.length > 0;
  const unmatched = touched && !!text.trim() && value === null;
  const message = error ?? (unmatched ? `Listeden bir ${label.toLocaleLowerCase("tr")} seçin.` : undefined);

  function choose(option: Option) {
    setText(option.label);
    setOpen(false);
    setTouched(true);
    onChange(option.value, false);
  }

  function type(next: string) {
    setText(next);
    setOpen(true);
    setActive(0);
    const exact = options.find(option => searchKey(option.label) === searchKey(next));
    onChange(exact?.value ?? null, !exact && !!next.trim());
  }

  function keyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!showList) { setOpen(true); return; }
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive(current => (current + step + suggestions.length) % suggestions.length);
    } else if (event.key === "Enter" && showList) {
      event.preventDefault(); // formu göndermesin, öneriyi seçsin
      choose(suggestions[active]);
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      setOpen(false);
    }
  }

  function blur() {
    setOpen(false);
    setTouched(true);
    const exact = options.find(option => searchKey(option.label) === searchKey(text));
    if (exact) { setText(exact.label); onChange(exact.value, false); }
  }

  const listId = id + "-list";
  const describedBy = message ? id + "-error" : hint ? id + "-hint" : undefined;
  return <div className={`field autocomplete ${message ? "invalid" : ""}`}>
    <input id={id} value={text} placeholder=" " disabled={disabled} autoComplete="off" spellCheck={false}
      role="combobox" aria-autocomplete="list" aria-expanded={showList} aria-controls={listId}
      aria-activedescendant={showList ? `${id}-option-${active}` : undefined}
      aria-invalid={!!message} aria-describedby={describedBy}
      onChange={event => type(event.target.value)} onKeyDown={keyDown} onBlur={blur}
      onFocus={() => { if (text && value === null) setOpen(true); }} />
    <label htmlFor={id}>{label}</label>
    <ul id={listId} role="listbox" aria-label={label} className="suggestions" hidden={!showList}>
      {suggestions.map((option, index) =>
        <li key={option.value} id={`${id}-option-${index}`} role="option" aria-selected={index === active}
          onMouseDown={event => event.preventDefault()} onClick={() => choose(option)}
          onMouseEnter={() => setActive(index)}>{option.label}</li>)}
    </ul>
    {message ? <small id={id + "-error"}>{message}</small> : hint && <small id={id + "-hint"} className="hint">{hint}</small>}
  </div>;
}
