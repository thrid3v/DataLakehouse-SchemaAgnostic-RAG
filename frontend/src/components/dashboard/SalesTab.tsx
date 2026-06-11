import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { IndianRupee, ShoppingCart, TrendingUp, CreditCard, Upload } from "lucide-react";
import KPICard from "./KPICard";
import { GlassChart, GlassBarChart, GlassLineChart, chartColors } from "./Charts";
import { ErrorState } from "./StateComponents";
import { Button } from "@/components/ui/button";
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import {
  fetchSummaryKPIs, fetchRevenueTimeseries, fetchCitySales, fetchTopProducts,
} from "@/data/api";

const formatCurrency = (n: number) => {
  if (n >= 1_000_000) return `$${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `$${(n / 1_000).toFixed(1)}K`;
  return `$${n.toFixed(0)}`;
};

const MONTH_ABBR = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];

const SalesTab = () => {
  const [period, setPeriod] = useState<"daily" | "monthly">("daily");

  const kpisQuery = useQuery({ queryKey: ["kpis"], queryFn: fetchSummaryKPIs });
  const citiesQuery = useQuery({ queryKey: ["city-sales"], queryFn: fetchCitySales });
  const productsQuery = useQuery({ queryKey: ["top-products"], queryFn: () => fetchTopProducts(10) });
  const revenueQuery = useQuery({
    queryKey: ["revenue-timeseries", period],
    queryFn: () => fetchRevenueTimeseries(period),
  });

  const kpis = kpisQuery.data ?? null;
  const revenue = revenueQuery.data ?? [];
  const cities = citiesQuery.data ?? [];
  const products = productsQuery.data ?? [];

  // A hard failure on the primary KPI call means the API is unreachable — surface it.
  if (kpisQuery.isError) {
    return (
      <ErrorState
        title="Unable to load sales analytics"
        message={kpisQuery.error instanceof Error ? kpisQuery.error.message : "The analytics API could not be reached."}
        onRetry={() => kpisQuery.refetch()}
      />
    );
  }

  const kpisLoading = kpisQuery.isLoading;

  const revenueData = revenue.map((r) => ({
    label: period === "daily"
      ? (r.full_date ? new Date(r.full_date).toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "")
      : `${MONTH_ABBR[(r.month ?? 1) - 1]} ${r.year}`,
    revenue: r.revenue,
  }));

  const cityData = cities.map((c) => ({ city: c.city, revenue: c.total_revenue }));

  const hasData = kpis !== null && kpis.total_orders > 0;
  const isLoaded = kpis !== null;

  return (
    <div className="space-y-8">
      {/* No-data banner — shown only after load confirms zero records */}
      {isLoaded && !hasData && (
        <div className="flex items-start gap-4 rounded-2xl border border-acid-lime/20 bg-acid-lime/5 px-6 py-5">
          <div className="mt-0.5 rounded-full bg-acid-lime/10 p-2">
            <Upload className="h-5 w-5 text-acid-lime" />
          </div>
          <div>
            <p className="font-semibold text-acid-lime">No data yet</p>
            <p className="text-sm text-muted-foreground mt-1">
              Upload a CSV dataset using the{" "}
              <span className="text-acid-lime font-medium">Upload</span> button in the sidebar
              to start seeing analytics. The pipeline runs automatically after each upload.
            </p>
          </div>
        </div>
      )}

      <div className="grid grid-cols-2 md:grid-cols-2 lg:grid-cols-4 gap-6">
        <KPICard title="Total Revenue" loading={kpisLoading} value={kpis ? formatCurrency(kpis.total_revenue) : "—"} icon={<IndianRupee className="h-4 w-4" />} />
        <KPICard title="Total Orders" loading={kpisLoading} value={kpis ? kpis.total_orders.toLocaleString() : "—"} icon={<ShoppingCart className="h-4 w-4" />} />
        <KPICard title="Active Users" loading={kpisLoading} value={kpis ? kpis.active_users.toLocaleString() : "—"} icon={<TrendingUp className="h-4 w-4" />} />
        <KPICard title="Avg Order Value" loading={kpisLoading} value={kpis && kpis.total_orders > 0 ? formatCurrency(kpis.total_revenue / kpis.total_orders) : "—"} icon={<CreditCard className="h-4 w-4" />} />
      </div>

      <div className="grid lg:grid-cols-2 gap-8">
        <GlassChart
          title="Revenue Trends"
          actions={revenueData.length > 0 ? (
            <div className="flex gap-2">
              <Button
                size="sm"
                variant={period === "daily" ? "default" : "ghost"}
                onClick={() => setPeriod("daily")}
                className={cn(
                  "text-xs h-8 rounded-pill transition-all",
                  period === "daily"
                    ? "bg-acid-lime text-deep-charcoal hover:bg-acid-lime/90 shadow-[0_0_15px_rgba(180,127,232,0.45)]"
                    : "hover:bg-acid-lime/10 hover:text-acid-lime"
                )}
              >
                Daily
              </Button>
              <Button
                size="sm"
                variant={period === "monthly" ? "default" : "ghost"}
                onClick={() => setPeriod("monthly")}
                className={cn(
                  "text-xs h-8 rounded-pill transition-all",
                  period === "monthly"
                    ? "bg-acid-lime text-deep-charcoal hover:bg-acid-lime/90 shadow-[0_0_15px_rgba(180,127,232,0.45)]"
                    : "hover:bg-acid-lime/10 hover:text-acid-lime"
                )}
              >
                Monthly
              </Button>
            </div>
          ) : undefined}
        >
          {revenueData.length > 0
            ? <GlassLineChart data={revenueData} lines={[{ key: "revenue", color: chartColors.purple }]} xKey="label" />
            : <p className="text-sm text-muted-foreground text-center py-12">No transaction data available yet.</p>
          }
        </GlassChart>

        <GlassChart title="City-Wise Sales (Top 10)">
          {cityData.length > 0
            ? <GlassBarChart data={cityData} dataKey="revenue" xKey="city" color={chartColors.coral} />
            : <p className="text-sm text-muted-foreground text-center py-12">No city sales data available. Ensure your dataset includes customer location fields.</p>
          }
        </GlassChart>
      </div>

      <GlassChart title="Top Selling Products">
        <div className="overflow-auto">
          <Table>
            <TableHeader>
              <TableRow className="border-border/30">
                <TableHead>Product</TableHead>
                <TableHead>Category</TableHead>
                <TableHead className="text-right">Revenue</TableHead>
                <TableHead className="text-right">Units</TableHead>
                <TableHead className="text-right">Avg Price</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {products.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={5} className="text-center text-muted-foreground py-8">
                    No product data available. Ensure your dataset includes product_id and product_name fields.
                  </TableCell>
                </TableRow>
              ) : products.map((p, idx) => (
                <TableRow key={`product-${idx}`} className="border-border/20">
                  <TableCell className="font-medium">{p.product_name}</TableCell>
                  <TableCell><span className="px-2.5 py-1 text-xs rounded-pill bg-acid-lime/10 text-acid-lime">{p.category}</span></TableCell>
                  <TableCell className="text-right">{formatCurrency(p.total_revenue)}</TableCell>
                  <TableCell className="text-right">{p.units_sold.toLocaleString()}</TableCell>
                  <TableCell className="text-right">${p.avg_sale_price.toFixed(2)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </GlassChart>
    </div>
  );
};

export default SalesTab;
