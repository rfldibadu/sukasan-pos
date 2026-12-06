"use client";

import { useEffect, useState } from "react";

interface QuantityStepperProps {
  value: number;
  min?: number;
  max?: number;
  disabled?: boolean;
  onChange: (nextQuantity: number) => void;
  className?: string;
}

export function QuantityStepper({
  value,
  min = 1,
  max,
  disabled = false,
  onChange,
  className = "",
}: QuantityStepperProps) {
  const [draftValue, setDraftValue] = useState<string>(String(value));

  useEffect(() => {
    setDraftValue(String(value));
  }, [value]);

  const commitDraft = () => {
    const trimmed = draftValue.trim();
    if (trimmed === "") {
      setDraftValue(String(value));
      return;
    }

    const parsed = parseInt(trimmed, 10);
    if (Number.isNaN(parsed)) {
      setDraftValue(String(value));
      return;
    }

    let clamped = Math.max(min, parsed);
    if (max != null) {
      clamped = Math.min(max, clamped);
    }

    setDraftValue(String(clamped));
    if (clamped !== value) {
      onChange(clamped);
    }
  };

  return (
    <div className={`inline-flex items-center gap-1.5 ${className}`}>
      <button
        type="button"
        disabled={disabled || value <= min}
        onClick={() => onChange(Math.max(min, value - 1))}
        className="w-6 h-6 bg-slate-100 hover:bg-slate-200 rounded text-slate-700 font-bold text-xs flex items-center justify-center cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
        aria-label="Decrease quantity"
      >
        -
      </button>
      <input
        type="text"
        inputMode="numeric"
        pattern="[0-9]*"
        disabled={disabled}
        value={draftValue}
        onChange={(e) => {
          const digitsOnly = e.target.value.replace(/\D/g, "");
          setDraftValue(digitsOnly);
        }}
        onBlur={commitDraft}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.currentTarget.blur();
          } else if (e.key === "Escape") {
            setDraftValue(String(value));
            e.currentTarget.blur();
          }
        }}
        className="w-9 h-6 text-center font-mono font-bold text-xs bg-white border border-slate-200 rounded text-slate-900 focus:outline-none focus:border-amber-600 disabled:opacity-50"
        aria-label="Quantity"
      />
      <button
        type="button"
        disabled={disabled || (max != null && value >= max)}
        onClick={() => {
          const next = max != null ? Math.min(max, value + 1) : value + 1;
          onChange(next);
        }}
        className="w-6 h-6 bg-slate-100 hover:bg-slate-200 rounded text-slate-700 font-bold text-xs flex items-center justify-center cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
        aria-label="Increase quantity"
      >
        +
      </button>
    </div>
  );
}
