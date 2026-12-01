import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "../lib/utils";

const badgeVariants = cva(
  "inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-tag px-2 py-1 text-12 leading-snug font-semibold",
  {
    variants: {
      variant: {
        default: "bg-surface-muted text-ink-secondary",
        outline: "border border-line bg-transparent text-ink-muted",
        strong: "bg-action-tint text-action",
        green: "bg-success-tint text-success",
        amber: "bg-warning-tint text-warning",
        blue: "bg-info-tint text-info",
        red: "bg-danger-tint text-danger",
        gray: "bg-neutral-tint text-neutral",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

function Badge({
  className,
  variant,
  asChild = false,
  ...props
}: React.ComponentProps<"span"> &
  VariantProps<typeof badgeVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : "span";

  return (
    <Comp
      data-slot="badge"
      className={cn(badgeVariants({ variant }), className)}
      {...props}
    />
  );
}

export { Badge, badgeVariants };
