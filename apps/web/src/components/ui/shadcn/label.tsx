import * as React from "react";

import { cn } from "../lib/utils";

function Label({ className, ...props }: React.ComponentProps<"label">) {
  return (
    <label
      data-slot="label"
      className={cn(
        "block text-13 font-semibold leading-none text-ink select-none peer-disabled:cursor-not-allowed peer-disabled:opacity-52",
        className,
      )}
      {...props}
    />
  );
}

export { Label };
