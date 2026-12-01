import * as React from "react";

import { cn } from "../lib/utils";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        "flex h-(--control-h) w-full min-w-0 rounded-control border border-line-strong bg-paper px-2 text-13 text-ink transition-[color,box-shadow] outline-none placeholder:text-ink-muted disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-ink-muted focus-visible:border-action focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 aria-invalid:border-danger",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
