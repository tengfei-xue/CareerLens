import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "../lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-control border border-transparent bg-transparent text-ink font-medium text-14 leading-none transition-colors duration-(--motion-fast) outline-none select-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/30 disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-100 disabled:bg-surface-muted disabled:text-ink-muted disabled:border-line-quiet disabled:shadow-none [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default: "bg-action text-white border-action hover:bg-action-hover hover:border-action-hover",
        secondary: "bg-paper text-action-text border-line-strong hover:bg-action-tint hover:border-action/40 hover:text-action-text",
        /* quiet / ghost are text-weight actions, but they are still actions: they
           carry the accent so a clickable word never looks like the grey
           explanatory text beside it. Weight is expressed by border and size
           (default / secondary / quiet), never by dropping the accent. */
        quiet: "text-action-text border-transparent px-2 hover:bg-action-tint hover:text-action-hover",
        ghost: "text-action-text border-transparent hover:bg-action-tint hover:text-action-hover",
        destructive: "bg-paper text-danger border-danger/50 hover:bg-danger-tint hover:text-danger hover:border-danger",
        "destructive-solid": "bg-danger text-white border-danger hover:bg-danger-hover hover:border-danger-hover",
        link: "text-action-text border-0 px-0 text-13 font-medium underline-offset-3 hover:text-action-hover hover:underline disabled:bg-transparent disabled:text-ink-muted",
        icon: "bg-surface-muted text-ink-secondary border-transparent px-0 hover:bg-line-quiet hover:text-ink",
      },
      size: {
        default: "h-(--control-h) px-4",
        sm: "h-(--control-h-sm) px-2.5 text-13",
        lg: "h-(--control-h-lg) px-6 text-15",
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
