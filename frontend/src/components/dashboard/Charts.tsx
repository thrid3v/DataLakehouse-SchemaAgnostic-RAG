import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, AreaChart, Area, PieChart, Pie, Cell, Legend, CartesianGrid } from "recharts";

/**
 * Single source of truth for chart colors — mirrors the Neo-Bento palette.
 * Recharts needs literal color strings, so tabs import these instead of
 * hardcoding hex/hsl values per chart.
 */
export const chartColors = {
  purple: "#B47FE8",
  coral: "#F2512C",
  lavender: "#C9A8F5",
  yellow: "#E8F035",
  green: "#34D399",
  red: "#EF4444",
};

/** Ordered palette for categorical series (pies, multi-category bars). */
export const chartSeries = [
  chartColors.purple,
  chartColors.coral,
  chartColors.lavender,
  chartColors.yellow,
  chartColors.green,
];

const chartTooltipStyle = {
  contentStyle: {
    background: "rgba(13, 13, 13, 0.95)",
    border: "1px solid rgba(180, 127, 232, 0.25)",
    borderRadius: "12px",
    color: "#FFFFFF",
    fontSize: "12px",
    padding: "12px",
    boxShadow: "0 8px 32px -8px rgba(0,0,0,0.8), 0 0 20px -5px rgba(180,127,232,0.15)",
    backdropFilter: "blur(12px)",
  },
};

const axisTick = { fill: "hsl(217, 18%, 55%)", fontSize: 11 };

interface GlassChartProps {
  title: string;
  children: React.ReactNode;
  className?: string;
  actions?: React.ReactNode;
}

export const GlassChart = ({ title, children, className, actions }: GlassChartProps) => (
  <div className={`bento-card p-6 animate-fade-in hover:border-acid-lime/20 transition-colors ${className || ""}`}>
    <div className="flex items-center justify-between mb-6">
      <h3 className="condensed-header text-muted-foreground">
        <span className="inline-block w-1.5 h-1.5 rounded-full bg-accent-purple mr-2 align-middle shadow-[0_0_8px_rgba(180,127,232,0.8)]" />
        {title}
      </h3>
      {actions}
    </div>
    {children}
  </div>
);

type ChartDatum = Record<string, string | number | null | undefined>;

export const GlassBarChart = ({ data, dataKey, xKey, color = chartColors.purple, height = 300 }: { data: ChartDatum[]; dataKey: string; xKey: string; color?: string; height?: number }) => (
  <ResponsiveContainer width="100%" height={height}>
    <BarChart data={data} barGap={8}>
      <defs>
        <linearGradient id={`barGrad-${dataKey}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity={0.95} />
          <stop offset="100%" stopColor={color} stopOpacity={0.35} />
        </linearGradient>
      </defs>
      <CartesianGrid strokeDasharray="3 6" stroke="rgba(148,163,184,0.08)" vertical={false} />
      <XAxis dataKey={xKey} tick={axisTick} axisLine={false} tickLine={false} />
      <YAxis tick={axisTick} axisLine={false} tickLine={false} />
      <Tooltip {...chartTooltipStyle} cursor={{ fill: "rgba(180,127,232,0.08)" }} />
      <Bar dataKey={dataKey} fill={`url(#barGrad-${dataKey})`} radius={[8, 8, 0, 0]} />
    </BarChart>
  </ResponsiveContainer>
);

export const GlassLineChart = ({ data, lines, xKey, height = 300 }: { data: ChartDatum[]; lines: { key: string; color: string; name?: string }[]; xKey: string; height?: number }) => (
  <ResponsiveContainer width="100%" height={height}>
    <AreaChart data={data}>
      <defs>
        {lines.map((l) => (
          <linearGradient key={l.key} id={`areaGrad-${l.key}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={l.color} stopOpacity={0.35} />
            <stop offset="100%" stopColor={l.color} stopOpacity={0} />
          </linearGradient>
        ))}
      </defs>
      <CartesianGrid strokeDasharray="3 6" stroke="rgba(148,163,184,0.08)" vertical={false} />
      <XAxis dataKey={xKey} tick={axisTick} axisLine={false} tickLine={false} />
      <YAxis tick={axisTick} axisLine={false} tickLine={false} />
      <Tooltip {...chartTooltipStyle} />
      {lines.map((l) => (
        <Area
          key={l.key}
          type="monotone"
          dataKey={l.key}
          stroke={l.color}
          strokeWidth={2.5}
          fill={`url(#areaGrad-${l.key})`}
          dot={false}
          activeDot={{ r: 5, fill: l.color, stroke: "rgba(255,255,255,0.4)", strokeWidth: 2 }}
          name={l.name || l.key}
        />
      ))}
      {lines.length > 1 && <Legend wrapperStyle={{ fontSize: "11px" }} />}
    </AreaChart>
  </ResponsiveContainer>
);

export const GlassDonutChart = ({ data, height = 250 }: { data: { name: string; value: number; fill: string }[]; height?: number }) => (
  <ResponsiveContainer width="100%" height={height}>
    <PieChart>
      <Pie data={data} cx="50%" cy="50%" innerRadius={60} outerRadius={90} paddingAngle={4} cornerRadius={6} dataKey="value" label={({ name, value }) => `${name}: ${value}%`} labelLine={false}>
        {data.map((entry, i) => (
          <Cell key={i} fill={entry.fill} stroke="transparent" />
        ))}
      </Pie>
      <Tooltip {...chartTooltipStyle} />
    </PieChart>
  </ResponsiveContainer>
);
