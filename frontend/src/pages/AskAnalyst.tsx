import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { askAnalyst, TextToSqlResponse } from '@/services/textToSql';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Sparkles, AlertTriangle, Lightbulb, Code2, Table2, History, ArrowRight } from 'lucide-react';
import { cn } from '@/lib/utils';
import { fetchPlatformStats } from '@/data/api';
import { StatCard, Leaderboard, DataTable } from '@/components/analyst/DataComponents';
import { ActionCard, SessionHistory, SystemStatus, quickActions } from '@/components/analyst/MissionControlComponents';

function ResultCard({ title, rows, children }: { title: string; rows: number; children: React.ReactNode }) {
    return (
        <div className="bento-card p-5">
            <div className="flex items-center justify-between mb-4">
                <h3 className="condensed-header text-muted-foreground flex items-center gap-2">
                    <Table2 className="h-3.5 w-3.5 text-acid-lime" />
                    {title}
                </h3>
                <span className="text-xs text-muted-foreground font-mono">{rows.toLocaleString()} {rows === 1 ? "row" : "rows"}</span>
            </div>
            {children}
        </div>
    );
}

export default function AskAnalyst() {
    const [question, setQuestion] = useState('');
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState<TextToSqlResponse | null>(null);
    const [history, setHistory] = useState<Array<{ question: string; timestamp: Date; response: TextToSqlResponse }>>([]);

    // Real data-source status for the System Status strip (no hardcoded "live").
    const { data: platform } = useQuery({ queryKey: ["platform-stats"], queryFn: fetchPlatformStats });
    const statusSources = (platform?.sources ?? []).map((s) => ({
        name: s.name,
        status: (s.status === "live" ? "live" : "offline") as "live" | "syncing" | "offline",
    }));

    async function handleSubmit(e?: React.FormEvent) {
        if (e) e.preventDefault();
        if (!question.trim()) return;

        setLoading(true);
        try {
            const response = await askAnalyst(question);
            setResult(response);
            setHistory(prev => [...prev, { question, timestamp: new Date(), response }]);
            setQuestion('');
        } catch (err) {
            setResult({
                question,
                error: err instanceof Error ? err.message : "An error occurred",
                sql: null,
                data: [],
                summary: null,
                row_count: 0
            });
        } finally {
            setLoading(false);
        }
    }

    const handleQuickAction = (actionQuestion: string) => {
        setQuestion(actionQuestion);
        setTimeout(() => {
            const form = document.querySelector('form');
            if (form) form.requestSubmit();
        }, 100);
    };

    const handleHistoryClick = (q: string) => {
        setQuestion(q);
    };

    // Detect data type and render appropriate component
    const renderDataResponse = () => {
        if (!result || result.error || !result.data || result.data.length === 0) return null;

        // Single metric (1 row, 1-2 columns)
        if (result.data.length === 1 && Object.keys(result.data[0]).length <= 2) {
            const keys = Object.keys(result.data[0]);
            const valueKey = keys.find(k => typeof result.data[0][k] === 'number') || keys[0];
            const value = result.data[0][valueKey];

            const formatStatValue = (v: number, key: string): string => {
                const isCurrency = /revenue|amount|spend|total|price|cost|profit|sales/i.test(key);
                if (isCurrency) {
                    if (Math.abs(v) >= 1_000_000) return `$${(v / 1_000_000).toFixed(2)}M`;
                    if (Math.abs(v) >= 1_000) return `$${(v / 1_000).toFixed(1)}K`;
                    return `$${v.toFixed(2)}`;
                }
                return v.toLocaleString();
            };

            return (
                <StatCard
                    label={result.question}
                    value={typeof value === 'number' ? formatStatValue(value, valueKey) : String(value)}
                />
            );
        }

        // Leaderboard (list with numeric values)
        const keys = Object.keys(result.data[0]);
        const hasNumericValue = keys.some(k => typeof result.data[0][k] === 'number');

        if (hasNumericValue && result.data.length > 1 && result.data.length <= 10) {
            const labelKey = keys.find(k => typeof result.data[0][k] === 'string') || keys[0];
            const valueKey = keys.find(k => typeof result.data[0][k] === 'number') || keys[1];
            const maxValue = Math.max(...result.data.map(row => Number(row[valueKey]) || 0));

            const items = result.data.map(row => ({
                label: String(row[labelKey]),
                value: Number(row[valueKey]) || 0,
                maxValue
            }));

            return (
                <ResultCard title="Ranking" rows={result.data.length}>
                    <Leaderboard items={items} />
                </ResultCard>
            );
        }

        // Default: Data table
        return (
            <ResultCard title="Results" rows={result.data.length}>
                <DataTable data={result.data} />
            </ResultCard>
        );
    };

    return (
        <div className="h-full flex flex-col">
            {/* System Status Strip — reflects real Gold-layer availability */}
            {statusSources.length > 0 && (
                <div className="mb-4 overflow-x-auto">
                    <SystemStatus sources={statusSources} />
                </div>
            )}

            {/* Responsive 2-column layout — stacks on mobile, splits on large screens */}
            <div className="flex flex-col lg:flex-row gap-6 flex-1">
                {/* Main Column - Workspace */}
                <div className="w-full lg:flex-[0_0_75%] flex flex-col gap-6">
                    {/* Hero Card - Ask Question */}
                    <div className="bento-card p-6">
                        <div className="flex items-center gap-3 mb-4">
                            <div className="flex items-center justify-center w-10 h-10 rounded-full bg-acid-lime/10">
                                <Sparkles className="h-5 w-5 text-acid-lime" />
                            </div>
                            <div>
                                <h1 className="text-xl font-bold gradient-text">AI Data Analyst</h1>
                                <p className="text-xs text-muted-foreground">Ask questions in plain English</p>
                            </div>
                        </div>

                        <form onSubmit={handleSubmit} className="flex gap-3">
                            <Input
                                value={question}
                                onChange={(e) => setQuestion(e.target.value)}
                                placeholder="e.g., What is my total revenue?"
                                disabled={loading}
                                className="flex-1 rounded-pill h-11 px-5 bg-deep-charcoal border-border/30 focus:border-acid-lime"
                            />
                            <Button
                                type="submit"
                                disabled={loading || !question.trim()}
                                className="pill-button h-11 px-6 flex items-center gap-1.5"
                            >
                                {loading ? 'Analyzing...' : <>Ask <ArrowRight className="h-4 w-4" /></>}
                            </Button>
                        </form>

                        {/* Quick Actions — shown only before first query */}
                        {!result && (
                            <div className="grid grid-cols-2 gap-3 mt-4">
                                {quickActions.map((action) => (
                                    <ActionCard
                                        key={action.title}
                                        title={action.title}
                                        description={action.description}
                                        icon={action.icon}
                                        onClick={() => handleQuickAction(action.question)}
                                    />
                                ))}
                            </div>
                        )}
                    </div>

                    {/* Result Stage */}
                    {result && (
                        <div className="space-y-4">
                            {result.error ? (
                                <div className="bento-card p-5 border border-safety-orange/40">
                                    <h3 className="condensed-header text-safety-orange mb-2 flex items-center gap-2">
                                        <AlertTriangle className="h-3.5 w-3.5" /> Error
                                    </h3>
                                    <p className="text-muted-foreground leading-relaxed text-sm">{result.error}</p>
                                </div>
                            ) : (
                                <>
                                    {/* Answer Summary */}
                                    {result.summary && (
                                        <div className="bento-card p-5 bg-acid-lime/[0.06] border border-acid-lime/25">
                                            <h3 className="condensed-header text-acid-lime mb-2 flex items-center gap-2">
                                                <Lightbulb className="h-3.5 w-3.5" /> Answer
                                            </h3>
                                            <p className="text-foreground/90 leading-relaxed">{result.summary}</p>
                                        </div>
                                    )}

                                    {/* Data Visualization */}
                                    {renderDataResponse()}

                                    {/* SQL Query */}
                                    {result.sql && (
                                        <div className="bento-card p-5">
                                            <h3 className="condensed-header text-muted-foreground mb-3 flex items-center gap-2">
                                                <Code2 className="h-3.5 w-3.5 text-acid-lime" /> Generated SQL
                                            </h3>
                                            <pre className="bg-deep-charcoal p-4 rounded-card overflow-x-auto text-xs font-mono border border-border/30 max-h-48 overflow-y-auto custom-scrollbar">
                                                <code className="text-acid-lime">{result.sql}</code>
                                            </pre>
                                        </div>
                                    )}
                                </>
                            )}
                        </div>
                    )}
                </div>

                {/* Right Column - Session History */}
                <div className="w-full lg:flex-[0_0_25%]">
                    <div className="bento-card p-5 h-full max-h-[600px] overflow-y-auto custom-scrollbar">
                        <h3 className="condensed-header text-muted-foreground mb-4 flex items-center gap-2">
                            <History className="h-3.5 w-3.5 text-acid-lime" /> History
                        </h3>
                        <SessionHistory
                            history={history.map(h => ({ question: h.question, timestamp: h.timestamp }))}
                            onSelect={handleHistoryClick}
                        />
                    </div>
                </div>
            </div>
        </div>
    );
}
