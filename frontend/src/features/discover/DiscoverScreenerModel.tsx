import type { Dispatch, SetStateAction } from "react";
import type { NavigateFunction } from "react-router-dom";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { AddToPoolButton } from "@/features/pool/AddToPoolButton";
import type { ScreenerResponse, ScreenerResult } from "@/api/schemas/discover";

interface ColumnContext {
  resp?: ScreenerResponse;
  selected: Set<string>;
  setSelected: Dispatch<SetStateAction<Set<string>>>;
  ranQuery: string;
  note: string;
}

function selectionColumn({
  resp,
  selected,
  setSelected,
}: ColumnContext): Column<ScreenerResult> {
  const codes = (resp?.items ?? [])
    .map((row) => row.ts_code)
    .filter((code): code is string => !!code);
  const allChecked =
    codes.length > 0 && codes.every((code) => selected.has(code));
  const toggle = (code: string) =>
    setSelected((previous) => {
      const next = new Set(previous);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return next;
    });
  return {
    key: "_check",
    header: (
      <input
        type="checkbox"
        aria-label="全选"
        checked={allChecked}
        onChange={() => setSelected(allChecked ? new Set() : new Set(codes))}
        className="accent-[var(--brand)]"
      />
    ),
    width: "36px",
    render: (row) =>
      row.ts_code ? (
        <input
          type="checkbox"
          aria-label={`选中 ${row.ts_code}`}
          checked={selected.has(row.ts_code)}
          onChange={() => toggle(row.ts_code!)}
          onClick={(event) => event.stopPropagation()}
          className="accent-[var(--brand)]"
        />
      ) : null,
  };
}

const nameColumn: Column<ScreenerResult> = {
  key: "name",
  header: "标的",
  width: "1.6fr",
  render: (row) => (
    <span className="flex min-w-0 flex-col">
      <span className="truncate text-primary">
        {row.name ?? row.ts_code ?? "—"}
      </span>
      <Num
        value={row.ts_code ?? null}
        kind="code"
        className="text-[11px] text-meta"
      />
    </span>
  ),
};

function dynamicColumns(resp?: ScreenerResponse): Column<ScreenerResult>[] {
  return (resp?.columns ?? []).map((column) => ({
    key: column,
    header: column,
    width: "1fr",
    align: "right",
    render: (row) => {
      const raw = row.raw as Record<string, unknown> | null | undefined;
      const value =
        raw?.[column] ?? (row as unknown as Record<string, unknown>)[column];
      return typeof value === "number" ? (
        <Num value={value} kind="plain" />
      ) : (
        <span className="text-secondary">
          {value == null ? "—" : String(value)}
        </span>
      );
    },
  }));
}

function poolColumn({ ranQuery, note }: ColumnContext): Column<ScreenerResult> {
  return {
    key: "_pool",
    header: "候选",
    width: "52px",
    align: "right",
    render: (row) =>
      row.ts_code ? (
        <AddToPoolButton
          compact
          items={[{ ts_code: row.ts_code, stock_name: row.name }]}
          source="SCREENER"
          sourceRefId={ranQuery}
          note={note}
        />
      ) : null,
  };
}

export function buildScreenerColumns(
  context: ColumnContext,
): Column<ScreenerResult>[] {
  return [
    selectionColumn(context),
    nameColumn,
    ...dynamicColumns(context.resp),
    poolColumn(context),
  ];
}

export function ScreenerDataTable({
  columns,
  rows,
  navigate,
}: {
  columns: Column<ScreenerResult>[];
  rows: ScreenerResult[];
  navigate: NavigateFunction;
}) {
  return (
    <DataTable
      columns={columns}
      rows={rows}
      rowKey={(row, index) => `${row.ts_code ?? index}`}
      onRowClick={(row) => row.ts_code && navigate(`/s/${row.ts_code}`)}
      maxHeight={420}
    />
  );
}
