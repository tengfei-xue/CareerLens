import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "../lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-control border border-transparent bg-transparent text-ink font-medium text-13 leading-none transition-colors duration-(--motion-fast) outline-none select-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-100 disabled:bg-surface-muted disabled:text-ink-muted disabled:border-line-quiet disabled:shadow-none [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default: "bg-action text-white border-action hover:bg-action-hover hover:border-action-hover",
        secondary: "bg-paper text-ink border-line-strong hover:bg-surface-row",
        quiet: "text-ink-secondary border-line px-2 hover:bg-surface-muted hover:text-ink hover:border-line-strong",
        ghost: "text-ink-secondary border-line-strong hover:bg-surface-row hover:border-line hover:text-ink",
        outline: "text-ink-secondary border-line-strong hover:bg-surface-row hover:border-line hover:text-ink",
        destructive: "bg-paper text-danger border-danger hover:bg-danger-tint hover:text-danger",
        "destructive-solid": "bg-danger text-white border-danger hover:bg-danger-hover hover:border-danger-hover",
        link: "text-action border-0 px-0 text-12 font-semibold underline-offset-3 hover:text-action-hover hover:underline disabled:bg-transparent disabled:text-ink-muted",
        icon: "text-ink-secondary border-line px-0 hover:bg-surface-muted hover:text-ink hover:border-line-strong",
      },
      size: {
        default: "h-(--control-h) px-4",
        sm: "h-(--control-h-sm) px-2 text-12",
        lg: "h-(--control-h-lg) px-5 text-14",
        icon: "size-(--control-h)",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

function Button({
  className,
  variant,
  size,
  asChild = false,
  ...props
}: React.ComponentProps<"button"> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean;
  }) {
  const Comp = asChild ? Slot : "button";

  return (
    <Comp
      data-slot="button"
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  );
}

export { Button, buttonVariants };
