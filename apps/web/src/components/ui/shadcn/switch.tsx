import * as React from "react";
import * as SwitchPrimitive from "@radix-ui/react-switch";

import { cn } from "../lib/utils";

function Switch({
  className,
  ...props
}: React.ComponentProps<typeof SwitchPrimitive.Root>) {
  return (
    <SwitchPrimitive.Root
      data-slot="switch"
      className={cn(
        /* 18×30 的开关比系统设置里的开关小一圈，鼠标要点准才切换得动；
           轨道加到 24×42，拇指同步放大。 */
        "peer inline-flex h-[24px] w-[42px] shrink-0 cursor-pointer items-center rounded-card border border-transparent p-[2px] transition-colors outline-none data-[state=checked]:bg-action data-[state=unchecked]:bg-line-strong focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 disabled:cursor-not-allowed disabled:opacity-50",
        className,
      )}
      {...props}
    >
      <SwitchPrimitive.Thumb
        data-slot="switch-thumb"
        className="pointer-events-none block size-5 rounded-full bg-paper transition-transform data-[state=checked]:translate-x-[18px] data-[state=unchecked]:translate-x-0"
      />
    </SwitchPrimitive.Root>
  );
}

export { Switch };
