import { useQuery } from "@tanstack/react-query";
import { Users, Heart, UserPlus, Repeat } from "lucide-react";
import KPICard from "./KPICard";
import { GlassChart, GlassBarChart, GlassDonutChart, chartColors } from "./Charts";
import { EmptyState, LoadingState, ErrorState } from "./StateComponents";
import {
  fetchCustomerSegmentation, fetchCLV, fetchMarketBasket,
} from "@/data/api";

const formatCurrency = (n: number) => {
  if (n >= 1_000_000) return `$${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `$${(n / 1_000).toFixed(1)}K`;
  return `$${n.toFixed(0)}`;
};

const CustomerTab = () => {
  const segmentsQuery = useQuery({ queryKey: ["customer-segmentation"], queryFn: fetchCustomerSegmentation });
  const clvQuery = useQuery({ queryKey: ["clv"], queryFn: fetchCLV });
  const basketQuery = useQuery({ queryKey: ["market-basket"], queryFn: () => fetchMarketBasket() });

  const segments = segmentsQuery.data ?? [];
  const clv = clvQuery.data ?? [];
  const basket = basketQuery.data ?? [];

  const loading = segmentsQuery.isLoading || clvQuery.isLoading;

  if (segmentsQuery.isError && clvQuery.isError) {
    return (
      <ErrorState
        title="Unable to load customer data"
        message={segmentsQuery.error instanceof Error ? segmentsQuery.error.message : "The analytics API could not be reached."}
        onRetry={() => { segmentsQuery.refetch(); clvQuery.refetch(); basketQuery.refetch(); }}
      />
    );
  }

  if (loading) return <LoadingState message="Loading customer data..." />;

  if (segments.length === 0 && clv.length === 0) return (
    <EmptyState
      title="No Customer Data"
      message="Your dataset doesn't contain customer records linked to transactions. To see CLV and segmentation, include user_id fields that join to your transaction data."
    />
  );

  const newSeg = segments.find((s) => s.customer_type === "New");
  const retSeg = segments.find((s) => s.customer_type === "Returning");
  const totalCustomers = segments.reduce((s, seg) => s + seg.customer_count, 0);
  const avgCLV = clv.length ? clv.reduce((s, c) => s + c.estimated_clv, 0) / clv.length : 0;

  const newPct = newSeg && retSeg ? Math.round((newSeg.order_count / (newSeg.order_count + retSeg.order_count)) * 100) : 0;
  const retPct = 100 - newPct;

  const donutData = [
    { name: "New Customers", value: newPct, fill: chartColors.purple },
    { name: "Returning", value: retPct, fill: chartColors.lavender },
  ];

  // Top CLV customers for bar chart
  const topCLV = clv.slice(0, 8).map((c) => ({
    segment: c.customer_name.split(" ")[0],
    clv: Math.round(c.estimated_clv),
  }));

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <KPICard title="Total Customers" value={totalCustomers.toLocaleString()} icon={<Users className="h-4 w-4" />} />
        <KPICard title="Avg CLV" value={formatCurrency(avgCLV)} icon={<Heart className="h-4 w-4" />} />
        <KPICard title="New : Returning" value={`${newPct}:${retPct}`} icon={<UserPlus className="h-4 w-4" />} />
        <KPICard
          title="Retention Revenue"
          value={retSeg ? formatCurrency(retSeg.total_revenue) : "..."}
          icon={<Repeat className="h-4 w-4" />}
          subtitle={retSeg ? `${retPct}% of total` : ""}
        />
      </div>

      <div className="grid lg:grid-cols-2 gap-6">
        <GlassChart title="New vs Returning Customers">
          <GlassDonutChart data={donutData} />
        </GlassChart>

        <GlassChart title="Top Customer Lifetime Value">
          <GlassBarChart data={topCLV} dataKey="clv" xKey="segment" color={chartColors.coral} />
        </GlassChart>
      </div>

      <GlassChart title="🛒 Market Basket Analysis — Frequently Co-Purchased">
        {basket.length === 0 ? (
          <p className="text-sm text-muted-foreground text-center py-8">
            Not enough co-purchase data yet. Market basket analysis requires multiple products per transaction.
          </p>
        ) : (
          <div className="grid md:grid-cols-2 lg:grid-cols-3 gap-4">
            {basket.slice(0, 6).map((pair) => (
              <div key={`${pair.product_a}-${pair.product_b}`} className="glass-card-hover p-4 text-center">
                <div className="flex items-center justify-center gap-3 mb-3">
                  <span className="px-3 py-1 rounded-full bg-primary/10 text-primary text-sm font-medium">{pair.product_a_name}</span>
                  <span className="text-muted-foreground text-xs">+</span>
                  <span className="px-3 py-1 rounded-full bg-secondary/10 text-secondary text-sm font-medium">{pair.product_b_name}</span>
                </div>
                <div className="text-xs text-muted-foreground">
                  Bought together: <span className="text-foreground font-medium">{pair.times_bought_together} times</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </GlassChart>
    </div>
  );
};

export default CustomerTab;
