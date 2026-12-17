import type { Ref } from "react";
import { LoaderCircle, Search } from "lucide-react";
import { UiButton } from "@/components/ui/button";

export function SearchBox({
  ref,
  label,
  placeholder = label,
  value,
  change,
}: {
  ref?: Ref<HTMLInputElement>;
  label: string;
  placeholder?: string;
  value: string;
  change: (s: string) => void;
}) {
  return (
    <label className="eval-search">
      <Search size={17} aria-hidden="true" />
      <input
        ref={ref}
        type="search"
        aria-label={label}
        placeholder={placeholder}
        maxLength={256}
        value={value}
        onChange={(e) => change(e.target.value)}
      />
    </label>
  );
}
export function Reading({
  error,
  retry,
  label = "正在加载…",
}: {
  error?: string;
  retry: () => void;
  label?: string;
}) {
  return error ? (
    <div className="eval-error" role="alert">
      {error}{" "}
      <UiButton variant="secondary" onClick={retry}>
        重试
      </UiButton>
    </div>
  ) : (
    <p className="eval-loading" role="status">
      <LoaderCircle size={16} className="ui-spinner" aria-hidden="true" />
      {label}
    </p>
  );
}
