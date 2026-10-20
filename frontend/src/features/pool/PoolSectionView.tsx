import { useEffect, useRef, useState } from "react";
import { Archive, Pencil } from "lucide-react";
import { DataTable, type Column } from "@/components/data/DataTable";
import { LifecycleBadge } from "@/components/data/LifecycleBadge";
import { Badge } from "@/components/ui/Badge";
import { Input } from "@/components/ui/Input";
import { Num, priceTone } from "@/components/ui/Num";
import type { RealtimeQuote } from "@/api/quote-center";
import type { WatchlistRow } from "@/api/schemas/watchlist";
import { poolRowTime, poolSourceMeta } from "./pool";

export interface PoolSectionViewProps {
  stage: string;
  rows: WatchlistRow[];
  quotes: Record<string, RealtimeQuote | undefined>;
  busy?: boolean;
  onGo: (tsCode: string) => void;
  onArchive: (id: string | number) => void;
  onNote: (id: string | number, note: string) => void;
}

function poolSectionColumns(props: Pick<PoolSectionViewProps, "quotes" | "busy" | "onArchive" | "onNote">): Column<WatchlistRow>[] {
  const { quotes, busy = false, onArchive, onNote } = props;
  return [
    {
      key: "name", header: "名称 / 代码", width: "minmax(0,1.3fr)",
      render: (row) => (
        <div className="min-w-0">
          <div className="truncate text-[13px] font-medium text-primary">{row.stock_name ?? row.ts_code}</div>
          <Num value={row.ts_code} kind="code" className="text-[10px] text-meta" />
        </div>
      ),
    },
    { key: "price", header: "现价", width: "0.8fr", align: "right", render: (row) => <Num value={quotes[row.ts_code]?.price ?? null} kind="price" tone={priceTone(quotes[row.ts_code]?.pct_chg)} /> },
    { key: "pct", header: "涨跌幅", width: "0.8fr", align: "right", render: (row) => <Num value={quotes[row.ts_code]?.pct_chg ?? null} kind="pct" pctMode="percent" tone="auto" /> },
    {
      key: "source", header: "来源", width: "0.6fr",
      render: (row) => {
        const meta = poolSourceMeta(row.source);
        return <Badge tone={meta.tone}>{meta.label}</Badge>;
      },
    },
    { key: "time", header: "入池时间", width: "0.9fr", align: "right", render: (row) => <span className="num text-[11px] text-meta">{(poolRowTime(row) ?? "—").slice(0, 10)}</span> },
    { key: "note", header: "备注", width: "minmax(0,1.2fr)", render: (row) => <NoteCell row={row} busy={busy} onNote={onNote} /> },
    {
      key: "ops", header: "", width: "40px", align: "right",
      render: (row) => row.id != null ? (
        <button
          type="button"
          disabled={busy}
          title="归档(可再入池)"
          aria-label={`归档 ${row.ts_code}`}
          onClick={(event) => {
            event.stopPropagation();
            onArchive(row.id as string | number);
          }}
          className="rounded-chip p-sp-1 text-meta transition-colors hover:bg-sunken hover:text-secondary disabled:opacity-40"
        >
          <Archive size={13} aria-hidden />
        </button>
      ) : null,
    },
  ];
}

export function PoolSectionView({ stage, rows, quotes, busy = false, onGo, onArchive, onNote }: PoolSectionViewProps) {
  const columns = poolSectionColumns({ quotes, busy, onArchive, onNote });
  return (
    <div>
      <div className="flex items-center gap-sp-2 py-sp-1">
        <LifecycleBadge stage={stage} />
        <span className="num text-xs text-meta">{rows.length}</span>
      </div>
      <DataTable columns={columns} rows={rows} rowKey={(row, index) => String(row.id ?? `${row.ts_code}-${index}`)} onRowClick={(row) => onGo(row.ts_code)} maxHeight={320} />
    </div>
  );
}

function NoteCell({ row, busy, onNote }: { row: WatchlistRow; busy: boolean; onNote: (id: string | number, note: string) => void }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(row.note ?? "");
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (editing) inputRef.current?.focus();
  }, [editing]);
  if (editing && row.id != null) {
    return (
      <Input
        uiSize="sm" ref={inputRef} value={draft} disabled={busy}
        onChange={(event) => setDraft(event.target.value)}
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === "Enter") { onNote(row.id as string | number, draft); setEditing(false); }
          if (event.key === "Escape") setEditing(false);
        }}
        onBlur={() => {
          if (draft !== (row.note ?? "")) onNote(row.id as string | number, draft);
          setEditing(false);
        }}
        className="px-sp-1 py-0.5"
      />
    );
  }
  return (
    <button
      type="button"
      className="group flex w-full min-w-0 items-center gap-sp-1 text-left"
      onClick={(event) => { event.stopPropagation(); if (row.id != null) setEditing(true); }}
    >
      <span className="truncate text-xs text-secondary">{row.note || "—"}</span>
      {row.id != null ? <Pencil size={11} className="shrink-0 text-meta opacity-0 transition-opacity group-hover:opacity-100" aria-hidden /> : null}
    </button>
  );
}
