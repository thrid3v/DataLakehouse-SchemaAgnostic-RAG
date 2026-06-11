import { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface KPICardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  icon: ReactNode;
  trend?: number;
  className?: string;
  loading?: boolean;
}

const KPICard = ({ title, value, subtitle, icon, trend, className, loading }: KPICardProps) => (
  <div
    className={cn(
      "kpi-card group animate-fade-in transition-transform duration-300 hover:-translate-y-1",
      className
    )}
  >
    <div className="flex items-start justify-between mb-5">
      <span className="text-xs font-bold uppercase tracking-widest text-deep-charcoal/70">{title}</span>
      <span className="flex items-center justify-center w-9 h-9 rounded-full bg-deep-charcoal/15 text-deep-charcoal">
        {icon}
      </span>
    </div>
    <div className="text-4xl font-bold font-display tracking-tight text-deep-charcoal mb-2">
      {loading ? (
        <span className="block h-9 w-24 rounded-md bg-deep-charcoal/10 animate-pulse" />
      ) : (
        value
      )}
    </div>
    <div className="flex items-center gap-2 min-h-[1.25rem]">
      {subtitle && <span className="text-xs font-medium text-deep-charcoal/60">{subtitle}</span>}
      {trend !== undefined && (
        <span
          className={cn(
            "text-xs font-bold px-2.5 py-0.5 rounded-pill bg-deep-charcoal text-white",
            trend < 0 && "opacity-80"
          )}
        >
          {trend >= 0 ? "↑" : "↓"} {Math.abs(trend)}%
        </span>
      )}
    </div>
  </div>
);

export default KPICard;
