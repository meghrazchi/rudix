export type ChartSeries = {
  key: string;
  /** Translated name for the legend, tooltip and table. */
  label: string;
};

export type ChartRow = {
  /** Date or name on the category axis; unique within the chart. */
  category: string;
  /** Value per series key; null leaves a gap instead of a false zero. */
  values: Readonly<Record<string, number | null>>;
};
