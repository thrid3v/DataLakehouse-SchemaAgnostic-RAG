import { TrendingUp, TrendingDown } from "lucide-react";
import { cn } from "@/lib/utils";

interface StatCardProps {
  label: string;
  value: string | number;
  trend?: {
    direction: "up" | "down";
    value: number;
  };
  className?: string;
}

export const StatCard = ({ label, value, trend, className }: StatCardProps) => (
  <div className={cn("bento-card p-8 text-center", className)}>
    <div className="condensed-header text-muted-foreground mb-4">{label}</div>
    <div className="text-6xl font-bold text-white mb-4">{value}</div>
    {trend && (
      <div className={cn(
        "inline-flex items-center gap-2 px-4 py-2 rounded-pill text-sm font-bold",
        trend.direction === "up" ? "bg-acid-lime/20 text-acid-lime" : "bg-safety-orange/20 text-safety-orange"
      )}>
        {trend.direction === "up" ? <TrendingUp className="h-4 w-4" /> : <TrendingDown className="h-4 w-4" />}
        {trend.value}%
      </div>
    )}
  </div>
);

interface LeaderboardItem {
  label: string;
  value: number;
  maxValue: number;
}

interface LeaderboardProps {
  items: LeaderboardItem[];
  className?: string;
}

export const Leaderboard = ({ items, className }: LeaderboardProps) => (
  <div className={cn("space-y-3", className)}>
    {items.map((item, idx) => (
      <div key={idx} className="relative">
        {/* Background progress bar */}
        <div 
          className="absolute inset-0 bg-acid-lime/10 rounded-pill transition-all"
          style={{ width: `${(item.value / item.maxValue) * 100}%` }}
        />
        {/* Content */}
        <div className="relative flex items-center justify-between px-5 py-3 rounded-pill bg-card-charcoal/50 backdrop-blur-sm">
          <div className="flex items-center gap-3">
            <span className="flex items-center justify-center w-7 h-7 rounded-full bg-acid-lime/20 text-acid-lime text-xs font-bold">
              {idx + 1}
            </span>
            <span className="font-medium">{item.label}</span>
          </div>
          <span className="text-acid-lime font-bold">{item.value.toLocaleString()}</span>
        </div>
      </div>
    ))}
  </div>
);

interface DataTableProps {
  data: Record<string, unknown>[];
  maxRows?: number;
}

const prettyHeader = (key: string) =>
  key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

const formatCell = (v: unknown): string => {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") {
    return Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  return String(v);
};

export const DataTable = ({ data, maxRows = 50 }: DataTableProps) => {
  if (!data || data.length === 0) return null;

  const keys = Object.keys(data[0]);
  const displayData = data.slice(0, maxRows);

  return (
    <div className="space-y-2">
      {/* Bounded box: horizontal scroll for wide results, vertical for long ones,
          so a big result never pushes the page layout around. */}
      <div className="rounded-card border border-border/40 overflow-hidden">
        <div className="max-h-[380px] overflow-auto custom-scrollbar">
          <table className="w-full text-sm border-collapse">
            <thead className="sticky top-0 z-10 bg-card-charcoal/95 backdrop-blur-sm">
              <tr>
                {keys.map((key, i) => (
                  <th
                    key={key}
                    className={cn(
                      "px-4 py-2.5 font-semibold text-xs uppercase tracking-wider text-muted-foreground whitespace-nowrap border-b border-border/40",
                      i === 0 ? "text-left" : "text-right"
                    )}
                  >
                    {prettyHeader(key)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {displayData.map((row, idx) => (
                <tr key={idx} className={cn("transition-colors hover:bg-acid-lime/5", idx % 2 === 1 && "bg-white/[0.02]")}>
                  {keys.map((key, i) => {
                    const isNum = typeof row[key] === "number";
                    return (
                      <td
                        key={key}
                        title={formatCell(row[key])}
                        className={cn(
                          "px-4 py-2.5 border-b border-border/20 max-w-[240px] truncate",
                          i === 0 ? "text-left font-medium text-foreground" : "text-right",
                          isNum ? "font-mono text-acid-lime" : "text-muted-foreground"
                        )}
                      >
                        {formatCell(row[key])}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      {data.length > maxRows && (
        <p className="text-xs text-muted-foreground text-center pt-1">
          Showing {maxRows} of {data.length.toLocaleString()} rows
        </p>
      )}
    </div>
  );
};
