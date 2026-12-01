import * as React from "react";

import { cn } from "../lib/utils";

function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        "flex min-h-28 w-full rounded-control border border-line-strong bg-paper px-2 py-2 text-13 leading-relaxed text-ink transition-[color,box-shadow] outline-none placeholder:text-ink-muted disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-ink-muted focus-visible:border-action focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 aria-invalid:border-danger",
        className,
      )}
      {...props}
    />
  );
}

export { Textarea };
