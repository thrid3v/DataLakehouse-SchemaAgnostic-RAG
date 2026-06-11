import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { ArrowRight, CheckCircle2, Sparkles, Table2 } from "lucide-react";

const IGNORE = "__ignore__";

interface ColumnMapperProps {
    fileHeaders: string[];
    recommendedMapping: Record<string, string>;
    detectedType: string;
    sampleData?: Record<string, unknown>[];
    onConfirm: (mapping: Record<string, string>, fileType: string) => void;
    onCancel: () => void;
}

// Target columns per file type — mirrors the backend's required_columns
const fileTypeColumns: Record<string, { name: string; required: boolean }[]> = {
    transactions: [
        { name: "transaction_id", required: true },
        { name: "user_id", required: false },
        { name: "product_id", required: false },
        { name: "timestamp", required: false },
        { name: "amount", required: true },
        { name: "price", required: false },
        { name: "quantity", required: false },
        { name: "store_id", required: false },
    ],
    users: [
        { name: "user_id", required: true },
        { name: "name", required: false },
        { name: "email", required: false },
        { name: "city", required: false },
        { name: "signup_date", required: false },
    ],
    products: [
        { name: "product_id", required: true },
        { name: "product_name", required: false },
        { name: "category", required: false },
        { name: "price", required: false },
    ],
    inventory: [
        { name: "product_id", required: true },
        { name: "store_id", required: false },
        { name: "stock_level", required: true },
        { name: "reorder_point", required: false },
        { name: "last_restock_date", required: false },
        { name: "stock_status", required: false },
    ],
    shipments: [
        { name: "shipment_id", required: true },
        { name: "transaction_id", required: false },
        { name: "carrier", required: false },
        { name: "shipped_date", required: false },
        { name: "delivered_date", required: false },
        { name: "delivery_days", required: false },
        { name: "tracking_number", required: false },
        { name: "status", required: false },
        { name: "shipping_cost", required: false },
    ],
};

const fileTypeLabels: Record<string, string> = {
    transactions: "Transactions",
    users: "Users / Customers",
    products: "Products",
    inventory: "Inventory",
    shipments: "Shipments",
};

const ColumnMapper = ({
    fileHeaders,
    recommendedMapping,
    detectedType,
    sampleData,
    onConfirm,
    onCancel,
}: ColumnMapperProps) => {
    const [mapping, setMapping] = useState<Record<string, string>>(recommendedMapping);
    const [fileType, setFileType] = useState(
        detectedType in fileTypeColumns ? detectedType : "transactions"
    );

    const targetColumns = fileTypeColumns[fileType] || fileTypeColumns.transactions;

    const handleMappingChange = (systemCol: string, userCol: string) => {
        setMapping((prev) => {
            if (userCol === IGNORE) {
                const { [systemCol]: _removed, ...rest } = prev;
                return rest;
            }
            return { ...prev, [systemCol]: userCol };
        });
    };

    const handleConfirm = () => {
        // Strip ignored/empty entries before sending to the backend
        const clean = Object.fromEntries(
            Object.entries(mapping).filter(([, v]) => v && v !== IGNORE)
        );
        onConfirm(clean, fileType);
    };

    const previewFor = (header: string | undefined): string => {
        if (!header || !sampleData?.length) return "";
        const vals = sampleData
            .map((row) => row[header])
            .filter((v) => v !== null && v !== undefined)
            .slice(0, 2);
        return vals.map(String).join(" · ");
    };

    return (
        <div className="space-y-4">
            {/* File Type Selection */}
            <div className="glass-card p-4 flex items-center gap-4">
                <div className="flex items-center gap-2">
                    <Sparkles className="h-4 w-4 text-acid-lime" />
                    <label className="text-sm font-medium">Dataset type</label>
                </div>
                <Select value={fileType} onValueChange={setFileType}>
                    <SelectTrigger className="w-[220px] rounded-xl bg-muted/40 border-white/10">
                        <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                        {Object.entries(fileTypeLabels).map(([value, label]) => (
                            <SelectItem key={value} value={value}>
                                {label}
                            </SelectItem>
                        ))}
                    </SelectContent>
                </Select>
                {detectedType && (
                    <span className="text-xs text-muted-foreground">
                        auto-detected:{" "}
                        <span className="text-acid-lime font-medium">{fileTypeLabels[detectedType] ?? detectedType}</span>
                    </span>
                )}
            </div>

            {/* Column Mapping Table */}
            <div className="glass-card p-4">
                <div className="flex items-center gap-2 text-xs condensed-header text-muted-foreground pb-3 border-b border-white/[0.06]">
                    <Table2 className="h-3.5 w-3.5" />
                    <div className="flex-1">System Column</div>
                    <div className="w-4" />
                    <div className="flex-1">Your Column</div>
                </div>

                <div className="divide-y divide-white/[0.04]">
                    {targetColumns.map((col) => (
                        <div key={col.name} className="flex items-center gap-3 py-2.5">
                            <div className="flex-1 flex items-center gap-2">
                                <span className="text-sm font-mono text-foreground/90">{col.name}</span>
                                {col.required && <span className="text-xs text-neon-pink">*</span>}
                            </div>
                            <ArrowRight className="h-4 w-4 text-acid-lime/50" />
                            <div className="flex-1">
                                <Select
                                    value={mapping[col.name] ?? undefined}
                                    onValueChange={(value) => handleMappingChange(col.name, value)}
                                >
                                    <SelectTrigger className="w-full rounded-xl bg-muted/40 border-white/10">
                                        <SelectValue placeholder="— not mapped —" />
                                    </SelectTrigger>
                                    <SelectContent>
                                        <SelectItem value={IGNORE}>
                                            <span className="text-muted-foreground">— not mapped —</span>
                                        </SelectItem>
                                        {fileHeaders.map((header) => (
                                            <SelectItem key={header} value={header}>
                                                {header}
                                            </SelectItem>
                                        ))}
                                    </SelectContent>
                                </Select>
                                {previewFor(mapping[col.name]) && (
                                    <p className="text-[11px] text-muted-foreground/70 mt-1 truncate font-mono">
                                        {previewFor(mapping[col.name])}
                                    </p>
                                )}
                            </div>
                        </div>
                    ))}
                </div>
            </div>

            {/* Info Message */}
            <div className="text-xs text-muted-foreground bg-acid-lime/5 p-3 rounded-xl border border-acid-lime/15 flex items-center gap-2">
                <CheckCircle2 className="h-3.5 w-3.5 text-acid-lime shrink-0" />
                Unmapped columns are filled with sensible defaults. Required fields are marked with *.
            </div>

            {/* Actions */}
            <div className="flex gap-3 justify-end">
                <Button variant="outline" onClick={onCancel} className="rounded-pill border-white/10 hover:bg-white/5">
                    Cancel
                </Button>
                <Button
                    onClick={handleConfirm}
                    className="rounded-pill bg-gradient-to-r from-acid-lime to-safety-orange text-deep-charcoal font-semibold hover:shadow-[0_0_24px_rgba(180,127,232,0.45)] hover:scale-[1.03] transition-all"
                >
                    Process File
                    <ArrowRight className="ml-1.5 h-4 w-4" />
                </Button>
            </div>
        </div>
    );
};

export default ColumnMapper;
