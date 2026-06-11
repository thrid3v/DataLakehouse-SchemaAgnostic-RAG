import { useState, useRef, useCallback } from "react";
import { Upload, X, CheckCircle, Loader2, AlertCircle, FileSpreadsheet, ScanSearch, Workflow } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { scanFile, processFile, type ScanResult } from "@/data/api";
import ColumnMapper from "../ingestion/ColumnMapper";

interface DataUploaderProps {
    onUploadComplete?: () => void;
}

type UploadStep = "upload" | "map" | "processing" | "complete";

const steps: { id: UploadStep; label: string }[] = [
    { id: "upload", label: "Upload" },
    { id: "map", label: "Map Columns" },
    { id: "processing", label: "Pipeline" },
    { id: "complete", label: "Done" },
];

const StepIndicator = ({ current }: { current: UploadStep }) => {
    const currentIdx = steps.findIndex((s) => s.id === current);
    return (
        <div className="flex items-center justify-center gap-0 mb-5">
            {steps.map((s, i) => (
                <div key={s.id} className="flex items-center">
                    <div className="flex flex-col items-center">
                        <div
                            className={cn(
                                "w-7 h-7 rounded-full flex items-center justify-center text-[11px] font-bold transition-all duration-300",
                                i < currentIdx && "bg-acid-lime/20 text-acid-lime border border-acid-lime/40",
                                i === currentIdx && "bg-acid-lime text-deep-charcoal shadow-[0_0_16px_rgba(180,127,232,0.5)]",
                                i > currentIdx && "bg-muted/50 text-muted-foreground border border-white/5"
                            )}
                        >
                            {i < currentIdx ? "✓" : i + 1}
                        </div>
                        <span className={cn("text-[10px] mt-1.5 font-medium uppercase tracking-wider", i === currentIdx ? "text-acid-lime" : "text-muted-foreground")}>
                            {s.label}
                        </span>
                    </div>
                    {i < steps.length - 1 && (
                        <div className={cn("w-12 sm:w-20 h-px mx-2 mb-5 transition-colors duration-300", i < currentIdx ? "bg-acid-lime/50" : "bg-white/10")} />
                    )}
                </div>
            ))}
        </div>
    );
};

const DataUploader = ({ onUploadComplete }: DataUploaderProps) => {
    const [isDragOver, setIsDragOver] = useState(false);
    const [file, setFile] = useState<File | null>(null);
    const [step, setStep] = useState<UploadStep>("upload");
    const [scanResult, setScanResult] = useState<ScanResult | null>(null);
    const [uploading, setUploading] = useState(false);
    const [result, setResult] = useState<{
        status: "success" | "error";
        message: string;
        tables?: string[];
        rows?: number;
    } | null>(null);
    const fileInputRef = useRef<HTMLInputElement>(null);

    const handleDragOver = useCallback((e: React.DragEvent) => {
        e.preventDefault();
        setIsDragOver(true);
    }, []);

    const handleDragLeave = useCallback((e: React.DragEvent) => {
        e.preventDefault();
        setIsDragOver(false);
    }, []);

    const handleDrop = useCallback((e: React.DragEvent) => {
        e.preventDefault();
        setIsDragOver(false);
        const droppedFile = e.dataTransfer.files[0];
        if (droppedFile) {
            validateAndSetFile(droppedFile);
        }
    }, []);

    const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
        const selectedFile = e.target.files?.[0];
        if (selectedFile) {
            validateAndSetFile(selectedFile);
        }
    };

    const validateAndSetFile = (f: File) => {
        const validExtensions = [".csv", ".xlsx", ".xls", ".tsv", ".parquet", ".json"];
        const ext = f.name.substring(f.name.lastIndexOf(".")).toLowerCase();
        if (!validExtensions.includes(ext)) {
            setResult({
                status: "error",
                message: `Unsupported file type "${ext}". Please upload CSV, TSV, Excel, Parquet, or JSON files.`,
            });
            return;
        }
        setFile(f);
        setResult(null);
    };

    const handleScan = async () => {
        if (!file) return;

        setUploading(true);
        setResult(null);

        try {
            const response = await scanFile(file);
            setScanResult(response);
            setStep("map");
        } catch (err) {
            setResult({
                status: "error",
                message: err instanceof Error ? err.message : "Scan failed",
            });
        } finally {
            setUploading(false);
        }
    };

    const handleProcess = async (mapping: Record<string, string>, fileType: string) => {
        if (!scanResult) return;

        setStep("processing");
        setUploading(true);
        setResult(null);

        try {
            const response = await processFile({
                filename: scanResult.filename,
                file_type: fileType,
                mapping: mapping,
            });

            setResult({
                status: "success",
                message: response.message,
                rows: response.rows,
            });
            setStep("complete");
            setFile(null);
            setScanResult(null);
            if (fileInputRef.current) {
                fileInputRef.current.value = "";
            }
            // Refresh dashboard data
            onUploadComplete?.();
        } catch (err) {
            setResult({
                status: "error",
                message: err instanceof Error ? err.message : "Processing failed",
            });
            setStep("map");
        } finally {
            setUploading(false);
        }
    };

    const handleCancel = () => {
        setStep("upload");
        setFile(null);
        setScanResult(null);
        setResult(null);
        if (fileInputRef.current) {
            fileInputRef.current.value = "";
        }
    };

    const clearFile = () => {
        setFile(null);
        setResult(null);
        if (fileInputRef.current) {
            fileInputRef.current.value = "";
        }
    };

    return (
        <div className="space-y-4">
            <StepIndicator current={step} />

            {/* Step 1: Upload */}
            {step === "upload" && (
                <>
                    <div
                        onDragOver={handleDragOver}
                        onDragLeave={handleDragLeave}
                        onDrop={handleDrop}
                        onClick={() => fileInputRef.current?.click()}
                        className={cn(
                            "relative rounded-2xl p-8 text-center cursor-pointer grid-bg overflow-hidden",
                            "border border-dashed transition-all duration-300 ease-in-out group",
                            isDragOver
                                ? "border-acid-lime bg-acid-lime/10 scale-[1.01] shadow-[0_0_40px_-10px_rgba(180,127,232,0.4)]"
                                : "border-white/15 hover:border-acid-lime/50 hover:bg-acid-lime/[0.03]"
                        )}
                    >
                        <input
                            ref={fileInputRef}
                            type="file"
                            accept=".csv,.tsv,.xlsx,.xls,.parquet,.json"
                            onChange={handleFileSelect}
                            className="hidden"
                        />
                        <div className={cn(
                            "mx-auto w-14 h-14 rounded-2xl flex items-center justify-center mb-4 transition-all duration-300",
                            "bg-gradient-to-br from-acid-lime/15 to-safety-orange/15 border border-acid-lime/20",
                            isDragOver ? "scale-110 shadow-[0_0_24px_rgba(180,127,232,0.5)]" : "group-hover:scale-105"
                        )}>
                            <Upload className={cn("h-6 w-6 transition-colors", isDragOver ? "text-acid-lime" : "text-acid-lime/70")} />
                        </div>
                        <p className="text-sm font-semibold font-display">
                            {isDragOver ? "Drop it like it's hot 🔥" : "Drag & drop a dataset, or click to browse"}
                        </p>
                        <p className="text-xs text-muted-foreground mt-1.5">
                            CSV · TSV · Excel · Parquet · JSON — any schema, we'll map it
                        </p>
                    </div>

                    {/* Selected File */}
                    {file && (
                        <div className="flex items-center justify-between p-3 rounded-xl glass-card">
                            <div className="flex items-center gap-3">
                                <span className="flex items-center justify-center w-9 h-9 rounded-lg bg-acid-lime/10 border border-acid-lime/20">
                                    <FileSpreadsheet className="h-4 w-4 text-acid-lime" />
                                </span>
                                <div>
                                    <p className="text-sm font-medium truncate max-w-[220px]">{file.name}</p>
                                    <p className="text-xs text-muted-foreground">
                                        {(file.size / 1024).toFixed(1)} KB
                                    </p>
                                </div>
                            </div>
                            <div className="flex items-center gap-2">
                                <Button
                                    size="sm"
                                    onClick={(e) => { e.stopPropagation(); handleScan(); }}
                                    disabled={uploading}
                                    className="rounded-pill bg-gradient-to-r from-acid-lime to-safety-orange text-deep-charcoal font-semibold hover:shadow-[0_0_20px_rgba(180,127,232,0.45)] transition-all"
                                >
                                    {uploading ? (
                                        <>
                                            <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                            Scanning...
                                        </>
                                    ) : (
                                        <>
                                            <ScanSearch className="mr-1.5 h-3.5 w-3.5" />
                                            Scan Headers
                                        </>
                                    )}
                                </Button>
                                <Button
                                    size="sm"
                                    variant="ghost"
                                    className="rounded-pill"
                                    onClick={(e) => { e.stopPropagation(); clearFile(); }}
                                    disabled={uploading}
                                >
                                    <X className="h-4 w-4" />
                                </Button>
                            </div>
                        </div>
                    )}

                    {/* Result */}
                    {result && (
                        <div className={cn(
                            "flex items-start gap-3 p-3 rounded-xl border",
                            result.status === "success"
                                ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
                                : "bg-red-500/10 border-red-500/30 text-red-400"
                        )}>
                            {result.status === "success" ? (
                                <CheckCircle className="h-5 w-5 mt-0.5 flex-shrink-0" />
                            ) : (
                                <AlertCircle className="h-5 w-5 mt-0.5 flex-shrink-0" />
                            )}
                            <div className="text-sm">
                                <p className="font-medium">{result.message}</p>
                                {result.rows && (
                                    <p className="text-xs mt-1 opacity-80">
                                        {result.rows?.toLocaleString()} rows processed
                                    </p>
                                )}
                            </div>
                        </div>
                    )}
                </>
            )}

            {/* Step 2: Map Columns */}
            {step === "map" && scanResult && (
                <>
                    <div className="flex items-center gap-3 text-sm">
                        <span className="flex items-center justify-center w-8 h-8 rounded-lg bg-acid-lime/10 border border-acid-lime/20">
                            <FileSpreadsheet className="h-4 w-4 text-acid-lime" />
                        </span>
                        <div>
                            <p className="font-medium">{scanResult.filename}</p>
                            <p className="text-xs text-muted-foreground">
                                {scanResult.row_count.toLocaleString()} rows · {scanResult.headers.length} columns
                            </p>
                        </div>
                    </div>
                    <ColumnMapper
                        fileHeaders={scanResult.headers}
                        recommendedMapping={scanResult.recommended_mapping}
                        detectedType={scanResult.detected_type}
                        sampleData={scanResult.sample_data}
                        onConfirm={handleProcess}
                        onCancel={handleCancel}
                    />
                </>
            )}

            {/* Step 3: Processing */}
            {step === "processing" && (
                <div className="flex flex-col items-center justify-center p-10 space-y-5">
                    <div className="relative">
                        <div className="absolute inset-0 rounded-full bg-acid-lime/20 blur-xl animate-pulse" />
                        <span className="relative flex items-center justify-center w-16 h-16 rounded-2xl bg-gradient-to-br from-acid-lime/15 to-safety-orange/15 border border-acid-lime/30">
                            <Workflow className="h-7 w-7 text-acid-lime animate-pulse" />
                        </span>
                    </div>
                    <div className="text-center">
                        <p className="text-sm font-semibold font-display">Running medallion pipeline</p>
                        <p className="text-xs text-muted-foreground mt-1">Bronze → Silver → Gold · cleaning, deduping, building star schema</p>
                    </div>
                    <Loader2 className="h-5 w-5 animate-spin text-acid-lime/60" />
                </div>
            )}

            {/* Step 4: Complete */}
            {step === "complete" && result && (
                <>
                    <div className={cn(
                        "flex items-start gap-3 p-4 rounded-xl border",
                        result.status === "success"
                            ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
                            : "bg-red-500/10 border-red-500/30 text-red-400"
                    )}>
                        {result.status === "success" ? (
                            <CheckCircle className="h-6 w-6 mt-0.5 flex-shrink-0" />
                        ) : (
                            <AlertCircle className="h-6 w-6 mt-0.5 flex-shrink-0" />
                        )}
                        <div className="text-sm flex-1">
                            <p className="font-medium">{result.message}</p>
                            {result.rows && (
                                <p className="text-xs mt-1 opacity-80">
                                    {result.rows?.toLocaleString()} rows processed — dashboard refreshed
                                </p>
                            )}
                        </div>
                    </div>
                    <Button
                        onClick={() => { setResult(null); setStep("upload"); }}
                        variant="outline"
                        className="w-full rounded-pill border-white/10 hover:bg-white/5 hover:border-acid-lime/30"
                    >
                        <Upload className="mr-2 h-4 w-4" />
                        Upload Another File
                    </Button>
                </>
            )}
        </div>
    );
};

export default DataUploader;
