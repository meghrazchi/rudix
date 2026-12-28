import type { ReactNode } from "react";

export type SortDirection = "asc" | "desc";
export type TableSort = { columnId: string; direction: SortDirection };

export type TableColumn<Row> = {
  id: string;
  /** Translated column heading. */
  header: string;
  cell: (row: Row) => ReactNode;
  /** Makes the column sortable; the value is compared on the client. */
  sortValue?: (row: Row) => string | number | null;
  /** Sortable on the server (with `onSortChange`), without a `sortValue`. */
  sortable?: boolean;
  align?: "start" | "end";
  /** Hidden until chosen in "Columns". */
  defaultHidden?: boolean;
  /** Left out on narrow screens; the row's drawer still has to show it. */
  hideOnPhone?: boolean;
};

/** One filter with a fixed list of values, shown as a chip. */
export type TableFilter = {
  id: string;
  label: string;
  options: readonly { value: string; label: string }[];
  /** Null means "no filter". */
  value: string | null;
  /** Value the list starts with; an empty list then is not "no matches". */
  initial?: string;
  onChange: (value: string | null) => void;
};

export type TableSearch = {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
};

/** Numbered pages, or "load more" for cursor-paged endpoints. */
export type TablePaging =
  | {
      kind: "pages";
      page: number;
      pageSize: number;
      total: number;
      onPageChange: (page: number) => void;
    }
  | {
      kind: "more";
      shown: number;
      total?: number;
      hasMore: boolean;
      isLoadingMore: boolean;
      onLoadMore: () => void;
    };
